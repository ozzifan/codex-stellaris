"""External local mod source-pinning and upstream diff API routes."""

from __future__ import annotations

import zipfile
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterator

from fastapi import APIRouter, Depends, HTTPException

from stellaris_codex.api.deps import _utc_now_iso, _validate_slug_or_400, get_codex_state
from stellaris_codex.api.schemas import (
    CreateExternalPatchRequest,
    ExternalPatchPinEntryRequest,
    PinExternalPatchRequest,
)
from stellaris_codex.api.state import CodexState
from stellaris_codex.index.resolver import WorldIndex, read_layer_bytes, read_layer_lines
from stellaris_codex.index.vfs import DigestCache
from stellaris_codex.patch.external_tracking import (
    ExternalTrackingStoreError,
    TrackedExternalEntry,
    TrackedExternalPatch,
)
from stellaris_codex.patch.source_tracking import (
    MAX_UPSTREAM_TEXT_BYTES,
    _norm_relpath,
    evaluate_source_hash,
    normalize_upstream_text,
    sha256_bytes,
)
from stellaris_codex.patch.staleness import check_entry_staleness
from stellaris_codex.patch.upstream_diff import compute_upstream_diff
from stellaris_codex.patch.workspace import validate_entry_id
from stellaris_codex.playsets.store import _slugify_name as slugify_name

router = APIRouter()

_INELIGIBLE_PREFIXES = ("ugc_", "codex_patch_", "codex_frozen_")


def _is_eligible_local_mod(registry_id: str) -> bool:
    if not registry_id:
        return False
    name = registry_id.removeprefix("mod/")
    return not name.startswith(_INELIGIBLE_PREFIXES)


