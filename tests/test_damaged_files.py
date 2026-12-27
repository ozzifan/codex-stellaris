"""Damaged store and config files are skipped, left as they are, and named in the status."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from stellaris_codex import env
from stellaris_codex.api.app import create_app
from stellaris_codex.cli import main
from stellaris_codex.env import _load_config, discover_paths

BAD = b"{ not json"


def _dirs(tmp_path: Path) -> tuple[Path, Path]:
    game, user = tmp_path / "game", tmp_path / "user"
    game.mkdir()
    (user / "mod").mkdir(parents=True)
    return game, user


def _client(tmp_path: Path) -> TestClient:
    game, user = _dirs(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=tmp_path / "data")
    return TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})


def _warnings(client: TestClient) -> list[str]:
    return client.get("/api/status").json()["parse_warnings"]


@pytest.mark.parametrize("content", [BAD, b"[]", b'{"slug": "x", "items": 5}'])
def test_status_names_an_unreadable_playset_and_snapshot(tmp_path: Path, content: bytes) -> None:
    client = _client(tmp_path)
    assert client.post("/api/playsets", json={"name": "Good", "slug": "good"}).status_code == 200
    assert _warnings(client) == []
    playsets = tmp_path / "data" / "playsets"
    broken = playsets / "broken.json"
    snapshot = playsets / ".snapshots" / "good" / "20260101-000000-000000-abcdef.json"
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    for path in (broken, snapshot):
        path.write_bytes(content)

    warnings = _warnings(client)
    assert len([w for w in warnings if str(broken) in w]) == 1
    assert len([w for w in warnings if str(snapshot) in w]) == 1
    assert broken.read_bytes() == snapshot.read_bytes() == content


@pytest.mark.parametrize("content", [BAD, b"[]"])
def test_status_names_an_unreadable_patch(tmp_path: Path, content: bytes) -> None:
    client = _client(tmp_path)
    for slug in ("good", "broken"):
        assert client.post("/api/patches", json={"name": slug, "slug": slug}).status_code == 200
    meta = tmp_path / "data" / "codex_patches" / "broken" / "patch.json"
    meta.write_bytes(content)

    assert len([w for w in _warnings(client) if str(meta) in w]) == 1
    assert [p["slug"] for p in client.get("/api/patches").json()["patches"]] == ["good"]
    assert meta.read_bytes() == content


def test_status_checks_files_under_the_lock_and_once_per_change(tmp_path: Path, monkeypatch) -> None:
    """On Windows a save fails while another thread has the same file open."""
    client = _client(tmp_path)
    assert client.post("/api/playsets", json={"name": "Good", "slug": "good"}).status_code == 200
    assert client.post("/api/patches", json={"name": "p", "slug": "p"}).status_code == 200
    state = client.app.state.codex
    data = tmp_path / "data"
    checked = {data / "playsets" / "good.json", data / "codex_patches" / "p" / "patch.json"}
    real_read = Path.read_text
    owned: list[bool] = []

    def read_text(self: Path, *args, **kwargs) -> str:
        if self in checked:
            owned.append(state._lock._is_owned())
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    assert _warnings(client) == []
    assert owned and all(owned)

    reads: list[Path] = []
    monkeypatch.setattr(
        Path, "read_text", lambda self, *a, **k: (reads.append(self), real_read(self, *a, **k))[1]
    )
    assert state.store.unreadable_files() == state.workspace.unreadable_patches() == []
    assert reads == []


@pytest.mark.parametrize("content", [BAD, b"[]", b'{"slug": "good", "items": [1]}', b"{}"])
def test_active_playset_damaged_while_running_is_named(tmp_path: Path, content: bytes) -> None:
    client = _client(tmp_path)
    assert client.post("/api/playsets", json={"name": "Good", "slug": "good"}).status_code == 200
    assert client.post("/api/playsets/good/activate").status_code == 200
    path = tmp_path / "data" / "playsets" / "good.json"
    path.write_bytes(content)
    assert any(str(path) in w for w in _warnings(client))
    assert client.post("/api/reindex").status_code == 200
    assert path.read_bytes() == content


@pytest.mark.parametrize("content", [BAD, b"[]", b'{"slug": "good", "items": [1]}', b"\xff\xfe"])
def test_using_a_damaged_playset_or_snapshot_names_the_file(tmp_path: Path, content: bytes) -> None:
    client = _client(tmp_path)
    assert client.post("/api/playsets", json={"name": "Good", "slug": "good"}).status_code == 200
    made = client.post("/api/playsets/good/snapshots", json={})
    assert made.status_code == 200
    root = tmp_path / "data" / "playsets"
    snapshot = next(p for p in root.rglob("*.json") if p.parent != root)
    snapshot.write_bytes(content)
    restored = client.post(f"/api/playsets/good/snapshots/{snapshot.stem}/restore")
    assert restored.status_code >= 400
    assert snapshot.name in restored.json()["detail"]

    path = root / "good.json"
    path.write_bytes(content)
    for method, url, body in [
        ("GET", "/api/playsets/good", None),
        ("PUT", "/api/playsets/good", {"items": []}),
        ("POST", "/api/playsets/good/activate", None),
        ("POST", "/api/playsets/good/snapshots", {}),
    ]:
        response = client.request(method, url, json=body)
        assert response.status_code >= 400
        assert "good.json" in response.json()["detail"], url
    assert path.read_bytes() == content


def test_startup_import_leaves_a_damaged_default_playset(tmp_path: Path) -> None:
    game, user = _dirs(tmp_path)
    (user / "dlc_load.json").write_text(
        json.dumps({"enabled_mods": ["mod/ugc_1.mod"]}), encoding="utf-8"
    )
    damaged = tmp_path / "data" / "playsets" / "default.json"
    damaged.parent.mkdir(parents=True)
    damaged.write_bytes(BAD)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=tmp_path / "data")
    client = TestClient(app, base_url="http://127.0.0.1:8765")
    assert damaged.read_bytes() == BAD
    assert any(str(damaged) in w for w in _warnings(client))
    assert client.get("/api/status").json()["active_playset_slug"] == "default-2"


@pytest.mark.parametrize("content", [BAD, b"[]", b'{"game_dir": "\xff"}'])
def test_unusable_config_is_reported(tmp_path: Path, content: bytes) -> None:
    game, user = _dirs(tmp_path)
    config = tmp_path / "config.json"
    config.write_bytes(content)
    paths = discover_paths(game_dir=game, user_dir=user, config_path=config)
    assert len([e for e in paths.errors if str(config) in e]) == 1
    client = TestClient(
        create_app(paths=paths, data_root=tmp_path / "data"), base_url="http://127.0.0.1:8765"
    )
    assert any(str(config) in w for w in _warnings(client))


def test_missing_config_is_silent(tmp_path: Path) -> None:
    game, user = _dirs(tmp_path)
    assert discover_paths(game_dir=game, user_dir=user, config_path=tmp_path / "no.json").errors == []


def test_non_object_config_falls_through_to_the_next_candidate(tmp_path: Path, monkeypatch) -> None:
    cwd, repo = tmp_path / "cwd", tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    cwd.mkdir()
    (cwd / "config.json").write_text("[]", encoding="utf-8")
    (repo / "config.json").write_text(json.dumps({"game_dir": "G"}), encoding="utf-8")
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(env, "__file__", str(repo / "pkg" / "env.py"))
    errors: list[str] = []
    assert _load_config(None, errors) == {"game_dir": "G"}
    assert len(errors) == 1 and str(cwd / "config.json") in errors[0]


def test_check_prints_a_config_error(tmp_path: Path, monkeypatch, capsys) -> None:
    game, user = _dirs(tmp_path)
    config = tmp_path / "config.json"
    config.write_bytes(BAD)
    monkeypatch.setattr(env, "_load_config", lambda _path, errors, _root=None: _load_config(config, errors))
    args = ["--check", "--game-dir", str(game), "--user-dir", str(user)]
    assert main([*args, "--data-root", str(tmp_path / "data")]) == 0
    assert str(config) in capsys.readouterr().out


@pytest.mark.parametrize("create_auto_snapshot", [True, False])
@pytest.mark.parametrize("content", [BAD, b"[]", b'{"slug": "good", "items": [1]}'])
def test_save_playset_refuses_to_overwrite_damaged_file(
    tmp_path: Path, content: bytes, create_auto_snapshot: bool
) -> None:
    from stellaris_codex.model.types import Playset
    from stellaris_codex.playsets.store import DamagedPlaysetFileError, PlaysetStore

    store = PlaysetStore(tmp_path / "playsets")
    path = tmp_path / "playsets" / "good.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(content)

    with pytest.raises(DamagedPlaysetFileError):
        store.save_playset(
            Playset(slug="good", name="Good", source="manual", updated_at="", items=[]),
            create_auto_snapshot=create_auto_snapshot,
        )
    assert path.read_bytes() == content


def test_load_config_skips_symlink_loop_candidate(tmp_path: Path, monkeypatch) -> None:
    cwd, repo = tmp_path / "cwd", tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    cwd.mkdir()
    loop_cfg = cwd / "config.json"
    (repo / "config.json").write_text(json.dumps({"game_dir": "G"}), encoding="utf-8")
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(env, "__file__", str(repo / "pkg" / "env.py"))

    real_resolve = Path.resolve

    def fail_loop(self: Path, *args, **kwargs) -> Path:
        if self == loop_cfg:
            raise RuntimeError("Symlink loop")
        return real_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", fail_loop)
    errors: list[str] = []
    assert _load_config(None, errors) == {"game_dir": "G"}
    assert errors == []


def test_load_config_deduplicates_data_root_and_repo_root(tmp_path: Path, monkeypatch) -> None:
    cwd, repo = tmp_path / "cwd", tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    cwd.mkdir()
    (repo / "config.json").write_text("[]", encoding="utf-8")
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(env, "__file__", str(repo / "pkg" / "env.py"))
    errors: list[str] = []
    assert _load_config(None, errors, data_root=repo) == {}
    assert len(errors) == 1
