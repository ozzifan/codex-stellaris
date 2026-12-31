"""On-demand static script breakage and reference impact analyzer."""

from __future__ import annotations

import hashlib
import posixpath
import time
from collections import defaultdict, deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from stellaris_codex.formats.clausewitz import _Token, _find_matching_rbrace, _tokenize_clausewitz
from stellaris_codex.index.cache import _CLAUSEWITZ_ROOTS
from stellaris_codex.index.resolver import (
    WorldIndex,
    _basename_bytes,
    read_layer_lines,
)
from stellaris_codex.index.rules import FIRST_WINS_RULES, lookup_folder_rule
from stellaris_codex.model.types import ConflictRecord, ProvenanceEntry
from stellaris_codex.validate.script_check import (
    ScriptNode,
    _expand_inline_scripts,
    _normalize_inline_script_name,
    _render_node_block,
    build_script_tree,
)

_MAX_FINDINGS = 500
_MAX_SAMPLE_CALL_SITES = 5
_MAX_GROUP_SYMBOLS = 20

# Comment above a call to a script that is only there for other mods to supply
_PLACEHOLDER_COMMENT = "compatibility with other mods"

_SKIP_LITERALS = frozenset({
    "yes",
    "no",
    "none",
    "all",
    "or",
    "nor",
    "and",
    "not",
    "random_common",
    "all_negative",
})

_TYPED_REF_KEYS: dict[str, str] = {
    "has_technology": "common/technology",
    "give_technology": "common/technology",
    "has_building": "common/buildings",
    "add_building": "common/buildings",
    "has_civic": "common/governments/civics",
    "has_valid_civic": "common/governments/civics",
    "has_trait": "common/traits",
    "add_trait": "common/traits",
    "remove_trait": "common/traits",
    "has_tradition": "common/traditions",
    "has_ascension_perk": "common/ascension_perks",
    "has_edict": "common/edicts",
    "has_district": "common/districts",
}

_SEVERITY_RANK: dict[str, int] = {
    "error": 0,
    "warning": 1,
    "info": 2,
}


@dataclass(frozen=True)
class ScriptCallSite:
    relpath: str
    line: int
    context: str


@dataclass(frozen=True)
class ScriptImpactFinding:
    finding_id: str
    kind: Literal["missing_reference", "broken_reference", "dropped_producer", "overridden_dependency"]
    severity: Literal["error", "warning", "info"]
    tier: Literal["file", "object", "script"]
    rule: str
    affected_layer: int
    affected_mod: str
    affected_registry_id: str
    winning_layer: int
    winning_mod: str
    winning_registry_id: str
    category: str
    symbol: str
    conflict_id: str | None
    source_relpath: str
    title: str
    detail: str
    call_site_count: int
    sample_call_sites: list[ScriptCallSite]


@dataclass(frozen=True)
class OverrideImpactGroup:
    affected_registry_id: str
    affected_mod: str
    winning_registry_id: str
    winning_mod: str
    finding_count: int
    symbols: list[str]


@dataclass
class ScriptImpactReport:
    scanned: bool
    playset_slug: str | None
    generated_at: str
    elapsed_ms: int
    affected_mod_count: int
    scanned_file_count: int
    truncated: bool
    total_findings: int
    summary: dict[str, int]
    override_groups: list[OverrideImpactGroup]
    findings: list[ScriptImpactFinding]
    all_findings: tuple[ScriptImpactFinding, ...] = field(default=(), repr=False)


def unscanned_script_impact_report(playset_slug: str | None) -> ScriptImpactReport:
    """The empty report shown before the first scan."""
    return ScriptImpactReport(
        scanned=False,
        playset_slug=playset_slug,
        generated_at="",
        elapsed_ms=0,
        affected_mod_count=0,
        scanned_file_count=0,
        truncated=False,
        total_findings=0,
        summary={
            "total": 0,
            "errors": 0,
            "warnings": 0,
            "infos": 0,
            "missing_reference": 0,
            "broken_reference": 0,
            "dropped_producer": 0,
            "overridden_dependency": 0,
        },
        override_groups=[],
        findings=[],
    )


def _finding_id(
    kind: str,
    affected_registry_id: str,
    winning_registry_id: str,
    category: str,
    symbol: str,
) -> str:
    raw = f"{kind}:{affected_registry_id}:{winning_registry_id}:{category}:{symbol}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _should_skip_token(val: str) -> bool:
    return not val or "$" in val or val.startswith("@") or val.lower() in _SKIP_LITERALS


def _is_excluded_relpath(relpath: str) -> bool:
    norm = relpath.replace("\\", "/").lstrip("/").lower()
    return norm.startswith("localisation/") or norm.startswith("common/inline_scripts/")


def _is_event_key(key: str) -> bool:
    low = key.lower()
    return low == "event" or low.endswith("_event")


def _extract_child_scalar(
    tokens: list[_Token],
    lbrace_idx: int,
    rbrace_idx: int,
    target_key: str,
) -> tuple[str, int] | None:
    """Find a direct child `target_key = <value>` inside `{ ... }`."""
    depth = 0
    i = lbrace_idx + 1
    while i < rbrace_idx:
        tok = tokens[i]
        if tok.kind == "LBRACE":
            depth += 1
            i += 1
            continue
        if tok.kind == "RBRACE":
            depth -= 1
            i += 1
            continue
        if (
            depth == 0
            and tok.kind in ("ATOM", "QSTR")
            and tok.value.lower() == target_key
            and i + 2 < rbrace_idx
            and tokens[i + 1].kind == "OP"
            and tokens[i + 2].kind in ("ATOM", "QSTR")
        ):
            return tokens[i + 2].value, tokens[i + 2].line
        i += 1
    return None


