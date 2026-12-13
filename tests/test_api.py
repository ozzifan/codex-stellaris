from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from stellaris_codex.api.app import create_app
from stellaris_codex.cli import main as cli_main
from stellaris_codex.env import discover_paths


def _create_sqlite_db(user_dir: Path) -> None:
    db_path = user_dir / "launcher-v2.sqlite"
    con = sqlite3.connect(db_path)
    con.executescript(
        """
        CREATE TABLE playsets (
            id CHAR(36) PRIMARY KEY,
            name TEXT,
            isActive INTEGER,
            loadOrder TEXT,
            createdOn INTEGER
        );
        CREATE TABLE mods (
            id CHAR(36) PRIMARY KEY,
            gameRegistryId TEXT
        );
        CREATE TABLE playsets_mods (
            playsetId CHAR(36),
            modId CHAR(36),
            enabled INTEGER,
            position INTEGER
        );
        INSERT INTO playsets (id, name, isActive, loadOrder, createdOn)
        VALUES ('ps-1', 'Paradox Active', 1, 'custom', 1700000000000);
        INSERT INTO mods (id, gameRegistryId)
        VALUES ('m-1', 'mod/ugc_683230077.mod');
        INSERT INTO playsets_mods (playsetId, modId, enabled, position)
        VALUES ('ps-1', 'm-1', 1, 0);
        """
    )
    con.commit()
    con.close()


def _setup_fixture_env(tmp_path: Path, with_sqlite: bool = False) -> tuple[Path, Path, Path]:
    game = tmp_path / "game"
    user = tmp_path / "user"
    data = tmp_path / "data"
    (game / "common" / "buildings").mkdir(parents=True)
    (game / "launcher-settings.json").write_text(
        json.dumps({"version": "4.5.4", "rawVersion": "v4.5.4", "modsCompatibilityVersion": "4.5"}),
        encoding="utf-8",
    )
    (game / "common" / "buildings" / "00_b.txt").write_text("b_1 = { cost = 100 }\n", encoding="utf-8")

    mod1_root = tmp_path / "ws" / "683230077"
    (mod1_root / "common" / "buildings").mkdir(parents=True)
    (mod1_root / "common" / "buildings" / "zz_b.txt").write_text("b_1 = { cost = 200 }\n", encoding="utf-8")

    mod2_root = tmp_path / "ws" / "999999999"
    (mod2_root / "common" / "buildings").mkdir(parents=True)
    (mod2_root / "common" / "buildings" / "mm_b.txt").write_text("b_1 = { cost = 150 }\n", encoding="utf-8")

    (user / "mod").mkdir(parents=True)
    (user / "mod" / "ugc_683230077.mod").write_text(
        f'name="NSC3"\npath="{mod1_root.as_posix()}"\nremote_file_id="683230077"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    (user / "mod" / "ugc_999999999.mod").write_text(
        f'name="OtherMod"\npath="{mod2_root.as_posix()}"\nremote_file_id="999999999"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    (user / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": ["mod/ugc_683230077.mod"]}),
        encoding="utf-8",
    )
    if with_sqlite:
        _create_sqlite_db(user)
    return game, user, data


def test_mod_detail_query_param_with_slash_and_slug_traversal_rejected(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app)

    status = client.get("/api/status").json()
    assert status["active_mods"] == 1
    assert status["vanilla_overrides"] >= 1

    r = client.get("/api/mods/detail", params={"registry_id": "mod/ugc_683230077.mod"})
    assert r.status_code == 200
    assert r.json()["name"] == "NSC3"

    bad = client.get("/api/playsets/..%2Fevil")
    assert bad.status_code in (400, 404, 422)

    conflicts = client.get("/api/conflicts", params={"scope": "vanilla_override"}).json()
    assert len(conflicts["items"]) == 1
    cid = conflicts["items"][0]["conflict_id"]
    diff = client.get(f"/api/conflicts/{cid}/diff", params={"left_layer": 0, "right_layer": 1})
    assert diff.status_code == 200
    assert "cost = 100" in diff.json()["left_text"]
    assert "cost = 200" in diff.json()["right_text"]

    # Reject layer not belonging to conflict
    bad_diff = client.get(f"/api/conflicts/{cid}/diff", params={"left_layer": 0, "right_layer": 99})
    assert bad_diff.status_code == 400


