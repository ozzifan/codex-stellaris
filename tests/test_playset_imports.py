"""Playset imports: no overwriting, no duplicate mods, no empty playsets, and locking."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from stellaris_codex.api.app import create_app
from stellaris_codex.env import discover_paths

A, B = "mod/ugc_111.mod", "mod/ugc_222.mod"


def _sqlite(user: Path, registry_ids: list[str]) -> None:
    con = sqlite3.connect(user / "launcher-v2.sqlite")
    con.executescript(
        """
        CREATE TABLE playsets (id TEXT PRIMARY KEY, name TEXT, isActive INTEGER,
            loadOrder TEXT, createdOn TEXT, updatedOn TEXT);
        CREATE TABLE mods (id TEXT PRIMARY KEY, gameRegistryId TEXT, steamId TEXT,
            displayName TEXT, status TEXT);
        CREATE TABLE playsets_mods (playsetId TEXT, modId TEXT, enabled INTEGER, position INTEGER);
        INSERT INTO playsets VALUES ('p1', 'Launcher Set', 1, 'custom', '2026-01-01', '2026-01-01');
        """
    )
    for pos, reg in enumerate(registry_ids):
        con.execute("INSERT INTO mods VALUES (?, ?, '', ?, 'ready')", (f"m{pos}", reg, reg))
        con.execute("INSERT INTO playsets_mods VALUES ('p1', ?, ?, ?)", (f"m{pos}", pos == 0, pos))
    con.commit()
    con.close()


def _app(tmp_path: Path, *, sqlite_mods: list[str] | None = None, dlc_mods: list[str] | None = None):
    game, user = tmp_path / "game", tmp_path / "user"
    game.mkdir()
    (user / "mod").mkdir(parents=True)
    if sqlite_mods is not None:
        _sqlite(user, sqlite_mods)
    if dlc_mods is not None:
        (user / "dlc_load.json").write_text(json.dumps({"enabled_mods": dlc_mods}), encoding="utf-8")
    return create_app(
        paths=discover_paths(game_dir=game, user_dir=user), data_root=tmp_path / "data"
    )


def _client(app: Any) -> TestClient:
    client = TestClient(
        app,
        base_url="http://127.0.0.1:8765",
        headers={"X-Codex-Request": "1"},
        raise_server_exceptions=False,
    )
    res = client.post(
        "/api/playsets",
        json={
            "name": "Mine",
            "slug": "mine",
            "items": [{"type": "mod", "registry_id": A, "enabled": True}],
        },
    )
    assert res.status_code == 200, res.text
    assert client.post("/api/playsets/mine/activate").status_code == 200
    return client


def _import(client: TestClient, source: str, **extra: Any):
    if source in ("sqlite", "dlc_load"):
        return client.post("/api/playsets/import/paradox", json={"source": source, **extra})
    if source == "collection":
        return client.post("/api/playsets/import/collection", json={"collection": "555555", **extra})
    mods = [
        {"steamId": "111", "enabled": True, "position": 0},
        {"steamId": "222", "enabled": True, "position": 1},
        {"steamId": "111", "enabled": False, "position": 2},
    ]
    return client.post("/api/playsets/import/json", json={"data": {"name": "J", "mods": mods}, **extra})


SOURCES = ["sqlite", "dlc_load", "collection", "json"]


@pytest.fixture
def ready(tmp_path: Path, monkeypatch):
    app = _app(tmp_path, sqlite_mods=[A, B, A], dlc_mods=[A, B, A])
    monkeypatch.setattr(
        app.state.codex.steam_client, "fetch_collection_details", lambda cid: ["111", "222", "111"]
    )
    return app, _client(app)


@pytest.mark.parametrize("source", SOURCES)
def test_import_refuses_an_existing_slug(ready, tmp_path: Path, source: str) -> None:
    _, client = ready
    path = tmp_path / "data" / "playsets" / "mine.json"
    before = path.read_bytes()
    res = _import(client, source, slug="mine")
    assert res.status_code == 409, res.text
    assert "mine" in res.json()["detail"]
    assert path.read_bytes() == before


def test_import_does_not_take_the_slug_of_a_damaged_playset(ready, tmp_path: Path) -> None:
    _, client = ready
    damaged = tmp_path / "data" / "playsets" / "j.json"
    damaged.write_text("{ broken", encoding="utf-8")
    res = _import(client, "json")
    assert res.status_code == 200
    assert res.json()["slug"] == "j-2"
    assert damaged.read_text(encoding="utf-8") == "{ broken"


@pytest.mark.parametrize("source", SOURCES)
def test_import_keeps_the_first_of_duplicate_mods(ready, source: str) -> None:
    _, client = ready
    res = _import(client, source)
    assert res.status_code == 200, res.text
    playset = res.json().get("playset", res.json())
    assert [i["registry_id"] for i in playset["items"]] == [A, B]
    assert playset["items"][0]["enabled"] is True
    rename = client.put(f"/api/playsets/{playset['slug']}", json={"name": "Renamed"})
    assert rename.status_code == 200, rename.text


@pytest.mark.parametrize("source", ["sqlite", "dlc_load"])
def test_first_run_import_keeps_the_first_of_duplicate_mods(tmp_path: Path, source: str) -> None:
    app = _app(tmp_path, **{"sqlite_mods" if source == "sqlite" else "dlc_mods": [A, B, A]})
    playset = app.state.codex.get_active_playset()
    assert [i.registry_id for i in playset.items] == [A, B]


@pytest.mark.parametrize(
    "data",
    [
        {"name": "X", "mods": ["111"]},
        {"name": "X", "mods": {"steamId": "111"}},
        {"name": "X", "mods": [{"steamId": "111", "position": "first"}]},
        {"name": "X", "mods": [{"steamId": "111", "position": [1]}]},
        {"name": "X", "mods": []},
        {"name": "X", "mods": [{"displayName": "local only"}]},
        {"name": "X"},
        [{"steamId": "111"}],
        "text",
    ],
)
def test_json_import_without_usable_mods_changes_nothing(ready, data: Any) -> None:
    _, client = ready
    before = client.get("/api/playsets").json()
    res = client.post("/api/playsets/import/json", json={"data": data, "activate": True})
    assert res.status_code == 400, res.text
    assert "mods" in res.json()["detail"]
    assert client.get("/api/playsets").json() == before


@pytest.mark.parametrize("warning", ["", "Steam collection request failed; using cached collection (x)"])
def test_empty_collection_import_changes_nothing(ready, monkeypatch, warning: str) -> None:
    app, client = ready
    steam = app.state.codex.steam_client
    monkeypatch.setattr(steam, "fetch_collection_details", lambda cid: [])
    monkeypatch.setattr(steam, "last_warnings", [warning] if warning else [])
    before = client.get("/api/playsets").json()
    res = _import(client, "collection", activate=True)
    assert res.status_code == 400, res.text
    assert "555555" in res.json()["detail"]
    assert warning in res.json()["detail"]
    assert client.get("/api/playsets").json() == before


@pytest.mark.parametrize("source", ["sqlite", "dlc_load"])
def test_empty_launcher_import_changes_nothing(tmp_path: Path, source: str) -> None:
    client = _client(_app(tmp_path, sqlite_mods=[], dlc_mods=[]))
    before = client.get("/api/playsets").json()
    res = _import(client, source, activate=True)
    assert res.status_code == 400, res.text
    assert "no mods" in res.json()["detail"]
    assert client.get("/api/playsets").json() == before


def test_playset_writes_hold_the_state_lock(ready, monkeypatch) -> None:
    app, client = ready
    state = app.state.codex
    held: list[tuple[str, bool]] = []

    def spy(owner: Any, name: str) -> None:
        original = getattr(owner, name)

        def wrapper(*args: Any, **kwargs: Any) -> Any:
            held.append((name, state._lock._is_owned()))
            return original(*args, **kwargs)

        monkeypatch.setattr(owner, name, wrapper)

    for method in ("get_playset", "save_playset", "create_snapshot", "restore_snapshot"):
        spy(state.store, method)
    spy(state.steam_client, "fetch_collection_details")

    def check(expected: str, res: Any) -> None:
        assert res.status_code == 200, res.text
        calls = [h for h in held if h[0] != "fetch_collection_details"]
        assert expected in [name for name, _ in calls]
        assert all(owned for _, owned in calls), held
        assert all(not owned for name, owned in held if name == "fetch_collection_details")
        held.clear()

    check("save_playset", _import(client, "sqlite", activate=False))
    check("save_playset", _import(client, "collection", activate=False))
    snap = client.post("/api/playsets/mine/snapshots", json={"label": "x"})
    check("create_snapshot", snap)
    check(
        "restore_snapshot",
        client.post(f"/api/playsets/mine/snapshots/{snap.json()['snapshot_id']}/restore"),
    )
    check("get_playset", client.post("/api/playsets/mine/fix-dependencies/apply", json={}))
