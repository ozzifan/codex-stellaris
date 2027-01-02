from __future__ import annotations

import dataclasses
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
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
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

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
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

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
    assert (user / "dlc_load.json.codex.orig.bak").is_file()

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
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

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


def _mock_paradox_idle(monkeypatch) -> None:
    def idle():
        return {"stellaris_running": False, "launcher_running": False, "blocked_apply": False}
    monkeypatch.setattr("stellaris_codex.api.app.get_paradox_process_status", idle)
    monkeypatch.setattr("stellaris_codex.playsets.paradox_sync.get_paradox_process_status", idle)
    monkeypatch.setattr("stellaris_codex.patch.deploy.get_paradox_process_status", idle)


def test_history_route_not_shadowed_by_slug(tmp_path: Path, monkeypatch):
    game, user, data = _setup_fixture_env(tmp_path)
    _mock_paradox_idle(monkeypatch)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    created = client.post("/api/patches", json={"name": "History Check", "slug": "history-check"})
    assert created.status_code == 200

    hist = client.get("/api/patches/history")
    assert hist.status_code == 200
    payload = hist.json()
    commits = payload["commits"] if isinstance(payload, dict) else payload
    assert isinstance(commits, list)
    assert len(commits) >= 1
    assert any("history-check" in c["message"] for c in commits)


def test_patch_lifecycle_resolve_deploy_and_winning_layer(tmp_path: Path, monkeypatch):
    game, user, data = _setup_fixture_env(tmp_path, with_sqlite=True)
    _mock_paradox_idle(monkeypatch)

    # Add a local @var to mod2 so resolve-conflict extracts local_vars too
    mod2_b = tmp_path / "ws" / "999999999" / "common" / "buildings" / "mm_b.txt"
    mod2_b.write_text("@base_cost = 150\nb_1 = { cost = @base_cost }\n", encoding="utf-8")

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    # Activate a playset with both mods so b_1 is a mod_conflict
    client.post("/api/playsets", json={"name": "Two Mods", "slug": "two-mods"})
    client.put(
        "/api/playsets/two-mods",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_999999999.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": True},
            ]
        },
    )
    client.post("/api/playsets/two-mods/activate")

    conflicts = client.get("/api/conflicts", params={"scope": "mod_conflict"}).json()
    assert conflicts["total"] == 1
    c = conflicts["items"][0]
    cid = c["conflict_id"]
    assert c["patched_by"] == []

    # Pick losing layer (mod2, layer_index 1)
    mod2_layer = next(e["layer_index"] for e in c["timeline"] if e["registry_id"] == "mod/ugc_999999999.mod")

    created = client.post("/api/patches", json={"name": "Balance Fixes", "slug": "balance-fixes"})
    assert created.status_code == 200
    assert created.json()["meta"]["supported_version"] == "4.5.*"

    resolved = client.post(
        "/api/patches/balance-fixes/resolve-conflict",
        json={"conflict_id": cid, "source_layer": mod2_layer},
    )
    assert resolved.status_code == 200
    entry = resolved.json()["entry"]
    assert entry["local_vars"] == {"@base_cost": "150"}
    assert entry["target_filename"] == "~zz_codex_balance-fixes.txt"

    # GET /api/conflicts shows patched_by and hide_patched=true filters it
    annotated = client.get("/api/conflicts", params={"scope": "mod_conflict"}).json()
    assert len(annotated["items"][0]["patched_by"]) == 1
    assert annotated["items"][0]["patched_by"][0]["slug"] == "balance-fixes"
    assert annotated["items"][0]["patched_by"][0]["deployed"] is False

    hidden = client.get("/api/conflicts", params={"scope": "mod_conflict", "hide_patched": "true"}).json()
    assert hidden["total"] == 0

    # Deploy patch -> WorldIndex now shows codex_patch_balance-fixes as winner_layer
    dep = client.post("/api/patches/balance-fixes/deploy")
    assert dep.status_code == 200
    assert dep.json()["deployed"] is True

    after_deploy = client.get("/api/conflicts", params={"scope": "mod_conflict"}).json()
    win_idx = after_deploy["items"][0]["winner_layer"]
    winner_reg = next(
        e["registry_id"] for e in after_deploy["items"][0]["timeline"] if e["layer_index"] == win_idx
    )
    assert winner_reg == "mod/codex_patch_balance-fixes.mod"
    assert after_deploy["items"][0]["patched_by"][0]["deployed"] is True

    # Apply to Paradox surfaces skipped_unregistered_mods for the new local patch mod
    applied = client.post("/api/playsets/two-mods/apply")
    assert applied.status_code == 200
    assert "mod/codex_patch_balance-fixes.mod" in applied.json()["skipped_unregistered_mods"]

    # History, diff, and revert
    hist = client.get("/api/patches/history", params={"slug": "balance-fixes"}).json()["commits"]
    assert len(hist) >= 2
    latest_sha = hist[0]["sha"]
    diff = client.get(f"/api/patches/history/{latest_sha}/diff")
    assert diff.status_code == 200
    assert "balance-fixes" in diff.json()["diff"]

    rev = client.post(f"/api/patches/history/{latest_sha}/revert", json={"mode": "revert"})
    assert rev.status_code == 200

    # Undeploy & delete
    undep = client.post("/api/patches/balance-fixes/undeploy")
    assert undep.status_code == 200
    assert undep.json()["undeployed"] is True

    deleted = client.delete("/api/patches/balance-fixes")
    assert deleted.status_code == 200


def test_binary_tier1_resolve_and_deploy(tmp_path: Path, monkeypatch):
    game, user, data = _setup_fixture_env(tmp_path)
    _mock_paradox_idle(monkeypatch)

    dds_a = b"DDS \x00\xff\xfe\x80\x01\x02\x03"
    dds_b = b"DDS \x00\xaa\xbb\xcc\xdd\xee\xff"
    (tmp_path / "ws" / "999999999" / "gfx" / "interface").mkdir(parents=True)
    (tmp_path / "ws" / "999999999" / "gfx" / "interface" / "icon.dds").write_bytes(dds_a)
    (tmp_path / "ws" / "683230077" / "gfx" / "interface").mkdir(parents=True)
    (tmp_path / "ws" / "683230077" / "gfx" / "interface" / "icon.dds").write_bytes(dds_b)

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    client.post("/api/playsets", json={"name": "Two Mods", "slug": "two-mods"})
    client.put(
        "/api/playsets/two-mods",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_999999999.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": True},
            ]
        },
    )
    client.post("/api/playsets/two-mods/activate")

    conflicts = client.get("/api/conflicts", params={"tier": "file"}).json()
    dds_conflict = next(c for c in conflicts["items"] if c["key"] == "gfx/interface/icon.dds")
    mod1_layer = next(
        e["layer_index"] for e in dds_conflict["timeline"] if e["registry_id"] == "mod/ugc_999999999.mod"
    )

    client.post("/api/patches", json={"name": "Art Patch", "slug": "art-patch"})
    res = client.post(
        "/api/patches/art-patch/resolve-conflict",
        json={"conflict_id": dds_conflict["conflict_id"], "source_layer": mod1_layer},
    )
    assert res.status_code == 200
    entry = res.json()["entry"]
    assert entry["content_kind"] == "binary"
    assert entry["content"] == ""
    assert entry["blob_path"] == f"blobs/{entry['entry_id']}.bin"

    dep = client.post("/api/patches/art-patch/deploy")
    assert dep.status_code == 200
    deployed_dds = user / "mod" / "codex_patch_art-patch" / "gfx" / "interface" / "icon.dds"
    assert deployed_dds.read_bytes() == dds_a


def test_merge_400_and_non_ascii_lios_409(tmp_path: Path, monkeypatch):
    game, user, data = _setup_fixture_env(tmp_path)
    _mock_paradox_idle(monkeypatch)

    # MERGE object conflict in common/on_actions (different filenames -> Tier 2 object conflict)
    for wid, fname, val in [("999999999", "00_oa.txt", "10"), ("683230077", "01_oa.txt", "20")]:
        oa_dir = tmp_path / "ws" / wid / "common" / "on_actions"
        oa_dir.mkdir(parents=True)
        (oa_dir / fname).write_text(f"on_game_start = {{ events = {{ test.{val} }} }}\n", encoding="utf-8")

    # Non-ASCII LIOS conflict in common/buildings
    b1 = tmp_path / "ws" / "999999999" / "common" / "buildings"
    (b1 / "00_t.txt").write_text("b_non_ascii_test = { cost = 1 }\n", encoding="utf-8")
    b2 = tmp_path / "ws" / "683230077" / "common" / "buildings"
    (b2 / "伞ow.txt").write_text("b_non_ascii_test = { cost = 2 }\n", encoding="utf-8")

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    client.post("/api/playsets", json={"name": "Two Mods", "slug": "two-mods"})
    client.put(
        "/api/playsets/two-mods",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_999999999.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": True},
            ]
        },
    )
    client.post("/api/playsets/two-mods/activate")

    client.post("/api/patches", json={"name": "Guards", "slug": "guards"})
    conflicts = client.get("/api/conflicts").json()["items"]

    oa_conflict = next(c for c in conflicts if c["category"] == "common/on_actions")
    r_merge = client.post(
        "/api/patches/guards/resolve-conflict",
        json={"conflict_id": oa_conflict["conflict_id"], "source_layer": oa_conflict["timeline"][0]["layer_index"]},
    )
    assert r_merge.status_code == 400

    b_conflict = next(c for c in conflicts if c["category"] == "common/buildings" and c["key"] == "b_non_ascii_test")
    r_non_ascii = client.post(
        "/api/patches/guards/resolve-conflict",
        json={"conflict_id": b_conflict["conflict_id"], "source_layer": b_conflict["timeline"][0]["layer_index"]},
    )
    assert r_non_ascii.status_code == 409
    assert r_non_ascii.json()["detail"]["blocking_relpath"] == "伞ow.txt"

    # Tier 1 fallback succeeds
    non_ascii_layer = next(
        e["layer_index"] for e in b_conflict["timeline"] if e["relpath"].endswith("伞ow.txt")
    )
    r_tier1 = client.post(
        "/api/patches/guards/resolve-conflict",
        json={
            "conflict_id": b_conflict["conflict_id"],
            "source_layer": non_ascii_layer,
            "tier_override": "file",
        },
    )
    assert r_tier1.status_code == 200
    assert r_tier1.json()["entry"]["tier"] == "file"
    assert r_tier1.json()["entry"]["target_filename"] == "common/buildings/伞ow.txt"


def test_validate_endpoints_and_steam_refresh_invalidation(tmp_path: Path, monkeypatch):
    game, user, data = _setup_fixture_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    baseline = client.get("/api/validate/baseline")
    assert baseline.status_code == 200
    b_data = baseline.json()
    assert "summary" in b_data
    assert "counts_by_code" in b_data
    assert "findings" in b_data
    assert "error_log_mtime" in b_data
    assert b_data["summary"]["errors"] == 0

    cand_before = client.get("/api/validate/candidates")
    assert cand_before.status_code == 200
    assert cand_before.json()["scanned"] is False
    assert cand_before.json()["total_candidates"] == 1
    assert cand_before.json()["scanned_count"] == 0

    scan = client.post("/api/validate/candidates/scan")
    assert scan.status_code == 200
    scan_data = scan.json()
    assert scan_data["scanned"] is True
    assert scan_data["scanned_count"] == 1
    assert scan_data["tier_counts"]["Conflict"] == 1
    assert scan_data["items"][0]["registry_id"] == "mod/ugc_999999999.mod"
    assert scan_data["items"][0]["risk_tier"] == "Conflict"

    cand_cached = client.get("/api/validate/candidates")
    assert cand_cached.status_code == 200
    assert cand_cached.json()["scanned"] is True

    monkeypatch.setattr(
        "stellaris_codex.playsets.steam_api.SteamWorkshopClient.fetch_published_file_details",
        lambda self, wids: {},
    )
    refresh = client.post("/api/steam/refresh")
    assert refresh.status_code == 200

    cand_after_refresh = client.get("/api/validate/candidates")
    assert cand_after_refresh.status_code == 200
    assert cand_after_refresh.json()["scanned"] is False

    # Re-scan and test What-If read-only simulation
    assert client.post("/api/validate/candidates/scan").status_code == 200
    whatif = client.post(
        "/api/validate/whatif",
        json={
            "add_mods": [{"registry_id": "mod/ugc_999999999.mod", "placement": "bottom"}],
            "disable_mods": [],
            "reorder_moves": [],
        },
    )
    assert whatif.status_code == 200
    w_data = whatif.json()
    assert w_data["summary"]["baseline_mod_conflicts"] == 0
    assert w_data["summary"]["simulated_mod_conflicts"] == 1
    assert w_data["summary"]["delta_mod_conflicts"] == 1
    assert w_data["simulated_enabled_order"] == [
        "mod/ugc_683230077.mod",
        "mod/ugc_999999999.mod",
    ]

    # Active playset must remain untouched
    ps = client.get("/api/playsets/default").json()
    enabled = [it["registry_id"] for it in ps["items"] if it["enabled"]]
    assert enabled == ["mod/ugc_683230077.mod"]

    # Playset save also invalidates candidate cache
    put_res = client.put("/api/playsets/default", json={"name": "Renamed Default"})
    assert put_res.status_code == 200
    assert client.get("/api/validate/candidates").json()["scanned"] is False

    # Re-scan, then import/json (changing active playset) must also invalidate candidate cache
    assert client.post("/api/validate/candidates/scan").status_code == 200
    assert client.get("/api/validate/candidates").json()["scanned"] is True
    imp_res = client.post(
        "/api/playsets/import/json",
        json={"name": "Imported Test Playset", "mods": [{"steamId": "1"}]},
    )
    assert imp_res.status_code == 200
    assert client.get("/api/validate/candidates").json()["scanned"] is False


