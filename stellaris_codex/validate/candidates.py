"""Disabled-mod triage scorecard with lock-free manifest building and O(1) intersection scoring."""

from __future__ import annotations

import posixpath
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from stellaris_codex.index.cache import LayerManifest, build_or_load_layer_manifest
from stellaris_codex.index.resolver import WorldIndex
from stellaris_codex.index.rules import lookup_folder_rule
from stellaris_codex.model.types import GameVersionInfo, ModDescriptor, Playset
from stellaris_codex.validate.baseline import _strip_fork_suffix
from stellaris_codex.validate.rules import (
    RiskTier,
    VersionDetail,
    analyze_version_signals,
    is_gameplay_path,
    is_ignored_metadata_path,
    match_dependency_name,
)

_TIER_RANK: dict[RiskTier, int] = {
    "Blocked": 0,
    "Conflict": 1,
    "Caution": 2,
    "Clean": 3,
}


@dataclass(frozen=True)
class ActiveLookupMaps:
    """Immutable snapshot of active-playset files and objects for lock-free candidate scoring."""

    vanilla_files: frozenset[str]
    active_mod_files: frozenset[str]
    active_mod_dir_counts: dict[str, int]
    active_gameplay_objects: frozenset[tuple[str, str]]
    active_asset_objects: frozenset[tuple[str, str]]
    compat_version: str | None = None


@dataclass(frozen=True)
class CandidateScore:
    registry_id: str
    name: str
    risk_tier: RiskTier
    reasons: list[str]
    mod_file_conflicts: int
    mod_object_conflicts: int
    asset_conflicts: int
    vanilla_overrides: int
    missing_dependencies: list[str]
    disabled_dependencies: list[str]
    supported_version: str
    version_detail: VersionDetail
    confirmed_for_game: bool
    confirmed_snippet: str
    author_warning: bool
    warning_snippet: str
    steam_delisted: bool
    steam_updated_at: int | None
    is_outdated: bool
    in_playset: bool


@dataclass
class CandidatesReport:
    scanned: bool
    total_candidates: int
    scanned_count: int
    tier_counts: dict[str, int] = field(
        default_factory=lambda: {"Blocked": 0, "Conflict": 0, "Caution": 0, "Clean": 0}
    )
    items: list[CandidateScore] = field(default_factory=list)


def build_active_lookup_maps(
    world_index: WorldIndex,
    compat_version: str | None = None,
) -> ActiveLookupMaps:
    """Snapshot vanilla files, active mod files, and destructive active objects from `WorldIndex`."""
    vanilla_files: set[str] = set()
    for layer in world_index.layers:
        if layer.layer_index == 0:
            for relpath in layer.manifest.files:
                if not is_ignored_metadata_path(relpath):
                    vanilla_files.add(relpath)
            break

    active_mod_files: set[str] = set()
    active_mod_dir_counts: dict[str, int] = defaultdict(int)
    active_gameplay_objects: set[tuple[str, str]] = set()
    active_asset_objects: set[tuple[str, str]] = set()

    for relpath, (layer_idx, fe) in world_index.active_files.items():
        if layer_idx == 0 or is_ignored_metadata_path(relpath):
            continue
        active_mod_files.add(relpath)
        active_mod_dir_counts[posixpath.dirname(relpath)] += 1

        if not fe.objects:
            continue
        category, rule_spec = lookup_folder_rule(relpath, compat_version=compat_version)
        if rule_spec.rule in ("FILE_ONLY", "MERGE", "DUPL"):
            continue
        group_cat = "localisation/english" if rule_spec.rule in ("LOCA_REPLACE", "LOCA_ORDINARY") else category
        target_set = active_gameplay_objects if is_gameplay_path(relpath) else active_asset_objects
        for obj in fe.objects:
            target_set.add((group_cat, obj.object_id))

    return ActiveLookupMaps(
        vanilla_files=frozenset(vanilla_files),
        active_mod_files=frozenset(active_mod_files),
        active_mod_dir_counts=dict(active_mod_dir_counts),
        active_gameplay_objects=frozenset(active_gameplay_objects),
        active_asset_objects=frozenset(active_asset_objects),
        compat_version=compat_version,
    )