def _code_in_parameters(nodes: list[ScriptNode]) -> list[ScriptNode]:
    """Parse script passed as quoted text to an `inline_script` (`code = "if = { ... }"`).

    The called script may pick a target whose name is only known in the game, so the
    code can be out of reach for `_expand_inline_scripts`.
    """
    found: list[ScriptNode] = []
    stack = list(nodes)
    while stack:
        node = stack.pop()
        if (node.key or "").lower() == "inline_script":
            for kid in node.kids or ():
                if kid.value is not None and "{" in kid.value:
                    code = build_script_tree(kid.value.replace('\\"', '"'))
                    found.extend(code)
                    stack.extend(code)
        else:
            stack.extend(node.kids or ())
    return found


class _ScanCache:
    """Per-scan in-memory cache of decoded file text, lines, and tokens."""

    def __init__(self, world_index: WorldIndex) -> None:
        self._layer_by_idx = {layer.layer_index: layer for layer in world_index.layers}
        self._text: dict[tuple[int, str], str] = {}
        self._lines: dict[tuple[int, str], list[str]] = {}
        self._tokens: dict[tuple[int, str], list[_Token]] = {}

    def get_text(self, layer_idx: int, relpath: str) -> str:
        norm = relpath.replace("\\", "/").lstrip("/").lower()
        key = (layer_idx, norm)
        cached = self._text.get(key)
        if cached is not None:
            return cached
        layer = self._layer_by_idx.get(layer_idx)
        if layer is None:
            text = ""
        else:
            try:
                text = read_layer_lines(layer, relpath, None, None)
            except (FileNotFoundError, OSError, KeyError):
                text = ""
        self._text[key] = text
        return text

    def get_lines(self, layer_idx: int, relpath: str) -> list[str]:
        norm = relpath.replace("\\", "/").lstrip("/").lower()
        key = (layer_idx, norm)
        cached = self._lines.get(key)
        if cached is not None:
            return cached
        lines = self.get_text(layer_idx, relpath).splitlines()
        self._lines[key] = lines
        return lines

    def get_tokens(self, layer_idx: int, relpath: str) -> list[_Token]:
        norm = relpath.replace("\\", "/").lstrip("/").lower()
        key = (layer_idx, norm)
        cached = self._tokens.get(key)
        if cached is not None:
            return cached
        tokens, _ = _tokenize_clausewitz(self.get_text(layer_idx, relpath))
        self._tokens[key] = tokens
        return tokens

    def get_block_tokens(
        self,
        layer_idx: int,
        relpath: str,
        start_line: int | None,
        end_line: int | None,
    ) -> list[_Token]:
        tokens = self.get_tokens(layer_idx, relpath)
        if start_line is None or end_line is None:
            return tokens
        return [tok for tok in tokens if start_line <= tok.line <= end_line]

    def get_expanded_block_tokens(
        self,
        layer_idx: int,
        relpath: str,
        start_line: int | None,
        end_line: int | None,
        inline_scripts: dict[str, str],
    ) -> list[_Token]:
        """Like `get_block_tokens`, with `inline_script` calls replaced by what they hold."""
        tokens = self.get_block_tokens(layer_idx, relpath, start_line, end_line)
        if not any(tok.value.lower() == "inline_script" for tok in tokens):
            return tokens
        lines = self.get_lines(layer_idx, relpath)
        if start_line is not None and end_line is not None:
            lines = lines[start_line - 1 : end_line]
        try:
            nodes = build_script_tree("\n".join(lines))
            nodes = _expand_inline_scripts(nodes + _code_in_parameters(nodes), inline_scripts)
        except (ValueError, RecursionError):
            return tokens
        expanded, _ = _tokenize_clausewitz(_render_node_block(nodes))
        return expanded

    def is_placeholder_call(self, layer_idx: int, relpath: str, line: int) -> bool:
        """Whether the comment directly above ``line`` calls the script a placeholder."""
        lines = self.get_lines(layer_idx, relpath)
        above = lines[line - 2].strip() if 2 <= line <= len(lines) + 1 else ""
        return above.startswith("#") and _PLACEHOLDER_COMMENT in above.lower()

    def make_call_site(self, layer_idx: int, relpath: str, line: int) -> ScriptCallSite:
        lines = self.get_lines(layer_idx, relpath)
        context = lines[line - 1].strip()[:160] if 1 <= line <= len(lines) else ""
        return ScriptCallSite(relpath=relpath, line=line, context=context)


@dataclass
class _LayerSurvivingRefs:
    typed_refs: dict[tuple[str, str], list[ScriptCallSite]]
    atom_calls: dict[str, list[ScriptCallSite]]
    flag_consumers: dict[str, list[ScriptCallSite]]
    var_consumers: dict[str, list[ScriptCallSite]]
    tech_calls: dict[str, list[ScriptCallSite]]
    surviving_producers: set[tuple[str, str]] = field(default_factory=set)


