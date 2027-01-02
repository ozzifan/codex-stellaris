"""Campaign save listing, restore, and resume endpoints."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from stellaris_codex.api.deps import (
    _utc_now_iso,
    get_codex_state,
    remember_launcher_playset,
    resolve_paradox_status_fn,
)
from stellaris_codex.api.error_log_capture import capture_last_run_error_baseline
from stellaris_codex.api.routers.mod_records import enforce_links_and_save
from stellaris_codex.api.routers.playsets import materialize_frozen_descriptors_for_playset
from stellaris_codex.frozen_mods import (
    remove_unused_frozen_descriptors,
    resolve_descriptors_for_playset,
    resolve_frozen_root,
    save_skipped_frozen_items,
)
from stellaris_codex.frozen_refs import expected_store_key_for_registry_id
from stellaris_codex.api.schemas import (
    CampaignSavesListResponse,
    RestoreCampaignResponse,
    ResumeCampaignResponse,
    SaveCampaignRequest,
    SaveContentAvailableSave,
    SaveContentCategoryGroup,
    SaveContentMatchItem,
    SaveContentModResult,
    SaveContentUsageResponse,
)
from stellaris_codex.api.state import CodexState
from stellaris_codex.model.types import Playset, PlaysetItem
from stellaris_codex.playsets.paradox_sync import (
    ParadoxRunningError,
    SchemaMismatchError,
    apply_playset_to_paradox,
    find_launcher_playset,
)
from stellaris_codex.playsets.save_content import (
    SAVE_CONTENT_CAVEAT,
    SaveContentCategory,
    compute_playset_save_usage,
    find_disabled_save_mods,
    select_default_save,
)
from stellaris_codex.playsets.saves import (
    CampaignRecord,
    CampaignRecordsData,
    CampaignRecordsSchemaError,
    LastAppliedRecord,
    SaveMeta,
    _enabled_mod_pins,
    apply_auto_link_candidates,
    build_campaign_playset_slug_and_name,
    collect_auto_link_candidates,
    is_continue_target_match,
    is_version_mismatch,
    read_continue_game_title,
    read_save_meta,
    resolve_campaign_match,
    scan_recent_campaigns,
    validate_save_path,
    write_continue_game,
)
from stellaris_codex.runtime import system_dll_search

router = APIRouter()
logger = logging.getLogger(__name__)


def _enabled_mod_ids(ps: Playset) -> list[str]:
    return [
        item.registry_id
        for item in ps.items
        if item.type == "mod" and item.enabled and item.registry_id
    ]


def _mod_names_map(
    state: CodexState,
    enabled_ids: list[str],
    fallback_names: dict[str, str] | None = None,
    descriptors: dict[str, Any] | None = None,
) -> dict[str, str]:
    descs = state.descriptor_map if descriptors is None else descriptors
    fallbacks = fallback_names or {}
    return {
        rid: (
            descs[rid].name
            if rid in descs
            else fallbacks.get(rid, rid)
        )
        for rid in enabled_ids
    }


def _build_recorded_order_items(
    target_enabled_ids: list[str],
    source_ps: Playset | None,
    target_frozen_refs: dict[str, str] | None = None,
) -> list[PlaysetItem]:
    pins = target_frozen_refs or {}
    if source_ps is None:
        return [
            PlaysetItem(
                type="mod",
                registry_id=rid,
                enabled=True,
                frozen_ref=pins.get(rid),
            )
            for rid in target_enabled_ids
        ]

    target_set = set(target_enabled_ids)
    sep_before: dict[str, list[PlaysetItem]] = {}
    pending_seps: list[PlaysetItem] = []

    for item in source_ps.items:
        if item.type != "mod":
            pending_seps.append(PlaysetItem(**asdict(item)))
        elif item.registry_id and item.registry_id in target_set:
            if pending_seps:
                sep_before.setdefault(item.registry_id, []).extend(pending_seps)
                pending_seps = []

    items: list[PlaysetItem] = []
    for rid in target_enabled_ids:
        seps = sep_before.get(rid)
        if seps:
            items.extend(seps)
        items.append(
            PlaysetItem(
                type="mod",
                registry_id=rid,
                enabled=True,
                frozen_ref=pins.get(rid),
            )
        )

    if pending_seps:
        items.extend(pending_seps)
    return items


def _build_sav_fallback_items(
    target_enabled_ids: list[str],
    active_ps: Playset | None,
) -> list[PlaysetItem]:
    target_set = set(target_enabled_ids)
    items: list[PlaysetItem] = []
    seen_mods: set[str] = set()

    if active_ps is not None:
        for item in active_ps.items:
            copied = PlaysetItem(**asdict(item))
            if copied.type == "mod" and copied.registry_id:
                copied.enabled = copied.registry_id in target_set
                copied.frozen_ref = None
                seen_mods.add(copied.registry_id)
            items.append(copied)

    for rid in target_enabled_ids:
        if rid not in seen_mods:
            items.append(
                PlaysetItem(type="mod", registry_id=rid, enabled=True, frozen_ref=None)
            )
            seen_mods.add(rid)

    return items


def _restore_continue_game_bytes(cg_path: Path, prev_bytes: bytes | None) -> None:
    if prev_bytes is None:
        try:
            cg_path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("Failed to remove continue_game.json during rollback: %s", exc)
        return

    fd, tmp_name = tempfile.mkstemp(
        prefix=".continue_game.",
        suffix=".tmp",
        dir=str(cg_path.parent),
    )
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(prev_bytes)
        os.replace(tmp_name, cg_path)
    except OSError as exc:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        logger.warning("Failed to restore continue_game.json during rollback: %s", exc)


def _format_partial_state_detail(
    *,
    playset_name: str | None,
    step: str,
    applied: bool,
    continue_written: bool,
    launched: bool,
    error: Exception | str,
    notes: list[str],
) -> str:
    applied_note = (
        "Changes were applied to Paradox Launcher."
        if applied
        else "Paradox Launcher files were not updated."
    )
    continue_note = (
        "continue_game.json was updated."
        if continue_written
        else "continue_game.json was not updated."
    )
    launch_note = "Stellaris was launched." if launched else "Stellaris was not launched."
    if playset_name:
        prefix = f"Activated playset '{playset_name}', but {step} failed: {error}."
    else:
        prefix = f"Could not resume campaign because {step} failed: {error}."
    return " ".join([prefix, applied_note, continue_note, launch_note, *notes])


def _load_records_best_effort(
    state: CodexState,
    warnings: list[str] | None = None,
) -> CampaignRecordsData:
    try:
        return state.campaign_store.load()
    except Exception as exc:
        msg = f"Could not read campaign records: {exc}"
        logger.warning(msg)
        if warnings is not None:
            warnings.append(msg)
        return CampaignRecordsData()


def _resolve_save_meta_or_error(user_dir: Path, req: SaveCampaignRequest) -> SaveMeta:
    try:
        sav_path = validate_save_path(user_dir, req.campaign_dir, req.save_filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not sav_path.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"Save file not found: {req.campaign_dir}/{req.save_filename}",
        )

    meta, err = read_save_meta(sav_path, req.campaign_dir, req.save_filename)
    if meta is None:
        raise HTTPException(
            status_code=404,
            detail=err or f"Could not read save metadata: {req.campaign_dir}/{req.save_filename}",
        )
    return meta


def _restore_campaign_locked(
    state: CodexState,
    meta: SaveMeta,
) -> tuple[Playset, dict[str, Any]]:
    warnings: list[str] = []
    records_data = _load_records_best_effort(state, warnings)
    playsets = state.store.list_playsets()
    by_slug = {ps.slug: ps for ps in playsets}
    active_playset = by_slug.get(state.active_slug) if state.active_slug else None
    compat_version = state._compat_version()

    resolution = resolve_campaign_match(
        meta,
        records_data,
        playsets,
        active_playset,
        state.descriptor_map,
        compat_version=compat_version,
        frozen_root=resolve_frozen_root(state.data_root)[0],
    )

    if resolution.missing_snapshot_refs:
        raise HTTPException(
            status_code=409,
            detail=(
                "Cannot restore campaign: frozen snapshot(s) missing or invalid: "
                + ", ".join(resolution.missing_snapshot_refs)
            ),
        )

    if len(resolution.target_enabled_ids) == 0 and len(meta.mod_names) > 0:
        raise HTTPException(
            status_code=422,
            detail="Cannot restore campaign: none of its mods are currently installed.",
        )

    prev_active_slug = state.active_slug
    link_moves: list[dict[str, Any]] = []
    link_warnings: list[str] = []
    restored_ps: Playset

    if resolution.match_kind in ("recorded_playset", "exact_playset_match"):
        target_slug = resolution.matched_playset_slug
        if not target_slug or target_slug not in by_slug:
            raise HTTPException(
                status_code=404,
                detail=f"Matched playset not found: {target_slug}",
            )
        restored_ps = by_slug[target_slug]
        state._save_active_slug(restored_ps.slug)
        state.resolve_active()
    else:
        target_slug, target_name = build_campaign_playset_slug_and_name(
            meta.campaign_dir,
            meta.empire_name,
            playsets,
            lambda base: state._unique_slug(base),
            existing_binding=resolution.existing_campaign_playset_slug,
        )
        source_ps: Playset | None = None
        if resolution.match_kind == "recorded_order":
            source_ps = (
                by_slug.get(resolution.source_playset_slug)
                if resolution.source_playset_slug
                else None
            )
            items = _build_recorded_order_items(
                resolution.target_enabled_ids,
                source_ps,
                target_frozen_refs=resolution.target_frozen_refs,
            )
            triage_src_slug = source_ps.slug if source_ps is not None else None
        else:
            items = _build_sav_fallback_items(resolution.target_enabled_ids, active_playset)
            triage_src_slug = prev_active_slug

        freezable_enabled = [
            i
            for i in items
            if i.type == "mod"
            and i.enabled
            and i.registry_id
            and expected_store_key_for_registry_id(i.registry_id) is not None
        ]
        all_freezable_pinned = bool(freezable_enabled) and all(
            bool(i.frozen_ref) for i in freezable_enabled
        )
        if all_freezable_pinned:
            fin_at = source_ps.finalized_at if source_ps is not None else None
            fin_gv = source_ps.finalized_game_version if source_ps is not None else None
        else:
            fin_at = None
            fin_gv = None

        existing_ps = by_slug.get(target_slug)
        if existing_ps is not None and existing_ps.source == "campaign":
            prev_items = list(existing_ps.items)
            prev_updated_at = existing_ps.updated_at
            prev_finalized = existing_ps.finalized
            prev_finalized_at = existing_ps.finalized_at
            prev_finalized_gv = existing_ps.finalized_game_version
            prev_active_slug = state.active_slug
            existing_ps.items = items
            existing_ps.updated_at = _utc_now_iso()
            existing_ps.finalized = all_freezable_pinned
            existing_ps.finalized_at = fin_at
            existing_ps.finalized_game_version = fin_gv
            try:
                state.store.save_playset(existing_ps)
                state._save_active_slug(existing_ps.slug)
                restored_ps, link_moves, link_warnings = enforce_links_and_save(
                    state,
                    existing_ps,
                    label="Before enforcing load-after links",
                    resolve_if_active=False,
                )
                state.resolve_active()
            except Exception:
                existing_ps.items = prev_items
                existing_ps.updated_at = prev_updated_at
                existing_ps.finalized = prev_finalized
                existing_ps.finalized_at = prev_finalized_at
                existing_ps.finalized_game_version = prev_finalized_gv
                try:
                    state.store.save_playset(existing_ps, create_auto_snapshot=False)
                except OSError:
                    pass
                state._save_active_slug(prev_active_slug)
                raise
        else:
            new_ps = Playset(
                slug=target_slug,
                name=target_name,
                source="campaign",
                updated_at=_utc_now_iso(),
                items=items,
                finalized=all_freezable_pinned,
                finalized_at=fin_at,
                finalized_game_version=fin_gv,
            )
            state.store.save_playset(new_ps, create_auto_snapshot=False)
            if triage_src_slug is not None:
                try:
                    state.triage_store.copy_triage(triage_src_slug, new_ps.slug)
                except OSError as exc:
                    warnings.append(
                        f"Could not copy triage sidecar from '{triage_src_slug}': {exc}"
                    )
            try:
                state._save_active_slug(new_ps.slug)
                restored_ps, link_moves, link_warnings = enforce_links_and_save(
                    state,
                    new_ps,
                    label="Before enforcing load-after links",
                    resolve_if_active=False,
                )
                state.resolve_active()
            except Exception:
                try:
                    state.triage_store.delete_triage(new_ps.slug)
                except OSError:
                    pass
                try:
                    state.store.delete_playset(new_ps.slug)
                except OSError:
                    pass
                state._save_active_slug(prev_active_slug)
                raise

    enabled_mod_ids = _enabled_mod_ids(restored_ps)
    eff_descriptors, _ = state.effective_descriptors_for_playset(restored_ps)
    mod_names = _mod_names_map(
        state, enabled_mod_ids, resolution.recorded_mod_names, descriptors=eff_descriptors
    )
    try:
        fresh_records = state.campaign_store.load()
        existing_rec = fresh_records.campaigns.get(meta.campaign_dir)
        fresh_records.campaigns[meta.campaign_dir] = CampaignRecord(
            playset_slug=restored_ps.slug,
            campaign_playset_slug=(
                restored_ps.slug if restored_ps.source == "campaign" else None
            ),
            applied_at=existing_rec.applied_at if existing_rec is not None else 0.0,
            recorded_at=time.time(),
            enabled_mod_ids=enabled_mod_ids,
            mod_names=mod_names,
            frozen_refs=_enabled_mod_pins(restored_ps),
        )
        state.campaign_store.save(fresh_records)
    except CampaignRecordsSchemaError as exc:
        warnings.append(f"Skipped campaign record update due to schema mismatch: {exc}")
    except Exception as exc:
        warnings.append(f"Failed to update campaign record: {exc}")

    resp: dict[str, Any] = {
        "status": "restored",
        "match_kind": resolution.match_kind,
        "active_slug": restored_ps.slug,
        "active_playset_name": restored_ps.name,
        "enabled_count": len(enabled_mod_ids),
        "missing_mod_names": list(resolution.missing_mod_names),
        "ambiguous_mod_names": list(resolution.ambiguous_mod_names),
        "probably_renamed": [asdict(r) for r in resolution.probably_renamed],
        "link_moves": link_moves,
        "link_warnings": link_warnings,
        "warnings": warnings,
    }
    return restored_ps, resp


@router.get("/api/saves/campaigns", response_model=CampaignSavesListResponse)
def list_campaign_saves(
    limit: int = Query(default=8),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    user_dir = state.paths.user_dir
    if user_dir is None:
        return {"campaigns": [], "warnings": ["Stellaris user_dir is not configured."]}

    saves_root = user_dir / "save games"
    if not saves_root.is_dir():
        return {"campaigns": [], "warnings": []}

    records_data = state.campaign_store.load()
    warnings: list[str] = list(records_data.warnings)

    continue_title = read_continue_game_title(user_dir)
    metas, scan_warnings = scan_recent_campaigns(user_dir, limit=limit)
    warnings.extend(scan_warnings)

    playsets = state.store.list_playsets()
    active_playset = next(
        (ps for ps in playsets if ps.slug == state.active_slug),
        None,
    )
    compat_version = state._compat_version()
    frozen_root = resolve_frozen_root(state.data_root)[0]

    effective_cache: dict[str, tuple[dict[str, Any], list[str]]] = {}
    campaigns: list[dict[str, Any]] = []
    for meta in metas:
        res = resolve_campaign_match(
            meta,
            records_data,
            playsets,
            active_playset,
            state.descriptor_map,
            compat_version=compat_version,
            frozen_root=frozen_root,
            effective_cache=effective_cache,
        )
        campaigns.append(
            {
                "campaign_dir": meta.campaign_dir,
                "save_filename": meta.save_filename,
                "empire_name": meta.empire_name,
                "in_game_date": meta.in_game_date,
                "game_version": meta.game_version,
                "version_mismatch": is_version_mismatch(meta.game_version, compat_version),
                "ironman": meta.ironman,
                "mtime_epoch": meta.mtime_epoch,
                "is_continue_target": is_continue_target_match(continue_title, meta),
                "mod_count": len(meta.mod_names),
                "match_kind": res.match_kind,
                "matched_playset_slug": res.matched_playset_slug,
                "matched_playset_name": res.matched_playset_name,
                "target_playset_name": res.target_playset_name,
                "missing_mod_names": list(res.missing_mod_names),
                "ambiguous_mod_names": list(res.ambiguous_mod_names),
                "probably_renamed": [asdict(r) for r in res.probably_renamed],
                "diff_vs_current": asdict(res.diff_vs_current),
            }
        )

    return {"campaigns": campaigns, "warnings": warnings}


@router.post("/api/saves/restore", response_model=RestoreCampaignResponse)
def restore_campaign(
    req: SaveCampaignRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    if state.read_only:
        raise HTTPException(
            status_code=403,
            detail="Cannot restore campaign in read-only mode.",
        )

    user_dir = state.paths.user_dir
    if user_dir is None:
        raise HTTPException(status_code=400, detail="Stellaris user_dir is not configured.")

    meta = _resolve_save_meta_or_error(user_dir, req)

    with state._lock:
        _restored_ps, resp = _restore_campaign_locked(state, meta)
        return resp


@router.post("/api/saves/resume", response_model=ResumeCampaignResponse)
def resume_campaign(
    req: SaveCampaignRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    if state.read_only:
        raise HTTPException(
            status_code=403,
            detail="Cannot resume campaign in read-only mode.",
        )

    user_dir = state.paths.user_dir
    if user_dir is None:
        raise HTTPException(status_code=400, detail="Stellaris user_dir is not configured.")

    try:
        validate_save_path(user_dir, req.campaign_dir, req.save_filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    game_dir = state.paths.game_dir
    exe_name = "stellaris.exe" if sys.platform == "win32" else "stellaris"
    if game_dir is None:
        raise HTTPException(status_code=404, detail="Stellaris game_dir is not configured.")
    exe_path = game_dir / exe_name
    if not exe_path.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"Stellaris executable not found: {exe_path}",
        )

    meta = _resolve_save_meta_or_error(user_dir, req)

    if resolve_paradox_status_fn()().get("blocked_apply"):
        raise HTTPException(
            status_code=409,
            detail="Cannot resume campaign while Stellaris or Paradox Launcher is running.",
        )

    capture_last_run_error_baseline(state, already_checked_idle=True)

    last_applied: LastAppliedRecord | None = None
    try:
        last_applied = state.campaign_store.load().last_applied
    except Exception as exc:
        logger.warning("Failed to load campaign records before resume scan: %s", exc)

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
        if resolve_paradox_status_fn()().get("blocked_apply"):
            raise HTTPException(
                status_code=409,
                detail="Cannot resume campaign while Stellaris or Paradox Launcher is running.",
            )

        restored_ps: Playset | None = None
        resp: dict[str, Any] = {}
        applied = False
        apply_notes: list[str] = []
        continue_written = False
        cg_path = user_dir / "continue_game.json"
        prev_cg_bytes: bytes | None = None
        current_step = "restoring campaign playset"
        apply_result: dict[str, Any] = {}

        try:
            # Step 1: restore and activate campaign playset
            restored_ps, resp = _restore_campaign_locked(state, meta)

            # Step 2: apply playset to Paradox Launcher
            current_step = "applying playset to Paradox Launcher"
            launcher_id, matches = find_launcher_playset(
                restored_ps, user_dir, state.store.claimed_launcher_ids(restored_ps.slug)
            )
            frozen_descriptor_ids = materialize_frozen_descriptors_for_playset(
                restored_ps, user_dir, state.data_root
            )
            apply_result = apply_playset_to_paradox(
                restored_ps,
                user_dir,
                launcher_playset_id=launcher_id,
                frozen_descriptor_ids=frozen_descriptor_ids,
            )
            frozen_id_set = set(frozen_descriptor_ids.values())
            skipped_frozen = [
                mid
                for mid in apply_result.get("skipped_unregistered_mods", [])
                if mid in frozen_id_set
            ]
            save_skipped_frozen_items(state.data_root, skipped_frozen)
            remember_launcher_playset(state, restored_ps, apply_result)
            frozen_cleanup_warnings = remove_unused_frozen_descriptors(
                user_dir, frozen_descriptor_ids.values()
            )
            if matches:
                apply_notes.append(
                    "Created a separate launcher playset, because Codex does not know whether "
                    f'it created the existing one named "{restored_ps.name}".'
                )
            apply_notes.extend(apply_result.get("warnings", []))
            apply_notes.extend(frozen_cleanup_warnings)
            resp["warnings"].extend(apply_notes)
            applied = True

            # Step 3: re-check running status & write continue_game.json
            current_step = "checking Paradox Launcher status before writing continue_game.json"
            if resolve_paradox_status_fn()().get("blocked_apply"):
                raise HTTPException(
                    status_code=409,
                    detail=_format_partial_state_detail(
                        playset_name=restored_ps.name,
                        step="writing continue_game.json",
                        applied=True,
                        continue_written=False,
                        launched=False,
                        error="Stellaris or Paradox Launcher started running",
                        notes=apply_notes,
                    ),
                )

            current_step = "writing continue_game.json"
            if cg_path.is_file():
                prev_cg_bytes = cg_path.read_bytes()
            write_continue_game(user_dir, meta)
            continue_written = True

            # Step 4: launch Stellaris with --continuelastsave
            current_step = "launching Stellaris"
            try:
                with system_dll_search():
                    subprocess.Popen(
                        [str(exe_path), "--continuelastsave"],
                        cwd=str(game_dir),
                    )
            except Exception as exc:
                _restore_continue_game_bytes(cg_path, prev_cg_bytes)
                continue_written = False
                raise HTTPException(
                    status_code=500,
                    detail=_format_partial_state_detail(
                        playset_name=restored_ps.name,
                        step="launching Stellaris",
                        applied=True,
                        continue_written=False,
                        launched=False,
                        error=exc,
                        notes=apply_notes,
                    ),
                ) from exc
        except HTTPException:
            raise
        except ParadoxRunningError as exc:
            raise HTTPException(
                status_code=409,
                detail=_format_partial_state_detail(
                    playset_name=restored_ps.name if restored_ps is not None else None,
                    step=current_step,
                    applied=applied,
                    continue_written=continue_written,
                    launched=False,
                    error=exc,
                    notes=apply_notes,
                ),
            ) from exc
        except SchemaMismatchError as exc:
            raise HTTPException(
                status_code=422,
                detail=_format_partial_state_detail(
                    playset_name=restored_ps.name if restored_ps is not None else None,
                    step=current_step,
                    applied=applied,
                    continue_written=continue_written,
                    launched=False,
                    error=exc,
                    notes=apply_notes,
                ),
            ) from exc
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=404,
                detail=_format_partial_state_detail(
                    playset_name=restored_ps.name if restored_ps is not None else None,
                    step=current_step,
                    applied=applied,
                    continue_written=continue_written,
                    launched=False,
                    error=exc,
                    notes=apply_notes,
                ),
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail=_format_partial_state_detail(
                    playset_name=restored_ps.name if restored_ps is not None else None,
                    step=current_step,
                    applied=applied,
                    continue_written=continue_written,
                    launched=False,
                    error=exc,
                    notes=apply_notes,
                ),
            ) from exc

        # Step 5: best-effort campaign records update after successful launch
        try:
            records_data = state.campaign_store.load()
            apply_auto_link_candidates(records_data, candidates, existing_dirs)
            now_ts = time.time()
            enabled_mod_ids = _enabled_mod_ids(restored_ps)
            eff_descriptors, _ = state.effective_descriptors_for_playset(restored_ps)
            mod_names = _mod_names_map(
                state, enabled_mod_ids, descriptors=eff_descriptors
            )
            restored_pins = _enabled_mod_pins(restored_ps)
            records_data.last_applied = LastAppliedRecord(
                playset_slug=restored_ps.slug,
                applied_at=now_ts,
                enabled_mod_ids=enabled_mod_ids,
                mod_names=mod_names,
                frozen_refs=restored_pins,
            )
            records_data.campaigns[meta.campaign_dir] = CampaignRecord(
                playset_slug=restored_ps.slug,
                campaign_playset_slug=(
                    restored_ps.slug if restored_ps.source == "campaign" else None
                ),
                applied_at=now_ts,
                recorded_at=now_ts,
                enabled_mod_ids=enabled_mod_ids,
                mod_names=mod_names,
                frozen_refs=restored_pins,
            )
            state.campaign_store.save(records_data)
        except CampaignRecordsSchemaError as exc:
            msg = f"Skipping campaign record update due to schema mismatch: {exc}"
            logger.warning(msg)
            resp["warnings"].append(msg)
        except Exception as exc:
            msg = f"Failed to update campaign records after resume: {exc}"
            logger.warning(msg)
            resp["warnings"].append(msg)

        return {
            **resp,
            "launched": True,
            "skipped_unregistered_mods": list(
                apply_result.get("skipped_unregistered_mods", [])
            ),
        }


def _to_available_save(meta: SaveMeta, *, linked: bool) -> SaveContentAvailableSave:
    return SaveContentAvailableSave(
        campaign_dir=meta.campaign_dir,
        save_filename=meta.save_filename,
        empire_name=meta.empire_name,
        in_game_date=meta.in_game_date,
        game_version=meta.game_version,
        mtime_epoch=meta.mtime_epoch,
        linked_to_playset=linked,
    )


def _serialize_save_categories(
    categories: tuple[SaveContentCategory, ...],
) -> list[SaveContentCategoryGroup]:
    return [
        SaveContentCategoryGroup(
            category=cat.category,
            label=cat.label,
            matches=[
                SaveContentMatchItem(
                    id=m.id,
                    also_defined_by=list(m.also_defined_by),
                    also_in_patches=list(m.also_in_patches),
                )
                for m in cat.matches
            ],
        )
        for cat in categories
    ]


@router.get("/api/saves/content-usage", response_model=SaveContentUsageResponse)
def get_save_content_usage(
    campaign_dir: str | None = Query(default=None),
    save_filename: str | None = Query(default=None),
    registry_id: str | None = Query(default=None),
    state: CodexState = Depends(get_codex_state),
) -> SaveContentUsageResponse:
    if (campaign_dir is None) != (save_filename is None):
        raise HTTPException(
            status_code=400,
            detail="campaign_dir and save_filename must both be provided together.",
        )

    with state._lock:
        user_dir = state.paths.user_dir
        game_dir = state.paths.game_dir
        active_playset = state.get_active_playset()
        playsets = state.store.list_playsets()
        world_index = state.world_index
        descriptors = dict(state.descriptor_map)
        compat_version = state._compat_version()
        frozen_root = resolve_frozen_root(state.data_root)[0]
        records_data = state.campaign_store.load()
        save_token_cache = state.save_token_cache

    if user_dir is None:
        return SaveContentUsageResponse(
            available_saves=[],
            selected_save=None,
            selection_reason="none",
            cache_hit=False,
            token_count=0,
            scan_ms=0,
            caveat=SAVE_CONTENT_CAVEAT,
            mods=[],
            warnings=[*records_data.warnings, "Stellaris user_dir is not configured."],
        )

    warnings = list(records_data.warnings)
    metas, scan_warnings = scan_recent_campaigns(user_dir, limit=25)
    warnings.extend(scan_warnings)

    default_meta, default_reason, linked_map = select_default_save(
        metas,
        records_data,
        playsets,
        active_playset,
        descriptors,
        compat_version=compat_version,
        frozen_root=frozen_root,
    )
    available_saves = [
        _to_available_save(
            m,
            linked=linked_map.get((m.campaign_dir, m.save_filename), False),
        )
        for m in metas
    ]

    if campaign_dir is not None and save_filename is not None:
        try:
            sav_path = validate_save_path(user_dir, campaign_dir, save_filename)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if not sav_path.is_file():
            raise HTTPException(
                status_code=404,
                detail=f"Save file not found: {campaign_dir}/{save_filename}",
            )

        selected_meta, meta_err = read_save_meta(sav_path, campaign_dir, save_filename)
        if selected_meta is None:
            if not sav_path.is_file():
                raise HTTPException(
                    status_code=404,
                    detail=meta_err or f"Save file not found: {campaign_dir}/{save_filename}",
                )
            raise HTTPException(
                status_code=422,
                detail=meta_err or f"Could not read save metadata: {campaign_dir}/{save_filename}",
            )
        selection_reason: str = "explicit"
        selected_linked = linked_map.get((campaign_dir, save_filename), False)
    else:
        selected_meta = default_meta
        selection_reason = default_reason
        if selected_meta is None:
            return SaveContentUsageResponse(
                available_saves=available_saves,
                selected_save=None,
                selection_reason="none",
                cache_hit=False,
                token_count=0,
                scan_ms=0,
                caveat=SAVE_CONTENT_CAVEAT,
                mods=[],
                warnings=warnings,
            )
        sav_path = user_dir / "save games" / selected_meta.campaign_dir / selected_meta.save_filename
        selected_linked = linked_map.get(
            (selected_meta.campaign_dir, selected_meta.save_filename), False
        )

    try:
        tokens, cache_hit, scan_ms = save_token_cache.get_or_scan(sav_path)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail=f"Save file not found: {selected_meta.campaign_dir}/{selected_meta.save_filename}",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    dlc_ids, dlc_warnings = state.get_dlc_vanilla_ids_for(game_dir)
    warnings.extend(dlc_warnings)

    if active_playset is not None and frozen_root is not None:
        eff_descriptors, _ = resolve_descriptors_for_playset(
            active_playset,
            descriptors,
            frozen_root,
            compat_version=compat_version,
        )
    else:
        eff_descriptors = descriptors

    enabled_mod_ids = _enabled_mod_ids(active_playset) if active_playset is not None else []
    enabled_mod_names = [
        eff_descriptors[rid].name
        for rid in enabled_mod_ids
        if rid in eff_descriptors and eff_descriptors[rid].name
    ]
    disabled_save_mods = find_disabled_save_mods(selected_meta.mod_names, enabled_mod_names)
    if disabled_save_mods:
        warnings.append(
            f"{len(disabled_save_mods)} mod(s) listed in this save are not enabled in the active playset "
            "and were not checked."
        )

    effective_registry_id = registry_id.strip() if registry_id and registry_id.strip() else None
    usage = compute_playset_save_usage(
        world_index,
        eff_descriptors,
        tokens,
        dlc_vanilla_ids=dlc_ids,
        compat_version=compat_version,
        registry_id_filter=effective_registry_id,
    )
    if effective_registry_id is not None and not usage:
        warnings.append(
            f"Requested mod '{effective_registry_id}' is not enabled in the active playset or is not a non-patch mod."
        )

    mods_payload = [
        SaveContentModResult(
            registry_id=u.registry_id,
            name=u.name,
            primary_match_count=u.primary_match_count,
            shared_match_count=u.shared_match_count,
            ship_design_match_count=u.ship_design_match_count,
            primary_categories=_serialize_save_categories(u.primary_categories),
            shared_categories=_serialize_save_categories(u.shared_categories),
            ship_design_categories=_serialize_save_categories(u.ship_design_categories),
            checked_id_count=u.checked_id_count,
            unchecked_id_count=u.unchecked_id_count,
        )
        for u in usage
    ]

    return SaveContentUsageResponse(
        available_saves=available_saves,
        selected_save=_to_available_save(selected_meta, linked=selected_linked),
        selection_reason=selection_reason,  # type: ignore[arg-type]
        cache_hit=cache_hit,
        token_count=len(tokens),
        scan_ms=scan_ms,
        caveat=SAVE_CONTENT_CAVEAT,
        mods=mods_payload,
        warnings=warnings,
    )
