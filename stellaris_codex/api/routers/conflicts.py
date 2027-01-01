"""Conflict listing, acceptance triage, and diff inspection endpoints."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from stellaris_codex.api.deps import (
    _serialize_conflict,
    _validate_slug_or_400,
    get_codex_state,
)
from stellaris_codex.api.schemas import (
    AcceptConflictsRequest,
    ConflictFilterPayload,
    MergeFieldDto,
    MergePreviewResponse,
    UnacceptConflictsRequest,
)
from stellaris_codex.api.state import CodexState
from stellaris_codex.index.resolver import WorldIndex, read_layer_bytes, read_layer_lines
from stellaris_codex.model.types import ConflictRecord, ModDescriptor, ProvenanceEntry
from stellaris_codex.patch.smart_merge import build_merge_preview
from stellaris_codex.playsets.triage import (
    _resolve_layer_registry_id,
    build_layer_reg_map,
    compute_conflict_fingerprint,
)
from stellaris_codex.validate.rules import match_dependency_name, same_bracket_words

router = APIRouter()


def _entry_by_layer(conflict: ConflictRecord) -> dict[int, ProvenanceEntry]:
    """Map layer_index -> representative ProvenanceEntry, preferring winner then non-truncated."""
    by_layer: dict[int, ProvenanceEntry] = {}
    for e in conflict.timeline:
        prev = by_layer.get(e.layer_index)
        if (
            prev is None
            or (e.status == "winner" and prev.status != "winner")
            or (prev.status == "truncated" and e.status != "truncated")
        ):
            by_layer[e.layer_index] = e
    return by_layer


def _normalize_category_prefix(raw_category: str) -> str:
    cat = raw_category.replace("\\", "/").strip("/")
    if not cat:
        return "root"
    parts = cat.split("/")
    if parts[0].lower() == "common" and len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    return parts[0]


def _winner_and_loser_tokens(
    c: ConflictRecord,
    layer_reg_map: dict[int, str],
    layer_name_map: dict[int, str],
) -> tuple[str, set[str], set[str]]:
    winner_reg = _resolve_layer_registry_id(c.winner_layer, c, layer_reg_map, is_winner=True)
    winner_reg_lower = winner_reg.lower()

    winner_tokens: set[str] = set()
    if winner_reg_lower:
        winner_tokens.add(winner_reg_lower)
    if c.winner_layer == 0:
        winner_tokens.add("vanilla")
    win_name = layer_name_map.get(c.winner_layer)
    if win_name:
        winner_tokens.add(win_name.lower())
    for e in c.timeline:
        if e.layer_index == c.winner_layer or e.status == "winner":
            if e.registry_id:
                winner_tokens.add(e.registry_id.lower())
            if e.mod_name:
                winner_tokens.add(e.mod_name.lower())

    loser_tokens: set[str] = set()
    for idx in c.losing_layers:
        reg = _resolve_layer_registry_id(idx, c, layer_reg_map, is_winner=False)
        if not reg or reg.lower() == winner_reg_lower:
            continue
        loser_tokens.add(reg.lower())
        if idx == 0:
            loser_tokens.add("vanilla")
        l_name = layer_name_map.get(idx)
        if l_name:
            loser_tokens.add(l_name.lower())

    for e in c.timeline:
        if e.status in ("winner", "truncated"):
            continue
        reg = "vanilla" if e.layer_index == 0 else (layer_reg_map.get(e.layer_index) or e.registry_id)
        if not reg or reg.lower() == winner_reg_lower:
            continue
        loser_tokens.add(reg.lower())
        if e.mod_name:
            loser_tokens.add(e.mod_name.lower())

    return winner_reg, winner_tokens, loser_tokens


def _strip_fork_suffix(name: str) -> str | None:
    stripped = name.strip()
    if stripped.lower().endswith("(fork)"):
        base = stripped[:-6].strip()
        if base:
            return base
    return None


def _declared_dependency_layers(
    world_index: WorldIndex,
    descriptors: dict[str, ModDescriptor],
    fork_upstream_map: dict[str, str] | None = None,
) -> dict[int, set[int]]:
    """Map each mod layer to the active layers its descriptor names as dependencies.

    Loose word-overlap matches, and names whose brackets say more than a version, are left out: they can
    pick a different mod with a similar name, such as "Base Mod (Compatibility Patch)" for "Base Mod".
    """
    layer_by_reg = {str(l.registry_id): int(l.layer_index) for l in world_index.layers if int(l.layer_index) > 0}
    names: dict[str, list[str]] = {}
    alias_display_names: dict[tuple[str, str], str] = {}
    for reg_id in layer_by_reg:
        if reg_id in descriptors:
            names.setdefault(descriptors[reg_id].name, []).append(reg_id)

    if fork_upstream_map:
        for upstream_id, fork_id in fork_upstream_map.items():
            if fork_id not in layer_by_reg:
                continue
            up_desc = descriptors.get(upstream_id)
            if up_desc is not None:
                bucket = names.setdefault(up_desc.name, [])
                if fork_id not in bucket:
                    bucket.append(fork_id)
                    alias_display_names[(up_desc.name, fork_id)] = up_desc.name
            fork_desc = descriptors.get(fork_id)
            if fork_desc is not None:
                base = _strip_fork_suffix(fork_desc.name)
                if base:
                    bucket = names.setdefault(base, [])
                    if fork_id not in bucket:
                        bucket.append(fork_id)
                        alias_display_names[(base, fork_id)] = base

    result: dict[int, set[int]] = {}
    for reg_id, layer_index in layer_by_reg.items():
        descriptor = descriptors.get(reg_id)
        for dep_name in descriptor.dependencies if descriptor else ():
            kind, matched = match_dependency_name(dep_name, names)
            if kind in ("exact", "normalized"):
                matched_layers: list[int] = []
                for m in matched:
                    cand_name = (
                        descriptors[m].name
                        if m in descriptors and not (
                            _strip_fork_suffix(descriptors[m].name) is not None
                            and fork_upstream_map
                            and m in fork_upstream_map.values()
                        )
                        else alias_display_names.get((dep_name, m))
                        or (
                            _strip_fork_suffix(descriptors[m].name)
                            if m in descriptors and fork_upstream_map and m in fork_upstream_map.values()
                            else None
                        )
                        or descriptors[m].name
                    )
                    if same_bracket_words(dep_name, cand_name):
                        matched_layers.append(layer_by_reg[m])
                if matched_layers:
                    result.setdefault(layer_index, set()).update(matched_layers)
    return result


def _is_expected(c: ConflictRecord, dependency_layers: dict[int, set[int]]) -> bool:
    """True when the winning mod declares a dependency on every mod it overrides.

    A hint about intent only: the winner can still drop content the other mod needs.
    """
    if c.scope != "mod_conflict" or c.winner_layer not in dependency_layers:
        return False
    losers = {e.layer_index for e in c.timeline if e.status != "truncated"} - {0, c.winner_layer}
    return bool(losers) and losers <= dependency_layers[c.winner_layer]


def _matches_non_category_filters(
    c: ConflictRecord,
    filters: ConflictFilterPayload,
    patched_map: dict[str, list[dict[str, Any]]],
    layer_reg_map: dict[int, str],
    layer_name_map: dict[int, str],
    search_tokens: list[str],
    mod_lower: str | None,
    winner_lower: str | None,
    loser_lower: str | None,
) -> bool:
    if filters.scope and filters.scope.lower() != "all" and c.scope != filters.scope:
        return False
    if filters.tier and filters.tier.lower() != "all" and c.tier != filters.tier:
        return False
    if filters.rule and filters.rule.lower() != "all" and c.rule.upper() != filters.rule.upper():
        return False
    if filters.hide_identical and c.identical:
        return False
    if filters.hide_patched and c.conflict_id in patched_map:
        return False
    if mod_lower and not any(
        e.registry_id.lower() == mod_lower or e.mod_name.lower() == mod_lower
        for e in c.timeline
    ):
        return False

    if winner_lower is not None or loser_lower is not None:
        _, winner_tokens, loser_tokens = _winner_and_loser_tokens(c, layer_reg_map, layer_name_map)
        if winner_lower is not None and winner_lower not in winner_tokens:
            return False
        if loser_lower is not None and loser_lower not in loser_tokens:
            return False

    if search_tokens:
        key_l = c.key.lower()
        cat_l = c.category.lower()
        reason_l = c.resolution_reason.lower()
        for tok in search_tokens:
            if tok in key_l or tok in cat_l or tok in reason_l:
                continue
            if any(
                tok in e.mod_name.lower()
                or tok in e.registry_id.lower()
                or tok in e.relpath.lower()
                for e in c.timeline
            ):
                continue
            return False

    return True


def _matches_category_filter(c: ConflictRecord, cat_lower: str | None) -> bool:
    if not cat_lower:
        return True
    if cat_lower == "root" and not c.category.strip("/"):
        return True
    return c.category.lower().startswith(cat_lower)


def _evaluate_conflicts(
    world_index: WorldIndex,
    patched_map: dict[str, list[dict[str, Any]]],
    accepted_map: dict[str, dict[str, Any]],
    layer_reg_map: dict[int, str],
    dependency_layers: dict[int, set[int]],
    filters: ConflictFilterPayload,
    *,
    include_accepted: bool = False,
) -> tuple[
    list[tuple[ConflictRecord, str, bool, str | None]],
    int,
    int,
    list[dict[str, Any]],
]:
    layer_name_map: dict[int, str] = {0: "Vanilla"}
    for layer in world_index.layers:
        layer_name_map[int(layer.layer_index)] = (
            "Vanilla" if int(layer.layer_index) == 0 else str(layer.mod_name)
        )

    search_tokens = (
        filters.search.strip().lower().split()
        if filters.search and filters.search.strip()
        else []
    )
    cat_lower = (
        filters.category.strip().lower()
        if filters.category and filters.category.strip()
        else None
    )
    mod_lower = filters.mod.strip().lower() if filters.mod and filters.mod.strip() else None
    winner_lower = (
        filters.winner_mod.strip().lower()
        if filters.winner_mod and filters.winner_mod.strip()
        else None
    )
    loser_lower = (
        filters.loser_mod.strip().lower()
        if filters.loser_mod and filters.loser_mod.strip()
        else None
    )

    cat_counter: Counter[str] = Counter()
    accepted_count = 0
    unaccepted_count = 0
    matched_rows: list[tuple[ConflictRecord, str, bool, str | None]] = []

    for c in world_index.conflicts:
        if filters.expected_only and not _is_expected(c, dependency_layers):
            continue
        if not _matches_non_category_filters(
            c,
            filters,
            patched_map,
            layer_reg_map,
            layer_name_map,
            search_tokens,
            mod_lower,
            winner_lower,
            loser_lower,
        ):
            continue

        fp = compute_conflict_fingerprint(c, layer_reg_map)
        acc_rec = accepted_map.get(fp)
        is_accepted = acc_rec is not None
        accepted_at = str(acc_rec.get("accepted_at")) if (acc_rec and acc_rec.get("accepted_at")) else None

        if include_accepted or not is_accepted:
            cat_counter[_normalize_category_prefix(c.category)] += 1

        if not _matches_category_filter(c, cat_lower):
            continue

        if is_accepted:
            accepted_count += 1
        else:
            unaccepted_count += 1

        if include_accepted or not is_accepted:
            matched_rows.append((c, fp, is_accepted, accepted_at))

    sorted_cats = sorted(cat_counter.items(), key=lambda kv: (-kv[1], kv[0]))[:12]
    category_counts = [{"category": cat, "count": cnt} for cat, cnt in sorted_cats]
    return matched_rows, accepted_count, unaccepted_count, category_counts


@router.get("/api/conflicts")
def list_conflicts(
    scope: str | None = Query(default=None),
    tier: str | None = Query(default=None),
    rule: str | None = Query(default=None),
    category: str | None = Query(default=None),
    mod: str | None = Query(default=None),
    winner_mod: str | None = Query(default=None),
    loser_mod: str | None = Query(default=None),
    search: str | None = Query(default=None),
    hide_identical: bool = Query(default=False),
    hide_patched: bool = Query(default=False),
    expected_only: bool = Query(default=False),
    include_accepted: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        world_index = state.world_index
        active_slug = state.active_slug
        patched_map = state.workspace.resolve_patched_conflicts()
        accepted_map = (
            state.triage_store.accepted_conflicts_map(active_slug)
            if active_slug
            else {}
        )
        layer_reg_map = build_layer_reg_map(world_index.layers)
        active_ps = state.get_active_playset()
        eff_descriptors = (
            state.effective_descriptors_for_playset(active_ps)[0]
            if active_ps is not None
            else state.descriptor_map
        )
        fork_upstream_map = state.active_fork_upstream_map_for_playset(active_ps)
        dependency_layers = _declared_dependency_layers(
            world_index, eff_descriptors, fork_upstream_map
        )

    filters = ConflictFilterPayload(
        scope=scope,
        tier=tier,
        rule=rule,
        category=category,
        mod=mod,
        winner_mod=winner_mod,
        loser_mod=loser_mod,
        search=search,
        hide_identical=hide_identical,
        hide_patched=hide_patched,
        expected_only=expected_only,
    )
    matched_rows, accepted_count, unaccepted_count, category_counts = _evaluate_conflicts(
        world_index,
        patched_map,
        accepted_map,
        layer_reg_map,
        dependency_layers,
        filters,
        include_accepted=include_accepted,
    )

    total = len(matched_rows)
    page = matched_rows[offset : offset + limit]
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "accepted_count": accepted_count,
        "unaccepted_count": unaccepted_count,
        "category_counts": category_counts,
        "items": [
            _serialize_conflict(
                c,
                patched_by=patched_map.get(c.conflict_id, []),
                resolution_fingerprint=fp,
                accepted=is_acc,
                accepted_at=acc_at,
                expected=_is_expected(c, dependency_layers),
            )
            for c, fp, is_acc, acc_at in page
        ],
    }


@router.post("/api/conflicts/accept")
def accept_conflicts_endpoint(
    req: AcceptConflictsRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        active_slug = state.active_slug
        if active_slug is None:
            raise HTTPException(status_code=400, detail="No active playset selected.")

        mode_ids = bool(req.conflict_ids) and not req.accept_filtered and req.filters is None
        mode_filtered = req.accept_filtered is True and req.filters is not None and not req.conflict_ids
        if not (mode_ids or mode_filtered):
            raise HTTPException(
                status_code=400,
                detail="Specify either conflict_ids or accept_filtered=true with filters (mutually exclusive).",
            )

        world_index = state.world_index
        layer_reg_map = build_layer_reg_map(world_index.layers)
        entries: dict[str, dict[str, Any]] = {}

        if mode_ids:
            requested_set = {cid for cid in req.conflict_ids if cid}
            matched = [c for c in world_index.conflicts if c.conflict_id in requested_set]
            if not matched:
                raise HTTPException(status_code=404, detail="No matching conflicts found.")
            for c in matched:
                fp = compute_conflict_fingerprint(c, layer_reg_map)
                winner_reg = _resolve_layer_registry_id(
                    c.winner_layer, c, layer_reg_map, is_winner=True
                )
                entries[fp] = {
                    "conflict_id": c.conflict_id,
                    "tier": c.tier,
                    "category": c.category,
                    "key": c.key,
                    "winner_registry_id": winner_reg,
                }
        else:
            assert req.filters is not None
            patched_map = state.workspace.resolve_patched_conflicts()
            accepted_map = state.triage_store.accepted_conflicts_map(active_slug)
            active_ps = state.get_active_playset()
            eff_descriptors = (
                state.effective_descriptors_for_playset(active_ps)[0]
                if active_ps is not None
                else state.descriptor_map
            )
            unaccepted_rows, _, _, _ = _evaluate_conflicts(
                world_index,
                patched_map,
                accepted_map,
                layer_reg_map,
                _declared_dependency_layers(
                    world_index,
                    eff_descriptors,
                    state.active_fork_upstream_map_for_playset(active_ps),
                ),
                req.filters,
                include_accepted=False,
            )
            for c, fp, _, _ in unaccepted_rows:
                winner_reg = _resolve_layer_registry_id(
                    c.winner_layer, c, layer_reg_map, is_winner=True
                )
                entries[fp] = {
                    "conflict_id": c.conflict_id,
                    "tier": c.tier,
                    "category": c.category,
                    "key": c.key,
                    "winner_registry_id": winner_reg,
                }
            if not entries:
                return {
                    "playset_slug": active_slug,
                    "accepted_added": 0,
                    "total_accepted": len(accepted_map),
                    "added_fingerprints": [],
                }

        try:
            added_fps, total_acc = state.triage_store.accept_conflicts(active_slug, entries)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        return {
            "playset_slug": active_slug,
            "accepted_added": len(added_fps),
            "total_accepted": total_acc,
            "added_fingerprints": added_fps,
        }


@router.post("/api/conflicts/unaccept")
def unaccept_conflicts_endpoint(
    req: UnacceptConflictsRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        if req.playset_slug:
            target_slug = _validate_slug_or_400(req.playset_slug)
            try:
                state.store.get_playset(target_slug)
            except FileNotFoundError as exc:
                raise HTTPException(
                    status_code=404, detail=f"Playset not found: {target_slug}"
                ) from exc
        else:
            if state.active_slug is None:
                raise HTTPException(status_code=400, detail="No active playset selected.")
            target_slug = state.active_slug

        mode_explicit = (
            (bool(req.conflict_ids) or bool(req.fingerprints))
            and not req.unaccept_filtered
            and req.filters is None
        )
        mode_filtered = (
            req.unaccept_filtered is True
            and req.filters is not None
            and not req.conflict_ids
            and not req.fingerprints
        )
        if not (mode_explicit or mode_filtered):
            raise HTTPException(
                status_code=400,
                detail="Specify either conflict_ids/fingerprints or unaccept_filtered=true with filters (mutually exclusive).",
            )

        world_index = state.world_index
        layer_reg_map = build_layer_reg_map(world_index.layers)
        fps: set[str] = set()

        if mode_explicit:
            if req.conflict_ids and target_slug != state.active_slug:
                raise HTTPException(
                    status_code=400,
                    detail="conflict_ids requires targeting the active playset; pass fingerprints for non-active playsets.",
                )
            fps.update(fp for fp in req.fingerprints if fp)
            if req.conflict_ids:
                requested_set = {cid for cid in req.conflict_ids if cid}
                for c in world_index.conflicts:
                    if c.conflict_id in requested_set:
                        fps.add(compute_conflict_fingerprint(c, layer_reg_map))
        else:
            if target_slug != state.active_slug:
                raise HTTPException(
                    status_code=400,
                    detail="unaccept_filtered requires targeting the active playset.",
                )
            assert req.filters is not None
            patched_map = state.workspace.resolve_patched_conflicts()
            accepted_map = state.triage_store.accepted_conflicts_map(target_slug)
            target_ps = state.get_active_playset()
            eff_descriptors = (
                state.effective_descriptors_for_playset(target_ps)[0]
                if target_ps is not None
                else state.descriptor_map
            )
            all_rows, _, _, _ = _evaluate_conflicts(
                world_index,
                patched_map,
                accepted_map,
                layer_reg_map,
                _declared_dependency_layers(
                    world_index,
                    eff_descriptors,
                    state.active_fork_upstream_map_for_playset(target_ps),
                ),
                req.filters,
                include_accepted=True,
            )
            for _c, fp, is_acc, _acc_at in all_rows:
                if is_acc:
                    fps.add(fp)

        try:
            removed, total_acc = state.triage_store.unaccept_conflicts(target_slug, fps)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        return {
            "playset_slug": target_slug,
            "unaccepted_removed": removed,
            "total_accepted": total_acc,
        }


@router.get("/api/conflicts/{conflict_id}/diff")
def get_conflict_diff(
    conflict_id: str,
    left_layer: int = Query(...),
    right_layer: int = Query(...),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        world_index = state.world_index
        active_slug = state.active_slug
        accepted_map = (
            state.triage_store.accepted_conflicts_map(active_slug)
            if active_slug
            else {}
        )
        layer_reg_map = build_layer_reg_map(world_index.layers)

    conflict = next((c for c in world_index.conflicts if c.conflict_id == conflict_id), None)
    if conflict is None:
        raise HTTPException(status_code=404, detail=f"Conflict not found: {conflict_id}")

    entry_by_layer = _entry_by_layer(conflict)
    if left_layer not in entry_by_layer or right_layer not in entry_by_layer:
        raise HTTPException(
            status_code=400,
            detail="Requested left_layer or right_layer does not participate in this conflict.",
        )

    layer_by_idx = {l.layer_index: l for l in world_index.layers}
    left_entry = entry_by_layer[left_layer]
    right_entry = entry_by_layer[right_layer]

    try:
        left_text = read_layer_lines(
            layer_by_idx[left_layer],
            left_entry.relpath,
            left_entry.start_line,
            left_entry.end_line,
        )
        right_text = read_layer_lines(
            layer_by_idx[right_layer],
            right_entry.relpath,
            right_entry.start_line,
            right_entry.end_line,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    fp = compute_conflict_fingerprint(conflict, layer_reg_map)
    acc_rec = accepted_map.get(fp)
    is_accepted = acc_rec is not None
    accepted_at = str(acc_rec.get("accepted_at")) if (acc_rec and acc_rec.get("accepted_at")) else None

    return {
        "conflict_id": conflict_id,
        "left_layer": left_layer,
        "right_layer": right_layer,
        "left_text": left_text,
        "right_text": right_text,
        "timeline": [asdict(e) for e in conflict.timeline],
        "resolution_fingerprint": fp,
        "accepted": is_accepted,
        "accepted_at": accepted_at,
    }


@router.get("/api/conflicts/{conflict_id}/merge-preview", response_model=MergePreviewResponse)
def get_conflict_merge_preview(
    conflict_id: str,
    left_layer: int = Query(...),
    right_layer: int = Query(...),
    state: CodexState = Depends(get_codex_state),
) -> MergePreviewResponse:
    with state._lock:
        world_index = state.world_index
    conflict = next((c for c in world_index.conflicts if c.conflict_id == conflict_id), None)
    if conflict is None:
        raise HTTPException(status_code=404, detail=f"Conflict not found: {conflict_id}")

    entry_by_layer = _entry_by_layer(conflict)
    if left_layer not in entry_by_layer or right_layer not in entry_by_layer:
        raise HTTPException(
            status_code=400,
            detail="Requested left_layer or right_layer does not participate in this conflict.",
        )

    layer_by_idx = {l.layer_index: l for l in world_index.layers}
    left_entry = entry_by_layer[left_layer]
    right_entry = entry_by_layer[right_layer]

    base_layer: int | None = None
    base_text: str | None = None
    if 0 in entry_by_layer and 0 not in {left_layer, right_layer}:
        base_layer = 0

    try:
        left_text = read_layer_lines(
            layer_by_idx[left_layer],
            left_entry.relpath,
            left_entry.start_line,
            left_entry.end_line,
        )
        right_text = read_layer_lines(
            layer_by_idx[right_layer],
            right_entry.relpath,
            right_entry.start_line,
            right_entry.end_line,
        )
        if base_layer is not None:
            base_entry = entry_by_layer[base_layer]
            base_text = read_layer_lines(
                layer_by_idx[base_layer],
                base_entry.relpath,
                base_entry.start_line,
                base_entry.end_line,
            )

        left_file_text: str | None = None
        right_file_text: str | None = None
        if conflict.tier == "object":
            left_file_text = read_layer_bytes(layer_by_idx[left_layer], left_entry.relpath).decode(
                "utf-8-sig", errors="replace"
            )
            right_file_text = read_layer_bytes(layer_by_idx[right_layer], right_entry.relpath).decode(
                "utf-8-sig", errors="replace"
            )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    preview = build_merge_preview(
        conflict_id=conflict_id,
        tier=conflict.tier,
        rule=conflict.rule,
        category=conflict.category,
        object_id=conflict.key,
        left_layer=left_layer,
        right_layer=right_layer,
        left_text=left_text,
        right_text=right_text,
        base_layer=base_layer,
        base_text=base_text,
        left_file_text=left_file_text,
        right_file_text=right_file_text,
    )

    return MergePreviewResponse(
        conflict_id=preview.conflict_id,
        supported=preview.supported,
        reason=preview.reason,
        mode=preview.mode,
        base_layer=preview.base_layer,
        left_layer=preview.left_layer,
        right_layer=preview.right_layer,
        header=preview.header,
        footer=preview.footer,
        fields=[
            MergeFieldDto(
                key=f.key,
                repeatable=f.repeatable,
                required=f.required,
                status=f.status,
                default_choice=f.default_choice,
                base_raw=f.base_raw,
                left_raw=f.left_raw,
                right_raw=f.right_raw,
                both_raw=f.both_raw,
                both_warning=f.both_warning,
            )
            for f in preview.fields
        ],
        summary=preview.summary,
        default_merged_text=preview.default_merged_text,
        var_warnings=preview.var_warnings,
    )
