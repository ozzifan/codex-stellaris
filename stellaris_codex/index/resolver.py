"""Tier 2 object-level conflict resolver and on-demand layer line reader."""

from __future__ import annotations

import hashlib
import posixpath
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field

from stellaris_codex.index.rules import RuleSpec, lookup_folder_rule
from stellaris_codex.index.vfs import DigestCache, VfsLayerInput, build_vfs_plan
from stellaris_codex.model.types import ConflictRecord, FileEntry, ObjectDef, ProvenanceEntry


@dataclass(frozen=True)
class WinningObject:
    category: str
    object_id: str
    kind: str
    winner_layer: int
    winner_mod: str
    winner_registry_id: str
    relpath: str
    start_line: int
    end_line: int
    conflict_id: str | None
    layer_count: int


@dataclass
class WorldIndex:
    layers: list[VfsLayerInput]
    active_files: dict[str, tuple[int, FileEntry]]
    conflicts: list[ConflictRecord]
    object_count: int = 0
    parse_warnings: list[str] = field(default_factory=list)
    winning_objects: dict[tuple[str, str], WinningObject] = field(default_factory=dict)


def _conflict_id(tier: str, category: str, key: str) -> str:
    return hashlib.sha256(f"{tier}:{category}:{key}".encode("utf-8")).hexdigest()[:16]


def _basename_bytes(fe: FileEntry) -> bytes:
    return posixpath.basename(fe.display_path).encode("utf-8")


def resolve_world_index(
    layers: list[VfsLayerInput],
    compat_version: str | None = None,
    collect_winning_objects: bool = True,
    digest_cache: DigestCache | None = None,
) -> WorldIndex:
    """Run Tier 1 VFS and Tier 2 object-level resolution across ordered layers."""
    ordered_layers = sorted(layers, key=lambda l: l.layer_index)
    layer_by_idx = {l.layer_index: l for l in ordered_layers}

    vfs_plan = build_vfs_plan(ordered_layers, digest_cache=digest_cache)
    conflicts: list[ConflictRecord] = list(vfs_plan.file_conflicts)
    parse_warnings: list[str] = []
    winning_objects: dict[tuple[str, str], WinningObject] = {}

    # Group active objects by (group_category, object_id)
    # Each entry: (layer_index, FileEntry, ObjectDef, RuleSpec)
    grouped: dict[tuple[str, str], list[tuple[int, FileEntry, ObjectDef, RuleSpec]]] = defaultdict(list)
    object_count = 0

    for relpath, (layer_idx, fe) in vfs_plan.active_files.items():
        if not fe.objects:
            continue
        object_count += len(fe.objects)
        category, rule_spec = lookup_folder_rule(relpath, compat_version=compat_version)
        if rule_spec.rule == "FILE_ONLY":
            continue
        group_cat = "localisation/english" if rule_spec.rule in ("LOCA_REPLACE", "LOCA_ORDINARY") else category
        for obj in fe.objects:
            grouped[(group_cat, obj.object_id)].append((layer_idx, fe, obj, rule_spec))

    for (category, obj_id), entries in grouped.items():
        should_collect = (
            collect_winning_objects
            and not category.startswith("localisation")
            and obj_id != "inline_script"
        )
        if len(entries) < 2:
            if should_collect:
                winner = entries[0]
                winner_layer_info = layer_by_idx[winner[0]]
                winning_objects[(category, obj_id)] = WinningObject(
                    category=category,
                    object_id=obj_id,
                    kind=winner[2].kind,
                    winner_layer=winner[0],
                    winner_mod=winner_layer_info.mod_name,
                    winner_registry_id=winner_layer_info.registry_id,
                    relpath=winner[1].display_path,
                    start_line=winner[2].start_line,
                    end_line=winner[2].end_line,
                    conflict_id=None,
                    layer_count=1,
                )
            continue

        # Determine effective rule for the group
        rules_present = {e[3].rule for e in entries}
        if "LOCA_REPLACE" in rules_present:
            effective_rule = "LOCA_REPLACE"
            replace_entries = [e for e in entries if e[3].rule == "LOCA_REPLACE"]
            winner = max(replace_entries, key=lambda e: (_basename_bytes(e[1]), e[0], e[2].start_line))
            winner_reason = (
                f"LOCA_REPLACE: '{posixpath.basename(winner[1].display_path)}' "
                f"({layer_by_idx[winner[0]].mod_name}) overrides ordinary localisation"
            )
        elif "LOCA_ORDINARY" in rules_present:
            effective_rule = "LOCA_ORDINARY"
            winner = min(entries, key=lambda e: (_basename_bytes(e[1]), -e[0], e[2].start_line))
            winner_reason = (
                f"LOCA_ORDINARY: '{posixpath.basename(winner[1].display_path)}' "
                f"({layer_by_idx[winner[0]].mod_name}) has smallest UTF-8 filename"
            )
        else:
            effective_rule = entries[0][3].rule
            if effective_rule == "LIOS":
                winner = max(entries, key=lambda e: (_basename_bytes(e[1]), e[0], e[2].start_line))
                other = next((e for e in entries if e is not winner), winner)
                winner_reason = (
                    f"LIOS: '{posixpath.basename(winner[1].display_path)}' "
                    f"({layer_by_idx[winner[0]].mod_name}) sorts after "
                    f"'{posixpath.basename(other[1].display_path)}' ({layer_by_idx[other[0]].mod_name})"
                )
            elif effective_rule == "FIOS":
                winner = min(entries, key=lambda e: (_basename_bytes(e[1]), -e[0], e[2].start_line))
                other = next((e for e in entries if e is not winner), winner)
                winner_reason = (
                    f"FIOS: '{posixpath.basename(winner[1].display_path)}' "
                    f"({layer_by_idx[winner[0]].mod_name}) sorts before "
                    f"'{posixpath.basename(other[1].display_path)}' ({layer_by_idx[other[0]].mod_name})"
                )
            elif effective_rule == "MERGE":
                winner = max(entries, key=lambda e: (e[0], e[2].start_line))
                winner_reason = (
                    f"MERGE: {len(entries)} blocks combine additively across layers"
                )
            elif effective_rule == "DUPL":
                winner = max(entries, key=lambda e: (e[0], e[2].start_line))
                winner_reason = (
                    f"DUPL: {len(entries)} definitions coexist without overwriting"
                )
            else:  # UNKNOWN_DEFAULT
                winner = max(entries, key=lambda e: (_basename_bytes(e[1]), e[0], e[2].start_line))
                winner_reason = (
                    f"UNKNOWN_DEFAULT: '{posixpath.basename(winner[1].display_path)}' "
                    f"({layer_by_idx[winner[0]].mod_name}); folder precedence unverified"
                )

        winner_idx = winner[0]
        if effective_rule == "MERGE":
            scope = "additive_merge"
        elif effective_rule == "DUPL":
            scope = "duplicate_ok"
        else:
            layers_present = {e[0] for e in entries}
            non_vanilla_layers = {idx for idx in layers_present if idx > 0}
            if len(non_vanilla_layers) >= 2:
                scope = "mod_conflict"
            elif 0 not in layers_present:
                scope = "duplicate_ok"
            elif winner_idx == 0:
                scope = "vanilla_wins"
            else:
                scope = "vanilla_override"

        identical = len({e[2].normalized_hash for e in entries}) == 1
        losers = tuple(
            sorted({e[0] for e in entries if e is not winner and e[0] != winner_idx})
        )

        sorted_entries = sorted(entries, key=lambda e: (e[0], e[1].relpath, e[2].start_line))
        timeline = tuple(
            ProvenanceEntry(
                layer_index=idx,
                mod_name=layer_by_idx[idx].mod_name,
                registry_id=layer_by_idx[idx].registry_id,
                relpath=fe.display_path,
                start_line=obj.start_line,
                end_line=obj.end_line,
                status="winner" if entry is winner else "overridden",
                normalized_hash=obj.normalized_hash,
            )
            for entry in sorted_entries
            for idx, fe, obj, _ in (entry,)
        )

        cid = _conflict_id("object", category, obj_id)
        conflicts.append(
            ConflictRecord(
                conflict_id=cid,
                tier="object",
                scope=scope,  # type: ignore[arg-type]
                rule=effective_rule,
                category=category,
                key=obj_id,
                resolution_reason=winner_reason,
                identical=identical,
                winner_layer=winner_idx,
                losing_layers=losers,
                timeline=timeline,
            )
        )
        if should_collect:
            winner_layer_info = layer_by_idx[winner_idx]
            winning_objects[(category, obj_id)] = WinningObject(
                category=category,
                object_id=obj_id,
                kind=winner[2].kind,
                winner_layer=winner_idx,
                winner_mod=winner_layer_info.mod_name,
                winner_registry_id=winner_layer_info.registry_id,
                relpath=winner[1].display_path,
                start_line=winner[2].start_line,
                end_line=winner[2].end_line,
                conflict_id=cid,
                layer_count=len(entries),
            )

    conflicts.sort(key=lambda c: (c.tier, c.category, c.key, c.conflict_id))
    return WorldIndex(
        layers=ordered_layers,
        active_files=vfs_plan.active_files,
        conflicts=conflicts,
        object_count=object_count,
        parse_warnings=parse_warnings,
        winning_objects=winning_objects,
    )