def _scan_file_references(
    cache: _ScanCache,
    layer_idx: int,
    relpath: str,
    refs: _LayerSurvivingRefs,
    overridden_ranges: list[tuple[int, int]] = (),
    truncated_from_line: int | None = None,
) -> list[tuple[str, int]]:
    """Scan a single `.txt` file for references, consumers, surviving producers, and `inline_script` calls."""
    tokens = cache.get_tokens(layer_idx, relpath)
    if truncated_from_line is not None:
        tokens = [t for t in tokens if t.line < truncated_from_line]
    if overridden_ranges:
        surviving_tokens = [
            t for t in tokens if not any(s <= t.line <= e for s, e in overridden_ranges)
        ]
    else:
        surviving_tokens = tokens
    refs.surviving_producers.update(_extract_producers(surviving_tokens).keys())
    n = len(tokens)
    inline_calls: list[tuple[str, int]] = []

    i = 0
    while i < n:
        tok = tokens[i]
        if tok.kind not in ("ATOM", "QSTR") or i + 2 >= n or tokens[i + 1].kind != "OP":
            i += 1
            continue

        key_raw = tok.value
        key_low = key_raw.lower()
        val_tok = tokens[i + 2]

        if key_low == "inline_script":
            if val_tok.kind in ("ATOM", "QSTR"):
                if not _should_skip_token(val_tok.value):
                    inline_calls.append((val_tok.value, val_tok.line))
                i += 3
                continue
            if val_tok.kind == "LBRACE":
                rbrace_idx, _ = _find_matching_rbrace(tokens, i + 2)
                found = _extract_child_scalar(tokens, i + 2, rbrace_idx, "script")
                if found is not None and not _should_skip_token(found[0]):
                    inline_calls.append(found)
                # Continue scanning inside block for nested refs
                i += 3
                continue

        if key_low == "prerequisites" and val_tok.kind == "LBRACE":
            rbrace_idx, _ = _find_matching_rbrace(tokens, i + 2)
            j = i + 3
            while j < rbrace_idx:
                inner = tokens[j]
                if inner.kind in ("ATOM", "QSTR") and (j + 1 >= rbrace_idx or tokens[j + 1].kind != "OP"):
                    if not _should_skip_token(inner.value):
                        site = cache.make_call_site(layer_idx, relpath, inner.line)
                        refs.typed_refs[("common/technology", inner.value)].append(site)
                        refs.tech_calls[inner.value].append(site)
                j += 1
            i = rbrace_idx + 1
            continue

        if key_low == "give_technology":
            if val_tok.kind in ("ATOM", "QSTR"):
                if not _should_skip_token(val_tok.value):
                    site = cache.make_call_site(layer_idx, relpath, val_tok.line)
                    refs.typed_refs[("common/technology", val_tok.value)].append(site)
                    refs.tech_calls[val_tok.value].append(site)
                i += 3
                continue
            if val_tok.kind == "LBRACE":
                rbrace_idx, _ = _find_matching_rbrace(tokens, i + 2)
                found = _extract_child_scalar(tokens, i + 2, rbrace_idx, "tech")
                if found is not None and not _should_skip_token(found[0]):
                    site = cache.make_call_site(layer_idx, relpath, found[1])
                    refs.typed_refs[("common/technology", found[0])].append(site)
                    refs.tech_calls[found[0]].append(site)
                i += 3
                continue

        if key_low in _TYPED_REF_KEYS:
            if val_tok.kind in ("ATOM", "QSTR") and not _should_skip_token(val_tok.value):
                cat = _TYPED_REF_KEYS[key_low]
                site = cache.make_call_site(layer_idx, relpath, val_tok.line)
                refs.typed_refs[(cat, val_tok.value)].append(site)
                if cat == "common/technology":
                    refs.tech_calls[val_tok.value].append(site)
            i += 3
            continue

        if _is_event_key(key_raw) and val_tok.kind == "LBRACE":
            rbrace_idx, _ = _find_matching_rbrace(tokens, i + 2)
            found = _extract_child_scalar(tokens, i + 2, rbrace_idx, "id")
            if found is not None and not _should_skip_token(found[0]):
                site = cache.make_call_site(layer_idx, relpath, found[1])
                refs.typed_refs[("events", found[0])].append(site)
            i += 3
            continue

        if key_low.startswith("has_") and key_low.endswith("_flag"):
            if val_tok.kind in ("ATOM", "QSTR"):
                if not _should_skip_token(val_tok.value):
                    refs.flag_consumers[val_tok.value].append(
                        cache.make_call_site(layer_idx, relpath, val_tok.line)
                    )
                i += 3
                continue
            if val_tok.kind == "LBRACE":
                rbrace_idx, _ = _find_matching_rbrace(tokens, i + 2)
                found = _extract_child_scalar(tokens, i + 2, rbrace_idx, "flag")
                if found is not None and not _should_skip_token(found[0]):
                    refs.flag_consumers[found[0]].append(
                        cache.make_call_site(layer_idx, relpath, found[1])
                    )
                i += 3
                continue

        if key_low == "is_variable_set" and val_tok.kind in ("ATOM", "QSTR"):
            if not _should_skip_token(val_tok.value):
                refs.var_consumers[val_tok.value].append(
                    cache.make_call_site(layer_idx, relpath, val_tok.line)
                )
            i += 3
            continue

        if key_low == "check_variable" and val_tok.kind == "LBRACE":
            rbrace_idx, _ = _find_matching_rbrace(tokens, i + 2)
            found = _extract_child_scalar(tokens, i + 2, rbrace_idx, "which")
            if found is not None and not _should_skip_token(found[0]):
                refs.var_consumers[found[0]].append(
                    cache.make_call_site(layer_idx, relpath, found[1])
                )
            i += 3
            continue

        # Direct scripted_trigger / scripted_effect call candidate: ATOM = yes|no or ATOM = { ... }
        if (
            tok.kind == "ATOM"
            and not _should_skip_token(key_raw)
            and (
                (val_tok.kind == "ATOM" and val_tok.value.lower() in ("yes", "no"))
                or val_tok.kind == "LBRACE"
            )
        ):
            refs.atom_calls[key_raw].append(
                cache.make_call_site(layer_idx, relpath, tok.line)
            )

        i += 1

    return inline_calls


