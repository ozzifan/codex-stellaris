"""Server-free staleness checks for PatchEntry objects against a live WorldIndex."""

from __future__ import annotations

import posixpath
from collections.abc import Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from stellaris_codex.index.rules import lookup_folder_rule
from stellaris_codex.index.vfs import DigestCache, _lazy_file_sha256
from stellaris_codex.patch.materializer import PatchEntry

if TYPE_CHECKING:
    from stellaris_codex.index.resolver import WorldIndex

StalenessStatus = Literal[
    "rule_changed",
    "source_not_installed",
    "source_not_in_playset",
    "source_object_missing",
    "source_changed",
    "unknown",
]

_FIRST_WINS = frozenset({"FIOS"})
_LAST_WINS = frozenset({"LIOS", "UNKNOWN_DEFAULT"})
_BLOCKED = frozenset({"MERGE", "DUPL", "REPLACE_PATH"})


@dataclass(frozen=True)
class EntryStaleness:
    status: StalenessStatus
    detail: str
    live_rule: str | None = None
    current_hash: str | None = None


def _norm(path: str) -> str:
    return path.replace("\\", "/").strip("/").lower()


def precedence_class(rule: str) -> str | None:
    """'first' | 'last' | 'blocked' | None (localisation, FILE_ONLY, unknown strings)."""
    normalized = rule.strip().upper()
    if normalized in _FIRST_WINS:
        return "first"
    if normalized in _LAST_WINS:
        return "last"
    if normalized in _BLOCKED:
        return "blocked"
    return None


def live_rule_for_entry(entry: PatchEntry, compat_version: str | None) -> str:
    folder_src = posixpath.dirname(entry.source_relpath.replace("\\", "/")) if entry.source_relpath else ""
    probe = f"{folder_src}/x.txt" if folder_src else f"{entry.category.rstrip('/')}/x.txt"
    return lookup_folder_rule(probe, compat_version)[1].rule


def check_entry_staleness(
    entry: PatchEntry,
    world_index: WorldIndex,
    *,
    compat_version: str | None,
    installed_registry_ids: Collection[str],
    digest_cache: DigestCache | None = None,
) -> EntryStaleness | None:
    """Check whether a PatchEntry is stale relative to the current world index and folder rules."""
    # 1. Folder precedence rule changed (applies even when source fields are empty)
    if entry.tier == "object":
        stored_class = precedence_class(entry.rule)
        live_rule = live_rule_for_entry(entry, compat_version)
        live_class = precedence_class(live_rule)
        if stored_class is not None and live_class is not None and stored_class != live_class:
            return EntryStaleness(
                status="rule_changed",
                detail=f"Folder rule is now {live_rule} (entry was written for {entry.rule}).",
                live_rule=live_rule,
            )

    # 2. Missing source tracking fields
    if not entry.source_registry_id or not entry.source_hash:
        return EntryStaleness(
            status="unknown",
            detail="Source not tracked.",
        )

    # 3. Source mod is no longer installed
    if entry.source_registry_id != "vanilla" and entry.source_registry_id not in installed_registry_ids:
        return EntryStaleness(
            status="source_not_installed",
            detail=f"Source mod '{entry.source_registry_id}' is not installed.",
        )

    # 4. Source mod is not present in the active playset layers
    layer = next(
        (lyr for lyr in world_index.layers if lyr.registry_id == entry.source_registry_id),
        None,
    )
    if layer is None:
        return EntryStaleness(
            status="source_not_in_playset",
            detail=f"Source mod '{entry.source_registry_id}' is not in the active playset.",
        )

    # 5. Source file or object missing from the layer manifest
    fe = layer.manifest.files.get(_norm(entry.source_relpath))
    if fe is None:
        return EntryStaleness(
            status="source_object_missing",
            detail=f"Source file '{entry.source_relpath}' is missing from '{entry.source_registry_id}'.",
        )

    if entry.tier == "object":
        matches = [obj for obj in fe.objects if obj.object_id == entry.key]
        if not matches:
            return EntryStaleness(
                status="source_object_missing",
                detail=f"Object '{entry.key}' is missing from '{entry.source_relpath}'.",
            )
        # 6a. Object content hash changed
        if not any((obj.normalized_hash or "") == entry.source_hash for obj in matches):
            return EntryStaleness(
                status="source_changed",
                detail=f"Source object '{entry.key}' has changed since this entry was created.",
                current_hash=matches[0].normalized_hash or "",
            )
        return None

    # 6b. File tier SHA-256 digest changed
    current = _lazy_file_sha256(layer, fe, digest_cache)
    if not current:
        return EntryStaleness(
            status="unknown",
            detail="Source digest unavailable.",
        )
    if current != entry.source_hash:
        return EntryStaleness(
            status="source_changed",
            detail=f"Source file '{entry.source_relpath}' has changed since this entry was created.",
            current_hash=current,
        )
    return None
