"""Server-free staleness checks for PatchEntry objects against a live WorldIndex."""

from __future__ import annotations

import json
import logging
import posixpath
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from stellaris_codex.index.rules import lookup_folder_rule
from stellaris_codex.index.vfs import DigestCache
from stellaris_codex.patch.external_tracking import (
    ExternalPatchStore,
    ExternalTrackingStoreError,
    TrackedExternalPatch,
)
from stellaris_codex.patch.materializer import PatchEntry
from stellaris_codex.patch.source_tracking import evaluate_source_hash
from stellaris_codex.patch.workspace import GitUnavailableError, PatchWorkspace

if TYPE_CHECKING:
    from stellaris_codex.index.resolver import WorldIndex
    from stellaris_codex.model.types import ModDescriptor, PlaysetItem

logger = logging.getLogger(__name__)

_CODEX_PATCH_ID_RE = re.compile(r"^mod/codex_patch_([^/]+)\.mod$", re.IGNORECASE)
_UGC_ID_RE = re.compile(r"^mod/ugc_(\d+)\.mod$", re.IGNORECASE)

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
_BLOCKED = frozenset({"MERGE", "DUPL", "REPLACE_PATH", "FIOS_TRUNCATE"})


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


@dataclass(frozen=True)
class AutoDisabledPatch:
    slug: str
    name: str
    registry_id: str
    missing_source_ids: tuple[str, ...]
    missing_source_names: tuple[str, ...]
    active_source_ids: tuple[str, ...]
    active_source_names: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "name": self.name,
            "registry_id": self.registry_id,
            "missing_source_ids": list(self.missing_source_ids),
            "missing_source_names": list(self.missing_source_names),
            "active_source_ids": list(self.active_source_ids),
            "active_source_names": list(self.active_source_names),
        }


def _resolve_source_mod_name(
    registry_id: str,
    descriptor_map: Mapping[str, ModDescriptor],
    steam_items_cache: Mapping[str, Mapping[str, Any]] | None,
) -> str:
    desc = descriptor_map.get(registry_id)
    if desc is not None and desc.name:
        return desc.name
    if steam_items_cache:
        m = _UGC_ID_RE.match(registry_id)
        if m:
            item = steam_items_cache.get(m.group(1))
            if isinstance(item, Mapping):
                title = str(item.get("title") or "").strip()
                if title:
                    return title
    return registry_id


def _resolve_patch_name(
    slug: str,
    registry_id: str,
    descriptor_map: Mapping[str, ModDescriptor],
    patch_workspace: PatchWorkspace,
) -> str:
    desc = descriptor_map.get(registry_id)
    if desc is not None and desc.name:
        return desc.name
    meta_path = patch_workspace.root / slug / "patch.json"
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            name = data.get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()
    except (OSError, ValueError, TypeError):
        pass
    return slug


def _source_is_satisfied(
    source_id: str,
    active_enabled_registry_ids: set[str],
    fork_upstream_map: Mapping[str, str] | None,
) -> bool:
    if source_id in active_enabled_registry_ids:
        return True
    if fork_upstream_map:
        fork_id = fork_upstream_map.get(source_id)
        if fork_id and fork_id in active_enabled_registry_ids:
            return True
    return False


