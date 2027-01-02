"""Patch workspace, entry CRUD, git history, deploy/undeploy, and tech-layout endpoints."""

from __future__ import annotations

import hashlib
import os
import stat
import zipfile
from dataclasses import asdict
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse

from stellaris_codex.api.deps import (
    _patch_http_errors,
    _utc_now_iso,
    _validate_slug_or_400,
    get_codex_state,
)
from stellaris_codex.api.routers.playsets import (
    _is_text_relpath,
    _is_within_real_root,
    _resolve_mod_descriptor_fail_closed,
)
from stellaris_codex.api.schemas import (
    CreatePatchEntryFromModRequest,
    CreatePatchEntryRequest,
    CreatePatchRequest,
    PatchesListResponse,
    PinSourcesRequest,
    ResolveConflictRequest,
    RevertPatchRequest,
    TechLayoutRequest,
    UpdatePatchEntryRequest,
    UpdatePatchRequest,
)
from stellaris_codex.api.state import CodexState
from stellaris_codex.catalog import detect_cycle_from_nodes, rewrite_tech_block
from stellaris_codex.formats.workshop_sync import _normalize_zip_entry_name
from stellaris_codex.frozen_mods import _long_path
from stellaris_codex.index.cache import is_non_mod_relpath
from stellaris_codex.index.resolver import read_layer_bytes, read_layer_lines
from stellaris_codex.index.rules import lookup_folder_rule
from stellaris_codex.model.types import ModDescriptor
from stellaris_codex.patch.deploy import deploy_patch, undeploy_patch
from stellaris_codex.patch.entry_builder import (
    build_patch_entry_with_upstream,
    conflict_for_object,
    target_filename_for,
)
from stellaris_codex.patch.materializer import (
    FilenameSelectionError,
    PatchEntry,
    _resolve_entry_relpath,
    _validate_safe_relpath,
    choose_target_filename,
    reject_blocked_object_rule,
)
from stellaris_codex.patch.source_tracking import (
    MAX_UPSTREAM_TEXT_BYTES,
    _norm_relpath,
    evaluate_source_hash,
    is_codex_patch_registry_id,
    normalize_upstream_text,
    sha256_bytes,
)
from stellaris_codex.patch.staleness import check_entry_staleness
from stellaris_codex.patch.upstream_diff import compute_upstream_diff, suggest_patch_sources
from stellaris_codex.patch.workspace import SourcePinInput, validate_entry_id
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
            active_ps = state.get_active_playset()
            ready = state.has_ready_index() and active_ps is not None
            if ready:
                world_index = state.world_index
                effective_descriptors, _ = state.effective_descriptors_for_playset(active_ps)
                installed_ids = set(effective_descriptors.keys())
                compat_version = state._compat_version()
                digest_cache = state._digest_cache
                fork_upstream_map = state.active_fork_upstream_map_for_playset(active_ps)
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
                fork_upstream_map=fork_upstream_map,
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
        pinning_playsets = [
            ps.slug
            for ps in state.store.list_playsets()
            if ps.finalized
            and any(
                item.type == "mod" and item.registry_id == patch_reg_id
                for item in ps.items
            )
        ]
        pinning_campaigns: list[str] = []
        campaign_data = state.campaign_store.load()
        for campaign_dir, rec in campaign_data.campaigns.items():
            if patch_reg_id in rec.frozen_refs:
                pinning_campaigns.append(campaign_dir)
        if pinning_playsets or pinning_campaigns:
            parts: list[str] = []
            if pinning_playsets:
                parts.append(f"finalized playset(s): {', '.join(sorted(pinning_playsets))}")
            if pinning_campaigns:
                parts.append(f"campaign record(s): {', '.join(sorted(pinning_campaigns))}")
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Cannot delete patch '{valid}' because '{patch_reg_id}' is pinned by "
                    + " and ".join(parts)
                    + "."
                ),
            )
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
        with state._lock:
            world_index = state.world_index
            frozen_refs = state.active_frozen_refs()
        conflict = next(
            (c for c in world_index.conflicts if c.conflict_id == req.conflict_id),
            None,
        )
        if conflict is None:
            raise HTTPException(status_code=404, detail=f"Conflict not found: {req.conflict_id}")

        entry, blob_bytes, upstream_text = build_patch_entry_with_upstream(
            world_index,
            valid,
            conflict,
            req.source_layer,
            whole_file=req.tier_override == "file",
            custom_content=req.custom_content,
            extra_source_layers=req.extra_source_layers,
            target_filename=req.target_filename,
            frozen_refs=frozen_refs,
        )
        validate_entry_id(entry.entry_id)
        with state._lock:
            replaced = state.workspace.has_entry(valid, entry.entry_id)
            saved = state.workspace.upsert_entry(
                valid,
                entry,
                blob_bytes=blob_bytes,
                upstream_text=upstream_text,
            )
            patch_detail = state.workspace.get_patch(valid)
            return {"entry": asdict(saved), "patch": patch_detail, "replaced": replaced}


