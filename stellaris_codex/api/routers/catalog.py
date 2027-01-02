"""Catalog browsing, entity inspection, send-to-patch, and tech tree endpoints."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from stellaris_codex.api.deps import _patch_http_errors, _validate_slug_or_400, get_codex_state
from stellaris_codex.api.schemas import SendToPatchRequest
from stellaris_codex.api.state import CodexState
from stellaris_codex.catalog import (
    extract_entity_stats,
    get_tech_subgraph,
    list_catalog_categories,
    map_folder_to_category,
)
from stellaris_codex.catalog.tech_tree import _extract_top_vars
from stellaris_codex.index.resolver import WinningObject, WorldIndex, read_layer_lines
from stellaris_codex.index.rules import lookup_folder_rule
from stellaris_codex.patch.entry_builder import (
    build_patch_entry_with_upstream,
    conflict_for_object,
)

router = APIRouter()


def _build_global_vars(world_index: WorldIndex) -> dict[str, str]:
    layer_by_idx = {layer.layer_index: layer for layer in world_index.layers}
    var_groups: dict[tuple[int, str], list[WinningObject]] = {}
    for wo in world_index.winning_objects.values():
        if wo.category == "common/scripted_variables":
            var_groups.setdefault((wo.winner_layer, wo.relpath), []).append(wo)
    global_vars: dict[str, str] = {}
    for (layer_idx, relpath), var_objs in var_groups.items():
        layer = layer_by_idx.get(layer_idx)
        if layer is None:
            continue
        file_text = read_layer_lines(layer, relpath, None, None)
        file_vars = _extract_top_vars(file_text)
        for wo in var_objs:
            if wo.object_id in file_vars:
                global_vars[wo.object_id] = file_vars[wo.object_id]
    return global_vars


@router.get("/api/catalog/categories")
def catalog_categories(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    with state._lock:
        world_index = state.world_index
    return {"categories": list_catalog_categories(world_index)}


@router.get("/api/catalog/entries")
def catalog_entries(
    category: str | None = Query(default=None),
    folder: str | None = Query(default=None),
    mod: str | None = Query(default=None),
    search: str | None = Query(default=None),
    overridden_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        world_index = state.world_index
    loca = state.get_loca_store()

    cat_norm = category.replace("\\", "/").strip("/").lower() if category else None
    folder_norm = folder.replace("\\", "/").strip("/").lower() if folder else None
    mod_lower = mod.strip().lower() if mod else None
    search_lower = search.strip().lower() if search else None

    candidates: list[WinningObject] = []
    for wo in world_index.winning_objects.values():
        if folder_norm and wo.category != folder_norm:
            continue
        if cat_norm:
            mapped = map_folder_to_category(wo.category)
            if mapped != cat_norm and wo.category != cat_norm:
                continue
        if overridden_only and wo.layer_count <= 1 and wo.conflict_id is None:
            continue
        if mod_lower and (
            wo.winner_registry_id.lower() != mod_lower
            and wo.winner_mod.lower() != mod_lower
        ):
            continue
        candidates.append(wo)

    candidates.sort(key=lambda obj: (obj.category, obj.object_id))

    if search_lower:
        matched: list[tuple[WinningObject, dict[str, str]]] = []
        for wo in candidates:
            loc = loca.resolve_entity_loca(wo.category, wo.object_id)
            if (
                search_lower in wo.object_id.lower()
                or search_lower in loc["name"].lower()
                or search_lower in loc["description"].lower()
            ):
                matched.append((wo, loc))
        total = len(matched)
        page_pairs = matched[offset : offset + limit]
    else:
        total = len(candidates)
        page_pairs = [
            (wo, loca.resolve_entity_loca(wo.category, wo.object_id))
            for wo in candidates[offset : offset + limit]
        ]

    items = [
        {
            "category": wo.category,
            "category_id": map_folder_to_category(wo.category),
            "object_id": wo.object_id,
            "name": loc["name"],
            "description": loc["description"],
            "kind": wo.kind,
            "winner_layer": wo.winner_layer,
            "winner_mod": wo.winner_mod,
            "winner_registry_id": wo.winner_registry_id,
            "relpath": wo.relpath,
            "conflict_id": wo.conflict_id,
            "layer_count": wo.layer_count,
        }
        for wo, loc in page_pairs
    ]
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": items,
    }


@router.get("/api/catalog/entity")
def catalog_entity(
    category: str = Query(...),
    object_id: str = Query(...),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with state._lock:
        world_index = state.world_index
        compat_version = state._compat_version()
    loca = state.get_loca_store()

    cat_norm = category.replace("\\", "/").strip("/").lower()
    wo = world_index.winning_objects.get((cat_norm, object_id))
    if wo is None:
        raise HTTPException(status_code=404, detail=f"Entity not found: {category}/{object_id}")

    layer = next((l for l in world_index.layers if l.layer_index == wo.winner_layer), None)
    if layer is None:
        raise HTTPException(status_code=404, detail=f"Layer not found: {wo.winner_layer}")

    full_file_text = read_layer_lines(layer, wo.relpath, None, None)
    raw_block = read_layer_lines(layer, wo.relpath, wo.start_line, wo.end_line)
    global_vars = _build_global_vars(world_index)
    stats = extract_entity_stats(wo.category, raw_block, full_file_text, global_vars, loca)
    custom_desc = stats.get("description") if isinstance(stats.get("description"), str) else None
    loc = loca.resolve_entity_loca(wo.category, wo.object_id, custom_desc_key=custom_desc)

    if wo.conflict_id is not None:
        conflict = next((c for c in world_index.conflicts if c.conflict_id == wo.conflict_id), None)
    else:
        conflict = None

    if conflict is not None:
        timeline = [
            {
                "layer_index": e.layer_index,
                "mod_name": e.mod_name,
                "registry_id": e.registry_id,
                "relpath": e.relpath,
                "start_line": e.start_line,
                "end_line": e.end_line,
                "status": e.status,
            }
            for e in conflict.timeline
        ]
    else:
        timeline = [
            {
                "layer_index": wo.winner_layer,
                "mod_name": wo.winner_mod,
                "registry_id": wo.winner_registry_id,
                "relpath": wo.relpath,
                "start_line": wo.start_line,
                "end_line": wo.end_line,
                "status": "winner",
            }
        ]

    _, rule_spec = lookup_folder_rule(wo.relpath, compat_version=compat_version)
    return {
        "category": wo.category,
        "category_id": map_folder_to_category(wo.category),
        "object_id": wo.object_id,
        "name": loc["name"],
        "description": loc["description"],
        "kind": wo.kind,
        "rule": rule_spec.rule,
        "winner_layer": wo.winner_layer,
        "winner_mod": wo.winner_mod,
        "winner_registry_id": wo.winner_registry_id,
        "relpath": wo.relpath,
        "start_line": wo.start_line,
        "end_line": wo.end_line,
        "conflict_id": wo.conflict_id,
        "layer_count": wo.layer_count,
        "stats": stats,
        "modifiers": stats.get("modifiers", []),
        "raw_block": raw_block,
        "timeline": timeline,
    }


@router.post("/api/catalog/send-to-patch")
def catalog_send_to_patch(
    req: SendToPatchRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(req.slug)
    with state._lock:
        world_index = state.world_index
        compat_version = state._compat_version()
        frozen_refs = state.active_frozen_refs()

    cat_norm = req.category.replace("\\", "/").strip("/").lower()
    wo = world_index.winning_objects.get((cat_norm, req.object_id))
    if wo is None:
        raise HTTPException(
            status_code=404,
            detail=f"Entity not found: {req.category}/{req.object_id}",
        )

    with _patch_http_errors():
        conflict = conflict_for_object(world_index, wo, compat_version)
        entry, _, upstream_text = build_patch_entry_with_upstream(
            world_index,
            valid,
            conflict,
            req.source_layer,
            frozen_refs=frozen_refs,
        )
        entry.conflict_id = wo.conflict_id
        with state._lock:
            replaced = state.workspace.has_entry(valid, entry.entry_id)
            saved = state.workspace.upsert_entry(
                valid,
                entry,
                upstream_text=upstream_text,
            )
            patch_detail = state.workspace.get_patch(valid)
            return {"entry": asdict(saved), "patch": patch_detail, "replaced": replaced}


@router.get("/api/catalog/tech-tree")
def catalog_tech_tree(
    area: str | None = Query(default=None),
    tier: int | None = Query(default=None),
    mod: str | None = Query(default=None),
    search: str | None = Query(default=None),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    graph = state.get_tech_graph()
    area_lower = area.strip().lower() if area else None
    mod_lower = mod.strip().lower() if mod else None
    search_lower = search.strip().lower() if search else None

    filtered = []
    for node in graph.nodes.values():
        if area_lower and (not node.area or node.area.lower() != area_lower):
            continue
        if tier is not None and node.tier != tier:
            continue
        if mod_lower and node.winner_mod.lower() != mod_lower:
            continue
        if search_lower and (
            search_lower not in node.tech_id.lower()
            and search_lower not in node.name.lower()
            and search_lower not in node.description.lower()
        ):
            continue
        filtered.append(node)

    filtered.sort(key=lambda n: (n.tier if n.tier is not None else 999, n.tech_id))
    return {
        "areas": graph.areas,
        "max_tier": graph.max_tier,
        "total": len(filtered),
        "nodes": [asdict(n) for n in filtered],
    }


@router.get("/api/catalog/tech-tree/{tech_id}")
def catalog_tech_tree_subgraph(
    tech_id: str,
    max_depth: int = Query(default=4, ge=1, le=10),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    graph = state.get_tech_graph()
    if tech_id not in graph.nodes:
        raise HTTPException(status_code=404, detail=f"Technology not found: {tech_id}")
    return get_tech_subgraph(graph, tech_id, max_depth=max_depth)
