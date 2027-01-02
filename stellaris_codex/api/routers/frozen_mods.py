"""Frozen mod store and playset finalize/unfinalize API endpoints."""

from __future__ import annotations

import os
import re
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from stellaris_codex import backups
from stellaris_codex.api.deps import _utc_now_iso, _validate_slug_or_400, get_codex_state, resolve_paradox_status_fn
from stellaris_codex.api.routers.backups import _open_folder
from stellaris_codex.api.routers.system import _LOOPBACK_CLIENTS
from stellaris_codex.api.schemas import FrozenModsLocationRequest
from stellaris_codex.api.state import CodexState
from stellaris_codex.frozen_mods import (
    FrozenModChangedError,
    FrozenModError,
    FrozenModLocationError,
    FrozenModReferencedError,
    check_frozen_location_rules,
    collect_frozen_references,
    default_frozen_root,
    delete_frozen_version,
    expected_store_key_for_registry_id,
    freeze_version,
    list_frozen_versions,
    load_frozen_settings,
    resolve_descriptors_for_playset,
    resolve_frozen_root,
    save_frozen_settings,
    store_has_snapshots,
    validate_digest,
    validate_store_key,
)
from stellaris_codex.model.types import ModDescriptor, PlaysetItem
from stellaris_codex.playsets.store import _finalized_mod_signature

router = APIRouter()

_frozen_op_lock = threading.Lock()
_progress_lock = threading.Lock()
_finalize_progress: dict[str, Any] = {
    "active": False,
    "slug": None,
    "done_mods": 0,
    "total_mods": 0,
    "done_bytes": 0,
    "total_bytes": 0,
    "current_mod": None,
}


def _set_progress(**updates: Any) -> None:
    with _progress_lock:
        _finalize_progress.update(updates)


def _add_progress_bytes(delta: int, current_mod: str | None = None) -> None:
    with _progress_lock:
        _finalize_progress["done_bytes"] += delta
        if current_mod is not None:
            _finalize_progress["current_mod"] = current_mod


def _require_writable(state: CodexState) -> None:
    if state.read_only:
        raise HTTPException(
            status_code=403,
            detail="Codex is running read-only, so it cannot modify frozen mods or finalize playsets.",
        )


def _require_loopback_client(request: Request) -> None:
    client = request.client
    if client is None or not client.host or client.host.lower() not in _LOOPBACK_CLIENTS:
        raise HTTPException(
            status_code=403,
            detail="The frozen mods folder can only be opened from this computer.",
        )


def _estimate_source_bytes(source_path: Path) -> int:
    try:
        if source_path.is_file():
            return source_path.stat().st_size
        total = 0
        for root, _dirs, files in os.walk(source_path):
            for name in files:
                try:
                    total += os.stat(os.path.join(root, name), follow_symlinks=False).st_size
                except OSError:
                    continue
        return total
    except OSError:
        return 0


def _unavailable_folder_detail(data_root: Path, notice: str) -> str:
    custom = load_frozen_settings(data_root)
    if custom is not None:
        return f"The saved frozen mods folder ({custom}) is unavailable. {notice}"
    return notice


