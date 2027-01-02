"""FastAPI REST API factory for Codex: Stellaris."""

from __future__ import annotations

import threading
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from stellaris_codex import __version__
from stellaris_codex.api.routers import (
    backups,
    catalog,
    conflicts,
    external_patches,
    frozen_mods,
    mod_records,
    patches,
    playsets,
    saves,
    system,
    validate,
)
from stellaris_codex.api.state import CodexState, IndexingProgress
from stellaris_codex.model.types import StellarisPaths
from stellaris_codex.playsets.paradox_sync import get_paradox_process_status
from stellaris_codex.playsets.store import DamagedPlaysetFileError, PlaysetFinalizedError
from stellaris_codex.runtime import bundle_dir, is_frozen

__all__ = [
    "CodexState",
    "IndexingProgress",
    "create_app",
    "get_paradox_process_status",
]


def _mount_router(app: FastAPI, router: APIRouter) -> None:
    """Attach a prefix-less APIRouter's routes directly so app.routes stays flat across FastAPI versions."""
    app.router.routes.extend(router.routes)
    if hasattr(app.router, "_mark_routes_changed"):
        app.router._mark_routes_changed()


def create_app(
    paths: StellarisPaths | None = None,
    data_root: Path | None = None,
    force_rebuild: bool = False,
    defer_index: bool = False,
    index_pause_event: threading.Event | None = None,
    target_game_version: str | None = None,
    allowed_hosts: list[str] | None = None,
    auto_snapshot_vanilla: bool | None = None,
) -> FastAPI:
    """Create and configure the Codex: Stellaris FastAPI application."""
    state = CodexState(
        paths=paths,
        data_root=data_root,
        force_rebuild=force_rebuild,
        defer_index=defer_index,
        index_pause_event=index_pause_event,
        target_game_version=target_game_version,
        auto_snapshot_vanilla=auto_snapshot_vanilla,
    )
    app = FastAPI(title="Codex: Stellaris", version=__version__)
    effective_hosts = list(allowed_hosts) if allowed_hosts is not None else ["127.0.0.1", "localhost", "[::1]"]
    allowed_host_set = {
        h.strip().strip("[]").lower()
        for h in effective_hosts
        if h and h.strip()
    }
    app.state.codex = state
    app.state._paradox_cache_lock = threading.Lock()
    app.state._paradox_cache_ts = 0.0
    app.state._paradox_cache_val = None

    @app.exception_handler(DamagedPlaysetFileError)
    async def damaged_playset_file(_request: Request, exc: DamagedPlaysetFileError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=500)

    @app.exception_handler(PlaysetFinalizedError)
    async def playset_finalized(_request: Request, exc: PlaysetFinalizedError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.middleware("http")
    async def _readiness_gate(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/"):
            exempt = (
                (
                    request.method == "GET"
                    and path in ("/api/status", "/api/system/paradox-status", "/api/system/version")
                )
                or (
                    request.method == "POST"
                    and path in ("/api/reindex", "/api/steam/open-workshop", "/api/system/update/check")
                )
                # Backups only read playsets under the state lock, so they work while indexing.
                or path == "/api/backups"
                or path.startswith("/api/backups/")
                # Frozen mod management endpoints do not take state._lock.
                or (request.method == "GET" and path in ("/api/frozen-mods", "/api/frozen-mods/progress"))
                or (request.method == "PUT" and path == "/api/frozen-mods/location")
                or (request.method == "POST" and path == "/api/frozen-mods/open")
                or (request.method == "DELETE" and path.startswith("/api/frozen-mods/"))
            )
            if not exempt:
                if state.is_indexing():
                    return JSONResponse(
                        {"detail": "Indexing in progress", "indexing": state.indexing_payload()},
                        status_code=503,
                    )
                indexing_info = state.indexing_payload()
                if indexing_info["state"] == "error" and not state.has_ready_index():
                    return JSONResponse(
                        {"detail": "Indexing failed", "indexing": indexing_info},
                        status_code=503,
                    )
        return await call_next(request)

    @app.middleware("http")
    async def _csrf_guard(request: Request, call_next):
        if request.url.path.startswith("/api/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
                return JSONResponse({"detail": "Cross-site mutating requests are forbidden"}, status_code=403)
            origin = request.headers.get("origin")
            expected_origin = f"{request.url.scheme}://{request.url.netloc}".lower()
            if origin is not None and origin.rstrip("/").lower() != expected_origin:
                return JSONResponse({"detail": "Cross-origin mutating requests are forbidden"}, status_code=403)
            if request.headers.get("x-codex-request") != "1":
                return JSONResponse({"detail": "Missing X-Codex-Request header"}, status_code=403)
        return await call_next(request)

    @app.middleware("http")
    async def _host_allowlist(request: Request, call_next):
        if "*" not in allowed_host_set:
            raw_host = request.headers.get("host", "").strip()
            hostname = ""
            if raw_host:
                try:
                    hostname = (urlsplit(f"//{raw_host}").hostname or "").split("%", 1)[0].lower()
                except ValueError:
                    hostname = ""
            if not hostname or hostname not in allowed_host_set:
                return JSONResponse({"detail": "Invalid host header"}, status_code=400)
        return await call_next(request)

    _mount_router(app, system.router)
    _mount_router(app, playsets.router)
    _mount_router(app, conflicts.router)
    _mount_router(app, patches.router)
    _mount_router(app, external_patches.router)
    _mount_router(app, catalog.router)
    _mount_router(app, patches.tech_layout_router)
    _mount_router(app, validate.router)
    _mount_router(app, mod_records.router)
    _mount_router(app, saves.router)
    _mount_router(app, backups.router)
    _mount_router(app, frozen_mods.router)

    static_dir = (
        bundle_dir() / "stellaris_codex" / "static"
        if is_frozen()
        else Path(__file__).resolve().parent.parent / "static"
    )
    index_html = static_dir / "index.html"
    if index_html.is_file():
        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        static_root = static_dir.resolve()

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa_fallback(full_path: str):
            if full_path == "api" or full_path.startswith("api/"):
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            if full_path:
                candidate = (static_root / full_path).resolve()
                if candidate.is_relative_to(static_root) and candidate.is_file():
                    return FileResponse(candidate)
            return FileResponse(index_html)

    return app