@router.post("/api/patches/{slug}/entries")
def create_patch_entry(
    slug: str,
    req: CreatePatchEntryRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    with _patch_http_errors():
        category = req.category.replace("\\", "/").strip("/").lower()
        entry_id = hashlib.sha256(
            f"{req.tier}:{category}:{req.key}".encode("utf-8")
        ).hexdigest()[:16]
        if req.tier == "file":
            rule = "LOAD_ORDER"
        else:
            if req.rule is not None:
                rule = req.rule
            else:
                _, spec = lookup_folder_rule(
                    f"{category}/x.txt", compat_version=state._compat_version()
                )
                rule = spec.rule
            reject_blocked_object_rule(rule, category)
        if req.target_filename is not None:
            target_filename = req.target_filename
        else:
            target_filename = choose_target_filename(
                rule,
                category,
                valid,
                [],
                source_relpath=req.source_relpath,
            )
        entry = PatchEntry(
            entry_id=entry_id,
            tier=req.tier,
            category=category,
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
        if req.tier == "object":
            resolved = _resolve_entry_relpath(entry, valid)
            reject_blocked_object_rule(rule, category, resolved_relpath=resolved)
        with state._lock:
            if state.workspace.has_entry(valid, entry.entry_id):
                raise HTTPException(
                    status_code=409,
                    detail="This object is already in the patch; edit or delete that entry first.",
                )
            saved = state.workspace.upsert_entry(valid, entry)
            patch_detail = state.workspace.get_patch(valid)
            return {"entry": asdict(saved), "patch": patch_detail}


_MAX_WHOLE_FILE_TEXT_BYTES = 32 * 1024 * 1024
_MAX_WHOLE_FILE_BINARY_BYTES = 256 * 1024 * 1024


def _read_mod_file_bytes(desc: ModDescriptor, relpath: str) -> bytes:
    """Read raw bytes of ``relpath`` from a mod's loose directory or archive, rejecting escapes."""
    rel_lower = relpath.lower()
    size_limit = _MAX_WHOLE_FILE_TEXT_BYTES if _is_text_relpath(relpath) else _MAX_WHOLE_FILE_BINARY_BYTES
    limit_label = "text" if _is_text_relpath(relpath) else "binary"
    if desc.archive:
        try:
            with zipfile.ZipFile(_long_path(desc.archive), "r") as zf:
                match = next(
                    (
                        info
                        for info in zf.infolist()
                        if not info.is_dir()
                        and _normalize_zip_entry_name(info.filename).lower() == rel_lower
                    ),
                    None,
                )
                if match is None:
                    raise HTTPException(
                        status_code=404,
                        detail=f"File '{relpath}' not found in archive '{desc.archive}'.",
                    )
                if stat.S_ISLNK(match.external_attr >> 16):
                    raise HTTPException(
                        status_code=400,
                        detail=f"Refusing to read symlink entry '{relpath}' from archive.",
                    )
                if match.file_size > size_limit:
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            f"File '{relpath}' is {match.file_size} bytes, which exceeds the "
                            f"{size_limit // (1024 * 1024)} MB {limit_label} limit."
                        ),
                    )
                return zf.read(match)
        except HTTPException:
            raise
        except (zipfile.BadZipFile, OSError, RuntimeError, EOFError) as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Failed to read '{relpath}' from archive '{desc.archive}': {exc}",
            ) from exc

    if desc.path is None:
        raise HTTPException(
            status_code=404,
            detail=f"Mod '{desc.registry_id}' has no readable directory or archive.",
        )
    root_lp = _long_path(desc.path)
    root_real = os.path.realpath(root_lp)
    target_path = desc.path.joinpath(*relpath.split("/"))
    target_lp = _long_path(target_path)
    target_real = os.path.realpath(target_lp)
    if not _is_within_real_root(target_real, root_real):
        raise HTTPException(
            status_code=400,
            detail=f"Refusing to read '{relpath}': path resolves outside mod root.",
        )
    if not os.path.isfile(target_lp):
        raise HTTPException(
            status_code=404,
            detail=f"File '{relpath}' not found in mod '{desc.registry_id}'.",
        )
    try:
        file_size = os.stat(target_lp).st_size
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to stat '{relpath}' in mod '{desc.registry_id}': {exc}",
        ) from exc
    if file_size > size_limit:
        raise HTTPException(
            status_code=400,
            detail=(
                f"File '{relpath}' is {file_size} bytes, which exceeds the "
                f"{size_limit // (1024 * 1024)} MB {limit_label} limit."
            ),
        )
    try:
        with open(target_lp, "rb") as fh:
            return fh.read()
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to read '{relpath}' in mod '{desc.registry_id}': {exc}",
        ) from exc


