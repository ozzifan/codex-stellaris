"""Unit tests for the cross-platform-importable Windows tray launcher."""

from __future__ import annotations

import builtins
import http.server
import json
import sys
import threading
import uuid
from pathlib import Path

import pytest

from stellaris_codex import tray


@pytest.fixture(autouse=True)
def _cleanup_tray_log_handlers():
    import logging
    from logging.handlers import RotatingFileHandler

    yield
    for name in ("stellaris_codex", "uvicorn"):
        log = logging.getLogger(name)
        for handler in list(log.handlers):
            if isinstance(handler, RotatingFileHandler):
                log.removeHandler(handler)
                handler.close()


def test_tray_importable_without_pystray_or_pillow(monkeypatch):
    import importlib

    real_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name in ("pystray", "PIL") or name.startswith(("pystray.", "PIL.")):
            raise ImportError(f"Blocked optional dependency {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    reloaded = importlib.reload(tray)
    assert reloaded.TRAY_MUTEX_NAME == r"Local\CodexStellarisTrayMutex"
    assert callable(reloaded.main)


def test_ensure_stdio_and_configure_logging_with_none_streams(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    try:
        tray.ensure_stdio()
        assert sys.stdout is not None
        assert sys.stderr is not None
        log_path = tray.configure_logging(tmp_path)
        assert log_path == (tmp_path / "logs" / "codex.log").resolve()
        assert log_path.parent.is_dir()
        # Calling twice does not duplicate handlers
        import logging

        logger = logging.getLogger("stellaris_codex")
        count_before = len(logger.handlers)
        tray.configure_logging(tmp_path)
        assert len(logger.handlers) == count_before
    finally:
        if sys.stdout is not None:
            sys.stdout.close()
        if sys.stderr is not None:
            sys.stderr.close()


def test_invalid_target_version_smoke_with_none_stdio_returns_2(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    messages: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(
        tray,
        "show_message_box",
        lambda title, msg, *, error=False: messages.append((title, msg, error)),
    )
    try:
        rc = tray.main(["--smoke", "--data-root", str(tmp_path), "--target-version", "not-a-version"])
        assert rc == 2
        assert messages == []
    finally:
        if sys.stdout is not None:
            sys.stdout.close()
        if sys.stderr is not None:
            sys.stderr.close()


def test_runtime_state_atomic_roundtrip_and_corrupt_handling(tmp_path: Path):
    assert tray.read_runtime_state(tmp_path) is None

    path = tray.write_runtime_state(tmp_path, "http://127.0.0.1:8765", pid=12345)
    assert path == tmp_path / "runtime.json"
    assert tray.read_runtime_state(tmp_path) == {"pid": 12345, "url": "http://127.0.0.1:8765"}

    # Corrupt JSON
    path.write_text("{truncated", encoding="utf-8")
    assert tray.read_runtime_state(tmp_path) is None

    # Wrong types
    path.write_text(json.dumps({"pid": True, "url": "http://127.0.0.1:8765"}), encoding="utf-8")
    assert tray.read_runtime_state(tmp_path) is None

    path.write_text(json.dumps({"pid": 123, "url": ""}), encoding="utf-8")
    assert tray.read_runtime_state(tmp_path) is None

    tray.remove_runtime_state(tmp_path)
    assert not path.exists()


class _StatusHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/api/status":
            body = json.dumps({"active_mods": 0}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):  # noqa: A002
        pass


class _ForeignHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = b"not codex"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):  # noqa: A002
        pass


def test_single_instance_polls_runtime_json_and_opens_url(tmp_path: Path, monkeypatch):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _StatusHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    opened: list[str] = []
    monkeypatch.setattr(tray.webbrowser, "open", lambda url: opened.append(url) or True)

    def delayed_write():
        threading.Event().wait(0.05)
        tray.write_runtime_state(tmp_path, f"http://127.0.0.1:{port}", pid=999)

    writer = threading.Thread(target=delayed_write, daemon=True)
    writer.start()
    try:
        assert tray.handle_existing_instance(tmp_path, timeout=2.0, poll_interval=0.02) is True
        assert opened == [f"http://127.0.0.1:{port}"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)
        writer.join(timeout=2.0)


def test_single_instance_timeout_returns_false_without_opening(tmp_path: Path, monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(tray.webbrowser, "open", lambda url: opened.append(url) or True)

    # Missing runtime.json
    assert tray.handle_existing_instance(tmp_path, timeout=0.1, poll_interval=0.02) is False
    assert opened == []

    # Foreign HTTP server answering 200 text/plain instead of /api/status JSON
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ForeignHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        tray.write_runtime_state(tmp_path, f"http://127.0.0.1:{port}", pid=999)
        assert tray.handle_existing_instance(tmp_path, timeout=0.15, poll_interval=0.02) is False
        assert opened == []
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_main_mutex_held_exits_before_create_app(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(tray, "acquire_single_instance_mutex", lambda: (None, True))
    monkeypatch.setattr(tray, "handle_existing_instance", lambda _root, **_kwargs: False)
    messages: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(
        tray,
        "show_message_box",
        lambda title, msg, *, error=False: messages.append((title, msg, error)),
    )

    def fail_called(*args, **kwargs):
        raise AssertionError("Should not be called when mutex is already held")

    monkeypatch.setattr(tray, "create_app", fail_called)
    monkeypatch.setattr(tray, "_start_server_thread", fail_called)

    rc = tray.main(["--data-root", str(tmp_path), "--no-open"])
    assert rc == 0
    assert len(messages) == 1
    assert messages[0][2] is False


def test_main_mutex_free_overwrites_stale_runtime_json_and_cleans_up_on_quit(tmp_path: Path, monkeypatch):
    tray.write_runtime_state(tmp_path, "http://127.0.0.1:1234", pid=111)
    monkeypatch.setattr(tray, "acquire_single_instance_mutex", lambda: (None, False))

    class _DummyThread:
        def is_alive(self) -> bool:
            return True

        def join(self, timeout=None):
            pass

    class _DummyServer:
        should_exit = False

    dummy_server = _DummyServer()
    monkeypatch.setattr(tray, "_start_server_thread", lambda _app, _host, _port: (dummy_server, _DummyThread()))
    monkeypatch.setattr(tray, "_wait_for_port", lambda _host, _port: True)

    seen_state: dict = {}

    def fake_run_tray(url, data_root, log_path, on_quit):
        seen_state["during"] = tray.read_runtime_state(data_root)
        seen_state["url"] = url
        on_quit()

    monkeypatch.setattr(tray, "_run_tray_icon", fake_run_tray)

    rc = tray.main(["--data-root", str(tmp_path), "--no-open", "--port", "18765"])
    assert rc == 0
    assert seen_state["during"] is not None
    assert seen_state["during"]["url"] == seen_state["url"]
    assert seen_state["during"]["url"] != "http://127.0.0.1:1234"
    assert dummy_server.should_exit is True
    assert not tray.runtime_state_path(tmp_path).exists()


def test_main_wait_for_port_failure_does_not_write_runtime_json(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(tray, "acquire_single_instance_mutex", lambda: (None, False))

    class _DummyThread:
        def is_alive(self) -> bool:
            return False

        def join(self, timeout=None):
            pass

    class _DummyServer:
        should_exit = False

    monkeypatch.setattr(tray, "_start_server_thread", lambda _app, _host, _port: (_DummyServer(), _DummyThread()))
    monkeypatch.setattr(tray, "_wait_for_port", lambda _host, _port: False)
    messages: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(
        tray,
        "show_message_box",
        lambda title, msg, *, error=False: messages.append((title, msg, error)),
    )

    rc = tray.main(["--data-root", str(tmp_path), "--no-open"])
    assert rc == 1
    assert not tray.runtime_state_path(tmp_path).exists()
    assert len(messages) == 1
    assert messages[0][2] is True


def test_smoke_mode_uses_isolated_missing_dirs_and_exits_zero(tmp_path: Path, monkeypatch):
    captured_paths: list = []
    real_create_app = tray.create_app

    def spy_create_app(**kwargs):
        captured_paths.append(kwargs["paths"])
        return real_create_app(**kwargs)

    monkeypatch.setattr(tray, "create_app", spy_create_app)
    monkeypatch.setattr(tray, "acquire_single_instance_mutex", lambda: (_ for _ in ()).throw(AssertionError("no mutex")))
    monkeypatch.setattr(tray.webbrowser, "open", lambda _url: (_ for _ in ()).throw(AssertionError("no browser")))
    monkeypatch.setattr(tray, "show_message_box", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no dialog")))

    rc = tray.main(["--smoke", "--data-root", str(tmp_path), "--port", "19765"])
    assert rc == 0
    assert len(captured_paths) == 1
    smoke_root = tmp_path / "smoke_empty"
    assert not (smoke_root / "game").exists()
    assert not (smoke_root / "user").exists()
    assert not (smoke_root / "workshop").exists()
    assert (tmp_path / "logs" / "codex.log").is_file()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows mutex")
def test_windows_mutex_acquire_and_duplicate():
    name = f"Local\\CodexStellarisTestMutex_{uuid.uuid4().hex}"
    handle1, already1 = tray.acquire_single_instance_mutex(name)
    handle2 = None
    try:
        assert handle1 is not None
        assert already1 is False
        handle2, already2 = tray.acquire_single_instance_mutex(name)
        assert handle2 is not None
        assert already2 is True
    finally:
        tray.release_single_instance_mutex(handle2)
        tray.release_single_instance_mutex(handle1)


def test_relaunch_while_first_instance_quits_takes_over(tmp_path: Path, monkeypatch):
    probes: list[int] = []
    released: list[int | None] = []

    def fake_acquire():
        probes.append(len(probes) + 1)
        return probes[-1], len(probes) < 4  # the first instance exits before the 4th try

    monkeypatch.setattr(tray, "acquire_single_instance_mutex", fake_acquire)
    monkeypatch.setattr(tray, "release_single_instance_mutex", released.append)
    messages: list[str] = []
    monkeypatch.setattr(tray, "show_message_box", lambda _title, msg, **_k: messages.append(msg))
    seen: list[str] = []

    def fake_run_tray(url, _data_root, _log_path, on_quit):
        # Every handle from a failed try is closed, and the winning one is still held.
        assert released == [1, 2, 3]
        seen.append(url)
        on_quit()

    monkeypatch.setattr(tray, "_run_tray_icon", fake_run_tray)
    assert tray.main(["--data-root", str(tmp_path), "--no-open", "--port", "18865"]) == 0
    assert len(seen) == 1
    assert messages == []
    assert released == [1, 2, 3, 4]


def test_quit_waits_for_running_request(tmp_path: Path, monkeypatch):
    import time

    import httpx
    from fastapi import FastAPI

    app = FastAPI()
    started, release, finished = threading.Event(), threading.Event(), threading.Event()

    @app.post("/slow")
    def slow():
        started.set()
        release.wait(10)
        finished.set()
        return {}

    monkeypatch.setattr(tray, "create_app", lambda **_k: app)
    monkeypatch.setattr(tray, "acquire_single_instance_mutex", lambda: (None, False))
    # Shorten the bounded wait so that relying on it would fail quickly.
    monkeypatch.setattr(tray._stop_server_thread, "__defaults__", (0.1,))

    def fake_run_tray(url, data_root, _log_path, on_quit):
        client = threading.Thread(target=lambda: httpx.post(f"{url}/slow", timeout=20, trust_env=False), daemon=True)
        client.start()
        assert started.wait(5)
        quitter = threading.Thread(target=on_quit, daemon=True)
        quitter.start()
        time.sleep(0.5)
        assert quitter.is_alive()
        assert not tray.runtime_state_path(data_root).exists()
        release.set()
        quitter.join(10)
        assert not quitter.is_alive()

    monkeypatch.setattr(tray, "_run_tray_icon", fake_run_tray)
    assert tray.main(["--data-root", str(tmp_path), "--no-open", "--port", "18965"]) == 0
    assert finished.is_set()


def test_quit_click_does_not_block_menu_and_runs_once(tmp_path: Path, monkeypatch):
    import types

    release, stopped = threading.Event(), threading.Event()
    quits: list[int] = []

    class _Icon:
        def __init__(self, _name, _image, title, menu):
            self.title = title
            self.menu = menu

        def stop(self):
            stopped.set()

        def run(self):
            quit_action = self.menu[-1]
            quit_action(self, None)
            quit_action(self, None)
            assert not stopped.is_set()
            release.set()
            assert stopped.wait(5)

    class _Menu(tuple):
        SEPARATOR = None

        def __new__(cls, *items):
            return super().__new__(cls, items)

    fake = types.SimpleNamespace(Icon=_Icon, Menu=_Menu, MenuItem=lambda _text, action, **_k: action)
    monkeypatch.setitem(sys.modules, "pystray", fake)
    monkeypatch.setattr(tray, "_load_tray_image", lambda: None)

    def on_quit():
        quits.append(1)
        release.wait(5)

    tray._run_tray_icon("http://127.0.0.1:1", tmp_path, tmp_path / "codex.log", on_quit)
    assert quits == [1]


def test_tray_restart_clears_runtime_and_releases_mutex_before_spawn(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace

    events: list[str] = []
    app = SimpleNamespace(state=SimpleNamespace())
    monkeypatch.setattr(tray, "create_app", lambda **_k: app)
    monkeypatch.setattr(tray, "acquire_single_instance_mutex", lambda: (42, False))
    monkeypatch.setattr(tray, "release_single_instance_mutex", lambda _h: events.append("mutex_released"))
    monkeypatch.setattr(tray, "_wait_for_port", lambda *_a, **_k: True)
    monkeypatch.setattr(tray, "_find_available_port", lambda *_a, **_k: 18777)

    class DummyServer:
        should_exit = False

    dummy_server = DummyServer()
    dummy_thread = SimpleNamespace(is_alive=lambda: True, join=lambda timeout=None: None)
    monkeypatch.setattr(tray, "_start_server_thread", lambda *_a, **_k: (dummy_server, dummy_thread))

    orig_remove = tray.remove_runtime_state

    def tracked_remove(root):
        orig_remove(root)
        if "runtime_removed" not in events:
            events.append("runtime_removed")

    monkeypatch.setattr(tray, "remove_runtime_state", tracked_remove)

    spawned: list[tuple[list[str], dict]] = []

    def fake_popen(cmd, **kwargs):
        events.append("spawned")
        assert not tray.runtime_state_path(tmp_path).exists()
        spawned.append((cmd, kwargs))

    monkeypatch.setattr(tray.subprocess, "Popen", fake_popen)
    monkeypatch.setattr("stellaris_codex.version_info.get_head_commit", lambda: None)

    def fake_run_tray(_url, _data_root, _log_path, _on_quit):
        app.state.restart_fn()

    monkeypatch.setattr(tray, "_run_tray_icon", fake_run_tray)

    rc = tray.main(["--data-root", str(tmp_path), "--no-open", "--port", "18777"])
    assert rc == 0
    assert events == ["runtime_removed", "mutex_released", "spawned"]
    cmd, kwargs = spawned[0]
    assert "-m" in cmd and "stellaris_codex.tray" in cmd
    assert "--port" in cmd and "18777" in cmd and "--no-open" in cmd
    assert kwargs["env"]["CODEX_RESTARTING"] == "1"


def test_tray_restart_logs_error_when_spawn_fails(tmp_path: Path, monkeypatch, caplog):
    from types import SimpleNamespace

    app = SimpleNamespace(state=SimpleNamespace())
    monkeypatch.setattr(tray, "create_app", lambda **_k: app)
    monkeypatch.setattr(tray, "acquire_single_instance_mutex", lambda: (None, False))
    monkeypatch.setattr(tray, "_wait_for_port", lambda *_a, **_k: True)
    monkeypatch.setattr(tray, "_find_available_port", lambda *_a, **_k: 18778)
    monkeypatch.setattr(
        tray,
        "_start_server_thread",
        lambda *_a, **_k: (SimpleNamespace(should_exit=False), SimpleNamespace(is_alive=lambda: True, join=lambda timeout=None: None)),
    )

    def fail_popen(*_a, **_k):
        raise OSError("spawn failed")

    monkeypatch.setattr(tray.subprocess, "Popen", fail_popen)
    monkeypatch.setattr(tray, "_run_tray_icon", lambda *_a: app.state.restart_fn())

    with caplog.at_level("ERROR", logger=tray.logger.name):
        rc = tray.main(["--data-root", str(tmp_path), "--no-open", "--port", "18778"])

    assert rc == 0
    assert any("Failed to start replacement Codex process" in rec.message for rec in caplog.records)
