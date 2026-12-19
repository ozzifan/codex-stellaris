"""Tier 1 Virtual File System (VFS): non-recursive replace_path and load-order file collisions."""

from __future__ import annotations

import hashlib
import posixpath
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from stellaris_codex.index.cache import LayerManifest, is_non_mod_relpath
from stellaris_codex.model.types import ConflictRecord, FileEntry, ProvenanceEntry

DigestCache = dict[tuple[str, str, int, int], str]


@dataclass(frozen=True)
class VfsLayerInput:
    layer_index: int
    registry_id: str
    mod_name: str
    root_path: Path | None
    archive_path: Path | None
    replace_paths: tuple[str, ...]
    manifest: LayerManifest


@dataclass
class VfsPlan:
    active_files: dict[str, tuple[int, FileEntry]] = field(default_factory=dict)
    file_conflicts: list[ConflictRecord] = field(default_factory=list)


def _conflict_id(tier: str, category: str, key: str) -> str:
    return hashlib.sha256(f"{tier}:{category}:{key}".encode("utf-8")).hexdigest()[:16]


def _normalize_replace_path(rp: str) -> str:
    return rp.replace("\\", "/").strip("/").lower()


def _lazy_file_sha256(
    layer: VfsLayerInput,
    fe: FileEntry,
    digest_cache: DigestCache | None = None,
) -> str:
    """Return cached sha256 or lazily hash raw file bytes for colliding unparsed assets."""
    if fe.sha256:
        return fe.sha256
    cache_key = (layer.registry_id, fe.relpath, fe.size, fe.mtime_ns)
    if digest_cache is not None:
        cached = digest_cache.get(cache_key)
        if cached:
            return cached
    digest = ""
    try:
        if layer.archive_path is not None:
            with zipfile.ZipFile(layer.archive_path, "r") as zf:
                digest = hashlib.sha256(zf.read(fe.display_path)).hexdigest()
        elif layer.root_path is not None:
            digest = hashlib.sha256((layer.root_path / fe.display_path).read_bytes()).hexdigest()
    except (OSError, KeyError, zipfile.BadZipFile):
        return ""
    if digest and digest_cache is not None:
        digest_cache[cache_key] = digest
    return digest


