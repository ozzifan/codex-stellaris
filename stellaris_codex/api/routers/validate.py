"""Baseline validation, triage ignore/unignore, candidate mod scoring, and what-if simulation endpoints."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse

from stellaris_codex.api.deps import get_codex_state, resolve_paradox_status_fn
from stellaris_codex.api.error_log_capture import (
    _enabled_mod_ids,
    _stat_file_sig,
    build_error_log_report,
    build_slot_from_log_file,
    resolve_active_baseline,
    warm_error_log_cache,
)
from stellaris_codex.api.schemas import (
    ErrorLogReportResponse,
    PinErrorLogRequest,
    ValidateIgnoreRequest,
    WhatIfRequestPayload,
)
from stellaris_codex.api.state import CodexState
from stellaris_codex.env import read_game_version
from stellaris_codex.index.cache import LayerManifest, build_or_load_layer_manifest
from stellaris_codex.validate.baseline import audit_baseline, overlay_baseline_triage
from stellaris_codex.validate.candidates import (
    _get_candidate_descriptors,
    build_active_lookup_maps,
    score_candidates_from_manifests,
)
from stellaris_codex.validate.error_log import (
    ErrorBaselineSchemaError,
    compute_staleness_warnings,
)
from stellaris_codex.validate.script_check import (
    analyze_playset_script_docs,
    make_unscanned_report,
)
from stellaris_codex.validate.script_docs import load_script_docs
from stellaris_codex.validate.script_impact import (
    analyze_script_impact,
    overlay_script_impact_triage,
    script_impact_evidence_hash,
    unscanned_script_impact_report,
)
from stellaris_codex.validate.whatif import (
    WhatIfAddMod,
    WhatIfReorder,
    WhatIfRequest,
    simulate_whatif,
)

router = APIRouter()


def _audit_baseline_locked(state: CodexState, playset: Any) -> Any:
    steam_items = state.steam_client.cached_items()
    acyclic_links, _ = state.load_acyclic_links_safe()
    baseline_slot, baseline_source = resolve_active_baseline(
        state.error_baseline_store, playset, state.paths.user_dir
    )
    effective_descriptors, _ = state.effective_descriptors_for_playset(playset)
    fork_upstream_map = state.active_fork_upstream_map_for_playset(playset)
    report, updated_cache = audit_baseline(
        playset=playset,
        world_index=state.world_index,
        descriptors=effective_descriptors,
        steam_items=steam_items,
        game_version=state.effective_game_version(),
        user_dir=state.paths.user_dir,
        patch_workspace=state.workspace,
        include_error_log=True,
        error_log_cache=state.error_log_cache,
        index_ready=state.has_ready_index(),
        acyclic_links=acyclic_links,
        error_baseline=baseline_slot,
        error_baseline_source=baseline_source,
        game_dir=state.paths.game_dir,
        fork_upstream_map=fork_upstream_map,
    )
    state.error_log_cache = updated_cache
    return report


def _live_ignored_count_locked(
    state: CodexState,
    playset: Any,
    source: str,
    *,
    baseline_report: Any | None = None,
) -> int:
    ignored_map = state.triage_store.ignored_findings_map(playset.slug, source=source)
    if source == "baseline":
        report = (
            baseline_report
            if baseline_report is not None
            else _audit_baseline_locked(state, playset)
        )
        return int(overlay_baseline_triage(report, ignored_map, include_ignored=False)["ignored_count"])
    if state.script_impact_report is None or not state.script_impact_report.scanned:
        return 0
    return int(
        overlay_script_impact_triage(
            state.script_impact_report,
            ignored_map,
            include_ignored=False,
        )["ignored_count"]
    )


@router.get("/api/validate/baseline")
def validate_baseline(
    include_ignored: bool = Query(default=False),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    warm_error_log_cache(state)
    with state._lock:
        ps = state.get_active_playset()
        report = _audit_baseline_locked(state, ps)
        ignored_map = (
            state.triage_store.ignored_findings_map(ps.slug, source="baseline")
            if ps is not None
            else {}
        )
        return overlay_baseline_triage(
            report,
            ignored_map,
            include_ignored=include_ignored,
        )


@router.get("/api/validate/error-log", response_model=ErrorLogReportResponse)
def validate_error_log(
    compare: Literal["auto", "last_run", "pinned", "all"] = Query(default="auto"),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    return build_error_log_report(state, compare=compare)


@router.post("/api/validate/error-log/pin", response_model=ErrorLogReportResponse)
def pin_error_log_baseline(
    req: PinErrorLogRequest | None = None,
    state: CodexState = Depends(get_codex_state),
) -> Any:
    force = bool(req.force) if req is not None else False

    # Phase 1: brief snapshot under state._lock.
    with state._lock:
        if state.read_only:
            raise HTTPException(
                status_code=403,
                detail="Cannot pin error.log baseline in read-only mode.",
            )
        ps = state.get_active_playset()
        if ps is None:
            raise HTTPException(status_code=404, detail="No active playset selected.")
        user_dir = state.paths.user_dir
        if user_dir is None:
            raise HTTPException(status_code=404, detail="Stellaris user_dir is not configured.")
        slug = ps.slug
        enabled_ids = _enabled_mod_ids(ps)
        descriptors, _ = state.effective_descriptors_for_playset(ps)
        game_dir = state.paths.game_dir
        error_log_cache = state.error_log_cache
        effective_gv = state.effective_game_version()
        fallback_gv = (
            (effective_gv.raw_version or effective_gv.version or None)
            if effective_gv is not None
            else None
        )
        error_baseline_store = state.error_baseline_store

    # Phase 2: validate & parse outside state._lock.
    if resolve_paradox_status_fn()().get("blocked_apply"):
        raise HTTPException(
            status_code=409,
            detail="Cannot pin error.log baseline while Stellaris or Paradox Launcher is running.",
        )

    error_log_path = user_dir / "logs" / "error.log"
    err_sig = _stat_file_sig(error_log_path)
    if err_sig is None:
        raise HTTPException(status_code=404, detail="error.log not found.")
    dlc_load_path = user_dir / "dlc_load.json"
    dlc_sig = _stat_file_sig(dlc_load_path)

    stale_warnings = [
        w
        for w in compute_staleness_warnings(user_dir, err_sig[2], ps, descriptors, None, ())
        if w.code in {"dlc_load_newer", "load_order_mismatch"}
    ]
    if stale_warnings and not force:
        return JSONResponse(
            status_code=409,
            content={
                "detail": {
                    "code": "stale_error_log",
                    "reason": " ".join(w.message for w in stale_warnings),
                    "warning_codes": [w.code for w in stale_warnings],
                }
            },
        )

    slot, new_cache = build_slot_from_log_file(
        error_log_path,
        error_log_cache=error_log_cache,
        descriptors=descriptors,
        game_dir=game_dir,
        user_dir=user_dir,
        enabled_mod_ids=enabled_ids,
        fallback_game_version=fallback_gv,
    )

    # Phase 3: brief commit under state._lock with TOCTOU re-checks.
    with state._lock:
        if state.read_only:
            raise HTTPException(
                status_code=403,
                detail="Cannot pin error.log baseline in read-only mode.",
            )
        if resolve_paradox_status_fn()().get("blocked_apply"):
            raise HTTPException(
                status_code=409,
                detail="Cannot pin error.log baseline while Stellaris or Paradox Launcher is running.",
            )
        current_ps = state.get_active_playset()
        if (
            current_ps is None
            or current_ps.slug != slug
            or _enabled_mod_ids(current_ps) != enabled_ids
        ):
            raise HTTPException(
                status_code=409,
                detail="Active playset changed while pinning error.log baseline. Please retry.",
            )
        err_sig_after = _stat_file_sig(error_log_path)
        dlc_sig_after = _stat_file_sig(dlc_load_path)
        if err_sig_after != err_sig or dlc_sig_after != dlc_sig:
            raise HTTPException(
                status_code=409,
                detail="error.log or dlc_load.json changed while pinning. Please retry.",
            )
        state.error_log_cache = new_cache
        try:
            error_baseline_store.save_pinned(slug, slot)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ErrorBaselineSchemaError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    return build_error_log_report(state, compare="pinned")


@router.delete("/api/validate/error-log/pin", response_model=ErrorLogReportResponse)
def clear_error_log_pin(
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        if state.read_only:
            raise HTTPException(
                status_code=403,
                detail="Cannot clear pinned error.log baseline in read-only mode.",
            )
        ps = state.get_active_playset()
        if ps is None:
            raise HTTPException(status_code=404, detail="No active playset selected.")
        try:
            state.error_baseline_store.clear_pinned(ps.slug)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ErrorBaselineSchemaError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
    return build_error_log_report(state, compare="auto")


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
        steam_items = state.steam_client.cached_items()
        game_version = state.effective_game_version()
        compat_version = state._compat_version()
        acf_installed_times = dict(state.acf_installed_times)
        acf_latest_times = dict(state.acf_latest_times)
        cache_dir = state.cache_dir
        user_dir = state.paths.user_dir
        write_cache = not state.read_only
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
            write_cache=write_cache,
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
            fork_upstream_map=state.active_fork_upstream_map_for_playset(active_ps),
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
        descriptors, _ = state.effective_descriptors_for_playset(active_ps)
        cache_dir = state.cache_dir
        steam_items = state.steam_client.cached_items()
        game_version = state.effective_game_version()
        user_dir = state.paths.user_dir
        workspace = state.workspace
        write_cache = not state.read_only
        acyclic_links, _ = state.load_acyclic_links_safe()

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
                write_cache=write_cache,
            )
            extra_manifests[desc.registry_id] = manifest
        elif desc.path is not None and desc.path.is_dir():
            manifest, _ = build_or_load_layer_manifest(
                cache_dir,
                layer_key=desc.registry_id,
                root_path=desc.path,
                archive_path=None,
                write_cache=write_cache,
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
            acyclic_links=acyclic_links,
            digest_cache=state._digest_cache,
            write_cache=write_cache,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return asdict(report)


@router.get("/api/validate/script-impact")
def validate_script_impact_cached(
    include_ignored: bool = Query(default=False),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        playset_slug = state.active_slug
        if state.script_impact_report is not None:
            slug_for_triage = state.script_impact_report.playset_slug or playset_slug
            ignored_map = (
                state.triage_store.ignored_findings_map(slug_for_triage, source="script_impact")
                if slug_for_triage
                else {}
            )
            return overlay_script_impact_triage(
                state.script_impact_report,
                ignored_map,
                include_ignored=include_ignored,
            )
    return overlay_script_impact_triage(unscanned_script_impact_report(playset_slug), {})


@router.post("/api/validate/script-impact/scan")
def validate_script_impact_scan(
    include_ignored: bool = Query(default=False),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        scan_epoch = state._script_impact_epoch
        world_index = state.world_index
        playset_slug = state.active_slug

    report = analyze_script_impact(world_index, playset_slug=playset_slug)

    with state._lock:
        if state._script_impact_epoch == scan_epoch:
            state.script_impact_report = report
        slug_for_triage = report.playset_slug or state.active_slug
        ignored_map = (
            state.triage_store.ignored_findings_map(slug_for_triage, source="script_impact")
            if slug_for_triage
            else {}
        )
        return overlay_script_impact_triage(
            report,
            ignored_map,
            include_ignored=include_ignored,
        )


def _display_version_str(state: CodexState) -> str | None:
    eff = state.effective_game_version()
    if eff is None:
        return None
    return eff.raw_version or eff.version or None


@router.get("/api/validate/script-docs")
def validate_script_docs_cached(
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        cached = state.script_doc_report
        playset_slug = state.active_slug
        game_dir = state.paths.game_dir
        user_dir = state.paths.user_dir
        display_version = _display_version_str(state)
        gv = state.paths.game_version
        fallback_installed = (gv.raw_version or gv.version or None) if gv is not None else None

    vanilla_ok = game_dir is not None and game_dir.is_dir()
    live_docs = load_script_docs(user_dir=user_dir, game_dir=game_dir)
    docs_ok = live_docs is not None
    docs_stale = bool(live_docs.is_stale) if live_docs is not None else False
    docs_source = live_docs.source_label if live_docs is not None else None
    live_ver = read_game_version(game_dir) if vanilla_ok and game_dir is not None else None
    installed_version = (
        (live_ver.raw_version or live_ver.version or None)
        if live_ver is not None
        else fallback_installed
    )

    if cached is not None:
        payload = asdict(cached)
        payload["docs_available"] = docs_ok
        payload["docs_stale"] = docs_stale
        payload["docs_source"] = docs_source
        payload["vanilla_available"] = vanilla_ok
        payload["installed_game_version"] = installed_version
        return payload

    return asdict(
        make_unscanned_report(
            docs_available=docs_ok,
            docs_stale=docs_stale,
            vanilla_available=vanilla_ok,
            docs_source=docs_source,
            playset_slug=playset_slug,
            game_version=display_version,
            installed_game_version=installed_version,
        )
    )


@router.post("/api/validate/script-docs/scan")
def validate_script_docs_scan(
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        scan_epoch = state._script_doc_epoch
        world_index = state.world_index
        playset_slug = state.active_slug
        game_dir = state.paths.game_dir
        user_dir = state.paths.user_dir
        cache_dir = state.cache_dir
        read_only = state.read_only
        display_version = _display_version_str(state)

    report = analyze_playset_script_docs(
        world_index,
        playset_slug=playset_slug,
        game_dir=game_dir,
        user_dir=user_dir,
        cache_dir=cache_dir,
        read_only=read_only,
        display_game_version=display_version,
        installed_game_version=None,
    )

    with state._lock:
        if state._script_doc_epoch == scan_epoch:
            state.script_doc_report = report if report.scanned else None

    return asdict(report)


@router.post("/api/validate/ignore")
def validate_ignore_findings(
    req: ValidateIgnoreRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    if req.source == "baseline":
        warm_error_log_cache(state)
    with state._lock:
        ps = state.get_active_playset()
        if ps is None:
            raise HTTPException(status_code=400, detail="No active playset selected.")

        prefix = f"{req.source}:"
        norm_ids = [
            raw[len(prefix) :] if raw.startswith(prefix) else raw
            for fid in req.finding_ids
            if (raw := fid.strip())
        ]
        if not norm_ids:
            raise HTTPException(status_code=400, detail="finding_ids must not be empty.")

        entries: dict[str, dict[str, Any]] = {}
        baseline_report: Any | None = None
        if req.source == "baseline":
            baseline_report = _audit_baseline_locked(state, ps)
            by_id = {f.finding_id: f for f in baseline_report.findings}
            for fid in norm_ids:
                if fid not in by_id:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Baseline finding not found: {fid}",
                    )
            for fid in norm_ids:
                f = by_id[fid]
                entries[f"baseline:{fid}"] = {
                    "source": "baseline",
                    "finding_id": fid,
                    "evidence_hash": f.evidence_hash,
                    "code": f.code,
                    "title": f.title,
                }
        else:
            if state.script_impact_report is None or not state.script_impact_report.scanned:
                raise HTTPException(
                    status_code=409,
                    detail="Run a Script Impact scan before ignoring findings.",
                )
            source_list = (
                state.script_impact_report.all_findings
                or state.script_impact_report.findings
            )
            by_si_id = {f.finding_id: f for f in source_list}
            for fid in norm_ids:
                if fid not in by_si_id:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Script Impact finding not found: {fid}",
                    )
            for fid in norm_ids:
                sf = by_si_id[fid]
                entries[f"script_impact:{fid}"] = {
                    "source": "script_impact",
                    "finding_id": fid,
                    "evidence_hash": script_impact_evidence_hash(sf),
                    "code": sf.kind,
                    "title": sf.title,
                }

        try:
            changed, _ = state.triage_store.ignore_findings(
                ps.slug,
                entries,
                source=req.source,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        ignored_count = _live_ignored_count_locked(
            state,
            ps,
            req.source,
            baseline_report=baseline_report,
        )
        return {
            "playset_slug": ps.slug,
            "source": req.source,
            "changed": changed,
            "ignored_count": ignored_count,
        }


@router.post("/api/validate/unignore")
def validate_unignore_findings(
    req: ValidateIgnoreRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    if req.source == "baseline":
        warm_error_log_cache(state)
    with state._lock:
        ps = state.get_active_playset()
        if ps is None:
            raise HTTPException(status_code=400, detail="No active playset selected.")

        cleaned = [raw for fid in req.finding_ids if (raw := fid.strip())]
        if not cleaned:
            raise HTTPException(status_code=400, detail="finding_ids must not be empty.")

        prefix = f"{req.source}:"
        keys = [fid if fid.startswith(prefix) else f"{prefix}{fid}" for fid in cleaned]

        try:
            removed, _ = state.triage_store.unignore_findings(
                ps.slug,
                keys,
                source=req.source,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        ignored_count = _live_ignored_count_locked(state, ps, req.source)
        return {
            "playset_slug": ps.slug,
            "source": req.source,
            "changed": removed,
            "ignored_count": ignored_count,
        }