def _target_exists(desc: ModDescriptor) -> bool:
    if desc.archive is not None:
        return desc.archive.is_file()
    if desc.path is not None:
        return desc.path.is_dir()
    return False


def _compute_is_outdated(
    desc: ModDescriptor,
    steam_updated_at: int | None,
    user_dir: Path | None,
    acf_installed_times: dict[str, int] | None,
    acf_latest_times: dict[str, int] | None,
) -> bool:
    wid = desc.remote_file_id
    local_ts = acf_installed_times.get(wid) if (wid and acf_installed_times) else None
    if local_ts is None and user_dir is not None:
        mod_file = user_dir / desc.registry_id
        if mod_file.is_file():
            try:
                local_ts = int(mod_file.stat().st_mtime)
            except OSError:
                local_ts = None

    steam_ts = steam_updated_at
    if steam_ts is None and wid and acf_latest_times and wid in acf_latest_times:
        steam_ts = acf_latest_times[wid]

    return bool(steam_ts is not None and local_ts is not None and steam_ts > local_ts)


def _get_candidate_descriptors(
    playset: Playset | None,
    descriptors: dict[str, ModDescriptor],
) -> tuple[list[ModDescriptor], set[str], set[str]]:
    enabled_ids: set[str] = set()
    in_playset_ids: set[str] = set()
    if playset is not None:
        for item in playset.items:
            if item.type != "mod" or not item.registry_id:
                continue
            in_playset_ids.add(item.registry_id)
            if item.enabled:
                enabled_ids.add(item.registry_id)

    candidates = [
        desc
        for reg_id, desc in descriptors.items()
        if reg_id not in enabled_ids
    ]
    return candidates, enabled_ids, in_playset_ids


