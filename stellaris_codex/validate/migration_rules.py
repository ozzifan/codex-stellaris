"""Version migration knowledge rule pack loader and scanner.

Pure-Python module (no FastAPI or ``stellaris_codex.api`` imports) that loads
bundled (``stellaris_codex/knowledge/*.json``) and optional user
(``<data_root>/knowledge/*.json``) migration rule packs, validates regexes and
self-tests, and scans active playset mod ``.txt`` files while classifying each
hit as Active or Overridden via ``WorldIndex``.
"""

from __future__ import annotations

import json
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from stellaris_codex import runtime
from stellaris_codex.index.resolver import WorldIndex, read_layer_bytes
from stellaris_codex.model.types import FileEntry
from stellaris_codex.validate.vanilla_diff import (
    build_winner_lookup,
    classify_hit_winner,
    group_category_for_relpath,
    round_robin_cap,
)

KNOWLEDGE_DIRNAME = "knowledge"
MAX_MIGRATION_FINDINGS = 1000
_MAX_SNIPPET_CHARS = 240

_PACK_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.json\Z")
COMMENT_RE = re.compile(r'"[^"\n]*"|#[^\n]*')
BLOCK_RE = re.compile(r"^\S[^\n]*\{.*?^\}", re.MULTILINE | re.DOTALL)


@dataclass(frozen=True)
class MigrationRule:
    id: str
    status: Literal["confirmed", "lead"]
    logged: bool | None
    folders: tuple[str, ...]
    old_pattern: str
    new_recipe: str
    without_pattern: str | None
    when: str
    evidence: str
    source: str
    compiled_old: re.Pattern[str]
    compiled_without: re.Pattern[str] | None
    at_group: str | int


@dataclass(frozen=True)
class RulePackInfo:
    pack_id: str
    source: Literal["bundled", "user"]
    rule_count: int
    confirmed_count: int
    lead_count: int
    warnings: tuple[str, ...]
    rules: tuple[MigrationRule, ...]


@dataclass(frozen=True)
class MigrationFinding:
    rule_id: str
    pack_id: str
    status: Literal["confirmed", "lead"]
    logged: bool | None
    registry_id: str
    mod_name: str
    relpath: str
    display_path: str
    line: int
    snippet: str
    new_recipe: str
    when: str
    evidence: str
    source: str
    overridden: bool
    overridden_by: str | None


@dataclass(frozen=True)
class MigrationScanReport:
    pack_ids: list[str]
    scanned_mod_count: int
    scanned_file_count: int
    skipped_file_count: int
    total_findings: int
    active_findings: int
    overridden_findings: int
    confirmed_findings: int
    lead_findings: int
    silent_findings: int
    warnings: list[str]
    truncated: bool
    per_mod_counts: dict[str, dict[str, int]]
    findings: list[MigrationFinding]


def bundled_knowledge_dir() -> Path:
    """Return the bundled knowledge directory for source and frozen builds."""
    return runtime.bundle_dir() / "stellaris_codex" / "knowledge"


def user_knowledge_dir(data_root: Path) -> Path:
    """Return the optional user knowledge directory path without creating it."""
    return Path(data_root) / KNOWLEDGE_DIRNAME


def strip_comments(text: str) -> str:
    """Strip ``#`` comments (to 0 chars) while preserving quoted strings and newlines."""
    return COMMENT_RE.sub(lambda m: m[0] if m[0][0] == '"' else "", text)


def _iter_top_level_blocks(text: str) -> list[tuple[int, int]]:
    """Return ``(start, end)`` spans for top-level ``{ ... }`` blocks in comment-stripped text."""
    blocks: list[tuple[int, int]] = []
    in_quotes = False
    escaped = False
    depth = 0
    block_start: int | None = None
    prev_end = 0

    for i, ch in enumerate(text):
        if in_quotes:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_quotes = False
            continue

        if ch == '"':
            in_quotes = True
        elif ch == "{":
            if depth == 0:
                line_start = text.rfind("\n", 0, i) + 1
                block_start = max(line_start, prev_end)
            depth += 1
        elif ch == "}" and depth > 0:
            depth -= 1
            if depth == 0 and block_start is not None:
                blocks.append((block_start, i + 1))
                prev_end = i + 1
                block_start = None

    return blocks


def find_rule_offsets(rule: MigrationRule, stripped_text: str) -> list[int]:
    """Return file-absolute match offsets for ``rule`` in comment-stripped text."""
    if rule.compiled_without is None:
        return [m.start(rule.at_group) for m in rule.compiled_old.finditer(stripped_text)]

    offsets: list[int] = []
    for start, end in _iter_top_level_blocks(stripped_text):
        if rule.compiled_without.search(stripped_text, start, end) is not None:
            continue
        for m in rule.compiled_old.finditer(stripped_text, start, end):
            offsets.append(m.start(rule.at_group))
    return offsets