def _extract_producers(tokens: list[_Token]) -> dict[tuple[str, str], int]:
    """Extract direct flag, variable, and chained event producers from a token slice."""
    producers: dict[tuple[str, str], int] = {}
    n = len(tokens)
    i = 0
    while i < n:
        tok = tokens[i]
        if tok.kind not in ("ATOM", "QSTR") or i + 2 >= n or tokens[i + 1].kind != "OP":
            i += 1
            continue
        key_raw = tok.value
        key_low = key_raw.lower()
        val_tok = tokens[i + 2]

        if key_low.startswith("set_") and key_low.endswith("_flag"):
            if val_tok.kind in ("ATOM", "QSTR"):
                if not _should_skip_token(val_tok.value):
                    producers.setdefault(("flag", val_tok.value), val_tok.line)
                i += 3
                continue
            if val_tok.kind == "LBRACE":
                rbrace_idx, _ = _find_matching_rbrace(tokens, i + 2)
                found = _extract_child_scalar(tokens, i + 2, rbrace_idx, "flag")
                if found is not None and not _should_skip_token(found[0]):
                    producers.setdefault(("flag", found[0]), found[1])
                i += 3
                continue

        if key_low in ("set_variable", "change_variable") and val_tok.kind == "LBRACE":
            rbrace_idx, _ = _find_matching_rbrace(tokens, i + 2)
            found = _extract_child_scalar(tokens, i + 2, rbrace_idx, "which")
            if found is not None and not _should_skip_token(found[0]):
                producers.setdefault(("var", found[0]), found[1])
            i += 3
            continue

        if _is_event_key(key_raw) and val_tok.kind == "LBRACE":
            rbrace_idx, _ = _find_matching_rbrace(tokens, i + 2)
            found = _extract_child_scalar(tokens, i + 2, rbrace_idx, "id")
            if found is not None and not _should_skip_token(found[0]):
                producers.setdefault(("event", found[0]), found[1])
            i += 3
            continue

        i += 1

    return producers


def _select_strongest_loser(
    entries: list[ProvenanceEntry],
    rule: str,
    layer_by_idx: dict[int, object],
) -> ProvenanceEntry:
    """Deterministically pick a mod's strongest losing entry using folder precedence."""
    def _key(entry: ProvenanceEntry) -> tuple[bytes, int]:
        layer = layer_by_idx.get(entry.layer_index)
        fe = layer.manifest.files.get(entry.relpath.lower()) if layer is not None else None
        bname = _basename_bytes(fe) if fe is not None else posixpath.basename(entry.relpath).encode("utf-8")
        if rule in FIRST_WINS_RULES:
            return (bname, -entry.layer_index)
        return (bname, entry.layer_index)

    if rule in FIRST_WINS_RULES:
        return min(entries, key=_key)
    return max(entries, key=_key)


def _build_override_groups(findings: list[ScriptImpactFinding]) -> list[OverrideImpactGroup]:
    grouped: dict[tuple[str, str, str, str], list[str]] = defaultdict(list)
    seen_syms: dict[tuple[str, str, str, str], set[str]] = defaultdict(set)
    counts: dict[tuple[str, str, str, str], int] = defaultdict(int)

    for f in findings:
        if f.kind != "overridden_dependency":
            continue
        gk = (f.affected_registry_id, f.affected_mod, f.winning_registry_id, f.winning_mod)
        counts[gk] += 1
        if f.symbol not in seen_syms[gk] and len(grouped[gk]) < _MAX_GROUP_SYMBOLS:
            seen_syms[gk].add(f.symbol)
            grouped[gk].append(f.symbol)

    groups = [
        OverrideImpactGroup(
            affected_registry_id=gk[0],
            affected_mod=gk[1],
            winning_registry_id=gk[2],
            winning_mod=gk[3],
            finding_count=counts[gk],
            symbols=syms,
        )
        for gk, syms in grouped.items()
    ]
    groups.sort(key=lambda g: (-g.finding_count, g.affected_mod, g.winning_mod))
    return groups


