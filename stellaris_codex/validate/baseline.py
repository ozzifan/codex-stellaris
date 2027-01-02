"""Baseline playset health audit and cached error.log attribution."""

from __future__ import annotations

import sqlite3
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from stellaris_codex.index.resolver import WorldIndex
from stellaris_codex.index.rules import FIRST_WINS_RULES, TRUNCATION_ADVICE
from stellaris_codex.index.vfs import DigestCache
from stellaris_codex.model.types import (
    GameVersionInfo,
    ModDescriptor,
    Playset,
    TruncatedFileRecord,
)
from stellaris_codex.patch.staleness import check_entry_staleness
from stellaris_codex.patch.workspace import GitUnavailableError, PatchWorkspace
from stellaris_codex.playsets.mod_records import build_link_reachability
from stellaris_codex.validate.error_log import (
    ErrorBaselineSlot,
    RawLogGroup,
    aggregate_with_disk_roots,
    build_disk_roots,
    classify_error_log_entries,
    parse_raw_log_groups,
    truncate_message,
)
from stellaris_codex.validate.rules import (
    AuditFinding,
    Severity,
    analyze_version_signals,
    make_evidence_hash,
    make_finding_id,
    match_dependency_name,
)

_SEVERITY_RANK: dict[Severity, int] = {"error": 0, "warning": 1, "info": 2}
_ERROR_LOG_FILE_RE = re.compile(r'\bfile:\s*(?:"([^"]+)"|([^"\s,;]+))', re.IGNORECASE)
_BARE_ROOTS = (
    "common|events|interface|localisation|localization|gfx|map|prescripted_countries"
    "|flags|music|sound|fonts|missions|situation_log"
)
_BARE_EXTS = "txt|yml|gui|gfx|asset|dds|png|tga|mesh|anim|shader|csv|wav|ogg|fnt"
_BARE_SEG = r'[^\s"<>|,;/]+'
_ERROR_LOG_BARE_PATH_RE = re.compile(
    rf"(?<![\w/])((?:{_BARE_ROOTS})/(?:{_BARE_SEG}/)*{_BARE_SEG}(?: {_BARE_SEG})*?\.(?:{_BARE_EXTS}))(?!\w)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ErrorLogCache:
    size: int
    mtime_ns: int
    relpath_counts: dict[str, int]
    mtime_sec: float | None
    raw_groups: tuple[RawLogGroup, ...] = ()
    noise_counts: dict[str, int] = field(default_factory=dict)
    missing_mod_paths: tuple[str, ...] = ()
    truncated_groups: int = 0


@dataclass
class BaselineReport:
    summary: dict[str, int]
    counts_by_code: dict[str, int]
    findings: list[AuditFinding] = field(default_factory=list)
    error_log_mtime: float | None = None
    error_log_summary: dict[str, Any] | None = None


def count_distinct_lost_systems(truncated_files: Sequence[TruncatedFileRecord]) -> int:
    """Count distinct system initializer IDs lost across truncated files."""
    return len({k for r in truncated_files for k in r.lost_keys})


def _is_benign_error_log_line(line: str) -> bool:
    if "game_singleobjectdatabase.h:170" in line:
        return True
    return "Object with key:" in line and "already exists, using the one at" in line


def _norm_relpath(relpath: str) -> str:
    return relpath.replace("\\", "/").lstrip("/").lower()


def extract_error_log_path(line: str) -> str | None:
    """Return the normalized game-relative path an error.log line names, or None.

    Tries `file:` markers left-to-right (`_ERROR_LOG_FILE_RE`, groups 1/2), skipping
    empty/whitespace matches and quoted group 1 values containing `file:`, then falls
    back to a bare game path such as `at common/scripted_effects/x.txt:10`.
    """
    raw = ""
    for match in _ERROR_LOG_FILE_RE.finditer(line):
        quoted = match.group(1)
        if quoted is not None and "file:" in quoted.lower():
            continue
        candidate = (quoted if quoted is not None else (match.group(2) or "")).strip()
        if candidate:
            raw = candidate
            break
    if not raw:
        bare = _ERROR_LOG_BARE_PATH_RE.search(line)
        raw = bare.group(1) if bare else ""
    norm = _norm_relpath(raw.strip())
    return norm or None


def parse_error_log_cached(
    error_log_path: Path,
    cache: ErrorLogCache | None = None,
) -> tuple[dict[str, int], float | None, ErrorLogCache]:
    """Parse Stellaris `error.log` with `(size, mtime_ns)` caching and benign-line filtering."""
    if not error_log_path.is_file():
        empty_cache = ErrorLogCache(size=0, mtime_ns=0, relpath_counts={}, mtime_sec=None)
        return {}, None, empty_cache

    try:
        st = error_log_path.stat()
    except OSError:
        empty_cache = ErrorLogCache(size=0, mtime_ns=0, relpath_counts={}, mtime_sec=None)
        return {}, None, empty_cache

    size = st.st_size
    mtime_ns = st.st_mtime_ns
    mtime_sec = float(st.st_mtime)

    if cache is not None and cache.size == size and cache.mtime_ns == mtime_ns:
        return dict(cache.relpath_counts), cache.mtime_sec, cache

    try:
        text = error_log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        empty_cache = ErrorLogCache(size=0, mtime_ns=0, relpath_counts={}, mtime_sec=None)
        return {}, None, empty_cache

    raw_groups, noise_counts, missing_mod_paths, truncated_groups = parse_raw_log_groups(text)
    relpath_counts: dict[str, int] = {}
    for grp in raw_groups:
        if grp.raw_norm_path:
            legacy_key = grp.raw_norm_path.lstrip("/")
            if legacy_key:
                relpath_counts[legacy_key] = relpath_counts.get(legacy_key, 0) + grp.occurrences

    new_cache = ErrorLogCache(
        size=size,
        mtime_ns=mtime_ns,
        relpath_counts=dict(relpath_counts),
        mtime_sec=mtime_sec,
        raw_groups=raw_groups,
        noise_counts=noise_counts,
        missing_mod_paths=missing_mod_paths,
        truncated_groups=truncated_groups,
    )
    return relpath_counts, mtime_sec, new_cache


def _read_registered_mod_ids(user_dir: Path | None) -> set[str] | None:
    """Read `mods.gameRegistryId` from `launcher-v2.sqlite` using a read-only SQLite URI."""
    if user_dir is None:
        return None
    db_path = user_dir / "launcher-v2.sqlite"
    if not db_path.is_file():
        return None
    uri = f"file:{db_path.as_posix()}?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=0.5)) as con:
            rows = con.execute("SELECT gameRegistryId FROM mods").fetchall()
        return {str(row[0]) for row in rows if row and row[0]}
    except sqlite3.Error:
        return None


def _add_finding(
    findings: list[AuditFinding],
    *,
    code: str,
    severity: Severity,
    category: str,
    title: str,
    detail: str,
    registry_ids: tuple[str, ...],
    suggested_action: str = "",
    directed: bool = False,
    discriminator: str | None = None,
    evidence_hash: str,
) -> None:
    fid = make_finding_id(code, registry_ids, directed=directed, discriminator=discriminator)
    findings.append(
        AuditFinding(
            finding_id=fid,
            code=code,
            severity=severity,
            category=category,
            title=title,
            detail=detail,
            registry_ids=registry_ids,
            suggested_action=suggested_action,
            evidence_hash=evidence_hash,
        )
    )


def _dead_mod_shadow_evidence(
    layer: Any,
    world_index: WorldIndex,
    layer_by_idx: dict[int, Any],
) -> list[tuple[str, str, str]]:
    """Build layer-index-independent `(relpath, file_digest, winner_id)` tuples for `dead_mod`."""
    shadowed: list[tuple[str, str, str]] = []
    for relpath, fe in layer.manifest.files.items():
        file_token = fe.sha256 or f"{fe.size}:{fe.mtime_ns}"
        active_hit = world_index.active_files.get(relpath)
        if active_hit is None:
            winner_id = "replace_path"
        else:
            win_idx, _ = active_hit
            if win_idx == 0:
                winner_id = "vanilla"
            else:
                win_layer = layer_by_idx.get(win_idx)
                winner_id = str(win_layer.registry_id) if win_layer is not None else f"layer:{win_idx}"
        shadowed.append((relpath, file_token, winner_id))
    shadowed.sort()
    return shadowed


def _strip_fork_suffix(name: str) -> str | None:
    stripped = name.strip()
    if stripped.lower().endswith("(fork)"):
        base = stripped[:-6].strip()
        if base:
            return base
    return None


def _check_dependencies(
    findings: list[AuditFinding],
    active_regs: list[str],
    active_layer_by_reg: dict[str, int],
    descriptors: dict[str, ModDescriptor],
    *,
    acyclic_links: Mapping[str, Sequence[str]] | None = None,
    fork_upstream_map: Mapping[str, str] | None = None,
) -> None:
    installed_names: dict[str, list[str]] = defaultdict(list)
    for desc in descriptors.values():
        installed_names[desc.name].append(desc.registry_id)

    if fork_upstream_map:
        for upstream_id, fork_id in fork_upstream_map.items():
            if fork_id not in active_layer_by_reg:
                continue
            up_desc = descriptors.get(upstream_id)
            if up_desc is not None:
                if fork_id not in installed_names[up_desc.name]:
                    installed_names[up_desc.name].append(fork_id)
            fork_desc = descriptors.get(fork_id)
            if fork_desc is not None:
                base = _strip_fork_suffix(fork_desc.name)
                if base and fork_id not in installed_names[base]:
                    installed_names[base].append(fork_id)

    def _expand_with_active_forks(reg_ids: list[str]) -> list[str]:
        if not fork_upstream_map:
            return reg_ids
        expanded: list[str] = []
        seen: set[str] = set()
        for rid in reg_ids:
            if rid not in seen:
                expanded.append(rid)
                seen.add(rid)
            fork_id = fork_upstream_map.get(rid)
            if fork_id and fork_id in active_layer_by_reg and fork_id not in seen:
                expanded.append(fork_id)
                seen.add(fork_id)
        return expanded

    reachable: dict[str, set[str]] = {}
    if acyclic_links:
        active_set = set(active_layer_by_reg)
        scoped_links = {
            mod_id: tuple(t for t in targets if t in active_set)
            for mod_id, targets in acyclic_links.items()
            if mod_id in active_set
        }
        scoped_links = {m: ts for m, ts in scoped_links.items() if ts}
        if scoped_links:
            reachable = build_link_reachability(scoped_links)

    for reg_id in active_regs:
        desc = descriptors.get(reg_id)
        if desc is None or not desc.dependencies:
            continue
        my_layer_idx = active_layer_by_reg.get(reg_id, 0)

        missing_deps: list[str] = []
        disabled_targets: dict[str, list[str]] = defaultdict(list)
        late_targets: dict[str, list[str]] = defaultdict(list)
        mismatch_targets: dict[str, list[tuple[str, str]]] = defaultdict(list)

        for dep_name in desc.dependencies:
            match_kind, matched_ids = match_dependency_name(dep_name, installed_names)
            if match_kind == "missing" or not matched_ids:
                missing_deps.append(dep_name)
                continue

            matched_ids = _expand_with_active_forks(matched_ids)

            if reachable:
                matched_ids = [tid for tid in matched_ids if reg_id not in reachable.get(tid, ())]
                if not matched_ids:
                    continue

            if match_kind in ("normalized", "jaccard"):
                primary_target = matched_ids[0]
                mismatch_targets[primary_target].append((dep_name, match_kind))

            active_matches = [tid for tid in matched_ids if tid in active_layer_by_reg]
            if not active_matches:
                disabled_targets[matched_ids[0]].append(dep_name)
                continue

            if my_layer_idx > 0 and all(active_layer_by_reg[tid] > my_layer_idx for tid in active_matches):
                late_targets[active_matches[0]].append(dep_name)

        if missing_deps:
            _add_finding(
                findings,
                code="missing_dependency",
                severity="info",
                category="dependencies",
                title=f"Optional dependencies not installed for {desc.name}",
                detail=f"{desc.name} lists uninstalled optional dependencies: {', '.join(missing_deps)}.",
                registry_ids=(reg_id,),
                suggested_action="Install the listed mods if needed; Stellaris treats .mod dependencies as optional load-order hints.",
                evidence_hash=make_evidence_hash("missing_dependency", reg_id, sorted(missing_deps)),
            )

        for target_id, pairs in mismatch_targets.items():
            target_desc = descriptors.get(target_id)
            target_label = target_desc.name if target_desc else target_id
            dep_labels = ", ".join(f"'{d}' ({kind})" for d, kind in pairs)
            _add_finding(
                findings,
                code="dependency_name_mismatch",
                severity="info",
                category="dependencies",
                title=f"Dependency name mismatch in {desc.name}",
                detail=f"{desc.name} references {dep_labels}, matched to installed mod '{target_label}'.",
                registry_ids=(reg_id, target_id),
                directed=True,
                evidence_hash=make_evidence_hash(
                    "dependency_name_mismatch", reg_id, target_id, sorted(pairs)
                ),
            )

        for target_id, dep_names in disabled_targets.items():
            target_desc = descriptors.get(target_id)
            target_label = target_desc.name if target_desc else target_id
            _add_finding(
                findings,
                code="disabled_dependency",
                severity="info",
                category="dependencies",
                title=f"Disabled dependency for {desc.name}: {target_label}",
                detail=f"{desc.name} lists {', '.join(dep_names)}, which is installed ({target_label}) but disabled in the active playset.",
                registry_ids=(reg_id, target_id),
                suggested_action=f"Enable '{target_label}' above '{desc.name}' if this feature is required.",
                directed=True,
                evidence_hash=make_evidence_hash(
                    "disabled_dependency", reg_id, target_id, sorted(dep_names)
                ),
            )

        for target_id, dep_names in late_targets.items():
            target_desc = descriptors.get(target_id)
            target_label = target_desc.name if target_desc else target_id
            _add_finding(
                findings,
                code="late_dependency",
                severity="warning",
                category="dependencies",
                title=f"Dependency loaded after {desc.name}: {target_label}",
                detail=(
                    f"{desc.name} (layer {my_layer_idx}) depends on {', '.join(dep_names)} "
                    f"({target_label}, layer {active_layer_by_reg[target_id]}), which loads later."
                ),
                registry_ids=(reg_id, target_id),
                suggested_action=f"Move '{target_label}' above '{desc.name}' in load order.",
                directed=True,
                evidence_hash=make_evidence_hash(
                    "late_dependency", reg_id, target_id, sorted(dep_names)
                ),
            )


def _audit_error_log_findings(
    findings: list[AuditFinding],
    user_dir: Path | None,
    world_index: WorldIndex,
    descriptors: Mapping[str, ModDescriptor],
    layer_by_idx: dict[int, Any],
    include_error_log: bool,
    error_log_cache: ErrorLogCache | None,
    *,
    compat_version: str | None = None,
    game_dir: Path | None = None,
    error_baseline: ErrorBaselineSlot | None = None,
    error_baseline_source: Literal["last_run", "pinned"] | None = None,
) -> tuple[float | None, ErrorLogCache | None, dict[str, Any] | None]:
    """Parse `user_dir/logs/error.log` (cached) and attribute errors to active mod layers."""
    error_log_mtime: float | None = None
    out_cache = error_log_cache
    compare_mode = (
        error_baseline_source
        if (error_baseline is not None and error_baseline_source is not None)
        else ("last_run" if error_baseline is not None else "all")
    )
    if not include_error_log or user_dir is None:
        return error_log_mtime, out_cache, None
    error_log_path = user_dir / "logs" / "error.log"
    if not error_log_path.is_file():
        return (
            error_log_mtime,
            out_cache,
            {
                "log_available": False,
                "compare_mode": compare_mode,
                "has_baseline": error_baseline is not None,
                "active_new_unique": 0,
                "active_total_unique": 0,
            },
        )

    relpath_counts, error_log_mtime, out_cache = parse_error_log_cached(
        error_log_path, cache=error_log_cache
    )
    # Re-parse if caller passed a legacy positional ErrorLogCache lacking raw_groups.
    if not out_cache.raw_groups and relpath_counts:
        relpath_counts, error_log_mtime, out_cache = parse_error_log_cached(
            error_log_path, cache=None
        )

    disk_roots = build_disk_roots(descriptors, game_dir, user_dir)
    agg_entries, _ = aggregate_with_disk_roots(out_cache.raw_groups, disk_roots)
    active_items, _knock_on_items, _overridden_items = classify_error_log_entries(
        agg_entries, world_index, descriptors, compat_version
    )

    exact_sigs: set[str] = set()
    loose_sigs: set[str] = set()
    if error_baseline is not None:
        for b_entry in error_baseline.entries:
            exact_sigs.add(b_entry.signature_hash)
            loose_sigs.add(b_entry.loose_signature_hash)

    layer_by_reg = {
        layer.registry_id: layer for layer in layer_by_idx.values() if layer.layer_index > 0
    }
    by_mod: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in active_items:
        by_mod[str(item["registry_id"])].append(item)

    active_total_unique = 0
    active_new_unique = 0

    for reg_id, items in by_mod.items():
        layer = layer_by_reg.get(reg_id)
        if layer is None:
            continue
        active_total_unique += len(items)
        path_counts: dict[str, int] = {}
        new_items: list[dict[str, Any]] = []
        for item in items:
            rel_key = item["relpath"] or "general"
            path_counts[rel_key] = path_counts.get(rel_key, 0) + int(item["occurrences"])
            is_new = True
            if error_baseline is not None:
                if (
                    item["signature_hash"] in exact_sigs
                    or item["loose_signature_hash"] in loose_sigs
                ):
                    is_new = False
            if is_new:
                new_items.append(item)

        total_hits = sum(path_counts.values())
        top_paths = ", ".join(
            f"{p} ({c})"
            for p, c in sorted(path_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
        )

        if error_baseline is None:
            active_new_unique += len(items)
            _add_finding(
                findings,
                code="engine_log_errors",
                severity="info",
                category="logs",
                title=f"Engine log errors in {layer.mod_name} ({total_hits})",
                detail=f"error.log attributed {total_hits} error(s) to {layer.mod_name}: {top_paths}.",
                registry_ids=(layer.registry_id,),
                evidence_hash=make_evidence_hash(
                    "engine_log_errors", layer.registry_id, sorted(path_counts.keys())
                ),
            )
        elif new_items:
            new_unique = len(new_items)
            active_new_unique += new_unique
            new_sig_hashes = sorted(str(it["signature_hash"]) for it in new_items)
            samples = "; ".join(
                f"{it['relpath'] or 'general'}: {truncate_message(str(it['message']), 100)}"
                for it in sorted(
                    new_items, key=lambda x: (-int(x["occurrences"]), str(x["signature_hash"]))
                )[:3]
            )
            _add_finding(
                findings,
                code="engine_log_errors",
                severity="warning",
                category="logs",
                title=f"New engine log errors in {layer.mod_name} ({new_unique} new, {total_hits} total)",
                detail=(
                    f"{new_unique} new error signature(s) ({total_hits} total occurrences) "
                    f"attributed to {layer.mod_name}. Samples: {samples}."
                ),
                registry_ids=(layer.registry_id,),
                suggested_action="Open the Error Log tab in Validate to inspect new error lines since baseline.",
                evidence_hash=make_evidence_hash(
                    "engine_log_errors", layer.registry_id, "new", new_sig_hashes
                ),
            )
        else:
            _add_finding(
                findings,
                code="engine_log_errors",
                severity="info",
                category="logs",
                title=f"Engine log errors in {layer.mod_name} (0 new, {total_hits} baseline)",
                detail=(
                    f"All {total_hits} error(s) attributed to {layer.mod_name} "
                    f"match the saved baseline ({top_paths})."
                ),
                registry_ids=(layer.registry_id,),
                evidence_hash=make_evidence_hash(
                    "engine_log_errors", layer.registry_id, sorted(path_counts.keys())
                ),
            )

    summary = {
        "log_available": True,
        "compare_mode": compare_mode,
        "has_baseline": error_baseline is not None,
        "active_new_unique": active_new_unique,
        "active_total_unique": active_total_unique,
    }
    return error_log_mtime, out_cache, summary


def _audit_patch_staleness_findings(
    findings: list[AuditFinding],
    patch_workspace: PatchWorkspace,
    patches: list[dict[str, Any]],
    world_index: WorldIndex,
    descriptors: dict[str, ModDescriptor],
    compat_version: str | None,
    enabled_reg_set: set[str],
    *,
    fork_upstream_map: Mapping[str, str] | None = None,
) -> None:
    """Emit one `patch_source_changed` warning per patch with stale entries (excluding `unknown`).

    Only patches enabled in the active playset are checked: a patch built for another
    playset would otherwise report every entry as `source_not_in_playset`.
    """
    installed_ids = set(descriptors.keys())
    digest_cache: DigestCache = {}
    for patch in patches:
        slug = str(patch.get("slug") or "")
        reg_id = str(patch.get("registry_id") or f"mod/codex_patch_{slug}.mod")
        if reg_id not in enabled_reg_set:
            continue
        patch_name = str(patch.get("name") or slug)
        try:
            entries = patch_workspace.load_entries(slug)
        except (GitUnavailableError, OSError, ValueError):
            continue
        stale = []
        for entry in entries:
            st = check_entry_staleness(
                entry,
                world_index,
                compat_version=compat_version,
                installed_registry_ids=installed_ids,
                digest_cache=digest_cache,
                fork_upstream_map=fork_upstream_map,
            )
            if st is not None and st.status != "unknown":
                stale.append((entry, st))
        if not stale:
            continue
        total = len(stale)
        sample_parts = [f"{e.key} ({s.status})" for e, s in stale[:10]]
        suffix = f" (+{total - 10} more)" if total > 10 else ""
        detail = (
            f"Codex patch '{patch_name}' has {total} stale "
            f"entr{'y' if total == 1 else 'ies'}: {', '.join(sample_parts)}{suffix}."
        )
        evidence_tuples = sorted(
            (e.entry_id, s.status, s.current_hash or s.live_rule or "") for e, s in stale
        )
        _add_finding(
            findings,
            code="patch_source_changed",
            severity="warning",
            category="patches",
            title=f"Stale patch entries: {patch_name}",
            detail=detail,
            registry_ids=(reg_id,),
            suggested_action="Open Patch Builder to review stale entries and re-save or update them.",
            evidence_hash=make_evidence_hash("patch_source_changed", reg_id, evidence_tuples),
        )


def audit_baseline(
    playset: Playset | None,
    world_index: WorldIndex,
    descriptors: dict[str, ModDescriptor],
    steam_items: dict[str, dict[str, Any]],
    game_version: GameVersionInfo | None,
    user_dir: Path | None,
    patch_workspace: PatchWorkspace | None = None,
    include_error_log: bool = True,
    error_log_cache: ErrorLogCache | None = None,
    *,
    index_ready: bool = True,
    acyclic_links: Mapping[str, Sequence[str]] | None = None,
    error_baseline: ErrorBaselineSlot | None = None,
    error_baseline_source: Literal["last_run", "pinned"] | None = None,
    game_dir: Path | None = None,
    fork_upstream_map: Mapping[str, str] | None = None,
) -> tuple[BaselineReport, ErrorLogCache | None]:
    """Run a read-only baseline health audit on the active playset and resolved WorldIndex."""
    findings: list[AuditFinding] = []

    if playset is not None:
        enabled_regs = list(
            dict.fromkeys(
                item.registry_id
                for item in playset.items
                if item.type == "mod" and item.enabled and item.registry_id
            )
        )
    else:
        enabled_regs = list(
            dict.fromkeys(
                layer.registry_id
                for layer in sorted(world_index.layers, key=lambda l: l.layer_index)
                if layer.layer_index > 0
            )
        )

    active_layer_by_reg: dict[str, int] = {}
    layer_by_idx = {}
    for layer in sorted(world_index.layers, key=lambda l: l.layer_index):
        layer_by_idx[layer.layer_index] = layer
        if layer.layer_index > 0 and layer.registry_id not in active_layer_by_reg:
            active_layer_by_reg[layer.registry_id] = layer.layer_index

    for idx, reg_id in enumerate(enabled_regs, start=1):
        if reg_id not in active_layer_by_reg:
            active_layer_by_reg[reg_id] = idx

    active_regs: list[str] = []
    for reg_id in enabled_regs:
        desc = descriptors.get(reg_id)
        if desc is None:
            # No .mod file exists on disk, so reg_id is the entire evidence (matches finding_id).
            _add_finding(
                findings,
                code="missing_descriptor",
                severity="error",
                category="files",
                title=f"Missing descriptor: {reg_id}",
                detail=f"Enabled playset entry '{reg_id}' has no .mod descriptor on disk.",
                registry_ids=(reg_id,),
                suggested_action="Remove the missing entry from the playset or restore its .mod file.",
                evidence_hash=make_finding_id("missing_descriptor", (reg_id,)),
            )
            continue

        active_regs.append(reg_id)
        has_files = (
            (desc.path is not None and desc.path.is_dir())
            or (desc.archive is not None and desc.archive.is_file())
        )
        if not has_files:
            target = str(desc.path or desc.archive or "unknown")
            _add_finding(
                findings,
                code="missing_mod_files",
                severity="error",
                category="files",
                title=f"Missing mod files: {desc.name}",
                detail=f"Mod '{desc.name}' ({reg_id}) points to missing path/archive: {target}.",
                registry_ids=(reg_id,),
                suggested_action="Verify Steam Workshop downloads or fix the .mod path/archive.",
                evidence_hash=make_evidence_hash(
                    "missing_mod_files",
                    reg_id,
                    desc.path.as_posix() if desc.path is not None else "",
                    desc.archive.as_posix() if desc.archive is not None else "",
                    desc.version or "",
                    desc.supported_version or "",
                ),
            )

    active_reg_set = set(active_regs)

    # Dependencies
    _check_dependencies(
        findings,
        active_regs,
        active_layer_by_reg,
        descriptors,
        acyclic_links=acyclic_links,
        fork_upstream_map=fork_upstream_map,
    )

    # Duplicate Workshop IDs & normalized display names
    by_workshop_id: dict[str, list[str]] = defaultdict(list)
    by_norm_name: dict[str, list[str]] = defaultdict(list)
    for reg_id in active_regs:
        desc = descriptors[reg_id]
        if desc.remote_file_id:
            by_workshop_id[desc.remote_file_id.strip()].append(reg_id)
        norm_name = " ".join(desc.name.strip().lower().split())
        if norm_name:
            by_norm_name[norm_name].append(reg_id)

    for wid, reg_ids in by_workshop_id.items():
        if len(reg_ids) >= 2:
            names = ", ".join(descriptors[r].name for r in reg_ids)
            _add_finding(
                findings,
                code="duplicate_workshop_id",
                severity="warning",
                category="launcher",
                title=f"Duplicate Workshop ID {wid}",
                detail=f"Multiple active mods share Workshop ID {wid}: {names}.",
                registry_ids=tuple(sorted(reg_ids)),
                suggested_action="Disable duplicate copies so only one remains active.",
                evidence_hash=make_evidence_hash(
                    "duplicate_workshop_id",
                    wid,
                    sorted((r, descriptors[r].name) for r in reg_ids),
                ),
            )

    for norm_name, reg_ids in by_norm_name.items():
        if len(reg_ids) >= 2:
            _add_finding(
                findings,
                code="duplicate_mod_name",
                severity="warning",
                category="launcher",
                title=f"Duplicate mod name: {descriptors[reg_ids[0]].name}",
                detail=f"Multiple active mods share the normalized name '{norm_name}'.",
                registry_ids=tuple(sorted(reg_ids)),
                suggested_action="Check whether duplicate or forked versions are enabled together.",
                evidence_hash=make_evidence_hash(
                    "duplicate_mod_name",
                    norm_name,
                    sorted((r, descriptors[r].name) for r in reg_ids),
                ),
            )

    # Dead mods (had >= 1 manifest file, 0 surviving active files)
    surviving_counts: dict[int, int] = defaultdict(int)
    for layer_idx, _fe in world_index.active_files.values():
        surviving_counts[layer_idx] += 1

    for layer in world_index.layers:
        if layer.layer_index <= 0:
            continue
        manifest_count = len(layer.manifest.files)
        if manifest_count >= 1 and surviving_counts.get(layer.layer_index, 0) == 0:
            _add_finding(
                findings,
                code="dead_mod",
                severity="warning",
                category="conflicts",
                title=f"100% shadowed mod: {layer.mod_name}",
                detail=f"{layer.mod_name} contains {manifest_count} file(s), but 0 survive in the resolved WorldIndex.",
                registry_ids=(layer.registry_id,),
                suggested_action="Check load order or replace_path rules shadowing this mod.",
                evidence_hash=make_evidence_hash(
                    "dead_mod",
                    layer.registry_id,
                    _dead_mod_shadow_evidence(layer, world_index, layer_by_idx),
                ),
            )

    # replace_path clobbers and vanilla_wins FIOS / FIOS_TRUNCATE losses
    clobbered_by_mod: dict[str, list[str]] = defaultdict(list)
    vanilla_fios_by_mod: dict[str, list[str]] = defaultdict(list)
    vanilla_fios_truncate_by_mod: dict[str, list[str]] = defaultdict(list)

    for conflict in world_index.conflicts:
        if conflict.rule == "REPLACE_PATH":
            for entry in conflict.timeline:
                if entry.layer_index > 0 and entry.status == "suppressed_by_replace_path":
                    clobbered_by_mod[entry.registry_id].append(conflict.key)
        elif (
            conflict.scope == "vanilla_wins"
            and conflict.rule in FIRST_WINS_RULES
            and not conflict.identical
        ):
            target = (
                vanilla_fios_truncate_by_mod
                if conflict.rule == "FIOS_TRUNCATE"
                else vanilla_fios_by_mod
            )
            for entry in conflict.timeline:
                if entry.layer_index > 0 and entry.status == "overridden":
                    target[entry.registry_id].append(conflict.key)

    for reg_id, paths in clobbered_by_mod.items():
        desc = descriptors.get(reg_id)
        mod_label = desc.name if desc else reg_id
        sample = ", ".join(paths[:5])
        _add_finding(
            findings,
            code="replace_path_clobber",
            severity="warning",
            category="conflicts",
            title=f"Files suppressed by replace_path: {mod_label}",
            detail=f"{mod_label} lost {len(paths)} file(s) to a later mod's replace_path (e.g. {sample}).",
            registry_ids=(reg_id,),
            suggested_action="Review replace_path declarations or move the affected mod below the clobbering mod.",
            evidence_hash=make_evidence_hash("replace_path_clobber", reg_id, sorted(paths)),
        )

    for reg_id, keys in vanilla_fios_by_mod.items():
        desc = descriptors.get(reg_id)
        mod_label = desc.name if desc else reg_id
        sample = ", ".join(keys[:5])
        _add_finding(
            findings,
            code="vanilla_wins_fios",
            severity="warning",
            category="conflicts",
            title=f"Vanilla wins FIOS override in {mod_label}",
            detail=f"{mod_label} has {len(keys)} FIOS object(s) silently beaten by Vanilla (e.g. {sample}).",
            registry_ids=(reg_id,),
            suggested_action="Rename the mod file to sort alphabetically before Vanilla, or create a Codex patch.",
            evidence_hash=make_evidence_hash("vanilla_wins_fios", reg_id, sorted(keys)),
        )

    for reg_id, keys in vanilla_fios_truncate_by_mod.items():
        desc = descriptors.get(reg_id)
        mod_label = desc.name if desc else reg_id
        sample = ", ".join(keys[:5])
        _add_finding(
            findings,
            code="vanilla_wins_fios",
            severity="warning",
            category="conflicts",
            title=f"Vanilla wins FIOS_TRUNCATE override in {mod_label}",
            detail=f"{mod_label} has {len(keys)} FIOS_TRUNCATE object(s) silently beaten by Vanilla (e.g. {sample}).",
            registry_ids=(reg_id,),
            suggested_action=TRUNCATION_ADVICE,
            discriminator="FIOS_TRUNCATE",
            evidence_hash=make_evidence_hash("vanilla_wins_fios", reg_id, "FIOS_TRUNCATE", sorted(keys)),
        )

    # Solar system initializer file truncation warnings (only when lost_keys is non-empty)
    for rec in world_index.truncated_files:
        if not rec.lost_keys:
            continue
        lost_sample = ", ".join(rec.lost_keys[:10])
        if len(rec.lost_keys) > 10:
            lost_sample += ", ..."
        reg_ids = tuple(
            dict.fromkeys(
                rid
                for rid in (rec.truncated_registry_id, rec.earlier_registry_id)
                if rid and rid.lower() != "vanilla"
            )
        )
        _add_finding(
            findings,
            code="solar_system_initializer_truncation",
            severity="warning",
            category="conflicts",
            title=f"Truncated solar system initializer file: {rec.truncated_relpath} ({rec.truncated_mod})",
            detail=(
                f"{rec.truncated_relpath} ({rec.truncated_mod}) was truncated at duplicate system "
                f"'{rec.trigger_key}', which was already defined in {rec.earlier_relpath} ({rec.earlier_mod}). "
                f"{len(rec.lost_keys)} system(s) were lost and not loaded anywhere else: {lost_sample}."
            ),
            registry_ids=reg_ids,
            suggested_action=TRUNCATION_ADVICE,
            discriminator=rec.truncated_relpath.lower(),
            evidence_hash=make_evidence_hash(
                "solar_system_initializer_truncation",
                rec.truncated_relpath.lower(),
                rec.trigger_key,
                sorted(rec.lost_keys),
            ),
        )

    # Version & Steam delisted checks
    compat_version = game_version.mods_compatibility_version if game_version else None
    for reg_id in active_regs:
        desc = descriptors[reg_id]
        steam_entry = steam_items.get(desc.remote_file_id) if desc.remote_file_id else None
        sig = analyze_version_signals(desc, game_version, steam_entry)

        if sig.version_detail == "major_older":
            _add_finding(
                findings,
                code="major_version_older",
                severity="warning",
                category="versions",
                title=f"Major version mismatch: {desc.name}",
                detail=f"{desc.name} targets '{desc.supported_version}', which is an older major version than the game.",
                registry_ids=(reg_id,),
                suggested_action="Verify compatibility or look for an updated version.",
                evidence_hash=make_evidence_hash(
                    "major_version_older", reg_id, desc.supported_version, compat_version
                ),
            )
        elif sig.version_detail == "minor_older":
            _add_finding(
                findings,
                code="minor_version_older",
                severity="warning",
                category="versions",
                title=f"Minor version older: {desc.name}",
                detail=f"{desc.name} targets '{desc.supported_version}', an older minor version than the game.",
                registry_ids=(reg_id,),
                evidence_hash=make_evidence_hash(
                    "minor_version_older", reg_id, desc.supported_version, compat_version
                ),
            )
        elif sig.version_detail == "invalid":
            _add_finding(
                findings,
                code="version_invalid",
                severity="warning",
                category="versions",
                title=f"Invalid supported_version: {desc.name}",
                detail=f"{desc.name} has malformed supported_version '{desc.supported_version}'.",
                registry_ids=(reg_id,),
                evidence_hash=make_evidence_hash(
                    "version_invalid", reg_id, desc.supported_version, compat_version
                ),
            )
        elif sig.version_detail == "newer":
            _add_finding(
                findings,
                code="version_newer",
                severity="info",
                category="versions",
                title=f"Newer supported_version: {desc.name}",
                detail=f"{desc.name} targets '{desc.supported_version}', which is newer than the installed game.",
                registry_ids=(reg_id,),
                evidence_hash=make_evidence_hash(
                    "version_newer", reg_id, desc.supported_version, compat_version
                ),
            )

        if sig.steam_delisted:
            _add_finding(
                findings,
                code="workshop_delisted",
                severity="info",
                category="launcher",
                title=f"No Workshop details: {desc.name}",
                detail=f"Steam's public API returns no details for {desc.name} (Workshop ID {desc.remote_file_id}). It may be unlisted, hidden or removed, so Codex can't check it for updates.",
                registry_ids=(reg_id,),
                evidence_hash=make_evidence_hash(
                    "workshop_delisted",
                    reg_id,
                    desc.remote_file_id or "",
                    steam_entry.get("result") if isinstance(steam_entry, dict) else None,
                    sig.steam_updated_at,
                    desc.version or "",
                    desc.supported_version or "",
                ),
            )

        if sig.author_warning:
            _add_finding(
                findings,
                code="author_warning",
                severity="info",
                category="versions",
                title=f"Author notice in title/description: {desc.name}",
                detail=f'Matched text: "{sig.warning_snippet}"',
                registry_ids=(reg_id,),
                suggested_action="",
                evidence_hash=make_evidence_hash("author_warning", reg_id, sig.warning_snippet),
            )

    # Error log attribution
    error_log_mtime, out_cache, error_log_summary = _audit_error_log_findings(
        findings,
        user_dir,
        world_index,
        descriptors,
        layer_by_idx,
        include_error_log,
        error_log_cache,
        compat_version=compat_version,
        game_dir=game_dir,
        error_baseline=error_baseline,
        error_baseline_source=error_baseline_source,
    )

    # Codex patch workspace checks
    if patch_workspace is not None:
        try:
            patches = patch_workspace.list_patches()
        except (GitUnavailableError, OSError):
            patches = []

        for patch in patches:
            slug = str(patch.get("slug") or "")
            reg_id = str(patch.get("registry_id") or f"mod/codex_patch_{slug}.mod")
            patch_name = str(patch.get("name") or slug)
            if patch.get("needs_deploy"):
                _add_finding(
                    findings,
                    code="patch_needs_deploy",
                    severity="info",
                    category="patches",
                    title=f"Codex patch needs deploy: {patch_name}",
                    detail=f"Codex patch '{patch_name}' has commits newer than its deployed copy.",
                    registry_ids=(reg_id,),
                    suggested_action="Deploy the patch in Patch Builder so the game uses the latest changes.",
                    evidence_hash=make_evidence_hash(
                        "patch_needs_deploy",
                        reg_id,
                        str(patch.get("latest_sha") or ""),
                        str(patch.get("last_deployed_sha") or ""),
                    ),
                )
            if patch.get("deployed") and reg_id not in active_reg_set:
                in_playset_disabled = playset is not None and any(
                    it.type == "mod" and it.registry_id == reg_id for it in playset.items
                )
                _add_finding(
                    findings,
                    code="patch_not_in_playset",
                    severity="info",
                    category="patches",
                    title=f"Deployed patch not in playset: {patch_name}",
                    detail=f"Deployed Codex patch '{reg_id}' is disabled or absent from the active playset.",
                    registry_ids=(reg_id,),
                    suggested_action="Add and enable the patch at the bottom of your playset.",
                    evidence_hash=make_evidence_hash(
                        "patch_not_in_playset",
                        reg_id,
                        str(patch.get("last_deployed_sha") or ""),
                        in_playset_disabled,
                    ),
                )

        if index_ready and playset is not None:
            _audit_patch_staleness_findings(
                findings,
                patch_workspace,
                patches,
                world_index,
                descriptors,
                compat_version,
                set(enabled_regs),
                fork_upstream_map=fork_upstream_map,
            )

    # Unregistered local mods in launcher-v2.sqlite
    registered_ids = _read_registered_mod_ids(user_dir)
    if registered_ids is not None:
        for reg_id in active_regs:
            desc = descriptors[reg_id]
            if not desc.remote_file_id and reg_id not in registered_ids:
                _add_finding(
                    findings,
                    code="unregistered_local_mod",
                    severity="info",
                    category="launcher",
                    title=f"Unregistered local mod: {desc.name}",
                    detail=f"Active local mod '{desc.name}' ({reg_id}) has no row in launcher-v2.sqlite yet.",
                    registry_ids=(reg_id,),
                    suggested_action="Open Paradox Launcher once or apply playset so the launcher registers the mod.",
                    evidence_hash=make_evidence_hash(
                        "unregistered_local_mod",
                        reg_id,
                        desc.name,
                        desc.path.as_posix() if desc.path is not None else "",
                        desc.archive.as_posix() if desc.archive is not None else "",
                        desc.version or "",
                        desc.supported_version or "",
                    ),
                )

    findings.sort(key=lambda f: (_SEVERITY_RANK[f.severity], f.code, f.title))

    errors = sum(1 for f in findings if f.severity == "error")
    warnings = sum(1 for f in findings if f.severity == "warning")
    infos = sum(1 for f in findings if f.severity == "info")
    health_score = compute_health_score(errors, warnings)

    counts_by_code: dict[str, int] = {}
    for f in findings:
        counts_by_code[f.code] = counts_by_code.get(f.code, 0) + 1

    report = BaselineReport(
        summary={
            "errors": errors,
            "warnings": warnings,
            "infos": infos,
            "total_findings": len(findings),
            "health_score": health_score,
        },
        counts_by_code=counts_by_code,
        findings=findings,
        error_log_mtime=error_log_mtime,
        error_log_summary=error_log_summary,
    )
    return report, out_cache


def compute_health_score(errors: int, warnings: int) -> int:
    """Compute 0..100 playset health score from active error and warning counts."""
    return max(0, 100 - min(60, 15 * errors) - min(40, 2 * warnings))


def overlay_baseline_triage(
    report: BaselineReport,
    ignored_map: dict[str, dict[str, Any]],
    *,
    include_ignored: bool = False,
) -> dict[str, Any]:
    """Overlay evidence-bound Baseline triage ignores and recompute active summary/health."""
    annotated: list[tuple[AuditFinding, bool, dict[str, Any] | None]] = []
    active_findings: list[AuditFinding] = []
    ignored_count = 0

    for f in report.findings:
        rec = ignored_map.get(f"baseline:{f.finding_id}")
        is_ignored = rec is not None and rec.get("evidence_hash") == f.evidence_hash
        annotated.append((f, is_ignored, rec))
        if is_ignored:
            ignored_count += 1
        else:
            active_findings.append(f)

    errors = sum(1 for f in active_findings if f.severity == "error")
    warnings = sum(1 for f in active_findings if f.severity == "warning")
    infos = sum(1 for f in active_findings if f.severity == "info")
    summary = {
        "errors": errors,
        "warnings": warnings,
        "infos": infos,
        "total_findings": len(active_findings),
        "health_score": compute_health_score(errors, warnings),
    }

    counts_by_code: dict[str, int] = {}
    for f in active_findings:
        counts_by_code[f.code] = counts_by_code.get(f.code, 0) + 1

    visible = annotated if include_ignored else [item for item in annotated if not item[1]]
    serialized_findings: list[dict[str, Any]] = []
    for f, is_ignored, rec in visible:
        item = asdict(f)
        item["ignored"] = is_ignored
        item["ignored_at"] = rec.get("ignored_at") if (is_ignored and rec is not None) else None
        serialized_findings.append(item)

    return {
        "summary": summary,
        "counts_by_code": counts_by_code,
        "ignored_count": ignored_count,
        "findings": serialized_findings,
        "error_log_mtime": report.error_log_mtime,
        "error_log_summary": report.error_log_summary,
    }
