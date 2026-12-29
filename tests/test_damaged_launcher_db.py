"""A damaged launcher-v2.sqlite never stops Codex from starting, and is never written to."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from stellaris_codex.api.app import create_app
from stellaris_codex.env import discover_paths
from stellaris_codex.model.types import Playset, PlaysetItem
from stellaris_codex.playsets import paradox_sync
from stellaris_codex.playsets.paradox_sync import (
    LauncherDatabaseError,
    SchemaMismatchError,
    apply_playset_to_paradox,
    find_launcher_playset,
    import_from_sqlite,
    list_sqlite_playsets,
)
from test_saves_api import _mock_paradox_idle, _setup_env

DAMAGED = b"this is not an SQLite database\n" * 200
ALPHA = "mod/ugc_111111111.mod"


def _playset() -> Playset:
    items = [PlaysetItem(type="mod", registry_id=ALPHA)]
    return Playset(slug="p", name="P", source="codex", updated_at="2026-12-29T00:00:00Z", items=items)


def _damage(user: Path) -> Path:
    db = user / "launcher-v2.sqlite"
    db.write_bytes(DAMAGED)
    return db


def _user_files(user: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in user.iterdir() if p.is_file()}


def _start(game: Path, user: Path, data: Path) -> TestClient:
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    return TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})


@pytest.fixture
def damaged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _mock_paradox_idle(monkeypatch)
    game, user, data, _ = _setup_env(tmp_path)
    (user / "dlc_load.json").write_text(json.dumps({"enabled_mods": [ALPHA]}), encoding="utf-8")
    db = _damage(user)
    return game, user, data, db


def test_first_start_falls_back_to_dlc_load_and_names_the_file(damaged) -> None:
    game, user, data, db = damaged
    before = _user_files(user)

    client = _start(game, user, data)

    status = client.get("/api/status").json()
    assert status["active_playset_slug"] == "default"
    active = client.get("/api/playsets/default").json()
    assert [i["registry_id"] for i in active["items"]] == [ALPHA]
    warnings = [w for w in status["parse_warnings"] if str(db) in w]
    assert len(warnings) == 1
    assert "not imported from the Paradox Launcher" in warnings[0]
    # Nothing in the Stellaris user folder was changed or added (no journal, no backup).
    assert _user_files(user) == before


def test_later_starts_are_not_affected(damaged) -> None:
    game, user, data, db = damaged
    _start(game, user, data)

    status = _start(game, user, data).get("/api/status").json()
    assert status["active_playset_slug"] == "default"
    assert not [w for w in status["parse_warnings"] if str(db) in w]


def test_routes_report_the_damaged_file_and_write_nothing(damaged) -> None:
    game, user, data, db = damaged
    client = _start(game, user, data)
    before = _user_files(user)

    listing = client.get("/api/playsets/paradox")
    assert listing.status_code == 200
    assert listing.json()["sqlite_playsets"] == []

    imported = client.post("/api/playsets/import/paradox", json={"source": "sqlite"})
    assert imported.status_code == 422
    assert str(db) in imported.json()["detail"]

    applied = client.post("/api/playsets/default/apply")
    assert applied.status_code == 422, applied.text
    assert str(db) in applied.json()["detail"]

    assert _user_files(user) == before


def test_readers_raise_launcher_database_error(tmp_path: Path) -> None:
    db = _damage(tmp_path)
    playset = _playset()

    for call in (
        lambda: list_sqlite_playsets(tmp_path),
        lambda: import_from_sqlite(tmp_path),
        lambda: find_launcher_playset(playset, tmp_path, ()),
        lambda: apply_playset_to_paradox(playset, tmp_path, force_check_processes=False),
    ):
        with pytest.raises(LauncherDatabaseError) as info:
            call()
        assert isinstance(info.value, SchemaMismatchError)
        assert str(db) in str(info.value)
    assert db.read_bytes() == DAMAGED
    assert sorted(p.name for p in tmp_path.iterdir()) == ["launcher-v2.sqlite"]


def test_error_during_the_write_rolls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, user, _, _ = _setup_env(tmp_path)
    dlc = user / "dlc_load.json"
    db = user / "launcher-v2.sqlite"
    dlc_before = dlc.read_bytes()
    with sqlite3.connect(db) as con:
        rows_before = con.execute("SELECT * FROM playsets ORDER BY id").fetchall()
    con.close()

    def malformed(_con: sqlite3.Connection) -> list[tuple[str, str]]:
        raise sqlite3.DatabaseError("database disk image is malformed")

    monkeypatch.setattr(paradox_sync, "_live_playsets", malformed)
    playset = _playset()

    with pytest.raises(LauncherDatabaseError, match="malformed"):
        apply_playset_to_paradox(playset, user, force_check_processes=False)

    assert dlc.read_bytes() == dlc_before
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT * FROM playsets ORDER BY id").fetchall() == rows_before
    con.close()
