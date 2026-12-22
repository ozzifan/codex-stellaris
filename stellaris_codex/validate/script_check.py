"""Static script documentation checker for Stellaris mod effect and trigger names.

Learns effect and trigger container blocks from vanilla Stellaris script files,
expands ``inline_script`` invocations, and flags effect/trigger names that the
installed game's ``effects.log`` / ``triggers.log`` and active scripted
definitions do not recognize.

Checks names only — not scopes, argument values, or changed engine behaviour.
``modifiers.log`` is never treated as a vanilla modifier list.

Algorithm adapted from DrukhalManager (``core/src/merge/script_check.rs``,
MIT License).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import zipfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from stellaris_codex.env import read_game_version
from stellaris_codex.formats.clausewitz import _Token, _tokenize_clausewitz
from stellaris_codex.index.resolver import WorldIndex, read_layer_bytes
from stellaris_codex.validate.script_docs import ScriptDocs, load_script_docs

ScriptCtx = Literal["effect", "trigger"]
ScriptProblem = Literal[
    "unknown",
    "wrong_kind",
    "capitalisation",
    "unsure",
    "elsewhere",
    "bom",
]

KIND_ORDER: dict[ScriptProblem, int] = {
    "unknown": 0,
    "wrong_kind": 1,
    "bom": 2,
    "capitalisation": 3,
    "unsure": 4,
    "elsewhere": 5,
}

CONTEXT_RULES_VERSION: int = 3
MIN_CHILDREN: int = 8
MATCH_PERCENT: int = 85
MAX_INLINE_DEPTH: int = 16
MAX_EXPANDED_NODES_PER_FILE: int = 50_000
MAX_REPORT_FINDINGS: int = 500

_LOGIC_KEYS: frozenset[str] = frozenset({"and", "or", "not", "nor", "nand"})
_FLOW_KEYS: frozenset[str] = frozenset({"if", "else_if", "else", "while"})
_UNIVERSAL_SETTINGS: frozenset[str] = frozenset({"limit", "inline_script", "count"})

_SEEDED_ANCHORS: dict[str, ScriptCtx] = {
    "trigger": "trigger",
    "potential": "trigger",
    "allow": "trigger",
    "possible": "trigger",
    "immediate": "effect",
    "option": "effect",
    "effect": "effect",
}

_PARAM_PLACEHOLDER_RE = re.compile(r"\$([A-Za-z0-9_]+)(?:\|([^$]*))?\$")
_NUMBER_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?%?$")
_FROM_PREV_RE = re.compile(r"^(?:from|prev){1,4}$")


@dataclass
class ScriptNode:
    """Line-preserving Clausewitz AST node."""

    key: str | None
    op: str | None
    value: str | None
    kids: list[ScriptNode] | None
    line: int


@dataclass(frozen=True)
class ScriptDocFinding:
    """Single effect/trigger name or BOM finding in a mod script file."""

    file: str
    line: int
    name: str
    kind: ScriptProblem
    ctx: ScriptCtx
    uncertain: bool
    mod_name: str = ""
    registry_id: str = ""


@dataclass(frozen=True)
class KnownNames:
    """Known engine + scripted effect, trigger, scope, and iterator names."""

    effects: frozenset[str]
    triggers: frozenset[str]
    effects_lower: frozenset[str]
    triggers_lower: frozenset[str]
    scopes: frozenset[str]
    effect_iters: frozenset[str]
    trigger_iters: frozenset[str]


@dataclass
class LearnedVanillaContext:
    """Vanilla block-context rules, plain settings, and inline scripts."""

    version: str
    rules_version: int
    anchors: dict[str, ScriptCtx]
    allowed: dict[tuple[str, ScriptCtx], set[str]]
    seen: set[str]
    inline_scripts: dict[str, str]
    vanilla_scripted_effects: set[str] = field(default_factory=set)
    vanilla_scripted_triggers: set[str] = field(default_factory=set)


@dataclass
class ScriptDocReport:
    """Playset-wide script documentation check report."""

    scanned: bool
    docs_available: bool
    docs_stale: bool
    vanilla_available: bool
    docs_source: str | None
    playset_slug: str | None
    game_version: str | None
    installed_game_version: str | None
    generated_at: str
    elapsed_ms: int
    scanned_mod_count: int
    scanned_file_count: int
    skipped_file_count: int
    truncated: bool
    total_findings: int
    summary: dict[str, int]
    findings: list[ScriptDocFinding]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _empty_summary() -> dict[str, int]:
    return {
        "total": 0,
        "certain": 0,
        "uncertain": 0,
        "unknown": 0,
        "wrong_kind": 0,
        "capitalisation": 0,
        "unsure": 0,
        "elsewhere": 0,
        "bom": 0,
    }


def make_unscanned_report(
    *,
    docs_available: bool,
    docs_stale: bool,
    vanilla_available: bool,
    docs_source: str | None,
    playset_slug: str | None,
    game_version: str | None,
    installed_game_version: str | None,
) -> ScriptDocReport:
    """Build a complete, well-formed ``ScriptDocReport`` with ``scanned=False``."""
    return ScriptDocReport(
        scanned=False,
        docs_available=docs_available,
        docs_stale=docs_stale,
        vanilla_available=vanilla_available,
        docs_source=docs_source,
        playset_slug=playset_slug,
        game_version=game_version,
        installed_game_version=installed_game_version,
        generated_at="",
        elapsed_ms=0,
        scanned_mod_count=0,
        scanned_file_count=0,
        skipped_file_count=0,
        truncated=False,
        total_findings=0,
        summary=_empty_summary(),
        findings=[],
    )


def build_script_tree(text: str) -> list[ScriptNode]:
    """Iteratively parse Clausewitz ``.txt`` text into a line-preserving tree.

    Reuses ``_tokenize_clausewitz`` from ``formats/clausewitz.py`` and recovers
    at statement boundaries on stray closing braces or unexpected tokens.
    """
    tokens, _ = _tokenize_clausewitz(text)
    root: list[ScriptNode] = []
    stack: list[list[ScriptNode]] = [root]
    i = 0
    n = len(tokens)

    while i < n:
        tok: _Token = tokens[i]
        current = stack[-1]

        if tok.kind == "RBRACE":
            if len(stack) > 1:
                stack.pop()
            i += 1
            continue

        if tok.kind == "LBRACE":
            kids: list[ScriptNode] = []
            current.append(
                ScriptNode(key=None, op=None, value=None, kids=kids, line=tok.line)
            )
            stack.append(kids)
            i += 1
            continue

        if tok.kind in ("ATOM", "QSTR"):
            if i + 1 < n and tokens[i + 1].kind == "OP":
                op_tok = tokens[i + 1]
                if i + 2 >= n:
                    i += 2
                    continue
                val_tok = tokens[i + 2]
                if val_tok.kind == "LBRACE":
                    kids = []
                    current.append(
                        ScriptNode(
                            key=tok.value,
                            op=op_tok.value,
                            value=None,
                            kids=kids,
                            line=tok.line,
                        )
                    )
                    stack.append(kids)
                    i += 3
                    continue
                if val_tok.kind in ("ATOM", "QSTR"):
                    current.append(
                        ScriptNode(
                            key=tok.value,
                            op=op_tok.value,
                            value=val_tok.value,
                            kids=None,
                            line=tok.line,
                        )
                    )
                    i += 3
                    continue
                # Recovery: operator followed by unexpected RBRACE or OP
                i += 2
                continue

            current.append(
                ScriptNode(key=None, op=None, value=tok.value, kids=None, line=tok.line)
            )
            i += 1
            continue

        # Stray OP token — skip and continue
        i += 1

    return root


def _normalize_inline_script_name(raw: str) -> str:
    """Normalize an ``inline_script`` target to a lowercase POSIX key on all platforms."""
    norm = raw.strip().strip('"').strip().replace("\\", "/").lstrip("/")
    lower = norm.lower()
    prefix = "common/inline_scripts/"
    if lower.startswith(prefix):
        lower = lower[len(prefix) :]
    if lower.endswith(".txt"):
        lower = lower[:-4]
    return lower


def _format_scalar_for_block(value: str) -> str:
    needs_quotes = not value or any(
        ch.isspace() or ch in '{}="<>!?#' for ch in value
    )
    if needs_quotes:
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def _render_node_block(kids: list[ScriptNode]) -> str:
    parts: list[str] = ["{"]
    for kid in kids:
        if kid.key is not None and kid.value is not None and kid.kids is None:
            op = kid.op or "="
            parts.append(f"{kid.key} {op} {_format_scalar_for_block(kid.value)}")
        elif kid.key is not None and kid.kids is not None:
            op = kid.op or "="
            parts.append(f"{kid.key} {op} {_render_node_block(kid.kids)}")
        elif kid.value is not None:
            parts.append(_format_scalar_for_block(kid.value))
        elif kid.kids is not None:
            parts.append(_render_node_block(kid.kids))
    parts.append("}")
    return " ".join(parts)


def _substitute_params(template: str, params: dict[str, str]) -> str:
    """Substitute ``$PARAM$`` and ``$PARAM|default$`` placeholders in an inline script."""

    def _repl(match: re.Match[str]) -> str:
        name = match.group(1)
        default = match.group(2)
        if name in params:
            return params[name]
        if default is not None:
            return default
        return match.group(0)

    return _PARAM_PLACEHOLDER_RE.sub(_repl, template)


def _restamp_lines(nodes: list[ScriptNode], line: int) -> None:
    stack = list(nodes)
    while stack:
        node = stack.pop()
        node.line = line
        if node.kids:
            stack.extend(node.kids)


def _has_inline_script(nodes: list[ScriptNode]) -> bool:
    stack = list(nodes)
    while stack:
        node = stack.pop()
        if node.key is not None and node.key.lower() == "inline_script":
            return True
        if node.kids:
            stack.extend(node.kids)
    return False


def _expand_inline_scripts(
    nodes: list[ScriptNode],
    inline_scripts: dict[str, str],
    *,
    depth: int = 0,
    seen_stack: frozenset[str] = frozenset(),
    node_budget: list[int] | None = None,
) -> list[ScriptNode]:
    """Expand ``inline_script`` calls recursively with depth, cycle, and per-file node caps."""
    if not inline_scripts or depth >= MAX_INLINE_DEPTH:
        return nodes
    if node_budget is None:
        node_budget = [MAX_EXPANDED_NODES_PER_FILE]

    out: list[ScriptNode] = []
    for node in nodes:
        if node.key is not None and node.key.lower() == "inline_script":
            if node_budget[0] <= 0:
                out.append(node)
                continue

            script_raw: str | None = None
            params: dict[str, str] = {}
            if node.value is not None and node.kids is None:
                script_raw = node.value
            elif node.kids is not None:
                for kid in node.kids:
                    if kid.key is None:
                        continue
                    if kid.key.lower() == "script" and kid.value is not None:
                        script_raw = kid.value
                    elif kid.value is not None:
                        params[kid.key] = kid.value
                    elif kid.kids is not None:
                        params[kid.key] = _render_node_block(kid.kids)

            if not script_raw or "$" in script_raw:
                continue

            norm_name = _normalize_inline_script_name(script_raw)
            if not norm_name or norm_name in seen_stack:
                continue
            template = inline_scripts.get(norm_name)
            if template is None:
                continue

            expanded_text = _substitute_params(template, params)
            try:
                expanded_nodes = build_script_tree(expanded_text)
            except (ValueError, RecursionError):
                continue

            # Count nodes and cap expansion
            count = 0
            count_stack = list(expanded_nodes)
            while count_stack:
                cur = count_stack.pop()
                count += 1
                if cur.kids:
                    count_stack.extend(cur.kids)

            if count > node_budget[0]:
                node_budget[0] = 0
                continue
            node_budget[0] -= count

            _restamp_lines(expanded_nodes, node.line)
            if _has_inline_script(expanded_nodes):
                expanded_nodes = _expand_inline_scripts(
                    expanded_nodes,
                    inline_scripts,
                    depth=depth + 1,
                    seen_stack=seen_stack | {norm_name},
                    node_budget=node_budget,
                )
            out.extend(expanded_nodes)
            continue

        if node.kids is not None:
            new_kids = _expand_inline_scripts(
                node.kids,
                inline_scripts,
                depth=depth,
                seen_stack=seen_stack,
                node_budget=node_budget,
            )
            out.append(
                ScriptNode(
                    key=node.key,
                    op=node.op,
                    value=node.value,
                    kids=new_kids,
                    line=node.line,
                )
            )
        else:
            out.append(node)

    return out


def _is_plain_key(key: str) -> bool:
    return "$" not in key and "[" not in key and not key.startswith("@")


def _is_scope(known: KnownNames, key: str) -> bool:
    if any(ch in key for ch in (".", ":", "[")) or key.startswith(("$", "@")):
        return True
    lower = key.lower()
    if lower.endswith("?"):
        lower = lower[:-1]
    if lower in known.scopes or lower in ("root", "this", "owner"):
        return True
    if _FROM_PREV_RE.match(lower):
        return True
    if _NUMBER_RE.match(key):
        return True
    return False


def _is_iterator(known: KnownNames, key_l: str) -> bool:
    return key_l in known.effect_iters or key_l in known.trigger_iters


def _file_start(relpath_lower: str) -> tuple[str, ScriptCtx | None] | None:
    """Return ``(anchor, initial_ctx)`` for script files, or ``None`` if not checked."""
    if not relpath_lower.endswith(".txt"):
        return None
    if relpath_lower.startswith("events/"):
        return ("<events>", None)
    if not relpath_lower.startswith("common/"):
        return None
    rest = relpath_lower[len("common/") :]
    if rest.startswith("inline_scripts/"):
        return None
    folder = rest.split("/", 1)[0] if "/" in rest else ""
    if not folder:
        return ("<common>", None)
    if folder == "scripted_effects":
        return ("<common/scripted_effects>", "effect")
    if folder == "scripted_triggers":
        return ("<common/scripted_triggers>", "trigger")
    return (f"<common/{folder}>", None)


def _child_context(
    anchors: dict[str, ScriptCtx],
    known: KnownNames,
    anchor: str,
    ctx: ScriptCtx | None,
    key: str,
) -> tuple[str, ScriptCtx | None]:
    """Compute ``(child_anchor, child_ctx)`` for a block keyed by ``key``."""
    key_l = key.lower()
    # 1. switch cases inherit the switch's context
    if anchor == "switch":
        return ("switch_case", ctx)
    # 2. limit and logic blocks always hold triggers
    if key_l == "limit" or key_l in _LOGIC_KEYS:
        return (anchor, "trigger")
    # 3. flow control and scope transitions preserve anchor and context
    if key_l in _FLOW_KEYS or _is_scope(known, key):
        return (anchor, ctx)
    # 4. custom_tooltip is transparent in both effect and trigger contexts
    if ctx is not None and key_l == "custom_tooltip":
        return (anchor, ctx)
    # 5. hidden_effect in effect context stays effect
    if ctx == "effect" and key_l == "hidden_effect":
        return (anchor, "effect")
    # 6. random_list holds effects unless already inside a trigger context
    if key_l == "random_list" and ctx != "trigger":
        return ("random_list", "effect")
    # 7. switch preserves context for its case blocks
    if key_l == "switch" and ctx is not None:
        return ("switch", ctx)
    # A policy option holds settings, not effects like an event option
    if anchor == "<common/policies>" and key_l == "option":
        return ("<policy_option>", None)
    # 8. Dual-documented names (in both effects and triggers) resolve by current ctx before iterators
    if ctx is not None and key_l in known.effects_lower and key_l in known.triggers_lower:
        if _is_iterator(known, key_l):
            return (anchor, ctx)
        return (key_l, None)
    # 9. Documented iterators switch to their respective context
    if key_l in known.effect_iters:
        return (anchor, "effect")
    if key_l in known.trigger_iters:
        return (anchor, "trigger")
    # 10. Trigger-only wrappers
    if ctx == "trigger" and key_l in ("calc_true_if", "hidden_trigger"):
        return (anchor, "trigger")
    # 11. Known effect/trigger blocks hold parameters, not nested statements
    if ctx is not None and (key_l in known.effects_lower or key_l in known.triggers_lower):
        return (key_l, None)
    # 12. Fall back to learned/seeded anchors
    return (key_l, anchors.get(key_l))


def _build_known_names(
    docs: ScriptDocs,
    extra_effects: Iterable[str] = (),
    extra_triggers: Iterable[str] = (),
) -> KnownNames:
    effects = set(docs.effects.keys())
    effects.update(extra_effects)
    triggers = set(docs.triggers.keys())
    triggers.update(extra_triggers)

    effect_iters = frozenset(
        name.lower()
        for name in docs.effects
        if name.lower().startswith(("every_", "random_", "ordered_"))
    )
    trigger_iters = frozenset(
        name.lower()
        for name in docs.triggers
        if name.lower().startswith(("any_", "count_"))
    )
    return KnownNames(
        effects=frozenset(effects),
        triggers=frozenset(triggers),
        effects_lower=frozenset(n.lower() for n in effects),
        triggers_lower=frozenset(n.lower() for n in triggers),
        scopes=docs.scopes,
        effect_iters=effect_iters,
        trigger_iters=trigger_iters,
    )


def _iter_dir_txt_files(root: Path) -> Iterable[tuple[str, bytes]]:
    """Recursively yield ``(display_posix_relpath, raw_bytes)`` for ``*.txt`` under ``root``."""
    if not root.is_dir():
        return
    try:
        candidates = sorted(root.rglob("*.txt"))
    except OSError:
        return
    for path in candidates:
        try:
            if not path.is_file():
                continue
            rel = path.relative_to(root).as_posix()
            raw = path.read_bytes()
        except OSError:
            continue
        yield (rel, raw)


def _iter_zip_game_txt_files(snapshot_zip: Path) -> Iterable[tuple[str, bytes]]:
    """Yield ``(display_posix_relpath, raw_bytes)`` for ``game/**/*.txt`` inside a snapshot zip."""
    try:
        with zipfile.ZipFile(snapshot_zip, "r") as zf:
            names = sorted(zf.namelist())
            for member in names:
                norm = member.replace("\\", "/").lstrip("/")
                if not norm.lower().startswith("game/") or not norm.lower().endswith(".txt"):
                    continue
                rel = norm[len("game/") :]
                if not rel:
                    continue
                try:
                    raw = zf.read(member)
                except (OSError, zipfile.BadZipFile, RuntimeError, KeyError):
                    continue
                yield (rel, raw)
    except (OSError, zipfile.BadZipFile, RuntimeError):
        return


def _collect_scripted_defs_from_files(
    files: Iterable[tuple[str, bytes]],
) -> tuple[set[str], set[str], dict[str, str]]:
    """Extract top-level scripted effect/trigger names and ``inline_scripts`` from ``files``."""
    scripted_effects: set[str] = set()
    scripted_triggers: set[str] = set()
    inline_scripts: dict[str, str] = {}

    for rel, raw in files:
        lower = rel.lower()
        if lower.startswith("common/inline_scripts/") and lower.endswith(".txt"):
            name = _normalize_inline_script_name(rel)
            if name:
                inline_scripts[name] = raw.decode("utf-8-sig", errors="replace")
            continue
        if lower.startswith("common/scripted_effects/") and lower.endswith(".txt"):
            text = raw.decode("utf-8-sig", errors="replace")
            try:
                nodes = build_script_tree(text)
            except (ValueError, RecursionError):
                continue
            for node in nodes:
                if node.key and not node.key.startswith("@") and node.kids is not None:
                    scripted_effects.add(node.key)
            continue
        if lower.startswith("common/scripted_triggers/") and lower.endswith(".txt"):
            text = raw.decode("utf-8-sig", errors="replace")
            try:
                nodes = build_script_tree(text)
            except (ValueError, RecursionError):
                continue
            for node in nodes:
                if node.key and not node.key.startswith("@") and node.kids is not None:
                    scripted_triggers.add(node.key)

    return scripted_effects, scripted_triggers, inline_scripts


def _resolve_installed_version(
    game_dir: Path | None,
    snapshot_zip: Path | None,
    version: str | None,
) -> str:
    if version and version.strip():
        return version.strip()
    if game_dir is not None:
        info = read_game_version(Path(game_dir))
        if info is not None:
            if info.raw_version:
                return info.raw_version
            if info.version:
                return info.version
    if snapshot_zip is not None:
        try:
            with zipfile.ZipFile(snapshot_zip, "r") as zf:
                for member in zf.namelist():
                    if member.replace("\\", "/").lstrip("/").lower() == "manifest.json":
                        data = json.loads(zf.read(member).decode("utf-8-sig", errors="replace"))
                        if isinstance(data, dict) and data.get("game_version"):
                            return str(data["game_version"]).strip()
                        break
        except (OSError, zipfile.BadZipFile, RuntimeError, ValueError):
            pass
    return ""


def _walk_nodes(
    anchors: dict[str, ScriptCtx],
    known: KnownNames,
    nodes: list[ScriptNode],
    anchor: str,
    ctx: ScriptCtx | None,
    callback: Any,
) -> None:
    """Iterative pre-order walk of ``nodes`` invoking ``callback(anchor, ctx, node)``."""
    work: list[tuple[list[ScriptNode], str, ScriptCtx | None]] = [(nodes, anchor, ctx)]
    while work:
        cur_nodes, cur_anchor, cur_ctx = work.pop()
        for node in cur_nodes:
            key = node.key
            if key is None:
                continue
            if cur_anchor != "switch":
                callback(cur_anchor, cur_ctx, node)
            if key.lower() == "inline_script":
                continue
            if node.kids is not None:
                next_anchor, next_ctx = _child_context(anchors, known, cur_anchor, cur_ctx, key)
                work.append((node.kids, next_anchor, next_ctx))


def _walk_top_level_file(
    anchors: dict[str, ScriptCtx],
    known: KnownNames,
    relpath_lower: str,
    nodes: list[ScriptNode],
    callback: Any,
) -> None:
    start = _file_start(relpath_lower)
    if start is None:
        return
    file_anchor, file_ctx = start
    is_scripted_defs = file_anchor in ("<common/scripted_effects>", "<common/scripted_triggers>")
    for node in nodes:
        if node.key is None or node.key.startswith("@"):
            continue
        if node.kids is None:
            continue
        if is_scripted_defs:
            # Top-level key is the scripted effect/trigger definition name, not a statement.
            _walk_nodes(anchors, known, node.kids, file_anchor, file_ctx, callback)
        else:
            _walk_nodes(anchors, known, node.kids, file_anchor, file_ctx, callback)


def _is_non_learnable_anchor(known: KnownNames, anchor_l: str) -> bool:
    return (
        anchor_l in _FLOW_KEYS
        or anchor_l in _LOGIC_KEYS
        or anchor_l in _UNIVERSAL_SETTINGS
        or _is_iterator(known, anchor_l)
        or anchor_l in known.effects_lower
        or anchor_l in known.triggers_lower
    )


def _learn_anchors_from_tallies(
    tallies: dict[str, list[int]],
    known: KnownNames,
) -> dict[str, ScriptCtx]:
    learned: dict[str, ScriptCtx] = {}
    for anchor_l, counts in tallies.items():
        if _is_non_learnable_anchor(known, anchor_l):
            continue
        eff, trig, both, other = counts
        total = eff + trig + both + other
        if total < MIN_CHILDREN:
            continue
        if (eff + both) * 100 >= MATCH_PERCENT * total and eff > trig:
            learned[anchor_l] = "effect"
        elif (trig + both) * 100 >= MATCH_PERCENT * total and trig > eff:
            learned[anchor_l] = "trigger"
    return learned


def _collect_all_seen_keys(nodes: list[ScriptNode], out: set[str]) -> None:
    stack: list[ScriptNode] = []
    for top in nodes:
        if top.kids:
            stack.extend(top.kids)
    while stack:
        node = stack.pop()
        if node.key is not None and _is_plain_key(node.key):
            out.add(node.key.lower())
        if node.kids:
            stack.extend(node.kids)


def learn_vanilla_context(
    docs: ScriptDocs,
    *,
    game_dir: Path | None = None,
    snapshot_zip: Path | None = None,
    version: str = "",
) -> LearnedVanillaContext:
    """Learn effect/trigger container blocks and vanilla plain settings from base game files."""
    if game_dir is None and snapshot_zip is None:
        raise ValueError("Provide either game_dir or snapshot_zip to learn vanilla context.")
    if game_dir is not None and not Path(game_dir).is_dir():
        raise FileNotFoundError(f"Stellaris game_dir not found: {game_dir}")
    if snapshot_zip is not None and not Path(snapshot_zip).is_file():
        raise FileNotFoundError(f"Vanilla snapshot zip not found: {snapshot_zip}")

    raw_files = (
        list(_iter_dir_txt_files(Path(game_dir)))
        if game_dir is not None
        else list(_iter_zip_game_txt_files(Path(snapshot_zip)))  # type: ignore[arg-type]
    )

    v_effects, v_triggers, inline_scripts = _collect_scripted_defs_from_files(raw_files)
    known = _build_known_names(docs, v_effects, v_triggers)

    parsed_files: list[tuple[str, list[ScriptNode]]] = []
    seen: set[str] = set()

    for rel, raw in raw_files:
        lower = rel.lower()
        if _file_start(lower) is None:
            continue
        text = raw.decode("utf-8-sig", errors="replace")
        try:
            nodes = build_script_tree(text)
        except (ValueError, RecursionError):
            continue
        _collect_all_seen_keys(nodes, seen)
        if _has_inline_script(nodes):
            nodes = _expand_inline_scripts(
                nodes,
                inline_scripts,
                node_budget=[MAX_EXPANDED_NODES_PER_FILE],
            )
        parsed_files.append((lower, nodes))

    def _run_pass(
        cur_anchors: dict[str, ScriptCtx], collect_allowed: bool
    ) -> tuple[dict[str, list[int]], dict[tuple[str, ScriptCtx], set[str]]]:
        tallies: dict[str, list[int]] = {}
        allowed: dict[tuple[str, ScriptCtx], set[str]] = {}

        def _visit(anchor: str, ctx: ScriptCtx | None, node: ScriptNode) -> None:
            key = node.key
            if key is None or not _is_plain_key(key):
                return
            key_l = key.lower()
            if key_l in _LOGIC_KEYS or key_l in _FLOW_KEYS or _is_scope(known, key):
                return
            if ctx is None:
                in_e = key_l in known.effects_lower
                in_t = key_l in known.triggers_lower
                anchor_l = anchor.lower()
                bucket = tallies.get(anchor_l)
                if bucket is None:
                    bucket = [0, 0, 0, 0]
                    tallies[anchor_l] = bucket
                if in_e and not in_t:
                    bucket[0] += 1
                elif in_t and not in_e:
                    bucket[1] += 1
                elif in_e and in_t:
                    bucket[2] += 1
                else:
                    bucket[3] += 1
            elif collect_allowed:
                if key_l not in known.effects_lower and key_l not in known.triggers_lower:
                    allowed.setdefault((anchor.lower(), ctx), set()).add(key_l)

        for lower, nodes in parsed_files:
            _walk_top_level_file(cur_anchors, known, lower, nodes, _visit)
        return tallies, allowed

    # Pass 1: start with seeded core anchors
    anchors: dict[str, ScriptCtx] = dict(_SEEDED_ANCHORS)
    tallies_1, _ = _run_pass(anchors, False)
    for k, v in _learn_anchors_from_tallies(tallies_1, known).items():
        anchors.setdefault(k, v)

    # Pass 2: discover nested anchors and collect allowed keys
    tallies_2, allowed = _run_pass(anchors, True)
    added_new = False
    for k, v in _learn_anchors_from_tallies(tallies_2, known).items():
        if k not in anchors:
            anchors[k] = v
            added_new = True

    if added_new:
        _, allowed = _run_pass(anchors, True)

    for keys in allowed.values():
        seen.update(keys)

    resolved_version = _resolve_installed_version(game_dir, snapshot_zip, version)
    return LearnedVanillaContext(
        version=resolved_version,
        rules_version=CONTEXT_RULES_VERSION,
        anchors=anchors,
        allowed=allowed,
        seen=seen,
        inline_scripts=inline_scripts,
        vanilla_scripted_effects=v_effects,
        vanilla_scripted_triggers=v_triggers,
    )


def _safe_cache_version(version: str) -> str:
    return "".join(
        ch if (ch.isalnum() or ch in "._-") else "_" for ch in version.strip()
    )


def _context_cache_path(cache_dir: Path, version: str) -> Path:
    return cache_dir / f"script-doc-context-r{CONTEXT_RULES_VERSION}-{_safe_cache_version(version)}.json"


def _docs_fingerprint(docs: ScriptDocs) -> str:
    """Digest of the documented effect and trigger names the context was learned from.

    The learned `allowed`/`seen` sets depend on which names the docs list, so a cache
    learned from stale docs must not be reused once the docs are regenerated.
    """
    h = hashlib.sha256()
    for name in sorted(docs.effects):
        h.update(f"e\t{name}\n".encode("utf-8"))
    for name in sorted(docs.triggers):
        h.update(f"t\t{name}\n".encode("utf-8"))
    return h.hexdigest()


def _load_cached_context(
    path: Path, expected_version: str, expected_docs_fingerprint: str
) -> LearnedVanillaContext | None:
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            return None
        if data.get("version") != expected_version:
            return None
        if data.get("rules_version") != CONTEXT_RULES_VERSION:
            return None
        if data.get("docs_fingerprint") != expected_docs_fingerprint:
            return None

        raw_anchors = data["anchors"]
        raw_allowed = data["allowed"]
        raw_seen = data["seen"]
        raw_inlines = data["inline_scripts"]
        raw_v_effects = data["vanilla_scripted_effects"]
        raw_v_triggers = data["vanilla_scripted_triggers"]

        if not (
            isinstance(raw_anchors, dict)
            and isinstance(raw_allowed, dict)
            and isinstance(raw_seen, list)
            and isinstance(raw_inlines, dict)
            and isinstance(raw_v_effects, list)
            and isinstance(raw_v_triggers, list)
        ):
            return None

        anchors: dict[str, ScriptCtx] = {}
        for k, v in raw_anchors.items():
            if not isinstance(k, str) or v not in ("effect", "trigger"):
                return None
            anchors[k] = v

        allowed: dict[tuple[str, ScriptCtx], set[str]] = {}
        for compound_key, vals in raw_allowed.items():
            if not isinstance(compound_key, str) or "\t" not in compound_key or not isinstance(vals, list):
                return None
            anchor_part, ctx_part = compound_key.rsplit("\t", 1)
            if ctx_part not in ("effect", "trigger"):
                return None
            allowed[(anchor_part, ctx_part)] = {str(v) for v in vals}

        seen = {str(v) for v in raw_seen}
        inline_scripts = {str(k): str(v) for k, v in raw_inlines.items()}
        v_effects = {str(v) for v in raw_v_effects}
        v_triggers = {str(v) for v in raw_v_triggers}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None

    return LearnedVanillaContext(
        version=expected_version,
        rules_version=CONTEXT_RULES_VERSION,
        anchors=anchors,
        allowed=allowed,
        seen=seen,
        inline_scripts=inline_scripts,
        vanilla_scripted_effects=v_effects,
        vanilla_scripted_triggers=v_triggers,
    )


def _save_cached_context(path: Path, ctx: LearnedVanillaContext, docs_fingerprint: str) -> None:
    payload = {
        "version": ctx.version,
        "rules_version": ctx.rules_version,
        "docs_fingerprint": docs_fingerprint,
        "anchors": ctx.anchors,
        "allowed": {
            f"{anchor}\t{kind}": sorted(keys)
            for (anchor, kind), keys in sorted(ctx.allowed.items())
        },
        "seen": sorted(ctx.seen),
        "inline_scripts": ctx.inline_scripts,
        "vanilla_scripted_effects": sorted(ctx.vanilla_scripted_effects),
        "vanilla_scripted_triggers": sorted(ctx.vanilla_scripted_triggers),
    }
    tmp_path = path.parent / f"{path.name}.{os.getpid()}.{uuid4().hex}.tmp"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_path, path)
    except OSError:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass


def ensure_vanilla_context(
    docs: ScriptDocs,
    *,
    game_dir: Path | None = None,
    snapshot_zip: Path | None = None,
    cache_dir: Path | None = None,
    version: str | None = None,
    read_only: bool = False,
) -> LearnedVanillaContext:
    """Load the cached vanilla context for the installed version, or learn and cache it."""
    installed_version = _resolve_installed_version(game_dir, snapshot_zip, version)
    can_cache = cache_dir is not None and not read_only and bool(installed_version)
    docs_fp = _docs_fingerprint(docs)

    if can_cache and cache_dir is not None:
        cache_path = _context_cache_path(Path(cache_dir), installed_version)
        cached = _load_cached_context(cache_path, installed_version, docs_fp)
        if cached is not None:
            return cached

    learned = learn_vanilla_context(
        docs,
        game_dir=game_dir,
        snapshot_zip=snapshot_zip,
        version=installed_version,
    )
    if can_cache and cache_dir is not None:
        _save_cached_context(
            _context_cache_path(Path(cache_dir), installed_version), learned, docs_fp
        )
    return learned


def _is_call_shaped(node: ScriptNode) -> bool:
    if node.value is not None and node.kids is None:
        return node.value.lower() in ("yes", "no")
    if node.kids is not None and node.value is None:
        if not node.kids:
            return True
        return all(
            kid.key is not None and kid.value is not None and kid.kids is None
            for kid in node.kids
        )
    return False


def _judge_key(
    context: LearnedVanillaContext,
    known: KnownNames,
    anchor_l: str,
    key: str,
    ctx: ScriptCtx,
) -> tuple[ScriptProblem, bool] | None:
    if not _is_plain_key(key):
        return None
    key_l = key.lower()
    if key_l in _LOGIC_KEYS or key_l in _FLOW_KEYS or _is_scope(known, key):
        return None
    if _is_iterator(known, key_l) or key_l in _UNIVERSAL_SETTINGS:
        return None

    if ctx == "effect":
        right_exact = known.effects
        right_lower = known.effects_lower
        other_lower = known.triggers_lower
    else:
        right_exact = known.triggers
        right_lower = known.triggers_lower
        other_lower = known.effects_lower

    if key in right_exact:
        return None
    if key_l in context.allowed.get((anchor_l, ctx), ()):
        return None
    if key_l in other_lower:
        return ("wrong_kind", False)
    if key_l in right_lower:
        return ("capitalisation", True)
    if key_l in context.seen:
        return ("unsure", True)
    return ("unknown", False)


def _shown_by_default(finding: ScriptDocFinding) -> bool:
    """Certain findings and `elsewhere` ("Not defined in this playset") show without
    **Show Uncertain**; the other uncertain kinds are hidden until it is ticked."""
    return not finding.uncertain or finding.kind == "elsewhere"


def _cap_findings(sorted_findings: list[ScriptDocFinding], limit: int) -> list[ScriptDocFinding]:
    """Keep at most `limit` findings, giving room to those shown by default first.

    A plain slice of the sorted list would let hidden-by-default uncertain findings
    crowd out every `elsewhere` finding, which sorts last.
    """
    if len(sorted_findings) <= limit:
        return sorted_findings
    shown = [f for f in sorted_findings if _shown_by_default(f)]
    hidden = [f for f in sorted_findings if not _shown_by_default(f)]
    kept = shown[:limit] + hidden[: max(0, limit - len(shown))]
    return _sort_findings(kept)


def _sort_findings(findings: list[ScriptDocFinding]) -> list[ScriptDocFinding]:
    return sorted(
        findings,
        key=lambda f: (
            f.uncertain,
            KIND_ORDER[f.kind],
            f.mod_name.lower(),
            f.file.lower(),
            f.line,
            f.name.lower(),
        ),
    )


def _check_mod_files(
    files: Iterable[tuple[str, bytes]],
    *,
    context: LearnedVanillaContext,
    known: KnownNames,
    inline_scripts: dict[str, str],
    mod_name: str = "",
    registry_id: str = "",
) -> tuple[list[ScriptDocFinding], int, int]:
    """Check one mod's script files and return ``(findings, scanned_files, skipped_files)``."""
    raw_findings: list[tuple[ScriptDocFinding, bool]] = []
    scanned_files = 0
    skipped_files = 0

    for display_rel, raw_bytes in files:
        lower = display_rel.lower()
        if _file_start(lower) is None:
            continue
        scanned_files += 1

        if raw_bytes.startswith(b"\xef\xbb\xbf"):
            raw_findings.append(
                (
                    ScriptDocFinding(
                        file=display_rel,
                        line=1,
                        name=display_rel,
                        kind="bom",
                        ctx="effect",
                        uncertain=False,
                        mod_name=mod_name,
                        registry_id=registry_id,
                    ),
                    False,
                )
            )

        text = raw_bytes.decode("utf-8-sig", errors="replace")
        try:
            nodes = build_script_tree(text)
            if _has_inline_script(nodes):
                nodes = _expand_inline_scripts(
                    nodes,
                    inline_scripts,
                    node_budget=[MAX_EXPANDED_NODES_PER_FILE],
                )
        except (ValueError, RecursionError):
            skipped_files += 1
            continue

        def _visit(
            anchor: str,
            ctx: ScriptCtx | None,
            node: ScriptNode,
            _display_rel: str = display_rel,
        ) -> None:
            if ctx is None or node.key is None:
                return
            verdict = _judge_key(context, known, anchor.lower(), node.key, ctx)
            if verdict is None:
                return
            kind, uncertain = verdict
            raw_findings.append(
                (
                    ScriptDocFinding(
                        file=_display_rel,
                        line=node.line,
                        name=node.key,
                        kind=kind,
                        ctx=ctx,
                        uncertain=uncertain,
                        mod_name=mod_name,
                        registry_id=registry_id,
                    ),
                    _is_call_shaped(node),
                )
            )

        _walk_top_level_file(context.anchors, known, lower, nodes, _visit)

    # Per-mod post-pass: upgrade provisional "unknown" to "elsewhere" when every
    # occurrence of that name in this single mod is call-shaped.
    unknown_call_flags: dict[str, list[bool]] = {}
    for finding, call_shaped in raw_findings:
        if finding.kind == "unknown":
            unknown_call_flags.setdefault(finding.name.lower(), []).append(call_shaped)

    elsewhere_names = {
        name_l
        for name_l, flags in unknown_call_flags.items()
        if flags and all(flags)
    }

    final_findings: list[ScriptDocFinding] = []
    for finding, _ in raw_findings:
        if finding.kind == "unknown" and finding.name.lower() in elsewhere_names:
            final_findings.append(
                ScriptDocFinding(
                    file=finding.file,
                    line=finding.line,
                    name=finding.name,
                    kind="elsewhere",
                    ctx=finding.ctx,
                    uncertain=True,
                    mod_name=finding.mod_name,
                    registry_id=finding.registry_id,
                )
            )
        else:
            final_findings.append(finding)

    return final_findings, scanned_files, skipped_files


