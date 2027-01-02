"""Changed vanilla snapshot overlap engine and lazy unified diff loader.

Pure-Python module (no FastAPI or ``stellaris_codex.api`` imports) that compares
two archived vanilla snapshots from ``VanillaSnapshotStore``, intersects changed
files and Clausewitz/localisation objects with active playset mod layers, and
produces on-demand ``Old Vanilla -> New Vanilla -> Mod`` unified diffs.
"""

from __future__ import annotations

import difflib
import re
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any, Literal, TypeVar

from stellaris_codex.index.cache import parse_manifest_file_objects
from stellaris_codex.index.resolver import WorldIndex, read_layer_bytes, split_lines
from stellaris_codex.index.rules import RuleSpec, lookup_folder_rule
from stellaris_codex.index.vfs import VfsLayerInput
from stellaris_codex.model.types import ConflictRecord, FileEntry
from stellaris_codex.vanilla_snapshots import VanillaSnapshotStore, validate_snapshot_key

MAX_OVERLAP_ITEMS = 1000
DEFAULT_READ_MAX_BYTES = 2_000_000
DEFAULT_DIFF_MAX_BYTES = 512_000

_VERSION_PREFIX_RE = re.compile(r"^(\d+(?:\.\d+)*)")
_T = TypeVar("_T")


@dataclass(frozen=True)
class ChangedVanillaObject:
    group_category: str
    object_id: str
    kind: str
    change: Literal["added", "removed", "modified"]
    old_relpath: str | None
    new_relpath: str | None


@dataclass(frozen=True)
class ModOverlapItem:
    registry_id: str
    mod_name: str
    vanilla_relpath: str
    mod_relpath: str
    display_path: str
    category: str
    vanilla_change: Literal["modified", "removed", "added"]
    overlap_scope: Literal["file", "object"]
    object_id: str | None
    object_kind: str | None
    object_change: Literal["modified", "removed", "added"] | None
    is_winner: bool
    overridden_by: str | None
    old_vanilla_relpath: str | None = None
    new_vanilla_relpath: str | None = None


@dataclass(frozen=True)
class VanillaOverlapReport:
    available: bool
    reason: str | None
    old_snapshot_id: str | None
    new_snapshot_id: str | None
    changed_vanilla_file_count: int
    modified_vanilla_file_count: int
    removed_vanilla_file_count: int
    added_vanilla_file_count: int
    total_overlaps: int
    active_overlaps: int
    overridden_overlaps: int
    warnings: list[str]
    truncated: bool
    total_items: int
    per_mod_counts: dict[str, dict[str, int]]
    items: list[ModOverlapItem]


@dataclass(frozen=True)
class OverlapDiffResult:
    vanilla_relpath: str
    mod_relpath: str
    object_id: str | None
    mod_registry_id: str
    mod_name: str
    old_snapshot_id: str
    new_snapshot_id: str
    old_vs_new_diff: str
    new_vs_mod_diff: str
    old_vanilla_truncated: bool
    new_vanilla_truncated: bool
    mod_truncated: bool
    diff_truncated: bool
    object_slice_fallback: bool


@dataclass(frozen=True)
class WinnerLookup:
    layer_name_by_idx: dict[int, str]
    replace_path_suppressors: dict[str, str]
    loca_conflicts: dict[tuple[str, str], ConflictRecord]
    truncated_objects: dict[tuple[int, str, str], str]


def _normalize_relpath(relpath: str) -> str:
    return relpath.replace("\\", "/").lstrip("/").lower()


def parse_snapshot_version_tuple(snapshot_id: str) -> tuple[int, ...] | None:
    """Parse leading numeric version segments (e.g. ``'4.6.2-9281'`` -> ``(4, 6, 2)``)."""
    if not isinstance(snapshot_id, str):
        return None
    match = _VERSION_PREFIX_RE.match(snapshot_id.strip())
    if match is None:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def group_category_for_relpath(
    relpath: str, compat_version: str | None = None
) -> tuple[str, RuleSpec]:
    """Return ``(group_category, rule_spec)`` matching ``resolve_world_index`` grouping."""
    category, rule_spec = lookup_folder_rule(relpath, compat_version=compat_version)
    group_cat = (
        "localisation/english"
        if rule_spec.rule in ("LOCA_REPLACE", "LOCA_ORDINARY")
        else category
    )
    return group_cat, rule_spec