def analyze_script_impact(
    world_index: WorldIndex,
    playset_slug: str | None = None,
) -> ScriptImpactReport:
    """Analyze active mod scripts and conflicts for static breakage and overrides."""
    t0 = time.perf_counter()
    cache = _ScanCache(world_index)
    layer_by_idx = {layer.layer_index: layer for layer in world_index.layers}

    vanilla_objects: set[tuple[str, str]] = set()
    vanilla_layer = layer_by_idx.get(0)
    if vanilla_layer is not None:
        for v_rel, v_fe in vanilla_layer.manifest.files.items():
            if not v_fe.objects or _is_excluded_relpath(v_rel):
                continue
            v_cat, _ = lookup_folder_rule(v_rel)
            for v_obj in v_fe.objects:
                vanilla_objects.add((v_cat, v_obj.object_id))

    # 1. Scan active mod `.txt` files under `_CLAUSEWITZ_ROOTS` with BFS for `common/inline_scripts/`
    layer_refs: dict[int, _LayerSurvivingRefs] = defaultdict(
        lambda: _LayerSurvivingRefs(
            typed_refs=defaultdict(list),
            atom_calls=defaultdict(list),
            flag_consumers=defaultdict(list),
            var_consumers=defaultdict(list),
            tech_calls=defaultdict(list),
        )
    )
    missing_inline_sites: dict[tuple[int, str], list[ScriptCallSite]] = defaultdict(list)

    bfs_queue: deque[tuple[int, str]] = deque()
    visited_files: set[str] = set()
    scanned_file_count = 0

    for relpath, (layer_idx, fe) in sorted(world_index.active_files.items()):
        if layer_idx <= 0:
            continue
        if not relpath.endswith(".txt") or not relpath.startswith(_CLAUSEWITZ_ROOTS):
            continue
        if relpath.startswith("common/inline_scripts/"):
            continue
        visited_files.add(relpath)
        bfs_queue.append((layer_idx, fe.display_path))

    overridden_line_ranges: dict[tuple[int, str], list[tuple[int, int]]] = defaultdict(list)
    for conflict in world_index.conflicts:
        if conflict.tier != "object":
            continue
        for entry in conflict.timeline:
            if (
                entry.layer_index > 0
                and entry.status == "overridden"
                and entry.start_line is not None
                and entry.end_line is not None
            ):
                overridden_line_ranges[(entry.layer_index, entry.relpath.replace("\\", "/").lstrip("/").lower())].append(
                    (entry.start_line, entry.end_line)
                )

    truncated_cutoffs: dict[tuple[int, str], int] = {}
    for rec in world_index.truncated_files:
        if rec.truncated_layer > 0:
            key = (rec.truncated_layer, rec.truncated_relpath.replace("\\", "/").lstrip("/").lower())
            prev = truncated_cutoffs.get(key)
            if prev is None or rec.trigger_line < prev:
                truncated_cutoffs[key] = rec.trigger_line

    while bfs_queue:
        cur_layer_idx, cur_display_path = bfs_queue.popleft()
        scanned_file_count += 1
        refs = layer_refs[cur_layer_idx]
        cur_norm = cur_display_path.replace("\\", "/").lstrip("/").lower()
        inline_calls = _scan_file_references(
            cache,
            cur_layer_idx,
            cur_display_path,
            refs,
            overridden_line_ranges.get((cur_layer_idx, cur_norm), ()),
            truncated_from_line=truncated_cutoffs.get((cur_layer_idx, cur_norm)),
        )

        for raw_inline, line_no in inline_calls:
            norm_inline = raw_inline.replace("\\", "/").strip("/").lower()
            if norm_inline.endswith(".txt"):
                norm_inline = norm_inline[:-4]
            target_rel = f"common/inline_scripts/{norm_inline}.txt"

            active_target = world_index.active_files.get(target_rel)
            if active_target is not None:
                if target_rel not in visited_files:
                    visited_files.add(target_rel)
                    t_layer_idx, t_fe = active_target
                    bfs_queue.append((t_layer_idx, t_fe.display_path))
            elif cur_layer_idx > 0 and not cache.is_placeholder_call(cur_layer_idx, cur_display_path, line_no):
                missing_inline_sites[(cur_layer_idx, norm_inline)].append(
                    cache.make_call_site(cur_layer_idx, cur_display_path, line_no)
                )

    inline_scripts = {
        _normalize_inline_script_name(relpath): cache.get_text(layer_idx, fe.display_path)
        for relpath, (layer_idx, fe) in world_index.active_files.items()
        if relpath.startswith("common/inline_scripts/") and relpath.endswith(".txt")
    }

    all_findings: list[ScriptImpactFinding] = []
    broken_tech_keys: set[tuple[str, str, str]] = set()
    seen_finding_ids: set[str] = set()

    def _add_finding(finding: ScriptImpactFinding) -> None:
        if finding.finding_id in seen_finding_ids:
            return
        seen_finding_ids.add(finding.finding_id)
        all_findings.append(finding)

    # 2. Tier-1 shadowed files: `broken_reference` and Tier-1 `dropped_producer`
    for conflict in world_index.conflicts:
        if conflict.tier != "file" or conflict.identical:
            continue
        if _is_excluded_relpath(conflict.key):
            continue
        if not conflict.key.endswith(".txt") or not conflict.key.startswith(_CLAUSEWITZ_ROOTS):
            continue

        winner_entry = next((e for e in conflict.timeline if e.layer_index == conflict.winner_layer), None)
        if winner_entry is None:
            continue

        for entry in conflict.timeline:
            if entry.layer_index <= 0 or entry.layer_index == conflict.winner_layer:
                continue
            if entry.status not in ("shadowed_by_file", "suppressed_by_replace_path"):
                continue

            loser_layer = layer_by_idx.get(entry.layer_index)
            if loser_layer is None:
                continue
            loser_fe = loser_layer.manifest.files.get(entry.relpath.lower())
            if loser_fe is None or not loser_fe.objects:
                continue

            refs = layer_refs.get(entry.layer_index)
            if refs is None:
                continue

            obj_category, _ = lookup_folder_rule(entry.relpath)

            for obj in loser_fe.objects:
                if obj.object_id == "inline_script":
                    continue
                win_obj = world_index.winning_objects.get((obj_category, obj.object_id))

                if win_obj is None:
                    # `broken_reference` candidate
                    sites: list[ScriptCallSite] = []
                    sites.extend(refs.typed_refs.get((obj_category, obj.object_id), []))
                    if obj_category in ("common/scripted_triggers", "common/scripted_effects"):
                        sites.extend(refs.atom_calls.get(obj.object_id, []))
                    if not sites:
                        continue

                    fid = _finding_id(
                        "broken_reference",
                        entry.registry_id,
                        winner_entry.registry_id,
                        obj_category,
                        obj.object_id,
                    )
                    if obj_category == "common/technology":
                        broken_tech_keys.add((entry.registry_id, obj_category, obj.object_id))

                    _add_finding(
                        ScriptImpactFinding(
                            finding_id=fid,
                            kind="broken_reference",
                            severity="error",
                            tier="file",
                            rule=conflict.rule,
                            affected_layer=entry.layer_index,
                            affected_mod=entry.mod_name,
                            affected_registry_id=entry.registry_id,
                            winning_layer=winner_entry.layer_index,
                            winning_mod=winner_entry.mod_name,
                            winning_registry_id=winner_entry.registry_id,
                            category=obj_category,
                            symbol=obj.object_id,
                            conflict_id=conflict.conflict_id,
                            source_relpath=entry.relpath,
                            title=f"Shadowed {obj.object_id} still referenced by {entry.mod_name}",
                            detail=(
                                f"'{obj.object_id}' ({obj_category}) was defined in '{entry.relpath}' "
                                f"from {entry.mod_name}, shadowed by {winner_entry.mod_name} "
                                f"({conflict.rule}), and is absent from active winning objects."
                            ),
                            call_site_count=len(sites),
                            sample_call_sites=sites[:_MAX_SAMPLE_CALL_SITES],
                        )
                    )
                elif win_obj.winner_layer > 0 and win_obj.winner_layer != entry.layer_index:
                    # Tier-1 `dropped_producer` candidate
                    losing_tokens = cache.get_block_tokens(
                        entry.layer_index, entry.relpath, obj.start_line, obj.end_line
                    )
                    winning_tokens = cache.get_expanded_block_tokens(
                        win_obj.winner_layer,
                        win_obj.relpath,
                        win_obj.start_line,
                        win_obj.end_line,
                        inline_scripts,
                    )
                    _emit_dropped_producers(
                        losing_tokens=losing_tokens,
                        winning_tokens=winning_tokens,
                        refs=refs,
                        world_index=world_index,
                        tier="file",
                        conflict=conflict,
                        affected_entry=entry,
                        winning_layer=win_obj.winner_layer,
                        winning_mod=win_obj.winner_mod,
                        winning_registry_id=win_obj.winner_registry_id,
                        object_id=obj.object_id,
                        add_finding=_add_finding,
                    )

    # 3. Tier-2 object conflicts: `dropped_producer` and `overridden_dependency`
    for conflict in world_index.conflicts:
        if conflict.tier != "object" or conflict.identical:
            continue
        if conflict.rule in ("MERGE", "DUPL"):
            continue
        if _is_excluded_relpath(conflict.category + "/"):
            continue
        if conflict.winner_layer <= 0:
            continue

        winner_entry = next(
            (e for e in conflict.timeline if e.status == "winner" and e.layer_index == conflict.winner_layer),
            None,
        )
        if winner_entry is None:
            continue

        has_vanilla = any(e.layer_index == 0 for e in conflict.timeline) or (
            (conflict.category, conflict.key) in vanilla_objects
        )
        losing_by_layer: dict[int, list[ProvenanceEntry]] = defaultdict(list)
        for e in conflict.timeline:
            if e.status == "overridden" and e.layer_index > 0 and e.layer_index != conflict.winner_layer:
                losing_by_layer[e.layer_index].append(e)

        winning_tokens = cache.get_expanded_block_tokens(
            winner_entry.layer_index,
            winner_entry.relpath,
            winner_entry.start_line,
            winner_entry.end_line,
            inline_scripts,
        )

        for affected_layer_idx, mod_entries in losing_by_layer.items():
            refs = layer_refs.get(affected_layer_idx)
            if refs is None:
                continue

            best_loser = _select_strongest_loser(mod_entries, conflict.rule, layer_by_idx)
            losing_tokens = cache.get_block_tokens(
                best_loser.layer_index,
                best_loser.relpath,
                best_loser.start_line,
                best_loser.end_line,
            )

            _emit_dropped_producers(
                losing_tokens=losing_tokens,
                winning_tokens=winning_tokens,
                refs=refs,
                world_index=world_index,
                tier="object",
                conflict=conflict,
                affected_entry=best_loser,
                winning_layer=winner_entry.layer_index,
                winning_mod=winner_entry.mod_name,
                winning_registry_id=winner_entry.registry_id,
                object_id=conflict.key,
                add_finding=_add_finding,
            )

            if not has_vanilla:
                sites: list[ScriptCallSite] = []
                sites.extend(refs.typed_refs.get((conflict.category, conflict.key), []))
                if conflict.category in ("common/scripted_triggers", "common/scripted_effects"):
                    sites.extend(refs.atom_calls.get(conflict.key, []))
                if sites:
                    fid = _finding_id(
                        "overridden_dependency",
                        best_loser.registry_id,
                        winner_entry.registry_id,
                        conflict.category,
                        conflict.key,
                    )
                    _add_finding(
                        ScriptImpactFinding(
                            finding_id=fid,
                            kind="overridden_dependency",
                            severity="info",
                            tier="object",
                            rule=conflict.rule,
                            affected_layer=best_loser.layer_index,
                            affected_mod=best_loser.mod_name,
                            affected_registry_id=best_loser.registry_id,
                            winning_layer=winner_entry.layer_index,
                            winning_mod=winner_entry.mod_name,
                            winning_registry_id=winner_entry.registry_id,
                            category=conflict.category,
                            symbol=conflict.key,
                            conflict_id=conflict.conflict_id,
                            source_relpath=best_loser.relpath,
                            title=f"{conflict.key} overridden by {winner_entry.mod_name}",
                            detail=(
                                f"'{conflict.key}' ({conflict.category}) from {best_loser.mod_name} "
                                f"is overridden by {winner_entry.mod_name} ({conflict.rule}) "
                                f"while still referenced by {best_loser.mod_name}."
                            ),
                            call_site_count=len(sites),
                            sample_call_sites=sites[:_MAX_SAMPLE_CALL_SITES],
                        )
                    )

    # 4. `missing_reference` for unreachable/missing inline_script targets and missing tech IDs
    for (layer_idx, norm_inline), sites in missing_inline_sites.items():
        layer = layer_by_idx.get(layer_idx)
        if layer is None:
            continue
        fid = _finding_id(
            "missing_reference",
            layer.registry_id,
            "",
            "common/inline_scripts",
            norm_inline,
        )
        _add_finding(
            ScriptImpactFinding(
                finding_id=fid,
                kind="missing_reference",
                severity="error",
                tier="script",
                rule="MISSING_REF",
                affected_layer=layer_idx,
                affected_mod=layer.mod_name,
                affected_registry_id=layer.registry_id,
                winning_layer=0,
                winning_mod="",
                winning_registry_id="",
                category="common/inline_scripts",
                symbol=norm_inline,
                conflict_id=None,
                source_relpath=sites[0].relpath,
                title=f"Missing inline_script '{norm_inline}'",
                detail=(
                    f"Reachable script in {layer.mod_name} references "
                    f"'common/inline_scripts/{norm_inline}.txt', which does not exist in active files."
                ),
                call_site_count=len(sites),
                sample_call_sites=sites[:_MAX_SAMPLE_CALL_SITES],
            )
        )

    for layer_idx, refs in layer_refs.items():
        layer = layer_by_idx.get(layer_idx)
        if layer is None:
            continue
        for tech_id, sites in refs.tech_calls.items():
            if ("common/technology", tech_id) in world_index.winning_objects:
                continue
            if (layer.registry_id, "common/technology", tech_id) in broken_tech_keys:
                continue
            fid = _finding_id(
                "missing_reference",
                layer.registry_id,
                "",
                "common/technology",
                tech_id,
            )
            _add_finding(
                ScriptImpactFinding(
                    finding_id=fid,
                    kind="missing_reference",
                    severity="error",
                    tier="script",
                    rule="MISSING_REF",
                    affected_layer=layer_idx,
                    affected_mod=layer.mod_name,
                    affected_registry_id=layer.registry_id,
                    winning_layer=0,
                    winning_mod="",
                    winning_registry_id="",
                    category="common/technology",
                    symbol=tech_id,
                    conflict_id=None,
                    source_relpath=sites[0].relpath,
                    title=f"Missing technology '{tech_id}'",
                    detail=(
                        f"{layer.mod_name} references technology '{tech_id}', "
                        f"which is not defined in active winning objects."
                    ),
                    call_site_count=len(sites),
                    sample_call_sites=sites[:_MAX_SAMPLE_CALL_SITES],
                )
            )

    # 5. Deterministic sort, pre-cap summary & override_groups, then 500-finding cap
    all_findings.sort(
        key=lambda f: (
            _SEVERITY_RANK.get(f.severity, 99),
            -f.call_site_count,
            f.affected_mod,
            f.symbol,
            f.finding_id,
        )
    )

    total_findings = len(all_findings)
    summary = {
        "total": total_findings,
        "errors": sum(1 for f in all_findings if f.severity == "error"),
        "warnings": sum(1 for f in all_findings if f.severity == "warning"),
        "infos": sum(1 for f in all_findings if f.severity == "info"),
        "missing_reference": sum(1 for f in all_findings if f.kind == "missing_reference"),
        "broken_reference": sum(1 for f in all_findings if f.kind == "broken_reference"),
        "dropped_producer": sum(1 for f in all_findings if f.kind == "dropped_producer"),
        "overridden_dependency": sum(1 for f in all_findings if f.kind == "overridden_dependency"),
    }
    override_groups = _build_override_groups(all_findings)
    affected_mod_count = len({f.affected_registry_id for f in all_findings})

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return ScriptImpactReport(
        scanned=True,
        playset_slug=playset_slug,
        generated_at=datetime.now(timezone.utc).isoformat(),
        elapsed_ms=elapsed_ms,
        affected_mod_count=affected_mod_count,
        scanned_file_count=scanned_file_count,
        truncated=total_findings > _MAX_FINDINGS,
        total_findings=total_findings,
        summary=summary,
        override_groups=override_groups,
        findings=all_findings[:_MAX_FINDINGS],
        all_findings=tuple(all_findings),
    )