def auto_disable_patches_with_missing_sources(
    items: list[PlaysetItem],
    descriptor_map: Mapping[str, ModDescriptor],
    patch_workspace: PatchWorkspace | None,
    *,
    user_dir: Path | None,
    explicitly_enabled_patch_ids: Collection[str] = (),
    steam_items_cache: Mapping[str, Mapping[str, Any]] | None = None,
    fork_upstream_map: Mapping[str, str] | None = None,
    external_store: ExternalPatchStore | None = None,
) -> list[AutoDisabledPatch]:
    """Disable enabled Codex patch or tracked external mods in-place when any tracked non-vanilla source mod is missing."""
    if (patch_workspace is None and external_store is None) or user_dir is None or not descriptor_map:
        return []

    active_enabled_registry_ids = {
        item.registry_id
        for item in items
        if item.type == "mod"
        and item.enabled
        and isinstance(item.registry_id, str)
        and item.registry_id in descriptor_map
    }
    skip_ids = set(explicitly_enabled_patch_ids)
    disabled: list[AutoDisabledPatch] = []

    external_by_reg: dict[str, TrackedExternalPatch] = {}
    if external_store is not None:
        try:
            for ext in external_store.list_patches():
                external_by_reg[ext.registry_id] = ext
        except (ExternalTrackingStoreError, OSError) as exc:
            logger.warning("Skipping auto-disable checks for external tracked patches: %s", exc)

    for item in items:
        if item.type != "mod" or not item.enabled:
            continue
        reg_id = item.registry_id
        if not isinstance(reg_id, str) or not reg_id:
            continue
        if reg_id in skip_ids:
            continue

        match = _CODEX_PATCH_ID_RE.match(reg_id)
        if match is not None and patch_workspace is not None:
            slug = match.group(1)
            try:
                entries = patch_workspace.load_entries(slug)
            except (GitUnavailableError, OSError, ValueError) as exc:
                logger.warning("Skipping auto-disable check for patch '%s': %s", slug, exc)
                continue

            tracked_sources = {
                e.source_registry_id
                for e in entries
                if e.source_registry_id
                and e.source_registry_id != "vanilla"
                and e.source_pin_origin != "new_in_patch"
            }
            patch_name: str | None = None
        else:
            ext = external_by_reg.get(reg_id)
            if ext is None:
                continue
            slug = ext.track_id
            patch_name = ext.name
            tracked_sources = {
                e.source_registry_id
                for e in ext.entries
                if e.source_registry_id
                and e.source_registry_id != "vanilla"
                and e.source_pin_origin != "new_in_patch"
            }

        if not tracked_sources:
            continue

        missing = sorted(
            src
            for src in tracked_sources
            if not _source_is_satisfied(src, active_enabled_registry_ids, fork_upstream_map)
        )
        if not missing:
            continue

        still_active = sorted(
            src
            for src in tracked_sources
            if _source_is_satisfied(src, active_enabled_registry_ids, fork_upstream_map)
        )
        item.enabled = False
        if patch_name is None:
            assert patch_workspace is not None
            patch_name = _resolve_patch_name(slug, reg_id, descriptor_map, patch_workspace)
        disabled.append(
            AutoDisabledPatch(
                slug=slug,
                name=patch_name,
                registry_id=reg_id,
                missing_source_ids=tuple(missing),
                missing_source_names=tuple(
                    _resolve_source_mod_name(rid, descriptor_map, steam_items_cache)
                    for rid in missing
                ),
                active_source_ids=tuple(still_active),
                active_source_names=tuple(
                    _resolve_source_mod_name(rid, descriptor_map, steam_items_cache)
                    for rid in still_active
                ),
            )
        )

    return disabled


def reconcile_missing_dep_overrides(
    items: list[PlaysetItem],
    descriptor_map: Mapping[str, ModDescriptor],
    patch_workspace: PatchWorkspace | None,
    candidate_override_ids: Collection[str],
    *,
    user_dir: Path | None,
    fork_upstream_map: Mapping[str, str] | None = None,
    external_store: ExternalPatchStore | None = None,
) -> list[str]:
    """Return persisted override patch IDs that are still enabled with at least one missing source mod."""
    if (
        (patch_workspace is None and external_store is None)
        or user_dir is None
        or not descriptor_map
        or not candidate_override_ids
    ):
        return []

    candidates = set(candidate_override_ids)
    active_enabled_registry_ids = {
        item.registry_id
        for item in items
        if item.type == "mod"
        and item.enabled
        and isinstance(item.registry_id, str)
        and item.registry_id in descriptor_map
    }

    external_by_reg: dict[str, TrackedExternalPatch] = {}
    external_load_failed = False
    if external_store is not None:
        try:
            for ext in external_store.list_patches():
                external_by_reg[ext.registry_id] = ext
        except (ExternalTrackingStoreError, OSError):
            external_load_failed = True

    kept: list[str] = []
    seen: set[str] = set()
    for item in items:
        if item.type != "mod" or not item.enabled:
            continue
        reg_id = item.registry_id
        if not isinstance(reg_id, str) or reg_id not in candidates or reg_id in seen:
            continue
        match = _CODEX_PATCH_ID_RE.match(reg_id)
        if match is not None and patch_workspace is not None:
            slug = match.group(1)
            try:
                entries = patch_workspace.load_entries(slug)
            except (GitUnavailableError, OSError, ValueError):
                # Fail open: keep existing override rather than silently losing it on read error.
                kept.append(reg_id)
                seen.add(reg_id)
                continue
            tracked_sources = {
                e.source_registry_id
                for e in entries
                if e.source_registry_id
                and e.source_registry_id != "vanilla"
                and e.source_pin_origin != "new_in_patch"
            }
        else:
            if external_store is None:
                continue
            if external_load_failed:
                # Fail open: retain candidate override when external sidecar cannot be read.
                kept.append(reg_id)
                seen.add(reg_id)
                continue
            ext = external_by_reg.get(reg_id)
            if ext is None:
                continue
            tracked_sources = {
                e.source_registry_id
                for e in ext.entries
                if e.source_registry_id
                and e.source_registry_id != "vanilla"
                and e.source_pin_origin != "new_in_patch"
            }
        if any(
            not _source_is_satisfied(src, active_enabled_registry_ids, fork_upstream_map)
            for src in tracked_sources
        ):
            kept.append(reg_id)
            seen.add(reg_id)
    return sorted(kept)