def build_winner_lookup(world_index: WorldIndex) -> WinnerLookup:
    """Precompute layer-name, ``replace_path``, localisation, and truncation lookups."""
    layer_name_by_idx = {
        layer.layer_index: layer.mod_name for layer in world_index.layers
    }
    replace_path_suppressors: dict[str, str] = {}
    loca_conflicts: dict[tuple[str, str], ConflictRecord] = {}
    for conflict in world_index.conflicts:
        if conflict.rule == "REPLACE_PATH":
            replace_path_suppressors[_normalize_relpath(conflict.key)] = (
                layer_name_by_idx.get(conflict.winner_layer, "replace_path")
            )
        if conflict.category.startswith("localisation"):
            loca_conflicts[(conflict.category, conflict.key)] = conflict
    truncated_objects: dict[tuple[int, str, str], str] = {}
    for rec in world_index.truncated_files:
        reason = f"truncated by {rec.earlier_mod} ({rec.trigger_key})"
        for key in rec.dropped_keys:
            truncated_objects[(rec.truncated_layer, rec.truncated_relpath, key)] = reason
        for key in rec.lost_keys:
            truncated_objects[(rec.truncated_layer, rec.truncated_relpath, key)] = reason
    return WinnerLookup(
        layer_name_by_idx=layer_name_by_idx,
        replace_path_suppressors=replace_path_suppressors,
        loca_conflicts=loca_conflicts,
        truncated_objects=truncated_objects,
    )


def classify_hit_winner(
    world_index: WorldIndex,
    lookup: WinnerLookup,
    layer: VfsLayerInput,
    fe: FileEntry,
    *,
    group_category: str,
    rule_spec: RuleSpec,
    object_id: str | None = None,
) -> tuple[bool, str | None]:
    """Return ``(is_winner, overridden_by)`` across Tier 1 and Tier 2 rules."""
    active = world_index.active_files.get(fe.relpath)
    if active is None:
        return (False, lookup.replace_path_suppressors.get(fe.relpath, "replace_path"))
    if active[0] != layer.layer_index:
        return (False, lookup.layer_name_by_idx.get(active[0], "another mod"))
    if object_id is None:
        return (True, None)
    trunc_reason = lookup.truncated_objects.get(
        (layer.layer_index, fe.relpath, object_id)
    )
    if trunc_reason is not None:
        return (False, trunc_reason)
    if rule_spec.rule in ("MERGE", "DUPL"):
        return (True, None)
    if group_category.startswith("localisation"):
        conflict = lookup.loca_conflicts.get((group_category, object_id))
        if conflict is not None and conflict.winner_layer != layer.layer_index:
            return (
                False,
                lookup.layer_name_by_idx.get(conflict.winner_layer, "another mod"),
            )
        return (True, None)
    winning = world_index.winning_objects.get((group_category, object_id))
    if winning is not None and winning.winner_layer != layer.layer_index:
        return (False, winning.winner_mod)
    return (True, None)


def round_robin_cap(
    items_by_mod: dict[str, list[_T]], limit: int
) -> tuple[list[_T], bool]:
    """Select up to ``limit`` items round-robin across mods sorted by ``registry_id``."""
    total = sum(len(v) for v in items_by_mod.values())
    if limit <= 0:
        return ([], total > 0)
    mod_ids = sorted(items_by_mod.keys())
    if total <= limit:
        combined: list[_T] = []
        for mid in mod_ids:
            combined.extend(items_by_mod[mid])
        return (combined, False)

    selected: list[_T] = []
    idx = 0
    while len(selected) < limit:
        progressed = False
        for mid in mod_ids:
            bucket = items_by_mod[mid]
            if idx < len(bucket):
                selected.append(bucket[idx])
                progressed = True
                if len(selected) >= limit:
                    break
        if not progressed:
            break
        idx += 1
    return (selected, total > len(selected))


def _unavailable_report(
    old_snapshot_id: str | None,
    new_snapshot_id: str | None,
    reason: str,
) -> VanillaOverlapReport:
    return VanillaOverlapReport(
        available=False,
        reason=reason,
        old_snapshot_id=old_snapshot_id,
        new_snapshot_id=new_snapshot_id,
        changed_vanilla_file_count=0,
        modified_vanilla_file_count=0,
        removed_vanilla_file_count=0,
        added_vanilla_file_count=0,
        total_overlaps=0,
        active_overlaps=0,
        overridden_overlaps=0,
        warnings=[],
        truncated=False,
        total_items=0,
        per_mod_counts={},
        items=[],
    )