def script_impact_evidence_hash(finding: ScriptImpactFinding) -> str:
    """Compute a 16-char SHA-256 digest binding a Script Impact ignore to `finding_id` and `call_site_count`."""
    payload = f"{finding.finding_id}|{finding.call_site_count}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def overlay_script_impact_triage(
    report: ScriptImpactReport,
    ignored_map: dict[str, dict[str, Any]],
    *,
    include_ignored: bool = False,
) -> dict[str, Any]:
    """Overlay Script Impact triage ignores over pre-cap `all_findings`, backfilling under the 500 cap."""
    if not report.scanned:
        return {
            "scanned": False,
            "playset_slug": report.playset_slug,
            "generated_at": report.generated_at,
            "elapsed_ms": report.elapsed_ms,
            "affected_mod_count": report.affected_mod_count,
            "scanned_file_count": report.scanned_file_count,
            "truncated": report.truncated,
            "total_findings": report.total_findings,
            "ignored_count": 0,
            "summary": dict(report.summary),
            "override_groups": [asdict(g) for g in report.override_groups],
            "findings": [
                {**asdict(f), "ignored": False, "ignored_at": None}
                for f in report.findings
            ],
        }

    source_findings = list(report.all_findings) if report.all_findings else list(report.findings)
    annotated: list[tuple[ScriptImpactFinding, bool, dict[str, Any] | None]] = []
    active_findings: list[ScriptImpactFinding] = []
    ignored_count = 0

    for f in source_findings:
        rec = ignored_map.get(f"script_impact:{f.finding_id}")
        is_ignored = (
            rec is not None
            and rec.get("evidence_hash") == script_impact_evidence_hash(f)
        )
        annotated.append((f, is_ignored, rec))
        if is_ignored:
            ignored_count += 1
        else:
            active_findings.append(f)

    total_findings = len(active_findings)
    summary = {
        "total": total_findings,
        "errors": sum(1 for f in active_findings if f.severity == "error"),
        "warnings": sum(1 for f in active_findings if f.severity == "warning"),
        "infos": sum(1 for f in active_findings if f.severity == "info"),
        "missing_reference": sum(1 for f in active_findings if f.kind == "missing_reference"),
        "broken_reference": sum(1 for f in active_findings if f.kind == "broken_reference"),
        "dropped_producer": sum(1 for f in active_findings if f.kind == "dropped_producer"),
        "overridden_dependency": sum(1 for f in active_findings if f.kind == "overridden_dependency"),
    }
    override_groups = [asdict(g) for g in _build_override_groups(active_findings)]
    affected_mod_count = len({f.affected_registry_id for f in active_findings})

    visible_pool = annotated if include_ignored else [item for item in annotated if not item[1]]
    truncated = len(visible_pool) > _MAX_FINDINGS
    visible = visible_pool[:_MAX_FINDINGS]

    serialized_findings: list[dict[str, Any]] = []
    for f, is_ignored, rec in visible:
        item = asdict(f)
        item["ignored"] = is_ignored
        item["ignored_at"] = rec.get("ignored_at") if (is_ignored and rec is not None) else None
        serialized_findings.append(item)

    return {
        "scanned": True,
        "playset_slug": report.playset_slug,
        "generated_at": report.generated_at,
        "elapsed_ms": report.elapsed_ms,
        "affected_mod_count": affected_mod_count,
        "scanned_file_count": report.scanned_file_count,
        "truncated": truncated,
        "total_findings": total_findings,
        "ignored_count": ignored_count,
        "summary": summary,
        "override_groups": override_groups,
        "findings": serialized_findings,
    }


