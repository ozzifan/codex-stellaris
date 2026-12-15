"""Conflict listing and diff inspection endpoints."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from stellaris_codex.api.deps import _serialize_conflict, get_codex_state
from stellaris_codex.api.schemas import MergeFieldDto, MergePreviewResponse
from stellaris_codex.api.state import CodexState
from stellaris_codex.index.resolver import read_layer_bytes, read_layer_lines
from stellaris_codex.model.types import ConflictRecord, ProvenanceEntry
from stellaris_codex.patch.smart_merge import build_merge_preview

router = APIRouter()


def _entry_by_layer(conflict: ConflictRecord) -> dict[int, ProvenanceEntry]:
    """Map layer_index -> representative ProvenanceEntry, preferring the winning entry."""
    by_layer: dict[int, ProvenanceEntry] = {}
    for e in conflict.timeline:
        prev = by_layer.get(e.layer_index)
        if prev is None or (e.status == "winner" and prev.status != "winner"):
            by_layer[e.layer_index] = e
    return by_layer


@router.get("/api/conflicts")
def list_conflicts(
    scope: str | None = Query(default=None),
    tier: str | None = Query(default=None),
    rule: str | None = Query(default=None),
    category: str | None = Query(default=None),
    mod: str | None = Query(default=None),
    search: str | None = Query(default=None),
    hide_identical: bool = Query(default=False),
    hide_patched: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    filtered: list[ConflictRecord] = []
    search_lower = search.strip().lower() if search and search.strip() else None
    cat_lower = category.strip().lower() if category and category.strip() else None
    mod_lower = mod.strip().lower() if mod and mod.strip() else None
    patched_map = state.workspace.resolve_patched_conflicts()

    for c in state.world_index.conflicts:
        if scope and scope.lower() != "all" and c.scope != scope:
            continue
        if tier and tier.lower() != "all" and c.tier != tier:
            continue
        if rule and rule.lower() != "all" and c.rule.upper() != rule.upper():
            continue
        if hide_identical and c.identical:
            continue
        if hide_patched and c.conflict_id in patched_map:
            continue
        if cat_lower and not c.category.lower().startswith(cat_lower):
            continue
        if mod_lower and not any(
            e.registry_id.lower() == mod_lower or e.mod_name.lower() == mod_lower
            for e in c.timeline
        ):
            continue
        if search_lower and (
            search_lower not in c.key.lower()
            and search_lower not in c.category.lower()
            and search_lower not in c.resolution_reason.lower()
        ):
            continue
        filtered.append(c)

    total = len(filtered)
    page = filtered[offset : offset + limit]
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [_serialize_conflict(c, patched_by=patched_map.get(c.conflict_id, [])) for c in page],
    }


@router.get("/api/conflicts/{conflict_id}/diff")
def get_conflict_diff(
    conflict_id: str,
    left_layer: int = Query(...),
    right_layer: int = Query(...),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    conflict = next((c for c in state.world_index.conflicts if c.conflict_id == conflict_id), None)
    if conflict is None:
        raise HTTPException(status_code=404, detail=f"Conflict not found: {conflict_id}")

    entry_by_layer = _entry_by_layer(conflict)
    if left_layer not in entry_by_layer or right_layer not in entry_by_layer:
        raise HTTPException(
            status_code=400,
            detail="Requested left_layer or right_layer does not participate in this conflict.",
        )

    layer_by_idx = {l.layer_index: l for l in state.world_index.layers}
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

    return {
        "conflict_id": conflict_id,
        "left_layer": left_layer,
        "right_layer": right_layer,
        "left_text": left_text,
        "right_text": right_text,
        "timeline": [asdict(e) for e in conflict.timeline],
    }


@router.get("/api/conflicts/{conflict_id}/merge-preview", response_model=MergePreviewResponse)
def get_conflict_merge_preview(
    conflict_id: str,
    left_layer: int = Query(...),
    right_layer: int = Query(...),
    state: CodexState = Depends(get_codex_state),
) -> MergePreviewResponse:
    conflict = next((c for c in state.world_index.conflicts if c.conflict_id == conflict_id), None)
    if conflict is None:
        raise HTTPException(status_code=404, detail=f"Conflict not found: {conflict_id}")

    entry_by_layer = _entry_by_layer(conflict)
    if left_layer not in entry_by_layer or right_layer not in entry_by_layer:
        raise HTTPException(
            status_code=400,
            detail="Requested left_layer or right_layer does not participate in this conflict.",
        )

    layer_by_idx = {l.layer_index: l for l in state.world_index.layers}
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
