"""Windows system-tray launcher for Codex: Stellaris.

This module is safe to import on non-Windows platforms and without optional
``pystray`` / ``Pillow`` dependencies installed.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

import httpx
import uvicorn

from stellaris_codex.api.app import create_app
from stellaris_codex.api.routers.system import build_restart_command
from stellaris_codex.backups import load_settings, resolve_backup_dir, run_first_run_backup
from stellaris_codex.cli import (
    _browser_url,
    _connect_host,
    _find_available_port,
    _open_browser_when_ready,
    prepare_cli_environment,
)
from stellaris_codex.env import resolve_data_root
from stellaris_codex.runtime import bundle_dir, install_dir, is_frozen
from stellaris_codex.utils import atomic_write_json
from stellaris_codex.version_info import compare_release_versions, format_display_version

TRAY_MUTEX_NAME = r"Local\CodexStellarisTrayMutex"
DEFAULT_MUTEX_POLL_TIMEOUT = 20.0
DEFAULT_MUTEX_POLL_INTERVAL = 0.1
_ERROR_ALREADY_EXISTS = 183
_MB_OK = 0x00000000
_MB_ICONERROR = 0x00000010
_MB_ICONINFORMATION = 0x00000040

logger = logging.getLogger(__name__)


def ensure_stdio() -> None:
    """Replace missing stdout/stderr streams (PyInstaller windowed builds) with devnull."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def configure_logging(data_root: Path) -> Path:
    """Attach a UTF-8 rotating file handler at ``<data_root>/logs/codex.log``."""
    log_dir = data_root / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = (log_dir / "codex.log").resolve()

    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    for name in ("stellaris_codex", "uvicorn"):
        target_logger = logging.getLogger(name)
        target_logger.setLevel(logging.INFO)
        has_handler = False
        for existing in target_logger.handlers:
            base = getattr(existing, "baseFilename", None)
            if base and Path(base).resolve() == log_path:
                has_handler = True
                break
        if not has_handler:
            handler = RotatingFileHandler(
                log_path,
                maxBytes=1_000_000,
                backupCount=3,
                encoding="utf-8",
            )
            handler.setFormatter(formatter)
            target_logger.addHandler(handler)
    return log_path


def runtime_state_path(data_root: Path) -> Path:
    """Return the path to ``runtime.json`` inside ``data_root``."""
    return data_root / "runtime.json"


def write_runtime_state(data_root: Path, url: str, pid: int | None = None) -> Path:
    """Atomically write ``{"pid": ..., "url": ...}`` to ``<data_root>/runtime.json``."""
    path = runtime_state_path(data_root)
    payload = {
        "pid": os.getpid() if pid is None else pid,
        "url": url,
    }
    atomic_write_json(path, payload)
    return path


def read_runtime_state(data_root: Path) -> dict[str, Any] | None:
    """Read and validate ``<data_root>/runtime.json``, returning None when absent or invalid."""
    path = runtime_state_path(data_root)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    url = raw.get("url")
    pid = raw.get("pid")
    if not isinstance(url, str) or not url.strip():
        return None
    if not isinstance(pid, int) or isinstance(pid, bool):
        return None
    return {"pid": pid, "url": url}


def remove_runtime_state(data_root: Path) -> None:
    """Remove ``<data_root>/runtime.json`` if present, ignoring OS errors."""
    try:
        runtime_state_path(data_root).unlink(missing_ok=True)
    except OSError:
        pass


def _get_kernel32():
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    return kernel32


def acquire_single_instance_mutex(name: str = TRAY_MUTEX_NAME) -> tuple[int | None, bool]:
    """Acquire a named Windows mutex. Returns ``(handle, already_running)``."""
    if sys.platform != "win32":
        return None, False
    kernel32 = _get_kernel32()
    handle = kernel32.CreateMutexW(None, False, name)
    last_error = ctypes.get_last_error()
    if not handle:
        raise OSError(f"CreateMutexW failed for {name!r} (error {last_error})")
    return int(handle), last_error == _ERROR_ALREADY_EXISTS


def release_single_instance_mutex(handle: int | None) -> None:
    """Release a Windows mutex handle acquired by ``acquire_single_instance_mutex``."""
    if sys.platform != "win32" or handle is None:
        return
    _get_kernel32().CloseHandle(handle)


def show_message_box(title: str, message: str, *, error: bool = False) -> None:
    """Display a native Windows message box, or log the message on other platforms."""
    if sys.platform == "win32":
        flags = _MB_OK | (_MB_ICONERROR if error else _MB_ICONINFORMATION)
        ctypes.windll.user32.MessageBoxW(None, message, title, flags)
    else:
        log_fn = logger.error if error else logger.info
        log_fn("%s: %s", title, message)


