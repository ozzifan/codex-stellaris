"""Patch workspace, entry CRUD, git history, deploy/undeploy, and tech-layout endpoints."""

from __future__ import annotations

import hashlib
import zipfile
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from stellaris_codex.api.deps import _patch_http_errors, _validate_slug_or_400, get_codex_state
from stellaris_codex.api.schemas import (
    CreatePatchEntryRequest,
    CreatePatchRequest,
    PatchesListResponse,
    ResolveConflictRequest,
    RevertPatchRequest,
    TechLayoutRequest,
    UpdatePatchEntryRequest,
    UpdatePatchRequest,
)
from stellaris_codex.api.state import CodexState
from stellaris_codex.catalog import detect_cycle_from_nodes, rewrite_tech_block
from stellaris_codex.index.resolver import read_layer_bytes, read_layer_lines
from stellaris_codex.index.rules import lookup_folder_rule
from stellaris_codex.patch.deploy import deploy_patch, undeploy_patch
from stellaris_codex.patch.materializer import (
    FilenameSelectionError,
    PatchEntry,
    choose_target_filename,
    extract_referenced_local_vars,
    reject_blocked_object_rule,
)
from stellaris_codex.patch.source_tracking import (
    is_codex_patch_registry_id,
    object_hash_in_layer,
    pick_source_provenance,
    sha256_bytes,
)
from stellaris_codex.patch.staleness import check_entry_staleness
from stellaris_codex.patch.workspace import validate_entry_id
from stellaris_codex.playsets.mod_records import (
    ModRecordsSchemaError,
    ModRecordsUnavailableError,
)

router = APIRouter()
tech_layout_router = APIRouter()