def read_layer_bytes(layer: VfsLayerInput, relpath: str) -> bytes:
    """Read raw bytes for a file from a loose folder or `.zip` layer."""
    norm = relpath.replace("\\", "/").lstrip("/").lower()
    fe = layer.manifest.files.get(norm)
    target_path = fe.display_path if fe is not None else relpath.replace("\\", "/").lstrip("/")

    if layer.archive_path is not None:
        with zipfile.ZipFile(layer.archive_path, "r") as zf:
            try:
                return zf.read(target_path)
            except KeyError:
                # Case-insensitive fallback inside zip
                matched = next(
                    (name for name in zf.namelist() if name.replace("\\", "/").lstrip("/").lower() == norm),
                    None,
                )
                if matched is None:
                    raise FileNotFoundError(f"{relpath} not found in archive {layer.archive_path}")
                return zf.read(matched)
    if layer.root_path is not None:
        file_path = layer.root_path / target_path
        return file_path.read_bytes()
    raise FileNotFoundError(f"Layer {layer.registry_id} has neither root_path nor archive_path")


def split_lines(text: str) -> list[str]:
    """Split on `\\n` only, as the parser counts lines, and keep the line ends."""
    raw_parts = text.split("\n")
    return [part + "\n" for part in raw_parts[:-1]] + raw_parts[-1:]


def read_layer_lines(
    layer: VfsLayerInput,
    relpath: str,
    start_line: int | None,
    end_line: int | None,
) -> str:
    """Read raw text (or 1-based inclusive line span) for a file from a loose folder or `.zip` layer."""
    text = read_layer_bytes(layer, relpath).decode("utf-8-sig", errors="replace")

    if start_line is None and end_line is None:
        return text

    lines = split_lines(text)
    s = max(0, (start_line - 1) if start_line is not None else 0)
    e = end_line if end_line is not None else len(lines)
    return "".join(lines[s:e])