def _is_codex_status_ready(url: str, timeout: float = 1.0) -> bool:
    """Return True if ``GET <url>/api/status`` on loopback HTTP returns 200 with a JSON object body."""
    from urllib.parse import urlsplit

    parsed = urlsplit(url)
    if parsed.scheme != "http" or (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
        return False
    status_url = f"{url.rstrip('/')}/api/status"
    try:
        with httpx.Client(trust_env=False, timeout=timeout) as client:
            resp = client.get(status_url)
        if resp.status_code != 200:
            return False
        return isinstance(resp.json(), dict)
    except Exception:
        return False


def handle_existing_instance(
    data_root: Path,
    *,
    timeout: float = DEFAULT_MUTEX_POLL_TIMEOUT,
    poll_interval: float = DEFAULT_MUTEX_POLL_INTERVAL,
    try_take_over: Callable[[], bool] | None = None,
) -> bool:
    """Poll ``runtime.json`` until a live Codex server responds on ``/api/status`` and open its URL.

    Returns False early once ``try_take_over`` reports that the other instance has exited.
    """
    deadline = time.monotonic() + timeout
    while True:
        state = read_runtime_state(data_root)
        if state is not None:
            url = state["url"]
            if _is_codex_status_ready(url):
                webbrowser.open(url)
                return True
        if try_take_over is not None and try_take_over():
            return False
        if time.monotonic() >= deadline:
            return False
        remaining = deadline - time.monotonic()
        time.sleep(min(poll_interval, max(0.0, remaining)))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="codex-stellaris-tray",
        description="Codex: Stellaris Windows system-tray launcher",
    )
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument("--data-root", type=Path, default=None, help="Directory for Codex playsets and cache")
    parser.add_argument("--game-dir", type=Path, default=None, help="Override Stellaris game directory")
    parser.add_argument("--user-dir", type=Path, default=None, help="Override Paradox Stellaris user directory")
    parser.add_argument("--workshop-dir", type=Path, default=None, help="Override Steam Workshop 281990 directory")
    parser.add_argument("--target-version", default=None, help="Override target Stellaris version (e.g. 4.6 or auto)")
    parser.add_argument("--rebuild", action="store_true", help="Force rebuild of incremental layer manifest cache")
    parser.add_argument("--no-open", action="store_true", help="Do not open the web UI in the default browser")
    parser.add_argument("--smoke", action="store_true", help="Run isolated headless smoke check and exit")
    return parser


def _start_server_thread(app: Any, host: str, port: int) -> tuple[uvicorn.Server, threading.Thread]:
    """Start uvicorn on a daemon thread and return ``(server, thread)``."""
    config = uvicorn.Config(app, host=host, port=port, log_config=None, log_level="info")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="codex-uvicorn", daemon=True)
    thread.start()
    return server, thread


def _wait_for_port(host: str, port: int, timeout: float = 10.0) -> bool:
    """Wait until ``host:port`` accepts TCP connections."""
    connect_host = _connect_host(host)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((connect_host, port), timeout=0.25):
                return True
        except OSError:
            time.sleep(0.05)
    return False


def _stop_server_thread(
    server: uvicorn.Server, thread: threading.Thread, timeout: float | None = 5.0
) -> None:
    """Ask the server to stop and wait. ``timeout=None`` lets running requests finish first.

    The request threads are daemon threads, so exiting before they finish would cut a write short.
    """
    server.should_exit = True
    thread.join(timeout=timeout)


def run_smoke_check(app: Any, host: str, port: int) -> int:
    """Start the server in-process, verify ``/api/status`` (and ``/`` when static exists), and shut down."""
    server, thread = _start_server_thread(app, host, port)
    try:
        if not _wait_for_port(host, port) or not thread.is_alive():
            logger.error("Smoke check server failed to bind on %s:%s", host, port)
            return 1

        url = _browser_url(host, port)
        check_index = (bundle_dir() / "stellaris_codex" / "static" / "index.html").is_file() or is_frozen()
        with httpx.Client(trust_env=False, timeout=5.0) as client:
            status_resp = client.get(f"{url}/api/status")
            if status_resp.status_code != 200:
                logger.error("Smoke check /api/status returned HTTP %s", status_resp.status_code)
                return 1
            body = status_resp.json()
            if not isinstance(body, dict):
                logger.error("Smoke check /api/status returned non-object JSON: %r", body)
                return 1

            if check_index:
                index_resp = client.get(f"{url}/")
                content_type = index_resp.headers.get("content-type", "").lower()
                if index_resp.status_code != 200 or "html" not in content_type:
                    logger.error(
                        "Smoke check / returned HTTP %s with content-type %r",
                        index_resp.status_code,
                        content_type,
                    )
                    return 1

            if compare_release_versions("0.1.0-beta.9", "0.1.0-beta.10") != -1:
                logger.error("Smoke check version comparison failed for 0.1.0-beta.9 vs 0.1.0-beta.10")
                return 1

            if is_frozen():
                ver_resp = client.get(f"{url}/api/system/version")
                if ver_resp.status_code != 200:
                    logger.error("Smoke check /api/system/version returned HTTP %s", ver_resp.status_code)
                    return 1
                ver_body = ver_resp.json()
                if not isinstance(ver_body, dict) or ver_body.get("install_mode") != "windows-installer":
                    logger.error("Smoke check /api/system/version unexpected body: %r", ver_body)
                    return 1
                api_version = ver_body.get("version")
                if not isinstance(api_version, str) or not api_version.strip():
                    logger.error("Smoke check /api/system/version missing version: %r", ver_body)
                    return 1
                meta_path = install_dir() / "install_meta.json"
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                expected_version = format_display_version(str(meta.get("version", "")))
                if api_version != expected_version:
                    logger.error(
                        "Smoke check /api/system/version version %r != install_meta.json %r",
                        api_version,
                        expected_version,
                    )
                    return 1
        return 0
    except Exception:
        logger.exception("Smoke check failed")
        return 1
    finally:
        _stop_server_thread(server, thread)