def _normalize_folder(raw: str) -> tuple[str, bool]:
    cleaned = raw.strip().replace("\\", "/").lstrip("/")
    if cleaned and not cleaned.endswith("/"):
        cleaned += "/"
    lowered = cleaned.lower()
    was_non_lowercase = cleaned != lowered
    return lowered, was_non_lowercase


def _compile_and_validate_rule(
    raw: dict[str, Any], pack_id: str
) -> tuple[MigrationRule | None, list[str]]:
    warnings: list[str] = []

    rule_id = raw.get("id")
    if not isinstance(rule_id, str) or not rule_id.strip():
        return None, [f"[{pack_id}] Skipped rule with missing or invalid 'id'."]
    rule_id = rule_id.strip()

    status = raw.get("status")
    if status not in ("confirmed", "lead"):
        return None, [f"[{pack_id}] Rule '{rule_id}' skipped: invalid status {status!r}."]

    logged = raw.get("logged")
    if logged is not None and not isinstance(logged, bool):
        return None, [f"[{pack_id}] Rule '{rule_id}' skipped: 'logged' must be bool or null."]

    raw_folders = raw.get("folders")
    if not isinstance(raw_folders, list) or not raw_folders:
        return None, [f"[{pack_id}] Rule '{rule_id}' skipped: 'folders' must be a non-empty list."]

    normalized_folders: list[str] = []
    for entry in raw_folders:
        if not isinstance(entry, str) or not entry.strip():
            return None, [f"[{pack_id}] Rule '{rule_id}' skipped: invalid folder entry {entry!r}."]
        norm, was_upper = _normalize_folder(entry)
        if not norm:
            return None, [f"[{pack_id}] Rule '{rule_id}' skipped: empty normalized folder from {entry!r}."]
        if was_upper:
            warnings.append(
                f"[{pack_id}] Rule '{rule_id}': normalized non-lowercase folder {entry!r} to {norm!r}."
            )
        if norm not in normalized_folders:
            normalized_folders.append(norm)

    old_pattern = raw.get("old")
    if not isinstance(old_pattern, str):
        return None, [f"[{pack_id}] Rule '{rule_id}' skipped: 'old' must be a string."]

    new_recipe = raw.get("new")
    if not isinstance(new_recipe, str):
        return None, [f"[{pack_id}] Rule '{rule_id}' skipped: 'new' must be a string."]

    without_pattern = raw.get("without")
    if without_pattern is not None and not isinstance(without_pattern, str):
        return None, [f"[{pack_id}] Rule '{rule_id}' skipped: 'without' must be a string or null."]

    when = raw.get("when")
    evidence = raw.get("evidence")
    source = raw.get("source")
    when_str = when if isinstance(when, str) else ""
    evidence_str = evidence if isinstance(evidence, str) else ""
    source_str = source if isinstance(source, str) else ""

    try:
        compiled_old = re.compile(old_pattern, re.MULTILINE)
    except re.error as exc:
        return None, [f"[{pack_id}] Rule '{rule_id}' skipped: invalid 'old' regex ({exc})."]

    if compiled_old.search("") is not None:
        return None, [f"[{pack_id}] Rule '{rule_id}' skipped: 'old' regex matches empty string."]

    compiled_without: re.Pattern[str] | None = None
    if without_pattern is not None:
        try:
            compiled_without = re.compile(without_pattern)
        except re.error as exc:
            return None, [f"[{pack_id}] Rule '{rule_id}' skipped: invalid 'without' regex ({exc})."]

    at_group: str | int = "at" if "at" in compiled_old.groupindex else 0

    rule = MigrationRule(
        id=rule_id,
        status=status,
        logged=logged,
        folders=tuple(normalized_folders),
        old_pattern=old_pattern,
        new_recipe=new_recipe,
        without_pattern=without_pattern,
        when=when_str,
        evidence=evidence_str,
        source=source_str,
        compiled_old=compiled_old,
        compiled_without=compiled_without,
        at_group=at_group,
    )

    matches = raw.get("matches")
    if matches is not None:
        if not isinstance(matches, list):
            return None, [f"[{pack_id}] Rule '{rule_id}' skipped: 'matches' must be a list."]
        for idx, sample in enumerate(matches):
            if not isinstance(sample, str):
                return None, [
                    f"[{pack_id}] Rule '{rule_id}' skipped: self-test matches[{idx}] is not a string."
                ]
            if not find_rule_offsets(rule, strip_comments(sample)):
                return None, [
                    f"[{pack_id}] Rule '{rule_id}' skipped: self-test matches[{idx}] produced no match."
                ]

    ignores = raw.get("ignores")
    if ignores is not None:
        if not isinstance(ignores, list):
            return None, [f"[{pack_id}] Rule '{rule_id}' skipped: 'ignores' must be a list."]
        for idx, sample in enumerate(ignores):
            if not isinstance(sample, str):
                return None, [
                    f"[{pack_id}] Rule '{rule_id}' skipped: self-test ignores[{idx}] is not a string."
                ]
            if find_rule_offsets(rule, strip_comments(sample)):
                return None, [
                    f"[{pack_id}] Rule '{rule_id}' skipped: self-test ignores[{idx}] unexpectedly matched."
                ]

    return rule, warnings