def _collect_changed_file_objects(
    text_files: dict[str, dict[str, Any]],
    relpaths: set[str],
    compat_version: str | None,
) -> dict[tuple[str, str, str], list[tuple[str, str]]]:
    collected: dict[tuple[str, str, str], list[tuple[str, str]]] = defaultdict(list)
    for relpath in sorted(relpaths):
        entry = text_files.get(relpath)
        if not isinstance(entry, dict):
            continue
        group_cat, rule_spec = group_category_for_relpath(
            relpath, compat_version=compat_version
        )
        if rule_spec.rule == "FILE_ONLY":
            continue
        for obj in entry.get("objects") or ():
            if not isinstance(obj, dict):
                continue
            obj_id = obj.get("object_id")
            kind = obj.get("kind")
            norm_hash = obj.get("normalized_hash")
            if not isinstance(obj_id, str) or not isinstance(kind, str):
                continue
            collected[(group_cat, obj_id, kind)].append(
                (relpath, str(norm_hash) if norm_hash is not None else "")
            )
    return collected


def analyze_vanilla_overlap(
    store: VanillaSnapshotStore,
    world_index: WorldIndex,
    old_snapshot_id: str,
    new_snapshot_id: str,
    *,
    compat_version: str | None = None,
    max_items: int = MAX_OVERLAP_ITEMS,
) -> VanillaOverlapReport:
    """Compare two vanilla snapshots and intersect changes with active mod layers."""
    try:
        old_key = validate_snapshot_key(old_snapshot_id)
        old_index = store.read_snapshot_index(old_key)
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, KeyError) as exc:
        return _unavailable_report(
            old_snapshot_id,
            new_snapshot_id,
            f"Could not read old vanilla snapshot '{old_snapshot_id}': {exc}",
        )

    try:
        new_key = validate_snapshot_key(new_snapshot_id)
        new_index = store.read_snapshot_index(new_key)
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, KeyError) as exc:
        return _unavailable_report(
            old_key,
            new_snapshot_id,
            f"Could not read new vanilla snapshot '{new_snapshot_id}': {exc}",
        )

    warnings: list[str] = []
    if old_index.get("cache_version") != new_index.get("cache_version"):
        warnings.append(
            f"Snapshot cache versions differ ({old_index.get('cache_version')} vs "
            f"{new_index.get('cache_version')}); object-level diffs in modified files "
            "may include newly indexed folders from a Codex parser upgrade."
        )

    old_ver = parse_snapshot_version_tuple(old_key)
    new_ver = parse_snapshot_version_tuple(new_key)
    if old_ver is not None and new_ver is not None and old_ver > new_ver:
        warnings.append(
            f"From snapshot ({old_key}) is newer than To snapshot ({new_key}); "
            "added/removed labels are inverted."
        )

    old_text: dict[str, dict[str, Any]] = old_index["text_files"]
    new_text: dict[str, dict[str, Any]] = new_index["text_files"]
    old_keys = set(old_text.keys())
    new_keys = set(new_text.keys())

    added_files = new_keys - old_keys
    removed_files = old_keys - new_keys
    modified_files = {
        rel
        for rel in (old_keys & new_keys)
        if old_text[rel].get("sha256") != new_text[rel].get("sha256")
    }

    file_changes: dict[str, Literal["modified", "removed", "added"]] = {}
    for rel in added_files:
        file_changes[rel] = "added"
    for rel in removed_files:
        file_changes[rel] = "removed"
    for rel in modified_files:
        file_changes[rel] = "modified"

    changed_old_paths = modified_files | removed_files
    changed_new_paths = modified_files | added_files

    old_obj_map = _collect_changed_file_objects(
        old_text, changed_old_paths, compat_version
    )
    new_obj_map = _collect_changed_file_objects(
        new_text, changed_new_paths, compat_version
    )

    changed_objects: dict[tuple[str, str, str], ChangedVanillaObject] = {}
    for obj_key in set(old_obj_map.keys()) | set(new_obj_map.keys()):
        group_cat, obj_id, kind = obj_key
        old_entries = old_obj_map.get(obj_key, [])
        new_entries = new_obj_map.get(obj_key, [])
        old_counts = Counter(h for _, h in old_entries)
        new_counts = Counter(h for _, h in new_entries)
        if old_counts == new_counts:
            continue
        removed_hashes = old_counts - new_counts
        added_hashes = new_counts - old_counts
        old_rel = next((r for r, h in old_entries if h in removed_hashes), None)
        new_rel = next((r for r, h in new_entries if h in added_hashes), None)
        if removed_hashes and added_hashes:
            change: Literal["added", "removed", "modified"] = "modified"
        elif removed_hashes:
            change = "removed"
        else:
            change = "added"
        changed_objects[obj_key] = ChangedVanillaObject(
            group_category=group_cat,
            object_id=obj_id,
            kind=kind,
            change=change,
            old_relpath=old_rel,
            new_relpath=new_rel,
        )

    lookup = build_winner_lookup(world_index)
    items_by_mod: dict[str, list[ModOverlapItem]] = defaultdict(list)
    per_mod_counts: dict[str, dict[str, int]] = {}
    total_overlaps = 0
    active_overlaps = 0
    overridden_overlaps = 0

    def _record_item(item: ModOverlapItem) -> None:
        nonlocal total_overlaps, active_overlaps, overridden_overlaps
        items_by_mod[item.registry_id].append(item)
        counts = per_mod_counts.setdefault(
            item.registry_id, {"active": 0, "overridden": 0}
        )
        total_overlaps += 1
        if item.is_winner:
            counts["active"] += 1
            active_overlaps += 1
        else:
            counts["overridden"] += 1
            overridden_overlaps += 1

    for layer in world_index.layers:
        if layer.layer_index <= 0:
            continue
        for fe in layer.manifest.files.values():
            group_cat, rule_spec = group_category_for_relpath(
                fe.relpath, compat_version=compat_version
            )
            emitted_object_overlap = False
            if rule_spec.rule != "FILE_ONLY" and fe.objects:
                for obj in fe.objects:
                    changed_obj = changed_objects.get(
                        (group_cat, obj.object_id, obj.kind)
                    )
                    if changed_obj is None:
                        continue
                    vanilla_relpath = (
                        changed_obj.new_relpath or changed_obj.old_relpath or fe.relpath
                    )
                    vchange = file_changes.get(vanilla_relpath, changed_obj.change)
                    is_winner, overridden_by = classify_hit_winner(
                        world_index,
                        lookup,
                        layer,
                        fe,
                        group_category=group_cat,
                        rule_spec=rule_spec,
                        object_id=obj.object_id,
                    )
                    _record_item(
                        ModOverlapItem(
                            registry_id=layer.registry_id,
                            mod_name=layer.mod_name,
                            vanilla_relpath=vanilla_relpath,
                            mod_relpath=fe.relpath,
                            display_path=fe.display_path,
                            category=group_cat,
                            vanilla_change=vchange,
                            overlap_scope="object",
                            object_id=obj.object_id,
                            object_kind=obj.kind,
                            object_change=changed_obj.change,
                            is_winner=is_winner,
                            overridden_by=overridden_by,
                            old_vanilla_relpath=changed_obj.old_relpath,
                            new_vanilla_relpath=changed_obj.new_relpath,
                        )
                    )
                    emitted_object_overlap = True

            if fe.relpath in file_changes:
                vchange = file_changes[fe.relpath]
                has_missing_new_to_file_object = False
                if (
                    vchange == "modified"
                    and rule_spec.rule != "FILE_ONLY"
                    and emitted_object_overlap
                ):
                    mod_object_keys = {
                        (obj.object_id, obj.kind) for obj in fe.objects
                    }
                    old_entry = old_text.get(fe.relpath)
                    old_file_keys: set[tuple[str, str]] = set()
                    if isinstance(old_entry, dict):
                        for obj in old_entry.get("objects") or ():
                            if not isinstance(obj, dict):
                                continue
                            obj_id = obj.get("object_id")
                            kind = obj.get("kind")
                            if isinstance(obj_id, str) and isinstance(kind, str):
                                old_file_keys.add((obj_id, kind))
                    new_entry = new_text.get(fe.relpath)
                    if isinstance(new_entry, dict):
                        for obj in new_entry.get("objects") or ():
                            if not isinstance(obj, dict):
                                continue
                            obj_id = obj.get("object_id")
                            kind = obj.get("kind")
                            if not isinstance(obj_id, str) or not isinstance(kind, str):
                                continue
                            key_pair = (obj_id, kind)
                            if (
                                key_pair not in old_file_keys
                                and key_pair not in mod_object_keys
                            ):
                                has_missing_new_to_file_object = True
                                break
                if (
                    rule_spec.rule == "FILE_ONLY"
                    or vchange in ("removed", "added")
                    or not emitted_object_overlap
                    or has_missing_new_to_file_object
                ):
                    is_winner, overridden_by = classify_hit_winner(
                        world_index,
                        lookup,
                        layer,
                        fe,
                        group_category=group_cat,
                        rule_spec=rule_spec,
                        object_id=None,
                    )
                    _record_item(
                        ModOverlapItem(
                            registry_id=layer.registry_id,
                            mod_name=layer.mod_name,
                            vanilla_relpath=fe.relpath,
                            mod_relpath=fe.relpath,
                            display_path=fe.display_path,
                            category=group_cat,
                            vanilla_change=vchange,
                            overlap_scope="file",
                            object_id=None,
                            object_kind=None,
                            object_change=None,
                            is_winner=is_winner,
                            overridden_by=overridden_by,
                            old_vanilla_relpath=None if vchange == "added" else fe.relpath,
                            new_vanilla_relpath=None if vchange == "removed" else fe.relpath,
                        )
                    )

    for bucket in items_by_mod.values():
        bucket.sort(
            key=lambda item: (
                not item.is_winner,
                item.mod_relpath,
                item.object_id or "",
            )
        )

    items, truncated = round_robin_cap(items_by_mod, max_items)
    return VanillaOverlapReport(
        available=True,
        reason=None,
        old_snapshot_id=old_key,
        new_snapshot_id=new_key,
        changed_vanilla_file_count=(
            len(modified_files) + len(removed_files) + len(added_files)
        ),
        modified_vanilla_file_count=len(modified_files),
        removed_vanilla_file_count=len(removed_files),
        added_vanilla_file_count=len(added_files),
        total_overlaps=total_overlaps,
        active_overlaps=active_overlaps,
        overridden_overlaps=overridden_overlaps,
        warnings=warnings,
        truncated=truncated,
        total_items=total_overlaps,
        per_mod_counts=per_mod_counts,
        items=items,
    )