@router.get("/api/frozen-mods")
def get_frozen_mods(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    store_root, notice = resolve_frozen_root(state.data_root)
    default_root = default_frozen_root(state.data_root)
    custom = load_frozen_settings(state.data_root)
    is_custom = custom is not None

    ref_report = None
    references_error: str | None = None
    try:
        ref_report = collect_frozen_references(state.data_root, user_dir=state.paths.user_dir)
    except (FrozenModReferencedError, OSError) as exc:
        references_error = str(exc)

    versions, total_uncompressed_bytes, total_unique_bytes = list_frozen_versions(
        store_root,
        ref_report=ref_report,
        sweep=not state.read_only,
    )
    blocked_apply = bool(resolve_paradox_status_fn()().get("blocked_apply", False))
    refs_map = ref_report.references if ref_report is not None else {}

    serialized = [
        {
            "store_key": v.store_key,
            "kind": v.kind,
            "digest": v.digest,
            "frozen_ref": v.frozen_ref,
            "mod_name": v.mod_name,
            "mod_version": v.mod_version,
            "supported_version": v.supported_version,
            "captured_at": v.captured_at,
            "is_archive": v.is_archive,
            "archive_name": v.archive_name,
            "file_count": v.file_count,
            "total_bytes": v.total_bytes,
            "unique_bytes": v.unique_bytes,
            "snapshot_dir": str(v.snapshot_dir),
            "exists_on_disk": v.exists_on_disk,
            "references": list(refs_map.get(v.frozen_ref, [])),
        }
        for v in versions
    ]
    return {
        "location": str(store_root),
        "default_location": str(default_root),
        "is_custom": is_custom,
        "notice": notice,
        "total_uncompressed_bytes": total_uncompressed_bytes,
        "total_unique_bytes": total_unique_bytes,
        "versions": serialized,
        "blocked_apply": blocked_apply,
        "references_error": references_error,
    }


@router.get("/api/frozen-mods/progress")
def get_frozen_mods_progress() -> dict[str, Any]:
    with _progress_lock:
        return dict(_finalize_progress)


@router.put("/api/frozen-mods/location")
def set_frozen_mods_location(
    req: FrozenModsLocationRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    _require_writable(state)
    if not _frozen_op_lock.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="Another frozen mod operation is currently in progress. Please try again.",
        )
    try:
        store_root, notice = resolve_frozen_root(state.data_root)
        if notice is not None:
            raise HTTPException(
                status_code=409,
                detail=_unavailable_folder_detail(state.data_root, notice),
            )
        if store_has_snapshots(store_root):
            raise HTTPException(
                status_code=409,
                detail="Cannot change the frozen mods folder while it contains snapshots.",
            )

        new_location: Path | None = None
        if req.path is not None and req.path.strip():
            try:
                new_location = check_frozen_location_rules(
                    Path(req.path.strip()),
                    data_root=state.data_root,
                    game_dir=state.paths.game_dir,
                    user_dir=state.paths.user_dir,
                    workshop_dir=state.paths.workshop_dir,
                )
            except (FrozenModLocationError, backups.BackupLocationError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        try:
            save_frozen_settings(state.data_root, new_location)
        except OSError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Could not save frozen mods folder setting: {exc}",
            ) from exc

        updated_root, updated_notice = resolve_frozen_root(state.data_root)
        default_root = default_frozen_root(state.data_root)
        return {
            "location": str(updated_root),
            "default_location": str(default_root),
            "is_custom": load_frozen_settings(state.data_root) is not None,
            "notice": updated_notice,
        }
    finally:
        _frozen_op_lock.release()


@router.post("/api/frozen-mods/open")
def open_frozen_mods_folder(
    request: Request,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    _require_loopback_client(request)
    store_root, _notice = resolve_frozen_root(state.data_root)
    try:
        store_root.mkdir(parents=True, exist_ok=True)
        _open_folder(store_root)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not open {store_root}: {exc}") from exc
    return {"opened": str(store_root)}


@router.delete("/api/frozen-mods/{store_key}/{digest}")
def delete_frozen_mod_version(
    store_key: str,
    digest: str,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    _require_writable(state)
    try:
        validate_store_key(store_key)
        validate_digest(digest)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not _frozen_op_lock.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="Another frozen mod operation is currently in progress. Please try again.",
        )
    try:
        store_root, _notice = resolve_frozen_root(state.data_root)
        blocked_apply = bool(resolve_paradox_status_fn()().get("blocked_apply", False))
        snapshot_dir = store_root / store_key / digest
        if not snapshot_dir.is_dir():
            raise HTTPException(
                status_code=404,
                detail=f"Frozen mod version not found: {store_key}/{digest}",
            )
        try:
            delete_frozen_version(
                store_root,
                store_key,
                digest,
                user_dir=state.paths.user_dir,
                data_root=state.data_root,
                blocked_apply=blocked_apply,
            )
        except FrozenModReferencedError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except FrozenModError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Could not delete frozen mod version {store_key}/{digest}: {exc}",
            ) from exc
        return {"deleted": f"{store_key}/{digest}"}
    finally:
        _frozen_op_lock.release()


def _warning_mentions_token(warning: str, token: str) -> bool:
    if not token:
        return False
    pattern = rf"(?<![A-Za-z0-9_./-]){re.escape(token)}(?![A-Za-z0-9_./-])"
    return re.search(pattern, warning) is not None


@router.post("/api/playsets/{slug}/finalize")
def finalize_playset(
    slug: str,
    dry_run: bool = Query(False),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    _require_writable(state)
    valid = _validate_slug_or_400(slug)

    with state._lock:
        try:
            ps = state.store.get_playset(valid)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=f"Playset not found: {valid}") from exc
        snapshotted_items = [PlaysetItem(**asdict(item)) for item in ps.items]
        live_descriptors = dict(state.descriptor_map)
        installed_gv = state.paths.game_version
        user_dir = state.paths.user_dir
        compat_version = state._compat_version()
        store_root, notice = resolve_frozen_root(state.data_root)

    if notice is not None:
        raise HTTPException(
            status_code=409,
            detail=_unavailable_folder_detail(state.data_root, notice),
        )

    missing_mods: list[dict[str, Any]] = []
    to_freeze: list[tuple[str, str, str, ModDescriptor, Path]] = []
    already_frozen = 0
    estimated_bytes = 0

    has_pinned = any(
        item.type == "mod" and item.enabled and item.registry_id and item.frozen_ref
        for item in snapshotted_items
    )
    resolved_map: dict[str, ModDescriptor] = {}
    frozen_warnings: list[str] = []
    if has_pinned:
        resolved_map, frozen_warnings = resolve_descriptors_for_playset(
            ps,
            live_descriptors,
            store_root,
            compat_version=compat_version,
        )

    for item in snapshotted_items:
        if item.type != "mod" or not item.enabled or not item.registry_id:
            continue
        reg_id = item.registry_id
        store_key = expected_store_key_for_registry_id(reg_id)
        if store_key is None:
            continue

        if item.frozen_ref:
            item_warnings = [
                w
                for w in frozen_warnings
                if _warning_mentions_token(w, reg_id)
                or _warning_mentions_token(w, item.frozen_ref)
            ]
            if reg_id not in resolved_map or item_warnings:
                reason = (
                    item_warnings[0]
                    if item_warnings
                    else f"Frozen snapshot missing or invalid for {reg_id} ({item.frozen_ref})."
                )
                desc = live_descriptors.get(reg_id)
                missing_mods.append(
                    {
                        "registry_id": reg_id,
                        "name": desc.name if desc is not None else reg_id,
                        "frozen_ref": item.frozen_ref,
                        "reason": reason,
                    }
                )
            else:
                already_frozen += 1
            continue

        desc = live_descriptors.get(reg_id)
        if desc is None:
            missing_mods.append(
                {
                    "registry_id": reg_id,
                    "name": reg_id,
                    "reason": f"Descriptor not found on disk for {reg_id}.",
                }
            )
            continue

        source_path = desc.archive if desc.archive is not None else desc.path
        if source_path is None or not source_path.exists():
            missing_mods.append(
                {
                    "registry_id": reg_id,
                    "name": desc.name,
                    "reason": f"Mod files not found on disk for {desc.name} ({reg_id}).",
                }
            )
            continue

        kind, _ = validate_store_key(store_key)
        estimated_bytes += _estimate_source_bytes(source_path)
        to_freeze.append((reg_id, kind, store_key, desc, source_path))

    if dry_run:
        return {
            "mods_to_freeze": len(to_freeze),
            "already_frozen": already_frozen,
            "estimated_bytes": estimated_bytes,
            "missing_mods": missing_mods,
        }

    if missing_mods:
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "Cannot finalize playset: some enabled mods or patches are missing on disk.",
                "missing_mods": missing_mods,
            },
        )

    if not _frozen_op_lock.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="Another frozen mod operation is currently in progress. Please try again.",
        )
    try:
        _set_progress(
            active=True,
            slug=valid,
            done_mods=0,
            total_mods=len(to_freeze),
            done_bytes=0,
            total_bytes=estimated_bytes,
            current_mod=None,
        )
        new_pins: dict[str, str] = {}
        reused_count = 0
        frozen_count = 0
        hardlinked_files = 0
        copied_files = 0

        for reg_id, kind, store_key, desc, source_path in to_freeze:
            _set_progress(current_mod=desc.name)
            try:
                result = freeze_version(
                    source_path,
                    kind=kind,  # type: ignore[arg-type]
                    store_key=store_key,
                    base_descriptor=desc,
                    store_root=store_root,
                    user_dir=user_dir,
                    on_progress=lambda delta, _rel: _add_progress_bytes(delta),
                )
            except FrozenModChangedError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except FrozenModError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except OSError as exc:
                raise HTTPException(
                    status_code=500,
                    detail=f"Could not freeze {desc.name} ({reg_id}): {exc}",
                ) from exc

            new_pins[reg_id] = result.version.frozen_ref
            if result.reused:
                reused_count += 1
            else:
                frozen_count += 1
            hardlinked_files += result.hardlinked_files
            copied_files += result.copied_files
            with _progress_lock:
                _finalize_progress["done_mods"] += 1

        with state._lock:
            try:
                current_ps = state.store.get_playset(valid)
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail=f"Playset not found: {valid}") from exc

            if _finalized_mod_signature(current_ps.items) != _finalized_mod_signature(snapshotted_items):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Playset changed while finalizing. Please retry — "
                        "completed snapshots will be reused."
                    ),
                )

            for item in current_ps.items:
                if (
                    item.type == "mod"
                    and item.enabled
                    and item.registry_id
                    and not item.frozen_ref
                    and item.registry_id in new_pins
                ):
                    item.frozen_ref = new_pins[item.registry_id]

            now_iso = _utc_now_iso()
            current_ps.finalized = True
            current_ps.finalized_at = now_iso
            current_ps.finalized_game_version = (
                (installed_gv.raw_version or installed_gv.version) if installed_gv else None
            )
            current_ps.updated_at = now_iso
            state.store.save_playset(
                current_ps,
                create_auto_snapshot=True,
                allow_finalized_mutation=True,
            )
            should_reindex = valid == state.active_slug

        if should_reindex:
            state.start_background_reindex(full=False)

        return {
            **asdict(current_ps),
            "reused_count": reused_count,
            "frozen_count": frozen_count,
            "hardlinked_files": hardlinked_files,
            "copied_files": copied_files,
        }
    finally:
        _set_progress(
            active=False,
            slug=None,
            done_mods=0,
            total_mods=0,
            done_bytes=0,
            total_bytes=0,
            current_mod=None,
        )
        _frozen_op_lock.release()