def _load_pack_file(path: Path, source: Literal["bundled", "user"]) -> RulePackInfo:
    pack_id = path.stem
    try:
        raw_text = path.read_text(encoding="utf-8-sig")
        payload = json.loads(raw_text)
    except (OSError, ValueError) as exc:
        return RulePackInfo(
            pack_id=pack_id,
            source=source,
            rule_count=0,
            confirmed_count=0,
            lead_count=0,
            warnings=(f"[{pack_id}] Failed to load rule pack '{path.name}': {exc}",),
            rules=(),
        )

    if isinstance(payload, list):
        raw_rules = payload
    elif isinstance(payload, dict) and isinstance(payload.get("rules"), list):
        raw_rules = payload["rules"]
    else:
        return RulePackInfo(
            pack_id=pack_id,
            source=source,
            rule_count=0,
            confirmed_count=0,
            lead_count=0,
            warnings=(f"[{pack_id}] Invalid rule pack format in '{path.name}': expected list or {{'rules': [...]}}.",),
            rules=(),
        )

    rules: list[MigrationRule] = []
    warnings: list[str] = []
    for idx, raw_rule in enumerate(raw_rules):
        if not isinstance(raw_rule, dict):
            warnings.append(f"[{pack_id}] Skipped rule #{idx}: expected JSON object.")
            continue
        rule, rule_warnings = _compile_and_validate_rule(raw_rule, pack_id)
        warnings.extend(rule_warnings)
        if rule is not None:
            rules.append(rule)

    confirmed_count = sum(1 for r in rules if r.status == "confirmed")
    lead_count = sum(1 for r in rules if r.status == "lead")
    return RulePackInfo(
        pack_id=pack_id,
        source=source,
        rule_count=len(rules),
        confirmed_count=confirmed_count,
        lead_count=lead_count,
        warnings=tuple(warnings),
        rules=tuple(rules),
    )


def _iter_pack_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    entries: list[Path] = []
    for candidate in sorted(directory.iterdir(), key=lambda p: p.name.lower()):
        if not _PACK_FILENAME_RE.match(candidate.name):
            continue
        if candidate.is_symlink() or not candidate.is_file():
            continue
        entries.append(candidate)
    return entries


def discover_rule_packs(
    data_root: Path | None = None,
    *,
    bundled_dir: Path | None = None,
) -> list[RulePackInfo]:
    """Discover bundled and optional user migration rule packs.

    User packs with the same stem (``pack_id``) replace the bundled pack wholesale.
    """
    packs_by_id: dict[str, RulePackInfo] = {}

    b_dir = bundled_dir if bundled_dir is not None else bundled_knowledge_dir()
    for path in _iter_pack_files(b_dir):
        info = _load_pack_file(path, "bundled")
        packs_by_id[info.pack_id] = info

    if data_root is not None:
        u_dir = user_knowledge_dir(data_root)
        for path in _iter_pack_files(u_dir):
            info = _load_pack_file(path, "user")
            packs_by_id[info.pack_id] = info

    return [packs_by_id[pid] for pid in sorted(packs_by_id.keys())]


def _find_enclosing_object(
    fe: FileEntry,
    line: int,
    compat_version: str | None = None,
) -> tuple[str, str] | None:
    """Return ``(group_category, object_id)`` for the ``ObjectDef`` spanning ``line``, if any."""
    for obj in fe.objects:
        if obj.start_line <= line <= obj.end_line:
            group_cat, _ = group_category_for_relpath(fe.relpath, compat_version=compat_version)
            return (group_cat, obj.object_id)
    return None