def _open_path(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))
    else:
        webbrowser.open(path.as_uri())


def open_backup_folder(data_root: Path) -> None:
    """Open the backup folder, creating it first (no backup may exist yet). Logs instead of raising."""
    try:
        backup_dir, _notice = resolve_backup_dir(data_root, load_settings(data_root), None)
        backup_dir.mkdir(parents=True, exist_ok=True)
        _open_path(backup_dir)
    except OSError:
        logger.exception("Could not open the backup folder")


def _load_tray_image():
    from PIL import Image, ImageDraw

    ico_path = bundle_dir() / "packaging" / "windows" / "codex.ico"
    if ico_path.is_file():
        return Image.open(ico_path)

    img = Image.new("RGBA", (64, 64), (15, 23, 42, 255))
    draw = ImageDraw.Draw(img)
    draw.ellipse((14, 14, 50, 50), fill=(245, 158, 11, 255))
    return img


_CURRENT_ICON: dict[str, Any] = {}


def _run_tray_icon(url: str, data_root: Path, log_path: Path, on_quit: Callable[[], None]) -> None:
    import pystray

    def _on_open(_icon: Any, _item: Any) -> None:
        webbrowser.open(url)

    def _on_open_data(_icon: Any, _item: Any) -> None:
        _open_path(data_root)

    def _on_open_backups(_icon: Any, _item: Any) -> None:
        open_backup_folder(data_root)

    def _on_view_log(_icon: Any, _item: Any) -> None:
        _open_path(log_path)

    quitting = threading.Event()

    def _finish_quit(icon: Any) -> None:
        try:
            on_quit()
        finally:
            icon.stop()

    def _on_quit_click(icon: Any, _item: Any) -> None:
        if quitting.is_set():
            return
        quitting.set()
        icon.title = "Codex: Stellaris (finishing work, then closing)"
        # Not on the menu thread: waiting there would freeze the tray icon.
        threading.Thread(target=_finish_quit, args=(icon,), name="codex-quit", daemon=True).start()

    menu = pystray.Menu(
        pystray.MenuItem("Open Codex", _on_open, default=True),
        pystray.MenuItem("Open Data Folder", _on_open_data),
        pystray.MenuItem("Open Backup Folder", _on_open_backups),
        pystray.MenuItem("View Log", _on_view_log),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", _on_quit_click),
    )
    icon = pystray.Icon(
        "codex-stellaris",
        _load_tray_image(),
        f"Codex: Stellaris ({url})",
        menu,
    )
    _CURRENT_ICON["icon"] = icon
    try:
        icon.run()
    finally:
        _CURRENT_ICON.pop("icon", None)


