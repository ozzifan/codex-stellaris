"""Tier 2 object-level conflict resolver and on-demand layer line reader."""

from __future__ import annotations

import hashlib
import posixpath
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from stellaris_codex.index.rules import FIRST_WINS_RULES, RuleSpec, lookup_folder_rule
from stellaris_codex.index.vfs import DigestCache, VfsLayerInput, build_vfs_plan
from stellaris_codex.model.types import (
    ConflictRecord,
    FileEntry,
    ObjectDef,
    ProvenanceEntry,
    TruncatedFileRecord,
)

__all__ = [
    "TruncatedFileRecord",
    "WinningObject",
    "WorldIndex",
    "read_layer_bytes",
    "read_layer_lines",
    "resolve_world_index",
    "split_lines",
]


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
    truncated_files: list[TruncatedFileRecord] = field(default_factory=list)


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
    truncate_files: list[tuple[int, FileEntry, str, RuleSpec]] = []
    object_count = 0

    for relpath, (layer_idx, fe) in vfs_plan.active_files.items():
        if not fe.objects:
            continue
        object_count += len(fe.objects)
        category, rule_spec = lookup_folder_rule(relpath, compat_version=compat_version)
        if rule_spec.rule == "FILE_ONLY":
            continue
        if rule_spec.rule == "FIOS_TRUNCATE":
            truncate_files.append((layer_idx, fe, category, rule_spec))
            continue
        group_cat = "localisation/english" if rule_spec.rule in ("LOCA_REPLACE", "LOCA_ORDINARY") else category
        for obj in fe.objects:
            grouped[(group_cat, obj.object_id)].append((layer_idx, fe, obj, rule_spec))

    # ASCII-basename file-order truncation pass for FIOS_TRUNCATE folders
    truncate_files.sort(key=lambda item: (_basename_bytes(item[1]), -item[0], item[1].relpath))
    loaded_keys: dict[str, tuple[int, FileEntry, ObjectDef]] = {}
    truncated_by_key: dict[tuple[str, str], list[tuple[int, FileEntry, ObjectDef, RuleSpec]]] = defaultdict(list)
    truncations_by_trigger: dict[tuple[str, str], list[tuple[str, int]]] = defaultdict(list)
    pending_truncations: list[dict[str, Any]] = []

    for layer_idx, fe, category, rule_spec in truncate_files:
        file_accepted: list[ObjectDef] = []
        for i, obj in enumerate(fe.objects):
            if obj.object_id == "inline_script":
                continue
            if obj.object_id not in loaded_keys:
                file_accepted.append(obj)
            else:
                # Truncation on identical copies is an unverified engine assumption kept intentionally.
                file_accepted.append(obj)
                tail_objs = [o for o in fe.objects[i + 1 :] if o.object_id != "inline_script"]
                dropped_keys = tuple(dict.fromkeys(o.object_id for o in tail_objs))
                for tail_obj in tail_objs:
                    truncated_by_key[(category, tail_obj.object_id)].append(
                        (layer_idx, fe, tail_obj, rule_spec)
                    )
                earlier_layer, earlier_fe, _ = loaded_keys[obj.object_id]
                pending_truncations.append(
                    {
                        "category": category,
                        "truncated_layer": layer_idx,
                        "truncated_mod": layer_by_idx[layer_idx].mod_name,
                        "truncated_registry_id": layer_by_idx[layer_idx].registry_id,
                        "truncated_relpath": fe.relpath,
                        "trigger_key": obj.object_id,
                        "trigger_line": obj.start_line,
                        "earlier_layer": earlier_layer,
                        "earlier_mod": layer_by_idx[earlier_layer].mod_name,
                        "earlier_registry_id": layer_by_idx[earlier_layer].registry_id,
                        "earlier_relpath": earlier_fe.relpath,
                        "dropped_keys": dropped_keys,
                    }
                )
                truncations_by_trigger[(category, obj.object_id)].append(
                    (fe.display_path, len(dropped_keys))
                )
                break
        for obj in file_accepted:
            loaded_keys.setdefault(obj.object_id, (layer_idx, fe, obj))
            grouped[(category, obj.object_id)].append((layer_idx, fe, obj, rule_spec))

    for (category, obj_id), entries in grouped.items():
        should_collect = (
            collect_winning_objects
            and not category.startswith("localisation")
            and obj_id != "inline_script"
        )
        if len(entries) < 2:
            trunc_entries = truncated_by_key.get((category, obj_id))
            if not trunc_entries:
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

            winner = entries[0]
            winner_idx, winner_fe, winner_obj, _ = winner
            winner_layer_info = layer_by_idx[winner_idx]
            all_with_status = sorted(
                [(winner, "winner"), *((te, "truncated") for te in trunc_entries)],
                key=lambda pair: (pair[0][0], pair[0][1].relpath, pair[0][2].start_line),
            )
            timeline = tuple(
                ProvenanceEntry(
                    layer_index=idx,
                    mod_name=layer_by_idx[idx].mod_name,
                    registry_id=layer_by_idx[idx].registry_id,
                    relpath=fe.display_path,
                    start_line=obj.start_line,
                    end_line=obj.end_line,
                    status=status,  # type: ignore[arg-type]
                    normalized_hash=obj.normalized_hash,
                )
                for (idx, fe, obj, _), status in all_with_status
            )
            identical = len({e.normalized_hash for e in timeline if e.normalized_hash is not None}) <= 1
            trunc_count = len(trunc_entries)
            reason = (
                f"FIOS_TRUNCATE: '{posixpath.basename(winner_fe.display_path)}' "
                f"({winner_layer_info.mod_name}) loaded uncontested; "
                f"{trunc_count} earlier file definition(s) truncated before reaching this key."
            )
            if not identical:
                reason += " Dropped copy differs and was not loaded."
            cid = _conflict_id("object", category, obj_id)
            conflicts.append(
                ConflictRecord(
                    conflict_id=cid,
                    tier="object",
                    scope="duplicate_ok",
                    rule="FIOS_TRUNCATE",
                    category=category,
                    key=obj_id,
                    resolution_reason=reason,
                    identical=identical,
                    winner_layer=winner_idx,
                    losing_layers=(),
                    timeline=timeline,
                )
            )
            if should_collect:
                winning_objects[(category, obj_id)] = WinningObject(
                    category=category,
                    object_id=obj_id,
                    kind=winner_obj.kind,
                    winner_layer=winner_idx,
                    winner_mod=winner_layer_info.mod_name,
                    winner_registry_id=winner_layer_info.registry_id,
                    relpath=winner_fe.display_path,
                    start_line=winner_obj.start_line,
                    end_line=winner_obj.end_line,
                    conflict_id=cid,
                    layer_count=len(timeline),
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
            elif effective_rule in FIRST_WINS_RULES:
                winner = min(entries, key=lambda e: (_basename_bytes(e[1]), -e[0], e[2].start_line))
                other = next((e for e in entries if e is not winner), winner)
                winner_reason = (
                    f"{effective_rule}: '{posixpath.basename(winner[1].display_path)}' "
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

        trig_list = truncations_by_trigger.get((category, obj_id))
        if trig_list:
            n_files = len(trig_list)
            n_dropped = sum(count for _, count in trig_list)
            winner_reason += (
                f"; truncates {n_files} later file(s) ({n_dropped} tail system(s) dropped)"
            )

        all_with_status = sorted(
            [
                *((entry, "winner" if entry is winner else "overridden") for entry in entries),
                *((te, "truncated") for te in truncated_by_key.get((category, obj_id), ())),
            ],
            key=lambda pair: (pair[0][0], pair[0][1].relpath, pair[0][2].start_line),
        )
        timeline = tuple(
            ProvenanceEntry(
                layer_index=idx,
                mod_name=layer_by_idx[idx].mod_name,
                registry_id=layer_by_idx[idx].registry_id,
                relpath=fe.display_path,
                start_line=obj.start_line,
                end_line=obj.end_line,
                status=status,  # type: ignore[arg-type]
                normalized_hash=obj.normalized_hash,
            )
            for (idx, fe, obj, _), status in all_with_status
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
                layer_count=len(timeline),
            )

    truncated_files = [
        TruncatedFileRecord(
            category=p["category"],
            truncated_layer=p["truncated_layer"],
            truncated_mod=p["truncated_mod"],
            truncated_registry_id=p["truncated_registry_id"],
            truncated_relpath=p["truncated_relpath"],
            trigger_key=p["trigger_key"],
            trigger_line=p["trigger_line"],
            earlier_layer=p["earlier_layer"],
            earlier_mod=p["earlier_mod"],
            earlier_registry_id=p["earlier_registry_id"],
            earlier_relpath=p["earlier_relpath"],
            dropped_keys=p["dropped_keys"],
            lost_keys=tuple(k for k in p["dropped_keys"] if k not in loaded_keys),
        )
        for p in pending_truncations
    ]
    truncated_files.sort(key=lambda r: (r.truncated_relpath.lower(), r.trigger_key))

    conflicts.sort(key=lambda c: (c.tier, c.category, c.key, c.conflict_id))
    return WorldIndex(
        layers=ordered_layers,
        active_files=vfs_plan.active_files,
        conflicts=conflicts,
        object_count=object_count,
        parse_warnings=parse_warnings,
        winning_objects=winning_objects,
        truncated_files=truncated_files,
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