def analyze_migration_rules(
    world_index: WorldIndex,
    packs: list[RulePackInfo],
    *,
    compat_version: str | None = None,
    max_findings: int = MAX_MIGRATION_FINDINGS,
) -> MigrationScanReport:
    """Scan active playset mod ``.txt`` files against ``packs`` and classify Active vs. Overridden."""
    winner_lookup = build_winner_lookup(world_index)

    pack_ids = [pack.pack_id for pack in packs]
    warnings: list[str] = []
    indexed_rules: list[tuple[str, MigrationRule]] = []
    folder_prefixes: set[str] = set()
    for pack in packs:
        warnings.extend(pack.warnings)
        for rule in pack.rules:
            indexed_rules.append((pack.pack_id, rule))
            folder_prefixes.update(rule.folders)

    prefix_tuple = tuple(sorted(folder_prefixes))

    items_by_mod: dict[str, list[MigrationFinding]] = defaultdict(list)
    per_mod_counts: dict[str, dict[str, int]] = {}
    scanned_mod_count = 0
    scanned_file_count = 0
    skipped_file_count = 0
    total_findings = 0
    active_findings = 0
    overridden_findings = 0
    confirmed_findings = 0
    lead_findings = 0
    silent_findings = 0

    for layer in world_index.layers:
        if layer.layer_index <= 0:
            continue
        scanned_mod_count += 1
        if not prefix_tuple:
            continue

        for fe in layer.manifest.files.values():
            if not fe.relpath.endswith(".txt"):
                continue
            if not fe.relpath.startswith(prefix_tuple):
                continue

            matching_rules = [
                (pid, rule)
                for pid, rule in indexed_rules
                if any(fe.relpath.startswith(folder) for folder in rule.folders)
            ]
            if not matching_rules:
                continue

            try:
                raw_bytes = read_layer_bytes(layer, fe.relpath)
            except (OSError, zipfile.BadZipFile, KeyError, RuntimeError):
                skipped_file_count += 1
                continue

            scanned_file_count += 1
            text = raw_bytes.decode("utf-8-sig", errors="replace")
            stripped = strip_comments(text)
            lines = stripped.split("\n")
            group_cat, rule_spec = group_category_for_relpath(
                fe.relpath, compat_version=compat_version
            )

            for pack_id, rule in matching_rules:
                offsets = find_rule_offsets(rule, stripped)
                if not offsets:
                    continue
                for offset in offsets:
                    line = stripped.count("\n", 0, offset) + 1
                    raw_line = lines[line - 1] if 1 <= line <= len(lines) else ""
                    snippet = raw_line.strip()[:_MAX_SNIPPET_CHARS]
                    enclosing = _find_enclosing_object(
                        fe, line, compat_version=compat_version
                    )
                    object_id = enclosing[1] if enclosing is not None else None
                    is_winner, overridden_by = classify_hit_winner(
                        world_index,
                        winner_lookup,
                        layer,
                        fe,
                        group_category=group_cat,
                        rule_spec=rule_spec,
                        object_id=object_id,
                    )
                    overridden = not is_winner
                    finding = MigrationFinding(
                        rule_id=rule.id,
                        pack_id=pack_id,
                        status=rule.status,
                        logged=rule.logged,
                        registry_id=layer.registry_id,
                        mod_name=layer.mod_name,
                        relpath=fe.relpath,
                        display_path=fe.display_path,
                        line=line,
                        snippet=snippet,
                        new_recipe=rule.new_recipe,
                        when=rule.when,
                        evidence=rule.evidence,
                        source=rule.source,
                        overridden=overridden,
                        overridden_by=overridden_by,
                    )
                    items_by_mod[layer.registry_id].append(finding)

                    counts = per_mod_counts.setdefault(
                        layer.registry_id,
                        {
                            "active": 0,
                            "overridden": 0,
                            "confirmed": 0,
                            "lead": 0,
                            "silent": 0,
                            "active_confirmed": 0,
                            "active_lead": 0,
                            "active_silent": 0,
                        },
                    )
                    total_findings += 1
                    if overridden:
                        overridden_findings += 1
                        counts["overridden"] += 1
                    else:
                        active_findings += 1
                        counts["active"] += 1
                        if rule.status == "confirmed":
                            counts["active_confirmed"] += 1
                        else:
                            counts["active_lead"] += 1
                        if rule.logged is False:
                            counts["active_silent"] += 1

                    if rule.status == "confirmed":
                        confirmed_findings += 1
                        counts["confirmed"] += 1
                    else:
                        lead_findings += 1
                        counts["lead"] += 1
                    if rule.logged is False:
                        silent_findings += 1
                        counts["silent"] += 1

    for bucket in items_by_mod.values():
        bucket.sort(
            key=lambda f: (
                f.overridden,
                f.status != "confirmed",
                f.rule_id,
                f.relpath,
                f.line,
            )
        )

    findings, truncated = round_robin_cap(items_by_mod, max_findings)
    return MigrationScanReport(
        pack_ids=pack_ids,
        scanned_mod_count=scanned_mod_count,
        scanned_file_count=scanned_file_count,
        skipped_file_count=skipped_file_count,
        total_findings=total_findings,
        active_findings=active_findings,
        overridden_findings=overridden_findings,
        confirmed_findings=confirmed_findings,
        lead_findings=lead_findings,
        silent_findings=silent_findings,
        warnings=warnings,
        truncated=truncated,
        per_mod_counts=per_mod_counts,
        findings=findings,
    )