def main(argv: list[str] | None = None) -> int:
    """Entry point for the Windows system-tray launcher and headless ``--smoke`` mode."""
    ensure_stdio()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    args = _build_parser().parse_args(raw_argv)
    log_path: Path | None = None
    mutex_handle: int | None = None
    server: uvicorn.Server | None = None
    server_thread: threading.Thread | None = None
    wrote_runtime = False
    owns_data_root: Path | None = None
    restart_requested = threading.Event()
    port: int | None = None

    try:
        original_data_root = args.data_root
        args.data_root = resolve_data_root(original_data_root)
        log_path = configure_logging(args.data_root)

        if args.smoke:
            smoke_root = args.data_root / "smoke_empty"
            if args.game_dir is None:
                args.game_dir = smoke_root / "game"
            if args.user_dir is None:
                args.user_dir = smoke_root / "user"
            if args.workshop_dir is None:
                args.workshop_dir = smoke_root / "workshop"

            try:
                paths = prepare_cli_environment(args)
            except ValueError as exc:
                logger.error("Invalid smoke configuration: %s", exc)
                return 2

            app = create_app(
                paths=paths,
                data_root=args.data_root,
                force_rebuild=args.rebuild,
                target_game_version=args.target_version,
                defer_index=True,
            )
            port = _find_available_port("127.0.0.1", args.port)
            return run_smoke_check(app, "127.0.0.1", port)

        mutex_handle, already_running = acquire_single_instance_mutex()
        if already_running:
            # Holding this handle would keep the mutex alive after the other instance exits.
            release_single_instance_mutex(mutex_handle)
            mutex_handle = None
            took_over = False

            def _try_take_over() -> bool:
                nonlocal mutex_handle, took_over
                handle, still_running = acquire_single_instance_mutex()
                if still_running:
                    release_single_instance_mutex(handle)
                    return False
                mutex_handle = handle
                took_over = True
                return True

            opened = handle_existing_instance(args.data_root, try_take_over=_try_take_over)
            if not took_over:
                if not opened:
                    show_message_box(
                        "Codex: Stellaris",
                        "Codex: Stellaris is already running (or still starting or closing). Check the system tray.",
                    )
                return 0

        owns_data_root = args.data_root
        args.data_root = original_data_root
        try:
            paths = prepare_cli_environment(args)
        except ValueError as exc:
            logger.error("Invalid startup configuration: %s", exc)
            show_message_box("Codex: Stellaris", f"Invalid configuration: {exc}", error=True)
            return 2

        run_first_run_backup(data_root=args.data_root, user_dir=paths.user_dir)

        app = create_app(
            paths=paths,
            data_root=args.data_root,
            force_rebuild=args.rebuild,
            target_game_version=args.target_version,
            defer_index=True,
        )
        host = "127.0.0.1"
        retry_seconds = 5.0 if os.environ.get("CODEX_RESTARTING") == "1" else 0.0
        if retry_seconds > 0:
            port = _find_available_port(host, args.port, retry_exact_seconds=retry_seconds)
        else:
            port = _find_available_port(host, args.port)
        url = _browser_url(host, port)

        server, server_thread = _start_server_thread(app, host, port)
        if not _wait_for_port(host, port) or not server_thread.is_alive():
            logger.error("Server failed to start on %s:%s", host, port)
            show_message_box(
                "Codex: Stellaris",
                f"Server failed to start.\n\nSee log: {log_path}",
                error=True,
            )
            return 1

        write_runtime_state(args.data_root, url)
        wrote_runtime = True

        if not args.no_open:
            _open_browser_when_ready(host, port, url)

        def _on_quit() -> None:
            # First, so a relaunch waits for this instance to exit instead of opening its URL.
            remove_runtime_state(args.data_root)
            if server is not None and server_thread is not None:
                _stop_server_thread(server, server_thread, timeout=None)

        exit_started = threading.Event()

        def _trigger_exit(*, restart: bool) -> None:
            if exit_started.is_set():
                return
            exit_started.set()
            if restart:
                restart_requested.set()
            icon = _CURRENT_ICON.get("icon")
            if icon is not None:
                icon.title = (
                    "Codex: Stellaris (restarting)"
                    if restart
                    else "Codex: Stellaris (finishing work, then closing)"
                )
            _on_quit()
            if icon is not None:
                icon.stop()

        from stellaris_codex.version_info import get_head_commit

        app.state.shutdown_fn = lambda: _trigger_exit(restart=False)
        app.state.restart_fn = lambda: _trigger_exit(restart=True)
        app.state.started_commit_sha = get_head_commit()

        _run_tray_icon(url, args.data_root, log_path, _on_quit)
        return 0
    except Exception:
        logger.exception("Unhandled startup error")
        if not args.smoke:
            detail = f"See log: {log_path}" if log_path is not None else "Check the application log."
            show_message_box(
                "Codex: Stellaris",
                f"Codex: Stellaris failed to start.\n\n{detail}",
                error=True,
            )
        return 1
    finally:
        if server is not None and server_thread is not None:
            _stop_server_thread(server, server_thread, timeout=None if wrote_runtime else 5.0)
        if wrote_runtime and owns_data_root is not None:
            remove_runtime_state(owns_data_root)
        release_single_instance_mutex(mutex_handle)
        if restart_requested.is_set():
            cmd = build_restart_command(raw_argv, port=port, module="stellaris_codex.tray")
            env = os.environ.copy()
            env["CODEX_RESTARTING"] = "1"
            try:
                subprocess.Popen(cmd, cwd=os.getcwd(), env=env)
            except OSError:
                logger.exception("Failed to start replacement Codex process: %s", cmd)


if __name__ == "__main__":
    raise SystemExit(main())
