"""Baseline validation, candidate mod scoring, and what-if simulation endpoints."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from stellaris_codex.api.deps import get_codex_state
from stellaris_codex.api.schemas import WhatIfRequestPayload
from stellaris_codex.api.state import CodexState
from stellaris_codex.index.cache import LayerManifest, build_or_load_layer_manifest
from stellaris_codex.validate.baseline import audit_baseline
from stellaris_codex.validate.candidates import (
    _get_candidate_descriptors,
    build_active_lookup_maps,
    score_candidates_from_manifests,
)
from stellaris_codex.validate.script_impact import analyze_script_impact
from stellaris_codex.validate.whatif import (
    WhatIfAddMod,
    WhatIfReorder,
    WhatIfRequest,
    simulate_whatif,
)

router = APIRouter()


@router.get("/api/validate/baseline")
def validate_baseline(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    with state._lock:
        ps = state.get_active_playset()
        steam_items = state.steam_client._load_cache().get("items", {})
        report, updated_cache = audit_baseline(
            playset=ps,
            world_index=state.world_index,
            descriptors=state.descriptor_map,
            steam_items=steam_items,
            game_version=state.effective_game_version(),
            user_dir=state.paths.user_dir,
            patch_workspace=state.workspace,
            include_error_log=True,
            error_log_cache=state.error_log_cache,
        )
        state.error_log_cache = updated_cache
        return asdict(report)


@router.get("/api/validate/candidates")
def validate_candidates_cached(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    with state._lock:
        if state.candidates_report is not None:
            return asdict(state.candidates_report)
        ps = state.get_active_playset()
        candidates, _, _ = _get_candidate_descriptors(ps, state.descriptor_map)
        return {
            "scanned": False,
            "total_candidates": len(candidates),
            "scanned_count": 0,
            "tier_counts": {"Blocked": 0, "Conflict": 0, "Caution": 0, "Clean": 0},
            "items": [],
        }


@router.post("/api/validate/candidates/scan")
def validate_candidates_scan(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    with state._lock:
        scan_epoch = state._candidates_epoch
        active_ps = state.get_active_playset()
        descriptors = dict(state.descriptor_map)
        steam_items = state.steam_client._load_cache().get("items", {})
        game_version = state.effective_game_version()
        compat_version = state._compat_version()
        acf_installed_times = dict(state.acf_installed_times)
        acf_latest_times = dict(state.acf_latest_times)
        cache_dir = state.cache_dir
        user_dir = state.paths.user_dir
        lookup_maps = build_active_lookup_maps(state.world_index, compat_version=compat_version)
        candidates, _, _ = _get_candidate_descriptors(active_ps, descriptors)

    # Build/load disabled mod manifests outside state._lock so other routes never block.
    candidate_manifests: dict[str, LayerManifest] = {}
    for desc in candidates:
        if desc.archive is not None:
            if not desc.archive.is_file():
                continue
        elif desc.path is not None:
            if not desc.path.is_dir():
                continue
        else:
            continue
        manifest, _ = build_or_load_layer_manifest(
            cache_dir,
            layer_key=desc.registry_id,
            root_path=desc.path,
            archive_path=desc.archive,
        )
        candidate_manifests[desc.registry_id] = manifest

    with state._lock:
        report = score_candidates_from_manifests(
            playset=active_ps,
            lookup_maps=lookup_maps,
            descriptors=descriptors,
            manifests=candidate_manifests,
            steam_items=steam_items,
            game_version=game_version,
            user_dir=user_dir,
            acf_installed_times=acf_installed_times,
            acf_latest_times=acf_latest_times,
        )
        if state._candidates_epoch == scan_epoch:
            state.candidates_report = report
        return asdict(report)


@router.post("/api/validate/whatif")
def validate_whatif(
    req: WhatIfRequestPayload,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        active_ps = state.get_active_playset()
        world_index = state.world_index
        descriptors = dict(state.descriptor_map)
        cache_dir = state.cache_dir
        steam_items = state.steam_client._load_cache().get("items", {})
        game_version = state.effective_game_version()
        user_dir = state.paths.user_dir
        workspace = state.workspace

    whatif_req = WhatIfRequest(
        add_mods=[
            WhatIfAddMod(
                registry_id=item.registry_id,
                placement=item.placement,
                target_index=item.target_index,
            )
            for item in req.add_mods
        ],
        disable_mods=list(req.disable_mods),
        reorder_moves=[
            WhatIfReorder(registry_id=item.registry_id, target_index=item.target_index)
            for item in req.reorder_moves
        ],
    )

    extra_manifests: dict[str, LayerManifest] = {}
    for add in whatif_req.add_mods:
        desc = descriptors.get(add.registry_id)
        if desc is None:
            raise HTTPException(status_code=400, detail=f"Unknown mod descriptor: {add.registry_id}")
        if desc.archive is not None and desc.archive.is_file():
            manifest, _ = build_or_load_layer_manifest(
                cache_dir,
                layer_key=desc.registry_id,
                root_path=desc.path,
                archive_path=desc.archive,
            )
            extra_manifests[desc.registry_id] = manifest
        elif desc.path is not None and desc.path.is_dir():
            manifest, _ = build_or_load_layer_manifest(
                cache_dir,
                layer_key=desc.registry_id,
                root_path=desc.path,
                archive_path=None,
            )
            extra_manifests[desc.registry_id] = manifest

    try:
        report = simulate_whatif(
            playset=active_ps,
            baseline_world_index=world_index,
            descriptors=descriptors,
            request=whatif_req,
            cache_dir=cache_dir,
            steam_items=steam_items,
            game_version=game_version,
            user_dir=user_dir,
            patch_workspace=workspace,
            manifests=extra_manifests,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return asdict(report)


@router.get("/api/validate/script-impact")
def validate_script_impact_cached(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    with state._lock:
        if state.script_impact_report is not None:
            return asdict(state.script_impact_report)
        playset_slug = state.active_slug
    return {
        "scanned": False,
        "playset_slug": playset_slug,
        "generated_at": "",
        "elapsed_ms": 0,
        "affected_mod_count": 0,
        "scanned_file_count": 0,
        "truncated": False,
        "total_findings": 0,
        "summary": {
            "total": 0,
            "errors": 0,
            "warnings": 0,
            "infos": 0,
            "missing_reference": 0,
            "broken_reference": 0,
            "dropped_producer": 0,
            "overridden_dependency": 0,
        },
        "override_groups": [],
        "findings": [],
    }


@router.post("/api/validate/script-impact/scan")
def validate_script_impact_scan(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    with state._lock:
        scan_epoch = state._script_impact_epoch
        world_index = state.world_index
        playset_slug = state.active_slug

    report = analyze_script_impact(world_index, playset_slug=playset_slug)

    with state._lock:
        if state._script_impact_epoch == scan_epoch:
            state.script_impact_report = report
        return asdict(report)