@router.post("/api/patches/{slug}/entries/from-mod")
def create_patch_entry_from_mod(
    slug: str,
    req: CreatePatchEntryFromModRequest,
    state: CodexState = Depends(get_codex_state),
) -> Any:
    if state.read_only:
        raise HTTPException(
            status_code=403,
            detail="Creating patch entries is disabled in read-only mode.",
        )
    valid = _validate_slug_or_400(slug)
    try:
        relpath = _validate_safe_relpath(req.source_relpath)
    except FilenameSelectionError as exc:
        raise HTTPException(status_code=400, detail=exc.reason) from exc
    if is_non_mod_relpath(relpath):
        raise HTTPException(
            status_code=400,
            detail=f"Path '{relpath}' is outside the Stellaris mod VFS and cannot be copied into a patch.",
        )

    source_reg_id = req.source_registry_id.strip()
    desc, is_active_layer = _resolve_mod_descriptor_fail_closed(state, source_reg_id)
    raw_bytes = _read_mod_file_bytes(desc, relpath)

    # Strict UTF-8 check (no CP1252 fallback); NUL bytes or invalid UTF-8 are stored verbatim as binary.
    if b"\x00" in raw_bytes:
        decoded_text = ""
        content_kind: Literal["text", "binary"] = "binary"
    else:
        try:
            decoded_text = raw_bytes.decode("utf-8", errors="strict")
            content_kind = "text"
        except UnicodeDecodeError:
            decoded_text = ""
            content_kind = "binary"

    if content_kind == "text" and len(raw_bytes) > _MAX_WHOLE_FILE_TEXT_BYTES:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Text file '{relpath}' is {len(raw_bytes)} bytes, which exceeds the "
                f"{_MAX_WHOLE_FILE_TEXT_BYTES // (1024 * 1024)} MB limit."
            ),
        )
    if content_kind == "binary" and len(raw_bytes) > _MAX_WHOLE_FILE_BINARY_BYTES:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Binary file '{relpath}' is {len(raw_bytes)} bytes, which exceeds the "
                f"{_MAX_WHOLE_FILE_BINARY_BYTES // (1024 * 1024)} MB limit."
            ),
        )

    category = relpath.rsplit("/", 1)[0].lower() if "/" in relpath else ""
    key = relpath.lower()
    entry_id = hashlib.sha256(f"file:{category}:{key}".encode("utf-8")).hexdigest()[:16]

    tracked_source_reg = source_reg_id if is_active_layer else ""
    tracked_source_hash = hashlib.sha256(raw_bytes).hexdigest() if is_active_layer else ""
    source_pin_origin = ""
    source_pinned_at = ""
    source_is_binary = False
    source_text_omitted = False
    source_frozen_ref = ""
    upstream_text: str | None = None

    if is_active_layer:
        with state._lock:
            frozen_refs = state.active_frozen_refs()
        source_pin_origin = "creation"
        source_pinned_at = _utc_now_iso()
        source_is_binary = content_kind == "binary"
        source_frozen_ref = frozen_refs.get(source_reg_id, "")
        if content_kind == "text":
            norm_up = normalize_upstream_text(decoded_text)
            if len(norm_up.encode("utf-8")) > MAX_UPSTREAM_TEXT_BYTES:
                source_text_omitted = True
                upstream_text = None
            else:
                upstream_text = norm_up

    with _patch_http_errors(), state._lock:
        existing_entries = state.workspace.load_entries(valid)
        rel_lower = relpath.lower()
        match = next(
            (
                e
                for e in existing_entries
                if e.tier == "file" and _resolve_entry_relpath(e, valid).lower() == rel_lower
            ),
            None,
        )
        if match is not None and not req.replace:
            return JSONResponse(
                status_code=409,
                content={
                    "detail": (
                        f"File '{relpath}' is already in patch '{valid}'. "
                        "Pass replace=true to overwrite existing edits."
                    ),
                    "code": "entry_exists",
                    "existing_entry_id": match.entry_id,
                },
            )

        effective_entry_id = match.entry_id if match is not None else entry_id
        entry = PatchEntry(
            entry_id=effective_entry_id,
            tier="file",
            category=category,
            key=key,
            rule="LOAD_ORDER",
            conflict_id=match.conflict_id if match is not None else None,
            source_mod=desc.name,
            source_relpath=relpath,
            target_filename=relpath,
            content_kind=content_kind,
            content=decoded_text if content_kind == "text" else "",
            source_registry_id=tracked_source_reg,
            source_hash=tracked_source_hash,
            source_pinned_at=source_pinned_at,
            source_pin_origin=source_pin_origin,
            source_is_binary=source_is_binary,
            source_text_omitted=source_text_omitted,
            source_frozen_ref=source_frozen_ref,
        )
        saved = state.workspace.upsert_entry(
            valid,
            entry,
            blob_bytes=raw_bytes if content_kind == "binary" else None,
            upstream_text=upstream_text,
            clear_source_pin=not is_active_layer,
        )
        patch_detail = state.workspace.get_patch(valid)
        return {"entry": asdict(saved), "patch": patch_detail, "replaced": match is not None}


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
        previous_relpath: str | None = None
        if existing.tier == "object" and existing.target_filename.strip():
            previous_relpath = _resolve_entry_relpath(existing, valid)
        if req.rule is not None:
            if existing.tier != "object":
                raise HTTPException(
                    status_code=400,
                    detail="Rule cannot be changed on file-tier patch entries.",
                )
            reject_blocked_object_rule(req.rule, existing.category)
            existing.rule = req.rule.strip().upper()
            if req.target_filename is None:
                conflict = None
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
                    existing.target_filename = target_filename_for(
                        valid, conflict, existing.rule, existing.source_relpath
                    )
                else:
                    existing.target_filename = choose_target_filename(
                        existing.rule,
                        existing.category,
                        valid,
                        [],
                        source_relpath=existing.source_relpath,
                    )
        if req.content is not None:
            existing.content = req.content
        if req.target_filename is not None:
            existing.target_filename = req.target_filename
        if req.local_vars is not None:
            existing.local_vars = dict(req.local_vars)
        if existing.tier == "object":
            if req.rule is not None:
                resolved = _resolve_entry_relpath(existing, valid)
                reject_blocked_object_rule(
                    existing.rule, existing.category, resolved_relpath=resolved
                )
            elif req.target_filename is not None:
                resolved = _resolve_entry_relpath(existing, valid)
                if resolved != previous_relpath:
                    reject_blocked_object_rule(
                        existing.rule, existing.category, resolved_relpath=resolved
                    )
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


