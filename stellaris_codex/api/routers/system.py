"""System, status, reindex, and game-launch endpoints."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from stellaris_codex.api.deps import get_codex_state, resolve_paradox_status_fn
from stellaris_codex.api.schemas import (
    LaunchRequest,
    OpenSteamWorkshopRequest,
    ParadoxStatusResponse,
    StatusResponse,
    TargetGameVersionRequest,
)
from stellaris_codex.api.state import CodexState
from stellaris_codex.env import STELLARIS_APP_ID
from stellaris_codex.runtime import system_dll_search

router = APIRouter()
_WORKSHOP_ID_RE = re.compile(r"^[1-9][0-9]{0,19}$")


def _open_steam_uri(uri: str) -> None:
    """Open a validated `steam://` URI directly via the OS protocol handler.

    Note: on macOS (`open`) and Linux (`xdg-open`), `Popen` launches the helper
    asynchronously—missing binary errors raise `FileNotFoundError` immediately,
    while unregistered-scheme errors inside the helper exit after returning.
    """
    if sys.platform == "win32":
        with system_dll_search():
            os.startfile(uri)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.Popen(
            ["xdg-open", uri],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


@router.get("/api/status", response_model=StatusResponse)
def get_status(state: CodexState = Depends(get_codex_state)) -> dict[str, Any]:
    return state.status_payload()


@router.get("/api/system/paradox-status", response_model=ParadoxStatusResponse)
def get_system_paradox_status(request: Request) -> dict[str, bool]:
    lock: threading.Lock | None = getattr(request.app.state, "_paradox_cache_lock", None)
    if lock is None:
        lock = threading.Lock()
        request.app.state._paradox_cache_lock = lock
        request.app.state._paradox_cache_ts = 0.0
        request.app.state._paradox_cache_val = None

    now = time.monotonic()
    with lock:
        cached_val = getattr(request.app.state, "_paradox_cache_val", None)
        cached_ts = getattr(request.app.state, "_paradox_cache_ts", 0.0)
        if cached_val is not None and (now - cached_ts) < 5.0:
            return dict(cached_val)

    fresh = resolve_paradox_status_fn()()
    with lock:
        request.app.state._paradox_cache_val = dict(fresh)
        request.app.state._paradox_cache_ts = time.monotonic()
    return fresh


@router.post("/api/reindex")
def post_reindex(
    full: bool = Query(default=False),
    background: bool = Query(default=False),
    state: CodexState = Depends(get_codex_state),
) -> Any:
    if state.is_indexing():
        raise HTTPException(status_code=409, detail="Indexing already in progress")
    if background:
        if not state.start_background_reindex(full=full):
            raise HTTPException(status_code=409, detail="Indexing already in progress")
        return JSONResponse(status_code=202, content=state.status_payload())
    state.reindex(full=full)
    return state.status_payload()


@router.post("/api/launch")
def post_launch(
    req: LaunchRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, str]:
    mode = req.mode.strip().lower()
    if mode == "steam":
        uri = f"steam://rungameid/{STELLARIS_APP_ID}"
        if sys.platform == "win32":
            with system_dll_search():
                os.startfile(uri)  # type: ignore[attr-defined]
        else:
            webbrowser.open(uri)
        return {"status": "launched", "mode": "steam"}
    if mode == "direct":
        if state.paths.game_dir is None:
            raise HTTPException(status_code=404, detail="Stellaris game_dir is not configured.")
        exe_name = "stellaris.exe" if sys.platform == "win32" else "stellaris"
        exe_path = state.paths.game_dir / exe_name
        if not exe_path.is_file():
            raise HTTPException(status_code=404, detail=f"Stellaris executable not found: {exe_path}")
        with system_dll_search():
            subprocess.Popen([str(exe_path)], cwd=str(state.paths.game_dir))
        return {"status": "launched", "mode": "direct"}
    raise HTTPException(status_code=400, detail=f"Unsupported launch mode: {req.mode!r}")


@router.put("/api/system/target-version")
def set_target_game_version(
    req: TargetGameVersionRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, Any]:
    try:
        state.set_target_game_version(req.target_version)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return state.status_payload()


@router.post("/api/steam/open-workshop")
def post_open_steam_workshop(req: OpenSteamWorkshopRequest) -> dict[str, str]:
    clean_id = req.workshop_id.strip()
    if not _WORKSHOP_ID_RE.match(clean_id):
        raise HTTPException(status_code=400, detail="Invalid Steam Workshop ID.")
    uri = f"steam://url/CommunityFilePage/{clean_id}"
    try:
        _open_steam_uri(uri)
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to launch Steam client for Workshop item {clean_id}: {exc}",
        ) from exc
    return {"status": "opened", "workshop_id": clean_id, "uri": uri}