@contextmanager
def _external_http_errors() -> Iterator[None]:
    try:
        yield
    except HTTPException:
        raise
    except ExternalTrackingStoreError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _resolve_external_entries(
    items: Sequence[ExternalPatchPinEntryRequest],
    world_index: WorldIndex,
    *,
    existing_by_id: Mapping[str, TrackedExternalEntry] | None = None,
    frozen_refs: Mapping[str, str] | None = None,
    fork_upstream_map: Mapping[str, str] | None = None,
    digest_cache: DigestCache | None = None,
) -> tuple[list[TrackedExternalEntry], dict[str, str | None]]:
    prev_map = existing_by_id or {}
    frozen_map = frozen_refs or {}
    fork_map = fork_upstream_map or {}
    layers_by_id = {layer.registry_id: layer for layer in world_index.layers}
    raw_cache: dict[tuple[int, str], bytes] = {}

    seen_ids: set[str] = set()
    entries: list[TrackedExternalEntry] = []
    upstream_texts: dict[str, str | None] = {}
    now = _utc_now_iso()

    for item in items:
        eid = item.entry_id.strip()
        if not eid:
            raise ValueError("entry_id must not be empty.")
        validate_entry_id(eid)
        if eid in seen_ids:
            raise ValueError(f"Duplicate entry_id in request: '{eid}'.")
        seen_ids.add(eid)

        prev = prev_map.get(eid)
        tier = item.tier if item.tier is not None else (prev.tier if prev is not None else "file")
        category = item.category if item.category is not None else (prev.category if prev is not None else "")
        key = item.key if item.key is not None else (prev.key if prev is not None else "")
        rule = item.rule if item.rule is not None else (prev.rule if prev is not None else "LOAD_ORDER")
        source_relpath = (
            item.source_relpath
            if item.source_relpath is not None
            else (prev.source_relpath if prev is not None else "")
        )

        if prev is not None:
            if item.tier is not None and item.tier != prev.tier:
                raise ValueError(f"Cannot change tier for existing entry '{eid}'.")
            if item.category is not None and item.category != prev.category:
                raise ValueError(f"Cannot change category for existing entry '{eid}'.")
            if item.key is not None and item.key != prev.key:
                raise ValueError(f"Cannot change key for existing entry '{eid}'.")
            if item.rule is not None and item.rule != prev.rule:
                raise ValueError(f"Cannot change rule for existing entry '{eid}'.")
            if item.source_relpath is not None and item.source_relpath != prev.source_relpath:
                raise ValueError(f"Cannot change source_relpath for existing entry '{eid}'.")

        if item.mark_new_in_patch:
            if item.source_registry_id is not None and item.source_registry_id.strip():
                raise ValueError(
                    f"Entry '{eid}' cannot set both mark_new_in_patch=true and source_registry_id."
                )
            entries.append(
                TrackedExternalEntry(
                    entry_id=eid,
                    tier=tier,
                    category=category,
                    key=key,
                    rule=rule,
                    source_registry_id="",
                    source_relpath=source_relpath,
                    source_hash="",
                    source_pinned_at=now,
                    source_pin_origin="new_in_patch",
                    source_is_binary=False,
                    source_text_omitted=False,
                    source_frozen_ref="",
                )
            )
            upstream_texts[eid] = None
            continue

        src_id = (item.source_registry_id or "").strip()
        if not src_id:
            raise ValueError(f"Entry '{eid}' requires a non-empty source_registry_id.")
        if not source_relpath.strip():
            raise ValueError(f"Entry '{eid}' requires a non-empty source_relpath.")

        layer = layers_by_id.get(src_id)
        if layer is None:
            fork_id = fork_map.get(src_id)
            if fork_id:
                layer = layers_by_id.get(fork_id)
        if layer is None:
            raise ValueError(f"Source mod '{src_id}' for entry '{eid}' is not in the active playset.")

        norm_rel = _norm_relpath(source_relpath)
        fe = layer.manifest.files.get(norm_rel)
        if fe is None:
            raise ValueError(
                f"Source file '{source_relpath}' for entry '{eid}' was not found in '{layer.registry_id}'."
            )

        hash_result = evaluate_source_hash(tier, key, "", layer, fe, digest_cache)
        if tier == "object" and not hash_result.found:
            raise ValueError(
                f"Source object '{key}' for entry '{eid}' was not found in '{source_relpath}'."
            )

        cache_key = (layer.layer_index, norm_rel)
        if cache_key not in raw_cache:
            try:
                raw_cache[cache_key] = read_layer_bytes(layer, fe.relpath)
            except (OSError, KeyError, zipfile.BadZipFile) as exc:
                raise ValueError(
                    f"Failed to read '{source_relpath}' from '{layer.registry_id}': {exc}"
                ) from exc
        raw_bytes = raw_cache[cache_key]

        if tier == "object":
            src_hash = hash_result.new_hash
            if not src_hash:
                raise ValueError(f"Source digest unavailable for object '{key}' in '{source_relpath}'.")
            is_binary = False
            try:
                obj = hash_result.objects[0]
                sliced = read_layer_lines(layer, fe.relpath, obj.start_line, obj.end_line)
            except (OSError, KeyError, zipfile.BadZipFile) as exc:
                raise ValueError(f"Failed to slice object '{key}' from '{source_relpath}': {exc}") from exc
            norm_text = normalize_upstream_text(sliced)
            if len(norm_text.encode("utf-8")) > MAX_UPSTREAM_TEXT_BYTES:
                up_text: str | None = None
                text_omitted = True
            else:
                up_text = norm_text
                text_omitted = False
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
                up_text = None
                text_omitted = False
            else:
                norm_text = normalize_upstream_text(decoded)
                if len(norm_text.encode("utf-8")) > MAX_UPSTREAM_TEXT_BYTES:
                    up_text = None
                    text_omitted = True
                else:
                    up_text = norm_text
                    text_omitted = False

        entries.append(
            TrackedExternalEntry(
                entry_id=eid,
                tier=tier,
                category=category,
                key=key,
                rule=rule,
                source_registry_id=src_id,
                source_relpath=source_relpath,
                source_hash=src_hash,
                source_pinned_at=now,
                source_pin_origin="manual_live",
                source_is_binary=is_binary,
                source_text_omitted=text_omitted,
                source_frozen_ref=frozen_map.get(layer.registry_id, ""),
            )
        )
        upstream_texts[eid] = up_text

    return entries, upstream_texts


def _serialize_tracked_patch(
    patch: TrackedExternalPatch,
    *,
    installed: bool,
    ready: bool,
    world_index: WorldIndex,
    compat_version: str | None,
    installed_ids: set[str],
    digest_cache: DigestCache,
    fork_upstream_map: dict[str, str],
) -> dict[str, Any]:
    serialized_entries: list[dict[str, Any]] = []
    for entry in patch.entries:
        entry_dict = asdict(entry)
        if ready:
            staleness = check_entry_staleness(
                entry.to_patch_entry(),
                world_index,
                compat_version=compat_version,
                installed_registry_ids=installed_ids,
                digest_cache=digest_cache,
                fork_upstream_map=fork_upstream_map,
            )
            entry_dict["staleness"] = asdict(staleness) if staleness is not None else None
        else:
            entry_dict["staleness"] = None
        serialized_entries.append(entry_dict)
    return {
        "track_id": patch.track_id,
        "registry_id": patch.registry_id,
        "name": patch.name,
        "created_at": patch.created_at,
        "updated_at": patch.updated_at,
        "installed": installed,
        "entries": serialized_entries,
    }