@router.get("/api/patches", response_model=PatchesListResponse)
def list_patches(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    with _patch_http_errors():
        return {"patches": state.workspace.list_patches()}


@router.post("/api/patches")
def create_patch(
    req: CreatePatchRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    supported_version = req.supported_version
    if supported_version is None:
        compat = state._compat_version()
        supported_version = f"{compat}.*" if compat else ""
    with _patch_http_errors(), state._lock:
        return state.workspace.create_patch(
            name=req.name,
            slug=req.slug,
            description=req.description,
            supported_version=supported_version,
            tags=req.tags,
        )


@router.get("/api/patches/history")
def get_patches_history(
    slug: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid_slug = _validate_slug_or_400(slug) if slug is not None else None
    with _patch_http_errors():
        return {"commits": state.workspace.get_history(slug=valid_slug, limit=limit)}


@router.get("/api/patches/history/{sha}/diff")
def get_patch_commit_diff(
    sha: str,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    with _patch_http_errors():
        return {"sha": sha, "diff": state.workspace.get_commit_diff(sha)}


@router.post("/api/patches/history/{sha}/revert")
def revert_patch_commit(
    sha: str,
    req: RevertPatchRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid_slug = _validate_slug_or_400(req.slug) if req.slug is not None else None
    with _patch_http_errors(), state._lock:
        return state.workspace.revert_or_restore(sha, mode=req.mode, slug=valid_slug)


@router.get("/api/patches/{slug}")
def get_patch(slug: str, state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    with _patch_http_errors():
        detail = state.workspace.get_patch(valid)
        with state._lock:
            ready = state.has_ready_index() and state.get_active_playset() is not None
            if ready:
                world_index = state.world_index
                installed_ids = set(state.descriptor_map.keys())
                compat_version = state._compat_version()
                digest_cache = state._digest_cache
        entry_dicts = detail.get("entries", [])
        if not ready:
            for entry_dict in entry_dicts:
                entry_dict["staleness"] = None
            return detail
        entries_by_id = {e.entry_id: e for e in state.workspace.load_entries(valid)}
        for entry_dict in entry_dicts:
            entry = entries_by_id.get(entry_dict["entry_id"])
            if entry is None:
                entry_dict["staleness"] = None
                continue
            result = check_entry_staleness(
                entry,
                world_index,
                compat_version=compat_version,
                installed_registry_ids=installed_ids,
                digest_cache=digest_cache,
            )
            entry_dict["staleness"] = asdict(result) if result is not None else None
        return detail


@router.put("/api/patches/{slug}")
def update_patch(
    slug: str,
    req: UpdatePatchRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    with _patch_http_errors(), state._lock:
        return state.workspace.update_patch_meta(
            valid,
            name=req.name,
            description=req.description,
            supported_version=req.supported_version,
            tags=req.tags,
        )


@router.delete("/api/patches/{slug}")
def delete_patch(
    slug: str,
    undeploy: bool = Query(default=False),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    patch_reg_id = f"mod/codex_patch_{valid}.mod"
    with _patch_http_errors(), state._lock:
        if undeploy:
            if state.paths.user_dir is None:
                raise HTTPException(status_code=400, detail="Stellaris user_dir is not configured.")
            undep = undeploy_patch(
                state.workspace,
                valid,
                state.paths.user_dir,
                state.store,
                state.active_slug,
            )
            state.workspace.delete_patch(valid)
            record_warning: str | None = None
            try:
                state.record_store.delete_mod_and_inbound_links(patch_reg_id)
            except (OSError, ModRecordsSchemaError) as exc:
                record_warning = f"Patch deleted, but failed to clean up mod records: {exc}"
            state._reindex_unlocked(full=False, invalidate_mods=(patch_reg_id,))
            return {
                "deleted": valid,
                **undep,
                **({"warning": record_warning} if record_warning else {}),
            }
        state.workspace.delete_patch(valid)
        record_warning = None
        try:
            state.record_store.delete_mod_and_inbound_links(patch_reg_id)
        except (OSError, ModRecordsSchemaError) as exc:
            record_warning = f"Patch deleted, but failed to clean up mod records: {exc}"
        return {
            "deleted": valid,
            "undeployed": False,
            **({"warning": record_warning} if record_warning else {}),
        }


@router.post("/api/patches/{slug}/resolve-conflict")
def resolve_conflict_to_patch(
    slug: str,
    req: ResolveConflictRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    with _patch_http_errors():
        conflict = next(
            (c for c in state.world_index.conflicts if c.conflict_id == req.conflict_id),
            None,
        )
        if conflict is None:
            raise HTTPException(status_code=404, detail=f"Conflict not found: {req.conflict_id}")

        entry_prov = next(
            (e for e in conflict.timeline if e.layer_index == req.source_layer),
            None,
        )
        if entry_prov is None:
            raise HTTPException(
                status_code=404,
                detail=f"Layer {req.source_layer} does not participate in conflict {req.conflict_id}.",
            )

        layer_input = next(
            (l for l in state.world_index.layers if l.layer_index == req.source_layer),
            None,
        )
        if layer_input is None:
            raise HTTPException(status_code=404, detail=f"Layer not found: {req.source_layer}")

        tier: Literal["file", "object"] = "file" if req.tier_override == "file" else conflict.tier
        rule = "LOAD_ORDER" if tier == "file" else conflict.rule
        existing_basenames = [
            Path(e.relpath.replace("\\", "/")).name for e in conflict.timeline if e.relpath
        ]

        if req.target_filename is not None:
            if tier == "object" and rule.strip().upper() in {"MERGE", "DUPL", "REPLACE_PATH"}:
                raise FilenameSelectionError(
                    status_code=400,
                    reason=(
                        f"Object-level new-file patching is not supported for {rule.strip().upper()} folders "
                        f"({conflict.category}): creating a new file causes duplicate execution / double-firing. "
                        "Use a Tier 1 full-file override instead."
                    ),
                )
            target_filename = req.target_filename
        else:
            target_filename = choose_target_filename(
                rule,
                conflict.category,
                valid,
                existing_basenames,
                source_relpath=entry_prov.relpath,
            )

        raw_bytes = read_layer_bytes(layer_input, entry_prov.relpath)
        is_binary = b"\x00" in raw_bytes
        if not is_binary and tier == "file":
            try:
                raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                is_binary = True

        blob_bytes: bytes | None = None
        local_vars: dict[str, str] = {}
        if is_binary and req.custom_content is None:
            content_kind: Literal["text", "binary"] = "binary"
            blob_bytes = raw_bytes
            content = ""
        else:
            content_kind = "text"
            if req.custom_content is not None:
                content = req.custom_content
            else:
                content = read_layer_lines(
                    layer_input,
                    entry_prov.relpath,
                    entry_prov.start_line,
                    entry_prov.end_line,
                )
            cat_lower = conflict.category.lower()
            if (
                tier == "object"
                and not cat_lower.startswith("common/scripted_variables")
                and not cat_lower.startswith("localisation")
            ):
                if req.custom_content is not None and req.extra_source_layers:
                    entry_by_layer = {e.layer_index: e for e in conflict.timeline}
                    layer_by_idx = {l.layer_index: l for l in state.world_index.layers}
                    for extra_layer in req.extra_source_layers:
                        if extra_layer not in entry_by_layer:
                            raise HTTPException(
                                status_code=400,
                                detail=f"Extra source layer {extra_layer} does not participate in conflict {req.conflict_id}.",
                            )
                    for extra_layer in req.extra_source_layers:
                        if extra_layer == req.source_layer:
                            continue
                        extra_prov = entry_by_layer[extra_layer]
                        extra_layer_input = layer_by_idx.get(extra_layer)
                        if extra_layer_input is None:
                            raise HTTPException(status_code=404, detail=f"Layer not found: {extra_layer}")
                        extra_text = read_layer_bytes(extra_layer_input, extra_prov.relpath).decode(
                            "utf-8-sig", errors="replace"
                        )
                        local_vars.update(extract_referenced_local_vars(extra_text, content))

                full_file_text = raw_bytes.decode("utf-8-sig", errors="replace")
                local_vars.update(extract_referenced_local_vars(full_file_text, content))

        prov = pick_source_provenance(conflict.timeline, req.source_layer)
        if prov is None:
            rec_source_mod = entry_prov.mod_name
            rec_source_relpath = entry_prov.relpath
            source_registry_id = ""
            source_hash = ""
        elif prov.layer_index == entry_prov.layer_index:
            rec_source_mod = entry_prov.mod_name
            rec_source_relpath = entry_prov.relpath
            source_registry_id = prov.registry_id
            source_hash = (
                (entry_prov.normalized_hash or "")
                if tier == "object"
                else sha256_bytes(raw_bytes)
            )
        else:
            rec_source_mod = prov.mod_name
            rec_source_relpath = prov.relpath
            source_registry_id = prov.registry_id
            if tier == "object":
                source_hash = prov.normalized_hash or ""
            else:
                prov_layer = next(
                    (l for l in state.world_index.layers if l.layer_index == prov.layer_index),
                    None,
                )
                source_hash = ""
                if prov_layer is not None:
                    try:
                        source_hash = sha256_bytes(read_layer_bytes(prov_layer, prov.relpath))
                    except (OSError, KeyError, zipfile.BadZipFile):
                        source_hash = ""

        entry_id = validate_entry_id(conflict.conflict_id)
        entry = PatchEntry(
            entry_id=entry_id,
            tier=tier,
            category=conflict.category,
            key=conflict.key,
            rule=rule,
            conflict_id=conflict.conflict_id,
            source_mod=rec_source_mod,
            source_relpath=rec_source_relpath,
            target_filename=target_filename,
            content_kind=content_kind,
            local_vars=local_vars,
            content=content,
            source_registry_id=source_registry_id,
            source_hash=source_hash,
        )
        with state._lock:
            saved = state.workspace.upsert_entry(valid, entry, blob_bytes=blob_bytes)
            patch_detail = state.workspace.get_patch(valid)
            return {"entry": asdict(saved), "patch": patch_detail}


@router.post("/api/patches/{slug}/entries")
def create_patch_entry(
    slug: str,
    req: CreatePatchEntryRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    with _patch_http_errors():
        entry_id = hashlib.sha256(
            f"{req.tier}:{req.category}:{req.key}".encode("utf-8")
        ).hexdigest()[:16]
        if req.tier == "file":
            rule = "LOAD_ORDER"
        elif req.rule is not None:
            rule = req.rule
        else:
            _, spec = lookup_folder_rule(
                f"{req.category.rstrip('/')}/x.txt", compat_version=state._compat_version()
            )
            rule = spec.rule
        if req.target_filename is not None:
            reject_blocked_object_rule(rule, req.category)
            target_filename = req.target_filename
        else:
            target_filename = choose_target_filename(
                rule,
                req.category,
                valid,
                [],
                source_relpath=req.source_relpath,
            )
        entry = PatchEntry(
            entry_id=entry_id,
            tier=req.tier,
            category=req.category,
            key=req.key,
            rule=rule,
            conflict_id=None,
            source_mod=req.source_mod,
            source_relpath=req.source_relpath,
            target_filename=target_filename,
            content_kind="text",
            local_vars=dict(req.local_vars),
            content=req.content,
        )
        with state._lock:
            saved = state.workspace.upsert_entry(valid, entry)
            patch_detail = state.workspace.get_patch(valid)
            return {"entry": asdict(saved), "patch": patch_detail}


@router.put("/api/patches/{slug}/entries/{entry_id}")
def update_patch_entry(
    slug: str,
    entry_id: str,
    req: UpdatePatchEntryRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    with _patch_http_errors(), state._lock:
        valid_eid = validate_entry_id(entry_id)
        entries = state.workspace._load_entries(valid)
        existing = next((e for e in entries if e.entry_id == valid_eid), None)
        if existing is None:
            raise FileNotFoundError(f"Entry '{valid_eid}' not found in patch '{valid}'.")
        if req.rule is not None:
            if existing.tier != "object":
                raise HTTPException(
                    status_code=400,
                    detail="Rule cannot be changed on file-tier patch entries.",
                )
            new_rule = req.rule.strip().upper()
            if new_rule in {"MERGE", "DUPL", "REPLACE_PATH"}:
                raise FilenameSelectionError(
                    status_code=400,
                    reason=(
                        f"Object-level new-file patching is not supported for {new_rule} folders "
                        f"({existing.category}): creating a new file causes duplicate execution / double-firing. "
                        "Use a Tier 1 full-file override instead."
                    ),
                )
            existing.rule = new_rule
            if req.target_filename is None:
                existing_basenames: list[str] = []
                if existing.conflict_id and state.has_ready_index():
                    conflict = next(
                        (
                            c
                            for c in state.world_index.conflicts
                            if c.conflict_id == existing.conflict_id
                        ),
                        None,
                    )
                    if conflict is not None:
                        existing_basenames = [
                            Path(e.relpath.replace("\\", "/")).name
                            for e in conflict.timeline
                            if e.relpath
                        ]
                existing.target_filename = choose_target_filename(
                    existing.rule,
                    existing.category,
                    valid,
                    existing_basenames,
                    source_relpath=existing.source_relpath,
                )
        if req.content is not None:
            existing.content = req.content
        if req.target_filename is not None:
            existing.target_filename = req.target_filename
        if req.local_vars is not None:
            existing.local_vars = dict(req.local_vars)
        saved = state.workspace.upsert_entry(valid, existing)
        patch_detail = state.workspace.get_patch(valid)
        return {"entry": asdict(saved), "patch": patch_detail}


@router.delete("/api/patches/{slug}/entries/{entry_id}")
def delete_patch_entry(
    slug: str,
    entry_id: str,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    with _patch_http_errors(), state._lock:
        deleted = state.workspace.delete_entry(valid, entry_id)
        patch_detail = state.workspace.get_patch(valid)
        return {"deleted": deleted, "slug": valid, "patch": patch_detail}


@router.post("/api/patches/{slug}/deploy")
def deploy_patch_endpoint(
    slug: str,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    if state.paths.user_dir is None:
        raise HTTPException(status_code=400, detail="Stellaris user_dir is not configured.")
    with _patch_http_errors(), state._lock:
        try:
            loaded_records = state.record_store.load()
        except (ModRecordsUnavailableError, ModRecordsSchemaError) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        result = deploy_patch(
            state.workspace,
            valid,
            state.paths.user_dir,
            state.store,
            state.active_slug,
            acyclic_links=loaded_records.acyclic_links,
            descriptors=state.descriptor_map,
        )
        state._reindex_unlocked(full=False, invalidate_mods=(f"mod/codex_patch_{valid}.mod",))
        return {**result, "link_warnings": list(loaded_records.warnings)}


@router.post("/api/patches/{slug}/undeploy")
def undeploy_patch_endpoint(
    slug: str,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    if state.paths.user_dir is None:
        raise HTTPException(status_code=400, detail="Stellaris user_dir is not configured.")
    with _patch_http_errors(), state._lock:
        result = undeploy_patch(
            state.workspace,
            valid,
            state.paths.user_dir,
            state.store,
            state.active_slug,
        )
        state._reindex_unlocked(full=False, invalidate_mods=(f"mod/codex_patch_{valid}.mod",))
        return result


@tech_layout_router.post("/api/patches/{slug}/tech-layout")
def apply_tech_layout(
    slug: str,
    req: TechLayoutRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    if not req.edits:
        raise HTTPException(status_code=400, detail="No tech layout edits provided.")

    graph = state.get_tech_graph()
    with state._lock:
        world_index = state.world_index
        compat_version = state._compat_version()

    # Validate edits & complex prerequisites guard
    for edit in req.edits:
        node = graph.nodes.get(edit.tech_id)
        if node is None or ("common/technology", edit.tech_id) not in world_index.winning_objects:
            raise HTTPException(status_code=404, detail=f"Technology not found: {edit.tech_id}")
        if edit.prerequisites is not None and node.has_complex_prerequisites:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Cannot edit prerequisites for '{edit.tech_id}': complex prerequisite block "
                    "(OR/NOR) must be edited in Patch Builder."
                ),
            )

    # Cycle check reachable from edited techs
    adj: dict[str, list[str]] = {
        tid: list(node.prerequisites) for tid, node in graph.nodes.items()
    }
    for edit in req.edits:
        if edit.prerequisites is not None:
            adj[edit.tech_id] = list(edit.prerequisites)
    cycle = detect_cycle_from_nodes(adj, {edit.tech_id for edit in req.edits})
    if cycle is not None:
        raise HTTPException(
            status_code=400,
            detail=f"Prerequisite cycle detected: {' -> '.join(cycle)}",
        )

    with _patch_http_errors():
        with state._lock:
            existing_patch = state.workspace.get_patch(valid)
        existing_by_id = {e["entry_id"]: e for e in existing_patch.get("entries", [])}
        target_patch_reg_id = f"mod/codex_patch_{valid}.mod"
        layer_by_idx = {l.layer_index: l for l in world_index.layers}
        conflict_by_id = {c.conflict_id: c for c in world_index.conflicts}

        entries_to_upsert: list[PatchEntry] = []
        for edit in req.edits:
            wo = world_index.winning_objects[("common/technology", edit.tech_id)]
            entry_id = hashlib.sha256(
                f"object:common/technology:{edit.tech_id}".encode("utf-8")
            ).hexdigest()[:16]
            existing = existing_by_id.get(entry_id)

            if existing is not None:
                block_text = existing["content"].replace("\r\n", "\n")
                local_vars = dict(existing.get("local_vars") or {})
                source_mod = existing.get("source_mod") or wo.winner_mod
                source_relpath = existing.get("source_relpath") or wo.relpath
                content_relpath = source_relpath
                source_registry_id = existing.get("source_registry_id", "") or ""
                source_hash = existing.get("source_hash", "") or ""
            else:
                layer = layer_by_idx.get(wo.winner_layer)
                if layer is None:
                    raise HTTPException(status_code=404, detail=f"Layer not found: {wo.winner_layer}")
                raw_bytes = read_layer_bytes(layer, wo.relpath)
                block_text = read_layer_lines(
                    layer, wo.relpath, wo.start_line, wo.end_line
                ).replace("\r\n", "\n")
                full_file_text = raw_bytes.decode("utf-8-sig", errors="replace")
                local_vars = extract_referenced_local_vars(full_file_text, block_text)
                content_relpath = wo.relpath
                conflict = conflict_by_id.get(wo.conflict_id) if wo.conflict_id else None
                if conflict is not None:
                    picked = pick_source_provenance(conflict.timeline, wo.winner_layer)
                    if picked is not None:
                        source_mod = picked.mod_name
                        source_relpath = picked.relpath
                        source_registry_id = picked.registry_id
                        source_hash = picked.normalized_hash or ""
                    else:
                        source_mod = wo.winner_mod
                        source_relpath = wo.relpath
                        source_registry_id = ""
                        source_hash = ""
                else:
                    source_mod = wo.winner_mod
                    source_relpath = wo.relpath
                    if not is_codex_patch_registry_id(layer.registry_id):
                        source_registry_id = layer.registry_id
                        source_hash = object_hash_in_layer(
                            layer, wo.relpath, edit.tech_id, wo.start_line
                        )
                    else:
                        source_registry_id = ""
                        source_hash = ""

            updated_block = rewrite_tech_block(
                block_text,
                new_tier=edit.tier,
                new_prerequisites=edit.prerequisites,
            )

            basenames: list[str] = []
            if wo.winner_registry_id != target_patch_reg_id and wo.relpath:
                basenames.append(Path(wo.relpath.replace("\\", "/")).name)
            if wo.conflict_id and wo.conflict_id in conflict_by_id:
                for ev in conflict_by_id[wo.conflict_id].timeline:
                    if ev.relpath and ev.registry_id != target_patch_reg_id:
                        basenames.append(Path(ev.relpath.replace("\\", "/")).name)

            _, rule_spec = lookup_folder_rule(wo.relpath, compat_version=compat_version)
            target_filename = choose_target_filename(
                rule_spec.rule,
                "common/technology",
                valid,
                basenames,
                source_relpath=content_relpath,
            )

            entries_to_upsert.append(
                PatchEntry(
                    entry_id=entry_id,
                    tier="object",
                    category="common/technology",
                    key=edit.tech_id,
                    rule=rule_spec.rule,
                    conflict_id=wo.conflict_id,
                    source_mod=source_mod,
                    source_relpath=source_relpath,
                    target_filename=target_filename,
                    content_kind="text",
                    local_vars=local_vars,
                    content=updated_block,
                    source_registry_id=source_registry_id,
                    source_hash=source_hash,
                )
            )

        commit_msg = (
            f"patch({valid}): apply tech whiteboard layout ({len(entries_to_upsert)} techs)"
        )
        with state._lock:
            saved = state.workspace.upsert_entries_batch(
                valid,
                entries_to_upsert,
                commit_message=commit_msg,
            )
            patch_detail = state.workspace.get_patch(valid)
        return {
            "updated_count": len(saved),
            "entries": [asdict(e) for e in saved],
            "patch": patch_detail,
        }