def _slice_lines(text: str, start_line: int, end_line: int) -> str | None:
    lines = split_lines(text)
    if start_line < 1 or end_line < start_line or start_line > len(lines):
        return None
    sliced = "".join(lines[start_line - 1 : end_line])
    return sliced if sliced else None


def _slice_vanilla_object(
    text: str, norm_relpath: str, object_id: str
) -> tuple[str, bool]:
    if not text:
        return ("", False)
    objs, warnings = parse_manifest_file_objects(text.encode("utf-8"), norm_relpath)
    match = next((o for o in objs if o.object_id == object_id), None)
    if match is None:
        if objs or not warnings:
            return ("", False)
        return (text, True)
    sliced = _slice_lines(text, match.start_line, match.end_line)
    if sliced is None:
        return (text, True)
    return (sliced, False)


def _slice_mod_object(
    text: str, fe: FileEntry, object_id: str
) -> tuple[str, bool]:
    if not text:
        return ("", False)
    match = next((o for o in fe.objects if o.object_id == object_id), None)
    if match is None:
        return (text, True)
    sliced = _slice_lines(text, match.start_line, match.end_line)
    if sliced is None:
        return (text, True)
    return (sliced, False)


def _clip_diff_utf8(diff_text: str, max_bytes: int) -> tuple[str, bool]:
    raw = diff_text.encode("utf-8")
    if len(raw) <= max_bytes:
        return (diff_text, False)
    clipped = raw[:max_bytes]
    last_nl = clipped.rfind(b"\n")
    if last_nl > 0:
        clipped = clipped[:last_nl]
    return (clipped.decode("utf-8", errors="ignore"), True)