def _source_changed_since_phrase(entry: PatchEntry) -> str:
    date_str = entry.source_pinned_at[:10] if entry.source_pinned_at else ""
    frozen_suffix = " (frozen copy)" if entry.source_frozen_ref else ""
    if entry.source_pin_origin == "manual_live":
        if date_str:
            return f"since it was pinned on {date_str}{frozen_suffix}"
        return f"since it was pinned{frozen_suffix}"
    if entry.source_pin_origin == "caller":
        if date_str:
            return f"since it was supplied by caller on {date_str}{frozen_suffix}"
        return f"since it was supplied by caller{frozen_suffix}"
    return f"since this entry was created{frozen_suffix}"


def check_entry_staleness(
    entry: PatchEntry,
    world_index: WorldIndex,
    *,
    compat_version: str | None,
    installed_registry_ids: Collection[str],
    digest_cache: DigestCache | None = None,
    fork_upstream_map: Mapping[str, str] | None = None,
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

    # 1b. Entries explicitly marked as new in this patch have no upstream source to track
    if entry.source_pin_origin == "new_in_patch":
        return None

    # 2. Missing source tracking fields
    if not entry.source_registry_id or not entry.source_hash:
        return EntryStaleness(
            status="unknown",
            detail="Source not tracked.",
        )

    fork_id = fork_upstream_map.get(entry.source_registry_id) if fork_upstream_map else None

    # 3. Source mod is no longer installed
    if entry.source_registry_id != "vanilla" and entry.source_registry_id not in installed_registry_ids:
        if not (fork_id and fork_id in installed_registry_ids):
            return EntryStaleness(
                status="source_not_installed",
                detail=f"Source mod '{entry.source_registry_id}' is not installed.",
            )

    # 4. Source mod is not present in the active playset layers (exact match first, then active fork)
    layer = next(
        (lyr for lyr in world_index.layers if lyr.registry_id == entry.source_registry_id),
        None,
    )
    if layer is None and fork_id:
        layer = next(
            (lyr for lyr in world_index.layers if lyr.registry_id == fork_id),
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

    # 6. Evaluate object or file source hash via shared helper
    hash_result = evaluate_source_hash(
        entry.tier,
        entry.key,
        entry.source_hash,
        layer,
        fe,
        digest_cache,
    )
    since_phrase = _source_changed_since_phrase(entry)
    if entry.tier == "object":
        if not hash_result.found:
            return EntryStaleness(
                status="source_object_missing",
                detail=f"Object '{entry.key}' is missing from '{entry.source_relpath}'.",
            )
        if hash_result.changed:
            return EntryStaleness(
                status="source_changed",
                detail=f"Source object '{entry.key}' has changed {since_phrase}.",
                current_hash=hash_result.new_hash,
            )
        return None

    if not hash_result.new_hash:
        return EntryStaleness(
            status="unknown",
            detail="Source digest unavailable.",
        )
    if hash_result.changed:
        return EntryStaleness(
            status="source_changed",
            detail=f"Source file '{entry.source_relpath}' has changed {since_phrase}.",
            current_hash=hash_result.new_hash,
        )
    return None
