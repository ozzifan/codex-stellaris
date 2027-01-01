"""System, status, reindex, and game-launch endpoints."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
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
from stellaris_codex.api.error_log_capture import capture_last_run_error_baseline
from stellaris_codex.api.schemas import (
    LaunchRequest,
    OpenSteamWorkshopRequest,
    ParadoxStatusResponse,
    StatusResponse,
    TargetGameVersionRequest,
    UpdateApplyResponse,
    UpdateCheckResponse,
    VersionInfoResponse,
)
from stellaris_codex.api.state import SERVER_INSTANCE_ID, CodexState
from stellaris_codex import runtime
from stellaris_codex.env import STELLARIS_APP_ID
from stellaris_codex.frozen_mods import load_skipped_frozen_items
from stellaris_codex.runtime import system_dll_search
from stellaris_codex.version_info import (
    UpdateApplyError,
    UpdateCheckError,
    apply_git_update,
    check_for_updates,
    get_head_commit,
    get_version_info,
)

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
    state.start_background_vanilla_snapshot()
    return state.status_payload()


@router.post("/api/launch")
def post_launch(
    req: LaunchRequest,
    state: CodexState = Depends(get_codex_state),
) -> dict[str, str]:
    mode = req.mode.strip().lower()
    if mode == "steam":
        if not req.force and load_skipped_frozen_items(state.data_root):
            raise HTTPException(
                status_code=409,
                detail="Open the Paradox launcher once, close it, then Apply again.",
            )
        capture_last_run_error_baseline(state)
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
        capture_last_run_error_baseline(state)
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


_LOOPBACK_CLIENTS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1", "localhost"})


def _require_loopback_client(request: Request) -> None:
    client = request.client
    if client is None or not client.host or client.host.lower() not in _LOOPBACK_CLIENTS:
        raise HTTPException(
            status_code=403,
            detail="This system action is only allowed from localhost.",
        )


def _schedule_lifecycle_action(fn: Callable[[], None], delay: float = 0.15) -> None:
    def _runner() -> None:
        if delay > 0:
            time.sleep(delay)
        fn()

    threading.Thread(target=_runner, name="codex-lifecycle", daemon=True).start()


def build_restart_command(
    argv: list[str],
    *,
    port: int | None = None,
    frozen: bool | None = None,
    module: str = "stellaris_codex",
) -> list[str]:
    """Build a command list that restarts this Codex process without opening a duplicate browser tab."""
    use_frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    filtered: list[str] = []
    skip_next = False
    for arg in argv:
        if skip_next:
            skip_next = False
            continue
        if arg == "--no-open":
            continue
        if port is not None:
            if arg == "--port":
                skip_next = True
                continue
            if arg.startswith("--port="):
                continue
        filtered.append(arg)

    if use_frozen:
        cmd = [sys.executable, *filtered]
    else:
        cmd = [sys.executable, "-m", module, *filtered]

    if port is not None:
        cmd.extend(["--port", str(port)])
    cmd.append("--no-open")
    return cmd


@router.post("/api/system/shutdown")
def post_system_shutdown(
    request: Request,
    state: CodexState = Depends(get_codex_state),
) -> Any:
    _require_loopback_client(request)
    if state.is_indexing():
        raise HTTPException(
            status_code=409,
            detail="Indexing is currently in progress. Wait for it to finish before shutting down.",
        )
    fn: Callable[[], None] | None = getattr(request.app.state, "shutdown_fn", None)
    if fn is None:
        raise HTTPException(
            status_code=501,
            detail="Shutdown is not supported in this server mode.",
        )
    _schedule_lifecycle_action(fn)
    return JSONResponse(status_code=202, content={"status": "shutting_down"})


@router.post("/api/system/restart")
def post_system_restart(
    request: Request,
    state: CodexState = Depends(get_codex_state),
) -> Any:
    _require_loopback_client(request)
    if state.is_indexing():
        raise HTTPException(
            status_code=409,
            detail="Indexing is currently in progress. Wait for it to finish before restarting.",
        )
    fn: Callable[[], None] | None = getattr(request.app.state, "restart_fn", None)
    if fn is None:
        raise HTTPException(
            status_code=501,
            detail="Restart is not supported in this server mode.",
        )
    _schedule_lifecycle_action(fn)
    return JSONResponse(
        status_code=202,
        content={"status": "restarting", "instance_id": SERVER_INSTANCE_ID},
    )


@router.get("/api/system/version", response_model=VersionInfoResponse)
def get_system_version(request: Request) -> dict[str, Any]:
    info = get_version_info()
    payload = asdict(info)
    started = getattr(request.app.state, "started_commit_sha", None)
    if started and info.install_mode == "git":
        current = get_head_commit()
        payload["restart_pending"] = bool(current and current != started)
    else:
        payload["restart_pending"] = False
    payload["last_update_check"] = getattr(request.app.state, "_last_update_check", None)
    return payload


@router.post("/api/system/update/check", response_model=UpdateCheckResponse)
def post_system_update_check(request: Request) -> dict[str, Any]:
    _require_loopback_client(request)
    info = get_version_info()
    try:
        result = check_for_updates(info)
    except UpdateCheckError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    payload = asdict(result)
    request.app.state._last_update_check = payload
    return payload


@router.post("/api/system/update/apply", response_model=UpdateApplyResponse)
def post_system_update_apply(
    request: Request,
    state: CodexState = Depends(get_codex_state),
) -> Any:
    _require_loopback_client(request)
    if state.is_indexing():
        raise HTTPException(
            status_code=409,
            detail="Indexing is currently in progress. Wait for it to finish before updating.",
        )
    if runtime.is_frozen() or get_version_info().install_mode != "git":
        raise HTTPException(
            status_code=400,
            detail="In-place updates are only supported for git installs.",
        )
    try:
        result = apply_git_update()
    except UpdateApplyError as exc:
        if exc.old_commit:
            return JSONResponse(
                status_code=409,
                content={"detail": {"reason": str(exc), "old_commit": exc.old_commit}},
            )
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    finally:
        request.app.state._last_update_check = None

    if result.already_up_to_date:
        return UpdateApplyResponse(
            status="already_up_to_date",
            instance_id=None,
            old_commit=result.old_commit,
            new_commit=result.new_commit,
            restart_required=False,
        )

    restart_fn: Callable[[], None] | None = getattr(request.app.state, "restart_fn", None)
    if restart_fn is not None:
        _schedule_lifecycle_action(restart_fn)
        return JSONResponse(
            status_code=202,
            content={
                "status": "restarting",
                "instance_id": SERVER_INSTANCE_ID,
                "old_commit": result.old_commit,
                "new_commit": result.new_commit,
                "restart_required": False,
            },
        )

    return UpdateApplyResponse(
        status="updated",
        instance_id=None,
        old_commit=result.old_commit,
        new_commit=result.new_commit,
        restart_required=True,
    )