def _emit_dropped_producers(
    *,
    losing_tokens: list[_Token],
    winning_tokens: list[_Token],
    refs: _LayerSurvivingRefs,
    world_index: WorldIndex,
    tier: Literal["file", "object"],
    conflict: ConflictRecord,
    affected_entry: ProvenanceEntry,
    winning_layer: int,
    winning_mod: str,
    winning_registry_id: str,
    object_id: str,
    add_finding,
) -> None:
    losing_producers = _extract_producers(losing_tokens)
    winning_producers = _extract_producers(winning_tokens)

    for (prod_kind, prod_sym), prod_line in losing_producers.items():
        if (prod_kind, prod_sym) in winning_producers or (
            prod_kind in ("flag", "var") and (prod_kind, prod_sym) in refs.surviving_producers
        ):
            continue

        sites: list[ScriptCallSite] = []
        if prod_kind == "flag":
            sites = refs.flag_consumers.get(prod_sym, [])
            if not sites:
                continue
        elif prod_kind == "var":
            sites = refs.var_consumers.get(prod_sym, [])
            if not sites:
                continue
        elif prod_kind == "event":
            sites = refs.typed_refs.get(("events", prod_sym), [])
            if not sites and ("events", prod_sym) not in world_index.winning_objects:
                continue
            if not sites:
                sites = [
                    ScriptCallSite(
                        relpath=affected_entry.relpath,
                        line=prod_line,
                        context=f"{object_id} -> {prod_sym}",
                    )
                ]

        fid = _finding_id(
            "dropped_producer",
            affected_entry.registry_id,
            winning_registry_id,
            conflict.category,
            prod_sym,
        )
        add_finding(
            ScriptImpactFinding(
                finding_id=fid,
                kind="dropped_producer",
                severity="warning",
                tier=tier,
                rule=conflict.rule,
                affected_layer=affected_entry.layer_index,
                affected_mod=affected_entry.mod_name,
                affected_registry_id=affected_entry.registry_id,
                winning_layer=winning_layer,
                winning_mod=winning_mod,
                winning_registry_id=winning_registry_id,
                category=conflict.category,
                symbol=prod_sym,
                conflict_id=conflict.conflict_id,
                source_relpath=affected_entry.relpath,
                title=f"Dropped {prod_kind} '{prod_sym}' in {object_id}",
                detail=(
                    f"'{object_id}' in {affected_entry.mod_name} sets {prod_kind} '{prod_sym}', "
                    f"which is not set directly in the winning block from {winning_mod} ({conflict.rule})."
                ),
                call_site_count=len(sites),
                sample_call_sites=sites[:_MAX_SAMPLE_CALL_SITES],
            )
        )
