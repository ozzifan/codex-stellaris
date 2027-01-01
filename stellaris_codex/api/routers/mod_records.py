"""Mod records and always-load-after link endpoints."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from stellaris_codex.api.deps import _utc_now_iso, get_codex_state
from stellaris_codex.api.schemas import (
    CreateModLinkRequest,
    DismissSuggestionRequest,
    MarkModLinkCheckedRequest,
    UpdateModNotesRequest,
)
from stellaris_codex.api.state import CodexState
from stellaris_codex.mod_fork import read_fresh_acf_timestamps
from stellaris_codex.model.types import Playset
from stellaris_codex.playsets.mod_records import (
    MAX_NOTES_LENGTH,
    MAX_QUOTE_LENGTH,
    LinkCycleError,
    LoadedModRecords,
    ModRecordsSchemaError,
    ModRecordsUnavailableError,
    calculate_link_enforcement,
)
from stellaris_codex.playsets.steam_suggestions import extract_steam_suggestions
from stellaris_codex.playsets.triage import _resolve_layer_registry_id, build_layer_reg_map

router = APIRouter()


def _mod_display_name(state: CodexState, registry_id: str) -> str:
    desc = state.descriptor_map.get(registry_id)
    return desc.name if desc is not None else registry_id


def _format_cycle_detail(state: CodexState, exc: LinkCycleError) -> str:
    names = [_mod_display_name(state, mid) for mid in exc.cycle_ids]
    return f"Adding this link would create a cycle: {' -> '.join(names)}"


def _current_steam_updated(
    state: CodexState,
    registry_id: str,
    steam_items: Mapping[str, Any],
) -> int | None:
    desc = state.descriptor_map.get(registry_id)
    if desc is None or not desc.remote_file_id:
        return None
    wid = str(desc.remote_file_id)
    item = steam_items.get(wid)
    if isinstance(item, Mapping):
        raw_ts = item.get("time_updated")
        if raw_ts is not None:
            try:
                return int(raw_ts)
            except (TypeError, ValueError):
                pass
    acf_latest = state.acf_latest_times.get(wid)
    if acf_latest is not None:
        return int(acf_latest)
    acf_installed = state.acf_installed_times.get(wid)
    if acf_installed is not None:
        return int(acf_installed)
    return None


def _max_upstream_timestamp(
    workshop_id: str | None,
    steam_items: Mapping[str, Any],
    acf_latest: Mapping[str, int],
    acf_installed: Mapping[str, int],
) -> int | None:
    if not workshop_id:
        return None
    wid = str(workshop_id)
    candidates: list[int] = []
    item = steam_items.get(wid)
    if isinstance(item, Mapping):
        raw_ts = item.get("time_updated")
        if raw_ts is not None:
            try:
                candidates.append(int(raw_ts))
            except (TypeError, ValueError):
                pass
    latest = acf_latest.get(wid)
    if latest is not None:
        try:
            candidates.append(int(latest))
        except (TypeError, ValueError):
            pass
    installed = acf_installed.get(wid)
    if installed is not None:
        try:
            candidates.append(int(installed))
        except (TypeError, ValueError):
            pass
    return max(candidates) if candidates else None


def _build_records_payload(
    state: CodexState,
    loaded: LoadedModRecords,
    steam_items: Mapping[str, Any],
    *,
    acf_installed: Mapping[str, int] | None = None,
    acf_latest: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    installed_map = state.acf_installed_times if acf_installed is None else acf_installed
    latest_map = state.acf_latest_times if acf_latest is None else acf_latest
    load_after_by_mod: dict[str, list[dict[str, Any]]] = {}
    load_before_by_mod: dict[str, list[dict[str, Any]]] = {}

    for mod_id, rec in loaded.records.items():
        cur_mod_ts = _current_steam_updated(state, mod_id, steam_items)
        mod_name = _mod_display_name(state, mod_id)
        outgoing: list[dict[str, Any]] = []
        for lnk in rec.load_after:
            cur_target_ts = _current_steam_updated(state, lnk.target, steam_items)
            mod_updated_changed = (
                lnk.mod_updated is not None
                and cur_mod_ts is not None
                and cur_mod_ts > lnk.mod_updated
            )
            target_updated_changed = (
                lnk.target_updated is not None
                and cur_target_ts is not None
                and cur_target_ts > lnk.target_updated
            )
            check_again = mod_updated_changed or target_updated_changed
            in_cycle = (mod_id, lnk.target) in loaded.cycle_edges
            outgoing.append(
                {
                    "target": lnk.target,
                    "target_name": _mod_display_name(state, lnk.target),
                    "source": lnk.source,
                    "quote": lnk.quote,
                    "mod_updated": lnk.mod_updated,
                    "target_updated": lnk.target_updated,
                    "mod_updated_changed": mod_updated_changed,
                    "target_updated_changed": target_updated_changed,
                    "check_again": check_again,
                    "in_cycle": in_cycle,
                }
            )
            load_before_by_mod.setdefault(lnk.target, []).append(
                {
                    "dependent": mod_id,
                    "dependent_name": mod_name,
                    "source": lnk.source,
                    "check_again": check_again,
                    "in_cycle": in_cycle,
                }
            )
        load_after_by_mod[mod_id] = outgoing

    records_out: dict[str, dict[str, Any]] = {}
    all_ids = sorted(set(loaded.records.keys()) | set(load_before_by_mod.keys()))
    for mod_id in all_ids:
        rec = loaded.records.get(mod_id)
        notes = rec.notes if rec is not None else ""
        outgoing = load_after_by_mod.get(mod_id, [])
        incoming = load_before_by_mod.get(mod_id, [])
        check_again_count = sum(1 for lnk in outgoing if lnk["check_again"])
        in_cycle = any(lnk["in_cycle"] for lnk in outgoing) or any(
            lnk["in_cycle"] for lnk in incoming
        )
        upstream_workshop_id = rec.upstream_workshop_id if rec is not None else None
        upstream_registry_id = rec.upstream_registry_id if rec is not None else None
        upstream_updated = rec.upstream_updated if rec is not None else None
        forked_at = rec.forked_at if rec is not None else None
        upstream_current_updated = _max_upstream_timestamp(
            upstream_workshop_id, steam_items, latest_map, installed_map
        )
        upstream_update_available = bool(
            upstream_workshop_id
            and upstream_updated is not None
            and upstream_current_updated is not None
            and upstream_current_updated > upstream_updated
        )
        records_out[mod_id] = {
            "registry_id": mod_id,
            "notes": notes,
            "load_after": outgoing,
            "load_before": incoming,
            "check_again_count": check_again_count,
            "in_cycle": in_cycle,
            "upstream_workshop_id": upstream_workshop_id,
            "upstream_registry_id": upstream_registry_id,
            "upstream_updated": upstream_updated,
            "forked_at": forked_at,
            "upstream_update_available": upstream_update_available,
            "upstream_current_updated": upstream_current_updated,
        }

    return {"records": records_out, "warnings": list(loaded.warnings)}


def _count_pair_conflicts(
    world_index: Any,
    mod_a: str,
    mod_b: str,
) -> tuple[bool, int, int, int, int]:
    if world_index is None:
        return False, 0, 0, 0, 0
    enabled_regs = {layer.registry_id for layer in world_index.layers if layer.layer_index > 0}
    if mod_a not in enabled_regs or mod_b not in enabled_regs:
        return False, 0, 0, 0, 0

    layer_reg_map = build_layer_reg_map(world_index.layers)
    total = 0
    a_wins = 0
    b_wins = 0
    other_wins = 0

    for c in world_index.conflicts:
        if c.scope in ("additive_merge", "duplicate_ok") or c.identical:
            continue
        win_reg = _resolve_layer_registry_id(c.winner_layer, c, layer_reg_map, is_winner=True)
        participants: set[str] = {win_reg} if win_reg else set()
        for idx in c.losing_layers:
            reg = _resolve_layer_registry_id(idx, c, layer_reg_map, is_winner=False)
            if reg:
                participants.add(reg)
        for e in c.timeline:
            if e.status == "truncated":
                continue
            reg = (
                "vanilla"
                if e.layer_index == 0
                else (layer_reg_map.get(e.layer_index) or e.registry_id)
            )
            if reg:
                participants.add(reg)

        if mod_a not in participants or mod_b not in participants:
            continue

        total += 1
        if win_reg == mod_a:
            a_wins += 1
        elif win_reg == mod_b:
            b_wins += 1
        else:
            other_wins += 1

    return True, total, a_wins, b_wins, other_wins


def _compute_pair_outcome(
    world_index: Any,
    mod_a: str,
    mod_b: str,
    *,
    moved: bool,
    a_wins_before: int | None = None,
) -> dict[str, Any]:
    both_enabled, total, a_wins, b_wins, other_wins = _count_pair_conflicts(
        world_index, mod_a, mod_b
    )
    if not both_enabled:
        return {
            "both_enabled": False,
            "moved": bool(moved),
            "total": 0,
            "a_wins": 0,
            "b_wins_needs_patch": 0,
            "other_wins": 0,
            "winners_changed": 0,
        }
    winners_changed = abs(a_wins - a_wins_before) if (moved and a_wins_before is not None) else 0
    return {
        "both_enabled": True,
        "moved": bool(moved),
        "total": total,
        "a_wins": a_wins,
        "b_wins_needs_patch": b_wins,
        "other_wins": other_wins,
        "winners_changed": winners_changed,
    }


def enforce_links_and_save(
    state: CodexState,
    ps: Playset,
    *,
    label: str,
    acyclic_links: Mapping[str, Sequence[str]] | None = None,
    resolve_if_active: bool = True,
) -> tuple[Playset, list[dict[str, Any]], list[str]]:
    """Enforce load-after links on `ps`, snapshotting and saving only if at least one mod moved."""
    if ps.finalized:
        return ps, [], []
    if acyclic_links is None:
        links_map, link_warnings = state.load_acyclic_links_safe()
    else:
        links_map, link_warnings = acyclic_links, []

    enforced_items, raw_moves = calculate_link_enforcement(
        ps.items, links_map, state.descriptor_map
    )
    link_moves = [asdict(m) for m in raw_moves]
    if link_moves:
        state.store.create_snapshot(
            ps.slug,
            reason="pre_enforce_links",
            label=label,
            playset=ps,
        )
        ps.items = enforced_items
        ps.updated_at = _utc_now_iso()
        state.store.save_playset(ps, create_auto_snapshot=False)
        if resolve_if_active and ps.slug == state.active_slug:
            state.resolve_active()

    return ps, link_moves, link_warnings


@router.get("/api/mod-records")
def get_mod_records(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    try:
        loaded = state.record_store.load()
    except (ModRecordsUnavailableError, ModRecordsSchemaError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    steam_items = state.steam_client.cached_items()
    return _build_records_payload(state, loaded, steam_items)


@router.post("/api/mod-records/links")
def create_mod_link(
    req: CreateModLinkRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        mod_id = req.registry_id.strip()
        target_id = req.target_registry_id.strip()
        if not mod_id or not target_id:
            raise HTTPException(
                status_code=400,
                detail="registry_id and target_registry_id are required.",
            )
        if mod_id == target_id:
            raise HTTPException(
                status_code=400,
                detail="registry_id and target_registry_id must differ.",
            )
        if mod_id.lower() == "vanilla" or target_id.lower() == "vanilla":
            raise HTTPException(
                status_code=400,
                detail="Cannot link to or from the vanilla layer.",
            )
        if len(req.quote) > MAX_QUOTE_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=f"Quote exceeds maximum length of {MAX_QUOTE_LENGTH} characters.",
            )
        if mod_id not in state.descriptor_map:
            raise HTTPException(status_code=404, detail=f"Mod not found: {mod_id}")
        if target_id not in state.descriptor_map:
            raise HTTPException(status_code=404, detail=f"Mod not found: {target_id}")

        steam_items = state.steam_client.cached_items()
        mod_updated = _current_steam_updated(state, mod_id, steam_items)
        target_updated = _current_steam_updated(state, target_id, steam_items)

        # 1. Capture pre-move win count across eligible (A, B) conflicts
        both_before, _, a_wins_before_raw, _, _ = _count_pair_conflicts(
            state.world_index, mod_id, target_id
        )
        a_wins_before = a_wins_before_raw if both_before else None

        # 2. Save link (explicit error mapping; PermissionError only mapped around record_store)
        try:
            loaded = state.record_store.add_link(
                mod_id,
                target_id,
                source=req.source,
                quote=req.quote,
                mod_updated=mod_updated,
                target_updated=target_updated,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except LinkCycleError as exc:
            raise HTTPException(status_code=409, detail=_format_cycle_detail(state, exc)) from exc
        except (ModRecordsUnavailableError, ModRecordsSchemaError) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        # 3. Enforce on active playset if present (partial failure returns 200 with warning)
        link_moves: list[dict[str, Any]] = []
        playset_updated = False
        warning: str | None = None
        active_ps = state.get_active_playset()
        if active_ps is not None:
            mod_name = _mod_display_name(state, mod_id)
            target_name = _mod_display_name(state, target_id)
            try:
                _, link_moves, _ = enforce_links_and_save(
                    state,
                    active_ps,
                    label=f"Before linking {mod_name} after {target_name}",
                    acyclic_links=loaded.acyclic_links,
                    resolve_if_active=True,
                )
                playset_updated = bool(link_moves)
            except OSError as exc:
                link_moves = []
                playset_updated = False
                warning = f"Link saved, but failed to update active playset: {exc}"

        # 4. Compute pairwise outcome against final world_index
        pair_outcome = _compute_pair_outcome(
            state.world_index,
            mod_id,
            target_id,
            moved=bool(link_moves),
            a_wins_before=a_wins_before,
        )

        payload = _build_records_payload(state, loaded, steam_items)
        return {
            **payload,
            "link_moves": link_moves,
            "playset_updated": playset_updated,
            "pair_outcome": pair_outcome,
            **({"warning": warning} if warning else {}),
        }


@router.delete("/api/mod-records/links")
def delete_mod_link(
    registry_id: str = Query(...),
    target_registry_id: str = Query(...),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    mod_id = registry_id.strip()
    target_id = target_registry_id.strip()
    try:
        removed, loaded = state.record_store.remove_link(mod_id, target_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ModRecordsUnavailableError, ModRecordsSchemaError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    steam_items = state.steam_client.cached_items()
    payload = _build_records_payload(state, loaded, steam_items)
    return {"removed": removed, **payload}


@router.post("/api/mod-records/links/mark-checked")
def mark_mod_link_checked(
    req: MarkModLinkCheckedRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    mod_id = req.registry_id.strip()
    target_id = req.target_registry_id.strip()
    steam_items = state.steam_client.cached_items()
    mod_updated = _current_steam_updated(state, mod_id, steam_items)
    target_updated = _current_steam_updated(state, target_id, steam_items)
    try:
        found, loaded = state.record_store.mark_link_checked(
            mod_id,
            target_id,
            mod_updated=mod_updated,
            target_updated=target_updated,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ModRecordsUnavailableError, ModRecordsSchemaError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not found:
        raise HTTPException(
            status_code=404,
            detail=f"Load-after link not found: {mod_id} -> {target_id}",
        )
    return _build_records_payload(state, loaded, steam_items)


@router.put("/api/mod-records/notes")
def update_mod_notes(
    req: UpdateModNotesRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    mod_id = req.registry_id.strip()
    if not mod_id or mod_id.lower() == "vanilla":
        raise HTTPException(status_code=400, detail="Invalid registry_id.")
    if len(req.notes) > MAX_NOTES_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Notes exceed maximum length of {MAX_NOTES_LENGTH} characters.",
        )
    if mod_id not in state.descriptor_map and req.notes.strip() != "":
        raise HTTPException(status_code=404, detail=f"Mod not found: {mod_id}")

    try:
        loaded = state.record_store.set_notes(mod_id, req.notes)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ModRecordsUnavailableError, ModRecordsSchemaError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    steam_items = state.steam_client.cached_items()
    return _build_records_payload(state, loaded, steam_items)


@router.get("/api/mod-records/suggestions")
def get_mod_suggestions(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    try:
        loaded = state.record_store.load()
    except (ModRecordsUnavailableError, ModRecordsSchemaError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    steam_items = state.steam_client.cached_items()
    descriptors = state.descriptor_map
    cached = state.suggestions_cache
    if (
        cached is not None
        and cached[0] is steam_items
        and cached[1] is descriptors
        and cached[2] == loaded
    ):
        bundles = cached[3]
    else:
        bundles = extract_steam_suggestions(descriptors, steam_items, loaded)
        state.suggestions_cache = (steam_items, descriptors, loaded, bundles)
    mods_out = {
        reg_id: {
            "registry_id": reg_id,
            "suggestions": [asdict(s) for s in bundle.suggestions],
            "conflicts": [asdict(c) for c in bundle.conflicts],
            "advice": [asdict(a) for a in bundle.advice],
            "suggestion_count": len(bundle.suggestions),
        }
        for reg_id, bundle in sorted(bundles.items())
    }
    total_suggestions = sum(len(b.suggestions) for b in bundles.values())
    return {
        "mods": mods_out,
        "total_suggestions": total_suggestions,
        "warnings": list(loaded.warnings),
    }


@router.post("/api/mod-records/suggestions/dismiss")
def dismiss_mod_suggestion(
    req: DismissSuggestionRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    mod_id = req.registry_id.strip()
    target_id = req.target_registry_id.strip()
    if not mod_id or not target_id:
        raise HTTPException(
            status_code=400,
            detail="registry_id and target_registry_id are required.",
        )
    if mod_id == target_id:
        raise HTTPException(
            status_code=400,
            detail="registry_id and target_registry_id must differ.",
        )
    if mod_id.lower() == "vanilla" or target_id.lower() == "vanilla":
        raise HTTPException(
            status_code=400,
            detail="Cannot dismiss suggestion for the vanilla layer.",
        )
    if mod_id not in state.descriptor_map:
        raise HTTPException(status_code=404, detail=f"Mod not found: {mod_id}")
    if target_id not in state.descriptor_map:
        raise HTTPException(status_code=404, detail=f"Mod not found: {target_id}")

    try:
        loaded = state.record_store.dismiss_suggestion(mod_id, target_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ModRecordsUnavailableError, ModRecordsSchemaError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    steam_items = state.steam_client.cached_items()
    return _build_records_payload(state, loaded, steam_items)


@router.post("/api/mod-records/{registry_id:path}/upstream-checked")
def mark_upstream_checked(
    registry_id: str,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    if state.read_only:
        raise HTTPException(
            status_code=403,
            detail="Cannot update fork upstream timestamps in read-only mode.",
        )
    mod_id = registry_id.strip()
    try:
        loaded = state.record_store.load()
    except (ModRecordsUnavailableError, ModRecordsSchemaError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    rec = loaded.records.get(mod_id)
    if rec is None or not rec.upstream_workshop_id:
        raise HTTPException(
            status_code=404,
            detail=f"Mod record '{mod_id}' is not a tracked Workshop fork.",
        )
    fresh_installed, fresh_latest = read_fresh_acf_timestamps(
        state.paths.appworkshop_acf or state.paths.workshop_dir
    )
    steam_items = state.steam_client.cached_items()
    current_ts = _max_upstream_timestamp(
        rec.upstream_workshop_id, steam_items, fresh_latest, fresh_installed
    )
    if current_ts is None:
        raise HTTPException(
            status_code=409,
            detail=f"No current upstream timestamp is known for Workshop mod {rec.upstream_workshop_id}.",
        )
    try:
        updated_loaded = state.record_store.upsert_fork_record(
            mod_id,
            upstream_workshop_id=rec.upstream_workshop_id,
            upstream_registry_id=rec.upstream_registry_id,
            upstream_updated=current_ts,
            forked_at=rec.forked_at,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ModRecordsUnavailableError, ModRecordsSchemaError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _build_records_payload(
        state,
        updated_loaded,
        steam_items,
        acf_installed=fresh_installed,
        acf_latest=fresh_latest,
    )