def test_validate_script_impact_scan_cache_and_invalidation(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    mod1_root = tmp_path / "ws" / "683230077"
    (mod1_root / "common" / "scripted_effects").mkdir(parents=True, exist_ok=True)
    (mod1_root / "common" / "scripted_effects" / "00_test_effects.txt").write_text(
        "my_test_effect = { inline_script = missing/script_name }\n",
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    # 1. Uncached GET returns scanned=False
    before = client.get("/api/validate/script-impact")
    assert before.status_code == 200
    before_data = before.json()
    assert before_data["scanned"] is False
    assert before_data["findings"] == []
    assert before_data["override_groups"] == []
    assert before_data["summary"]["total"] == 0

    # 2. POST /scan runs analysis and returns findings
    scan = client.post("/api/validate/script-impact/scan")
    assert scan.status_code == 200
    scan_data = scan.json()
    assert scan_data["scanned"] is True
    assert scan_data["playset_slug"] == "default"
    assert scan_data["summary"]["total"] >= 1
    assert scan_data["summary"]["missing_reference"] >= 1
    assert any(
        f["kind"] == "missing_reference"
        and f["symbol"] == "missing/script_name"
        for f in scan_data["findings"]
    )

    # 3. Cached GET returns the same report
    cached = client.get("/api/validate/script-impact")
    assert cached.status_code == 200
    cached_data = cached.json()
    assert cached_data["scanned"] is True
    assert cached_data["generated_at"] == scan_data["generated_at"]
    assert cached_data["findings"] == scan_data["findings"]

    # 4. Updating active playset invalidates the cache via epoch bump
    put_res = client.put("/api/playsets/default", json={"name": "Renamed Default"})
    assert put_res.status_code == 200
    after_put = client.get("/api/validate/script-impact")
    assert after_put.status_code == 200
    assert after_put.json()["scanned"] is False

    # 5. Re-scan, then switching playset invalidates the cache
    assert client.post("/api/validate/script-impact/scan").status_code == 200
    assert client.get("/api/validate/script-impact").json()["scanned"] is True
    imp_res = client.post(
        "/api/playsets/import/json",
        json={"name": "Other Playset", "mods": [{"steamId": "1"}]},
    )
    assert imp_res.status_code == 200
    after_switch = client.get("/api/validate/script-impact")
    assert after_switch.status_code == 200
    assert after_switch.json()["scanned"] is False


def test_cli_validate_and_strict_exit_codes(tmp_path: Path, capsys):
    game, user, data = _setup_fixture_env(tmp_path)

    rc_clean = cli_main(
        [
            "--validate",
            "--game-dir",
            str(game),
            "--user-dir",
            str(user),
            "--data-root",
            str(data),
        ]
    )
    assert rc_clean == 0
    out = capsys.readouterr().out
    assert "Health" in out or "health" in out

    rc_clean_strict = cli_main(
        [
            "--validate",
            "--strict",
            "--game-dir",
            str(game),
            "--user-dir",
            str(user),
            "--data-root",
            str(data),
        ]
    )
    assert rc_clean_strict == 0

    # Introduce an error finding (missing_mod_files) by pointing enabled mod to non-existent dir
    (user / "mod" / "ugc_683230077.mod").write_text(
        'name="NSC3"\npath="Z:/does_not_exist_999"\nremote_file_id="683230077"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )

    rc_non_strict = cli_main(
        [
            "--validate",
            "--game-dir",
            str(game),
            "--user-dir",
            str(user),
            "--data-root",
            str(data),
        ]
    )
    assert rc_non_strict == 0

    rc_strict_err = cli_main(
        [
            "--validate",
            "--strict",
            "--game-dir",
            str(game),
            "--user-dir",
            str(user),
            "--data-root",
            str(data),
        ]
    )
    assert rc_strict_err == 2

    rc_missing_paths = cli_main(
        [
            "--validate",
            "--game-dir",
            str(tmp_path / "missing_game"),
            "--user-dir",
            str(user),
            "--data-root",
            str(data),
        ]
    )
    assert rc_missing_paths == 1


def _setup_catalog_fixture(tmp_path: Path) -> tuple[Path, Path, Path]:
    game = tmp_path / "game"
    user = tmp_path / "user"
    data = tmp_path / "data"

    (game / "common" / "scripted_variables").mkdir(parents=True)
    (game / "common" / "technology").mkdir(parents=True)
    (game / "common" / "buildings").mkdir(parents=True)
    (game / "common" / "on_actions").mkdir(parents=True)
    (game / "localisation" / "english").mkdir(parents=True)

    (game / "launcher-settings.json").write_text(
        json.dumps({"version": "4.5.4", "rawVersion": "v4.5.4", "modsCompatibilityVersion": "4.5"}),
        encoding="utf-8",
    )
    (game / "common" / "scripted_variables" / "00_vars.txt").write_text(
        "@base_cost = 1000\n",
        encoding="utf-8",
    )
    (game / "common" / "technology" / "00_phys.txt").write_text(
        """@local_tier = 1
tech_lasers_1 = {
\tarea = physics
\ttier = @local_tier
\tcost = @base_cost
\tcategory = { particles }
\tprerequisites = {}
\tmodifier = {
\t\tweapon_type_energy_weapon_damage_mult = 0.05
\t}
}

tech_lasers_2 = {
\tarea = physics
\ttier = 2
\tcost = 2000
\tprerequisites = { "tech_lasers_1" }
}

tech_titans_complex = {
\tarea = engineering
\ttier = 5
\tcost = 10000
\tprerequisites = {
\t\tOR = {
\t\t\t"tech_lasers_1"
\t\t\t"tech_lasers_2"
\t\t}
\t}
}
""",
        encoding="utf-8",
    )
    (game / "common" / "buildings" / "00_b.txt").write_text(
        "building_lab = {\n\tbase_buildtime = 360\n\tcost = { minerals = 400 }\n}\n",
        encoding="utf-8",
    )
    (game / "common" / "on_actions" / "00_oa.txt").write_text(
        "on_game_start = {\n\tevents = { game_start.1 }\n}\n",
        encoding="utf-8",
    )
    (game / "localisation" / "english" / "tech_l_english.yml").write_text(
        """l_english:
 tech_lasers_1:0 "§GRed Lasers§!"
 tech_lasers_1_desc:0 "Basic laser weaponry."
 tech_lasers_2:0 "Blue Lasers"
 tech_lasers_2_desc:0 "Improved laser weaponry."
 tech_titans_complex:0 "Titan Hulls"
 mod_weapon_type_energy_weapon_damage_mult:0 "Energy Weapon Damage"
 building_lab:0 "Research Lab"
 building_lab_desc:0 "Generates research."
""",
        encoding="utf-8",
    )

    mod1_root = tmp_path / "ws" / "111111"
    (mod1_root / "common" / "buildings").mkdir(parents=True)
    (mod1_root / "common" / "buildings" / "zz_b.txt").write_text(
        "building_lab = {\n\tbase_buildtime = 240\n\tcost = { minerals = 300 }\n}\n",
        encoding="utf-8",
    )

    (user / "mod").mkdir(parents=True)
    (user / "mod" / "ugc_111111.mod").write_text(
        f'name="FastBuildings"\npath="{mod1_root.as_posix()}"\nremote_file_id="111111"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    (user / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": ["mod/ugc_111111.mod"]}),
        encoding="utf-8",
    )
    return game, user, data


def test_catalog_endpoints_and_send_to_patch(tmp_path: Path):
    game, user, data = _setup_catalog_fixture(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    # 1. Categories
    cats_res = client.get("/api/catalog/categories")
    assert cats_res.status_code == 200
    cats = cats_res.json()["categories"]
    by_id = {c["id"]: c for c in cats}
    assert by_id["technology"]["count"] == 3
    assert by_id["buildings"]["count"] == 1
    assert by_id["common/on_actions"]["count"] == 1

    # 2. Entries filtering & search
    tech_entries = client.get("/api/catalog/entries", params={"category": "technology", "limit": 2, "offset": 0})
    assert tech_entries.status_code == 200
    assert tech_entries.json()["total"] == 3
    assert len(tech_entries.json()["items"]) == 2

    search_res = client.get("/api/catalog/entries", params={"search": "Red Lasers"})
    assert search_res.status_code == 200
    assert search_res.json()["total"] == 1
    assert search_res.json()["items"][0]["object_id"] == "tech_lasers_1"
    assert search_res.json()["items"][0]["name"] == "Red Lasers"

    overridden_res = client.get("/api/catalog/entries", params={"overridden_only": True})
    assert overridden_res.status_code == 200
    assert overridden_res.json()["total"] == 1
    assert overridden_res.json()["items"][0]["object_id"] == "building_lab"
    assert overridden_res.json()["items"][0]["winner_mod"] == "FastBuildings"

    # 3. Entity inspector
    ent_res = client.get(
        "/api/catalog/entity",
        params={"category": "common/technology", "object_id": "tech_lasers_1"},
    )
    assert ent_res.status_code == 200
    ent = ent_res.json()
    assert ent["name"] == "Red Lasers"
    assert ent["stats"]["tier"] == 1
    assert ent["stats"]["cost"] == 1000
    assert len(ent["modifiers"]) == 1
    assert "Energy Weapon Damage" in ent["modifiers"][0]["label"]
    assert len(ent["timeline"]) == 1

    # 4. Send to patch + MERGE/DUPL 400 guard
    patch_res = client.post("/api/patches", json={"name": "Catalog Patch", "slug": "catalog-patch"})
    assert patch_res.status_code == 200

    send_res = client.post(
        "/api/catalog/send-to-patch",
        json={"slug": "catalog-patch", "category": "common/technology", "object_id": "tech_lasers_1"},
    )
    assert send_res.status_code == 200
    entry = send_res.json()["entry"]
    assert entry["key"] == "tech_lasers_1"
    assert entry["local_vars"]["@local_tier"] == "1"
    assert entry["target_filename"] == "~zz_codex_catalog-patch.txt"

    merge_res = client.post(
        "/api/catalog/send-to-patch",
        json={"slug": "catalog-patch", "category": "common/on_actions", "object_id": "on_game_start"},
    )
    assert merge_res.status_code == 400


def test_tech_layout_reedit_no_tilde_escalation_and_cycle_guard(tmp_path: Path):
    game, user, data = _setup_catalog_fixture(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    # 1. Tech tree & subgraph
    tree_res = client.get("/api/catalog/tech-tree", params={"area": "physics"})
    assert tree_res.status_code == 200
    assert tree_res.json()["total"] == 2

    sub_res = client.get("/api/catalog/tech-tree/tech_lasers_1")
    assert sub_res.status_code == 200
    sub = sub_res.json()
    assert sub["root"] == "tech_lasers_1"
    assert {n["tech_id"] for n in sub["nodes"]} == {"tech_lasers_1", "tech_lasers_2", "tech_titans_complex"}

    # Create patch
    assert client.post("/api/patches", json={"name": "Tech Layout", "slug": "tech-layout"}).status_code == 200

    # 2. Complex prerequisites guard: prereq edit -> 400, tier edit -> 200
    complex_err = client.post(
        "/api/patches/tech-layout/tech-layout",
        json={"edits": [{"tech_id": "tech_titans_complex", "prerequisites": ["tech_lasers_1"]}]},
    )
    assert complex_err.status_code == 400

    # 3. Cycle guard -> 400
    cycle_err = client.post(
        "/api/patches/tech-layout/tech-layout",
        json={"edits": [{"tech_id": "tech_lasers_1", "prerequisites": ["tech_lasers_2"]}]},
    )
    assert cycle_err.status_code == 400

    # 3b. Duplicate tech_id in edits -> 400
    dup_err = client.post(
        "/api/patches/tech-layout/tech-layout",
        json={
            "edits": [
                {"tech_id": "tech_lasers_1", "tier": 2},
                {"tech_id": "tech_lasers_1", "tier": 3},
            ]
        },
    )
    assert dup_err.status_code == 400
    assert "Duplicate tech_id 'tech_lasers_1'" in dup_err.json()["detail"]

    # 4. Valid batch edit (tier + prereq + complex tech tier-only)
    ok_res = client.post(
        "/api/patches/tech-layout/tech-layout",
        json={
            "edits": [
                {"tech_id": "tech_lasers_2", "tier": 4, "prerequisites": []},
                {"tech_id": "tech_titans_complex", "tier": 6},
            ]
        },
    )
    assert ok_res.status_code == 200
    assert ok_res.json()["updated_count"] == 2
    entries_by_key = {e["key"]: e for e in ok_res.json()["entries"]}
    assert entries_by_key["tech_lasers_2"]["target_filename"] == "~zz_codex_tech-layout.txt"
    assert "tier = 4" in entries_by_key["tech_lasers_2"]["content"]
    assert entries_by_key["tech_lasers_2"]["content"].count("prerequisites = {}") == 1
    assert "tier = 6" in entries_by_key["tech_titans_complex"]["content"]

    # 5. Deploy patch, reindex, and re-edit WITHOUT tilde escalation
    assert client.post("/api/patches/tech-layout/deploy").status_code == 200
    assert client.post("/api/reindex").status_code == 200

    # Verify deployed tech tree reflects tier=4 & tier=6
    tree_after = client.get("/api/catalog/tech-tree").json()
    nodes_after = {n["tech_id"]: n for n in tree_after["nodes"]}
    assert nodes_after["tech_lasers_2"]["tier"] == 4
    assert nodes_after["tech_lasers_2"]["prerequisites"] == []
    assert nodes_after["tech_titans_complex"]["tier"] == 6

    # Re-edit tech_lasers_2: should seed from existing patch entry and keep ~zz_codex_tech-layout.txt (no ~~)
    reedit_res = client.post(
        "/api/patches/tech-layout/tech-layout",
        json={"edits": [{"tech_id": "tech_lasers_2", "tier": 3}]},
    )
    assert reedit_res.status_code == 200
    re_entry = reedit_res.json()["entries"][0]
    assert re_entry["target_filename"] == "~zz_codex_tech-layout.txt"
    assert "tier = 3" in re_entry["content"]
    assert re_entry["content"].count("prerequisites") == 1
    assert "prerequisites = {}" in re_entry["content"]


def test_csrf_guard_rejects_cross_site_and_missing_header(tmp_path: Path, monkeypatch):
    game, user, data = _setup_fixture_env(tmp_path)
    monkeypatch.setattr(
        "stellaris_codex.api.app.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )
    monkeypatch.setattr(
        "stellaris_codex.playsets.paradox_sync.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    raw_client = TestClient(app, base_url="http://127.0.0.1:8765")

    active = raw_client.get("/api/playsets").json()["active_slug"]
    assert active

    # Missing X-Codex-Request header on bodyless POST -> 403
    r_missing = raw_client.post(f"/api/playsets/{active}/apply")
    assert r_missing.status_code == 403

    # Cross-site Sec-Fetch-Site even with custom header -> 403
    r_cross_site = raw_client.post(
        f"/api/playsets/{active}/apply",
        headers={"X-Codex-Request": "1", "Sec-Fetch-Site": "cross-site"},
    )
    assert r_cross_site.status_code == 403

    # Mismatched Origin -> 403
    r_bad_origin = raw_client.post(
        f"/api/playsets/{active}/apply",
        headers={"X-Codex-Request": "1", "Origin": "https://evil.example"},
    )
    assert r_bad_origin.status_code == 403

    # Valid same-origin request with X-Codex-Request: 1 -> 200
    r_ok = raw_client.post(
        f"/api/playsets/{active}/apply",
        headers={"X-Codex-Request": "1", "Origin": "http://127.0.0.1:8765"},
    )
    assert r_ok.status_code == 200


def test_api_route_table_order_and_operation_ids(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)

    all_routes: list[tuple[str, str]] = []
    api_routes: list[tuple[str, str]] = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        methods = sorted(m for m in route.methods if m not in ("HEAD", "OPTIONS"))
        for method in methods:
            pair = (method, route.path)
            all_routes.append(pair)
            if route.path.startswith("/api/"):
                api_routes.append(pair)

    expected_api_routes = [
        ("GET", "/api/status"),
        ("GET", "/api/system/paradox-status"),
        ("POST", "/api/reindex"),
        ("POST", "/api/launch"),
        ("PUT", "/api/system/target-version"),
        ("POST", "/api/steam/open-workshop"),
        ("POST", "/api/system/shutdown"),
        ("POST", "/api/system/restart"),
        ("GET", "/api/system/version"),
        ("POST", "/api/system/update/check"),
        ("POST", "/api/system/update/apply"),
        ("GET", "/api/playsets"),
        ("POST", "/api/playsets"),
        ("GET", "/api/playsets/paradox"),
        ("GET", "/api/playsets/compare"),
        ("POST", "/api/playsets/import/paradox"),
        ("POST", "/api/playsets/import/collection"),
        ("POST", "/api/playsets/import/json"),
        ("GET", "/api/playsets/{slug}"),
        ("PUT", "/api/playsets/{slug}"),
        ("DELETE", "/api/playsets/{slug}"),
        ("POST", "/api/playsets/{slug}/activate"),
        ("GET", "/api/playsets/{slug}/export/json"),
        ("POST", "/api/playsets/{slug}/apply"),
        ("GET", "/api/playsets/{slug}/snapshots"),
        ("POST", "/api/playsets/{slug}/snapshots"),
        ("POST", "/api/playsets/{slug}/snapshots/{snapshot_id}/restore"),
        ("POST", "/api/playsets/{slug}/fix-dependencies/preview"),
        ("POST", "/api/playsets/{slug}/fix-dependencies/apply"),
        ("POST", "/api/playsets/{slug}/reorder-relative"),
        ("GET", "/api/mods"),
        ("GET", "/api/mods/detail"),
        ("GET", "/api/mods/files"),
        ("POST", "/api/mods/fork"),
        ("POST", "/api/steam/refresh"),
        ("POST", "/api/steam/sync-workshop"),
        ("GET", "/api/conflicts"),
        ("POST", "/api/conflicts/accept"),
        ("POST", "/api/conflicts/unaccept"),
        ("GET", "/api/conflicts/{conflict_id}/diff"),
        ("GET", "/api/conflicts/{conflict_id}/merge-preview"),
        ("GET", "/api/patches"),
        ("POST", "/api/patches"),
        ("GET", "/api/patches/history"),
        ("GET", "/api/patches/history/{sha}/diff"),
        ("POST", "/api/patches/history/{sha}/revert"),
        ("GET", "/api/patches/{slug}"),
        ("PUT", "/api/patches/{slug}"),
        ("DELETE", "/api/patches/{slug}"),
        ("POST", "/api/patches/{slug}/resolve-conflict"),
        ("POST", "/api/patches/{slug}/entries"),
        ("POST", "/api/patches/{slug}/entries/from-mod"),
        ("PUT", "/api/patches/{slug}/entries/{entry_id}"),
        ("DELETE", "/api/patches/{slug}/entries/{entry_id}"),
        ("GET", "/api/patches/{slug}/pin-sources/preview"),
        ("POST", "/api/patches/{slug}/pin-sources"),
        ("GET", "/api/patches/{slug}/entries/{entry_id}/upstream-diff"),
        ("POST", "/api/patches/{slug}/deploy"),
        ("POST", "/api/patches/{slug}/undeploy"),
        ("GET", "/api/external-patches"),
        ("POST", "/api/external-patches"),
        ("POST", "/api/external-patches/reset"),
        ("POST", "/api/external-patches/{track_id}/pin"),
        ("GET", "/api/external-patches/{track_id}/entries/{entry_id}/upstream-diff"),
        ("DELETE", "/api/external-patches/{track_id}"),
        ("GET", "/api/catalog/categories"),
        ("GET", "/api/catalog/entries"),
        ("GET", "/api/catalog/entity"),
        ("POST", "/api/catalog/send-to-patch"),
        ("GET", "/api/catalog/tech-tree"),
        ("GET", "/api/catalog/tech-tree/{tech_id}"),
        ("POST", "/api/patches/{slug}/tech-layout"),
        ("GET", "/api/validate/baseline"),
        ("GET", "/api/validate/error-log"),
        ("POST", "/api/validate/error-log/pin"),
        ("DELETE", "/api/validate/error-log/pin"),
        ("GET", "/api/validate/candidates"),
        ("POST", "/api/validate/candidates/scan"),
        ("POST", "/api/validate/whatif"),
        ("GET", "/api/validate/script-impact"),
        ("POST", "/api/validate/script-impact/scan"),
        ("GET", "/api/validate/script-docs"),
        ("POST", "/api/validate/script-docs/scan"),
        ("GET", "/api/validate/game-update"),
        ("POST", "/api/validate/game-update/scan"),
        ("GET", "/api/validate/game-update/diff"),
        ("POST", "/api/validate/ignore"),
        ("POST", "/api/validate/unignore"),
        ("GET", "/api/mod-records"),
        ("POST", "/api/mod-records/links"),
        ("DELETE", "/api/mod-records/links"),
        ("POST", "/api/mod-records/links/mark-checked"),
        ("PUT", "/api/mod-records/notes"),
        ("GET", "/api/mod-records/suggestions"),
        ("POST", "/api/mod-records/suggestions/dismiss"),
        ("POST", "/api/mod-records/{registry_id:path}/upstream-checked"),
        ("GET", "/api/saves/campaigns"),
        ("POST", "/api/saves/restore"),
        ("POST", "/api/saves/resume"),
        ("GET", "/api/saves/content-usage"),
        ("GET", "/api/backups"),
        ("POST", "/api/backups"),
        ("PUT", "/api/backups/location"),
        ("POST", "/api/backups/open"),
        ("DELETE", "/api/backups/recycle-bin/{entry}"),
        ("DELETE", "/api/backups/recycle-bin"),
        ("DELETE", "/api/backups/vanilla-snapshots/{snapshot_id}"),
        ("GET", "/api/frozen-mods"),
        ("GET", "/api/frozen-mods/progress"),
        ("PUT", "/api/frozen-mods/location"),
        ("POST", "/api/frozen-mods/open"),
        ("DELETE", "/api/frozen-mods/{store_key}/{digest}"),
        ("POST", "/api/playsets/{slug}/finalize"),
        ("POST", "/api/playsets/{slug}/unfinalize"),
    ]

    assert len(api_routes) == 114
    assert api_routes == expected_api_routes

    # Route-order invariants
    assert api_routes.index(("GET", "/api/playsets/paradox")) < api_routes.index(("GET", "/api/playsets/{slug}"))
    assert api_routes.index(("GET", "/api/playsets/compare")) < api_routes.index(("GET", "/api/playsets/{slug}"))
    assert api_routes.index(("GET", "/api/patches/history")) < api_routes.index(("GET", "/api/patches/{slug}"))
    assert all_routes[-1] == ("GET", "/{full_path:path}")

    # OpenAPI operationIds present and unique for all 114 /api/* operations
    schema = app.openapi()
    operation_ids: list[str] = []
    for method, path in expected_api_routes:
        openapi_path = path.replace(":path}", "}")
        op = schema["paths"][openapi_path][method.lower()]
        op_id = op.get("operationId")
        assert isinstance(op_id, str) and op_id
        operation_ids.append(op_id)
    assert len(set(operation_ids)) == 114


def test_corrupt_patch_entry_is_listed_and_deletable_over_http(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    assert client.post("/api/patches", json={"name": "Broken", "slug": "broken"}).status_code == 200

    entries_dir = next(data.rglob("codex_patches/broken/entries"))
    (entries_dir / "Copy of e1.json").write_text("{ not json", encoding="utf-8")

    listed = client.get("/api/patches").json()["patches"]
    assert [p["corrupt_entries"] for p in listed if p["slug"] == "broken"] == [["Copy of e1.json"]]
    assert client.get("/api/patches/broken").json()["corrupt_entries"] == ["Copy of e1.json"]

    # Path traversal through the entry ID is still refused.
    assert client.delete("/api/patches/broken/entries/..%5Cbroken").status_code == 400

    deleted = client.delete("/api/patches/broken/entries/Copy%20of%20e1")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] == "Copy of e1"
    assert deleted.json()["patch"]["corrupt_entries"] == []


def test_patch_entry_crud_and_sync_reindex(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    # Create patch
    created = client.post("/api/patches", json={"name": "Safety Net Patch", "slug": "safety-net"})
    assert created.status_code == 200

    # 1. get_patch
    got = client.get("/api/patches/safety-net")
    assert got.status_code == 200
    assert got.json()["meta"]["name"] == "Safety Net Patch"
    assert got.json()["entries"] == []
    assert client.get("/api/patches/nonexistent").status_code == 404

    # 2. update_patch
    updated = client.put(
        "/api/patches/safety-net",
        json={
            "name": "Updated Safety Patch",
            "description": "Updated description",
            "supported_version": "v4.5.*",
            "tags": ["Fixes"],
        },
    )
    assert updated.status_code == 200
    got_after = client.get("/api/patches/safety-net").json()
    assert got_after["meta"]["name"] == "Updated Safety Patch"
    assert got_after["meta"]["description"] == "Updated description"
    assert got_after["meta"]["tags"] == ["Fixes"]

    # 3. create_patch_entry
    entry_res = client.post(
        "/api/patches/safety-net/entries",
        json={
            "tier": "object",
            "category": "common/buildings",
            "key": "b_custom",
            "rule": "LIOS",
            "content": "b_custom = { cost = 50 }\n",
            "local_vars": {"@c": "50"},
        },
    )
    assert entry_res.status_code == 200
    entry_data = entry_res.json()
    entry_id = entry_data["entry"]["entry_id"]
    assert entry_data["entry"]["key"] == "b_custom"
    assert len(entry_data["patch"]["entries"]) == 1

    # 4. update_patch_entry
    upd_entry = client.put(
        f"/api/patches/safety-net/entries/{entry_id}",
        json={"content": "b_custom = { cost = 75 }\n", "local_vars": {"@c": "75"}},
    )
    assert upd_entry.status_code == 200
    assert upd_entry.json()["entry"]["content"] == "b_custom = { cost = 75 }\n"
    assert upd_entry.json()["entry"]["local_vars"] == {"@c": "75"}
    assert (
        client.put(
            "/api/patches/safety-net/entries/deadbeefdeadbeef",
            json={"content": "x = 1\n"},
        ).status_code
        == 404
    )

    # 5. delete_patch_entry
    del_entry = client.delete(f"/api/patches/safety-net/entries/{entry_id}")
    assert del_entry.status_code == 200
    assert del_entry.json()["deleted"] == entry_id
    assert del_entry.json()["patch"]["entries"] == []

    # 6. Synchronous POST /api/reindex
    reindex_res = client.post("/api/reindex")
    assert reindex_res.status_code == 200
    payload = reindex_res.json()
    assert payload["active_mods"] == 1
    assert "active_playset_slug" in payload
    assert "vanilla_overrides" in payload
    assert "mod_conflicts" in payload

    reindex_full_res = client.post("/api/reindex", params={"full": True})
    assert reindex_full_res.status_code == 200
    assert reindex_full_res.json()["active_mods"] == 1


def test_codex_state_stale_tmp_cleanup_and_progress_transitions(tmp_path: Path, monkeypatch):
    import threading
    import time

    from stellaris_codex.api import state as state_mod
    from stellaris_codex.api.state import CodexState, IndexingProgress

    game, user, data = _setup_fixture_env(tmp_path)
    cache_dir = data / ".stellariscodex_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    stale_a = cache_dir / "vanilla.manifest.json.tmp"
    stale_b = cache_dir / "abandoned.tmp"
    keep_file = cache_dir / "keep.json"
    stale_a.write_text("partial", encoding="utf-8")
    stale_b.write_text("partial", encoding="utf-8")
    keep_file.write_text("{}", encoding="utf-8")
    mod_records_tmp = data / ".mod_records.json.x.tmp"
    mod_records_file = data / "mod_records.json"
    mod_records_lock = data / "mod_records.json.lock"
    mod_records_tmp.write_text("partial", encoding="utf-8")
    mod_records_file.write_text('{"schema_version": 1, "mods": {}}', encoding="utf-8")
    mod_records_lock.write_bytes(b"\0")

    observed: list[dict[str, object]] = []
    real_build = state_mod.build_or_load_layer_manifest
    real_resolve = state_mod.resolve_world_index

    def spy_build(cdir, layer_key, root_path, archive_path, force_rebuild=False):
        observed.append({"hook": f"build:{layer_key}", **active_state.indexing_payload()})
        return real_build(cdir, layer_key, root_path, archive_path, force_rebuild=force_rebuild)

    def spy_resolve(layers, compat_version=None, **kwargs):
        observed.append({"hook": "resolve", **active_state.indexing_payload()})
        return real_resolve(layers, compat_version=compat_version, **kwargs)

    pause_event = threading.Event()
    monkeypatch.setattr(state_mod, "build_or_load_layer_manifest", spy_build)
    monkeypatch.setattr(state_mod, "resolve_world_index", spy_resolve)

    active_state = CodexState(
        paths=discover_paths(game_dir=game, user_dir=user),
        data_root=data,
        defer_index=True,
        index_pause_event=pause_event,
    )

    # Stale *.tmp files swept on init; non-tmp files preserved
    assert not stale_a.exists()
    assert not stale_b.exists()
    assert keep_file.is_file()
    assert not mod_records_tmp.exists()
    assert mod_records_file.is_file()
    assert mod_records_lock.is_file()

    # Also verify .mod_records.json.*.tmp is swept even when cache_dir does not exist
    no_cache_root = tmp_path / "no_cache_data"
    no_cache_root.mkdir(parents=True, exist_ok=True)
    orphan_tmp = no_cache_root / ".mod_records.json.orphan.tmp"
    orphan_records = no_cache_root / "mod_records.json"
    orphan_lock = no_cache_root / "mod_records.json.lock"
    orphan_tmp.write_text("partial", encoding="utf-8")
    orphan_records.write_text('{"schema_version": 1, "mods": {}}', encoding="utf-8")
    orphan_lock.write_bytes(b"\0")
    no_cache_state = CodexState(
        paths=discover_paths(game_dir=game, user_dir=user),
        data_root=no_cache_root,
        defer_index=False,
        read_only=False,
    )
    assert not orphan_tmp.exists()
    assert orphan_records.is_file()
    assert orphan_lock.is_file()
    assert no_cache_state.load_acyclic_links_safe() == ({}, [])

    # Deterministic pause holds indexing in "indexing"
    assert active_state.is_indexing() is True
    assert active_state.has_ready_index() is False
    paused_payload = active_state.indexing_payload()
    assert paused_payload["state"] == "indexing"
    assert isinstance(IndexingProgress(), IndexingProgress)
    # Concurrent background reindex is rejected while indexing
    assert active_state.start_background_reindex() is False

    pause_event.set()
    deadline = time.monotonic() + 5.0
    while active_state.is_indexing() and time.monotonic() < deadline:
        time.sleep(0.01)

    assert active_state.is_indexing() is False
    assert active_state.has_ready_index() is True
    ready_payload = active_state.indexing_payload()
    assert ready_payload["state"] == "ready"
    assert ready_payload["phase"] == "ready"

    by_hook = {item["hook"]: item for item in observed}
    assert by_hook["build:vanilla"]["state"] == "indexing"
    assert by_hook["build:vanilla"]["phase"] == "vanilla"
    assert by_hook["build:vanilla"]["current_layer_name"] == "Stellaris (Vanilla)"

    assert by_hook["build:mod/ugc_683230077.mod"]["state"] == "indexing"
    assert by_hook["build:mod/ugc_683230077.mod"]["phase"] == "mods"
    assert by_hook["build:mod/ugc_683230077.mod"]["total_layers"] == 1
    assert by_hook["build:mod/ugc_683230077.mod"]["completed_layers"] == 0
    assert by_hook["build:mod/ugc_683230077.mod"]["current_layer_name"] == "NSC3"

    assert by_hook["resolve"]["state"] == "indexing"
    assert by_hook["resolve"]["phase"] == "resolving"
    assert by_hook["resolve"]["current_layer_name"] == "Finalizing mod index"
    assert "conflicts" not in by_hook["resolve"]["current_layer_name"].lower()
    assert by_hook["resolve"]["completed_layers"] == 1
    assert by_hook["resolve"]["total_layers"] == 1

    # resolve_active(report_progress=False) leaves IndexingProgress unchanged
    observed.clear()
    before_resolve = active_state.indexing_payload()
    active_state.resolve_active(report_progress=False)
    after_resolve = active_state.indexing_payload()
    assert after_resolve == before_resolve
    assert observed[-1]["hook"] == "resolve"
    assert observed[-1]["state"] == "ready"
    assert observed[-1]["phase"] == "ready"


def test_readiness_gate_while_indexing_and_recovery(tmp_path: Path):
    import threading
    import time

    game, user, data = _setup_fixture_env(tmp_path)
    pause_event = threading.Event()
    app = create_app(
        paths=discover_paths(game_dir=game, user_dir=user),
        data_root=data,
        defer_index=True,
        index_pause_event=pause_event,
    )
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    try:
        # Exempt routes return 200 while indexing
        status_res = client.get("/api/status")
        assert status_res.status_code == 200
        status_body = status_res.json()
        assert status_body["indexing"]["state"] == "indexing"
        active_slug = status_body["active_playset_slug"]

        paradox_res = client.get("/api/system/paradox-status")
        assert paradox_res.status_code == 200

        # Data routes return 503 Service Unavailable while indexing
        mods_res = client.get("/api/mods")
        assert mods_res.status_code == 503
        assert mods_res.json()["indexing"]["state"] == "indexing"

        cats_res = client.get("/api/catalog/categories")
        assert cats_res.status_code == 503

        apply_res = client.post(f"/api/playsets/{active_slug}/apply")
        assert apply_res.status_code == 503

        # Concurrent reindex returns 409 Conflict
        assert client.post("/api/reindex").status_code == 409
        assert client.post("/api/reindex", params={"background": True}).status_code == 409
    finally:
        pause_event.set()

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        st = client.get("/api/status").json()
        if st["indexing"]["state"] == "ready":
            break
        time.sleep(0.01)

    assert client.get("/api/status").json()["indexing"]["state"] == "ready"
    assert client.get("/api/mods").status_code == 200
    assert client.get("/api/catalog/categories").status_code == 200


def test_readiness_gate_failed_initial_index_and_background_recovery(tmp_path: Path, monkeypatch, caplog):
    import time

    from stellaris_codex.api import state as state_mod

    game, user, data = _setup_fixture_env(tmp_path)
    real_build = state_mod.build_or_load_layer_manifest
    calls = {"count": 0}

    def flaky_build(cdir, layer_key, root_path, archive_path, force_rebuild=False):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("Simulated disk failure")
        return real_build(cdir, layer_key, root_path, archive_path, force_rebuild=force_rebuild)

    monkeypatch.setattr(state_mod, "build_or_load_layer_manifest", flaky_build)

    app = create_app(
        paths=discover_paths(game_dir=game, user_dir=user),
        data_root=data,
        defer_index=True,
    )
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        st = client.get("/api/status").json()
        if st["indexing"]["state"] != "indexing":
            break
        time.sleep(0.01)

    err_status = client.get("/api/status")
    assert err_status.status_code == 200
    assert err_status.json()["indexing"]["state"] == "error"
    assert "Simulated disk failure" in (err_status.json()["indexing"]["error"] or "")
    assert app.state.codex.has_ready_index() is False
    failures = [r for r in caplog.records if r.name == "stellaris_codex.api.state" and r.exc_info]
    assert len(failures) == 1
    assert "Simulated disk failure" in str(failures[0].exc_info[1])

    # Data routes return 503 (not 200 with empty WorldIndex)
    assert client.get("/api/mods").status_code == 503
    assert client.get("/api/catalog/categories").status_code == 503

    # Background reindex returns 202 Accepted and recovers
    bg_res = client.post("/api/reindex", params={"background": True})
    assert bg_res.status_code == 202
    assert bg_res.json()["indexing"]["state"] in ("indexing", "ready")

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        st = client.get("/api/status").json()
        if st["indexing"]["state"] == "ready":
            break
        time.sleep(0.01)

    assert client.get("/api/status").json()["indexing"]["state"] == "ready"
    assert client.get("/api/mods").status_code == 200
    assert client.get("/api/catalog/categories").status_code == 200


def test_conflict_merge_preview_and_dual_layer_var_resolution(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)

    # Vanilla base for 3-way conflict (b_1)
    (game / "common" / "buildings" / "00_b.txt").write_text(
        (
            "b_1 = {\n"
            "    cost = 100\n"
            "    upkeep = 5\n"
            "    modifier = { planet_jobs_alloys_produces_mult = 0.05 }\n"
            "}\n"
        ),
        encoding="utf-8",
    )

    # Mod 2 (layer 1 = Left): modifies upkeep, adds modifier, defines @shared_var=20 & @right_only=30
    mod2_b = tmp_path / "ws" / "999999999" / "common" / "buildings" / "mm_b.txt"
    mod2_b.write_text(
        (
            "@shared_var = 20\n"
            "@right_only = 30\n"
            "b_1 = {\n"
            "    cost = 100\n"
            "    upkeep = @right_only\n"
            "    modifier = { planet_jobs_alloys_produces_mult = 0.05 }\n"
            "    modifier = { planet_jobs_physics_research_produces_mult = 0.15 }\n"
            "    icon = icon_right\n"
            "    special = @shared_var\n"
            "}\n"
            "b_two_way = {\n"
            "    cost = 200\n"
            "    extra_right = yes\n"
            "}\n"
        ),
        encoding="utf-8",
    )

    # Mod 1 (layer 2 = Right): modifies cost, adds modifier, defines @shared_var=10 & @left_only=25
    mod1_b = tmp_path / "ws" / "683230077" / "common" / "buildings" / "zz_b.txt"
    mod1_b.write_text(
        (
            "@shared_var = 10\n"
            "@left_only = 25\n"
            "b_1 = {\n"
            "    cost = @left_only\n"
            "    upkeep = 5\n"
            "    modifier = { planet_jobs_alloys_produces_mult = 0.05 }\n"
            "    modifier = { planet_jobs_unity_produces_mult = 0.10 }\n"
            "    icon = icon_left\n"
            "    special = @shared_var\n"
            "}\n"
            "b_two_way = {\n"
            "    cost = 200\n"
            "    extra_left = yes\n"
            "}\n"
        ),
        encoding="utf-8",
    )

    # Ineligible conflict in common/defines (same filename -> Tier-1 file conflict)
    (tmp_path / "ws" / "999999999" / "common" / "defines").mkdir(parents=True)
    (tmp_path / "ws" / "999999999" / "common" / "defines" / "00_test_defines.txt").write_text(
        "NGameplay = { BASE_SURVEY_TIME = 1.0 }\n", encoding="utf-8"
    )
    (tmp_path / "ws" / "683230077" / "common" / "defines").mkdir(parents=True)
    (tmp_path / "ws" / "683230077" / "common" / "defines" / "00_test_defines.txt").write_text(
        "NGameplay = { BASE_SURVEY_TIME = 2.0 }\n", encoding="utf-8"
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    # Activate playset with Mod 2 (layer 1) then Mod 1 (layer 2)
    client.post("/api/playsets", json={"name": "Smart Merge Pack", "slug": "smart-merge-pack"})
    client.put(
        "/api/playsets/smart-merge-pack",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_999999999.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": True},
            ]
        },
    )
    client.post("/api/playsets/smart-merge-pack/activate")

    conflicts = client.get("/api/conflicts").json()["items"]
    c_b1 = next(c for c in conflicts if c["key"] == "b_1")
    c_two = next(c for c in conflicts if c["key"] == "b_two_way")
    c_def = next(c for c in conflicts if c["category"] == "common/defines")

    # 1. 3-way preview (left=2 Mod1, right=1 Mod2, base=0 Vanilla)
    res_3way = client.get(
        f"/api/conflicts/{c_b1['conflict_id']}/merge-preview",
        params={"left_layer": 2, "right_layer": 1},
    )
    assert res_3way.status_code == 200
    p3 = res_3way.json()
    assert p3["supported"] is True
    assert p3["mode"] == "3way"
    assert p3["base_layer"] == 0
    by_key = {f["key"]: f for f in p3["fields"]}
    assert by_key["cost"]["status"] == "auto_left"
    assert by_key["upkeep"]["status"] == "auto_right"
    assert by_key["modifier"]["status"] == "auto_both"
    assert by_key["icon"]["status"] == "conflict"
    assert any("@shared_var" in w for w in p3["var_warnings"])

    # 2. 2-way preview (no Vanilla in timeline)
    res_2way = client.get(
        f"/api/conflicts/{c_two['conflict_id']}/merge-preview",
        params={"left_layer": 2, "right_layer": 1},
    )
    assert res_2way.status_code == 200
    p2 = res_2way.json()
    assert p2["supported"] is True
    assert p2["mode"] == "2way"
    assert p2["base_layer"] is None
    by_key2 = {f["key"]: f for f in p2["fields"]}
    assert by_key2["cost"]["status"] == "agreed"
    assert by_key2["extra_left"]["status"] == "only_left"
    assert by_key2["extra_right"]["status"] == "only_right"

    # 3. common/defines returns supported=False cleanly
    res_def = client.get(
        f"/api/conflicts/{c_def['conflict_id']}/merge-preview",
        params={"left_layer": 2, "right_layer": 1},
    )
    assert res_def.status_code == 200
    assert res_def.json()["supported"] is False
    assert res_def.json()["reason"]

    # 4. Invalid layer returns 400
    bad_layer = client.get(
        f"/api/conflicts/{c_b1['conflict_id']}/merge-preview",
        params={"left_layer": 2, "right_layer": 99},
    )
    assert bad_layer.status_code == 400

    # 5. Dual-layer @var resolution via extra_source_layers (source_layer wins on collision)
    client.post("/api/patches", json={"name": "Merged Patch", "slug": "merged-patch"})
    merged_content = (
        "b_1 = {\n"
        "    cost = @left_only\n"
        "    upkeep = @right_only\n"
        "    special = @shared_var\n"
        "}\n"
    )
    resolved = client.post(
        "/api/patches/merged-patch/resolve-conflict",
        json={
            "conflict_id": c_b1["conflict_id"],
            "source_layer": 2,
            "extra_source_layers": [1],
            "custom_content": merged_content,
        },
    )
    assert resolved.status_code == 200
    local_vars = resolved.json()["entry"]["local_vars"]
    assert local_vars == {
        "@left_only": "25",
        "@right_only": "30",
        "@shared_var": "10",
    }


def test_playset_snapshots_compare_and_fix_dependencies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    game, user, data = _setup_fixture_env(tmp_path)
    # Add dependencies={"NSC3"} to OtherMod (mod/ugc_999999999.mod) so placing it before NSC3 is late
    mod2_desc = user / "mod" / "ugc_999999999.mod"
    mod2_desc.write_text(
        mod2_desc.read_text(encoding="utf-8") + 'dependencies={\n\t"NSC3"\n}\n',
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    # Create primary playset with OtherMod before NSC3 (late dependency) and activate it
    created = client.post("/api/playsets", json={"name": "Main Playset", "slug": "main-ps"})
    assert created.status_code == 200
    initial_items = [
        {"type": "mod", "registry_id": "mod/ugc_999999999.mod", "enabled": True},
        {"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": True},
    ]
    assert client.put("/api/playsets/main-ps", json={"items": initial_items}).status_code == 200
    assert client.post("/api/playsets/main-ps/activate").status_code == 200

    # Create a second playset for playset-vs-playset compare
    other = client.post(
        "/api/playsets",
        json={"name": "Other Playset", "slug": "other-ps", "clone_from": "main-ps"},
    )
    assert other.status_code == 200
    assert (
        client.put(
            "/api/playsets/other-ps",
            json={"items": [{"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": True}]},
        ).status_code
        == 200
    )

    # 1. Create manual snapshot & list snapshots
    snap_res = client.post(
        "/api/playsets/main-ps/snapshots",
        json={"label": "Before experiment"},
    )
    assert snap_res.status_code == 200
    snap_data = snap_res.json()
    assert snap_data["reason"] == "manual"
    assert snap_data["label"] == "Before experiment"
    snap_id = snap_data["snapshot_id"]

    snaps_list = client.get("/api/playsets/main-ps/snapshots")
    assert snaps_list.status_code == 200
    assert snaps_list.json()["slug"] == "main-ps"
    assert snaps_list.json()["snapshots"][0]["snapshot_id"] == snap_id

    # Edit name & items so current diverges from snapshot
    edited = client.put(
        "/api/playsets/main-ps",
        json={
            "name": "Edited Main Playset",
            "items": [{"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": False}],
        },
    )
    assert edited.status_code == 200

    # 2. Compare playset vs playset, playset vs snapshot, and traversal 400 rejection
    cmp_ps = client.get(
        "/api/playsets/compare",
        params={"left": "main-ps", "right": "other-ps"},
    )
    assert cmp_ps.status_code == 200
    assert cmp_ps.json()["summary"]["toggled"] == 1

    cmp_snap = client.get(
        "/api/playsets/compare",
        params={"left": "main-ps", "right": "main-ps", "left_snapshot": snap_id},
    )
    assert cmp_snap.status_code == 200
    assert cmp_snap.json()["summary"]["removed"] == 1
    assert cmp_snap.json()["summary"]["toggled"] == 1

    for bad_params in (
        {"left": "../etc", "right": "main-ps"},
        {"left": "main-ps", "right": "../etc"},
        {"left": "main-ps", "right": "main-ps", "left_snapshot": "../bad"},
        {"left": "main-ps", "right": "main-ps", "right_snapshot": "../bad"},
    ):
        assert client.get("/api/playsets/compare", params=bad_params).status_code == 400

    # 3. Restore snapshot -> restores name + items, saves pre_restore, re-resolves active
    restored = client.post(f"/api/playsets/main-ps/snapshots/{snap_id}/restore")
    assert restored.status_code == 200
    r_json = restored.json()
    assert r_json["restored_snapshot_id"] == snap_id
    assert r_json["playset"]["name"] == "Main Playset"
    assert [i["registry_id"] for i in r_json["playset"]["items"]] == [
        "mod/ugc_999999999.mod",
        "mod/ugc_683230077.mod",
    ]
    assert client.get("/api/status").json()["active_mods"] == 2

    snaps_after_restore = client.get("/api/playsets/main-ps/snapshots").json()["snapshots"]
    assert any(s["reason"] == "pre_restore" for s in snaps_after_restore)

    # 4. Fix-dependencies preview (with What-If summary & exact simulated_enabled_order)
    preview = client.post(
        "/api/playsets/main-ps/fix-dependencies/preview",
        json={"strategy": "minimal"},
    )
    assert preview.status_code == 200
    p_json = preview.json()
    assert p_json["initial_late_count"] == 1
    assert p_json["remaining_late_count"] == 0
    assert len(p_json["moves"]) == 1
    assert p_json["whatif_summary"] is not None
    assert "new_conflicts_count" in p_json["whatif_summary"]
    assert "resolved_conflicts_count" in p_json["whatif_summary"]
    assert "winner_changed_count" in p_json["whatif_summary"]
    assert p_json["simulated_enabled_order"] == p_json["plan_enabled_order"]

    # 4b. Fix-dependencies preview with include_whatif=False skips simulate_whatif
    def _fail_whatif(*_args, **_kwargs):
        raise AssertionError("should not run")

    monkeypatch.setattr("stellaris_codex.api.routers.playsets.simulate_whatif", _fail_whatif)
    preview_fast = client.post(
        "/api/playsets/main-ps/fix-dependencies/preview",
        json={"strategy": "minimal", "include_whatif": False},
    )
    assert preview_fast.status_code == 200
    pf_json = preview_fast.json()
    assert len(pf_json["moves"]) == 1
    assert pf_json["whatif_summary"] is None
    assert pf_json["simulated_enabled_order"] is None

    # 5. Fix-dependencies apply -> saves pre_fix_deps, reorders items, clears late dependencies
    applied = client.post(
        "/api/playsets/main-ps/fix-dependencies/apply",
        json={"strategy": "minimal"},
    )
    assert applied.status_code == 200
    a_json = applied.json()
    assert a_json["applied"] is True
    assert [i["registry_id"] for i in a_json["playset"]["items"]] == [
        "mod/ugc_683230077.mod",
        "mod/ugc_999999999.mod",
    ]

    snaps_after_fix = client.get("/api/playsets/main-ps/snapshots").json()["snapshots"]
    assert any(s["reason"] == "pre_fix_deps" for s in snaps_after_fix)

    preview_after = client.post(
        "/api/playsets/main-ps/fix-dependencies/preview",
        json={"strategy": "minimal"},
    )
    assert preview_after.status_code == 200
    assert preview_after.json()["initial_late_count"] == 0
    assert preview_after.json()["moves"] == []


def test_target_game_version_override_reclassifies_mods_and_persists(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    # Add common/traits conflict to verify version-gated FIOS (<4.6) -> LIOS (>=4.6) switch
    mod_a_dir = tmp_path / "ws" / "683230077"
    (mod_a_dir / "common" / "traits").mkdir(parents=True, exist_ok=True)
    (mod_a_dir / "common" / "traits" / "00_a.txt").write_text("trait_test = { cost = 1 }\n", encoding="utf-8")

    mod_b_dir = tmp_path / "ws" / "999999999"
    (mod_b_dir / "common" / "traits").mkdir(parents=True, exist_ok=True)
    (mod_b_dir / "common" / "traits" / "zz_b.txt").write_text("trait_test = { cost = 2 }\n", encoding="utf-8")
    (user / "mod" / "ugc_999999999.mod").write_text(
        f'name="Mod B"\npath="{mod_b_dir.as_posix()}"\nremote_file_id="999999999"\nsupported_version="4.6.*"\n',
        encoding="utf-8",
    )
    (user / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": ["mod/ugc_683230077.mod", "mod/ugc_999999999.mod"]}),
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    # Installed game is 4.5.4 (compat 4.5): NSC3 (4.5.*) is compatible, Mod B (4.6.*) is newer/outdated, traits is FIOS
    s0 = client.get("/api/status").json()
    assert s0["target_game_version"] is None
    assert s0["installed_game_version"]["mods_compatibility_version"] == "4.5"
    assert s0["game_version"]["mods_compatibility_version"] == "4.5"
    assert "4.6" in s0["available_target_versions"]

    mods0 = {m["registry_id"]: m for m in client.get("/api/mods").json()["mods"]}
    assert mods0["mod/ugc_683230077.mod"]["version_status"] == "compatible"
    trait_conflicts0 = client.get("/api/conflicts", params={"category": "common/traits"}).json()["items"]
    assert trait_conflicts0[0]["rule"] == "FIOS"

    # Reject invalid version format
    bad = client.put("/api/system/target-version", json={"target_version": "not-a-version"})
    assert bad.status_code == 400

    # Aim for Stellaris 4.6
    res = client.put("/api/system/target-version", json={"target_version": "v4.6.*"})
    assert res.status_code == 200
    s1 = res.json()
    assert s1["target_game_version"] == "4.6"
    assert s1["game_version"]["mods_compatibility_version"] == "4.6"
    assert s1["installed_game_version"]["mods_compatibility_version"] == "4.5"

    mods1 = {m["registry_id"]: m for m in client.get("/api/mods").json()["mods"]}
    assert mods1["mod/ugc_683230077.mod"]["version_status"] == "older"
    assert mods1["mod/ugc_999999999.mod"]["version_status"] == "compatible"

    trait_conflicts1 = client.get("/api/conflicts", params={"category": "common/traits"}).json()["items"]
    assert trait_conflicts1[0]["rule"] == "LIOS"

    baseline1 = client.get("/api/validate/baseline").json()
    assert any(
        f["code"] == "minor_version_older" and "mod/ugc_683230077.mod" in f.get("registry_ids", [])
        for f in baseline1["findings"]
    )

    # Target version persists across a fresh CodexState/app instance
    app2 = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client2 = TestClient(app2, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    s2 = client2.get("/api/status").json()
    assert s2["target_game_version"] == "4.6"
    assert s2["game_version"]["mods_compatibility_version"] == "4.6"

    # Reset back to Auto (installed)
    reset = client2.put("/api/system/target-version", json={"target_version": None})
    assert reset.status_code == 200
    assert reset.json()["target_game_version"] is None
    assert reset.json()["game_version"]["mods_compatibility_version"] == "4.5"


def test_merge_preview_and_diff_prefer_winner_entry_when_mod_has_multiple_files(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    mod2_dir = tmp_path / "ws" / "999999999"
    (mod2_dir / "common" / "buildings").mkdir(parents=True, exist_ok=True)
    # In LIOS, zz_win.txt beats mm_b.txt even though zz_win.txt isn't necessarily last in timeline iteration
    # if another file in the same layer sorts later or is ordered differently; put 00_lose.txt and zz_win.txt in mod2
    (mod2_dir / "common" / "buildings" / "00_lose.txt").write_text("b_1 = { cost = 111 }\n", encoding="utf-8")
    (mod2_dir / "common" / "buildings" / "zz_win.txt").write_text("b_1 = { cost = 999 }\n", encoding="utf-8")
    (user / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": ["mod/ugc_683230077.mod", "mod/ugc_999999999.mod"]}),
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    conflicts = client.get("/api/conflicts", params={"category": "common/buildings"}).json()["items"]
    b1 = next(c for c in conflicts if c["key"] == "b_1")
    diff = client.get(f"/api/conflicts/{b1['conflict_id']}/diff", params={"left_layer": 1, "right_layer": 2}).json()
    assert "999" in diff["right_text"]
    preview = client.get(
        f"/api/conflicts/{b1['conflict_id']}/merge-preview",
        params={"left_layer": 1, "right_layer": 2},
    ).json()
    assert "999" in preview["default_merged_text"]


def test_trusted_host_middleware_blocks_dns_rebinding(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)

    evil_client = TestClient(
        app,
        base_url="http://evil.example:8765",
        headers={"X-Codex-Request": "1", "Host": "evil.example:8765"},
    )
    assert evil_client.get("/api/status").status_code == 400
    assert evil_client.post("/api/playsets", json={"name": "RebindTest"}).status_code == 400

    local_client = TestClient(
        app,
        base_url="http://localhost:8765",
        headers={"X-Codex-Request": "1"},
    )
    assert local_client.get("/api/status").status_code == 200

    ipv6_client = TestClient(
        app,
        base_url="http://127.0.0.1:8765",
        headers={"X-Codex-Request": "1", "Host": "[::1]:8765"},
    )
    assert ipv6_client.get("/api/status").status_code == 200


def test_h4_resolve_active_uses_lock_and_invalidates_epochs_after_swap(tmp_path: Path):
    import threading
    from stellaris_codex.api.state import CodexState

    game, user, data = _setup_fixture_env(tmp_path)
    state = CodexState(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    assert isinstance(state._lock, type(threading.RLock()))

    observed_epochs: list[tuple[int, int]] = []
    orig_resolve = state.resolve_active

    def _check():
        before_cand = state._candidates_epoch
        orig_resolve()
        after_cand = state._candidates_epoch
        observed_epochs.append((before_cand, after_cand))

    _check()
    assert observed_epochs[0][1] > observed_epochs[0][0]


def _setup_workshop_sync_sandbox(
    tmp_path: Path,
    *,
    with_acf: bool = False,
    workshop_ids: list[str] | None = None,
) -> tuple[Path, Path, Path, Path, Path]:
    game = tmp_path / "game"
    user = tmp_path / "user"
    data = tmp_path / "data"
    ws = tmp_path / "steamapps" / "workshop" / "content" / "281990"
    acf = tmp_path / "steamapps" / "workshop" / "appworkshop_281990.acf"
    (game / "common" / "buildings").mkdir(parents=True)
    (game / "launcher-settings.json").write_text(
        json.dumps({"version": "4.5.4", "rawVersion": "v4.5.4", "modsCompatibilityVersion": "4.5"}),
        encoding="utf-8",
    )
    (game / "common" / "buildings" / "00_b.txt").write_text("b_1 = { cost = 100 }\n", encoding="utf-8")
    user.mkdir(parents=True, exist_ok=True)
    ws.mkdir(parents=True, exist_ok=True)

    installed_wids = workshop_ids or []
    for wid in installed_wids:
        mod_dir = ws / wid
        (mod_dir / "common" / "buildings").mkdir(parents=True, exist_ok=True)
        (mod_dir / "descriptor.mod").write_text(
            f'name="Workshop Mod {wid}"\nsupported_version="4.5.*"\n',
            encoding="utf-8",
        )
        (mod_dir / "common" / "buildings" / f"zz_{wid}.txt").write_text(
            f"b_1 = {{ cost = {wid[-3:]} }}\n",
            encoding="utf-8",
        )

    if with_acf:
        entries = "\n".join(f'        "{wid}" {{ "size" "10" }}' for wid in installed_wids)
        acf.write_text(
            f'"AppWorkshop"\n{{\n    "WorkshopItemsInstalled"\n    {{\n{entries}\n    }}\n}}\n',
            encoding="utf-8",
        )
    return game, user, ws, acf, data


def test_startup_sync_runs_once_before_initial_playset_resolution(tmp_path: Path, monkeypatch):
    import time

    from stellaris_codex.api import state as state_mod
    from stellaris_codex.formats import workshop_sync as ws_sync_mod

    _mock_paradox_idle(monkeypatch)
    wid = "1121692237"
    game, user, ws, _acf, data = _setup_workshop_sync_sandbox(tmp_path / "sync", workshop_ids=[wid])
    (user / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": [f"mod/ugc_{wid}.mod"]}),
        encoding="utf-8",
    )
    assert not (user / "mod" / f"ugc_{wid}.mod").exists()

    sync_calls: list[tuple[Path, Path]] = []
    sync_backup_roots: list[Path | None] = []
    real_sync = ws_sync_mod.sync_workshop_descriptors

    def spy_sync(user_dir: Path, workshop_dir: Path, **kwargs):
        sync_calls.append((user_dir, workshop_dir))
        sync_backup_roots.append(kwargs.get("backup_root"))
        return real_sync(user_dir, workshop_dir, **kwargs)

    monkeypatch.setattr(state_mod, "sync_workshop_descriptors", spy_sync)

    app = create_app(
        paths=discover_paths(game_dir=game, user_dir=user, workshop_dir=ws),
        data_root=data,
    )
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    assert len(sync_calls) == 1
    # Startup sync must be given the backup folder; without it, prune and repair silently stop.
    assert sync_backup_roots == [data / "backups" / "workshop_sync"]
    assert (user / "mod" / f"ugc_{wid}.mod").is_file()
    status = client.get("/api/status").json()
    assert status["active_mods"] == 1
    assert status["last_workshop_sync"]["created"] == [f"mod/ugc_{wid}.mod"]

    # Also verify defer_index=True runs startup sync exactly once (not twice in background worker)
    sync_calls.clear()
    game_d, user_d, ws_d, _acf_d, data_d = _setup_workshop_sync_sandbox(tmp_path / "defer", workshop_ids=[wid])
    (user_d / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": [f"mod/ugc_{wid}.mod"]}),
        encoding="utf-8",
    )
    app_defer = create_app(
        paths=discover_paths(game_dir=game_d, user_dir=user_d, workshop_dir=ws_d),
        data_root=data_d,
        defer_index=True,
    )
    client_defer = TestClient(app_defer, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        st = client_defer.get("/api/status").json()
        if st["indexing"]["state"] == "ready":
            break
        time.sleep(0.01)

    assert len(sync_calls) == 1
    assert st["indexing"]["state"] == "ready"
    assert st["active_mods"] == 1
    assert st["last_workshop_sync"]["created"] == [f"mod/ugc_{wid}.mod"]


def test_startup_and_reindex_skip_sync_with_preserved_warning_when_blocked_apply(tmp_path: Path, monkeypatch):
    wid = "1121692237"
    game, user, ws, _acf, data = _setup_workshop_sync_sandbox(tmp_path, workshop_ids=[wid])
    (user / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": [f"mod/ugc_{wid}.mod"]}),
        encoding="utf-8",
    )

    def blocked():
        return {"stellaris_running": True, "launcher_running": False, "blocked_apply": True}

    monkeypatch.setattr("stellaris_codex.api.app.get_paradox_process_status", blocked)
    monkeypatch.setattr("stellaris_codex.playsets.paradox_sync.get_paradox_process_status", blocked)

    app = create_app(
        paths=discover_paths(game_dir=game, user_dir=user, workshop_dir=ws),
        data_root=data,
    )
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    expected_warn = "Skipped Steam Workshop descriptor sync because Stellaris or Paradox Launcher is running."
    assert not (user / "mod" / f"ugc_{wid}.mod").exists()
    status = client.get("/api/status").json()
    assert status["last_workshop_sync"] is None
    assert expected_warn in status["parse_warnings"]

    reidx = client.post("/api/reindex")
    assert reidx.status_code == 200
    assert not (user / "mod" / f"ugc_{wid}.mod").exists()
    assert expected_warn in reidx.json()["parse_warnings"]
    assert expected_warn in client.get("/api/status").json()["parse_warnings"]


def test_post_sync_workshop_lifecycle_and_guards(tmp_path: Path, monkeypatch):
    import shutil

    from fastapi import HTTPException
    from stellaris_codex.api.routers import playsets as playsets_router

    _mock_paradox_idle(monkeypatch)

    # 1. 400 when workshop_dir is None, and 400 when user_dir is None
    from dataclasses import replace

    game_no_ws, user_no_ws, data_no_ws = _setup_fixture_env(tmp_path / "no_ws")
    app_no_ws = create_app(
        paths=discover_paths(game_dir=game_no_ws, user_dir=user_no_ws),
        data_root=data_no_ws,
    )
    client_no_ws = TestClient(app_no_ws, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    r_400 = client_no_ws.post("/api/steam/sync-workshop")
    assert r_400.status_code == 400

    orig_paths = app_no_ws.state.codex.paths
    app_no_ws.state.codex.paths = replace(orig_paths, user_dir=None)
    try:
        r_400_user = client_no_ws.post("/api/steam/sync-workshop")
        assert r_400_user.status_code == 400
    finally:
        app_no_ws.state.codex.paths = orig_paths

    # 2. Full lifecycle sandbox with ACF
    game, user, ws, acf, data = _setup_workshop_sync_sandbox(
        tmp_path / "lifecycle",
        with_acf=True,
        workshop_ids=["111"],
    )
    (user / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": ["mod/ugc_111.mod"]}),
        encoding="utf-8",
    )
    app = create_app(
        paths=discover_paths(game_dir=game, user_dir=user, workshop_dir=ws),
        data_root=data,
    )
    monkeypatch.setattr(
        app.state.codex.steam_client,
        "fetch_published_file_details",
        lambda ids: {wid: {"publishedfileid": wid, "title": f"Mod {wid}"} for wid in ids},
    )
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    # 3. 409 when blocked_apply=True
    monkeypatch.setattr(
        "stellaris_codex.api.app.get_paradox_process_status",
        lambda: {"stellaris_running": True, "launcher_running": False, "blocked_apply": True},
    )
    assert client.post("/api/steam/sync-workshop").status_code == 409
    _mock_paradox_idle(monkeypatch)

    # 4. 403 when read_only=True
    app.state.codex.read_only = True
    try:
        assert client.post("/api/steam/sync-workshop").status_code == 403
    finally:
        app.state.codex.read_only = False

    # 5. 409 when is_indexing() is True (TOCTOU / direct handler check)
    with monkeypatch.context() as mp:
        mp.setattr(app.state.codex, "is_indexing", lambda: True)
        try:
            playsets_router.sync_workshop(state=app.state.codex)
            raise AssertionError("Expected HTTPException 409 when indexing")
        except HTTPException as exc:
            assert exc.status_code == 409

    # 6. 200 on subscribing a new Workshop mod -> created + reindexed=True + visible in /api/mods
    mod_222 = ws / "222"
    (mod_222 / "common" / "buildings").mkdir(parents=True)
    (mod_222 / "descriptor.mod").write_text('name="Workshop Mod 222"\nsupported_version="4.5.*"\n', encoding="utf-8")
    (mod_222 / "common" / "buildings" / "zz_222.txt").write_text("b_2 = { cost = 222 }\n", encoding="utf-8")
    acf.write_text(
        '"AppWorkshop"\n{\n    "WorkshopItemsInstalled"\n    {\n'
        '        "111" { "size" "10" }\n'
        '        "222" { "size" "10" }\n'
        "    }\n}\n",
        encoding="utf-8",
    )

    res_create = client.post("/api/steam/sync-workshop")
    assert res_create.status_code == 200
    body_create = res_create.json()
    assert body_create["reindexed"] is True
    assert body_create["created"] == ["mod/ugc_222.mod"]
    assert body_create["updated"] == []
    assert body_create["pruned"] == []
    assert body_create["refreshed_steam_count"] == 2
    mods_after_add = [m["registry_id"] for m in client.get("/api/mods").json()["mods"]]
    assert "mod/ugc_222.mod" in mods_after_add

    # 7. 200 on immediate repeat call with no disk changes -> reindexed=False, unchanged_count >= 1
    res_repeat = client.post("/api/steam/sync-workshop")
    assert res_repeat.status_code == 200
    body_repeat = res_repeat.json()
    assert body_repeat["reindexed"] is False
    assert body_repeat["created"] == []
    assert body_repeat["updated"] == []
    assert body_repeat["pruned"] == []
    assert body_repeat["unchanged_count"] >= 2

    # 8. 200 after deleting ws/222 and removing 222 from ACF -> pruned + reindexed=True
    shutil.rmtree(mod_222)
    acf.write_text(
        '"AppWorkshop"\n{\n    "WorkshopItemsInstalled"\n    {\n'
        '        "111" { "size" "10" }\n'
        "    }\n}\n",
        encoding="utf-8",
    )
    res_prune = client.post("/api/steam/sync-workshop")
    assert res_prune.status_code == 200
    body_prune = res_prune.json()
    assert body_prune["pruned"] == ["mod/ugc_222.mod"]
    assert body_prune["reindexed"] is True
    assert not (user / "mod" / "ugc_222.mod").exists()
    # The pruned descriptor was backed up first, outside the mod folder, and the API says where.
    backup_dir = Path(body_prune["backup_dir"])
    assert backup_dir.parent == data / "backups" / "workshop_sync"
    assert (backup_dir / "ugc_222.mod").is_file()
    assert 'remote_file_id="222"' in (backup_dir / "ugc_222.mod").read_text(encoding="utf-8")
    assert body_repeat["backup_dir"] is None
    mods_after_prune = [m["registry_id"] for m in client.get("/api/mods").json()["mods"]]
    assert "mod/ugc_222.mod" not in mods_after_prune


def test_sync_workshop_succeeds_with_warning_when_steam_http_fails(tmp_path: Path, monkeypatch):
    _mock_paradox_idle(monkeypatch)
    game, user, ws, _acf, data = _setup_workshop_sync_sandbox(tmp_path, workshop_ids=[])
    (user / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": []}),
        encoding="utf-8",
    )

    app = create_app(
        paths=discover_paths(game_dir=game, user_dir=user, workshop_dir=ws),
        data_root=data,
    )
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    wid = "333"
    mod_333 = ws / wid
    mod_333.mkdir(parents=True)
    (mod_333 / "descriptor.mod").write_text('name="Steam Fail Mod"\nsupported_version="4.5.*"\n', encoding="utf-8")

    steam_warning = "Steam Workshop request failed; using cached metadata (simulated timeout)"

    def failing_steam_fetch(ids: list[str]) -> dict[str, dict[str, object]]:
        app.state.codex.steam_client.last_warnings = [steam_warning]
        return {}

    monkeypatch.setattr(app.state.codex.steam_client, "fetch_published_file_details", failing_steam_fetch)

    res = client.post("/api/steam/sync-workshop")
    assert res.status_code == 200
    body = res.json()
    assert body["created"] == [f"mod/ugc_{wid}.mod"]
    assert body["reindexed"] is True
    assert body["refreshed_steam_count"] == 0
    assert steam_warning in body["warnings"]
    assert f"mod/ugc_{wid}.mod" in [m["registry_id"] for m in client.get("/api/mods").json()["mods"]]


def test_conflicts_filtering_bulk_accept_unaccept_and_status_badges(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)

    mod2_root = tmp_path / "ws" / "999999999"  # OtherMod
    mod3_root = tmp_path / "ws" / "555555555"  # UI Overhaul

    # Civics (2-segment common/governments normalization), gfx/interface/icons (1-segment gfx normalization),
    # identical Tier-1 file, and non-identical Tier-1 file
    for root, civic_val, gui_val in (
        (mod2_root, 10, "gui_other"),
        (mod3_root, 20, "gui_ui"),
    ):
        (root / "common" / "governments" / "civics").mkdir(parents=True, exist_ok=True)
        (root / "gfx" / "interface" / "icons").mkdir(parents=True, exist_ok=True)

    (mod2_root / "common" / "governments" / "civics" / "10_other_civics.txt").write_text(
        "civic_alpha = { modification = no }\n", encoding="utf-8"
    )
    (mod3_root / "common" / "governments" / "civics" / "90_ui_civics.txt").write_text(
        "civic_alpha = { modification = yes }\n", encoding="utf-8"
    )
    (mod2_root / "gfx" / "interface" / "icons" / "shared_diff.gui").write_text(
        "guiTypes = { name = other }\n", encoding="utf-8"
    )
    (mod3_root / "gfx" / "interface" / "icons" / "shared_diff.gui").write_text(
        "guiTypes = { name = ui_overhaul }\n", encoding="utf-8"
    )
    (mod2_root / "gfx" / "interface" / "icons" / "shared_identical.gui").write_text(
        "guiTypes = { name = identical_bytes }\n", encoding="utf-8"
    )
    (mod3_root / "gfx" / "interface" / "icons" / "shared_identical.gui").write_text(
        "guiTypes = { name = identical_bytes }\n", encoding="utf-8"
    )

    (user / "mod" / "ugc_555555555.mod").write_text(
        f'name="UI Overhaul"\npath="{mod3_root.as_posix()}"\nremote_file_id="555555555"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    client.post("/api/playsets", json={"name": "Triage Pack", "slug": "triage-pack"})
    client.put(
        "/api/playsets/triage-pack",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_999999999.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_555555555.mod", "enabled": True},
            ]
        },
    )
    client.post("/api/playsets/triage-pack/activate")

    st0 = client.get("/api/status").json()
    # mod_conflicts: b_1 (OtherMod vs NSC3), civic_alpha (OtherMod vs UI Overhaul),
    # shared_diff.gui (OtherMod vs UI Overhaul), shared_identical.gui (identical=True)
    assert st0["mod_conflicts"] == 4
    assert st0["non_identical_mod_conflicts"] == 3
    assert st0["accepted_mod_conflicts"] == 0
    assert st0["unreviewed_mod_conflicts"] == 3
    assert st0["accepted_conflicts_total"] == 0

    # Multi-token AND search matching mod_name + relpath + key
    s_res = client.get("/api/conflicts", params={"search": "overhaul 90_ui_civics civic_alpha"}).json()
    assert s_res["total"] == 1
    assert s_res["items"][0]["key"] == "civic_alpha"
    assert s_res["items"][0]["accepted"] is False
    assert s_res["items"][0]["accepted_at"] is None
    assert len(s_res["items"][0]["resolution_fingerprint"]) == 16

    # Multi-token search where one token fails -> 0 results
    assert client.get("/api/conflicts", params={"search": "overhaul nonexistent_token"}).json()["total"] == 0

    # winner_mod and loser_mod filters (by mod_name and registry_id, case-insensitive)
    win_ui = client.get("/api/conflicts", params={"winner_mod": "ui overhaul", "hide_identical": True}).json()
    assert {c["key"] for c in win_ui["items"]} == {"civic_alpha", "gfx/interface/icons/shared_diff.gui"}

    lose_other = client.get("/api/conflicts", params={"loser_mod": "MOD/UGC_999999999.MOD", "hide_identical": True}).json()
    assert {c["key"] for c in lose_other["items"]} == {
        "b_1",
        "civic_alpha",
        "gfx/interface/icons/shared_diff.gui",
    }

    lose_vanilla = client.get("/api/conflicts", params={"loser_mod": "vanilla"}).json()
    assert {c["key"] for c in lose_vanilla["items"]} == {"b_1"}

    # category_counts normalizes common/governments/civics -> common/governments and gfx/interface/icons -> gfx,
    # and stays un-narrowed when category filter is active so sibling chips remain visible
    cat_filtered = client.get(
        "/api/conflicts",
        params={"scope": "mod_conflict", "hide_identical": True, "category": "common/buildings"},
    ).json()
    assert cat_filtered["total"] == 1
    cat_map = {entry["category"]: entry["count"] for entry in cat_filtered["category_counts"]}
    assert cat_map == {
        "common/buildings": 1,
        "common/governments": 1,
        "gfx": 1,
    }

    # XOR validation on POST /api/conflicts/accept and /api/conflicts/unaccept
    assert client.post("/api/conflicts/accept", json={}).status_code == 400
    assert client.post("/api/conflicts/accept", json={"accept_filtered": True}).status_code == 400
    assert (
        client.post(
            "/api/conflicts/accept",
            json={"conflict_ids": ["abc"], "accept_filtered": True, "filters": {}},
        ).status_code
        == 400
    )
    assert client.post("/api/conflicts/unaccept", json={}).status_code == 400
    assert client.post("/api/conflicts/unaccept", json={"unaccept_filtered": True}).status_code == 400
    assert (
        client.post(
            "/api/conflicts/unaccept",
            json={"fingerprints": ["fp1"], "unaccept_filtered": True, "filters": {}},
        ).status_code
        == 400
    )

    # Accept single non-identical conflict + identical conflict
    snaps_before_triage = client.get("/api/playsets/triage-pack/snapshots").json()["snapshots"]
    all_mod_c = client.get("/api/conflicts", params={"scope": "mod_conflict"}).json()["items"]
    by_key = {c["key"]: c for c in all_mod_c}
    cid_b1 = by_key["b_1"]["conflict_id"]
    cid_ident = by_key["gfx/interface/icons/shared_identical.gui"]["conflict_id"]

    acc_res = client.post("/api/conflicts/accept", json={"conflict_ids": [cid_b1, cid_ident]})
    assert acc_res.status_code == 200
    acc_body = acc_res.json()
    assert acc_body["playset_slug"] == "triage-pack"
    assert acc_body["accepted_added"] == 2
    assert acc_body["total_accepted"] == 2
    assert len(acc_body["added_fingerprints"]) == 2

    # Triage edits create ZERO new PlaysetStore snapshots
    assert client.get("/api/playsets/triage-pack/snapshots").json()["snapshots"] == snaps_before_triage

    # Status reflects 1 accepted non-identical mod_conflict (unreviewed drops 3 -> 2) and 2 total accepted
    st1 = client.get("/api/status").json()
    assert st1["mod_conflicts"] == 4
    assert st1["non_identical_mod_conflicts"] == 3
    assert st1["accepted_mod_conflicts"] == 1
    assert st1["unreviewed_mod_conflicts"] == 2
    assert st1["accepted_conflicts_total"] == 2

    # Default GET /api/conflicts hides accepted items, while reporting accepted_count & unaccepted_count
    list_hidden = client.get("/api/conflicts", params={"scope": "mod_conflict"}).json()
    assert list_hidden["total"] == 2
    assert list_hidden["unaccepted_count"] == 2
    assert list_hidden["accepted_count"] == 2

    list_shown = client.get(
        "/api/conflicts",
        params={"scope": "mod_conflict", "include_accepted": True},
    ).json()
    assert list_shown["total"] == 4
    shown_b1 = next(c for c in list_shown["items"] if c["conflict_id"] == cid_b1)
    assert shown_b1["accepted"] is True
    assert shown_b1["accepted_at"].endswith("Z")

    # Diff endpoint also returns resolution_fingerprint, accepted, accepted_at
    diff_b1 = client.get(f"/api/conflicts/{cid_b1}/diff", params={"left_layer": 1, "right_layer": 2}).json()
    assert diff_b1["resolution_fingerprint"] == shown_b1["resolution_fingerprint"]
    assert diff_b1["accepted"] is True
    assert diff_b1["accepted_at"] == shown_b1["accepted_at"]

    # Toast Undo via added_fingerprints
    undo_res = client.post(
        "/api/conflicts/unaccept",
        json={"fingerprints": acc_body["added_fingerprints"]},
    )
    assert undo_res.status_code == 200
    assert undo_res.json() == {
        "playset_slug": "triage-pack",
        "unaccepted_removed": 2,
        "total_accepted": 0,
    }
    assert client.get("/api/status").json()["unreviewed_mod_conflicts"] == 3

    # Bulk accept_filtered across all non-identical mod_conflicts -> unreviewed_mod_conflicts drops to 0!
    bulk_acc = client.post(
        "/api/conflicts/accept",
        json={
            "accept_filtered": True,
            "filters": {"scope": "mod_conflict", "hide_identical": True},
        },
    )
    assert bulk_acc.status_code == 200
    assert bulk_acc.json()["accepted_added"] == 3
    assert client.get("/api/status").json()["unreviewed_mod_conflicts"] == 0

    # Bulk unaccept_filtered for winner_mod == "UI Overhaul" -> removes 2, leaves b_1 accepted
    bulk_unacc = client.post(
        "/api/conflicts/unaccept",
        json={
            "unaccept_filtered": True,
            "filters": {"scope": "mod_conflict", "winner_mod": "UI Overhaul"},
        },
    )
    assert bulk_unacc.status_code == 200
    assert bulk_unacc.json() == {
        "playset_slug": "triage-pack",
        "unaccepted_removed": 2,
        "total_accepted": 1,
    }
    assert client.get("/api/status").json()["unreviewed_mod_conflicts"] == 2


def test_winner_and_loser_mod_filters_handle_intra_mod_duplicates(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    # Mod 1 (NSC3) has BOTH an early losing file (00_early.txt) AND a late winning file (zz_b.txt) for b_1,
    # while Mod 2 (OtherMod) has mm_b.txt (losing).
    mod1_buildings = tmp_path / "ws" / "683230077" / "common" / "buildings"
    (mod1_buildings / "00_early.txt").write_text("b_1 = { cost = 110 }\n", encoding="utf-8")

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    client.post("/api/playsets", json={"name": "Intra Dup", "slug": "intra-dup"})
    client.put(
        "/api/playsets/intra-dup",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_999999999.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": True},
            ]
        },
    )
    client.post("/api/playsets/intra-dup/activate")

    # NSC3 wins b_1 (via zz_b.txt), even though NSC3 also has an "overridden" timeline entry (00_early.txt).
    win_nsc = client.get("/api/conflicts", params={"winner_mod": "NSC3"}).json()
    assert [c["key"] for c in win_nsc["items"]] == ["b_1"]

    # NSC3 must NOT match loser_mod because NSC3 is the winning mod!
    lose_nsc = client.get("/api/conflicts", params={"loser_mod": "NSC3"}).json()
    assert lose_nsc["items"] == []
    lose_nsc_reg = client.get("/api/conflicts", params={"loser_mod": "mod/ugc_683230077.mod"}).json()
    assert lose_nsc_reg["items"] == []

    # OtherMod and vanilla DO match loser_mod
    assert len(client.get("/api/conflicts", params={"loser_mod": "OtherMod"}).json()["items"]) == 1
    assert len(client.get("/api/conflicts", params={"loser_mod": "vanilla"}).json()["items"]) == 1


def test_accept_unknown_conflict_id_returns_404(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    res = client.post("/api/conflicts/accept", json={"conflict_ids": ["deadbeef00000000"]})
    assert res.status_code == 404


def test_triage_endpoints_with_no_active_playset(tmp_path: Path):
    from stellaris_codex.model.types import StellarisPaths

    app = create_app(
        paths=StellarisPaths(game_dir=None, user_dir=None, workshop_dir=None),
        data_root=tmp_path / "empty_data",
    )
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    st = client.get("/api/status")
    assert st.status_code == 200
    assert st.json()["active_playset_slug"] is None
    assert st.json()["unreviewed_mod_conflicts"] == 0
    assert st.json()["accepted_conflicts_total"] == 0

    cf = client.get("/api/conflicts")
    assert cf.status_code == 200
    assert cf.json()["accepted_count"] == 0
    assert cf.json()["unaccepted_count"] == 0
    assert cf.json()["category_counts"] == []

    assert client.post("/api/conflicts/accept", json={"conflict_ids": ["any"]}).status_code == 400
    assert client.post("/api/conflicts/unaccept", json={"fingerprints": ["fp1"]}).status_code == 400
    assert (
        client.post("/api/validate/ignore", json={"source": "baseline", "finding_ids": ["f1"]}).status_code
        == 400
    )
    assert (
        client.post("/api/validate/unignore", json={"source": "baseline", "finding_ids": ["f1"]}).status_code
        == 400
    )


def test_unaccept_honors_explicit_playset_slug(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    items = [
        {"type": "mod", "registry_id": "mod/ugc_999999999.mod", "enabled": True},
        {"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": True},
    ]
    for slug in ("ps-alpha", "ps-beta"):
        client.post("/api/playsets", json={"name": slug, "slug": slug})
        client.put(f"/api/playsets/{slug}", json={"items": items})

    client.post("/api/playsets/ps-alpha/activate")
    cid = client.get("/api/conflicts").json()["items"][0]["conflict_id"]
    acc_alpha = client.post("/api/conflicts/accept", json={"conflict_ids": [cid]}).json()
    fps = acc_alpha["added_fingerprints"]

    # Also accept in ps-beta and leave ps-beta active
    client.post("/api/playsets/ps-beta/activate")
    client.post("/api/conflicts/accept", json={"conflict_ids": [cid]})

    # Reject unknown explicit playset_slug with 404, and unaccept_filtered on non-active slug with 400
    assert (
        client.post(
            "/api/conflicts/unaccept",
            json={"fingerprints": fps, "playset_slug": "no-such-playset"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/conflicts/unaccept",
            json={
                "unaccept_filtered": True,
                "filters": {"scope": "mod_conflict"},
                "playset_slug": "ps-alpha",
            },
        ).status_code
        == 400
    )
    bad_cid_non_active = client.post(
        "/api/conflicts/unaccept",
        json={"conflict_ids": [cid], "playset_slug": "ps-alpha"},
    )
    assert bad_cid_non_active.status_code == 400
    assert (
        bad_cid_non_active.json()["detail"]
        == "conflict_ids requires targeting the active playset; pass fingerprints for non-active playsets."
    )

    # Explicit playset_slug="ps-alpha" removes from ps-alpha while leaving active ps-beta untouched
    res = client.post(
        "/api/conflicts/unaccept",
        json={"fingerprints": fps, "playset_slug": "ps-alpha"},
    )
    assert res.status_code == 200
    assert res.json() == {
        "playset_slug": "ps-alpha",
        "unaccepted_removed": 1,
        "total_accepted": 0,
    }
    assert client.get("/api/status").json()["accepted_conflicts_total"] == 1
    client.post("/api/playsets/ps-alpha/activate")
    assert client.get("/api/status").json()["accepted_conflicts_total"] == 0


def test_playset_lifecycle_triage_hooks_and_duplicate_mod_guard(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    # Give NSC3 an optional missing dependency so baseline emits a finding we can ignore
    nsc_mod = user / "mod" / "ugc_683230077.mod"
    nsc_mod.write_text(
        nsc_mod.read_text(encoding="utf-8") + 'dependencies={\n\t"Uninstalled Optional Core"\n}\n',
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    client.post("/api/playsets", json={"name": "Source Pack", "slug": "source-pack"})
    client.put(
        "/api/playsets/source-pack",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_999999999.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": True},
            ]
        },
    )
    client.post("/api/playsets/source-pack/activate")

    # Duplicate mod registry_id in PUT /api/playsets/{slug} is rejected with 400
    dup_put = client.put(
        "/api/playsets/source-pack",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": True},
                {"type": "separator", "id": "s1", "title": "Sep"},
                {"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": False},
            ]
        },
    )
    assert dup_put.status_code == 400
    assert "Duplicate mod registry_id in playset: mod/ugc_683230077.mod" in dup_put.json()["detail"]

    # Seed accepted conflict and ignored baseline finding on source-pack
    cid = client.get("/api/conflicts").json()["items"][0]["conflict_id"]
    assert client.post("/api/conflicts/accept", json={"conflict_ids": [cid]}).status_code == 200
    base_fid = client.get("/api/validate/baseline").json()["findings"][0]["finding_id"]
    assert (
        client.post("/api/validate/ignore", json={"source": "baseline", "finding_ids": [base_fid]}).status_code
        == 200
    )

    triage_dir = data / "playsets" / ".triage"
    assert (triage_dir / "source-pack.json").is_file()

    # 1. clone_from copies triage sidecar
    cloned = client.post(
        "/api/playsets",
        json={"name": "Cloned Pack", "slug": "cloned-pack", "clone_from": "source-pack"},
    )
    assert cloned.status_code == 200
    assert (triage_dir / "cloned-pack.json").is_file()
    client.post("/api/playsets/cloned-pack/activate")
    assert client.get("/api/status").json()["accepted_conflicts_total"] == 1
    assert client.get("/api/validate/baseline").json()["ignored_count"] == 1

    # 2. export/json omits codex_triage by default, includes it when include_triage=true
    exp_default = client.get("/api/playsets/source-pack/export/json").json()["export"]
    assert "codex_triage" not in exp_default

    exp_with_triage = client.get(
        "/api/playsets/source-pack/export/json",
        params={"include_triage": True},
    ).json()["export"]
    assert "codex_triage" in exp_with_triage
    assert len(exp_with_triage["codex_triage"]["accepted_conflicts"]) == 1
    assert f"baseline:{base_fid}" in exp_with_triage["codex_triage"]["ignored_findings"]

    # Inject malformed/mismatched ignored_findings entries to verify import_triage_dict sanitization
    exp_with_triage["codex_triage"]["ignored_findings"]["orphan_no_source"] = {"evidence_hash": "abc"}
    exp_with_triage["codex_triage"]["ignored_findings"][f"baseline:{base_fid}"]["source"] = "wrong_source"

    # 3. import/json writes codex_triage onto the newly allocated unique slug ("source-pack-2")
    imp_res = client.post("/api/playsets/import/json", json={"data": exp_with_triage, "activate": True})
    assert imp_res.status_code == 200
    imp_slug = imp_res.json()["slug"]
    assert imp_slug == "source-pack-2"
    assert (triage_dir / f"{imp_slug}.json").is_file()
    assert client.get("/api/status").json()["accepted_conflicts_total"] == 1
    assert client.get("/api/validate/baseline").json()["ignored_count"] == 1

    saved_imp_triage = json.loads((triage_dir / f"{imp_slug}.json").read_text(encoding="utf-8"))
    assert "orphan_no_source" not in saved_imp_triage["ignored_findings"]
    assert saved_imp_triage["ignored_findings"][f"baseline:{base_fid}"]["source"] == "baseline"

    # 4. delete_playset deletes triage sidecar
    del_res = client.delete("/api/playsets/cloned-pack")
    assert del_res.status_code == 200
    assert not (triage_dir / "cloned-pack.json").exists()


def test_reorder_relative_preview_collateral_dependency_gate_and_labelled_snapshot(tmp_path: Path):
    from stellaris_codex.model.types import PlaysetItem

    game, user, data = _setup_fixture_env(tmp_path)
    mod_a = tmp_path / "ws" / "683230077"  # NSC3 -> rename to Mod A
    mod_b = tmp_path / "ws" / "999999999"  # OtherMod -> rename to Mod B
    mod_c = tmp_path / "ws" / "777777777"  # Mod C (intermediary)
    mod_d = tmp_path / "ws" / "888888888"  # Mod D (disabled)
    mod_rp = tmp_path / "ws" / "444444444"  # Mod RP (declares replace_path)

    for p in (mod_a, mod_b, mod_c, mod_d, mod_rp):
        (p / "gfx").mkdir(parents=True, exist_ok=True)
        (p / "common" / "species_classes").mkdir(parents=True, exist_ok=True)

    # Pair Tier-1 conflict between Mod A and Mod B
    (mod_a / "gfx" / "pair_ab.gui").write_text("guiTypes = { a = 1 }\n", encoding="utf-8")
    (mod_b / "gfx" / "pair_ab.gui").write_text("guiTypes = { b = 2 }\n", encoding="utf-8")

    # Collateral Tier-1 file conflict between Mod A and intermediary Mod C
    (mod_a / "gfx" / "collateral_ac.gui").write_text("guiTypes = { a = 1 }\n", encoding="utf-8")
    (mod_c / "gfx" / "collateral_ac.gui").write_text("guiTypes = { c = 3 }\n", encoding="utf-8")

    # Collateral Tier-2 same-basename subfolder tie between Mod A and intermediary Mod C
    (mod_a / "common" / "buildings" / "sub_a").mkdir(parents=True, exist_ok=True)
    (mod_c / "common" / "buildings" / "sub_c").mkdir(parents=True, exist_ok=True)
    (mod_a / "common" / "buildings" / "sub_a" / "99_tie.txt").write_text(
        "b_tie_ac = { cost = 111 }\n", encoding="utf-8"
    )
    (mod_c / "common" / "buildings" / "sub_c" / "99_tie.txt").write_text(
        "b_tie_ac = { cost = 333 }\n", encoding="utf-8"
    )

    # Missing reference in Mod A so Script Impact scan has a cached report we can verify stays alive on dry_run
    (mod_a / "common" / "buildings" / "zz_b.txt").write_text(
        "b_1 = { cost = 200 prerequisites = { \"tech_missing_xyz\" } }\n", encoding="utf-8"
    )

    # Replace-path crossing setup: Mod A has a species_classes file suppressed while Mod RP is after Mod A
    (mod_a / "common" / "species_classes" / "01_a_species.txt").write_text(
        "SPC_A = { archetype = BIOLOGICAL }\n", encoding="utf-8"
    )

    (user / "mod" / "ugc_683230077.mod").write_text(
        f'name="Mod A"\npath="{mod_a.as_posix()}"\nremote_file_id="683230077"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    # Mod B depends on Mod A (satisfied when Mod A is before Mod B)
    (user / "mod" / "ugc_999999999.mod").write_text(
        f'name="Mod B"\npath="{mod_b.as_posix()}"\nremote_file_id="999999999"\nsupported_version="v4.5.*"\n'
        'dependencies={\n\t"Mod A"\n}\n',
        encoding="utf-8",
    )
    (user / "mod" / "ugc_777777777.mod").write_text(
        f'name="Mod C"\npath="{mod_c.as_posix()}"\nremote_file_id="777777777"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    (user / "mod" / "ugc_888888888.mod").write_text(
        f'name="Mod D"\npath="{mod_d.as_posix()}"\nremote_file_id="888888888"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    (user / "mod" / "ugc_444444444.mod").write_text(
        f'name="Mod RP"\npath="{mod_rp.as_posix()}"\nremote_file_id="444444444"\nsupported_version="v4.5.*"\n'
        'replace_path="common/species_classes"\n',
        encoding="utf-8",
    )

    patch_dir = user / "mod" / "codex_patch_demo"
    patch_dir.mkdir(parents=True, exist_ok=True)
    (user / "mod" / "codex_patch_demo.mod").write_text(
        f'name="Codex Patch Demo"\npath="{patch_dir.as_posix()}"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    # Playset order: [Mod A, Mod C, Mod B, Mod D (disabled), Codex Patch Demo]
    client.post("/api/playsets", json={"name": "Reorder Pack", "slug": "reorder-pack"})
    client.put(
        "/api/playsets/reorder-pack",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_777777777.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_999999999.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_888888888.mod", "enabled": False},
                {"type": "mod", "registry_id": "mod/codex_patch_demo.mod", "enabled": True},
            ]
        },
    )
    client.post("/api/playsets/reorder-pack/activate")
    # Wipe auto_edit snapshot from initial PUT so we verify dry_run & pre_reorder_conflict cleanly
    snaps_dir = data / "playsets" / ".snapshots" / "reorder-pack"
    if snaps_dir.exists():
        for f in snaps_dir.glob("*.json"):
            f.unlink()

    # 1. Validation 400 checks
    assert (
        client.post(
            "/api/playsets/no-such-slug/reorder-relative",
            json={"registry_id": "mod/ugc_683230077.mod", "relation": "after", "target_registry_id": "mod/ugc_999999999.mod"},
        ).status_code
        == 404
    )
    for bad_body in (
        {"registry_id": "mod/ugc_683230077.mod", "relation": "after", "target_registry_id": "mod/ugc_683230077.mod"},
        {"registry_id": "vanilla", "relation": "after", "target_registry_id": "mod/ugc_999999999.mod"},
        {"registry_id": "mod/ugc_683230077.mod", "relation": "before", "target_registry_id": "vanilla"},
        {"registry_id": "mod/codex_patch_demo.mod", "relation": "before", "target_registry_id": "mod/ugc_999999999.mod"},
        {"registry_id": "mod/ugc_683230077.mod", "relation": "after", "target_registry_id": "mod/codex_patch_demo.mod"},
        {"registry_id": "mod/ugc_888888888.mod", "relation": "after", "target_registry_id": "mod/ugc_999999999.mod"},
        {"registry_id": "mod/ugc_missing.mod", "relation": "after", "target_registry_id": "mod/ugc_999999999.mod"},
    ):
        assert client.post("/api/playsets/reorder-pack/reorder-relative", json=bad_body).status_code == 400

    # Seed a duplicate-mod playset directly on disk to verify reorder-relative's own duplicate guard
    dup_ps = app.state.codex.store.get_playset("reorder-pack")
    dup_copy = type(dup_ps)(
        slug="dup-on-disk",
        name="Dup On Disk",
        source="manual",
        updated_at="2026-12-19T00:00:00Z",
        items=[
            PlaysetItem(type="mod", registry_id="mod/ugc_683230077.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/ugc_999999999.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/ugc_683230077.mod", enabled=True),
        ],
    )
    app.state.codex.store.save_playset(dup_copy, create_auto_snapshot=False)
    assert (
        client.post(
            "/api/playsets/dup-on-disk/reorder-relative",
            json={"registry_id": "mod/ugc_683230077.mod", "relation": "after", "target_registry_id": "mod/ugc_999999999.mod"},
        ).status_code
        == 400
    )

    # Accept pair_ab.gui conflict and populate cached Script Impact scan
    pair_conflict = next(
        c for c in client.get("/api/conflicts").json()["items"] if c["key"] == "gfx/pair_ab.gui"
    )
    client.post("/api/conflicts/accept", json={"conflict_ids": [pair_conflict["conflict_id"]]})
    assert client.post("/api/validate/script-impact/scan").json()["scanned"] is True

    # 2. dry_run=True preview: computes pair flip, collateral file & object flips, resurfaced accepted,
    # and new_late_dependencies without mutating disk or invalidating Script Impact cache
    dry = client.post(
        "/api/playsets/reorder-pack/reorder-relative",
        json={
            "registry_id": "mod/ugc_683230077.mod",
            "relation": "after",
            "target_registry_id": "mod/ugc_999999999.mod",
            "dry_run": True,
        },
    )
    assert dry.status_code == 200
    dry_body = dry.json()
    assert dry_body["applied"] is False
    assert dry_body["snapshot_id"] is None
    assert dry_body["moved"] == "mod/ugc_683230077.mod"
    assert dry_body["moved_name"] == "Mod A"
    assert dry_body["target"] == "mod/ugc_999999999.mod"
    assert dry_body["target_name"] == "Mod B"
    assert dry_body["pair_conflicts_flipped"] >= 1
    assert dry_body["collateral_file_winner_changes"] == 1
    assert dry_body["collateral_file_samples"] == [
        {"relpath": "gfx/collateral_ac.gui", "before_mod": "Mod C", "after_mod": "Mod A"}
    ]
    assert dry_body["collateral_object_winner_changes"] == 1
    assert dry_body["resurfaced_accepted_conflicts"] == 1
    assert dry_body["new_late_dependencies"] == [
        {
            "mod": "Mod B",
            "registry_id": "mod/ugc_999999999.mod",
            "depends_on": "Mod A",
            "depends_on_registry_id": "mod/ugc_683230077.mod",
        }
    ]
    assert dry_body["invalidates_caches"] is True

    # Disk order, snapshots, and cached Script Impact report remain untouched after dry_run
    assert [i["registry_id"] for i in client.get("/api/playsets/reorder-pack").json()["items"][:3]] == [
        "mod/ugc_683230077.mod",
        "mod/ugc_777777777.mod",
        "mod/ugc_999999999.mod",
    ]
    assert client.get("/api/playsets/reorder-pack/snapshots").json()["snapshots"] == []
    assert client.get("/api/validate/script-impact").json()["scanned"] is True

    # 3. dry_run=False without allow_dependency_violation -> 409 Conflict with preview detail
    blocked = client.post(
        "/api/playsets/reorder-pack/reorder-relative",
        json={
            "registry_id": "mod/ugc_683230077.mod",
            "relation": "after",
            "target_registry_id": "mod/ugc_999999999.mod",
            "dry_run": False,
        },
    )
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["preview"]["new_late_dependencies"] == dry_body["new_late_dependencies"]
    assert client.get("/api/playsets/reorder-pack/snapshots").json()["snapshots"] == []

    # Also verify replace_path_crossings > 0 triggers 409 without allow_dependency_violation
    client.post("/api/playsets", json={"name": "RP Pack", "slug": "rp-pack"})
    client.put(
        "/api/playsets/rp-pack",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_444444444.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_777777777.mod", "enabled": True},
            ]
        },
    )
    rp_blocked = client.post(
        "/api/playsets/rp-pack/reorder-relative",
        json={
            "registry_id": "mod/ugc_683230077.mod",
            "relation": "after",
            "target_registry_id": "mod/ugc_777777777.mod",
            "dry_run": False,
        },
    )
    assert rp_blocked.status_code == 409
    assert rp_blocked.json()["detail"]["preview"]["replace_path_crossings"] >= 1

    # 4. dry_run=False with allow_dependency_violation=True -> applies, cuts pre_reorder_conflict snapshot,
    # invalidates Script Impact cache, and updates active WorldIndex
    applied = client.post(
        "/api/playsets/reorder-pack/reorder-relative",
        json={
            "registry_id": "mod/ugc_683230077.mod",
            "relation": "after",
            "target_registry_id": "mod/ugc_999999999.mod",
            "dry_run": False,
            "allow_dependency_violation": True,
        },
    )
    assert applied.status_code == 200
    app_body = applied.json()
    assert app_body["applied"] is True
    assert app_body["snapshot_id"]

    assert [i["registry_id"] for i in client.get("/api/playsets/reorder-pack").json()["items"][:3]] == [
        "mod/ugc_777777777.mod",
        "mod/ugc_999999999.mod",
        "mod/ugc_683230077.mod",
    ]
    snaps = client.get("/api/playsets/reorder-pack/snapshots").json()["snapshots"]
    assert len(snaps) == 1
    assert snaps[0]["snapshot_id"] == app_body["snapshot_id"]
    assert snaps[0]["reason"] == "pre_reorder_conflict"
    assert snaps[0]["label"] == "Before moving Mod A after Mod B"
    assert client.get("/api/validate/script-impact").json()["scanned"] is False


def test_reorder_relative_catches_third_mod_intermediary_dependency_violation(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    mod_a = tmp_path / "ws" / "683230077"
    mod_b = tmp_path / "ws" / "999999999"
    mod_c = tmp_path / "ws" / "777777777"
    (mod_c / "common" / "buildings").mkdir(parents=True, exist_ok=True)
    (mod_a / "gfx").mkdir(parents=True, exist_ok=True)
    (mod_b / "gfx").mkdir(parents=True, exist_ok=True)
    (mod_a / "gfx" / "ab.gui").write_text("guiTypes = { a = 1 }\n", encoding="utf-8")
    (mod_b / "gfx" / "ab.gui").write_text("guiTypes = { b = 2 }\n", encoding="utf-8")

    (user / "mod" / "ugc_683230077.mod").write_text(
        f'name="Mod A"\npath="{mod_a.as_posix()}"\nremote_file_id="683230077"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    (user / "mod" / "ugc_999999999.mod").write_text(
        f'name="Mod B"\npath="{mod_b.as_posix()}"\nremote_file_id="999999999"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    # Neither Mod A nor Mod B depends on anything, but intermediary Mod C depends on Mod A!
    (user / "mod" / "ugc_777777777.mod").write_text(
        f'name="Mod C"\npath="{mod_c.as_posix()}"\nremote_file_id="777777777"\nsupported_version="v4.5.*"\n'
        'dependencies={\n\t"Mod A"\n}\n',
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    client.post("/api/playsets", json={"name": "Intermediary Dep", "slug": "intermediary-dep"})
    client.put(
        "/api/playsets/intermediary-dep",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_777777777.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_999999999.mod", "enabled": True},
            ]
        },
    )
    client.post("/api/playsets/intermediary-dep/activate")

    # Moving Mod A after Mod B ([Mod C, Mod B, Mod A]) breaks Mod C -> Mod A!
    blocked = client.post(
        "/api/playsets/intermediary-dep/reorder-relative",
        json={
            "registry_id": "mod/ugc_683230077.mod",
            "relation": "after",
            "target_registry_id": "mod/ugc_999999999.mod",
        },
    )
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["preview"]["new_late_dependencies"] == [
        {
            "mod": "Mod C",
            "registry_id": "mod/ugc_777777777.mod",
            "depends_on": "Mod A",
            "depends_on_registry_id": "mod/ugc_683230077.mod",
        }
    ]

    # Alternative direction: moving Mod B before Mod A ([Mod B, Mod A, Mod C]) keeps Mod A before Mod C!
    clean = client.post(
        "/api/playsets/intermediary-dep/reorder-relative",
        json={
            "registry_id": "mod/ugc_999999999.mod",
            "relation": "before",
            "target_registry_id": "mod/ugc_683230077.mod",
        },
    )
    assert clean.status_code == 200
    assert clean.json()["applied"] is True
    assert clean.json()["new_late_dependencies"] == []


def test_validate_ignore_unignore_endpoints(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    mod1_root = tmp_path / "ws" / "683230077"
    # Give Mod 1 a missing technology reference for Script Impact AND two files for error.log Baseline tests
    (mod1_root / "common" / "buildings" / "zz_b.txt").write_text(
        'b_1 = { cost = 200 prerequisites = { "tech_nonexistent_1" } }\n',
        encoding="utf-8",
    )
    (mod1_root / "common" / "buildings" / "zz_b_extra.txt").write_text(
        "b_extra = { cost = 100 }\n",
        encoding="utf-8",
    )
    (user / "logs").mkdir(parents=True, exist_ok=True)
    error_log = user / "logs" / "error.log"
    error_log.write_text(
        '[12:00:00][effect_impl.cpp:42]: Error in file: "common/buildings/zz_b.txt" line: 1\n',
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    # Empty finding_ids rejected with 400
    assert client.post("/api/validate/ignore", json={"source": "baseline", "finding_ids": []}).status_code == 400
    assert client.post("/api/validate/unignore", json={"source": "baseline", "finding_ids": []}).status_code == 400

    # Unknown baseline finding_id rejected with 404
    assert (
        client.post("/api/validate/ignore", json={"source": "baseline", "finding_ids": ["unknown_fid"]}).status_code
        == 404
    )

    # 1. Baseline ignore / include_ignored / evidence_hash invalidation / unignore
    b0 = client.get("/api/validate/baseline").json()
    assert b0["ignored_count"] == 0
    log_finding = next(f for f in b0["findings"] if f["code"] == "engine_log_errors")
    assert log_finding["ignored"] is False
    fid_log = log_finding["finding_id"]

    ig_res = client.post("/api/validate/ignore", json={"source": "baseline", "finding_ids": [fid_log]})
    assert ig_res.status_code == 200
    assert ig_res.json()["changed"] == 1
    assert ig_res.json()["ignored_count"] == 1

    b1 = client.get("/api/validate/baseline").json()
    assert b1["ignored_count"] == 1
    assert all(f["finding_id"] != fid_log for f in b1["findings"])
    assert "engine_log_errors" not in b1["counts_by_code"]

    b1_all = client.get("/api/validate/baseline", params={"include_ignored": True}).json()
    assert b1_all["ignored_count"] == 1
    ig_item = next(f for f in b1_all["findings"] if f["finding_id"] == fid_log)
    assert ig_item["ignored"] is True
    assert ig_item["ignored_at"].endswith("Z")

    # Repeated error.log line on the SAME path keeps engine_log_errors ignored.
    error_log.write_text(
        '[12:00:00][effect_impl.cpp:42]: Error in file: "common/buildings/zz_b.txt" line: 1\n'
        '[12:00:01][effect_impl.cpp:43]: Second error in file: "common/buildings/zz_b.txt" line: 1\n',
        encoding="utf-8",
    )
    b_same_path = client.get("/api/validate/baseline").json()
    assert b_same_path["ignored_count"] == 1
    assert all(f["finding_id"] != fid_log for f in b_same_path["findings"])

    # A NEW affected path in error.log changes evidence_hash -> finding automatically re-surfaces!
    error_log.write_text(
        '[12:00:00][effect_impl.cpp:42]: Error in file: "common/buildings/zz_b.txt" line: 1\n'
        '[12:00:02][effect_impl.cpp:44]: New file error in file: "common/buildings/zz_b_extra.txt" line: 1\n',
        encoding="utf-8",
    )
    b_resurfaced = client.get("/api/validate/baseline").json()
    assert b_resurfaced["ignored_count"] == 0
    assert any(f["finding_id"] == fid_log and f["ignored"] is False for f in b_resurfaced["findings"])

    # Re-ignore updated evidence, then unignore
    assert client.post("/api/validate/ignore", json={"source": "baseline", "finding_ids": [fid_log]}).status_code == 200
    assert client.get("/api/validate/baseline").json()["ignored_count"] == 1
    unig_b = client.post("/api/validate/unignore", json={"source": "baseline", "finding_ids": [fid_log]})
    assert unig_b.status_code == 200
    assert unig_b.json()["changed"] == 1
    assert unig_b.json()["ignored_count"] == 0
    assert any(f["finding_id"] == fid_log for f in client.get("/api/validate/baseline").json()["findings"])

    # 2. Script Impact: 409 before scan, overlay on scan & cached GET, 404 on unknown fid, ignore & unignore
    si_unscanned = client.get("/api/validate/script-impact").json()
    assert si_unscanned["scanned"] is False
    assert si_unscanned["ignored_count"] == 0
    assert (
        client.post("/api/validate/ignore", json={"source": "script_impact", "finding_ids": ["any"]}).status_code
        == 409
    )

    si_scanned = client.post("/api/validate/script-impact/scan").json()
    assert si_scanned["scanned"] is True
    assert si_scanned["ignored_count"] == 0
    assert si_scanned["total_findings"] == 1
    si_fid = si_scanned["findings"][0]["finding_id"]

    assert (
        client.post("/api/validate/ignore", json={"source": "script_impact", "finding_ids": ["missing_si_fid"]}).status_code
        == 404
    )

    ig_si = client.post("/api/validate/ignore", json={"source": "script_impact", "finding_ids": [si_fid]})
    assert ig_si.status_code == 200
    assert ig_si.json()["changed"] == 1
    assert ig_si.json()["ignored_count"] == 1

    si_hidden = client.get("/api/validate/script-impact").json()
    assert si_hidden["ignored_count"] == 1
    assert si_hidden["total_findings"] == 0
    assert si_hidden["summary"]["total"] == 0
    assert si_hidden["findings"] == []

    si_shown = client.get("/api/validate/script-impact", params={"include_ignored": True}).json()
    assert si_shown["ignored_count"] == 1
    assert si_shown["total_findings"] == 0
    assert len(si_shown["findings"]) == 1
    assert si_shown["findings"][0]["ignored"] is True

    unig_si = client.post("/api/validate/unignore", json={"source": "script_impact", "finding_ids": [si_fid]})
    assert unig_si.status_code == 200
    assert unig_si.json()["changed"] == 1
    assert unig_si.json()["ignored_count"] == 0
    assert client.get("/api/validate/script-impact").json()["total_findings"] == 1











def _two_mod_reorder_app(tmp_path: Path):
    """Two enabled mods sharing one file, in an active playset 'flip-pack' plus inactive 'other-pack'."""
    game, user, data = _setup_fixture_env(tmp_path)
    mods = {}
    for wid, name in (("100000001", "Flip A"), ("100000002", "Flip B")):
        root = tmp_path / "ws" / wid
        (root / "gfx").mkdir(parents=True, exist_ok=True)
        (root / "gfx" / "shared.gui").write_text(f"guiTypes = {{ x = {wid} }}\n", encoding="utf-8")
        (user / "mod" / f"ugc_{wid}.mod").write_text(
            f'name="{name}"\npath="{root.as_posix()}"\nremote_file_id="{wid}"\nsupported_version="v4.5.*"\n',
            encoding="utf-8",
        )
        mods[name] = f"mod/ugc_{wid}.mod"
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    items = [{"type": "mod", "registry_id": mods[n], "enabled": True} for n in ("Flip A", "Flip B")]
    for slug in ("flip-pack", "other-pack"):
        client.post("/api/playsets", json={"name": slug, "slug": slug})
        client.put(f"/api/playsets/{slug}", json={"items": items})
    client.post("/api/playsets/flip-pack/activate")
    body = {"registry_id": mods["Flip A"], "relation": "after", "target_registry_id": mods["Flip B"]}
    return app, client, body, data


def test_reorder_preview_does_not_mutate_shared_state_or_hold_the_lock(tmp_path: Path, monkeypatch):
    import threading

    from stellaris_codex.api.routers import playsets as playsets_router

    app, client, body, _data = _two_mod_reorder_app(tmp_path)
    state = app.state.codex

    # Start from empty shared caches so any write-back by the preview would be visible.
    state.mod_manifests.clear()
    vanilla_before = state.vanilla_manifest

    lock_free_during_resolve: list[bool] = []
    real_resolve = playsets_router.resolve_world_index

    def spy_resolve(*args, **kwargs):
        result: list[bool] = []

        def probe() -> None:
            got = state._lock.acquire(blocking=False)
            if got:
                state._lock.release()
            result.append(got)

        t = threading.Thread(target=probe)
        t.start()
        t.join()
        lock_free_during_resolve.extend(result)
        return real_resolve(*args, **kwargs)

    monkeypatch.setattr(playsets_router, "resolve_world_index", spy_resolve)

    # Inactive playset: both the base and the simulated order are resolved by the preview.
    res = client.post("/api/playsets/other-pack/reorder-relative", json={**body, "dry_run": True})
    assert res.status_code == 200
    assert res.json()["pair_conflicts_flipped"] == 1
    assert lock_free_during_resolve and all(lock_free_during_resolve)
    assert state.mod_manifests == {}
    assert state.vanilla_manifest is vanilla_before


def test_reorder_apply_refuses_when_playset_changed_during_check(tmp_path: Path, monkeypatch):
    from stellaris_codex.api.routers import playsets as playsets_router

    app, client, body, _data = _two_mod_reorder_app(tmp_path)
    state = app.state.codex
    real_resolve = playsets_router.resolve_world_index
    changed = {"done": False}

    def resolve_and_edit(*args, **kwargs):
        # Simulate another request editing the playset while the reorder is being checked.
        if not changed["done"]:
            changed["done"] = True
            ps = state.store.get_playset("other-pack")
            ps.items[0].enabled = False
            state.store.save_playset(ps)
        return real_resolve(*args, **kwargs)

    monkeypatch.setattr(playsets_router, "resolve_world_index", resolve_and_edit)
    res = client.post("/api/playsets/other-pack/reorder-relative", json={**body, "dry_run": False})
    assert res.status_code == 409
    assert "Preview it again" in res.json()["detail"]
    saved = client.get("/api/playsets/other-pack").json()
    assert saved["items"][0]["registry_id"] == body["registry_id"]  # order untouched
    assert saved["items"][0]["enabled"] is False  # the concurrent edit survives


def test_delete_playset_keeps_playset_when_triage_sidecar_cannot_be_removed(tmp_path: Path, monkeypatch):
    app, client, _body, data = _two_mod_reorder_app(tmp_path)
    state = app.state.codex

    def fail_delete(slug: str) -> None:
        raise OSError("disk says no")

    monkeypatch.setattr(state.triage_store, "delete_triage", fail_delete)
    res = client.delete("/api/playsets/flip-pack")
    assert res.status_code == 500
    assert "was not deleted" in res.json()["detail"]
    assert (data / "playsets" / "flip-pack.json").is_file()
    assert client.get("/api/status").json()["active_playset_slug"] == "flip-pack"

    assert client.delete("/api/playsets/no-such-pack").status_code == 404


def test_create_playset_with_custom_items_triage_copy_and_activate(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    mod_a = "mod/ugc_683230077.mod"
    mod_b = "mod/ugc_999999999.mod"

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    assert client.post("/api/playsets", json={"name": "Base Pack", "slug": "base-pack"}).status_code == 200
    assert (
        client.put(
            "/api/playsets/base-pack",
            json={"items": [{"type": "mod", "registry_id": mod_a, "enabled": True}]},
        ).status_code
        == 200
    )

    app.state.codex.triage_store.accept_conflicts("base-pack", {"fp_base_12345678": {"conflict_id": "c-1"}})
    app.state.codex.triage_store.ignore_findings(
        "base-pack",
        {"baseline:demo_fid": {"evidence_hash": "eh-1"}},
    )

    res = client.post(
        "/api/playsets",
        json={
            "name": "Merged Pack",
            "clone_from": "base-pack",
            "items": [
                {"type": "separator", "title": "Core"},
                {"type": "mod", "registry_id": mod_a, "enabled": True},
                {"type": "mod", "registry_id": mod_b, "enabled": True},
            ],
            "activate": True,
        },
    )
    assert res.status_code == 200
    resp = res.json()
    assert resp["slug"] == "merged-pack"
    assert resp["activated"] is True
    assert resp["source"] == "merge:base-pack"
    assert "triage_warning" not in resp
    assert resp["items"][0]["id"].startswith("sep-")
    assert [i["registry_id"] for i in resp["items"] if i["type"] == "mod"] == [mod_a, mod_b]
    assert app.state.codex.active_slug == "merged-pack"
    assert [layer.registry_id for layer in app.state.codex.world_index.layers if layer.layer_index > 0] == [
        mod_a,
        mod_b,
    ]
    assert app.state.codex.store.list_snapshots("merged-pack") == []

    inherited_triage = app.state.codex.triage_store.get_triage("merged-pack")
    assert "fp_base_12345678" in inherited_triage["accepted_conflicts"]
    assert "baseline:demo_fid" in inherited_triage["ignored_findings"]


def test_playset_item_validation_rejects_malformed_types_and_duplicates_without_writing_files(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    mod_a = "mod/ugc_683230077.mod"

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    assert client.post("/api/playsets", json={"name": "Existing Pack", "slug": "existing-pack"}).status_code == 200
    assert (
        client.put(
            "/api/playsets/existing-pack",
            json={"items": [{"type": "mod", "registry_id": mod_a, "enabled": True}]},
        ).status_code
        == 200
    )
    app.state.codex.triage_store.accept_conflicts("existing-pack", {"fp_exist_123456": {"conflict_id": "c-1"}})
    existing_json_path = app.state.codex.playsets_dir / "existing-pack.json"
    existing_before = existing_json_path.read_text(encoding="utf-8")

    bad_post_items_payloads = [
        ["not-a-dict"],
        [{"type": "mod", "registry_id": mod_a}, {"type": "mod", "registry_id": mod_a}],
        [{"type": "mod", "registry_id": mod_a}, {"type": "mod", "registry_id": f"  {mod_a}  "}],
        [{"type": "mod", "registry_id": "   "}],
        [{"type": "mod", "registry_id": ["list"]}],
        [{"type": "folder", "title": "Core"}],
        [{"type": 123, "registry_id": mod_a}],
        [{"type": "mod", "registry_id": mod_a, "enabled": "yes"}],
        [{"type": "mod", "registry_id": mod_a, "enabled": 1}],
        [{"type": "mod", "registry_id": mod_a, "note": 99}],
        [{"type": "separator", "title": {"bad": 1}}],
        [{"type": "separator", "title": "Core", "color": 42}],
        [{"type": "separator", "id": 42, "title": "Core"}],
        [{"type": "separator", "title": "Core", "collapsed": "no"}],
        [],
        [{"type": "separator", "title": "Only Sep"}],
    ]

    for bad_items in bad_post_items_payloads:
        r = client.post(
            "/api/playsets",
            json={
                "name": "Bad Pack",
                "slug": "bad-pack",
                "clone_from": "existing-pack",
                "items": bad_items,
                "activate": True,
            },
        )
        assert r.status_code == 400, f"Expected 400 for {bad_items!r}, got {r.status_code}: {r.text}"
        assert (app.state.codex.playsets_dir / "bad-pack.json").exists() is False
        assert (app.state.codex.playsets_dir / ".triage" / "bad-pack.json").exists() is False

    # activate=True without items (or cloning an empty playset) must also reject 0-mod activation
    assert client.post("/api/playsets", json={"name": "Empty Src", "slug": "empty-src"}).status_code == 200
    for empty_activate_payload in (
        {"name": "Bad Empty", "slug": "bad-empty", "activate": True},
        {"name": "Bad Clone Empty", "slug": "bad-clone-empty", "clone_from": "empty-src", "activate": True},
    ):
        r_empty = client.post("/api/playsets", json=empty_activate_payload)
        assert r_empty.status_code == 400
        assert (app.state.codex.playsets_dir / f"{empty_activate_payload['slug']}.json").exists() is False

    for bad_put_items in (
        [{"type": "mod", "registry_id": ["list"]}],
        [{"type": "unknown", "registry_id": mod_a}],
        ["bad"],
    ):
        r_put = client.put("/api/playsets/existing-pack", json={"items": bad_put_items})
        assert r_put.status_code == 400, f"Expected 400 for PUT {bad_put_items!r}, got {r_put.status_code}"
        assert existing_json_path.read_text(encoding="utf-8") == existing_before

    sep_res = client.post(
        "/api/playsets",
        json={
            "name": "Sep Pack",
            "slug": "sep-pack",
            "items": [
                {"type": "separator", "id": "  dup  "},
                {"type": "separator", "id": "dup"},
                {"type": "separator", "id": ""},
            ],
            "activate": False,
        },
    )
    assert sep_res.status_code == 200
    sep_body = sep_res.json()
    assert sep_body["activated"] is False
    sep_ids = [item["id"] for item in sep_body["items"]]
    assert len(sep_ids) == 3
    assert all(isinstance(sid, str) and bool(sid.strip()) and sid == sid.strip() for sid in sep_ids)
    assert len(set(sep_ids)) == 3
    assert sep_ids[0] == "dup"
    assert sep_ids[1].startswith("sep-")
    assert sep_ids[2].startswith("sep-")

    import pytest
    from stellaris_codex.playsets.store import parse_and_validate_playset_items

    for non_seq in ("not-a-list", b"bytes", 123):
        with pytest.raises(ValueError):
            parse_and_validate_playset_items(non_seq)  # type: ignore[arg-type]

    defaulted = parse_and_validate_playset_items([{"registry_id": f"  {mod_a}  "}])
    assert len(defaulted) == 1
    assert defaulted[0].type == "mod"
    assert defaulted[0].registry_id == mod_a
    assert defaulted[0].enabled is True
    assert defaulted[0].note == ""


def test_create_playset_copy_triage_oserror_activates_with_warning(tmp_path: Path, monkeypatch):
    game, user, data = _setup_fixture_env(tmp_path)
    mod_a = "mod/ugc_683230077.mod"
    mod_b = "mod/ugc_999999999.mod"

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    assert client.post("/api/playsets", json={"name": "Src Pack", "slug": "src-pack"}).status_code == 200
    assert (
        client.put(
            "/api/playsets/src-pack",
            json={"items": [{"type": "mod", "registry_id": mod_a, "enabled": True}]},
        ).status_code
        == 200
    )

    def fail_copy_triage(src_slug: str, dst_slug: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(app.state.codex.triage_store, "copy_triage", fail_copy_triage)

    res = client.post(
        "/api/playsets",
        json={
            "name": "Warn Pack",
            "clone_from": "src-pack",
            "items": [{"type": "mod", "registry_id": mod_b, "enabled": True}],
            "activate": True,
        },
    )
    assert res.status_code == 200
    resp = res.json()
    assert resp["activated"] is True
    assert "disk full" in resp["triage_warning"]
    assert app.state.codex.active_slug == resp["slug"]


def test_status_never_reports_ready_with_the_previous_index(tmp_path: Path, monkeypatch):
    """A reindex that finishes while /api/status is being built must not give 'ready' plus the old index."""
    from stellaris_codex.api import state as state_mod
    from stellaris_codex.index.resolver import WorldIndex

    app, client, _body, _data = _two_mod_reorder_app(tmp_path)
    state = app.state.codex
    finished_index = state.world_index
    assert len(finished_index.layers) - 1 == 2

    # A background reindex is running and the previous index is still the empty startup one.
    with state._progress_lock:
        state.progress.state = "indexing"
        state.progress.phase = "resolving"
    state.world_index = WorldIndex(layers=[], active_files={}, conflicts=[])

    real_unapplied = state_mod.has_unapplied_changes

    def reindex_finishes_now(*args, **kwargs):
        # Same order as reindex(): swap in the new index, then mark it ready.
        state.world_index = finished_index
        with state._progress_lock:
            state.progress.state = "ready"
            state.progress.phase = "ready"
        return real_unapplied(*args, **kwargs)

    monkeypatch.setattr(state_mod, "has_unapplied_changes", reindex_finishes_now)
    status = client.get("/api/status").json()

    assert status["indexing"]["state"] == "indexing"
    assert status["active_mods"] == 0
    # The next poll sees the finished index together with "ready".
    monkeypatch.setattr(state_mod, "has_unapplied_changes", real_unapplied)
    status = client.get("/api/status").json()
    assert status["indexing"]["state"] == "ready"
    assert status["active_mods"] == 2


def test_create_playset_rolls_back_file_triage_and_active_slug_if_resolve_active_raises(
    tmp_path: Path, monkeypatch
):
    """If resolve_active() raises after save_playset, no orphaned playset or triage file remains on retry."""
    import pytest

    game, user, data = _setup_fixture_env(tmp_path)
    mod_a = "mod/ugc_683230077.mod"
    mod_b = "mod/ugc_999999999.mod"

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    state = app.state.codex
    client = TestClient(
        app,
        base_url="http://127.0.0.1:8765",
        headers={"X-Codex-Request": "1"},
        raise_server_exceptions=False,
    )

    assert client.post("/api/playsets", json={"name": "Base", "slug": "base"}).status_code == 200
    assert (
        client.put(
            "/api/playsets/base",
            json={"items": [{"type": "mod", "registry_id": mod_a, "enabled": True}]},
        ).status_code
        == 200
    )
    assert client.post("/api/playsets/base/activate").status_code == 200
    state.triage_store.accept_conflicts("base", {"fp_base_rollback": {"conflict_id": "c-1"}})
    assert state.active_slug == "base"

    def boom() -> None:
        raise RuntimeError("simulated index explosion")

    monkeypatch.setattr(state, "resolve_active", boom)

    for _ in range(2):
        r = client.post(
            "/api/playsets",
            json={
                "name": "Merged",
                "clone_from": "base",
                "items": [{"type": "mod", "registry_id": mod_b, "enabled": True}],
                "activate": True,
            },
        )
        assert r.status_code == 500

    assert state.active_slug == "base"
    assert not (state.playsets_dir / "merged.json").exists()
    assert not (state.playsets_dir / "merged-2.json").exists()
    assert not (state.playsets_dir / ".triage" / "merged.json").exists()
    assert not (state.playsets_dir / ".triage" / "merged-2.json").exists()
    with pytest.raises(FileNotFoundError):
        state.store.get_playset("merged")


def test_validate_ignore_and_unignore_exclude_stale_sidecar_records_from_ignored_count(
    tmp_path: Path,
):
    game, user, data = _setup_fixture_env(tmp_path)
    mod1_root = tmp_path / "ws" / "683230077"
    (mod1_root / "common" / "buildings" / "zz_b.txt").write_text(
        'b_1 = { cost = 200 prerequisites = { "tech_nonexistent_1" } }\n',
        encoding="utf-8",
    )
    (user / "logs").mkdir(parents=True, exist_ok=True)
    (user / "logs" / "error.log").write_text(
        '[12:00:00][effect_impl.cpp:42]: Error in file: "common/buildings/zz_b.txt" line: 1\n',
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    state = app.state.codex
    slug = state.active_slug
    assert slug is not None

    # Seed stale sidecar ignore entries whose evidence_hash/finding_id no longer match any active finding
    state.triage_store.ignore_findings(
        slug,
        {
            "baseline:deadbeef00000001": {
                "source": "baseline",
                "finding_id": "deadbeef00000001",
                "evidence_hash": "outdated_hash_1",
                "code": "engine_log_errors",
                "title": "Stale baseline entry",
            }
        },
        source="baseline",
    )
    state.triage_store.ignore_findings(
        slug,
        {
            "script_impact:deadbeef00000002": {
                "source": "script_impact",
                "finding_id": "deadbeef00000002",
                "evidence_hash": "outdated_hash_2",
                "code": "missing_reference",
                "title": "Stale script impact entry",
            }
        },
        source="script_impact",
    )

    # Baseline GET ignores the stale sidecar entry -> ignored_count == 0
    b0 = client.get("/api/validate/baseline").json()
    assert b0["ignored_count"] == 0
    fid_log = next(f["finding_id"] for f in b0["findings"] if f["code"] == "engine_log_errors")

    # POST /api/validate/ignore and /unignore must return the live overlay ignored_count (1 then 0), not raw sidecar total (2 then 1)
    ig_b = client.post("/api/validate/ignore", json={"source": "baseline", "finding_ids": [fid_log]})
    assert ig_b.status_code == 200
    assert ig_b.json()["ignored_count"] == 1
    assert client.get("/api/validate/baseline").json()["ignored_count"] == 1

    unig_b = client.post(
        "/api/validate/unignore", json={"source": "baseline", "finding_ids": [fid_log]}
    )
    assert unig_b.status_code == 200
    assert unig_b.json()["ignored_count"] == 0
    assert client.get("/api/validate/baseline").json()["ignored_count"] == 0

    # Same contract for Script Impact
    si0 = client.post("/api/validate/script-impact/scan").json()
    assert si0["ignored_count"] == 0
    si_fid = si0["findings"][0]["finding_id"]

    ig_si = client.post(
        "/api/validate/ignore", json={"source": "script_impact", "finding_ids": [si_fid]}
    )
    assert ig_si.status_code == 200
    assert ig_si.json()["ignored_count"] == 1
    assert client.get("/api/validate/script-impact").json()["ignored_count"] == 1

    unig_si = client.post(
        "/api/validate/unignore", json={"source": "script_impact", "finding_ids": [si_fid]}
    )
    assert unig_si.status_code == 200
    assert unig_si.json()["ignored_count"] == 0
    assert client.get("/api/validate/script-impact").json()["ignored_count"] == 0


def test_open_steam_workshop_validates_id_and_launches_os_handler(tmp_path: Path, monkeypatch):
    import stellaris_codex.api.routers.system as system_router

    game, user, data = _setup_fixture_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    opened_uris: list[str] = []
    monkeypatch.setattr(system_router, "_open_steam_uri", lambda uri: opened_uris.append(uri), raising=False)

    # CSRF check: missing X-Codex-Request is rejected
    raw_client = TestClient(app, base_url="http://127.0.0.1:8765")
    assert raw_client.post("/api/steam/open-workshop", json={"workshop_id": "1121692237"}).status_code == 403
    assert opened_uris == []

    # Invalid Workshop IDs (including non-ASCII Unicode digits) are rejected with HTTP 400
    for bad_id in (
        "",
        "   ",
        "0",
        "-42",
        "abc",
        "1\u0663",
        "12345/../evil",
        "steam://rungameid/281990",
    ):
        res = client.post("/api/steam/open-workshop", json={"workshop_id": bad_id})
        assert res.status_code == 400, f"Expected 400 for {bad_id!r}, got {res.status_code}"
    assert opened_uris == []

    # Valid Workshop ID (including surrounding whitespace) opens canonical Steam CommunityFilePage URI
    ok = client.post("/api/steam/open-workshop", json={"workshop_id": " 1121692237 "})
    assert ok.status_code == 200
    assert ok.json() == {
        "status": "opened",
        "workshop_id": "1121692237",
        "uri": "steam://url/CommunityFilePage/1121692237",
    }
    assert opened_uris == ["steam://url/CommunityFilePage/1121692237"]

    # Works even while Codex is actively indexing or in an indexing-error state (exempt from _readiness_gate)
    monkeypatch.setattr(app.state.codex, "is_indexing", lambda: True)
    while_indexing = client.post("/api/steam/open-workshop", json={"workshop_id": "1121692237"})
    assert while_indexing.status_code == 200
    assert len(opened_uris) == 2

    monkeypatch.setattr(app.state.codex, "is_indexing", lambda: False)
    monkeypatch.setattr(
        app.state.codex,
        "indexing_payload",
        lambda: {
            "state": "error",
            "phase": "error",
            "completed_layers": 0,
            "total_layers": 0,
            "current_layer_name": "",
            "elapsed_ms": 0,
            "error": "boom",
        },
    )
    monkeypatch.setattr(app.state.codex, "has_ready_index", lambda: False)
    while_errored = client.post("/api/steam/open-workshop", json={"workshop_id": "1121692237"})
    assert while_errored.status_code == 200
    assert len(opened_uris) == 3

    # On Linux, missing xdg-open raises OSError -> HTTP 500 instead of falling back to webbrowser.open
    import subprocess as sp
    import webbrowser as wb

    monkeypatch.undo()
    app2 = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client2 = TestClient(app2, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    browser_calls: list[str] = []
    monkeypatch.setattr(system_router.sys, "platform", "linux")
    monkeypatch.setattr(wb, "open", lambda u: browser_calls.append(u))

    def missing_xdg_open(*_a, **_kw):
        raise FileNotFoundError("xdg-open not installed")

    monkeypatch.setattr(sp, "Popen", missing_xdg_open)
    err = client2.post("/api/steam/open-workshop", json={"workshop_id": "1121692237"})
    assert err.status_code == 500
    assert "1121692237" in err.json()["detail"]
    assert browser_calls == []


@pytest.mark.parametrize("step", ["redeploy", "reindex", "full"])
def test_redeploy_refreshes_the_index(tmp_path: Path, step: str) -> None:
    game, user, data = _setup_catalog_fixture(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    client.post("/api/playsets", json={"name": "Room", "slug": "room"})
    client.post("/api/playsets/room/activate")
    client.post("/api/patches", json={"name": "Test", "slug": "test"})
    sent = client.post(
        "/api/catalog/send-to-patch",
        json={"slug": "test", "category": "common/technology", "object_id": "tech_lasers_2", "source_layer": 0},
    )
    assert sent.status_code == 200, sent.text
    entry = sent.json()["entry"]
    url = f"/api/patches/test/entries/{entry['entry_id']}"

    assert client.put(url, json={"content": "tier = 3\n"}).status_code == 200
    assert client.post("/api/patches/test/deploy").status_code == 200
    fixed = entry["content"].replace("2000", "2500")
    assert client.put(url, json={"content": fixed}).status_code == 200
    assert client.post("/api/patches/test/deploy").status_code == 200
    if step != "redeploy":
        assert client.post("/api/reindex", params={"full": step == "full"}).status_code == 200

    params = {"category": "common/technology", "object_id": "tech_lasers_2"}
    detail = client.get("/api/catalog/entity", params=params).json()
    assert "2500" in detail["raw_block"]


def test_reindex_picks_up_external_mod_file_change(tmp_path: Path) -> None:
    game, user, data = _setup_catalog_fixture(tmp_path)
    mod_dir = user / "mod" / "laser_mod"
    mod_file = mod_dir / "common" / "technology" / "zz_lasers.txt"
    mod_file.parent.mkdir(parents=True)
    mod_file.write_text("# empty initially\n", encoding="utf-8")
    (user / "mod" / "laser_mod.mod").write_text(
        f'name="Laser Mod"\npath="{mod_dir.as_posix()}"\nsupported_version="4.5.*"\n',
        encoding="utf-8",
    )
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    client.post(
        "/api/playsets",
        json={
            "name": "Room",
            "slug": "room",
            "items": [{"type": "mod", "registry_id": "mod/laser_mod.mod", "enabled": True}],
        },
    )
    client.post("/api/playsets/room/activate")

    params = {"category": "common/technology", "object_id": "tech_lasers_2"}
    before = client.get("/api/catalog/entity", params=params).json()
    assert before["winner_mod"] == "Vanilla"

    # Simulate an external mod update on disk while Codex is running
    mod_file.write_text(
        'tech_lasers_2 = {\n\tarea = physics\n\ttier = 2\n\tcost = 45000\n\tprerequisites = { "tech_lasers_1" }\n}\n',
        encoding="utf-8",
    )
    assert client.post("/api/reindex", params={"full": False}).status_code == 200

    after = client.get("/api/catalog/entity", params=params).json()
    assert after["winner_mod"] == "Laser Mod"
    assert "45000" in after["raw_block"]


def test_undeploy_and_delete_invalidate_patch_manifest(tmp_path: Path) -> None:
    game, user, data = _setup_catalog_fixture(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    client.post("/api/playsets", json={"name": "Room", "slug": "room"})
    client.post("/api/playsets/room/activate")
    client.post("/api/patches", json={"name": "Test", "slug": "test"})
    sent = client.post(
        "/api/catalog/send-to-patch",
        json={"slug": "test", "category": "common/technology", "object_id": "tech_lasers_2", "source_layer": 0},
    )
    assert sent.status_code == 200, sent.text
    entry = sent.json()["entry"]
    url = f"/api/patches/test/entries/{entry['entry_id']}"
    reg_id = "mod/codex_patch_test.mod"
    params = {"category": "common/technology", "object_id": "tech_lasers_2"}

    assert client.put(url, json={"content": entry["content"].replace("2000", "2500")}).status_code == 200
    assert client.post("/api/patches/test/deploy").status_code == 200
    assert reg_id in app.state.codex.mod_manifests
    assert "2500" in client.get("/api/catalog/entity", params=params).json()["raw_block"]

    # Undeploy removes the cached patch manifest and restores Vanilla as winner
    assert client.post("/api/patches/test/undeploy").status_code == 200
    assert reg_id not in app.state.codex.mod_manifests
    assert client.get("/api/catalog/entity", params=params).json()["winner_mod"] == "Vanilla"

    # Redeploy, then delete with undeploy=True -> manifest is invalidated
    assert client.post("/api/patches/test/deploy").status_code == 200
    assert reg_id in app.state.codex.mod_manifests
    assert client.delete("/api/patches/test", params={"undeploy": True}).status_code == 200
    assert reg_id not in app.state.codex.mod_manifests
    assert client.get("/api/catalog/entity", params=params).json()["winner_mod"] == "Vanilla"

    # Recreating with the same slug and deploying picks up the new content
    assert client.post("/api/patches", json={"name": "Test", "slug": "test"}).status_code == 200
    sent2 = client.post(
        "/api/catalog/send-to-patch",
        json={"slug": "test", "category": "common/technology", "object_id": "tech_lasers_2", "source_layer": 0},
    )
    assert sent2.status_code == 200, sent2.text
    entry2 = sent2.json()["entry"]
    url2 = f"/api/patches/test/entries/{entry2['entry_id']}"
    assert client.put(url2, json={"content": entry2["content"].replace("2000", "3500")}).status_code == 200
    assert client.post("/api/patches/test/deploy").status_code == 200
    assert "3500" in client.get("/api/catalog/entity", params=params).json()["raw_block"]


def test_validate_script_docs_scan_cache_live_stale_and_invalidation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    from stellaris_codex.api.routers import validate as validate_router

    game, user, data = _setup_catalog_fixture(tmp_path)
    mod_dir = user / "mod" / "broken_script_mod"
    (mod_dir / "events").mkdir(parents=True)
    (mod_dir / "events" / "broken.txt").write_text(
        "country_event = {\n\tid = brk.1\n\timmediate = {\n\t\tnonexistent_effect = { a = { b = 1 } }\n\t}\n}\n",
        encoding="utf-8",
    )
    (user / "mod" / "broken_script_mod.mod").write_text(
        f'name="Broken Script Mod"\npath="{mod_dir.as_posix()}"\nsupported_version="4.5.*"\n',
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    client.post(
        "/api/playsets",
        json={
            "name": "Room",
            "slug": "room",
            "items": [{"type": "mod", "registry_id": "mod/broken_script_mod.mod", "enabled": True}],
        },
    )
    client.post("/api/playsets/room/activate")

    # 1. Before docs exist: GET returns full unscanned shape
    r0 = client.get("/api/validate/script-docs")
    assert r0.status_code == 200
    unscanned = r0.json()
    assert unscanned["scanned"] is False
    assert unscanned["docs_available"] is False
    assert unscanned["vanilla_available"] is True
    assert isinstance(unscanned["game_version"], str)

    # 2. Add stale docs (effects.log older than stellaris.exe)
    docs_dir = user / "logs" / "script_documentation"
    docs_dir.mkdir(parents=True, exist_ok=True)
    effects_log = docs_dir / "effects.log"
    triggers_log = docs_dir / "triggers.log"
    effects_log.write_text("add_resource - Adds resources\nSupported Scopes: country\n", encoding="utf-8")
    triggers_log.write_text("has_ethic - Checks ethic\nSupported Scopes: country\n", encoding="utf-8")
    exe_path = game / "stellaris.exe"
    exe_path.write_bytes(b"MZ")
    os.utime(effects_log, (1000.0, 1000.0))
    os.utime(exe_path, (2000.0, 2000.0))

    r1 = client.get("/api/validate/script-docs")
    assert r1.status_code == 200
    assert r1.json()["docs_available"] is True
    assert r1.json()["docs_stale"] is True

    # 3. Scan -> returns findings, exact key-set parity, and writes context cache
    r2 = client.post("/api/validate/script-docs/scan")
    assert r2.status_code == 200
    scanned = r2.json()
    assert set(scanned.keys()) == set(unscanned.keys())
    assert scanned["scanned"] is True
    assert scanned["docs_stale"] is True
    assert isinstance(scanned["game_version"], str)
    assert any(f["name"] == "nonexistent_effect" and f["kind"] == "unknown" for f in scanned["findings"])
    cache_dir = app.state.codex.cache_dir
    assert list(cache_dir.glob("script-doc-context-*.json"))

    # 4. Refresh effects.log mtime newer than exe -> cached GET updates docs_stale=False live
    os.utime(effects_log, (3000.0, 3000.0))
    r3 = client.get("/api/validate/script-docs")
    assert r3.status_code == 200
    cached_get = r3.json()
    assert set(cached_get.keys()) == set(scanned.keys())
    assert cached_get["scanned"] is True
    assert cached_get["docs_stale"] is False
    assert cached_get["findings"] == scanned["findings"]

    # 5. read_only=True skips writing cache file (with positive control verified in step 3)
    for cf in cache_dir.glob("script-doc-context-*.json"):
        cf.unlink()
    app.state.codex.read_only = True
    app.state.codex.invalidate_script_docs()
    r_ro = client.post("/api/validate/script-docs/scan")
    assert r_ro.status_code == 200
    assert r_ro.json()["scanned"] is True
    assert list(cache_dir.glob("script-doc-context-*.json")) == []
    app.state.codex.read_only = False

    # 6. Mid-scan epoch change: POST returns scanned=True, but does NOT cache it
    orig_analyze = validate_router.analyze_playset_script_docs

    def _analyze_with_epoch_bump(*args, **kwargs):
        res = orig_analyze(*args, **kwargs)
        app.state.codex.resolve_active()
        return res

    monkeypatch.setattr(validate_router, "analyze_playset_script_docs", _analyze_with_epoch_bump)
    r_mid = client.post("/api/validate/script-docs/scan")
    assert r_mid.status_code == 200
    assert r_mid.json()["scanned"] is True
    r_after_mid = client.get("/api/validate/script-docs")
    assert r_after_mid.status_code == 200
    assert r_after_mid.json()["scanned"] is False


def test_validate_script_docs_missing_game_and_user_dir(tmp_path: Path) -> None:
    from stellaris_codex.model.types import StellarisPaths

    paths = StellarisPaths(
        game_dir=None,
        user_dir=None,
        workshop_dir=None,
        appworkshop_acf=None,
    )
    app = create_app(paths=paths, data_root=tmp_path / "data")
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    r_get = client.get("/api/validate/script-docs")
    assert r_get.status_code == 200
    body_get = r_get.json()
    assert body_get["scanned"] is False
    assert body_get["vanilla_available"] is False
    assert body_get["docs_available"] is False

    r_post = client.post("/api/validate/script-docs/scan")
    assert r_post.status_code == 200
    body_post = r_post.json()
    assert set(body_post.keys()) == set(body_get.keys())
    assert body_post["scanned"] is False
    assert body_post["vanilla_available"] is False
    assert body_post["docs_available"] is False


def test_resolve_conflict_records_source_and_staleness_roundtrip(tmp_path: Path):
    from stellaris_codex.patch.source_tracking import sha256_bytes
    from stellaris_codex.patch.staleness import check_entry_staleness

    game = tmp_path / "game"
    user = tmp_path / "user"
    data = tmp_path / "data"
    (game / "common" / "buildings").mkdir(parents=True)
    (game / "gfx" / "interface").mkdir(parents=True)
    (game / "launcher-settings.json").write_text(
        json.dumps({"version": "4.5.4", "rawVersion": "v4.5.4", "modsCompatibilityVersion": "4.5"}),
        encoding="utf-8",
    )
    (game / "common" / "buildings" / "00_b.txt").write_text("b_1 = { cost = 100 }\n", encoding="utf-8")
    (game / "common" / "buildings" / "00_t1.txt").write_text("b_t1 = { cost = 10 }\n", encoding="utf-8")
    raw_v = b"\x00\x01\x02BIN_V"
    raw_m = b"\x00\x01\x02BIN_M_LONGER"
    (game / "gfx" / "interface" / "icon.dds").write_bytes(raw_v)

    mod1 = tmp_path / "ws" / "683230077"
    (mod1 / "common" / "buildings").mkdir(parents=True)
    (mod1 / "gfx" / "interface").mkdir(parents=True)
    mod1_b = mod1 / "common" / "buildings" / "zz_b.txt"
    mod1_b.write_text("b_1 = { cost = 200 }\n", encoding="utf-8")
    mod1_bin = mod1 / "gfx" / "interface" / "icon.dds"
    mod1_bin.write_bytes(raw_m)
    mod1_txt = mod1 / "common" / "buildings" / "00_t1.txt"
    mod1_txt.write_text("b_t1 = { cost = 300 }\n", encoding="utf-8")

    (user / "mod").mkdir(parents=True)
    (user / "mod" / "ugc_683230077.mod").write_text(
        f'name="ModOne"\npath="{mod1.as_posix()}"\nremote_file_id="683230077"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    (user / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": ["mod/ugc_683230077.mod"]}),
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    assert client.post("/api/patches", json={"name": "Src", "slug": "src"}).status_code == 200

    conflicts = client.get("/api/conflicts", params={"limit": 100}).json()["items"]
    obj_c = next(c for c in conflicts if c["tier"] == "object" and c["key"] == "b_1")
    bin_c = next(c for c in conflicts if c["tier"] == "file" and c["key"] == "gfx/interface/icon.dds")
    txt_c = next(c for c in conflicts if c["tier"] == "file" and c["key"] == "common/buildings/00_t1.txt")

    # 1. Object tier resolve-conflict
    r_obj = client.post(
        "/api/patches/src/resolve-conflict",
        json={"conflict_id": obj_c["conflict_id"], "source_layer": 1},
    )
    assert r_obj.status_code == 200
    e_obj = r_obj.json()["entry"]
    assert e_obj["source_registry_id"] == "mod/ugc_683230077.mod"
    expected_obj_hash = next(p["normalized_hash"] for p in obj_c["timeline"] if p["layer_index"] == 1)
    assert e_obj["source_hash"] == expected_obj_hash

    # 2. Binary file tier resolve-conflict
    r_bin = client.post(
        "/api/patches/src/resolve-conflict",
        json={"conflict_id": bin_c["conflict_id"], "source_layer": 1},
    )
    assert r_bin.status_code == 200
    e_bin = r_bin.json()["entry"]
    assert e_bin["source_registry_id"] == "mod/ugc_683230077.mod"
    assert e_bin["source_hash"] == sha256_bytes(raw_m)

    # 3. Parsed text Tier-1 file resolve-conflict
    r_txt = client.post(
        "/api/patches/src/resolve-conflict",
        json={"conflict_id": txt_c["conflict_id"], "source_layer": 1},
    )
    assert r_txt.status_code == 200
    e_txt = r_txt.json()["entry"]
    assert e_txt["source_registry_id"] == "mod/ugc_683230077.mod"
    assert e_txt["source_hash"] == sha256_bytes(mod1_txt.read_bytes())

    # End-to-end check: all three entries are fresh right now
    state = app.state.codex
    installed = set(state.descriptor_map.keys())
    compat = state._compat_version()
    entries = {e.entry_id: e for e in state.workspace.load_entries("src")}
    for eid in (e_obj["entry_id"], e_bin["entry_id"], e_txt["entry_id"]):
        assert (
            check_entry_staleness(
                entries[eid],
                state.world_index,
                compat_version=compat,
                installed_registry_ids=installed,
            )
            is None
        )

    # PUT content edit preserves source_registry_id / source_hash
    r_put = client.put(
        f"/api/patches/src/entries/{e_obj['entry_id']}",
        json={"content": "b_1 = { cost = 250 }\n"},
    )
    assert r_put.status_code == 200
    put_entry = r_put.json()["entry"]
    assert put_entry["source_registry_id"] == "mod/ugc_683230077.mod"
    assert put_entry["source_hash"] == expected_obj_hash

    # Edit all three sources (different byte length) and reindex -> source_changed
    mod1_b.write_text("b_1 = { cost = 99999 }\n", encoding="utf-8")
    mod1_bin.write_bytes(b"\x00\x01\x02BIN_M_UPDATED_LONGER")
    mod1_txt.write_text("b_t1 = { cost = 88888 }\n", encoding="utf-8")
    assert client.post("/api/reindex").status_code == 200

    for eid in (e_obj["entry_id"], e_bin["entry_id"], e_txt["entry_id"]):
        res = check_entry_staleness(
            entries[eid],
            state.world_index,
            compat_version=compat,
            installed_registry_ids=installed,
        )
        assert res is not None and res.status == "source_changed"


def test_send_to_patch_records_source_and_skips_codex_patch_winner(tmp_path: Path):
    from stellaris_codex.patch.source_tracking import object_hash_in_layer
    from stellaris_codex.patch.staleness import check_entry_staleness

    game, user, data = _setup_fixture_env(tmp_path)
    # Add a single-layer building only in mod1
    mod1_root = tmp_path / "ws" / "683230077"
    (mod1_root / "common" / "buildings" / "zz_solo.txt").write_text(
        "b_solo = { cost = 42 }\n", encoding="utf-8"
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    assert client.post("/api/patches", json={"name": "Cat", "slug": "cat"}).status_code == 200

    state = app.state.codex
    layer1 = next(l for l in state.world_index.layers if l.registry_id == "mod/ugc_683230077.mod")
    expected_solo_hash = object_hash_in_layer(
        layer1, "common/buildings/zz_solo.txt", "b_solo", None
    )
    assert expected_solo_hash

    # Single-layer catalog object
    r_solo = client.post(
        "/api/catalog/send-to-patch",
        json={"slug": "cat", "category": "common/buildings", "object_id": "b_solo"},
    )
    assert r_solo.status_code == 200
    e_solo = r_solo.json()["entry"]
    assert e_solo["source_registry_id"] == "mod/ugc_683230077.mod"
    assert e_solo["source_hash"] == expected_solo_hash

    # Conflicting object with explicit source_layer=1
    r_conf = client.post(
        "/api/catalog/send-to-patch",
        json={
            "slug": "cat",
            "category": "common/buildings",
            "object_id": "b_1",
            "source_layer": 1,
        },
    )
    assert r_conf.status_code == 200
    e_conf = r_conf.json()["entry"]
    assert e_conf["source_registry_id"] == "mod/ugc_683230077.mod"
    assert e_conf["source_hash"]

    # Deploy patch & reindex so codex_patch_cat becomes the winner of b_1
    assert client.post("/api/patches/cat/deploy").status_code == 200
    assert client.post("/api/reindex").status_code == 200

    # Send b_1 again with NO source_layer -> must NOT record mod/codex_patch_cat.mod
    r_again = client.post(
        "/api/catalog/send-to-patch",
        json={"slug": "cat", "category": "common/buildings", "object_id": "b_1"},
    )
    assert r_again.status_code == 200
    e_again = r_again.json()["entry"]
    assert not e_again["source_registry_id"].startswith("mod/codex_patch_")
    # The patch overrides Mod A, so Mod A (not vanilla) is the tracked source
    assert e_again["source_registry_id"] == "mod/ugc_683230077.mod"
    assert e_again["source_relpath"] == "common/buildings/zz_b.txt"

    saved_entries = {e.entry_id: e for e in state.workspace.load_entries("cat")}
    assert (
        check_entry_staleness(
            saved_entries[e_again["entry_id"]],
            state.world_index,
            compat_version=state._compat_version(),
            installed_registry_ids=set(state.descriptor_map.keys()),
        )
        is None
    )


def test_tech_layout_reapply_and_legacy_entry_json_loading(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    (game / "common" / "technology").mkdir(parents=True)
    (game / "common" / "technology" / "00_tech.txt").write_text(
        "tech_a = {\n\tarea = physics\n\ttier = 1\n\tcost = 100\n}\n",
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    assert client.post("/api/patches", json={"name": "Tech", "slug": "tech"}).status_code == 200

    # First apply populates source_registry_id and source_hash
    r1 = client.post(
        "/api/patches/tech/tech-layout",
        json={"edits": [{"tech_id": "tech_a", "tier": 2}]},
    )
    assert r1.status_code == 200
    e1 = r1.json()["entries"][0]
    assert e1["source_registry_id"] == "vanilla"
    assert e1["source_hash"]

    # Simulate a legacy entry JSON without the new keys
    entries_dir = next(data.rglob("codex_patches/tech/entries"))
    entry_path = entries_dir / f"{e1['entry_id']}.json"
    raw = json.loads(entry_path.read_text(encoding="utf-8"))
    raw.pop("source_registry_id", None)
    raw.pop("source_hash", None)
    entry_path.write_text(json.dumps(raw), encoding="utf-8")

    # Loading via load_entries gives empty strings
    state = app.state.codex
    loaded = state.workspace.load_entries("tech")
    assert len(loaded) == 1
    assert loaded[0].source_registry_id == ""
    assert loaded[0].source_hash == ""

    # Re-applying tech-layout on a legacy entry preserves empty fields (never back-fills)
    r2 = client.post(
        "/api/patches/tech/tech-layout",
        json={"edits": [{"tech_id": "tech_a", "tier": 3}]},
    )
    assert r2.status_code == 200
    e2 = r2.json()["entries"][0]
    assert e2["source_registry_id"] == ""
    assert e2["source_hash"] == ""


def test_get_patch_detail_staleness_and_readiness_gates(tmp_path: Path, monkeypatch):
    game, user, data = _setup_fixture_env(tmp_path)
    mod_a_dir = tmp_path / "ws" / "683230077"
    mod_b_file = mod_a_dir / "common" / "buildings" / "zz_b.txt"

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    assert client.post("/api/patches", json={"name": "Stale API", "slug": "stale-api"}).status_code == 200
    r_send = client.post(
        "/api/catalog/send-to-patch",
        json={
            "slug": "stale-api",
            "category": "common/buildings",
            "object_id": "b_1",
            "source_layer": 1,
        },
    )
    assert r_send.status_code == 200
    entry_id = r_send.json()["entry"]["entry_id"]

    # Source unchanged -> staleness is None
    p0 = client.get("/api/patches/stale-api").json()
    e0 = next(e for e in p0["entries"] if e["entry_id"] == entry_id)
    assert e0["staleness"] is None

    # Modify source file (changed byte length) and reindex -> source_changed with current_hash
    mod_b_file.write_text("b_1 = { cost = 999999 }\n", encoding="utf-8")
    assert client.post("/api/reindex").status_code == 200

    p1 = client.get("/api/patches/stale-api").json()
    e1 = next(e for e in p1["entries"] if e["entry_id"] == entry_id)
    assert e1["staleness"] is not None
    assert e1["staleness"]["status"] == "source_changed"
    assert e1["staleness"]["current_hash"]

    # The patch is not in the active playset yet, so the audit skips it
    base = client.get("/api/validate/baseline").json()
    assert not any(f["code"] == "patch_source_changed" for f in base["findings"])

    # Once the patch is enabled in the active playset, the audit reports it
    active = app.state.codex.get_active_playset()
    items = [dataclasses.asdict(it) for it in active.items]
    items.append({"type": "mod", "registry_id": "mod/codex_patch_stale-api.mod", "enabled": True})
    assert client.put(f"/api/playsets/{active.slug}", json={"items": items}).status_code == 200
    base = client.get("/api/validate/baseline").json()
    stale_findings = [f for f in base["findings"] if f["code"] == "patch_source_changed"]
    assert len(stale_findings) == 1
    assert stale_findings[0]["category"] == "patches"
    assert stale_findings[0]["registry_ids"] == ["mod/codex_patch_stale-api.mod"]

    # When has_ready_index() is False -> staleness is None on every entry
    monkeypatch.setattr(app.state.codex, "has_ready_index", lambda: False)
    from stellaris_codex.api.routers import patches as patches_router

    p_not_ready = patches_router.get_patch("stale-api", state=app.state.codex)
    assert all(e["staleness"] is None for e in p_not_ready["entries"])

    # Restore has_ready_index, remove active playset -> staleness is None
    monkeypatch.undo()
    monkeypatch.setattr(app.state.codex, "get_active_playset", lambda: None)
    p_no_ps = client.get("/api/patches/stale-api").json()
    assert all(e["staleness"] is None for e in p_no_ps["entries"])


def test_resave_rule_roundtrip_event_chains_and_put_guards(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    (game / "common" / "event_chains").mkdir(parents=True, exist_ok=True)
    (game / "common" / "event_chains" / "00_chains.txt").write_text(
        "chain_alpha = {\n\tcounter = { c1 = {} }\n}\n",
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    assert client.post("/api/patches", json={"name": "Chains", "slug": "chains"}).status_code == 200

    # Create object-tier entry in common/event_chains via send-to-patch
    r_send = client.post(
        "/api/catalog/send-to-patch",
        json={
            "slug": "chains",
            "category": "common/event_chains",
            "object_id": "chain_alpha",
            "source_layer": 0,
        },
    )
    assert r_send.status_code == 200
    orig = r_send.json()["entry"]
    entry_id = orig["entry_id"]
    orig_src_reg = orig["source_registry_id"]
    orig_src_hash = orig["source_hash"]
    assert orig_src_reg == "vanilla"
    assert orig_src_hash

    # Simulate legacy FIOS entry JSON in common/event_chains
    entries_dir = next(data.rglob("codex_patches/chains/entries"))
    entry_path = entries_dir / f"{entry_id}.json"
    raw = json.loads(entry_path.read_text(encoding="utf-8"))
    raw["rule"] = "FIOS"
    raw["target_filename"] = "00_codex_patch_chains.txt"
    entry_path.write_text(json.dumps(raw), encoding="utf-8")

    # GET reports rule_changed (live_rule == LIOS) and baseline emits patch_source_changed
    p_legacy = client.get("/api/patches/chains").json()
    e_legacy = next(e for e in p_legacy["entries"] if e["entry_id"] == entry_id)
    assert e_legacy["staleness"]["status"] == "rule_changed"
    assert e_legacy["staleness"]["live_rule"] == "LIOS"

    # The audit only checks patches enabled in the active playset
    active = app.state.codex.get_active_playset()
    items = [dataclasses.asdict(it) for it in active.items]
    items.append({"type": "mod", "registry_id": "mod/codex_patch_chains.mod", "enabled": True})
    assert client.put(f"/api/playsets/{active.slug}", json={"items": items}).status_code == 200
    base_before = client.get("/api/validate/baseline").json()
    assert any(f["code"] == "patch_source_changed" for f in base_before["findings"])

    # Blocked rule DUPL rejected both without and with target_filename
    for payload in ({"rule": "DUPL"}, {"rule": "DUPL", "target_filename": "x.txt"}):
        r_bad = client.put(f"/api/patches/chains/entries/{entry_id}", json=payload)
        assert r_bad.status_code == 400
        assert "full-file override" in r_bad.json()["detail"]["reason"].lower()

    # Re-save with rule=LIOS updates rule + recomputes target_filename while keeping source_* intact
    r_fix = client.put(f"/api/patches/chains/entries/{entry_id}", json={"rule": "LIOS"})
    assert r_fix.status_code == 200
    e_fix = r_fix.json()["entry"]
    assert e_fix["rule"] == "LIOS"
    assert e_fix["target_filename"].startswith("~zz_")
    assert e_fix["source_registry_id"] == orig_src_reg
    assert e_fix["source_hash"] == orig_src_hash

    # After re-save, staleness is None and patch_source_changed is gone
    p_after = client.get("/api/patches/chains").json()
    e_after = next(e for e in p_after["entries"] if e["entry_id"] == entry_id)
    assert e_after["staleness"] is None
    base_after = client.get("/api/validate/baseline").json()
    assert not any(f["code"] == "patch_source_changed" for f in base_after["findings"])

    # File-tier entry rejects rule change with HTTP 400
    r_file = client.post(
        "/api/patches/chains/entries",
        json={
            "tier": "file",
            "category": "common/buildings",
            "key": "common/buildings/00_test.txt",
            "source_relpath": "common/buildings/00_test.txt",
            "content": "b_x = { cost = 1 }\n",
        },
    )
    assert r_file.status_code == 200
    file_eid = r_file.json()["entry"]["entry_id"]
    r_file_rule = client.put(f"/api/patches/chains/entries/{file_eid}", json={"rule": "LIOS"})
    assert r_file_rule.status_code == 400


@pytest.mark.parametrize(
    ("category", "rule", "prefix"),
    [
        ("common/component_templates", "FIOS", "!00_"),
        ("common/buildings", "LIOS", "~zz_"),
    ],
)
def test_custom_entry_uses_folder_rule_when_rule_is_omitted(tmp_path: Path, category, rule, prefix):
    game, user, data = _setup_fixture_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    assert client.post("/api/patches", json={"name": "P", "slug": "p"}).status_code == 200
    res = client.post(
        "/api/patches/p/entries",
        json={"tier": "object", "category": category, "key": "X", "content": "x = { }\n"},
    )
    assert res.status_code == 200, res.text
    entry = res.json()["entry"]
    assert entry["rule"] == rule
    assert entry["target_filename"].startswith(prefix)


def test_custom_entry_in_duplicates_folder_is_refused_when_rule_is_omitted(tmp_path: Path):
    game, user, data = _setup_fixture_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    assert client.post("/api/patches", json={"name": "P", "slug": "p"}).status_code == 200
    res = client.post(
        "/api/patches/p/entries",
        json={
            "tier": "object",
            "category": "common/start_screen_messages",
            "key": "X",
            "content": "x = { }\n",
        },
    )
    assert res.status_code == 400


@pytest.mark.parametrize(
    ("payload", "status"),
    [
        ({"category": "common/on_actions"}, 400),
        ({"category": "common/start_screen_messages"}, 400),
        ({"category": "common/on_actions", "rule": "MERGE"}, 400),
        ({"category": "common/component_templates"}, 200),
        ({"tier": "file", "category": "common/on_actions"}, 200),
    ],
)
def test_custom_entry_with_typed_filename_keeps_the_folder_refusal(tmp_path: Path, payload, status):
    game, user, data = _setup_fixture_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    assert client.post("/api/patches", json={"name": "P", "slug": "p"}).status_code == 200
    is_file = payload.get("tier") == "file"
    name = "common/on_actions/00_on_actions.txt" if is_file else "zz_mine.txt"
    res = client.post(
        "/api/patches/p/entries",
        json={"key": "X", "content": "x = { }\n", "target_filename": name, **payload},
    )
    assert res.status_code == status, res.text
    if status == 400:
        assert "full-file override" in res.json()["detail"]["reason"]
        assert client.get("/api/patches/p").json()["entries"] == []


def test_validate_candidates_scan_and_whatif_respect_read_only_cache(tmp_path: Path):
    import zipfile

    from stellaris_codex.index.cache import cache_filename

    game, user, data = _setup_fixture_env(tmp_path)
    zip_path = tmp_path / "ws" / "777777777.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("common/buildings/zz_zip.txt", "b_1 = { cost = 300 }\n")
    (user / "mod" / "ugc_777777777.mod").write_text(
        f'name="ZipMod"\narchive="{zip_path.as_posix()}"\nremote_file_id="777777777"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    dir_id = "mod/ugc_999999999.mod"
    zip_id = "mod/ugc_777777777.mod"
    dir_cache_name = cache_filename(dir_id)
    zip_cache_name = cache_filename(zip_id)

    # 1. validate_candidates_scan with read_only=True writes no cache files; read_only=False creates both
    ro_scan_cache = tmp_path / "ro_scan_cache"
    ro_scan_cache.mkdir()
    app.state.codex.cache_dir = ro_scan_cache
    app.state.codex.read_only = True
    assert client.post("/api/validate/candidates/scan").status_code == 200
    assert not (ro_scan_cache / dir_cache_name).exists()
    assert not (ro_scan_cache / zip_cache_name).exists()

    rw_scan_cache = tmp_path / "rw_scan_cache"
    rw_scan_cache.mkdir()
    app.state.codex.cache_dir = rw_scan_cache
    app.state.codex.read_only = False
    assert client.post("/api/validate/candidates/scan").status_code == 200
    assert (rw_scan_cache / dir_cache_name).is_file()
    assert (rw_scan_cache / zip_cache_name).is_file()

    # 2. validate_whatif (both dir and archive add_mods) with read_only=True writes no cache files; read_only=False creates both
    whatif_payload = {
        "add_mods": [
            {"registry_id": dir_id, "placement": "bottom"},
            {"registry_id": zip_id, "placement": "bottom"},
        ],
        "disable_mods": [],
        "reorder_moves": [],
    }
    ro_whatif_cache = tmp_path / "ro_whatif_cache"
    ro_whatif_cache.mkdir()
    app.state.codex.cache_dir = ro_whatif_cache
    app.state.codex.read_only = True
    assert client.post("/api/validate/whatif", json=whatif_payload).status_code == 200
    assert not (ro_whatif_cache / dir_cache_name).exists()
    assert not (ro_whatif_cache / zip_cache_name).exists()

    rw_whatif_cache = tmp_path / "rw_whatif_cache"
    rw_whatif_cache.mkdir()
    app.state.codex.cache_dir = rw_whatif_cache
    app.state.codex.read_only = False
    assert client.post("/api/validate/whatif", json=whatif_payload).status_code == 200
    assert (rw_whatif_cache / dir_cache_name).is_file()
    assert (rw_whatif_cache / zip_cache_name).is_file()


def test_preview_fix_dependencies_forwards_write_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from stellaris_codex.api.routers import playsets as playsets_router

    game, user, data = _setup_fixture_env(tmp_path)
    mod2_desc = user / "mod" / "ugc_999999999.mod"
    mod2_desc.write_text(
        mod2_desc.read_text(encoding="utf-8") + 'dependencies={\n\t"NSC3"\n}\n',
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    assert client.post("/api/playsets", json={"name": "Main Playset", "slug": "main-ps"}).status_code == 200
    assert (
        client.put(
            "/api/playsets/main-ps",
            json={
                "items": [
                    {"type": "mod", "registry_id": "mod/ugc_999999999.mod", "enabled": True},
                    {"type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": True},
                ]
            },
        ).status_code
        == 200
    )
    assert client.post("/api/playsets/main-ps/activate").status_code == 200

    seen_write_cache: list[bool | None] = []
    orig_simulate = playsets_router.simulate_whatif

    def spy_simulate(*args, **kwargs):
        seen_write_cache.append(kwargs.get("write_cache"))
        return orig_simulate(*args, **kwargs)

    monkeypatch.setattr(playsets_router, "simulate_whatif", spy_simulate)

    app.state.codex.read_only = True
    r_ro = client.post("/api/playsets/main-ps/fix-dependencies/preview", json={"strategy": "minimal"})
    assert r_ro.status_code == 200

    app.state.codex.read_only = False
    r_rw = client.post("/api/playsets/main-ps/fix-dependencies/preview", json={"strategy": "minimal"})
    assert r_rw.status_code == 200

    assert seen_write_cache == [False, True]






def test_system_shutdown_and_restart_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import sys
    import threading
    from starlette.requests import Request
    from fastapi import HTTPException
    from stellaris_codex.api.routers import system as system_router

    game, user, data = _setup_fixture_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(
        app,
        base_url="http://127.0.0.1:8765",
        client=("127.0.0.1", 50000),
        headers={"X-Codex-Request": "1"},
    )

    # 501 when lifecycle hooks are not registered
    assert client.post("/api/system/shutdown").status_code == 501
    assert client.post("/api/system/restart").status_code == 501

    # 409 while indexing is in progress
    shutdown_called = threading.Event()
    restart_called = threading.Event()
    monkeypatch.setattr(
        system_router,
        "_schedule_lifecycle_action",
        lambda fn, delay=0.15: fn(),
    )
    app.state.shutdown_fn = shutdown_called.set
    app.state.restart_fn = restart_called.set

    monkeypatch.setattr(app.state.codex, "is_indexing", lambda: True)
    r_shut_idx = client.post("/api/system/shutdown")
    r_rest_idx = client.post("/api/system/restart")
    assert r_shut_idx.status_code == 503 and "Indexing" in r_shut_idx.json()["detail"]
    assert r_rest_idx.status_code == 503 and "Indexing" in r_rest_idx.json()["detail"]
    assert not shutdown_called.is_set()
    assert not restart_called.is_set()
    monkeypatch.setattr(app.state.codex, "is_indexing", lambda: False)

    # 202 and invokes callback when registered and idle, returning the same instance_id as /api/status
    r_status = client.get("/api/status")
    assert r_status.status_code == 200
    status_instance_id = r_status.json().get("instance_id")
    assert isinstance(status_instance_id, str) and len(status_instance_id) >= 16

    r_shut = client.post("/api/system/shutdown")
    assert r_shut.status_code == 202
    assert r_shut.json() == {"status": "shutting_down"}
    assert shutdown_called.is_set()

    r_rest = client.post("/api/system/restart")
    assert r_rest.status_code == 202
    assert r_rest.json() == {"status": "restarting", "instance_id": status_instance_id}
    assert restart_called.is_set()

    # 403 for missing client or non-loopback client or testclient name
    for bad_client in (None, ("192.168.1.50", 54321), ("testclient", 50000)):
        fake_scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/system/shutdown",
            "headers": [],
            "client": bad_client,
        }
        with pytest.raises(HTTPException) as exc_info:
            system_router._require_loopback_client(Request(fake_scope))
        assert exc_info.value.status_code == 403

    # build_restart_command: frozen preserves exe; non-frozen uses -m <module> even with Windows script argv[0]
    cmd_frozen = system_router.build_restart_command(
        ["--port", "9000", "--rebuild"], port=8770, frozen=True
    )
    assert cmd_frozen[-3:] == ["--port", "8770", "--no-open"]
    assert "--rebuild" in cmd_frozen
    assert "9000" not in cmd_frozen

    monkeypatch.setattr(sys, "argv", [r"C:\Python\Scripts\codex-stellaris", "--port", "8765"])
    cmd_cli = system_router.build_restart_command(
        ["--port", "8765", "--rebuild"], port=8765, frozen=False, module="stellaris_codex"
    )
    assert cmd_cli[:3] == [sys.executable, "-m", "stellaris_codex"]
    assert "--rebuild" in cmd_cli
    assert cmd_cli[-3:] == ["--port", "8765", "--no-open"]

    cmd_tray = system_router.build_restart_command(
        ["--port", "8765"], port=8765, frozen=False, module="stellaris_codex.tray"
    )
    assert cmd_tray[:3] == [sys.executable, "-m", "stellaris_codex.tray"]
    assert cmd_tray[-3:] == ["--port", "8765", "--no-open"]


def test_mod_summary_exposes_q7_version_signals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    game, user, data = _setup_fixture_env(tmp_path)

    # 1. major_older mod (3.14.* vs 4.5) with delisted Steam result=9 and "broken in 4.5"
    mod1_root = tmp_path / "ws" / "683230077"
    (user / "mod" / "ugc_683230077.mod").write_text(
        f'name="NSC3"\npath="{mod1_root.as_posix()}"\nremote_file_id="683230077"\nsupported_version="3.14.*"\n',
        encoding="utf-8",
    )

    # 2. minor_older mod (4.4.* vs 4.5)
    mod2_root = tmp_path / "ws" / "999999999"
    (user / "mod" / "ugc_999999999.mod").write_text(
        f'name="OtherMod"\npath="{mod2_root.as_posix()}"\nremote_file_id="999999999"\nsupported_version="4.4.*"\n',
        encoding="utf-8",
    )

    # 3. mod titled "[OBSOLETE] Old Mod"
    mod3_root = tmp_path / "ws" / "111111111"
    mod3_root.mkdir(parents=True, exist_ok=True)
    (user / "mod" / "ugc_111111111.mod").write_text(
        f'name="[OBSOLETE] Old Mod"\npath="{mod3_root.as_posix()}"\nremote_file_id="111111111"\nsupported_version="4.5.*"\n',
        encoding="utf-8",
    )

    # 4. local-only mod with no Workshop ID
    local_root = tmp_path / "local_only"
    local_root.mkdir(parents=True, exist_ok=True)
    (user / "mod" / "local_only.mod").write_text(
        f'name="Local Only Mod"\npath="{local_root.as_posix()}"\nsupported_version="4.5.*"\n',
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    steam_items = {
        "683230077": {
            "publishedfileid": "683230077",
            "title": "NSC3",
            "result": 9,
            "time_updated": 1700000000,
            "description": "broken in 4.5",
        },
        "999999999": {
            "publishedfileid": "999999999",
            "title": "OtherMod",
            "result": 1,
            "description": "Regular description",
        },
        "111111111": {
            "publishedfileid": "111111111",
            "title": "[OBSOLETE] Old Mod",
            "result": 1,
            "time_updated": 1650000000,
            "description": "",
        },
    }
    monkeypatch.setattr(app.state.codex.steam_client, "cached_items", lambda: steam_items)

    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    resp = client.get("/api/mods")
    assert resp.status_code == 200
    mods = {m["registry_id"]: m for m in resp.json()["mods"]}

    m1 = mods["mod/ugc_683230077.mod"]
    assert m1["version_detail"] == "major_older"
    assert m1["steam_delisted"] is True
    assert m1["author_warning"] is False
    assert m1["warning_snippet"] == ""
    assert m1["confirmed_for_game"] is True
    assert m1["confirmed_match"] == "4.5"
    assert m1["confirmed_snippet"] == "broken in 4.5"
    assert m1["steam_updated_at"] == 1700000000

    m2 = mods["mod/ugc_999999999.mod"]
    assert m2["version_detail"] == "minor_older"
    assert m2["steam_delisted"] is False
    assert m2["author_warning"] is False
    assert m2["warning_snippet"] == ""
    assert m2["confirmed_for_game"] is False
    assert m2["confirmed_match"] == ""
    assert m2["confirmed_snippet"] == ""
    assert m2["steam_updated_at"] is None

    m3 = mods["mod/ugc_111111111.mod"]
    assert m3["version_detail"] == "compatible"
    assert m3["steam_delisted"] is False
    assert m3["author_warning"] is True
    assert "OBSOLETE" in m3["warning_snippet"]
    assert m3["confirmed_for_game"] is False
    assert m3["confirmed_match"] == ""
    assert m3["confirmed_snippet"] == ""
    assert m3["steam_updated_at"] == 1650000000

    m4 = mods["mod/local_only.mod"]
    assert m4["version_detail"] == "compatible"
    assert m4["steam_delisted"] is False
    assert m4["author_warning"] is False
    assert m4["warning_snippet"] == ""
    assert m4["confirmed_for_game"] is False
    assert m4["confirmed_match"] == ""
    assert m4["confirmed_snippet"] == ""
    assert m4["steam_updated_at"] is None


def test_version_signal_memoization_and_invalidation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import stellaris_codex.api.state as state_mod

    game, user, data = _setup_fixture_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    state = app.state.codex
    desc = state.descriptor_map["mod/ugc_683230077.mod"]

    call_count = 0
    orig_analyze = state_mod.analyze_version_signals

    def spy_analyze(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        return orig_analyze(*args, **kwargs)

    monkeypatch.setattr(state_mod, "analyze_version_signals", spy_analyze)

    # 1. Two calls with identical steam_items dict object and game version -> called once
    steam_items_1 = {
        "683230077": {
            "publishedfileid": "683230077",
            "title": "NSC3",
            "result": 9,
            "time_updated": 1700000000,
            "description": "",
        }
    }
    first = state._serialize_mod(desc, steam_items=steam_items_1, win_count=0, loss_count=0)
    second = state._serialize_mod(desc, steam_items=steam_items_1, win_count=0, loss_count=0)
    assert call_count == 1
    assert first["version_detail"] == "compatible"
    assert first["steam_delisted"] is True
    assert first["author_warning"] is False
    assert second == first

    # 2. New steam_items dict clears cache, fires spy, flips steam_delisted/author_warning
    steam_items_2 = {
        "683230077": {
            "publishedfileid": "683230077",
            "title": "[OBSOLETE] Now deprecated",
            "result": 1,
            "description": "[OBSOLETE] Now deprecated",
        }
    }
    third = state._serialize_mod(desc, steam_items=steam_items_2, win_count=0, loss_count=0)
    assert call_count == 2
    assert third["steam_delisted"] is False
    assert third["author_warning"] is True

    # 3. Switching target game version via API updates version_detail and fires spy again
    res = client.put("/api/system/target-version", json={"target_version": "v4.6.*"})
    assert res.status_code == 200
    monkeypatch.setattr(state.steam_client, "cached_items", lambda: steam_items_2)
    mods = {m["registry_id"]: m for m in client.get("/api/mods").json()["mods"]}
    assert call_count >= 3
    assert mods["mod/ugc_683230077.mod"]["version_detail"] == "minor_older"
