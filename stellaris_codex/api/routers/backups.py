"""Backups window endpoints: list, Back up now, backup folder, open folder, recycle bin."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from stellaris_codex import backups
from stellaris_codex.api.deps import get_codex_state
from stellaris_codex.api.routers.system import _LOOPBACK_CLIENTS
from stellaris_codex.api.state import CodexState
from stellaris_codex.env import read_game_version
from stellaris_codex.runtime import system_dll_search
from stellaris_codex.vanilla_snapshots import derive_snapshot_id, validate_snapshot_key

router = APIRouter()


class BackupLocationRequest(BaseModel):
    path: str | None = None


def _user_dir(state: CodexState) -> Path | None:
    return state.paths.user_dir if state.paths is not None else None


def _current(state: CodexState) -> tuple[dict[str, Any], Path, str | None]:
    settings = backups.load_settings(state.data_root)
    backup_dir, notice = backups.resolve_backup_dir(state.data_root, settings, _user_dir(state))
    return settings, backup_dir, notice


def _is_vanilla_snapshot_capturing(state: CodexState) -> bool:
    thread = getattr(state, "_vanilla_snapshot_thread", None)
    return state.vanilla_snapshot_store.is_capturing() or bool(
        thread is not None and thread.is_alive()
    )


def _current_vanilla_snapshot_id(state: CodexState) -> str | None:
    if state.paths is None or state.paths.game_dir is None or not state.paths.game_dir.is_dir():
        return None
    return derive_snapshot_id(read_game_version(state.paths.game_dir))


def backups_payload(state: CodexState) -> dict[str, Any]:
    settings, backup_dir, notice = _current(state)
    listed = backups.list_backups(backup_dir)
    recycle = backups.list_recycle_bin(backup_dir)
    default = backups.default_backup_dir(state.data_root)
    record = settings.get("first_run_backup")
    chosen = settings.get("backup_dir")
    current_id = _current_vanilla_snapshot_id(state)
    snapshots = state.vanilla_snapshot_store.list_vanilla_snapshots(current_snapshot_id=current_id)
    return {
        "backup_dir": str(backup_dir),
        "default_backup_dir": str(default),
        "chosen_backup_dir": chosen if isinstance(chosen, str) and chosen else None,
        "is_default": backups.same_folder(backup_dir, default),
        "location_notice": notice,
        "first_run_backup": record if isinstance(record, dict) else None,
        # While the saved folder is unavailable its backups can't be seen, so don't call them missing.
        "first_backup_missing": notice is None and backups.first_backup_missing(settings, listed),
        "first_run_outcome": backups.first_run_outcome(state.data_root),
        "workshop_sync_dir": str(backups.workshop_store_dir(state.data_root)),
        "read_only": bool(state.read_only),
        "backups": listed,
        "total_size": sum(b["size"] for b in listed),
        "recycle_bin": recycle,
        "recycle_bin_size": sum(e["size"] for e in recycle),
        "vanilla_snapshots_dir": str(state.vanilla_snapshot_store.snapshots_dir),
        "current_vanilla_snapshot_id": current_id,
        "vanilla_snapshot_capturing": _is_vanilla_snapshot_capturing(state),
        "vanilla_snapshot_status": state.vanilla_snapshot_store.last_status,
        "vanilla_snapshots": snapshots,
        "vanilla_snapshots_size": sum(int(s["size"]) for s in snapshots),
        "indexing_in_progress": state.is_indexing(),
    }


def _require_writable(state: CodexState) -> None:
    if state.read_only:
        raise HTTPException(status_code=403, detail="Codex is running read-only, so it can't make or change backups.")


@router.get("/api/backups")
def get_backups(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    return backups_payload(state)


@router.post("/api/backups")
def create_backup(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    _require_writable(state)
    _settings, backup_dir, _notice = _current(state)
    backups.cleanup_partials(backup_dir)
    try:
        info = backups.make_backup(
            data_root=state.data_root,
            user_dir=_user_dir(state),
            backup_dir=backup_dir,
            reason="manual",
            codex_lock=state._lock,
        )
    except (OSError, backups.BackupError) as exc:
        raise HTTPException(status_code=500, detail=f"The backup could not be made: {exc}") from exc
    entry = {"created_at": info["created_at"], "path": info["path"]}
    try:
        backups.update_settings(state.data_root, lambda st: st.__setitem__("last_manual_backup", entry))
    except OSError as exc:
        info["warnings"] = [*info["warnings"], f"Could not update {backups.SETTINGS_FILENAME}: {exc}"]
    return {"backup": info, **backups_payload(state)}


@router.put("/api/backups/location")
def set_backup_location(
    req: BackupLocationRequest, state: CodexState = Depends(get_codex_state)
) -> dict[str, Any]:
    _require_writable(state)
    previous = _current(state)[1]
    chosen: str | None = None
    if req.path is not None and req.path.strip():
        try:
            path = backups.validate_location(req.path, data_root=state.data_root, user_dir=_user_dir(state))
        except backups.BackupLocationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not backups.same_folder(path, backups.default_backup_dir(state.data_root)):
            chosen = str(path)

    def _apply(settings: dict[str, Any]) -> None:
        if chosen is None:
            settings.pop("backup_dir", None)
        else:
            settings["backup_dir"] = chosen

    try:
        backups.update_settings(state.data_root, _apply)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not save the backup folder: {exc}") from exc
    payload = backups_payload(state)
    payload["previous_backup_dir"] = str(previous)
    return payload


def _open_folder(path: Path) -> None:
    if sys.platform == "win32":
        with system_dll_search():
            os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@router.post("/api/backups/open")
def open_backup_folder(request: Request, state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    client = request.client
    if client is None or not client.host or client.host.lower() not in _LOOPBACK_CLIENTS:
        raise HTTPException(status_code=403, detail="The backup folder can only be opened from this computer.")
    backup_dir = _current(state)[1]
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        _open_folder(backup_dir)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not open {backup_dir}: {exc}") from exc
    return {"opened": str(backup_dir)}


@router.delete("/api/backups/recycle-bin/{entry}")
def delete_recycle_entry(entry: str, state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    _require_writable(state)
    backup_dir = _current(state)[1]
    try:
        backups.delete_recycle_entry(backup_dir, entry)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Recycle-bin entry not found: {entry}") from exc
    except (OSError, backups.BackupError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not delete {entry}: {exc}") from exc
    return {"deleted": entry, **backups_payload(state)}


@router.delete("/api/backups/recycle-bin")
def empty_recycle_bin(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    _require_writable(state)
    backup_dir = _current(state)[1]
    try:
        count = backups.empty_recycle_bin(backup_dir)
    except (OSError, backups.BackupError) as exc:
        raise HTTPException(status_code=500, detail=f"Could not empty the recycle bin: {exc}") from exc
    return {"deleted_count": count, **backups_payload(state)}


@router.delete("/api/backups/vanilla-snapshots/{snapshot_id}")
def delete_vanilla_snapshot_entry(
    snapshot_id: str, state: CodexState = Depends(get_codex_state)
) -> dict[str, Any]:
    _require_writable(state)
    try:
        valid_id = validate_snapshot_key(snapshot_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    current_id = _current_vanilla_snapshot_id(state)
    if valid_id == current_id:
        raise HTTPException(
            status_code=409,
            detail="The snapshot for the currently installed Stellaris version is kept automatically and cannot be deleted.",
        )
    if _is_vanilla_snapshot_capturing(state):
        raise HTTPException(
            status_code=409,
            detail="A vanilla snapshot capture is currently in progress. Wait for it to finish and try again.",
        )
    try:
        state.vanilla_snapshot_store.delete_snapshot(valid_id)
    except RuntimeError as exc:
        if str(exc) == "already_capturing":
            raise HTTPException(
                status_code=409,
                detail="A vanilla snapshot capture is currently in progress. Wait for it to finish and try again.",
            ) from exc
        raise
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=f"Vanilla snapshot not found: {valid_id}") from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return backups_payload(state)