def build_vfs_plan(
    layers: list[VfsLayerInput],
    *,
    digest_cache: DigestCache | None = None,
) -> VfsPlan:
    """Resolve Tier 1 VFS file winners, `replace_path` suppressions, and `LOAD_ORDER` collisions."""
    ordered = sorted(layers, key=lambda l: l.layer_index)
    layer_by_idx = {l.layer_index: l for l in ordered}

    # Map normalized replace_path folder -> sorted list of layer_indexes declaring it
    rp_declarers: dict[str, list[int]] = defaultdict(list)
    for layer in ordered:
        for rp in layer.replace_paths:
            norm_rp = _normalize_replace_path(rp)
            if norm_rp:
                rp_declarers[norm_rp].append(layer.layer_index)

    # Track suppressed files per relpath: relpath -> list of (suppressed_layer_idx, FileEntry, suppressor_layer_idx)
    suppressed_by_relpath: dict[str, list[tuple[int, FileEntry, int]]] = defaultdict(list)
    # Track active (non-suppressed) candidates per relpath: relpath -> list of (layer_idx, FileEntry)
    active_candidates: dict[str, list[tuple[int, FileEntry]]] = defaultdict(list)

    for layer in ordered:
        for relpath, fe in layer.manifest.files.items():
            if is_non_mod_relpath(relpath):
                continue
            parent_dir = posixpath.dirname(relpath)
            declarers = rp_declarers.get(parent_dir)
            suppressors = [k for k in declarers if k > layer.layer_index] if declarers else []
            if suppressors:
                suppressed_by_relpath[relpath].append((layer.layer_index, fe, max(suppressors)))
            else:
                active_candidates[relpath].append((layer.layer_index, fe))

    active_files: dict[str, tuple[int, FileEntry]] = {}
    file_conflicts: list[ConflictRecord] = []

    # Resolve active candidates first so we know if an active layer also provides a replace_path'd file
    for relpath, entries in active_candidates.items():
        entries.sort(key=lambda item: item[0])
        winner_idx, winner_fe = entries[-1]
        active_files[relpath] = (winner_idx, winner_fe)

        if len(entries) >= 2 and relpath not in suppressed_by_relpath:
            category = posixpath.dirname(relpath) or ""
            winner_layer = layer_by_idx[winner_idx]
            losers = entries[:-1]
            mod_count = sum(1 for idx, _ in entries if idx > 0)
            scope = "mod_conflict" if mod_count >= 2 else "vanilla_override"
            hashes = {
                idx: _lazy_file_sha256(layer_by_idx[idx], fe, digest_cache=digest_cache)
                for idx, fe in entries
            }
            identical = all(hashes.values()) and len(set(hashes.values())) == 1
            prev_idx, _ = losers[-1]
            prev_layer = layer_by_idx[prev_idx]

            timeline = tuple(
                ProvenanceEntry(
                    layer_index=idx,
                    mod_name=layer_by_idx[idx].mod_name,
                    registry_id=layer_by_idx[idx].registry_id,
                    relpath=fe.display_path,
                    start_line=None,
                    end_line=None,
                    status="winner" if idx == winner_idx else "shadowed_by_file",
                    normalized_hash=hashes[idx],
                )
                for idx, fe in entries
            )

            file_conflicts.append(
                ConflictRecord(
                    conflict_id=_conflict_id("file", category, relpath),
                    tier="file",
                    scope=scope,  # type: ignore[arg-type]
                    rule="LOAD_ORDER",
                    category=category,
                    key=relpath,
                    resolution_reason=(
                        f"Load Order: #{winner_idx} ({winner_layer.mod_name}) "
                        f"overrides #{prev_idx} ({prev_layer.mod_name}) on same path"
                    ),
                    identical=identical,
                    winner_layer=winner_idx,
                    losing_layers=tuple(idx for idx, _ in losers),
                    timeline=timeline,
                )
            )

    # Emit REPLACE_PATH conflict records
    for relpath, sup_entries in suppressed_by_relpath.items():
        category = posixpath.dirname(relpath) or ""
        sup_entries.sort(key=lambda item: item[0])
        suppressor_idx = max(k for _, _, k in sup_entries)
        active_winner = active_files.get(relpath)
        winner_idx = active_winner[0] if active_winner is not None else suppressor_idx
        winner_layer = layer_by_idx[winner_idx]

        timeline_list: list[ProvenanceEntry] = []
        for idx, fe, _ in sup_entries:
            timeline_list.append(
                ProvenanceEntry(
                    layer_index=idx,
                    mod_name=layer_by_idx[idx].mod_name,
                    registry_id=layer_by_idx[idx].registry_id,
                    relpath=fe.display_path,
                    start_line=None,
                    end_line=None,
                    status="suppressed_by_replace_path",
                    normalized_hash=fe.sha256,
                )
            )

        losing_indices: list[int] = [idx for idx, _, _ in sup_entries]
        if relpath in active_candidates:
            for idx, fe in active_candidates[relpath]:
                is_win = idx == winner_idx
                if not is_win:
                    losing_indices.append(idx)
                timeline_list.append(
                    ProvenanceEntry(
                        layer_index=idx,
                        mod_name=layer_by_idx[idx].mod_name,
                        registry_id=layer_by_idx[idx].registry_id,
                        relpath=fe.display_path,
                        start_line=None,
                        end_line=None,
                        status="winner" if is_win else "shadowed_by_file",
                        normalized_hash=fe.sha256,
                    )
                )
        else:
            timeline_list.append(
                ProvenanceEntry(
                    layer_index=winner_idx,
                    mod_name=winner_layer.mod_name,
                    registry_id=winner_layer.registry_id,
                    relpath=category,
                    start_line=None,
                    end_line=None,
                    status="winner",
                    normalized_hash=None,
                )
            )

        timeline_list.sort(key=lambda p: p.layer_index)
        participating_mods = {p.layer_index for p in timeline_list if p.layer_index > 0}
        scope = "mod_conflict" if len(participating_mods) >= 2 else "vanilla_override"

        file_conflicts.append(
            ConflictRecord(
                conflict_id=_conflict_id("file", category, relpath),
                tier="file",
                scope=scope,  # type: ignore[arg-type]
                rule="REPLACE_PATH",
                category=category,
                key=relpath,
                resolution_reason=(
                    f"replace_path: #{suppressor_idx} ({layer_by_idx[suppressor_idx].mod_name}) "
                    f"replaces '{category}'"
                ),
                identical=False,
                winner_layer=winner_idx,
                losing_layers=tuple(sorted(set(losing_indices))),
                timeline=tuple(timeline_list),
            )
        )

    return VfsPlan(active_files=active_files, file_conflicts=file_conflicts)