@router.get("/api/patches/{slug}/pin-sources/preview")
def preview_pin_sources(
    slug: str,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    with _patch_http_errors():
        with state._lock:
            state.workspace._load_meta(valid)
            world_index = state.world_index
            active_ps = state.get_active_playset()
            frozen_refs = state.active_frozen_refs(active_ps)
            acyclic_links, _ = state.load_acyclic_links_safe()
            patch_link_targets = set(acyclic_links.get(f"mod/codex_patch_{valid}.mod", ()))
            entries = state.workspace.load_entries(valid)

        suggestions = suggest_patch_sources(
            entries,
            world_index,
            frozen_refs=frozen_refs,
            patch_link_targets=patch_link_targets,
        )
        available_sources = [
            {
                "registry_id": layer.registry_id,
                "mod_name": layer.mod_name,
                "is_frozen": bool(frozen_refs.get(layer.registry_id)),
                "frozen_ref": frozen_refs.get(layer.registry_id, ""),
            }
            for layer in world_index.layers
            if not is_codex_patch_registry_id(layer.registry_id)
        ]
        return {
            "slug": valid,
            "untracked_count": len(suggestions.untracked),
            "new_in_patch_count": len(suggestions.new_in_patch),
            "untracked": [s.to_dict() for s in suggestions.untracked],
            "new_in_patch": [s.to_dict() for s in suggestions.new_in_patch],
            "grouped_by_source": {k: list(v) for k, v in suggestions.grouped_by_source.items()},
            "available_sources": available_sources,
        }


@router.post("/api/patches/{slug}/pin-sources")
def pin_patch_sources(
    slug: str,
    req: PinSourcesRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    if state.read_only:
        raise HTTPException(
            status_code=403,
            detail="Pinning patch sources is disabled in read-only mode.",
        )
    valid = _validate_slug_or_400(slug)
    with _patch_http_errors():
        if not req.pins:
            raise HTTPException(status_code=400, detail="No pin entries provided.")

        seen_ids: set[str] = set()
        dup_ids: list[str] = []
        for item in req.pins:
            eid = item.entry_id.strip()
            if not eid:
                raise HTTPException(status_code=400, detail="entry_id must not be empty.")
            validate_entry_id(eid)
            if eid in seen_ids:
                dup_ids.append(eid)
            seen_ids.add(eid)
            if item.source_registry_id is not None and not item.source_registry_id.strip():
                raise HTTPException(
                    status_code=400,
                    detail=f"source_registry_id must not be empty for entry '{eid}'.",
                )
            if item.mark_new_in_patch and item.source_registry_id is not None:
                raise HTTPException(
                    status_code=400,
                    detail=f"Entry '{eid}' cannot set both mark_new_in_patch=true and source_registry_id.",
                )
            if not item.mark_new_in_patch and item.source_registry_id is None:
                raise HTTPException(
                    status_code=400,
                    detail=f"Entry '{eid}' requires source_registry_id when mark_new_in_patch is false.",
                )
        if dup_ids:
            raise HTTPException(
                status_code=400,
                detail=f"Duplicate entry_id(s) in pin request: {', '.join(sorted(set(dup_ids)))}",
            )

        with state._lock:
            state.workspace._load_meta(valid)
            entries_by_id = {e.entry_id: e for e in state.workspace.load_entries(valid)}
            world_index = state.world_index
            active_ps = state.get_active_playset()
            frozen_refs = state.active_frozen_refs(active_ps)
            fork_upstream_map = state.active_fork_upstream_map_for_playset(active_ps)
            digest_cache = state._digest_cache

        unknown_ids = [item.entry_id.strip() for item in req.pins if item.entry_id.strip() not in entries_by_id]
        if unknown_ids:
            raise HTTPException(
                status_code=404,
                detail=f"Entry(ies) not found in patch '{valid}': {', '.join(unknown_ids)}",
            )

        layers_by_id = {layer.registry_id: layer for layer in world_index.layers}
        raw_cache: dict[tuple[int, str], bytes] = {}
        failing_ids: list[str] = []
        failing_reasons: list[str] = []
        pin_inputs: list[SourcePinInput] = []
        now = _utc_now_iso()

        for item in req.pins:
            eid = item.entry_id.strip()
            entry = entries_by_id[eid]
            if item.mark_new_in_patch:
                pin_inputs.append(
                    SourcePinInput(
                        entry_id=eid,
                        source_pin_origin="new_in_patch",
                        source_pinned_at=now,
                    )
                )
                continue

            src_id = (item.source_registry_id or "").strip()
            layer = layers_by_id.get(src_id)
            if layer is None:
                fork_id = fork_upstream_map.get(src_id)
                if fork_id:
                    layer = layers_by_id.get(fork_id)
            if layer is None:
                failing_ids.append(eid)
                failing_reasons.append(f"{eid}: source layer '{src_id}' is not active")
                continue

            norm_rel = _norm_relpath(entry.source_relpath)
            fe = layer.manifest.files.get(norm_rel)
            if fe is None:
                failing_ids.append(eid)
                failing_reasons.append(
                    f"{eid}: source file '{entry.source_relpath}' not found in '{layer.registry_id}'"
                )
                continue

            hash_result = evaluate_source_hash(
                entry.tier,
                entry.key,
                "",
                layer,
                fe,
                digest_cache,
            )
            if entry.tier == "object" and not hash_result.found:
                failing_ids.append(eid)
                failing_reasons.append(
                    f"{eid}: object '{entry.key}' not found in '{entry.source_relpath}'"
                )
                continue

            cache_key = (layer.layer_index, norm_rel)
            if cache_key not in raw_cache:
                try:
                    raw_cache[cache_key] = read_layer_bytes(layer, fe.relpath)
                except (OSError, KeyError, zipfile.BadZipFile) as exc:
                    failing_ids.append(eid)
                    failing_reasons.append(f"{eid}: failed to read '{entry.source_relpath}' ({exc})")
                    continue
            raw_bytes = raw_cache[cache_key]

            if entry.tier == "object":
                src_hash = hash_result.new_hash
                if not src_hash:
                    failing_ids.append(eid)
                    failing_reasons.append(f"{eid}: source digest unavailable for '{entry.key}'")
                    continue
                is_binary = False
                try:
                    obj = hash_result.objects[0]
                    sliced = read_layer_lines(layer, fe.relpath, obj.start_line, obj.end_line)
                except (OSError, KeyError, zipfile.BadZipFile) as exc:
                    failing_ids.append(eid)
                    failing_reasons.append(f"{eid}: failed to slice '{entry.key}' ({exc})")
                    continue
                norm_text = normalize_upstream_text(sliced)
                if len(norm_text.encode("utf-8")) > MAX_UPSTREAM_TEXT_BYTES:
                    upstream_text: str | None = None
                    source_text_omitted = True
                else:
                    upstream_text = norm_text
                    source_text_omitted = False
            else:
                src_hash = sha256_bytes(raw_bytes)
                is_binary = b"\x00" in raw_bytes
                if not is_binary:
                    try:
                        decoded = raw_bytes.decode("utf-8")
                    except UnicodeDecodeError:
                        is_binary = True
                        decoded = ""
                else:
                    decoded = ""
                if is_binary:
                    upstream_text = None
                    source_text_omitted = False
                else:
                    norm_text = normalize_upstream_text(decoded)
                    if len(norm_text.encode("utf-8")) > MAX_UPSTREAM_TEXT_BYTES:
                        upstream_text = None
                        source_text_omitted = True
                    else:
                        upstream_text = norm_text
                        source_text_omitted = False

            pin_inputs.append(
                SourcePinInput(
                    entry_id=eid,
                    source_registry_id=src_id,
                    source_hash=src_hash,
                    upstream_text=upstream_text,
                    source_pin_origin="manual_live",
                    source_pinned_at=now,
                    source_is_binary=is_binary,
                    source_text_omitted=source_text_omitted,
                    source_frozen_ref=frozen_refs.get(layer.registry_id, ""),
                )
            )

        if failing_ids:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Cannot pin sources; failing entry_id(s): {', '.join(failing_ids)}. "
                    + "; ".join(failing_reasons)
                ),
            )

        with state._lock:
            state.workspace.pin_entry_sources(valid, pin_inputs)
            patch_detail = state.workspace.get_patch(valid)
        return {"pinned_count": len(pin_inputs), "patch": patch_detail}