def check_mod_script_docs(
    mod_dir: Path,
    *,
    game_dir: Path | None = None,
    user_dir: Path | None = None,
    docs_dir: Path | None = None,
    snapshot_zip: Path | None = None,
    extra_mod_dirs: Sequence[Path] = (),
    cache_dir: Path | None = None,
    version: str | None = None,
    read_only: bool = False,
    context: LearnedVanillaContext | None = None,
    docs: ScriptDocs | None = None,
) -> list[ScriptDocFinding]:
    """Check a single mod folder for unknown/misused effect & trigger names without a server."""
    mod_path = Path(mod_dir)
    if not mod_path.is_dir():
        raise FileNotFoundError(f"Mod directory not found: {mod_path}")

    resolved_docs = docs
    if resolved_docs is None:
        if docs_dir is None and snapshot_zip is None and user_dir is None:
            raise ValueError(
                "Provide docs or one of docs_dir, snapshot_zip, or user_dir."
            )
        resolved_docs = load_script_docs(
            user_dir=user_dir,
            docs_dir=docs_dir,
            snapshot_zip=snapshot_zip,
            game_dir=game_dir,
        )
        if resolved_docs is None:
            raise FileNotFoundError(
                "Script documentation (effects.log / triggers.log) not found or unreadable."
            )

    resolved_ctx = context
    if resolved_ctx is None:
        if game_dir is None and snapshot_zip is None:
            raise ValueError("Provide context or one of game_dir or snapshot_zip.")
        resolved_ctx = ensure_vanilla_context(
            resolved_docs,
            game_dir=game_dir,
            snapshot_zip=snapshot_zip,
            cache_dir=cache_dir,
            version=version,
            read_only=read_only,
        )

    extra_effects: set[str] = set(resolved_ctx.vanilla_scripted_effects)
    extra_triggers: set[str] = set(resolved_ctx.vanilla_scripted_triggers)
    inline_scripts: dict[str, str] = dict(resolved_ctx.inline_scripts)

    for extra_dir in extra_mod_dirs:
        extra_path = Path(extra_dir)
        if not extra_path.is_dir():
            continue
        e_eff, e_trig, e_inlines = _collect_scripted_defs_from_files(
            _iter_dir_txt_files(extra_path)
        )
        extra_effects.update(e_eff)
        extra_triggers.update(e_trig)
        inline_scripts.update(e_inlines)

    mod_files = list(_iter_dir_txt_files(mod_path))
    m_eff, m_trig, m_inlines = _collect_scripted_defs_from_files(mod_files)
    extra_effects.update(m_eff)
    extra_triggers.update(m_trig)
    inline_scripts.update(m_inlines)

    known = _build_known_names(resolved_docs, extra_effects, extra_triggers)
    findings, _, _ = _check_mod_files(
        mod_files,
        context=resolved_ctx,
        known=known,
        inline_scripts=inline_scripts,
        mod_name=mod_path.name,
        registry_id="",
    )
    return _sort_findings(findings)