@router.get("/api/external-patches")
def list_external_patches(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    with state._lock:
        descriptor_map = dict(state.descriptor_map)
        active_ps = state.get_active_playset()
        ready = state.has_ready_index() and active_ps is not None
        world_index = state.world_index
        compat_version = state._compat_version()
        digest_cache = state._digest_cache
        if ready and active_ps is not None:
            effective_descriptors, _ = state.effective_descriptors_for_playset(active_ps)
            installed_ids = set(effective_descriptors.keys())
            fork_upstream_map = state.active_fork_upstream_map_for_playset(active_ps)
        else:
            installed_ids = set(descriptor_map.keys())
            fork_upstream_map = {}

    store_error: str | None = None
    tracked_patches: list[TrackedExternalPatch] = []
    try:
        tracked_patches = state.external_patch_store.list_patches()
    except ExternalTrackingStoreError as exc:
        store_error = str(exc)

    tracked_reg_ids = {p.registry_id for p in tracked_patches}
    eligible_mods = [
        {"registry_id": reg_id, "name": desc.name}
        for reg_id, desc in sorted(descriptor_map.items())
        if _is_eligible_local_mod(reg_id) and reg_id not in tracked_reg_ids
    ]
    tracked_payload = [
        _serialize_tracked_patch(
            patch,
            installed=patch.registry_id in descriptor_map,
            ready=ready,
            world_index=world_index,
            compat_version=compat_version,
            installed_ids=installed_ids,
            digest_cache=digest_cache,
            fork_upstream_map=fork_upstream_map,
        )
        for patch in tracked_patches
    ]
    payload: dict[str, Any] = {
        "tracked": tracked_payload,
        "eligible_mods": eligible_mods,
    }
    if store_error is not None:
        payload["store_error"] = store_error
    return payload


@router.post("/api/external-patches")
def create_external_patch(
    req: CreateExternalPatchRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    if state.read_only:
        raise HTTPException(
            status_code=403,
            detail="Tracking external patches is disabled in read-only mode.",
        )
    with _external_http_errors():
        if not req.entries:
            raise HTTPException(
                status_code=400,
                detail="At least one pinned source entry is required to track an external mod.",
            )
        reg_id = req.registry_id.strip()
        if not _is_eligible_local_mod(reg_id):
            raise HTTPException(
                status_code=400,
                detail=f"Mod '{reg_id}' is not an eligible external local mod.",
            )

        with state._lock:
            desc = state.descriptor_map.get(reg_id)
            if desc is None:
                raise HTTPException(
                    status_code=400,
                    detail=f"Mod '{reg_id}' is not installed.",
                )
            world_index = state.world_index
            active_ps = state.get_active_playset()
            frozen_refs = state.active_frozen_refs(active_ps)
            fork_upstream_map = state.active_fork_upstream_map_for_playset(active_ps)
            digest_cache = state._digest_cache
            compat_version = state._compat_version()
            ready = state.has_ready_index() and active_ps is not None
            installed_ids = set(state.descriptor_map.keys())
            if ready and active_ps is not None:
                effective_descriptors, _ = state.effective_descriptors_for_playset(active_ps)
                installed_ids = set(effective_descriptors.keys())

        if req.track_id is not None:
            track_id = _validate_slug_or_400(req.track_id)
        else:
            stem = Path(reg_id.removeprefix("mod/")).stem
            track_id = slugify_name(stem, fallback="external-patch")

        entries, upstream_texts = _resolve_external_entries(
            req.entries,
            world_index,
            frozen_refs=frozen_refs,
            fork_upstream_map=fork_upstream_map,
            digest_cache=digest_cache,
        )
        display_name = (req.name or "").strip() or desc.name or track_id

        with state._lock:
            try:
                existing = state.external_patch_store.get_patch(track_id)
            except FileNotFoundError:
                existing = None
            if existing is not None:
                if existing.registry_id != reg_id:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            f"track_id '{track_id}' is already bound to '{existing.registry_id}', "
                            f"cannot rebind to '{reg_id}'."
                        ),
                    )
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"External mod '{reg_id}' is already tracked under '{track_id}'. "
                        f"Use POST /api/external-patches/{track_id}/pin to add or re-pin entries."
                    ),
                )
            saved = state.external_patch_store.upsert_patch(
                track_id,
                reg_id,
                display_name,
                entries,
                upstream_texts=upstream_texts,
            )

        return {
            "patch": _serialize_tracked_patch(
                saved,
                installed=True,
                ready=ready,
                world_index=world_index,
                compat_version=compat_version,
                installed_ids=installed_ids,
                digest_cache=digest_cache,
                fork_upstream_map=fork_upstream_map,
            )
        }