def test_playsets_crud_paradox_route_order_and_apply_guards(tmp_path: Path, monkeypatch):
    game, user, data = _setup_fixture_env(tmp_path, with_sqlite=True)
    monkeypatch.setattr(
        "stellaris_codex.api.app.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )
    monkeypatch.setattr(
        "stellaris_codex.playsets.paradox_sync.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app)

    # /api/playsets/paradox must match before /api/playsets/{slug}
    px = client.get("/api/playsets/paradox")
    assert px.status_code == 200
    assert len(px.json()["sqlite_playsets"]) == 1
    assert px.json()["dlc_load_available"] is True

    # Create a new playset
    created = client.post("/api/playsets", json={"name": "Custom Pack", "slug": "custom-pack"})
    assert created.status_code == 200
    assert created.json()["slug"] == "custom-pack"

    # Update playset items with two mods -> mod_conflict
    updated = client.put(
        "/api/playsets/custom-pack",
        json={
            "items": [
                {"type": "separator", "id": "sep-1", "title": "Core", "collapsed": False, "color": "#4f46e5"},
                {"type": "mod", "registry_id": "mod/ugc_999999999.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": True},
            ]
        },
    )
    assert updated.status_code == 200

    # Activate it and verify mod_conflict appears
    act = client.post("/api/playsets/custom-pack/activate")
    assert act.status_code == 200
    status = client.get("/api/status").json()
    assert status["active_playset_slug"] == "custom-pack"
    assert status["active_mods"] == 2
    assert status["mod_conflicts"] == 1
    assert status["has_unapplied_changes"] is True

    # Export JSON
    exp = client.get("/api/playsets/custom-pack/export/json")
    assert exp.status_code == 200
    assert len(exp.json()["export"]["mods"]) == 2

    # 409 when Paradox/Stellaris is running
    monkeypatch.setattr(
        "stellaris_codex.playsets.paradox_sync.get_paradox_process_status",
        lambda: {"stellaris_running": True, "launcher_running": False, "blocked_apply": True},
    )
    blocked = client.post("/api/playsets/custom-pack/apply")
    assert blocked.status_code == 409

    # Apply succeeds when not running
    monkeypatch.setattr(
        "stellaris_codex.playsets.paradox_sync.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )
    applied = client.post("/api/playsets/custom-pack/apply")
    assert applied.status_code == 200
    assert (user / "dlc_load.json.codex.bak").is_file()

    # Delete non-active playset
    deleted = client.delete("/api/playsets/paradox-active")
    assert deleted.status_code == 200


def test_cli_check_smoke(tmp_path: Path, capsys):
    game, user, data = _setup_fixture_env(tmp_path)
    rc = cli_main(
        [
            "--check",
            "--game-dir",
            str(game),
            "--user-dir",
            str(user),
            "--data-root",
            str(data),
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "4.5.4" in out
    assert "Descriptors:" in out
    assert "Active playset:" in out


def test_remaining_endpoints_filters_imports_and_schema_guard(tmp_path: Path, monkeypatch):
    game, user, data = _setup_fixture_env(tmp_path, with_sqlite=True)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app)

    # System status & reindex
    sys_st = client.get("/api/system/paradox-status")
    assert sys_st.status_code == 200
    assert "blocked_apply" in sys_st.json()

    reidx = client.post("/api/reindex", params={"full": "true"})
    assert reidx.status_code == 200
    assert reidx.json()["total_mods"] == 2

    # Mods list
    mods = client.get("/api/mods")
    assert mods.status_code == 200
    assert len(mods.json()["mods"]) == 2

    # Clone playset
    cloned = client.post("/api/playsets", json={"name": "Cloned Pack", "clone_from": "paradox-active"})
    assert cloned.status_code == 200
    assert len(cloned.json()["items"]) == 1

    # Import paradox dlc_load & json
    imp_dlc = client.post("/api/playsets/import/paradox", json={"source": "dlc_load", "name": "DLC Load Copy"})
    assert imp_dlc.status_code == 200
    imp_json = client.post(
        "/api/playsets/import/json",
        json={
            "game": "stellaris",
            "name": "JSON Pack",
            "mods": [
                {"displayName": "OtherMod", "enabled": True, "position": 0, "steamId": "999999999"},
                {"displayName": "NSC3", "enabled": True, "position": 1, "steamId": "683230077"},
            ],
        },
    )
    assert imp_json.status_code == 200
    assert imp_json.json()["slug"] == "json-pack"

    # Mock steam client for refresh and collection import
    monkeypatch.setattr(app.state.codex.steam_client, "fetch_published_file_details", lambda ids: {wid: {"publishedfileid": wid, "title": f"Mod {wid}"} for wid in ids})
    monkeypatch.setattr(app.state.codex.steam_client, "fetch_collection_details", lambda cid: ["683230077", "111222333"])

    ref = client.post("/api/steam/refresh")
    assert ref.status_code == 200
    assert ref.json()["refreshed_count"] == 2

    col = client.post("/api/playsets/import/collection", json={"collection": "https://steamcommunity.com/sharedfiles/filedetails/?id=555555", "activate": False})
    assert col.status_code == 200
    assert col.json()["missing_ids"] == ["111222333"]

    # Conflict filtering & pagination on json-pack (active)
    c_mod = client.get("/api/conflicts", params={"scope": "mod_conflict", "rule": "LIOS", "category": "common/buildings", "mod": "NSC3", "search": "b_1", "hide_identical": "true", "limit": 10, "offset": 0})
    assert c_mod.status_code == 200
    assert c_mod.json()["total"] == 1

    # Launch error cases
    assert client.post("/api/launch", json={"mode": "invalid"}).status_code == 400
    assert client.post("/api/launch", json={"mode": "direct"}).status_code == 404

    # 422 on SchemaMismatchError
    con = sqlite3.connect(user / "launcher-v2.sqlite")
    con.execute("DROP TABLE playsets_mods")
    con.execute("CREATE TABLE playsets_mods (playsetId CHAR(36), modId CHAR(36))")
    con.commit()
    con.close()
    monkeypatch.setattr(
        "stellaris_codex.playsets.paradox_sync.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )
    bad_apply = client.post("/api/playsets/json-pack/apply")
    assert bad_apply.status_code == 422