def load_overlap_diff(
    store: VanillaSnapshotStore,
    world_index: WorldIndex,
    old_snapshot_id: str,
    new_snapshot_id: str,
    vanilla_relpath: str,
    mod_relpath: str,
    mod_registry_id: str,
    *,
    object_id: str | None = None,
    old_vanilla_relpath: str | None = None,
    new_vanilla_relpath: str | None = None,
    read_max_bytes: int = DEFAULT_READ_MAX_BYTES,
    diff_max_bytes: int = DEFAULT_DIFF_MAX_BYTES,
) -> OverlapDiffResult:
    """Load lazy unified diffs: ``Old Vanilla -> New Vanilla`` and ``New Vanilla -> Mod``."""
    old_key = validate_snapshot_key(old_snapshot_id)
    new_key = validate_snapshot_key(new_snapshot_id)

    layer = next(
        (
            candidate
            for candidate in world_index.layers
            if candidate.layer_index > 0 and candidate.registry_id == mod_registry_id
        ),
        None,
    )
    if layer is None:
        raise FileNotFoundError(f"Mod layer not found: {mod_registry_id}")

    norm_mod = _normalize_relpath(mod_relpath)
    norm_vanilla = _normalize_relpath(vanilla_relpath)
    if old_vanilla_relpath is None and new_vanilla_relpath is None:
        norm_old_vanilla: str | None = norm_vanilla
        norm_new_vanilla: str | None = norm_vanilla
    else:
        norm_old_vanilla = (
            _normalize_relpath(old_vanilla_relpath)
            if old_vanilla_relpath is not None
            else None
        )
        norm_new_vanilla = (
            _normalize_relpath(new_vanilla_relpath)
            if new_vanilla_relpath is not None
            else None
        )
    fe = layer.manifest.files.get(norm_mod)
    if fe is None:
        raise FileNotFoundError(
            f"File not found in mod manifest for {mod_registry_id}: {norm_mod}"
        )

    for key in (old_key, new_key):
        zip_path = store.snapshots_dir / f"{key}.zip"
        if not zip_path.is_file():
            raise FileNotFoundError(f"Vanilla snapshot not found: {key}")

    if norm_old_vanilla is None:
        old_text, old_truncated = ("", False)
    else:
        try:
            old_text, old_truncated = store.read_snapshot_text(
                old_key, norm_old_vanilla, max_bytes=read_max_bytes
            )
        except FileNotFoundError:
            old_text, old_truncated = ("", False)

    if norm_new_vanilla is None:
        new_text, new_truncated = ("", False)
    else:
        try:
            new_text, new_truncated = store.read_snapshot_text(
                new_key, norm_new_vanilla, max_bytes=read_max_bytes
            )
        except FileNotFoundError:
            new_text, new_truncated = ("", False)

    mod_raw = read_layer_bytes(layer, norm_mod)
    mod_truncated = len(mod_raw) > read_max_bytes
    if mod_truncated:
        mod_raw = mod_raw[:read_max_bytes]
    mod_text = mod_raw.decode("utf-8-sig", errors="replace")

    object_slice_fallback = False
    if object_id is not None:
        old_text, old_fb = (
            _slice_vanilla_object(old_text, norm_old_vanilla, object_id)
            if norm_old_vanilla is not None
            else ("", False)
        )
        new_text, new_fb = (
            _slice_vanilla_object(new_text, norm_new_vanilla, object_id)
            if norm_new_vanilla is not None
            else ("", False)
        )
        mod_text, mod_fb = _slice_mod_object(mod_text, fe, object_id)
        object_slice_fallback = old_fb or new_fb or mod_fb

    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()
    mod_lines = mod_text.splitlines()

    old_display_path = norm_old_vanilla or norm_vanilla
    new_display_path = norm_new_vanilla or norm_vanilla

    old_vs_new_raw = "\n".join(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=f"vanilla/{old_key}/{old_display_path}",
            tofile=f"vanilla/{new_key}/{new_display_path}",
            lineterm="",
        )
    )
    new_vs_mod_raw = "\n".join(
        difflib.unified_diff(
            new_lines,
            mod_lines,
            fromfile=f"vanilla/{new_key}/{new_display_path}",
            tofile=f"mod/{mod_registry_id}/{norm_mod}",
            lineterm="",
        )
    )

    old_vs_new_diff, old_new_clipped = _clip_diff_utf8(old_vs_new_raw, diff_max_bytes)
    new_vs_mod_diff, new_mod_clipped = _clip_diff_utf8(new_vs_mod_raw, diff_max_bytes)

    return OverlapDiffResult(
        vanilla_relpath=norm_vanilla,
        mod_relpath=norm_mod,
        object_id=object_id,
        mod_registry_id=layer.registry_id,
        mod_name=layer.mod_name,
        old_snapshot_id=old_key,
        new_snapshot_id=new_key,
        old_vs_new_diff=old_vs_new_diff,
        new_vs_mod_diff=new_vs_mod_diff,
        old_vanilla_truncated=old_truncated,
        new_vanilla_truncated=new_truncated,
        mod_truncated=mod_truncated,
        diff_truncated=old_new_clipped or new_mod_clipped,
        object_slice_fallback=object_slice_fallback,
    )
