"""Unit tests for frozen-bundle runtime path resolution and MinGit discovery."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from stellaris_codex import env, runtime
from stellaris_codex.api.app import create_app
from stellaris_codex.env import _load_config
from stellaris_codex.model.types import StellarisPaths
from stellaris_codex.patch.workspace import PatchWorkspace


def test_runtime_unfrozen_defaults(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    repo_root = Path(runtime.__file__).resolve().parent.parent
    assert runtime.is_frozen() is False
    assert runtime.bundle_dir() == repo_root
    assert runtime.install_dir() == repo_root


def test_runtime_frozen_meipass_vs_install_dir(tmp_path: Path, monkeypatch):
    exe_dir = tmp_path / "install"
    meipass_dir = tmp_path / "meipass"
    exe_dir.mkdir()
    meipass_dir.mkdir()
    fake_exe = exe_dir / "CodexStellaris.exe"
    fake_exe.write_bytes(b"")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass_dir), raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))

    assert runtime.is_frozen() is True
    assert runtime.bundle_dir() == meipass_dir
    assert runtime.install_dir() == exe_dir
    assert runtime.bundled_git_path() is None

    # Fallback under _MEIPASS
    meipass_git = meipass_dir / "mingit" / "cmd" / "git.exe"
    meipass_git.parent.mkdir(parents=True)
    meipass_git.write_bytes(b"")
    assert runtime.bundled_git_path() == meipass_git

    # Prefer install_dir over _MEIPASS when both exist
    install_git = exe_dir / "mingit" / "cmd" / "git.exe"
    install_git.parent.mkdir(parents=True)
    install_git.write_bytes(b"")
    assert runtime.bundled_git_path() == install_git


def test_create_app_uses_frozen_static_dir(tmp_path: Path, monkeypatch):
    bundle = tmp_path / "bundle"
    static_dir = bundle / "stellaris_codex" / "static"
    static_dir.mkdir(parents=True)
    (static_dir / "index.html").write_text("<html><body>FROZEN_INDEX</body></html>", encoding="utf-8")

    monkeypatch.setattr("stellaris_codex.api.app.is_frozen", lambda: True)
    monkeypatch.setattr("stellaris_codex.api.app.bundle_dir", lambda: bundle)

    paths = StellarisPaths(game_dir=None, user_dir=None, workshop_dir=None)
    app = create_app(paths=paths, data_root=tmp_path / "data", defer_index=True)
    client = TestClient(app, base_url="http://127.0.0.1:8765")
    resp = client.get("/")
    assert resp.status_code == 200
    assert "FROZEN_INDEX" in resp.text


def test_load_config_omits_package_root_when_frozen(tmp_path: Path, monkeypatch):
    cwd = tmp_path / "empty_cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)

    pkg_root = tmp_path / "pkg"
    env_file = pkg_root / "stellaris_codex" / "env.py"
    env_file.parent.mkdir(parents=True)
    env_file.write_text("", encoding="utf-8")
    (pkg_root / "config.json").write_text(json.dumps({"game_dir": "from_pkg"}), encoding="utf-8")

    monkeypatch.setattr(env, "__file__", str(env_file))

    # Unfrozen: package-root config.json is read (bypassing conftest.py's stub)
    monkeypatch.setattr(env, "is_frozen", lambda: False)
    assert _load_config(None, [], tmp_path / "data") == {"game_dir": "from_pkg"}

    # Frozen: package-root config.json is ignored
    monkeypatch.setattr(env, "is_frozen", lambda: True)
    assert _load_config(None, [], tmp_path / "data") == {}


def test_workspace_prefers_bundled_git_when_frozen_and_hides_console(tmp_path: Path, monkeypatch):
    ws = PatchWorkspace(tmp_path / "patches")
    bundled = tmp_path / "mingit" / "cmd" / "git.exe"

    # Frozen prefers bundled git over PATH
    monkeypatch.setattr("stellaris_codex.runtime.is_frozen", lambda: True)
    monkeypatch.setattr("stellaris_codex.runtime.bundled_git_path", lambda: bundled)
    monkeypatch.setattr("stellaris_codex.runtime.shutil.which", lambda _name: "C:/system/git.exe")
    assert ws._require_git() == str(bundled)

    # Unfrozen prefers PATH git over bundled git
    monkeypatch.setattr("stellaris_codex.runtime.is_frozen", lambda: False)
    assert ws._require_git() == "C:/system/git.exe"

    # Verify CREATE_NO_WINDOW is passed on win32
    captured: dict = {}

    def fake_run(*args, **kwargs):
        captured.update(kwargs)
        return subprocess.CompletedProcess(args=args[0], returncode=0, stdout="", stderr="")

    monkeypatch.setattr("stellaris_codex.patch.workspace.sys.platform", "win32")
    monkeypatch.setattr("stellaris_codex.patch.workspace.subprocess.CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr("stellaris_codex.patch.workspace.subprocess.run", fake_run)
    ws._run_git(["status"])
    assert captured["creationflags"] == 0x08000000


def test_resolve_git_executable_returns_none_when_missing(monkeypatch):
    monkeypatch.setattr("stellaris_codex.runtime.bundled_git_path", lambda: None)
    monkeypatch.setattr("stellaris_codex.runtime.shutil.which", lambda _name: None)

    monkeypatch.setattr("stellaris_codex.runtime.is_frozen", lambda: False)
    assert runtime.resolve_git_executable() is None

    monkeypatch.setattr("stellaris_codex.runtime.is_frozen", lambda: True)
    assert runtime.resolve_git_executable() is None


def test_system_dll_search_resets_and_restores_only_when_frozen_on_windows(monkeypatch):
    calls: list[str | None] = []
    monkeypatch.setattr(runtime, "_set_dll_directory", calls.append)
    monkeypatch.setattr(runtime, "bundle_dir", lambda: Path("bundle"))

    monkeypatch.setattr(runtime.sys, "platform", "win32")
    monkeypatch.setattr(runtime, "is_frozen", lambda: False)
    with runtime.system_dll_search():
        pass
    assert calls == []

    monkeypatch.setattr(runtime, "is_frozen", lambda: True)
    try:
        with runtime.system_dll_search():
            assert calls == [None]
            raise OSError("launch failed")
    except OSError:
        pass
    assert calls == [None, "bundle"]


def test_direct_launch_starts_game_with_system_dll_search(tmp_path: Path, monkeypatch):
    from contextlib import contextmanager

    from stellaris_codex.api.routers import system

    events: list[str] = []

    @contextmanager
    def fake_search():
        events.append("reset")
        yield
        events.append("restore")

    monkeypatch.setattr(system, "system_dll_search", fake_search)
    monkeypatch.setattr(system.subprocess, "Popen", lambda *_a, **_k: events.append("launch"))
    game = tmp_path / "game"
    game.mkdir()
    (game / ("stellaris.exe" if sys.platform == "win32" else "stellaris")).write_bytes(b"")
    paths = StellarisPaths(game_dir=game, user_dir=None, workshop_dir=None)
    client = TestClient(
        create_app(paths=paths, data_root=tmp_path / "data", defer_index=False),
        base_url="http://127.0.0.1:8765",
        headers={"X-Codex-Request": "1"},
    )
    assert client.post("/api/launch", json={"mode": "direct"}).status_code == 200
    assert events == ["reset", "launch", "restore"]
