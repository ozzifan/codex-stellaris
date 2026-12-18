"""Playset CRUD, Paradox import/apply, mod listing, and Steam refresh endpoints."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from stellaris_codex.api.deps import (
    _utc_now_iso,
    _validate_slug_or_400,
    _validate_snapshot_id_or_400,
    get_codex_state,
    resolve_paradox_status_fn,
)
from stellaris_codex.api.schemas import (
    ApplyPlaysetResponse,
    CreatePlaysetRequest,
    CreateSnapshotRequest,
    FixDependenciesRequest,
    ImportCollectionRequest,
    ImportParadoxRequest,
    PlaysetsListResponse,
    SyncWorkshopResponse,
    UpdatePlaysetRequest,
)
from stellaris_codex.api.state import CodexState
from stellaris_codex.formats.workshop_sync import sync_workshop_descriptors
from stellaris_codex.model.types import Playset, PlaysetItem
from stellaris_codex.playsets.diff import diff_playsets
from stellaris_codex.playsets.paradox_sync import (
    ParadoxRunningError,
    SchemaMismatchError,
    apply_playset_to_paradox,
    import_from_dlc_load,
    import_from_sqlite,
    list_sqlite_playsets,
)
from stellaris_codex.playsets.sorter import build_whatif_reorders, plan_dependency_fix
from stellaris_codex.playsets.steam_api import extract_collection_id
from stellaris_codex.playsets.store import _item_from_dict
from stellaris_codex.validate.whatif import WhatIfRequest, simulate_whatif

router = APIRouter()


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
    slug = state._unique_slug(req.name, req.slug)
    if (state.playsets_dir / f"{slug}.json").is_file():
        raise HTTPException(status_code=409, detail=f"Playset already exists: {slug}")

    items: list[PlaysetItem] = []
    source = "manual"
    if req.clone_from is not None:
        src_slug = _validate_slug_or_400(req.clone_from)
        try:
            src_ps = state.store.get_playset(src_slug)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=f"Source playset not found: {src_slug}") from exc
        items = [PlaysetItem(**asdict(i)) for i in src_ps.items]
        source = f"clone:{src_slug}"

    ps = Playset(
        slug=slug,
        name=req.name.strip() or slug,
        source=source,
        updated_at=_utc_now_iso(),
        items=items,
    )
    state.store.save_playset(ps)
    if state.active_slug is None:
        state._save_active_slug(ps.slug)
        state.resolve_active()
    return asdict(ps)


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
    source = req.source.strip().lower()
    try:
        if source == "sqlite":
            ps = import_from_sqlite(state.paths.user_dir, playset_id=req.playset_id)
            if req.name:
                ps.name = req.name
            ps.slug = state._unique_slug(ps.name, req.slug)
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
        items=items,
    )
    state.store.save_playset(ps)
    if req.activate or state.active_slug is None:
        state._save_active_slug(ps.slug)
        state.resolve_active()
    return {
        "playset": asdict(ps),
        "missing_ids": missing_ids,
        "warnings": list(state.steam_client.last_warnings),
    }


@router.post("/api/playsets/import/json")
def import_json_playset(
    payload: dict[str, Any],
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    raw_data = payload.get("data") if "data" in payload and isinstance(payload["data"], dict) else payload
    req_slug = payload.get("slug")
    activate = bool(payload.get("activate", True))
    name = str(raw_data.get("name") or "Imported Playset")
    slug = state._unique_slug(name, str(req_slug) if req_slug is not None else None)
    ps = state.store.import_paradox_json(raw_data, slug=slug, descriptors=state.descriptor_map)
    state.store.save_playset(ps)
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


@router.put("/api/playsets/{slug}")
def update_playset(
    slug: str,
    req: UpdatePlaysetRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    try:
        ps = state.store.get_playset(valid)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if req.name is not None:
        ps.name = req.name.strip() or ps.name
    if req.items is not None:
        ps.items = [_item_from_dict(item) for item in req.items]
    ps.updated_at = _utc_now_iso()
    state.store.save_playset(ps)

    if valid == state.active_slug:
        state.resolve_active()
    return asdict(ps)


@router.delete("/api/playsets/{slug}")
def delete_playset(slug: str, state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    if not state.store.delete_playset(valid):
        raise HTTPException(status_code=404, detail=f"Playset not found: {valid}")
    if state.active_slug == valid:
        remaining = state.store.list_playsets()
        next_slug = remaining[0].slug if remaining else None
        state._save_active_slug(next_slug)
        state.resolve_active()
    return {"deleted": valid, "active_slug": state.active_slug}


@router.post("/api/playsets/{slug}/activate")
def activate_playset(slug: str, state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    try:
        ps = state.store.get_playset(valid)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    state._save_active_slug(valid)
    state.resolve_active()
    return {"active_slug": valid, "name": ps.name}


@router.get("/api/playsets/{slug}/export/json")
def export_json_playset(slug: str, state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    try:
        ps = state.store.get_playset(valid)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    exported, warnings = state.store.export_paradox_json(ps, mod_lookup=state.descriptor_map)
    return {"export": exported, "warnings": warnings}


@router.post("/api/playsets/{slug}/apply", response_model=ApplyPlaysetResponse)
def apply_playset(slug: str, state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    if state.paths.user_dir is None:
        raise HTTPException(status_code=400, detail="Stellaris user_dir is not configured.")
    try:
        ps = state.store.get_playset(valid)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    try:
        return apply_playset_to_paradox(ps, state.paths.user_dir)
    except ParadoxRunningError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except SchemaMismatchError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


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

    plan = plan_dependency_fix(ps, state.descriptor_map, strategy=req.strategy)
    whatif_summary: dict[str, int] | None = None
    simulated_enabled_order: list[str] | None = None

    if valid == state.active_slug and plan.moves:
        with state._lock:
            world_index = state.world_index
            descriptors = dict(state.descriptor_map)
            cache_dir = state.cache_dir
            steam_items = state.steam_client._load_cache().get("items", {})
            game_version = state.effective_game_version()
            user_dir = state.paths.user_dir
            workspace = state.workspace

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
        )
        whatif_summary = dict(report.summary)
        simulated_enabled_order = list(report.simulated_enabled_order)

    return {
        **asdict(plan),
        "whatif_summary": whatif_summary,
        "simulated_enabled_order": simulated_enabled_order,
    }


@router.post("/api/playsets/{slug}/fix-dependencies/apply")
def apply_fix_dependencies(
    slug: str,
    req: FixDependenciesRequest = Body(default_factory=FixDependenciesRequest),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    try:
        ps = state.store.get_playset(valid)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    plan = plan_dependency_fix(ps, state.descriptor_map, strategy=req.strategy)
    if not plan.moves:
        return {"applied": False, "plan": asdict(plan), "playset": asdict(ps)}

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
    return {"applied": True, "plan": asdict(plan), "playset": asdict(ps)}


@router.get("/api/mods")
def list_mods(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    steam_items = state.steam_client._load_cache().get("items", {})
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
    steam_items = state.steam_client._load_cache().get("items", {})
    wins, losses = state._mod_win_loss_counts()
    return state._serialize_mod(
        desc,
        steam_items=steam_items,
        win_count=wins.get(desc.registry_id, 0),
        loss_count=losses.get(desc.registry_id, 0),
        include_description=True,
    )


@router.post("/api/steam/refresh")
def refresh_steam_metadata(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    workshop_ids = [d.remote_file_id for d in state.descriptors if d.remote_file_id]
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
    user_dir = state.paths.user_dir
    if user_dir is None or not user_dir.is_dir():
        raise HTTPException(status_code=400, detail="Stellaris user_dir is not configured.")
    workshop_dir = state.paths.workshop_dir
    if workshop_dir is None or not workshop_dir.is_dir():
        raise HTTPException(
            status_code=400,
            detail="Stellaris workshop_dir is not configured or not found on disk.",
        )
    if resolve_paradox_status_fn()().get("blocked_apply"):
        raise HTTPException(
            status_code=409,
            detail="Cannot sync Workshop descriptors while Stellaris or Paradox Launcher is running.",
        )

    with state._lock:
        if state.is_indexing():
            raise HTTPException(status_code=409, detail="Indexing already in progress")
        sync_res = sync_workshop_descriptors(
            user_dir,
            workshop_dir,
            appworkshop_acf=state.paths.appworkshop_acf,
            backup_root=state.data_root / "backups" / "workshop_sync",
        )
        state.last_workshop_sync = sync_res
        state.workshop_sync_warnings = list(sync_res.warnings)
        changed = bool(sync_res.created or sync_res.updated or sync_res.pruned)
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
        workshop_ids = [d.remote_file_id for d in state.descriptors if d.remote_file_id]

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
    }