def score_candidates_from_manifests(
    playset: Playset | None,
    lookup_maps: ActiveLookupMaps,
    descriptors: dict[str, ModDescriptor],
    manifests: dict[str, LayerManifest],
    steam_items: dict[str, dict[str, Any]] | None = None,
    game_version: GameVersionInfo | None = None,
    user_dir: Path | None = None,
    acf_installed_times: dict[str, int] | None = None,
    acf_latest_times: dict[str, int] | None = None,
    fork_upstream_map: Mapping[str, str] | None = None,
) -> CandidatesReport:
    """Score candidate (disabled or unlisted) mods against pre-built `ActiveLookupMaps` and manifests."""
    steam_map = steam_items or {}
    candidates, enabled_ids, in_playset_ids = _get_candidate_descriptors(playset, descriptors)

    installed_names: dict[str, list[str]] = defaultdict(list)
    for desc in descriptors.values():
        installed_names[desc.name].append(desc.registry_id)

    if fork_upstream_map:
        for upstream_id, fork_id in fork_upstream_map.items():
            if fork_id not in enabled_ids:
                continue
            up_desc = descriptors.get(upstream_id)
            if up_desc is not None and fork_id not in installed_names[up_desc.name]:
                installed_names[up_desc.name].append(fork_id)
            fork_desc = descriptors.get(fork_id)
            if fork_desc is not None:
                base = _strip_fork_suffix(fork_desc.name)
                if base and fork_id not in installed_names[base]:
                    installed_names[base].append(fork_id)

    scored: list[CandidateScore] = []
    tier_counts = {"Blocked": 0, "Conflict": 0, "Caution": 0, "Clean": 0}

    for desc in candidates:
        target_ok = _target_exists(desc)
        manifest = manifests.get(desc.registry_id)

        mod_file_conflicts = 0
        mod_object_conflicts = 0
        asset_conflicts = 0
        vanilla_overrides = 0
        replace_path_clobbers = 0

        if target_ok and manifest is not None:
            for relpath, fe in manifest.files.items():
                if is_ignored_metadata_path(relpath):
                    continue
                if relpath in lookup_maps.active_mod_files:
                    if is_gameplay_path(relpath):
                        mod_file_conflicts += 1
                    else:
                        asset_conflicts += 1
                if relpath in lookup_maps.vanilla_files:
                    vanilla_overrides += 1

                if not fe.objects:
                    continue
                category, rule_spec = lookup_folder_rule(relpath, compat_version=lookup_maps.compat_version)
                if rule_spec.rule in ("FILE_ONLY", "MERGE", "DUPL"):
                    continue
                group_cat = (
                    "localisation/english"
                    if rule_spec.rule in ("LOCA_REPLACE", "LOCA_ORDINARY")
                    else category
                )
                is_gp = is_gameplay_path(relpath)
                for obj in fe.objects:
                    obj_key = (group_cat, obj.object_id)
                    if (
                        obj_key in lookup_maps.active_gameplay_objects
                        or obj_key in lookup_maps.active_asset_objects
                    ):
                        if is_gp or obj_key in lookup_maps.active_gameplay_objects:
                            mod_object_conflicts += 1
                        else:
                            asset_conflicts += 1

            for rp in desc.replace_path:
                norm_rp = rp.replace("\\", "/").strip("/").lower()
                if not norm_rp:
                    continue
                clobbered = lookup_maps.active_mod_dir_counts.get(norm_rp, 0)
                if clobbered > 0:
                    mod_file_conflicts += clobbered
                    replace_path_clobbers += clobbered

        missing_deps: list[str] = []
        disabled_deps: list[str] = []
        for dep_name in desc.dependencies:
            match_kind, matched_ids = match_dependency_name(dep_name, installed_names)
            if match_kind == "missing" or not matched_ids:
                missing_deps.append(dep_name)
            elif not any(
                tid in enabled_ids
                or (
                    fork_upstream_map is not None
                    and fork_upstream_map.get(tid) in enabled_ids
                )
                for tid in matched_ids
            ):
                disabled_deps.append(dep_name)

        steam_entry = steam_map.get(desc.remote_file_id) if desc.remote_file_id else None
        vs = analyze_version_signals(desc, game_version, steam_entry)
        is_outdated = _compute_is_outdated(
            desc,
            vs.steam_updated_at,
            user_dir,
            acf_installed_times,
            acf_latest_times,
        )

        reasons: list[str] = []
        if not target_ok:
            reasons.append("Mod files missing on disk")
        if vs.version_detail == "major_older":
            reasons.append(f"Targets older major version ({desc.supported_version or 'unknown'})")
        if mod_object_conflicts > 0:
            reasons.append(f"{mod_object_conflicts} gameplay object conflict(s)")
        if mod_file_conflicts > 0:
            if replace_path_clobbers > 0:
                reasons.append(
                    f"{mod_file_conflicts} gameplay file/replace_path conflict(s)"
                )
            else:
                reasons.append(f"{mod_file_conflicts} gameplay file conflict(s)")
        if asset_conflicts > 0:
            reasons.append(f"{asset_conflicts} non-gameplay asset/localisation conflict(s)")
        if vanilla_overrides > 0:
            reasons.append(f"{vanilla_overrides} vanilla file override(s)")
        if vs.version_detail in ("minor_older", "invalid"):
            reasons.append(f"Version status: {vs.version_detail} ({desc.supported_version or 'none'})")
        if vs.author_warning:
            reasons.append("Author deprecation/obsolete warning")
        if vs.steam_delisted:
            reasons.append("No Workshop details (may be unlisted, hidden or removed)")
        if disabled_deps:
            reasons.append(f"{len(disabled_deps)} disabled dependency hint(s)")
        if desc.parse_warnings:
            reasons.append(f"{len(desc.parse_warnings)} .mod parse warning(s)")

        if not target_ok or vs.version_detail == "major_older":
            risk_tier: RiskTier = "Blocked"
        elif mod_file_conflicts + mod_object_conflicts > 0:
            risk_tier = "Conflict"
        elif (
            asset_conflicts > 0
            or vanilla_overrides > 0
            or vs.version_detail in ("minor_older", "invalid")
            or vs.author_warning
            or vs.steam_delisted
            or bool(disabled_deps)
            or bool(desc.parse_warnings)
        ):
            risk_tier = "Caution"
        else:
            risk_tier = "Clean"

        tier_counts[risk_tier] += 1
        scored.append(
            CandidateScore(
                registry_id=desc.registry_id,
                name=desc.name,
                risk_tier=risk_tier,
                reasons=reasons,
                mod_file_conflicts=mod_file_conflicts,
                mod_object_conflicts=mod_object_conflicts,
                asset_conflicts=asset_conflicts,
                vanilla_overrides=vanilla_overrides,
                missing_dependencies=missing_deps,
                disabled_dependencies=disabled_deps,
                supported_version=desc.supported_version,
                version_detail=vs.version_detail,
                confirmed_for_game=vs.confirmed_for_game,
                confirmed_snippet=vs.confirmed_snippet,
                author_warning=vs.author_warning,
                warning_snippet=vs.warning_snippet,
                steam_delisted=vs.steam_delisted,
                steam_updated_at=vs.steam_updated_at,
                is_outdated=is_outdated,
                in_playset=desc.registry_id in in_playset_ids,
            )
        )

    scored.sort(
        key=lambda c: (
            _TIER_RANK[c.risk_tier],
            -(c.mod_object_conflicts + c.mod_file_conflicts),
            -c.asset_conflicts,
            c.name.lower(),
        )
    )

    return CandidatesReport(
        scanned=True,
        total_candidates=len(candidates),
        scanned_count=len(scored),
        tier_counts=tier_counts,
        items=scored,
    )


