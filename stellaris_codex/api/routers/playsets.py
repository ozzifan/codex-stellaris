"""Playset CRUD, Paradox import/apply, mod listing, and Steam refresh endpoints."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import logging
import os
from pathlib import Path
import shutil
import stat
import time
from typing import Any
import zipfile

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from stellaris_codex import backups
from stellaris_codex.api.deps import (
    _utc_now_iso,
    _validate_slug_or_400,
    _validate_snapshot_id_or_400,
    get_codex_state,
    remember_launcher_playset,
    resolve_paradox_status_fn,
)
from stellaris_codex.api.error_log_capture import capture_last_run_error_baseline
from stellaris_codex.api.routers.mod_records import enforce_links_and_save
from stellaris_codex.api.schemas import (
    ApplyPlaysetRequest,
    ApplyPlaysetResponse,
    CreatePlaysetRequest,
    CreateSnapshotRequest,
    FixDependenciesRequest,
    ForkModRequest,
    ImportCollectionRequest,
    ImportParadoxRequest,
    ModFileItemDto,
    ModFilesResponse,
    PlaysetsListResponse,
    RelativeReorderRequest,
    SyncWorkshopResponse,
    UpdatePlaysetRequest,
)
from stellaris_codex.api.state import CodexState
from stellaris_codex.formats.descriptor import parse_descriptor_text
from stellaris_codex.formats.workshop_sync import _normalize_zip_entry_name
from stellaris_codex.frozen_mods import (
    FrozenModError,
    _long_path,
    _rmtree_lp,
    materialize_frozen_descriptor,
    remove_unused_frozen_descriptors,
    resolve_frozen_root,
    save_skipped_frozen_items,
    validate_frozen_ref,
)
from stellaris_codex.mod_fork import (
    ForkConflictError,
    ForkValidationError,
    check_fork_free_space,
    commit_fork_folder,
    parse_iso_utc_epoch,
    read_fresh_acf_timestamps,
    read_source_descriptor_text,
    resolve_fork_slug,
    stage_fork_folder,
    sweep_stale_fork_partials,
    write_fork_descriptor,
)
from stellaris_codex.index.cache import (
    LayerManifest,
    build_or_load_layer_manifest,
    is_non_mod_relpath,
    layer_cache_key,
)
from stellaris_codex.index.resolver import VfsLayerInput, WorldIndex, resolve_world_index
from stellaris_codex.index.vfs import DigestCache
from stellaris_codex.model.types import ConflictRecord, ModDescriptor, Playset, PlaysetItem
from stellaris_codex.patch.materializer import FilenameSelectionError, _validate_safe_relpath
from stellaris_codex.patch.staleness import (
    auto_disable_patches_with_missing_sources,
    reconcile_missing_dep_overrides,
)
from stellaris_codex.playsets.diff import diff_playsets
from stellaris_codex.playsets.mod_records import calculate_link_enforcement
from stellaris_codex.playsets.paradox_sync import (
    ParadoxRunningError,
    SchemaMismatchError,
    apply_playset_to_paradox,
    find_launcher_playset,
    import_from_dlc_load,
    import_from_sqlite,
    list_sqlite_playsets,
)
from stellaris_codex.playsets.saves import (
    CampaignRecordsSchemaError,
    LastAppliedRecord,
    _enabled_mod_pins,
    apply_auto_link_candidates,
    collect_auto_link_candidates,
)
from stellaris_codex.playsets.sorter import build_whatif_reorders, plan_dependency_fix
from stellaris_codex.playsets.steam_api import extract_collection_id
from stellaris_codex.playsets.store import (
    drop_duplicate_mods,
    find_duplicate_mod_registry_ids,
    parse_and_validate_playset_items,
)
from stellaris_codex.playsets.triage import (
    _resolve_layer_registry_id,
    build_layer_reg_map,
    compute_conflict_fingerprint,
)
from stellaris_codex.utils import CODEX_PATCH_PREFIX
from stellaris_codex.validate.baseline import audit_baseline
from stellaris_codex.validate.whatif import WhatIfRequest, simulate_whatif

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/api/playsets", response_model=PlaysetsListResponse)
def list_playsets(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    summaries = []
    for ps in state.store.list_playsets():
        mod_items = [i for i in ps.items if i.type == "mod"]
        summaries.append(
            {
                "slug": ps.slug,
                "name": ps.name,
                "source": ps.source,
                "updated_at": ps.updated_at,
                "mod_count": len(mod_items),
                "enabled_count": sum(1 for i in mod_items if i.enabled),
            }
        )
    return {"active_slug": state.active_slug, "playsets": summaries}


@router.post("/api/playsets")
def create_playset(
    req: CreatePlaysetRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        slug = state._unique_slug(req.name, req.slug)

        src_slug: str | None = None
        src_ps: Playset | None = None
        if req.clone_from is not None:
            src_slug = _validate_slug_or_400(req.clone_from)
            try:
                src_ps = state.store.get_playset(src_slug)
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail=f"Source playset not found: {src_slug}") from exc

        link_moves: list[dict[str, Any]] = []
        link_warnings: list[str] = []
        if req.items is not None:
            try:
                items = parse_and_validate_playset_items(req.items)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            acyclic_links, link_warnings = state.load_acyclic_links_safe()
            items, raw_moves = calculate_link_enforcement(
                items, acyclic_links, state.descriptor_map
            )
            link_moves = [asdict(m) for m in raw_moves]
            source = f"merge:{src_slug}" if src_slug is not None else "manual"
        elif src_ps is not None and src_slug is not None:
            items = [PlaysetItem(**asdict(i)) for i in src_ps.items]
            source = f"clone:{src_slug}"
        else:
            items = []
            source = "manual"

        if req.activate and not any(i.type == "mod" for i in items):
            raise HTTPException(
                status_code=400,
                detail="Cannot activate a playset with zero mods.",
            )

        ps = Playset(
            slug=slug,
            name=req.name.strip() or slug,
            source=source,
            updated_at=_utc_now_iso(),
            items=items,
        )
        prev_active_slug = state.active_slug
        state.store.save_playset(ps, create_auto_snapshot=False)

        triage_warning: str | None = None
        if src_slug is not None:
            try:
                state.triage_store.copy_triage(src_slug, ps.slug)
            except OSError as exc:
                triage_warning = f"Could not copy triage sidecar from '{src_slug}': {exc}"

        if req.activate or state.active_slug is None:
            state._save_active_slug(ps.slug)
            try:
                state.resolve_active()
            except Exception:
                try:
                    state.triage_store.delete_triage(ps.slug)
                except OSError:
                    pass
                try:
                    state.store.delete_playset(ps.slug)
                except OSError:
                    pass
                state._save_active_slug(prev_active_slug)
                raise

        return {
            **asdict(ps),
            "activated": state.active_slug == ps.slug,
            "link_moves": link_moves,
            "link_warnings": link_warnings,
            **({"triage_warning": triage_warning} if triage_warning else {}),
        }


# Registered BEFORE /api/playsets/{slug}
@router.get("/api/playsets/paradox")
def get_paradox_playsets(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    if state.paths.user_dir is None or not state.paths.user_dir.is_dir():
        return {"sqlite_playsets": [], "dlc_load_available": False}
    try:
        sqlite_ps = list_sqlite_playsets(state.paths.user_dir)
    except SchemaMismatchError:
        sqlite_ps = []
    dlc_available = (state.paths.user_dir / "dlc_load.json").is_file()
    return {"sqlite_playsets": sqlite_ps, "dlc_load_available": dlc_available}


@router.get("/api/playsets/compare")
def compare_playsets(
    left: str = Query(...),
    right: str = Query(...),
    left_snapshot: str | None = Query(default=None),
    right_snapshot: str | None = Query(default=None),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    left_slug = _validate_slug_or_400(left)
    right_slug = _validate_slug_or_400(right)
    left_snap_id = _validate_snapshot_id_or_400(left_snapshot) if left_snapshot is not None else None
    right_snap_id = _validate_snapshot_id_or_400(right_snapshot) if right_snapshot is not None else None

    try:
        if left_snap_id is not None:
            left_obj = state.store.get_snapshot(left_slug, left_snap_id)
            left_label = f"{left_obj.name} ({left_snap_id})"
        else:
            left_obj = state.store.get_playset(left_slug)
            left_label = left_obj.name

        if right_snap_id is not None:
            right_obj = state.store.get_snapshot(right_slug, right_snap_id)
            right_label = f"{right_obj.name} ({right_snap_id})"
        else:
            right_obj = state.store.get_playset(right_slug)
            right_label = right_obj.name
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return diff_playsets(
        left_obj,
        right_obj,
        descriptors=state.descriptor_map,
        left_label=left_label,
        right_label=right_label,
    )


@router.post("/api/playsets/import/paradox")
def import_paradox_playset(
    req: ImportParadoxRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    if state.paths.user_dir is None:
        raise HTTPException(status_code=400, detail="Stellaris user_dir is not configured.")
    with state._lock:
        source = req.source.strip().lower()
        try:
            if source == "sqlite":
                ps = import_from_sqlite(state.paths.user_dir, playset_id=req.playset_id)
                if req.name:
                    ps.name = req.name
                ps.slug = state._unique_slug(ps.name, req.slug)
                if ps.launcher_playset_id in state.store.claimed_launcher_ids(ps.slug):
                    ps.launcher_playset_id = None  # the first copy keeps the link
            elif source == "dlc_load":
                name = req.name or "Imported dlc_load"
                slug = state._unique_slug(name, req.slug)
                ps = import_from_dlc_load(state.paths.user_dir, name=name, slug=slug)
            else:
                raise HTTPException(status_code=400, detail=f"Unsupported import source: {req.source!r}")
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except SchemaMismatchError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if not ps.items:
            raise HTTPException(
                status_code=400, detail="The launcher load order has no mods, so nothing was imported."
            )
        state.store.save_playset(ps)
        if req.activate or state.active_slug is None:
            state._save_active_slug(ps.slug)
            state.resolve_active()
        return asdict(ps)


@router.post("/api/playsets/import/collection")
def import_steam_collection(
    req: ImportCollectionRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    try:
        cid = extract_collection_id(req.collection)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    child_ids = state.steam_client.fetch_collection_details(cid)
    warnings = list(state.steam_client.last_warnings)
    if not child_ids:
        reason = " ".join(warnings) or "Check that the ID is a public collection."
        raise HTTPException(
            status_code=400,
            detail=f"Steam collection {cid} returned no mods, so nothing was imported. {reason}",
        )
    with state._lock:
        steam_to_reg: dict[str, str] = {}
        for desc in state.descriptors:
            if desc.remote_file_id:
                steam_to_reg[str(desc.remote_file_id)] = desc.registry_id

        items: list[PlaysetItem] = []
        missing_ids: list[str] = []
        for wid in child_ids:
            reg_id = steam_to_reg.get(wid)
            if reg_id is None:
                missing_ids.append(wid)
                reg_id = f"mod/ugc_{wid}.mod"
            items.append(PlaysetItem(type="mod", registry_id=reg_id, enabled=True))

        name = req.name or f"Steam Collection {cid}"
        slug = state._unique_slug(name, req.slug)
        ps = Playset(
            slug=slug,
            name=name,
            source=f"steam:collection:{cid}",
            updated_at=_utc_now_iso(),
            items=drop_duplicate_mods(items),
        )
        state.store.save_playset(ps)
        if req.activate or state.active_slug is None:
            state._save_active_slug(ps.slug)
            state.resolve_active()
        return {
            "playset": asdict(ps),
            "missing_ids": missing_ids,
            "warnings": warnings,
        }


@router.post("/api/playsets/import/json")
def import_json_playset(
    payload: dict[str, Any],
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        raw_data = payload.get("data", payload)
        if not isinstance(raw_data, dict):
            raise HTTPException(
                status_code=400, detail="The JSON must be an object with a 'mods' list."
            )
        req_slug = payload.get("slug")
        activate = bool(payload.get("activate", True))
        name = str(raw_data.get("name") or "Imported Playset")
        slug = state._unique_slug(name, str(req_slug) if req_slug is not None else None)
        try:
            ps = state.store.import_paradox_json(
                raw_data, slug=slug, descriptors=state.descriptor_map
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not ps.items:
            raise HTTPException(
                status_code=400,
                detail="The JSON has no entries with a steamId in 'mods', so nothing was imported.",
            )
        state.store.save_playset(ps)
        raw_triage = (
            raw_data.get("codex_triage")
            if isinstance(raw_data.get("codex_triage"), dict)
            else payload.get("codex_triage")
        )
        if isinstance(raw_triage, dict):
            state.triage_store.import_triage_dict(ps.slug, raw_triage)
        if activate or state.active_slug is None:
            state._save_active_slug(ps.slug)
            state.resolve_active()
        return asdict(ps)


@router.get("/api/playsets/{slug}")
def get_playset(slug: str, state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    try:
        ps = state.store.get_playset(valid)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return asdict(ps)


def materialize_frozen_descriptors_for_playset(
    playset: Playset,
    user_dir: Path,
    data_root: Path,
) -> dict[str, str]:
    """Materialize ``codex_frozen_*.mod`` descriptors for enabled pinned items."""
    pins = _enabled_mod_pins(playset)
    if not pins:
        return {}
    store_root, notice = resolve_frozen_root(data_root)
    if notice is not None:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot materialize frozen descriptors: {notice}",
        )
    frozen_descriptor_ids: dict[str, str] = {}
    for reg_id, frozen_ref in pins.items():
        try:
            store_key, digest = validate_frozen_ref(frozen_ref)
            frozen_reg_id = materialize_frozen_descriptor(
                user_dir, store_root, store_key, digest
            )
        except (ValueError, FrozenModError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Could not write frozen descriptor for {reg_id}: {exc}",
            ) from exc
        frozen_descriptor_ids[reg_id] = frozen_reg_id
    return frozen_descriptor_ids


@router.put("/api/playsets/{slug}")
def update_playset(
    slug: str,
    req: UpdatePlaysetRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        valid = _validate_slug_or_400(slug)
        try:
            ps = state.store.get_playset(valid)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        acyclic_links, link_warnings = state.load_acyclic_links_safe()
        link_moves: list[dict[str, Any]] = []
        auto_disabled_patches: list[dict[str, Any]] = []
        if req.name is not None:
            ps.name = req.name.strip() or ps.name
        if req.items is not None:
            try:
                parsed_items = parse_and_validate_playset_items(
                    req.items, existing_items=ps.items
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if ps.finalized:
                ps.items = parsed_items
            else:
                enforced_items, raw_moves = calculate_link_enforcement(
                    parsed_items, acyclic_links, state.descriptor_map
                )
                ps.items = enforced_items
                link_moves = [asdict(m) for m in raw_moves]
                if valid == state.active_slug:
                    try:
                        try:
                            steam_items = state.steam_client.cached_items()
                        except Exception:
                            steam_items = None
                        effective_descriptors, _ = state.effective_descriptors_for_playset(ps)
                        combined_overrides = set(ps.missing_dep_override_patch_ids) | set(
                            req.explicitly_enabled_patch_ids
                        )
                        fork_upstream_map = state.active_fork_upstream_map_for_playset(ps)
                        disabled = auto_disable_patches_with_missing_sources(
                            ps.items,
                            effective_descriptors,
                            state.workspace,
                            user_dir=state.paths.user_dir,
                            explicitly_enabled_patch_ids=combined_overrides,
                            steam_items_cache=steam_items,
                            fork_upstream_map=fork_upstream_map,
                            external_store=state.external_patch_store,
                        )
                        ps.missing_dep_override_patch_ids = reconcile_missing_dep_overrides(
                            ps.items,
                            effective_descriptors,
                            state.workspace,
                            combined_overrides,
                            user_dir=state.paths.user_dir,
                            fork_upstream_map=fork_upstream_map,
                            external_store=state.external_patch_store,
                        )
                        auto_disabled_patches = [d.to_dict() for d in disabled]
                    except Exception as exc:
                        logger.warning("Auto-disable missing patch deps check failed on save: %s", exc)
        else:
            dups = find_duplicate_mod_registry_ids(ps.items)
            if dups:
                raise HTTPException(
                    status_code=400,
                    detail=f"Duplicate mod registry_id in playset: {dups[0]}",
                )

        ps.updated_at = _utc_now_iso()
        state.store.save_playset(ps)

        if valid == state.active_slug:
            state.resolve_active()
        return {
            **asdict(ps),
            "link_moves": link_moves,
            "link_warnings": link_warnings,
            "auto_disabled_patches": auto_disabled_patches,
        }


def _recycle_backup_dir(state: CodexState) -> Path:
    """The backup folder for the recycle bin. Resolved before taking the state lock, because a saved
    folder on an unreachable network share can take many seconds to answer."""
    settings = backups.load_settings(state.data_root)
    user_dir = state.paths.user_dir if state.paths is not None else None
    return backups.resolve_backup_dir(state.data_root, settings, user_dir)[0]


def _recycle_before_delete(state: CodexState, slug: str, backup_dir: Path) -> str | None:
    """Copy a playset into the recycle bin before it is deleted. Returns the entry's folder.

    Raises 500, before anything is deleted, if the copy fails. Read-only mode refuses the delete
    itself afterwards, so nothing is copied there.
    """
    if state.read_only:
        return None
    try:
        ps = state.store.get_playset(slug)
        name, mod_count = ps.name, sum(1 for item in ps.items if item.type == "mod")
    except Exception:  # a damaged file is still worth keeping
        name, mod_count = slug, 0
    try:
        entry = backups.recycle_playset(
            playsets_dir=state.playsets_dir,
            slug=slug,
            backup_dir=backup_dir,
            name=name,
            mod_count=mod_count,
        )
    except (OSError, backups.BackupError) as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Could not move playset '{slug}' to the recycle bin, so it was not deleted: {exc}",
        ) from exc
    return entry["path"]


@router.delete("/api/playsets/{slug}")
def delete_playset(slug: str, state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    recycle_dir = None if state.read_only else _recycle_backup_dir(state)
    with state._lock:
        valid = _validate_slug_or_400(slug)
        if not (state.playsets_dir / f"{valid}.json").is_file():
            raise HTTPException(status_code=404, detail=f"Playset not found: {valid}")
        recycled = _recycle_before_delete(state, valid, recycle_dir) if recycle_dir is not None else None
        # Remove sidecars before deleting the playset JSON: if a sidecar removal fails, the
        # playset itself is still intact. Remove the error baseline first, then triage.
        baseline_deleted = False
        try:
            baseline_deleted = bool(state.error_baseline_store.delete_baseline(valid))
        except (OSError, PermissionError) as exc:
            if recycled is not None:  # nothing was deleted, so the recycle-bin copy isn't needed
                shutil.rmtree(recycled, ignore_errors=True)
            status = 403 if state.error_baseline_store.read_only else 500
            raise HTTPException(
                status_code=status,
                detail=(
                    f"Could not remove the error baseline for playset '{valid}', "
                    f"so it was not deleted: {exc}"
                ),
            ) from exc
        try:
            state.triage_store.delete_triage(valid)
        except OSError as exc:
            if recycled is not None and not baseline_deleted:
                shutil.rmtree(recycled, ignore_errors=True)
            status = 403 if state.triage_store.read_only else 500
            detail = (
                f"Could not remove the triage data for playset '{valid}', so it was not deleted: {exc}"
            )
            if baseline_deleted and recycled is not None:
                detail += f" The error baseline was saved in the recycle bin ({recycled})."
            raise HTTPException(status_code=status, detail=detail) from exc
        # From here on, keep the recycle-bin copy even if a step fails: it may be all that is left.
        if not state.store.delete_playset(valid):
            raise HTTPException(status_code=404, detail=f"Playset not found: {valid}")
        if state.active_slug == valid:
            remaining = state.store.list_playsets()
            next_slug = remaining[0].slug if remaining else None
            state._save_active_slug(next_slug)
            state.resolve_active()
        return {"deleted": valid, "active_slug": state.active_slug, "recycled": recycled}


@router.post("/api/playsets/{slug}/activate")
def activate_playset(slug: str, state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    with state._lock:
        valid = _validate_slug_or_400(slug)
        try:
            ps = state.store.get_playset(valid)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        ps, link_moves, link_warnings = enforce_links_and_save(
            state,
            ps,
            label="Before enforcing load-after links",
            resolve_if_active=False,
        )
        state._save_active_slug(valid)
        state.resolve_active()
        return {
            "active_slug": valid,
            "name": ps.name,
            "link_moves": link_moves,
            "link_warnings": link_warnings,
        }


@router.get("/api/playsets/{slug}/export/json")
def export_json_playset(
    slug: str,
    include_triage: bool = Query(default=False),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        valid = _validate_slug_or_400(slug)
        try:
            ps = state.store.get_playset(valid)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        exported, warnings = state.store.export_paradox_json(ps, mod_lookup=state.descriptor_map)
        if include_triage:
            exported["codex_triage"] = state.triage_store.export_triage_dict(valid)
        return {"export": exported, "warnings": warnings}


@router.post("/api/playsets/{slug}/apply", response_model=ApplyPlaysetResponse)
def apply_playset(
    slug: str,
    req: ApplyPlaysetRequest | None = None,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    user_dir = state.paths.user_dir
    if user_dir is None:
        raise HTTPException(status_code=400, detail="Stellaris user_dir is not configured.")
    try:
        state.store.get_playset(valid)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if resolve_paradox_status_fn()().get("blocked_apply"):
        raise HTTPException(
            status_code=409,
            detail="Cannot apply playset while Stellaris or Paradox Launcher is running.",
        )

    capture_last_run_error_baseline(state, already_checked_idle=True)

    last_applied: LastAppliedRecord | None = None
    try:
        last_applied = state.campaign_store.load().last_applied
    except Exception as exc:
        logger.warning("Failed to load campaign records before apply scan: %s", exc)

    try:
        candidates, existing_dirs, scan_warnings = collect_auto_link_candidates(
            user_dir, last_applied
        )
        for warning in scan_warnings:
            logger.warning("Campaign auto-link scan warning: %s", warning)
    except Exception as exc:
        logger.warning("Failed to scan save games for campaign auto-link: %s", exc)
        candidates = []
        existing_dirs = None

    with state._lock:
        try:
            ps = state.store.get_playset(valid)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        if resolve_paradox_status_fn()().get("blocked_apply"):
            raise HTTPException(
                status_code=409,
                detail="Cannot apply playset while Stellaris or Paradox Launcher is running.",
            )

        eff_descriptors, _frozen_warnings = state.effective_descriptors_for_playset(ps)
        enabled_pins = _enabled_mod_pins(ps)
        missing_pinned = [
            f"{reg_id} ({ref})"
            for reg_id, ref in enabled_pins.items()
            if reg_id not in eff_descriptors
        ]
        if missing_pinned:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Cannot apply playset: frozen snapshot(s) missing or invalid for: "
                    + ", ".join(missing_pinned)
                ),
            )

        try:
            launcher_id, matches = find_launcher_playset(
                ps, user_dir, state.store.claimed_launcher_ids(ps.slug)
            )
        except SchemaMismatchError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if matches:
            choice = req.launcher_choice if req is not None else None
            if choice in {m["id"] for m in matches}:
                launcher_id = choice
            elif choice != "new":
                return {"applied": False, "enabled_count": 0, "launcher_matches": matches}

        ps, link_moves, link_warnings = enforce_links_and_save(
            state,
            ps,
            label="Before enforcing load-after links",
            resolve_if_active=True,
        )

        mod_dir = user_dir / "mod"
        pre_existing_frozen = (
            {p.name for p in mod_dir.glob("codex_frozen_*.mod")}
            if mod_dir.is_dir()
            else set()
        )
        frozen_descriptor_ids = materialize_frozen_descriptors_for_playset(
            ps, user_dir, state.data_root
        )

        def _cleanup_new_frozen_descriptors() -> None:
            for mod_rel in frozen_descriptor_ids.values():
                fname = Path(mod_rel).name
                if fname not in pre_existing_frozen:
                    try:
                        (mod_dir / fname).unlink(missing_ok=True)
                    except OSError:
                        pass

        try:
            apply_result = apply_playset_to_paradox(
                ps,
                user_dir,
                launcher_playset_id=launcher_id,
                frozen_descriptor_ids=frozen_descriptor_ids,
            )
        except ParadoxRunningError as exc:
            _cleanup_new_frozen_descriptors()
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except SchemaMismatchError as exc:
            _cleanup_new_frozen_descriptors()
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            _cleanup_new_frozen_descriptors()
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        remember_launcher_playset(state, ps, apply_result)

        frozen_cleanup_warnings = remove_unused_frozen_descriptors(
            user_dir, frozen_descriptor_ids.values()
        )
        if frozen_cleanup_warnings:
            apply_result = {
                **apply_result,
                "warnings": [*apply_result.get("warnings", []), *frozen_cleanup_warnings],
            }

        frozen_id_set = set(frozen_descriptor_ids.values())
        skipped_frozen = [
            mid
            for mid in apply_result.get("skipped_unregistered_mods", [])
            if mid in frozen_id_set
        ]
        save_skipped_frozen_items(state.data_root, skipped_frozen)

        try:
            records_data = state.campaign_store.load()
            apply_auto_link_candidates(records_data, candidates, existing_dirs)
            enabled_mod_ids = [
                item.registry_id
                for item in ps.items
                if item.type == "mod" and item.enabled and item.registry_id
            ]
            mod_names = {
                reg_id: (
                    eff_descriptors[reg_id].name
                    if reg_id in eff_descriptors
                    else reg_id
                )
                for reg_id in enabled_mod_ids
            }
            records_data.last_applied = LastAppliedRecord(
                playset_slug=ps.slug,
                applied_at=time.time(),
                enabled_mod_ids=enabled_mod_ids,
                mod_names=mod_names,
                frozen_refs=_enabled_mod_pins(ps),
            )
            state.campaign_store.save(records_data)
        except CampaignRecordsSchemaError as exc:
            logger.warning("Skipping campaign record update due to schema mismatch: %s", exc)
        except Exception as exc:
            logger.warning("Failed to update campaign records after apply: %s", exc)

        return {
            **apply_result,
            "link_moves": link_moves,
            "link_warnings": link_warnings,
        }


@router.get("/api/playsets/{slug}/snapshots")
def list_playset_snapshots(
    slug: str,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    try:
        state.store.get_playset(valid)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "slug": valid,
        "snapshots": [asdict(s) for s in state.store.list_snapshots(valid)],
    }


@router.post("/api/playsets/{slug}/snapshots")
def create_playset_snapshot(
    slug: str,
    req: CreateSnapshotRequest = Body(default_factory=CreateSnapshotRequest),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    with state._lock:
        try:
            snap = state.store.create_snapshot(valid, reason="manual", label=req.label.strip())
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return asdict(snap)


@router.post("/api/playsets/{slug}/snapshots/{snapshot_id}/restore")
def restore_playset_snapshot(
    slug: str,
    snapshot_id: str,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    valid_snap = _validate_snapshot_id_or_400(snapshot_id)
    with state._lock:
        try:
            restored = state.store.restore_snapshot(valid, valid_snap)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if valid == state.active_slug:
            state.resolve_active()
        return {"restored_snapshot_id": valid_snap, "playset": asdict(restored)}


@router.post("/api/playsets/{slug}/fix-dependencies/preview")
def preview_fix_dependencies(
    slug: str,
    req: FixDependenciesRequest = Body(default_factory=FixDependenciesRequest),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    try:
        ps = state.store.get_playset(valid)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    acyclic_links, link_warnings = state.load_acyclic_links_safe()
    eff_descriptors, _ = state.effective_descriptors_for_playset(ps)
    plan = plan_dependency_fix(
        ps,
        eff_descriptors,
        strategy=req.strategy,
        acyclic_links=acyclic_links,
        fork_upstream_map=state.active_fork_upstream_map_for_playset(ps),
    )
    whatif_summary: dict[str, int] | None = None
    simulated_enabled_order: list[str] | None = None

    if req.include_whatif and valid == state.active_slug and plan.moves:
        with state._lock:
            world_index = state.world_index
            descriptors = eff_descriptors
            cache_dir = state.cache_dir
            steam_items = state.steam_client.cached_items()
            game_version = state.effective_game_version()
            user_dir = state.paths.user_dir
            workspace = state.workspace
            write_cache = not state.read_only

        reorders = build_whatif_reorders(plan.baseline_enabled_order, plan.plan_enabled_order)
        report = simulate_whatif(
            playset=ps,
            baseline_world_index=world_index,
            descriptors=descriptors,
            request=WhatIfRequest(reorder_moves=reorders),
            cache_dir=cache_dir,
            steam_items=steam_items,
            game_version=game_version,
            user_dir=user_dir,
            patch_workspace=workspace,
            acyclic_links=acyclic_links,
            digest_cache=state._digest_cache,
            write_cache=write_cache,
        )
        whatif_summary = dict(report.summary)
        simulated_enabled_order = list(report.simulated_enabled_order)

    return {
        **asdict(plan),
        "whatif_summary": whatif_summary,
        "simulated_enabled_order": simulated_enabled_order,
        "link_warnings": link_warnings,
    }


@router.post("/api/playsets/{slug}/fix-dependencies/apply")
def apply_fix_dependencies(
    slug: str,
    req: FixDependenciesRequest = Body(default_factory=FixDependenciesRequest),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    with state._lock:
        try:
            ps = state.store.get_playset(valid)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        if ps.finalized:
            raise HTTPException(
                status_code=409,
                detail=f"Playset '{ps.slug}' is finalized and cannot be modified. Un-finalize it first.",
            )

        acyclic_links, link_warnings = state.load_acyclic_links_safe()
        eff_descriptors, _ = state.effective_descriptors_for_playset(ps)
        plan = plan_dependency_fix(
            ps,
            eff_descriptors,
            strategy=req.strategy,
            acyclic_links=acyclic_links,
            fork_upstream_map=state.active_fork_upstream_map_for_playset(ps),
        )
        if not plan.moves:
            return {
                "applied": False,
                "plan": asdict(plan),
                "playset": asdict(ps),
                "link_warnings": link_warnings,
            }

        state.store.create_snapshot(
            valid,
            reason="pre_fix_deps",
            label=f"Before fix dependencies ({plan.strategy_used})",
            playset=ps,
        )
        ps.items = plan.reordered_items
        ps.updated_at = _utc_now_iso()
        state.store.save_playset(ps, create_auto_snapshot=False)
        if valid == state.active_slug:
            state.resolve_active()
        return {
            "applied": True,
            "plan": asdict(plan),
            "playset": asdict(ps),
            "link_warnings": link_warnings,
        }


def _is_codex_patch_registry_id(reg_id: str) -> bool:
    low = reg_id.lower()
    return low.startswith(f"mod/{CODEX_PATCH_PREFIX}") or low.startswith(CODEX_PATCH_PREFIX)


@dataclass
class _ReorderResolveInputs:
    """Copies of the shared state a reorder preview needs, taken under `state._lock`.

    The preview resolves world indexes outside the lock from these copies, so a
    dry run never mutates `state.vanilla_manifest` / `state.mod_manifests` and
    does not block other requests while large playsets are resolved.
    """

    game_dir: Path | None
    cache_dir: Path
    read_only: bool
    compat_version: str | None
    vanilla_manifest: LayerManifest | None
    mod_manifests: dict[str, LayerManifest]
    descriptor_map: dict[str, ModDescriptor]
    digest_cache: DigestCache


def _snapshot_reorder_inputs(
    state: CodexState,
    descriptor_map: dict[str, ModDescriptor] | None = None,
) -> _ReorderResolveInputs:
    return _ReorderResolveInputs(
        game_dir=state.paths.game_dir,
        cache_dir=state.cache_dir,
        read_only=state.read_only,
        compat_version=state._compat_version(),
        vanilla_manifest=state.vanilla_manifest,
        mod_manifests=dict(state.mod_manifests),
        descriptor_map=dict(state.descriptor_map) if descriptor_map is None else dict(descriptor_map),
        digest_cache=state._digest_cache,
    )


def _resolve_playset_world_index(inputs: _ReorderResolveInputs, playset: Playset) -> WorldIndex:
    """Resolve `playset` from snapshotted inputs. Newly built manifests stay in `inputs` only."""
    # On-disk layer caches are Codex-owned and safe to write (skipped in read-only mode);
    # the shared in-memory manifests are left untouched. The live digest cache is shared and
    # gains entries here.
    cache_kwargs: dict[str, Any] = {"write_cache": False} if inputs.read_only else {}
    vanilla_manifest = inputs.vanilla_manifest
    if vanilla_manifest is None:
        if inputs.game_dir is not None and inputs.game_dir.is_dir():
            vanilla_manifest, _ = build_or_load_layer_manifest(
                inputs.cache_dir,
                layer_key="vanilla",
                root_path=inputs.game_dir,
                archive_path=None,
                **cache_kwargs,
            )
        else:
            vanilla_manifest = LayerManifest(layer_key="vanilla", source_kind="dir")
        inputs.vanilla_manifest = vanilla_manifest

    layers: list[VfsLayerInput] = [
        VfsLayerInput(
            layer_index=0,
            registry_id="vanilla",
            mod_name="Vanilla",
            root_path=inputs.game_dir,
            archive_path=None,
            replace_paths=(),
            manifest=vanilla_manifest,
        )
    ]

    enabled_descs: list[tuple[ModDescriptor, str | None]] = []
    for item in playset.items:
        if item.type != "mod" or not item.enabled or not item.registry_id:
            continue
        desc = inputs.descriptor_map.get(item.registry_id)
        if desc is not None:
            enabled_descs.append((desc, item.frozen_ref))

    for layer_idx, (desc, frozen_ref) in enumerate(enabled_descs, start=1):
        cache_key = layer_cache_key(desc.registry_id, frozen_ref)
        manifest = inputs.mod_manifests.get(cache_key)
        if manifest is None:
            manifest, _ = build_or_load_layer_manifest(
                inputs.cache_dir,
                layer_key=cache_key,
                root_path=desc.path,
                archive_path=desc.archive,
                **cache_kwargs,
            )
            inputs.mod_manifests[cache_key] = manifest
        layers.append(
            VfsLayerInput(
                layer_index=layer_idx,
                registry_id=desc.registry_id,
                mod_name=desc.name,
                root_path=desc.path,
                archive_path=desc.archive,
                replace_paths=tuple(desc.replace_path),
                manifest=manifest,
            )
        )

    return resolve_world_index(
        layers,
        compat_version=inputs.compat_version,
        digest_cache=inputs.digest_cache,
    )


def _conflict_winner_and_participants(
    c: ConflictRecord,
    layer_reg_map: dict[int, str],
) -> tuple[str, set[str]]:
    win_reg = _resolve_layer_registry_id(c.winner_layer, c, layer_reg_map, is_winner=True)
    participants: set[str] = {win_reg} if win_reg else set()
    for idx in c.losing_layers:
        reg = _resolve_layer_registry_id(idx, c, layer_reg_map, is_winner=False)
        if reg:
            participants.add(reg)
    for e in c.timeline:
        if e.status == "truncated":
            continue
        reg = "vanilla" if e.layer_index == 0 else (layer_reg_map.get(e.layer_index) or e.registry_id)
        if reg:
            participants.add(reg)
    return win_reg, participants


def _replace_path_state(
    wi: WorldIndex,
    layer_reg_map: dict[int, str],
) -> dict[str, tuple[str, frozenset[str]]]:
    rp_map: dict[str, tuple[str, frozenset[str]]] = {}
    for c in wi.conflicts:
        if c.tier != "file" or c.rule != "REPLACE_PATH":
            continue
        win_reg = _resolve_layer_registry_id(c.winner_layer, c, layer_reg_map, is_winner=True)
        suppressed = frozenset(
            "vanilla" if e.layer_index == 0 else (layer_reg_map.get(e.layer_index) or e.registry_id)
            for e in c.timeline
            if e.status == "suppressed_by_replace_path"
        )
        rp_map[c.key] = (win_reg, suppressed)
    return rp_map


@router.post("/api/playsets/{slug}/reorder-relative")
def reorder_playset_relative(
    slug: str,
    req: RelativeReorderRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        valid = _validate_slug_or_400(slug)
        try:
            ps = state.store.get_playset(valid)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        if ps.finalized:
            raise HTTPException(
                status_code=409,
                detail=f"Playset '{ps.slug}' is finalized and cannot be modified. Un-finalize it first.",
            )

        dups = find_duplicate_mod_registry_ids(ps.items)
        if dups:
            raise HTTPException(
                status_code=400,
                detail=f"Duplicate mod registry_id in playset: {dups[0]}",
            )

        moved_reg = req.registry_id.strip()
        target_reg = req.target_registry_id.strip()
        if not moved_reg or not target_reg:
            raise HTTPException(
                status_code=400,
                detail="registry_id and target_registry_id are required.",
            )
        if moved_reg == target_reg:
            raise HTTPException(
                status_code=400,
                detail="registry_id and target_registry_id must differ.",
            )
        if moved_reg.lower() == "vanilla" or target_reg.lower() == "vanilla":
            raise HTTPException(
                status_code=400,
                detail="Cannot reorder the vanilla layer.",
            )
        if _is_codex_patch_registry_id(moved_reg) or _is_codex_patch_registry_id(target_reg):
            raise HTTPException(
                status_code=400,
                detail="Cannot reorder Codex patch mods via conflict relative reorder.",
            )

        moved_item = next(
            (i for i in ps.items if i.type == "mod" and i.registry_id == moved_reg),
            None,
        )
        target_item = next(
            (i for i in ps.items if i.type == "mod" and i.registry_id == target_reg),
            None,
        )
        if moved_item is None or not moved_item.enabled:
            raise HTTPException(
                status_code=400,
                detail=f"Mod is missing or disabled in playset: {moved_reg}",
            )
        if target_item is None or not target_item.enabled:
            raise HTTPException(
                status_code=400,
                detail=f"Target mod is missing or disabled in playset: {target_reg}",
            )

        remaining_items = [
            PlaysetItem(**asdict(i))
            for i in ps.items
            if not (i.type == "mod" and i.registry_id == moved_reg)
        ]
        target_idx = next(
            idx
            for idx, i in enumerate(remaining_items)
            if i.type == "mod" and i.registry_id == target_reg
        )
        insert_idx = target_idx if req.relation == "before" else target_idx + 1
        requested_items = list(remaining_items)
        requested_items.insert(insert_idx, PlaysetItem(**asdict(moved_item)))
        acyclic_links, link_warnings = state.load_acyclic_links_safe()
        eff_descriptors, _ = state.effective_descriptors_for_playset(ps)
        sim_items, raw_link_moves = calculate_link_enforcement(
            requested_items, acyclic_links, eff_descriptors
        )
        link_moves = [asdict(m) for m in raw_link_moves]
        sim_ps = Playset(
            slug=ps.slug,
            name=ps.name,
            source=ps.source,
            updated_at=ps.updated_at,
            items=sim_items,
        )

        inputs = _snapshot_reorder_inputs(state, descriptor_map=eff_descriptors)
        active_base_wi = state.world_index if valid == state.active_slug else None
        descriptor_names = {reg_id: desc.name for reg_id, desc in eff_descriptors.items()}
        accepted_map = state.triage_store.accepted_conflicts_map(valid)
        eff_gv = state.effective_game_version()
        previewed_items = [asdict(i) for i in ps.items]

    # Heavy resolution runs outside the lock so other requests are not blocked.
    base_wi = active_base_wi or _resolve_playset_world_index(inputs, ps)
    sim_wi = _resolve_playset_world_index(inputs, sim_ps)

    base_reg_map = build_layer_reg_map(base_wi.layers)
    sim_reg_map = build_layer_reg_map(sim_wi.layers)
    name_by_reg: dict[str, str] = {"vanilla": "Vanilla"}
    name_by_reg.update(descriptor_names)
    for layer in (*base_wi.layers, *sim_wi.layers):
        if layer.layer_index > 0:
            name_by_reg[layer.registry_id] = layer.mod_name

    moved_name = name_by_reg.get(moved_reg, moved_reg)
    target_name = name_by_reg.get(target_reg, target_reg)
    pair_set = {moved_reg, target_reg}

    # 1. Pair conflicts flipped & Tier-2 collateral object winner changes
    base_conflicts = {c.conflict_id: c for c in base_wi.conflicts}
    sim_conflicts = {c.conflict_id: c for c in sim_wi.conflicts}
    pair_conflicts_flipped = 0
    collateral_object_winner_changes = 0

    for cid in sorted(set(base_conflicts) | set(sim_conflicts)):
        bc = base_conflicts.get(cid)
        sc = sim_conflicts.get(cid)
        ref = sc or bc
        if ref is None or ref.rule in ("MERGE", "DUPL"):
            continue

        if bc is not None:
            b_win, b_part = _conflict_winner_and_participants(bc, base_reg_map)
        else:
            b_wo = base_wi.winning_objects.get((ref.category, ref.key)) if ref.tier == "object" else None
            b_win = b_wo.winner_registry_id if b_wo is not None else ""
            b_part = {b_win} if b_win else set()

        if sc is not None:
            s_win, s_part = _conflict_winner_and_participants(sc, sim_reg_map)
        else:
            s_wo = sim_wi.winning_objects.get((ref.category, ref.key)) if ref.tier == "object" else None
            s_win = s_wo.winner_registry_id if s_wo is not None else ""
            s_part = {s_win} if s_win else set()

        if b_win == s_win:
            continue

        combined_part = b_part | s_part
        if pair_set.issubset(combined_part):
            pair_conflicts_flipped += 1

        if ref.tier == "object" and {b_win, s_win} != pair_set and bool(
            (combined_part - {"vanilla"} - pair_set)
        ):
            collateral_object_winner_changes += 1

    # 2. Tier-1 collateral active file winner changes (+ up to 10 samples)
    collateral_file_winner_changes = 0
    collateral_file_samples: list[dict[str, str]] = []
    for relpath in sorted(set(base_wi.active_files) | set(sim_wi.active_files)):
        b_af = base_wi.active_files.get(relpath)
        s_af = sim_wi.active_files.get(relpath)
        old_win_reg = base_reg_map.get(b_af[0], "vanilla") if b_af is not None else None
        new_win_reg = sim_reg_map.get(s_af[0], "vanilla") if s_af is not None else None
        if old_win_reg != new_win_reg and {old_win_reg, new_win_reg} != pair_set:
            collateral_file_winner_changes += 1
            if len(collateral_file_samples) < 10:
                display_rel = (
                    s_af[1].display_path
                    if s_af is not None
                    else (b_af[1].display_path if b_af is not None else relpath)
                )
                before_label = (
                    name_by_reg.get(old_win_reg, old_win_reg)
                    if old_win_reg is not None
                    else "(suppressed)"
                )
                after_label = (
                    name_by_reg.get(new_win_reg, new_win_reg)
                    if new_win_reg is not None
                    else "(suppressed)"
                )
                collateral_file_samples.append(
                    {
                        "relpath": display_rel,
                        "before_mod": before_label,
                        "after_mod": after_label,
                    }
                )

    # 3. Resurfaced accepted conflicts
    if accepted_map:
        base_acc_fps = {
            fp
            for c in base_wi.conflicts
            if (fp := compute_conflict_fingerprint(c, base_reg_map)) in accepted_map
        }
        sim_acc_fps = {
            fp
            for c in sim_wi.conflicts
            if (fp := compute_conflict_fingerprint(c, sim_reg_map)) in accepted_map
        }
        resurfaced_accepted_conflicts = len(base_acc_fps - sim_acc_fps)
    else:
        resurfaced_accepted_conflicts = 0

    # 4. New late_dependency violations across the full playset (including third-mod intermediaries)
    base_audit, _ = audit_baseline(
        playset=ps,
        world_index=base_wi,
        descriptors=inputs.descriptor_map,
        steam_items={},
        game_version=eff_gv,
        user_dir=None,
        patch_workspace=None,
        include_error_log=False,
        acyclic_links=acyclic_links,
    )
    sim_audit, _ = audit_baseline(
        playset=sim_ps,
        world_index=sim_wi,
        descriptors=inputs.descriptor_map,
        steam_items={},
        game_version=eff_gv,
        user_dir=None,
        patch_workspace=None,
        include_error_log=False,
        acyclic_links=acyclic_links,
    )
    base_late_pairs = {
        (f.registry_ids[0], f.registry_ids[1])
        for f in base_audit.findings
        if f.code == "late_dependency" and len(f.registry_ids) >= 2
    }
    new_late_dependencies: list[dict[str, str]] = []
    seen_new_late: set[tuple[str, str]] = set()
    for f in sim_audit.findings:
        if f.code != "late_dependency" or len(f.registry_ids) < 2:
            continue
        pair = (f.registry_ids[0], f.registry_ids[1])
        if pair not in base_late_pairs and pair not in seen_new_late:
            seen_new_late.add(pair)
            dep_reg, req_reg = pair
            new_late_dependencies.append(
                {
                    "mod": name_by_reg.get(dep_reg, dep_reg),
                    "registry_id": dep_reg,
                    "depends_on": name_by_reg.get(req_reg, req_reg),
                    "depends_on_registry_id": req_reg,
                }
            )

    # 5. REPLACE_PATH crossings
    base_rp = _replace_path_state(base_wi, base_reg_map)
    sim_rp = _replace_path_state(sim_wi, sim_reg_map)
    replace_path_crossings = sum(
        1 for rel in (set(base_rp) | set(sim_rp)) if base_rp.get(rel) != sim_rp.get(rel)
    )

    # 6. Check whether link enforcement undid the requested relative placement
    orig_enabled_order = [
        i.registry_id
        for i in ps.items
        if i.type == "mod" and i.enabled and i.registry_id
    ]
    requested_enabled_order = [
        i.registry_id
        for i in requested_items
        if i.type == "mod" and i.enabled and i.registry_id
    ]
    sim_enabled_order = [
        i.registry_id
        for i in sim_items
        if i.type == "mod" and i.enabled and i.registry_id
    ]
    moved_pos = sim_enabled_order.index(moved_reg) if moved_reg in sim_enabled_order else -1
    target_pos = sim_enabled_order.index(target_reg) if target_reg in sim_enabled_order else -1
    if req.relation == "before":
        order_violated = moved_pos > target_pos
    else:
        order_violated = moved_pos < target_pos
    reverted_to_original = (
        requested_enabled_order != orig_enabled_order
        and sim_enabled_order == orig_enabled_order
    )
    undone_by_link = order_violated or reverted_to_original

    undone_by_link_detail: str | None = None
    if undone_by_link:
        enforcing_desc = ", ".join(
            f"{m['mod_name']} after {m['anchor_mod_name']}" for m in link_moves
        )
        if enforcing_desc:
            undone_by_link_detail = (
                f"Cannot move {moved_name} {req.relation} {target_name}: "
                f"enforced load-after link ({enforcing_desc}) moved it back."
            )
        else:
            undone_by_link_detail = (
                f"Cannot move {moved_name} {req.relation} {target_name}: "
                "enforced load-after link prevents that placement."
            )

    preview_payload: dict[str, Any] = {
        "applied": False,
        "slug": valid,
        "moved": moved_reg,
        "moved_name": moved_name,
        "relation": req.relation,
        "target": target_reg,
        "target_name": target_name,
        "snapshot_id": None,
        "pair_conflicts_flipped": pair_conflicts_flipped,
        "collateral_file_winner_changes": collateral_file_winner_changes,
        "collateral_file_samples": collateral_file_samples,
        "collateral_object_winner_changes": collateral_object_winner_changes,
        "resurfaced_accepted_conflicts": resurfaced_accepted_conflicts,
        "new_late_dependencies": new_late_dependencies,
        "replace_path_crossings": replace_path_crossings,
        "invalidates_caches": True,
        "link_moves": link_moves,
        "link_warnings": link_warnings,
        "undone_by_link": undone_by_link,
        "undone_by_link_detail": undone_by_link_detail,
    }

    if req.dry_run:
        return preview_payload

    if undone_by_link:
        raise HTTPException(
            status_code=409,
            detail={
                "reason": undone_by_link_detail,
                "preview": preview_payload,
            },
        )

    if (new_late_dependencies or replace_path_crossings > 0) and not req.allow_dependency_violation:
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "Reorder introduces dependency or replace_path violations.",
                "preview": preview_payload,
            },
        )

    with state._lock:
        try:
            current = state.store.get_playset(valid)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if current.finalized:
            raise HTTPException(
                status_code=409,
                detail=f"Playset '{current.slug}' is finalized and cannot be modified. Un-finalize it first.",
            )
        if [asdict(i) for i in current.items] != previewed_items:
            raise HTTPException(
                status_code=409,
                detail="The playset changed while the reorder was being checked. Preview it again.",
            )
        ps = current
        snap = state.store.create_snapshot(
            valid,
            reason="pre_reorder_conflict",
            label=f"Before moving {moved_name} {req.relation} {target_name}",
            playset=ps,
        )
        ps.items = sim_items
        ps.updated_at = _utc_now_iso()
        state.store.save_playset(ps, create_auto_snapshot=False)
        if valid == state.active_slug:
            state.resolve_active()

        return {
            **preview_payload,
            "applied": True,
            "snapshot_id": snap.snapshot_id,
        }


@router.get("/api/mods")
def list_mods(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    steam_items = state.steam_client.cached_items()
    wins, losses = state._mod_win_loss_counts()
    mods_out = [
        state._serialize_mod(
            d,
            steam_items=steam_items,
            win_count=wins.get(d.registry_id, 0),
            loss_count=losses.get(d.registry_id, 0),
            include_description=False,
        )
        for d in state.descriptors
    ]
    return {"mods": mods_out}


@router.get("/api/mods/detail")
def get_mod_detail(
    registry_id: str = Query(...),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    desc = state.descriptor_map.get(registry_id)
    if desc is None:
        raise HTTPException(status_code=404, detail=f"Mod not found: {registry_id}")
    steam_items = state.steam_client.cached_items()
    wins, losses = state._mod_win_loss_counts()
    return state._serialize_mod(
        desc,
        steam_items=steam_items,
        win_count=wins.get(desc.registry_id, 0),
        loss_count=losses.get(desc.registry_id, 0),
        include_description=True,
    )


_TEXT_EXTENSIONS = frozenset(
    {
        ".txt",
        ".yml",
        ".yaml",
        ".gui",
        ".gfx",
        ".asset",
        ".mod",
        ".lua",
        ".shader",
        ".fxh",
        ".json",
        ".csv",
        ".md",
        ".ini",
        ".cfg",
        ".xml",
        ".log",
    }
)


def _is_text_relpath(relpath: str) -> bool:
    return Path(relpath).suffix.lower() in _TEXT_EXTENSIONS


def _resolve_mod_descriptor_fail_closed(
    state: CodexState,
    registry_id: str,
) -> tuple[ModDescriptor, bool]:
    """Resolve a mod descriptor, failing closed (409) when a pinned frozen snapshot is invalid."""
    active_ps = state.get_active_playset()
    active_item = (
        next(
            (
                item
                for item in active_ps.items
                if item.type == "mod" and item.enabled and item.registry_id == registry_id
            ),
            None,
        )
        if active_ps is not None
        else None
    )
    if active_item is not None and active_item.frozen_ref:
        eff_map, frozen_warnings = state.effective_descriptors_for_playset(active_ps)
        if registry_id not in eff_map:
            detail = next(
                (
                    w
                    for w in frozen_warnings
                    if registry_id in w or active_item.frozen_ref in w
                ),
                (
                    f"Pinned frozen snapshot '{active_item.frozen_ref}' for "
                    f"'{registry_id}' is missing or invalid."
                ),
            )
            raise HTTPException(status_code=409, detail=detail)
        return eff_map[registry_id], True

    desc = state.descriptor_map.get(registry_id)
    if desc is None:
        raise HTTPException(status_code=404, detail=f"Mod not found: {registry_id}")
    is_active_layer = bool(
        state.world_index is not None
        and any(
            int(layer.layer_index) > 0 and layer.registry_id == registry_id
            for layer in state.world_index.layers
        )
    )
    return desc, is_active_layer


def _is_within_real_root(candidate_real: str, root_real: str) -> bool:
    try:
        return os.path.commonpath([candidate_real, root_real]) == root_real
    except ValueError:
        return False


def _list_mod_files_from_disk(desc: ModDescriptor) -> list[tuple[str, int]]:
    entries: list[tuple[str, int]] = []
    if desc.archive:
        try:
            with zipfile.ZipFile(_long_path(desc.archive), "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    if stat.S_ISLNK(info.external_attr >> 16):
                        continue
                    raw_name = _normalize_zip_entry_name(info.filename)
                    try:
                        safe_rel = _validate_safe_relpath(raw_name)
                    except FilenameSelectionError:
                        continue
                    entries.append((safe_rel, int(info.file_size)))
        except (zipfile.BadZipFile, OSError, RuntimeError, EOFError) as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Failed to read archive '{desc.archive}': {exc}",
            ) from exc
        return entries

    if desc.path is None:
        return entries
    root_lp = _long_path(desc.path)
    if not os.path.isdir(root_lp):
        return entries
    root_real = os.path.realpath(root_lp)
    for dirpath, dirnames, filenames in os.walk(root_lp, followlinks=False):
        dirnames[:] = [
            d
            for d in dirnames
            if not os.path.islink(os.path.join(dirpath, d))
            and _is_within_real_root(os.path.realpath(os.path.join(dirpath, d)), root_real)
        ]
        for fname in filenames:
            full_path = os.path.join(dirpath, fname)
            if not _is_within_real_root(os.path.realpath(full_path), root_real):
                continue
            rel_raw = os.path.relpath(full_path, root_lp).replace("\\", "/")
            try:
                safe_rel = _validate_safe_relpath(rel_raw)
            except FilenameSelectionError:
                continue
            try:
                size = int(os.stat(full_path, follow_symlinks=False).st_size)
            except OSError:
                continue
            entries.append((safe_rel, size))
    return entries


@router.get("/api/mods/files", response_model=ModFilesResponse)
def list_mod_files(
    registry_id: str = Query(...),
    search: str = Query(default=""),
    limit: int = Query(default=500, ge=1, le=5000),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    reg_id = registry_id.strip()
    desc, is_active_layer = _resolve_mod_descriptor_fail_closed(state, reg_id)
    active_ps = state.get_active_playset()
    active_item = (
        next(
            (
                item
                for item in active_ps.items
                if item.type == "mod" and item.enabled and item.registry_id == reg_id
            ),
            None,
        )
        if active_ps is not None
        else None
    )
    frozen_ref = active_item.frozen_ref if active_item is not None else None
    cache_key = layer_cache_key(reg_id, frozen_ref)

    raw_files: list[tuple[str, int]]
    if is_active_layer and cache_key in state.mod_manifests:
        manifest = state.mod_manifests[cache_key]
        raw_files = [
            (fe.display_path or fe.relpath, int(fe.size))
            for fe in manifest.files.values()
        ]
    else:
        raw_files = _list_mod_files_from_disk(desc)

    search_l = search.strip().lower()
    filtered = [
        (rel, size)
        for rel, size in raw_files
        if not is_non_mod_relpath(rel) and (not search_l or search_l in rel.lower())
    ]
    filtered.sort(key=lambda pair: pair[0].lower())
    total_count = len(filtered)
    sliced = filtered[:limit]
    return {
        "registry_id": reg_id,
        "total_count": total_count,
        "truncated": total_count > len(sliced),
        "files": [
            ModFileItemDto(relpath=rel, size=size, is_text=_is_text_relpath(rel)).model_dump()
            for rel, size in sliced
        ],
    }


def _collect_workshop_ids_with_forks(state: CodexState) -> list[str]:
    seen: set[str] = set()
    ids: list[str] = []
    for d in state.descriptors:
        if d.remote_file_id:
            wid = str(d.remote_file_id).strip()
            if wid and wid not in seen:
                seen.add(wid)
                ids.append(wid)
    try:
        loaded = state.record_store.load()
        for rec in loaded.records.values():
            if rec.upstream_workshop_id:
                wid = str(rec.upstream_workshop_id).strip()
                if wid and wid not in seen:
                    seen.add(wid)
                    ids.append(wid)
    except Exception as exc:
        logger.warning("Could not load fork upstream Workshop IDs for refresh: %s", exc)
    return ids


def _is_paradox_or_game_running() -> bool:
    status = resolve_paradox_status_fn()()
    if isinstance(status, dict):
        return bool(
            status.get("blocked_apply")
            or status.get("stellaris_running")
            or status.get("launcher_running")
            or status.get("game_running")
            or status.get("any_running")
        )
    return bool(status)


def _resolve_frozen_fork_source(
    state: CodexState,
    frozen_ref: str,
) -> tuple[Path, bool, int | None]:
    try:
        store_key, digest = validate_frozen_ref(frozen_ref)
        frozen_root, _warning = resolve_frozen_root(state.data_root)
    except (FrozenModError, ValueError, OSError) as exc:
        raise HTTPException(status_code=409, detail=f"Invalid pinned frozen snapshot: {exc}") from exc

    snap_dir = frozen_root / store_key / digest
    content_dir = snap_dir / "content"
    meta_path = snap_dir / "meta.json"
    if not content_dir.is_dir() or not meta_path.is_file():
        raise HTTPException(
            status_code=409,
            detail=f"Pinned frozen snapshot '{frozen_ref}' is missing from disk.",
        )

    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise HTTPException(
            status_code=409,
            detail=f"Pinned frozen snapshot metadata is unreadable: {exc}",
        ) from exc

    captured_epoch = parse_iso_utc_epoch(
        meta.get("captured_at") if isinstance(meta, dict) else None
    )
    entries = list(content_dir.iterdir())
    if len(entries) == 1 and entries[0].is_file() and entries[0].suffix.lower() in (".zip", ".bin"):
        return entries[0], True, captured_epoch
    return content_dir, False, captured_epoch


def _preserve_accepted_conflicts_for_fork(
    state: CodexState,
    playset_slug: str,
    upstream_reg_id: str,
    fork_reg_id: str,
) -> None:
    if playset_slug != state.active_slug or state.world_index is None:
        return
    accepted_map = state.triage_store.accepted_conflicts_map(playset_slug)
    if not accepted_map:
        return
    layer_reg_map = build_layer_reg_map(state.world_index.layers)
    swapped_reg_map = {
        idx: (fork_reg_id if reg == upstream_reg_id else reg)
        for idx, reg in layer_reg_map.items()
    }
    new_entries: dict[str, dict[str, Any]] = {}
    for c in state.world_index.conflicts:
        orig_fp = compute_conflict_fingerprint(c, layer_reg_map)
        prev = accepted_map.get(orig_fp)
        if prev is None:
            continue
        new_fp = compute_conflict_fingerprint(c, swapped_reg_map)
        if new_fp == orig_fp or new_fp in accepted_map:
            continue
        winner_reg = _resolve_layer_registry_id(
            c.winner_layer, c, swapped_reg_map, is_winner=True
        )
        new_entries[new_fp] = {
            **dict(prev),
            "winner_registry_id": winner_reg,
        }
    if new_entries:
        state.triage_store.accept_conflicts(playset_slug, new_entries)


@router.post("/api/mods/fork")
def fork_workshop_mod(
    req: ForkModRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    if state.read_only:
        raise HTTPException(status_code=403, detail="Forking mods is disabled in read-only mode.")
    if _is_paradox_or_game_running():
        raise HTTPException(
            status_code=409,
            detail="Close Stellaris and the Paradox Launcher before forking a mod.",
        )
    if state.paths.user_dir is None:
        raise HTTPException(status_code=400, detail="Stellaris user directory is not configured.")

    upstream_reg_id = req.registry_id.strip()
    desc = state.descriptor_map.get(upstream_reg_id)
    if desc is None:
        raise HTTPException(status_code=404, detail=f"Mod not found: {upstream_reg_id}")
    if not desc.remote_file_id:
        raise HTTPException(
            status_code=400,
            detail="Only Steam Workshop mods can be forked.",
        )

    wid = str(desc.remote_file_id).strip()
    mod_dir = state.paths.user_dir / "mod"

    active_ps = state.get_active_playset()
    active_item = (
        next(
            (i for i in active_ps.items if i.type == "mod" and i.registry_id == upstream_reg_id),
            None,
        )
        if active_ps is not None
        else None
    )
    source_frozen_ref = active_item.frozen_ref if active_item is not None else None

    if source_frozen_ref:
        source_kind = "frozen"
        source_path, is_archive, upstream_updated = _resolve_frozen_fork_source(
            state, source_frozen_ref
        )
        live_ugc_path: Path | None = None
    else:
        source_kind = "live"
        is_archive = bool(desc.archive)
        raw_src = desc.archive if is_archive else desc.path
        if raw_src is None or not os.path.exists(_long_path(Path(raw_src))):
            raise HTTPException(
                status_code=404,
                detail=f"Workshop mod files for '{upstream_reg_id}' are missing on disk.",
            )
        source_path = Path(raw_src)
        live_ugc_path = mod_dir / f"ugc_{wid}.mod"
        fresh_installed, fresh_latest = read_fresh_acf_timestamps(
            state.paths.appworkshop_acf or state.paths.workshop_dir
        )
        steam_items = state.steam_client.cached_items()
        steam_entry = steam_items.get(wid)
        steam_ts: int | None = None
        if isinstance(steam_entry, dict) and steam_entry.get("time_updated") is not None:
            try:
                steam_ts = int(steam_entry["time_updated"])
            except (TypeError, ValueError):
                steam_ts = None
        upstream_updated = (
            fresh_installed.get(wid)
            if fresh_installed.get(wid) is not None
            else (fresh_latest.get(wid) if fresh_latest.get(wid) is not None else steam_ts)
        )

    try:
        raw_desc_text = read_source_descriptor_text(
            source_path,
            is_archive=is_archive,
            live_ugc_path=live_ugc_path,
        )
        source_desc = parse_descriptor_text(
            raw_desc_text,
            registry_id=upstream_reg_id,
            source_name=f"ugc_{wid}.mod",
            check_targets_on_disk=False,
        )
        slug = resolve_fork_slug(source_desc.name, wid, req.slug, mod_dir)
        check_fork_free_space(source_path, mod_dir, is_archive=is_archive)
    except ForkConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ForkValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to copy mod files: {exc}") from exc

    sweep_stale_fork_partials(mod_dir)

    try:
        partial_dir, rendered_descriptor = stage_fork_folder(
            source_path,
            mod_dir,
            slug,
            is_archive=is_archive,
            parsed_descriptor=source_desc,
            fork_name=req.custom_name,
            check_source_unchanged=(source_kind == "live"),
        )
    except ForkValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to copy mod files: {exc}") from exc

    fork_reg_id = f"mod/{slug}.mod"
    target_dir = mod_dir / slug
    fork_display_name = (
        req.custom_name.strip()
        if req.custom_name is not None and req.custom_name.strip()
        else f"{source_desc.name} (Fork)"
    )

    swapped_in_playset = False
    swap_skipped_reason: str | None = None
    failed_step: str | None = None
    copied_links_count = 0
    skipped_cycle_copies = 0
    skipped_limit_copies = 0
    warnings: list[str] = []
    active_slug_out: str | None = None

    with state._lock:
        if _is_paradox_or_game_running():
            _rmtree_lp(partial_dir)
            raise HTTPException(
                status_code=409,
                detail="Stellaris or the Paradox Launcher started while staging the fork.",
            )

        cur_active = state.get_active_playset()
        active_slug_out = cur_active.slug if cur_active is not None else None
        eligible_to_swap = False
        swap_index: int | None = None
        if not req.swap_in_active_playset:
            swap_skipped_reason = "not_requested"
        elif cur_active is None:
            swap_skipped_reason = "no_active_playset"
        elif cur_active.finalized:
            swap_skipped_reason = "playset_finalized"
        else:
            for idx, it in enumerate(cur_active.items):
                if it.type == "mod" and it.registry_id == upstream_reg_id:
                    swap_index = idx
                    break
            if swap_index is None:
                swap_skipped_reason = "upstream_not_in_active_playset"
            elif cur_active.items[swap_index].frozen_ref != source_frozen_ref:
                swap_skipped_reason = "frozen_ref_changed"
            else:
                eligible_to_swap = True

        if os.path.exists(_long_path(target_dir)) or os.path.exists(_long_path(mod_dir / f"{slug}.mod")):
            _rmtree_lp(partial_dir)
            raise HTTPException(
                status_code=409,
                detail=f"Fork '{slug}' already exists in {mod_dir}.",
            )

        try:
            commit_fork_folder(partial_dir, target_dir)
        except OSError as exc:
            _rmtree_lp(partial_dir)
            raise HTTPException(
                status_code=500,
                detail=f"Failed to move staged fork into '{target_dir}': {exc}",
            ) from exc

        # From this point on, the fork folder exists on disk: always return HTTP 200.
        try:
            write_fork_descriptor(state.paths.user_dir, slug, rendered_descriptor, target_dir)
        except Exception as exc:
            failed_step = "descriptor"
            warnings.append(f"Fork folder created, but failed to write descriptor '{slug}.mod': {exc}")

        try:
            (
                _loaded_records,
                copied_links_count,
                skipped_cycle_copies,
                skipped_limit_copies,
            ) = state.record_store.record_fork_and_copy_links(
                fork_reg_id,
                upstream_reg_id,
                upstream_workshop_id=wid,
                upstream_updated=upstream_updated,
                forked_at=_utc_now_iso(),
            )
        except Exception as exc:
            if failed_step is None:
                failed_step = "records"
            warnings.append(f"Fork folder created, but failed to update mod records: {exc}")

        if eligible_to_swap and cur_active is not None and swap_index is not None and failed_step is None:
            try:
                _preserve_accepted_conflicts_for_fork(
                    state, cur_active.slug, upstream_reg_id, fork_reg_id
                )
                state.store.create_snapshot(
                    cur_active.slug,
                    reason="pre_fork",
                    label=f"Before forking {source_desc.name}",
                    playset=cur_active,
                )
                old_item = cur_active.items[swap_index]
                cur_active.items[swap_index] = PlaysetItem(
                    type="mod",
                    registry_id=fork_reg_id,
                    enabled=old_item.enabled,
                    note=old_item.note,
                    frozen_ref=None,
                )
                cur_active.updated_at = _utc_now_iso()
                state.store.save_playset(cur_active, create_auto_snapshot=False)
                swapped_in_playset = True
            except Exception as exc:
                if failed_step is None:
                    failed_step = "swap"
                warnings.append(f"Fork created, but failed to swap it into active playset: {exc}")

    if not state.start_background_reindex():
        warnings.append(
            "A reindex is already running; another pass has been queued so the new fork will appear shortly."
        )

    return {
        "registry_id": fork_reg_id,
        "slug": slug,
        "name": fork_display_name,
        "path": str(target_dir),
        "upstream_workshop_id": wid,
        "source_kind": source_kind,
        "swapped_in_playset": swapped_in_playset,
        "swap_skipped_reason": swap_skipped_reason,
        "failed_step": failed_step,
        "copied_links_count": copied_links_count,
        "skipped_cycle_copies": skipped_cycle_copies,
        "skipped_limit_copies": skipped_limit_copies,
        "warnings": warnings,
        "active_playset": active_slug_out,
        "launcher_notice": (
            "Open the Paradox Launcher once, close it, then click Apply to Paradox again so the launcher registers this new fork."
        ),
    }


@router.post("/api/steam/refresh")
def refresh_steam_metadata(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    workshop_ids = _collect_workshop_ids_with_forks(state)
    refreshed = state.steam_client.fetch_published_file_details(workshop_ids)
    with state._lock:
        state.invalidate_candidates()
    return {
        "refreshed_count": len(refreshed),
        "warnings": list(state.steam_client.last_warnings),
    }


@router.post("/api/steam/sync-workshop", response_model=SyncWorkshopResponse)
def sync_workshop(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    if state.read_only:
        raise HTTPException(status_code=403, detail="Workshop sync is disabled in read-only mode.")
    if state.is_indexing():
        raise HTTPException(status_code=409, detail="Indexing already in progress")

    with state._lock:
        if state.is_indexing():
            raise HTTPException(status_code=409, detail="Indexing already in progress")
        sync_res = state.sync_workshop()
        changed = bool(sync_res.created or sync_res.updated or sync_res.pruned)
        pre_seq = state._auto_disable_event[0]
        if changed:
            state._reindex_unlocked(
                full=False,
                report_progress=True,
                log_stderr=False,
                sync_workshop=False,
            )
        else:
            state._load_acf_times()
            state._refresh_manifest_warnings()
        post_seq, post_at, post_patches = state._auto_disable_event
        workshop_ids = _collect_workshop_ids_with_forks(state)

    refreshed = state.steam_client.fetch_published_file_details(workshop_ids)
    steam_warnings = list(state.steam_client.last_warnings)
    with state._lock:
        state.invalidate_candidates()

    combined_warnings = list(dict.fromkeys([*sync_res.warnings, *steam_warnings]))
    return {
        "created": list(sync_res.created),
        "updated": list(sync_res.updated),
        "pruned": list(sync_res.pruned),
        "unchanged_count": sync_res.unchanged_count,
        "metadata_drift": list(sync_res.metadata_drift),
        "skipped_non_mods": list(sync_res.skipped_non_mods),
        "reindexed": changed,
        "refreshed_steam_count": len(refreshed),
        "synced_at": sync_res.synced_at,
        "backup_dir": sync_res.backup_dir,
        "warnings": combined_warnings,
        "auto_disabled_patches": list(post_patches) if post_seq > pre_seq else [],
        "auto_disable_seq": post_seq if post_seq > pre_seq else pre_seq,
        "auto_disable_at": post_at if post_seq > pre_seq else None,
    }