@router.post("/api/external-patches/reset")
def reset_external_patch_store(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    if state.read_only:
        raise HTTPException(
            status_code=403,
            detail="Resetting the external patch store is disabled in read-only mode.",
        )
    with _external_http_errors(), state._lock:
        dest = state.external_patch_store.quarantine_corrupt_store()
        return {"quarantined_path": str(dest)}


@router.post("/api/external-patches/{track_id}/pin")
def pin_external_patch_entries(
    track_id: str,
    req: PinExternalPatchRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    if state.read_only:
        raise HTTPException(
            status_code=403,
            detail="Pinning external patch entries is disabled in read-only mode.",
        )
    valid_track_id = _validate_slug_or_400(track_id)
    with _external_http_errors():
        if not req.entries:
            raise HTTPException(status_code=400, detail="No pin entries provided.")

        with state._lock:
            existing = state.external_patch_store.get_patch(valid_track_id)
            world_index = state.world_index
            active_ps = state.get_active_playset()
            frozen_refs = state.active_frozen_refs(active_ps)
            fork_upstream_map = state.active_fork_upstream_map_for_playset(active_ps)
            digest_cache = state._digest_cache
            compat_version = state._compat_version()
            ready = state.has_ready_index() and active_ps is not None
            installed_ids = set(state.descriptor_map.keys())
            if ready and active_ps is not None:
                effective_descriptors, _ = state.effective_descriptors_for_playset(active_ps)
                installed_ids = set(effective_descriptors.keys())
            is_installed = existing.registry_id in state.descriptor_map

        existing_by_id = {e.entry_id: e for e in existing.entries}
        entries, upstream_texts = _resolve_external_entries(
            req.entries,
            world_index,
            existing_by_id=existing_by_id,
            frozen_refs=frozen_refs,
            fork_upstream_map=fork_upstream_map,
            digest_cache=digest_cache,
        )

        with state._lock:
            updated = state.external_patch_store.pin_entries(
                valid_track_id,
                entries,
                upstream_texts=upstream_texts,
            )

        return {
            "pinned_count": len(entries),
            "patch": _serialize_tracked_patch(
                updated,
                installed=is_installed,
                ready=ready,
                world_index=world_index,
                compat_version=compat_version,
                installed_ids=installed_ids,
                digest_cache=digest_cache,
                fork_upstream_map=fork_upstream_map,
            ),
        }


@router.get("/api/external-patches/{track_id}/entries/{entry_id}/upstream-diff")
def get_external_patch_entry_upstream_diff(
    track_id: str,
    entry_id: str,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    valid_track_id = _validate_slug_or_400(track_id)
    with _external_http_errors():
        valid_eid = validate_entry_id(entry_id)
        with state._lock:
            patch = state.external_patch_store.get_patch(valid_track_id)
            entry = next((e for e in patch.entries if e.entry_id == valid_eid), None)
            if entry is None:
                raise FileNotFoundError(
                    f"Entry '{valid_eid}' not found in tracked external patch '{valid_track_id}'."
                )
            old_text = state.external_patch_store.read_upstream_text(valid_track_id, valid_eid)
            world_index = state.world_index
            active_ps = state.get_active_playset()
            frozen_refs = state.active_frozen_refs(active_ps)
            fork_upstream_map = state.active_fork_upstream_map_for_playset(active_ps)
            digest_cache = state._digest_cache

        result = compute_upstream_diff(
            entry.to_patch_entry(),
            world_index,
            old_text=old_text,
            fork_upstream_map=fork_upstream_map,
            frozen_refs=frozen_refs,
            digest_cache=digest_cache,
        )
        return asdict(result)


@router.delete("/api/external-patches/{track_id}")
def delete_external_patch(
    track_id: str,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    if state.read_only:
        raise HTTPException(
            status_code=403,
            detail="Deleting external patch tracking is disabled in read-only mode.",
        )
    valid_track_id = _validate_slug_or_400(track_id)
    with _external_http_errors(), state._lock:
        state.external_patch_store.delete_patch(valid_track_id)
        return {"deleted": valid_track_id}