@router.get("/api/patches/{slug}/entries/{entry_id}/upstream-diff")
def get_patch_entry_upstream_diff(
    slug: str,
    entry_id: str,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid = _validate_slug_or_400(slug)
    with _patch_http_errors():
        valid_eid = validate_entry_id(entry_id)
        with state._lock:
            state.workspace._load_meta(valid)
            entries = state.workspace.load_entries(valid)
            entry = next((e for e in entries if e.entry_id == valid_eid), None)
            if entry is None:
                raise FileNotFoundError(f"Entry '{valid_eid}' not found in patch '{valid}'.")
            old_text = state.workspace.read_upstream_text(valid, valid_eid)
            world_index = state.world_index
            active_ps = state.get_active_playset()
            frozen_refs = state.active_frozen_refs(active_ps)
            fork_upstream_map = state.active_fork_upstream_map_for_playset(active_ps)
            digest_cache = state._digest_cache

        result = compute_upstream_diff(
            entry,
            world_index,
            old_text=old_text,
            fork_upstream_map=fork_upstream_map,
            frozen_refs=frozen_refs,
            digest_cache=digest_cache,
        )
        return asdict(result)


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
        frozen_refs = state.active_frozen_refs()

    # Validate edits & complex prerequisites guard
    seen_tech_ids: set[str] = set()
    for edit in req.edits:
        if edit.tech_id in seen_tech_ids:
            raise HTTPException(
                status_code=400,
                detail=f"Duplicate tech_id '{edit.tech_id}' in edits.",
            )
        seen_tech_ids.add(edit.tech_id)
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

        entries_to_upsert: list[PatchEntry] = []
        upstream_texts: dict[str, str | None] = {}
        for edit in req.edits:
            wo = world_index.winning_objects[("common/technology", edit.tech_id)]
            conflict = conflict_for_object(world_index, wo, compat_version)
            existing = existing_by_id.get(conflict.conflict_id)
            if existing is not None and existing["tier"] == "file":
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"'{edit.tech_id}' is part of a full-file override in this patch. "
                        "Edit that entry in Patch Builder, or delete it first."
                    ),
                )
            if existing is not None:
                entry = PatchEntry(**existing)
                entry.content = entry.content.replace("\r\n", "\n")
                entry.source_mod = entry.source_mod or wo.winner_mod
                entry.source_relpath = entry.source_relpath or wo.relpath
                entry.rule = conflict.rule
                entry.target_filename = target_filename_for(
                    valid, conflict, entry.rule, entry.source_relpath
                )
            else:
                entry, _, up_text = build_patch_entry_with_upstream(
                    world_index, valid, conflict, frozen_refs=frozen_refs
                )
                upstream_texts[entry.entry_id] = up_text
            entry.conflict_id = wo.conflict_id
            entry.content = rewrite_tech_block(
                entry.content,
                new_tier=edit.tier,
                new_prerequisites=edit.prerequisites,
            )
            entries_to_upsert.append(entry)

        commit_msg = (
            f"patch({valid}): apply tech whiteboard layout ({len(entries_to_upsert)} techs)"
        )
        with state._lock:
            saved = state.workspace.upsert_entries_batch(
                valid,
                entries_to_upsert,
                commit_message=commit_msg,
                upstream_texts=upstream_texts,
            )
            patch_detail = state.workspace.get_patch(valid)
        return {
            "updated_count": len(saved),
            "entries": [asdict(e) for e in saved],
            "patch": patch_detail,
        }