def analyze_playset_script_docs(
    world_index: WorldIndex,
    *,
    playset_slug: str | None,
    game_dir: Path | None,
    user_dir: Path | None,
    cache_dir: Path | None,
    read_only: bool,
    display_game_version: str | None,
    installed_game_version: str | None,
) -> ScriptDocReport:
    """Scan all active mods in ``world_index`` against Stellaris script documentation."""
    started = time.monotonic()
    vanilla_ok = game_dir is not None and Path(game_dir).is_dir()
    docs = load_script_docs(user_dir=user_dir, game_dir=game_dir)
    docs_ok = docs is not None
    docs_stale = bool(docs.is_stale) if docs is not None else False
    docs_source = docs.source_label if docs is not None else None

    resolved_installed = installed_game_version
    if not resolved_installed and vanilla_ok:
        resolved_installed = _resolve_installed_version(game_dir, None, None) or None

    if not vanilla_ok or not docs_ok or docs is None:
        return make_unscanned_report(
            docs_available=docs_ok,
            docs_stale=docs_stale,
            vanilla_available=vanilla_ok,
            docs_source=docs_source,
            playset_slug=playset_slug,
            game_version=display_game_version,
            installed_game_version=resolved_installed,
        )

    context = ensure_vanilla_context(
        docs,
        game_dir=game_dir,
        cache_dir=cache_dir,
        version=resolved_installed,
        read_only=read_only,
    )

    # Harvest vanilla + enabled-mod scripted effect/trigger names from winning_objects
    extra_effects: set[str] = set(context.vanilla_scripted_effects)
    extra_triggers: set[str] = set(context.vanilla_scripted_triggers)
    for category, obj_id in world_index.winning_objects:
        if category == "common/scripted_effects":
            extra_effects.add(obj_id)
        elif category == "common/scripted_triggers":
            extra_triggers.add(obj_id)

    known = _build_known_names(docs, extra_effects, extra_triggers)

    layer_by_idx = {layer.layer_index: layer for layer in world_index.layers}
    inline_scripts: dict[str, str] = dict(context.inline_scripts)
    mod_file_entries: dict[int, list[tuple[str, str]]] = {}
    skipped_files = 0

    # Partition active mod files: overlay inline_scripts and queue script files per mod
    for relpath, (layer_idx, fe) in sorted(world_index.active_files.items()):
        if layer_idx <= 0:
            continue
        layer = layer_by_idx.get(layer_idx)
        if layer is None:
            continue
        lower = relpath.lower()
        if lower.startswith("common/inline_scripts/") and lower.endswith(".txt"):
            try:
                raw = read_layer_bytes(layer, fe.display_path)
            except (OSError, zipfile.BadZipFile, RuntimeError):
                skipped_files += 1
                continue
            name = _normalize_inline_script_name(fe.display_path)
            if name:
                inline_scripts[name] = raw.decode("utf-8-sig", errors="replace")
            continue

        if _file_start(lower) is None:
            continue
        mod_file_entries.setdefault(layer_idx, []).append((relpath, fe.display_path))

    all_findings: list[ScriptDocFinding] = []
    scanned_files = 0
    scanned_mods = 0

    for layer_idx in sorted(mod_file_entries):
        layer = layer_by_idx.get(layer_idx)
        if layer is None:
            continue
        scanned_mods += 1
        loaded_files: list[tuple[str, bytes]] = []
        for _relpath, display_path in mod_file_entries[layer_idx]:
            try:
                raw = read_layer_bytes(layer, display_path)
            except (OSError, zipfile.BadZipFile, RuntimeError):
                skipped_files += 1
                continue
            loaded_files.append((display_path, raw))

        mod_findings, mod_scanned, mod_skipped = _check_mod_files(
            loaded_files,
            context=context,
            known=known,
            inline_scripts=inline_scripts,
            mod_name=layer.mod_name,
            registry_id=layer.registry_id,
        )
        all_findings.extend(mod_findings)
        scanned_files += mod_scanned
        skipped_files += mod_skipped

    sorted_findings = _sort_findings(all_findings)
    summary = _empty_summary()
    summary["total"] = len(sorted_findings)
    for finding in sorted_findings:
        summary[finding.kind] += 1
        if finding.uncertain:
            summary["uncertain"] += 1
        else:
            summary["certain"] += 1

    truncated = len(sorted_findings) > MAX_REPORT_FINDINGS
    capped = _cap_findings(sorted_findings, MAX_REPORT_FINDINGS)
    elapsed_ms = max(0, int((time.monotonic() - started) * 1000))

    return ScriptDocReport(
        scanned=True,
        docs_available=True,
        docs_stale=docs_stale,
        vanilla_available=True,
        docs_source=docs_source,
        playset_slug=playset_slug,
        game_version=display_game_version,
        installed_game_version=resolved_installed,
        generated_at=_utc_now_iso(),
        elapsed_ms=elapsed_ms,
        scanned_mod_count=scanned_mods,
        scanned_file_count=scanned_files,
        skipped_file_count=skipped_files,
        truncated=truncated,
        total_findings=len(sorted_findings),
        summary=summary,
        findings=capped,
    )