@router.post("/api/playsets/{slug}/unfinalize")
def unfinalize_playset(
    slug: str,
    set_live: bool = Query(False),
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    """Unlock ``slug``. With ``set_live``, also drop the frozen pin of every item that has a live copy.

    Pins without a live copy on disk are kept (and reported), because clearing them would leave the
    mod missing from the playset. Also works on a playset that is already un-finalized.
    """
    _require_writable(state)
    valid = _validate_slug_or_400(slug)

    with state._lock:
        try:
            ps = state.store.get_playset(valid)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=f"Playset not found: {valid}") from exc

        set_live_count = 0
        kept_frozen: list[dict[str, str]] = []
        if set_live:
            for item in ps.items:
                if item.type != "mod" or not item.registry_id or not item.frozen_ref:
                    continue
                desc = state.descriptor_map.get(item.registry_id)
                source_path = (desc.archive or desc.path) if desc is not None else None
                if source_path is None or not source_path.exists():
                    kept_frozen.append(
                        {
                            "registry_id": item.registry_id,
                            "name": desc.name if desc is not None else item.registry_id,
                        }
                    )
                    continue
                item.frozen_ref = None
                set_live_count += 1

        if set_live_count:
            # Own snapshot: the automatic one is skipped within seconds of another edit.
            state.store.create_snapshot(valid, reason="pre_set_live")

        ps.finalized = False
        ps.updated_at = _utc_now_iso()
        state.store.save_playset(
            ps,
            create_auto_snapshot=set_live_count == 0,
            allow_finalized_mutation=True,
        )
        should_reindex = set_live_count > 0 and valid == state.active_slug

    if should_reindex:
        state.start_background_reindex(full=False)
    return {**asdict(ps), "set_live_count": set_live_count, "kept_frozen": kept_frozen}