def scan_candidates(
    playset: Playset | None,
    world_index: WorldIndex,
    descriptors: dict[str, ModDescriptor],
    cache_dir: Path,
    steam_items: dict[str, dict[str, Any]] | None = None,
    game_version: GameVersionInfo | None = None,
    user_dir: Path | None = None,
    acf_installed_times: dict[str, int] | None = None,
    acf_latest_times: dict[str, int] | None = None,
    manifests: dict[str, LayerManifest] | None = None,
    write_cache: bool = True,
    fork_upstream_map: Mapping[str, str] | None = None,
) -> CandidatesReport:
    """Build/load cached manifests for candidate mods and score them against `WorldIndex`."""
    compat_version = game_version.mods_compatibility_version if game_version else None
    lookup_maps = build_active_lookup_maps(world_index, compat_version=compat_version)

    candidates, _, _ = _get_candidate_descriptors(playset, descriptors)
    candidate_manifests: dict[str, LayerManifest] = dict(manifests) if manifests else {}
    for desc in candidates:
        if desc.registry_id in candidate_manifests:
            continue
        if not _target_exists(desc):
            continue
        manifest, _ = build_or_load_layer_manifest(
            cache_dir,
            layer_key=desc.registry_id,
            root_path=desc.path,
            archive_path=desc.archive,
            write_cache=write_cache,
        )
        candidate_manifests[desc.registry_id] = manifest

    return score_candidates_from_manifests(
        playset=playset,
        lookup_maps=lookup_maps,
        descriptors=descriptors,
        manifests=candidate_manifests,
        steam_items=steam_items,
        game_version=game_version,
        user_dir=user_dir,
        acf_installed_times=acf_installed_times,
        acf_latest_times=acf_latest_times,
        fork_upstream_map=fork_upstream_map,
    )
