"""API route tests for frozen mods, finalize/unfinalize, Apply/Resume, and Steam launch guard."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import zipfile
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from stellaris_codex.api.app import create_app
from stellaris_codex.api.routers import frozen_mods as frozen_router
from stellaris_codex.api.routers import playsets as playsets_router
from stellaris_codex.api.routers import saves as saves_router
from stellaris_codex.env import discover_paths
from stellaris_codex.frozen_mods import (
    FROZEN_LAUNCH_GUARD_FILENAME,
    FrozenModError,
    default_frozen_root,
    frozen_descriptor_filename,
    load_skipped_frozen_items,
    save_frozen_settings,
    save_skipped_frozen_items,
    validate_frozen_ref,
)
from stellaris_codex.model.types import Playset, PlaysetItem
from stellaris_codex.playsets.saves import CampaignRecord, CampaignRecordsData

_HEADERS = {"X-Codex-Request": "1"}


def _create_sqlite_db(user_dir: Path, extra_mods: list[tuple[str, str]] = ()) -> None:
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
        VALUES ('m-1', 'mod/ugc_111111111.mod');
        INSERT INTO mods (id, gameRegistryId)
        VALUES ('m-2', 'mod/ugc_222222222.mod');
        INSERT INTO playsets_mods (playsetId, modId, enabled, position)
        VALUES ('ps-1', 'm-1', 1, 0);
        """
    )
    for mod_id, reg_id in extra_mods:
        con.execute("INSERT INTO mods (id, gameRegistryId) VALUES (?, ?)", (mod_id, reg_id))
    con.commit()
    con.close()


def _insert_sqlite_mod(user_dir: Path, mod_id: str, game_registry_id: str) -> None:
    db_path = user_dir / "launcher-v2.sqlite"
    con = sqlite3.connect(db_path)
    con.execute("INSERT INTO mods (id, gameRegistryId) VALUES (?, ?)", (mod_id, game_registry_id))
    con.commit()
    con.close()


def _write_sav(
    user_dir: Path,
    campaign_dir: str,
    save_filename: str,
    *,
    empire_name: str = "Terran Republic",
    in_game_date: str = "2201.01.01",
    version: str = "Corona Borealis v4.6.2",
    mod_names: list[str] | tuple[str, ...] = (),
    mtime: float = 2000.0,
) -> Path:
    sav_path = user_dir / "save games" / campaign_dir / save_filename
    sav_path.parent.mkdir(parents=True, exist_ok=True)
    mods_block = "\n".join(f'\t"{name}"' for name in mod_names)
    meta = (
        f'version="{version}"\n'
        f'date="{in_game_date}"\n'
        f'name="{empire_name}"\n'
        f'mods={{\n{mods_block}\n}}\n'
    )
    with zipfile.ZipFile(sav_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("meta", meta)
        zf.writestr("gamestate", "dummy = yes\n")
    os.utime(sav_path, (mtime, mtime))
    return sav_path


def _setup_env(
    tmp_path: Path,
    *,
    with_exe: bool = False,
    with_sqlite: bool = True,
    alpha_deps: list[str] | None = None,
) -> tuple[Path, Path, Path, Path, dict[str, Path]]:
    game = tmp_path / "game"
    user = tmp_path / "user"
    data = tmp_path / "data"
    (game / "common" / "buildings").mkdir(parents=True)
    (game / "launcher-settings.json").write_text(
        json.dumps({"version": "4.6.2", "rawVersion": "v4.6.2", "modsCompatibilityVersion": "4.6"}),
        encoding="utf-8",
    )
    (game / "common" / "buildings" / "00_b.txt").write_text("b_1 = { cost = 100 }\n", encoding="utf-8")

    exe_name = "stellaris.exe" if sys.platform == "win32" else "stellaris"
    exe_path = game / exe_name
    if with_exe:
        exe_path.write_bytes(b"fake-exe")

    (user / "mod").mkdir(parents=True)
    mod_roots: dict[str, Path] = {}
    for wid, name, content in [
        ("111111111", "Mod Alpha", "b_1 = { cost = 150 }\n"),
        ("222222222", "Mod Beta", "b_1 = { cost = 200 }\n"),
        ("333333333", "Mod Gamma", "b_2 = { cost = 300 }\n"),
    ]:
        mod_root = tmp_path / "ws" / wid
        (mod_root / "common" / "buildings").mkdir(parents=True)
        (mod_root / "common" / "buildings" / f"00_{wid}.txt").write_text(content, encoding="utf-8")
        mod_roots[wid] = mod_root
        deps_line = ""
        if wid == "111111111" and alpha_deps:
            quoted = " ".join(f'"{d}"' for d in alpha_deps)
            deps_line = f"dependencies={{ {quoted} }}\n"
        (user / "mod" / f"ugc_{wid}.mod").write_text(
            f'name="{name}"\n'
            f'path="{mod_root.as_posix()}"\n'
            f'remote_file_id="{wid}"\n'
            f'supported_version="v4.6.*"\n'
            f"{deps_line}",
            encoding="utf-8",
        )

    (user / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": ["mod/ugc_111111111.mod"]}),
        encoding="utf-8",
    )
    if with_sqlite:
        _create_sqlite_db(user)
    return game, user, data, exe_path, mod_roots


def _mock_paradox_status(monkeypatch, *, blocked: bool = False) -> None:
    def _status() -> dict[str, bool]:
        return {
            "stellaris_running": blocked,
            "launcher_running": False,
            "blocked_apply": blocked,
        }

    for mod_name in (
        "stellaris_codex.api.deps",
        "stellaris_codex.playsets.paradox_sync",
    ):
        monkeypatch.setattr(f"{mod_name}.get_paradox_process_status", _status)


def _make_client(game: Path, user: Path, data: Path, *, read_only: bool = False) -> tuple[Any, TestClient]:
    app = create_app(
        paths=discover_paths(game_dir=game, user_dir=user),
        data_root=data,
    )
    if read_only:
        app.state.codex.read_only = True
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers=_HEADERS)
    return app, client


def _create_playset(client: TestClient, slug: str, mod_ids: list[str], *, activate: bool = True) -> dict[str, Any]:
    res = client.post(
        "/api/playsets",
        json={
            "name": slug.replace("-", " ").title(),
            "slug": slug,
            "activate": activate,
            "items": [{"type": "mod", "registry_id": rid, "enabled": True} for rid in mod_ids],
        },
    )
    assert res.status_code == 200, res.text
    return res.json()


def test_get_frozen_mods_empty_populated_readonly_and_indexing(tmp_path: Path, monkeypatch):
    _mock_paradox_status(monkeypatch)
    game, user, data, _exe, _roots = _setup_env(tmp_path)
    app, client = _make_client(game, user, data)

    empty = client.get("/api/frozen-mods")
    assert empty.status_code == 200
    body = empty.json()
    assert body["versions"] == []
    assert body["total_uncompressed_bytes"] == 0
    assert body["total_unique_bytes"] == 0
    assert body["is_custom"] is False

    _create_playset(client, "alpha", ["mod/ugc_111111111.mod"])
    fin = client.post("/api/playsets/alpha/finalize")
    assert fin.status_code == 200, fin.text

    populated = client.get("/api/frozen-mods")
    assert populated.status_code == 200
    pbody = populated.json()
    assert len(pbody["versions"]) == 1
    assert pbody["total_uncompressed_bytes"] > 0
    assert pbody["total_unique_bytes"] > 0
    assert pbody["versions"][0]["references"]

    # Succeeds while indexing via readiness-gate exemption
    state = app.state.codex
    monkeypatch.setattr(state, "is_indexing", lambda: True)
    while_indexing = client.get("/api/frozen-mods")
    assert while_indexing.status_code == 200

    # Read-only mode passes sweep=False
    ro_app, ro_client = _make_client(game, user, data, read_only=True)
    seen_sweep: list[bool] = []
    orig_list = frozen_router.list_frozen_versions

    def _spy_list(*args, **kwargs):
        seen_sweep.append(bool(kwargs.get("sweep", True)))
        return orig_list(*args, **kwargs)

    monkeypatch.setattr(frozen_router, "list_frozen_versions", _spy_list)
    ro_res = ro_client.get("/api/frozen-mods")
    assert ro_res.status_code == 200
    assert seen_sweep == [False]
    assert ro_app is not None


def test_put_frozen_mods_location_guards_and_success(tmp_path: Path, monkeypatch):
    _mock_paradox_status(monkeypatch)
    game, user, data, _exe, _roots = _setup_env(tmp_path)

    # Read-only -> 403
    _ro_app, ro_client = _make_client(game, user, data, read_only=True)
    assert ro_client.put("/api/frozen-mods/location", json={"path": str(tmp_path / "custom")}).status_code == 403

    _app, client = _make_client(game, user, data)
    # Forbidden dir (inside game_dir) -> 400
    bad_dir = game / "frozen"
    bad_res = client.put("/api/frozen-mods/location", json={"path": str(bad_dir)})
    assert bad_res.status_code == 400

    # Success when empty
    custom_dir = tmp_path / "custom_frozen"
    ok_res = client.put("/api/frozen-mods/location", json={"path": str(custom_dir)})
    assert ok_res.status_code == 200, ok_res.text
    assert ok_res.json()["is_custom"] is True
    assert Path(ok_res.json()["location"]).resolve() == custom_dir.resolve()

    # Non-empty store -> 409
    _create_playset(client, "alpha", ["mod/ugc_111111111.mod"])
    assert client.post("/api/playsets/alpha/finalize").status_code == 200
    non_empty = client.put("/api/frozen-mods/location", json={"path": None})
    assert non_empty.status_code == 409

    # Unavailable saved custom folder -> 409 (and finalize also 409)
    missing_dir = tmp_path / "missing_drive" / "frozen"
    save_frozen_settings(data, missing_dir)
    unavail = client.put("/api/frozen-mods/location", json={"path": None})
    assert unavail.status_code == 409
    assert str(missing_dir) in unavail.json()["detail"]

    _create_playset(client, "beta", ["mod/ugc_222222222.mod"], activate=False)
    fin_unavail = client.post("/api/playsets/beta/finalize")
    assert fin_unavail.status_code == 409
    assert str(missing_dir) in fin_unavail.json()["detail"]


def test_delete_frozen_mod_version_guards_and_success(tmp_path: Path, monkeypatch):
    _mock_paradox_status(monkeypatch, blocked=False)
    game, user, data, _exe, _roots = _setup_env(tmp_path)
    _app, client = _make_client(game, user, data)
    _create_playset(client, "alpha", ["mod/ugc_111111111.mod"])
    fin = client.post("/api/playsets/alpha/finalize")
    assert fin.status_code == 200
    frozen_ref = fin.json()["items"][0]["frozen_ref"]
    store_key, digest = validate_frozen_ref(frozen_ref)

    # Invalid key / digest -> 400
    assert client.delete(f"/api/frozen-mods/bad_key/{digest}").status_code == 400
    assert client.delete(f"/api/frozen-mods/{store_key}/notadigest").status_code == 400

    # Read-only -> 403
    _ro_app, ro_client = _make_client(game, user, data, read_only=True)
    assert ro_client.delete(f"/api/frozen-mods/{store_key}/{digest}").status_code == 403

    # Running game -> 409
    _mock_paradox_status(monkeypatch, blocked=True)
    assert client.delete(f"/api/frozen-mods/{store_key}/{digest}").status_code == 409
    _mock_paradox_status(monkeypatch, blocked=False)

    # Referenced -> 409
    assert client.delete(f"/api/frozen-mods/{store_key}/{digest}").status_code == 409

    # Unreference, materialize descriptor, then delete -> 200 removes snapshot + descriptor
    assert client.post("/api/playsets/alpha/unfinalize").status_code == 200
    assert (
        client.put(
            "/api/playsets/alpha",
            json={"items": [{"type": "mod", "registry_id": "mod/ugc_111111111.mod", "enabled": True, "frozen_ref": None}]},
        ).status_code
        == 200
    )
    desc_path = user / "mod" / frozen_descriptor_filename(store_key, digest)
    desc_path.write_text('name="Mod Alpha"\n', encoding="utf-8")

    del_res = client.delete(f"/api/frozen-mods/{store_key}/{digest}")
    assert del_res.status_code == 200, del_res.text
    assert not (default_frozen_root(data) / store_key / digest).exists()
    assert not desc_path.exists()


def test_finalize_unfinalize_edge_cases(tmp_path: Path, monkeypatch):
    _mock_paradox_status(monkeypatch)
    game, user, data, _exe, roots = _setup_env(tmp_path)
    app, client = _make_client(game, user, data)
    state = app.state.codex

    _create_playset(
        client,
        "combo",
        ["mod/ugc_111111111.mod", "mod/ugc_222222222.mod"],
    )

    # Set target version override so we verify finalized_game_version uses installed version (4.6.2)
    assert client.put("/api/system/target-version", json={"target_version": "3.14.0"}).status_code == 200

    # dry_run
    dry = client.post("/api/playsets/combo/finalize?dry_run=true")
    assert dry.status_code == 200
    assert dry.json()["mods_to_freeze"] == 2
    assert dry.json()["already_frozen"] == 0
    assert dry.json()["missing_mods"] == []

    # Missing mod -> 409
    _create_playset(client, "missing-mod", ["mod/ugc_999999999.mod"], activate=False)
    miss = client.post("/api/playsets/missing-mod/finalize")
    assert miss.status_code == 409
    assert miss.json()["detail"]["missing_mods"][0]["registry_id"] == "mod/ugc_999999999.mod"

    # Failing on Nth mod leaves playset unfinalized and unpinned; retry succeeds
    orig_freeze = frozen_router.freeze_version
    call_count = {"n": 0}

    def _fail_second(*args, **kwargs):
        call_count["n"] += 1
        if call_count["n"] == 2:
            raise FrozenModError("simulated failure on second mod")
        return orig_freeze(*args, **kwargs)

    monkeypatch.setattr(frozen_router, "freeze_version", _fail_second)
    fail_res = client.post("/api/playsets/combo/finalize")
    assert fail_res.status_code == 409
    ps_after_fail = state.store.get_playset("combo")
    assert ps_after_fail.finalized is False
    assert all(i.frozen_ref is None for i in ps_after_fail.items if i.type == "mod")

    monkeypatch.setattr(frozen_router, "freeze_version", orig_freeze)
    reindex_calls: list[bool] = []
    monkeypatch.setattr(state, "start_background_reindex", lambda full=False: reindex_calls.append(full) or True)

    ok_res = client.post("/api/playsets/combo/finalize")
    assert ok_res.status_code == 200, ok_res.text
    assert reindex_calls == [False]
    ps_fin = state.store.get_playset("combo")
    assert ps_fin.finalized is True
    assert ps_fin.finalized_game_version == "v4.6.2"
    first_pin = ps_fin.items[0].frozen_ref
    second_pin = ps_fin.items[1].frozen_ref
    assert first_pin and second_pin

    # Delete live mod 1; re-finalize keeps existing pins and considers pinned item valid
    shutil.rmtree(roots["111111111"])
    (user / "mod" / "ugc_111111111.mod").unlink()
    refin = client.post("/api/playsets/combo/finalize")
    assert refin.status_code == 200, refin.text
    assert refin.json()["items"][0]["frozen_ref"] == first_pin
    assert refin.json()["items"][1]["frozen_ref"] == second_pin

    # TOCTOU: playset changed mid-copy -> 409
    _create_playset(client, "toctou", ["mod/ugc_222222222.mod"], activate=False)

    def _mutate_during_freeze(*args, **kwargs):
        cur = state.store.get_playset("toctou")
        cur.items.append(PlaysetItem(type="mod", registry_id="mod/ugc_333333333.mod", enabled=True))
        state.store.save_playset(cur, create_auto_snapshot=False)
        return orig_freeze(*args, **kwargs)

    monkeypatch.setattr(frozen_router, "freeze_version", _mutate_during_freeze)
    toctou_res = client.post("/api/playsets/toctou/finalize")
    assert toctou_res.status_code == 409
    assert "changed while finalizing" in toctou_res.json()["detail"].lower()

    # Unfinalize unlocks edits while keeping pins and clears game-version drift warning
    from dataclasses import replace as dc_replace

    monkeypatch.setattr(
        state,
        "paths",
        dc_replace(state.paths, game_version=type(state.paths.game_version)("4.7.0", "v4.7.0", "4.7")),
    )
    status_before = client.get("/api/status").json()
    assert status_before["game_version_drift_warning"] is not None
    assert "v4.6.2" in status_before["game_version_drift_warning"]
    assert "v4.7.0" in status_before["game_version_drift_warning"]

    unfin = client.post("/api/playsets/combo/unfinalize")
    assert unfin.status_code == 200, unfin.text
    assert unfin.json()["finalized"] is False
    assert unfin.json()["items"][0]["frozen_ref"] == first_pin

    status_after = client.get("/api/status").json()
    assert status_after["game_version_drift_warning"] is None


def test_unfinalize_set_live_clears_pins_but_keeps_mods_without_live_copy(tmp_path: Path, monkeypatch):
    _mock_paradox_status(monkeypatch)
    game, user, data, _exe, roots = _setup_env(tmp_path)
    app, client = _make_client(game, user, data)
    state = app.state.codex
    alpha, beta, gamma = (f"mod/ugc_{d * 9}.mod" for d in "123")
    _create_playset(client, "combo", [alpha, beta, gamma])
    fin = client.post("/api/playsets/combo/finalize")
    assert fin.status_code == 200, fin.text
    pins = {i["registry_id"]: i["frozen_ref"] for i in fin.json()["items"]}
    assert all(pins.values())

    # Beta loses its files, Gamma loses its descriptor too: neither has a live copy to switch to.
    shutil.rmtree(roots["222222222"])
    (user / "mod" / "ugc_333333333.mod").unlink()
    state.reindex(full=False)
    reindex_calls: list[bool] = []
    monkeypatch.setattr(state, "start_background_reindex", lambda full=False: reindex_calls.append(full) or True)

    res = client.post("/api/playsets/combo/unfinalize?set_live=true")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["finalized"] is False
    assert body["set_live_count"] == 1
    assert [k["registry_id"] for k in body["kept_frozen"]] == [beta, gamma]
    assert reindex_calls == [False]
    saved = {i.registry_id: i.frozen_ref for i in state.store.get_playset("combo").items}
    assert saved == {alpha: None, beta: pins[beta], gamma: pins[gamma]}
    store_key, digest = pins[alpha].split("/")
    assert (default_frozen_root(data) / store_key / digest).is_dir()

    # The pins are recoverable through Undo.
    snaps = state.store.list_snapshots("combo")
    restored = state.store.restore_snapshot("combo", snaps[0].snapshot_id)
    assert {i.registry_id: i.frozen_ref for i in restored.items} == pins

    # Works on a playset that is already un-finalized but still pinned.
    again = client.post("/api/playsets/combo/unfinalize?set_live=true")
    assert again.status_code == 200, again.text
    assert again.json()["set_live_count"] == 1


def test_unfinalize_set_live_covers_deployed_patches_and_disabled_mods(tmp_path: Path, monkeypatch):
    _mock_paradox_status(monkeypatch)
    game, user, data, _exe, _roots = _setup_env(tmp_path)
    patch_root = user / "mod" / "codex_patch_demo"
    (patch_root / "common" / "buildings").mkdir(parents=True)
    (patch_root / "common" / "buildings" / "zz_demo.txt").write_text("b_1 = { cost = 1 }\n", encoding="utf-8")
    (user / "mod" / "codex_patch_demo.mod").write_text(
        'name="Demo Patch"\npath="mod/codex_patch_demo"\n', encoding="utf-8"
    )
    app, client = _make_client(game, user, data)
    state = app.state.codex
    monkeypatch.setattr(state, "start_background_reindex", lambda full=False: True)
    ids = ["mod/ugc_111111111.mod", "mod/codex_patch_demo.mod"]
    _create_playset(client, "combo", ids)
    fin = client.post("/api/playsets/combo/finalize")
    assert fin.status_code == 200, fin.text
    assert all(i["frozen_ref"] for i in fin.json()["items"])

    assert client.post("/api/playsets/combo/unfinalize").status_code == 200
    ps = state.store.get_playset("combo")
    ps.items[0].enabled = False
    state.store.save_playset(ps)

    res = client.post("/api/playsets/combo/unfinalize?set_live=true")
    assert res.status_code == 200, res.text
    assert res.json()["set_live_count"] == 2
    assert res.json()["kept_frozen"] == []
    saved = state.store.get_playset("combo").items
    assert [(i.registry_id, i.enabled, i.frozen_ref) for i in saved] == [
        (ids[0], False, None),
        (ids[1], True, None),
    ]


def test_put_playset_preserves_clears_pins_and_allows_metadata_on_finalized(tmp_path: Path, monkeypatch):
    _mock_paradox_status(monkeypatch)
    game, user, data, _exe, _roots = _setup_env(tmp_path)
    app, client = _make_client(game, user, data)
    state = app.state.codex

    # Create a patch referencing a missing source mod, plus a violated load-after link
    p_res = client.post("/api/patches", json={"name": "Orphan Patch", "slug": "orphan-patch"})
    assert p_res.status_code == 200, p_res.text
    assert client.post("/api/patches/orphan-patch/deploy").status_code == 200
    state.reindex(full=False)

    # Create playset with Alpha BEFORE Beta, plus orphan patch
    _create_playset(
        client,
        "locked",
        ["mod/ugc_111111111.mod", "mod/ugc_222222222.mod", "mod/codex_patch_orphan-patch.mod"],
    )
    fin = client.post("/api/playsets/locked/finalize")
    assert fin.status_code == 200, fin.text
    pin_a = fin.json()["items"][0]["frozen_ref"]
    assert pin_a

    # Wait for background reindex triggered by finalize
    while state.is_indexing():
        import time
        time.sleep(0.02)

    # Add a violated load-after link (Alpha after Beta) — should NOT rewrite finalized playset or snapshot
    snap_before = state.store.list_snapshots("locked")
    link_res = client.post(
        "/api/mod-records/links",
        json={"registry_id": "mod/ugc_111111111.mod", "target_registry_id": "mod/ugc_222222222.mod"},
    )
    assert link_res.status_code == 200, link_res.text
    assert state.store.list_snapshots("locked") == snap_before

    # Activate finalized playset creates no snapshots
    act_res = client.post("/api/playsets/locked/activate")
    assert act_res.status_code == 200, act_res.text
    assert state.store.list_snapshots("locked") == snap_before

    # Editing notes, separators, and rename succeeds on finalized playset even with violated link + orphan patch
    cur_items = fin.json()["items"]
    meta_items = [
        {"type": "separator", "id": "sep-1", "title": "Group 1"},
        {
            "type": "mod",
            "registry_id": cur_items[0]["registry_id"],
            "enabled": True,
            "note": "updated note",
            # frozen_ref intentionally omitted -> must stay preserved
        },
        {
            "type": "mod",
            "registry_id": cur_items[1]["registry_id"],
            "enabled": True,
            "note": "second note",
        },
        {
            "type": "mod",
            "registry_id": cur_items[2]["registry_id"],
            "enabled": True,
        },
    ]
    meta_res = client.put("/api/playsets/locked", json={"name": "Locked Renamed", "items": meta_items})
    assert meta_res.status_code == 200, meta_res.text
    assert meta_res.json()["name"] == "Locked Renamed"
    saved_alpha = next(i for i in meta_res.json()["items"] if i["registry_id"] == "mod/ugc_111111111.mod")
    assert saved_alpha["frozen_ref"] == pin_a
    assert saved_alpha["note"] == "updated note"

    # Reordering mods while finalized -> 409
    reordered = [meta_items[2], meta_items[1], meta_items[3]]
    assert client.put("/api/playsets/locked", json={"items": reordered}).status_code == 409

    # Unfinalize -> absent frozen_ref keeps pin, explicit null clears it
    assert client.post("/api/playsets/locked/unfinalize").status_code == 200
    keep_res = client.put(
        "/api/playsets/locked",
        json={"items": [{"type": "mod", "registry_id": "mod/ugc_111111111.mod", "enabled": True}]},
    )
    assert keep_res.status_code == 200
    assert keep_res.json()["items"][0]["frozen_ref"] == pin_a

    clear_res = client.put(
        "/api/playsets/locked",
        json={
            "items": [
                {
                    "type": "mod",
                    "registry_id": "mod/ugc_111111111.mod",
                    "enabled": True,
                    "frozen_ref": None,
                }
            ]
        },
    )
    assert clear_res.status_code == 200
    assert clear_res.json()["items"][0]["frozen_ref"] is None


def test_pre_snapshot_guards_and_concurrent_finalize_during_reorder(tmp_path: Path, monkeypatch):
    _mock_paradox_status(monkeypatch)
    game, user, data, _exe, _roots = _setup_env(tmp_path)
    app, client = _make_client(game, user, data)
    state = app.state.codex

    _create_playset(client, "guard", ["mod/ugc_111111111.mod", "mod/ugc_222222222.mod"])
    monkeypatch.setattr(state, "start_background_reindex", lambda full=False: True)
    assert client.post("/api/playsets/guard/finalize").status_code == 200
    snaps_before = state.store.list_snapshots("guard")

    # fix-dependencies/apply -> 409 with no new snapshot
    fd_res = client.post("/api/playsets/guard/fix-dependencies/apply", json={})
    assert fd_res.status_code == 409
    assert state.store.list_snapshots("guard") == snaps_before

    # reorder-relative -> 409 with no new snapshot
    rr_res = client.post(
        "/api/playsets/guard/reorder-relative",
        json={
            "registry_id": "mod/ugc_222222222.mod",
            "relation": "before",
            "target_registry_id": "mod/ugc_111111111.mod",
        },
    )
    assert rr_res.status_code == 409
    assert state.store.list_snapshots("guard") == snaps_before

    # Concurrent finalize during reorder preview -> 409 in second locked block, no snapshot created
    assert client.post("/api/playsets/guard/unfinalize").status_code == 200
    snaps_unfin = state.store.list_snapshots("guard")
    orig_resolve = playsets_router._resolve_playset_world_index

    def _finalize_mid_preview(inputs, playset):
        cur = state.store.get_playset("guard")
        if not cur.finalized:
            cur.finalized = True
            state.store.save_playset(cur, create_auto_snapshot=False, allow_finalized_mutation=True)
        return orig_resolve(inputs, playset)

    monkeypatch.setattr(playsets_router, "_resolve_playset_world_index", _finalize_mid_preview)
    race_res = client.post(
        "/api/playsets/guard/reorder-relative",
        json={
            "registry_id": "mod/ugc_222222222.mod",
            "relation": "before",
            "target_registry_id": "mod/ugc_111111111.mod",
            "allow_dependency_violation": True,
        },
    )
    assert race_res.status_code == 409
    assert state.store.list_snapshots("guard") == snaps_unfin


def test_effective_descriptors_in_fix_deps_and_baseline_with_deleted_live_copy(tmp_path: Path, monkeypatch):
    _mock_paradox_status(monkeypatch)
    game, user, data, _exe, roots = _setup_env(tmp_path, alpha_deps=["Mod Beta"])
    app, client = _make_client(game, user, data)
    state = app.state.codex

    # Alpha depends on Beta, placed BEFORE Beta so fix-dependencies should move Alpha after Beta
    _create_playset(client, "deps", ["mod/ugc_111111111.mod", "mod/ugc_222222222.mod"])
    assert client.post("/api/playsets/deps/finalize").status_code == 200

    # Delete live copy of Alpha
    shutil.rmtree(roots["111111111"])
    (user / "mod" / "ugc_111111111.mod").unlink()
    state.reindex(full=False)

    preview = client.post("/api/playsets/deps/fix-dependencies/preview", json={"include_whatif": True})
    assert preview.status_code == 200, preview.text
    assert preview.json()["moves"]

    baseline = client.get("/api/validate/baseline")
    assert baseline.status_code == 200, baseline.text
    codes = {f["code"] for f in baseline.json()["findings"]}
    assert "late_dependency" in codes


def test_apply_materializes_frozen_launch_guard_and_clears_on_second_apply(tmp_path: Path, monkeypatch):
    _mock_paradox_status(monkeypatch)
    game, user, data, _exe, _roots = _setup_env(tmp_path)
    app, client = _make_client(game, user, data)
    state = app.state.codex

    # Mixed live (Beta) + pinned (Alpha) playset
    _create_playset(client, "mixed", ["mod/ugc_111111111.mod", "mod/ugc_222222222.mod"])
    monkeypatch.setattr(state, "start_background_reindex", lambda full=False: True)
    fin = client.post("/api/playsets/mixed/finalize")
    assert fin.status_code == 200
    assert client.post("/api/playsets/mixed/unfinalize").status_code == 200
    ps = state.store.get_playset("mixed")
    pin_a = ps.items[0].frozen_ref
    assert pin_a
    # Clear Beta pin so Alpha is pinned and Beta is live
    ps.items[1].frozen_ref = None
    state.store.save_playset(ps, create_auto_snapshot=False)
    state.resolve_active()

    # First Apply: frozen descriptor is NOT yet in SQLite -> skipped_frozen persisted
    res1 = client.post("/api/playsets/mixed/apply", json={"launcher_choice": "new"})
    assert res1.status_code == 200, res1.text
    sk, dg = validate_frozen_ref(pin_a)
    frozen_id = f"mod/{frozen_descriptor_filename(sk, dg)}"
    assert (user / frozen_id).is_file()

    dlc_load = json.loads((user / "dlc_load.json").read_text(encoding="utf-8"))
    assert dlc_load["enabled_mods"] == [frozen_id, "mod/ugc_222222222.mod"]

    # has_unapplied_changes == False end-to-end on mixed live+pinned playset
    status = client.get("/api/status").json()
    assert status["has_unapplied_changes"] is False

    # LastAppliedRecord has frozen_refs
    last_applied = state.campaign_store.load().last_applied
    assert last_applied is not None
    assert last_applied.frozen_refs == {"mod/ugc_111111111.mod": pin_a}

    # Guard persisted and survives fresh create_app (server restart)
    assert load_skipped_frozen_items(data) == [frozen_id]
    _app2, client2 = _make_client(game, user, data)
    steam_blocked = client2.post("/api/launch", json={"mode": "steam"})
    assert steam_blocked.status_code == 409

    # Direct launch still allowed while guard is set
    popen_calls: list[Any] = []
    monkeypatch.setattr("stellaris_codex.api.routers.system.subprocess.Popen", lambda *a, **kw: popen_calls.append(a))
    # Need an exe file for direct launch
    exe_name = "stellaris.exe" if sys.platform == "win32" else "stellaris"
    (game / exe_name).write_bytes(b"fake-exe")
    direct_res = client2.post("/api/launch", json={"mode": "direct"})
    assert direct_res.status_code == 200
    assert popen_calls

    # Pre-insert codex_frozen_* row into SQLite, Apply again -> clears guard & Steam launch succeeds
    _insert_sqlite_mod(user, "m-frozen-1", frozen_id)
    res2 = client2.post("/api/playsets/mixed/apply", json={"launcher_choice": "new"})
    assert res2.status_code == 200, res2.text
    assert load_skipped_frozen_items(data) == []
    assert not (data / FROZEN_LAUNCH_GUARD_FILENAME).exists()

    monkeypatch.setattr("stellaris_codex.api.routers.system.webbrowser.open", lambda _u: True)
    if sys.platform == "win32":
        monkeypatch.setattr("stellaris_codex.api.routers.system.os.startfile", lambda _u: None)
    assert client2.post("/api/launch", json={"mode": "steam"}).status_code == 200

    # Delete snapshot -> Apply refuses with 409 and writes nothing to dlc_load.json
    shutil.rmtree(default_frozen_root(data) / sk / dg)
    before_dlc = (user / "dlc_load.json").read_bytes()
    res3 = client2.post("/api/playsets/mixed/apply", json={"launcher_choice": "new"})
    assert res3.status_code == 409
    assert (user / "dlc_load.json").read_bytes() == before_dlc


def test_saves_resume_restore_frozen_helpers_and_guards(tmp_path: Path, monkeypatch):
    _mock_paradox_status(monkeypatch)
    game, user, data, _exe, _roots = _setup_env(tmp_path, with_exe=True)
    app, client = _make_client(game, user, data)
    state = app.state.codex

    # Unit check helper functions directly
    src_ps = Playset(
        slug="src",
        name="Src",
        source="manual",
        updated_at="",
        items=[
            PlaysetItem(type="separator", id="sep-1", title="Core"),
            PlaysetItem(type="mod", registry_id="mod/ugc_111111111.mod", enabled=True, frozen_ref="ugc_111111111/deadbeef"),
        ],
    )
    rec_items = saves_router._build_recorded_order_items(
        ["mod/ugc_111111111.mod"],
        src_ps,
        target_frozen_refs={"mod/ugc_111111111.mod": "ugc_111111111/cafebabe"},
    )
    assert rec_items[1].frozen_ref == "ugc_111111111/cafebabe"
    fb_items = saves_router._build_sav_fallback_items(["mod/ugc_111111111.mod"], src_ps)
    assert fb_items[1].frozen_ref is None

    # Create & finalize campaign-bound playset
    _create_playset(client, "active-other", ["mod/ugc_333333333.mod"], activate=True)
    _create_playset(client, "camp-ps", ["mod/ugc_111111111.mod"], activate=False)
    fin = client.post("/api/playsets/camp-ps/finalize")
    assert fin.status_code == 200
    pin_a = fin.json()["items"][0]["frozen_ref"]
    sk, dg = validate_frozen_ref(pin_a)

    # Write save matching camp-ps and record a pre-Finalize CampaignRecord (no frozen_refs)
    _write_sav(user, "empire_1", "save.sav", mod_names=["Mod Alpha"], mtime=2000.0)
    state.campaign_store.save(
        CampaignRecordsData(
            campaigns={
                "empire_1": CampaignRecord(
                    playset_slug="camp-ps",
                    campaign_playset_slug=None,
                    applied_at=1000.0,
                    recorded_at=1000.0,
                    enabled_mod_ids=["mod/ugc_111111111.mod"],
                    mod_names={"mod/ugc_111111111.mod": "Mod Alpha"},
                    frozen_refs={},
                )
            }
        )
    )

    # Resume is allowed even while Steam launch guard is set, and writes frozen_refs to BOTH records
    save_skipped_frozen_items(data, ["mod/codex_frozen_old.mod"])
    monkeypatch.setattr("stellaris_codex.api.routers.saves.subprocess.Popen", lambda *a, **kw: None)
    res_resume = client.post(
        "/api/saves/resume",
        json={"campaign_dir": "empire_1", "save_filename": "save.sav"},
    )
    assert res_resume.status_code == 200, res_resume.text
    rec_after = state.campaign_store.load()
    assert rec_after.last_applied is not None
    assert rec_after.last_applied.frozen_refs == {"mod/ugc_111111111.mod": pin_a}
    assert rec_after.campaigns["empire_1"].frozen_refs == {"mod/ugc_111111111.mod": pin_a}

    # Differing record leaves finalized bound campaign playset byte-identical and creates a new slug
    camp_json_path = data / "playsets" / "camp-ps.json"
    orig_bytes = camp_json_path.read_bytes()
    _write_sav(user, "empire_1", "save_diff.sav", mod_names=["Mod Alpha", "Mod Beta"], mtime=3000.0)
    state.campaign_store.save(
        CampaignRecordsData(
            campaigns={
                "empire_1": CampaignRecord(
                    playset_slug="camp-ps",
                    campaign_playset_slug="camp-ps",
                    applied_at=2500.0,
                    recorded_at=2500.0,
                    enabled_mod_ids=["mod/ugc_111111111.mod", "mod/ugc_222222222.mod"],
                    mod_names={
                        "mod/ugc_111111111.mod": "Mod Alpha",
                        "mod/ugc_222222222.mod": "Mod Beta",
                    },
                    frozen_refs={"mod/ugc_111111111.mod": pin_a},
                )
            }
        )
    )
    diff_res = client.post(
        "/api/saves/restore",
        json={"campaign_dir": "empire_1", "save_filename": "save_diff.sav"},
    )
    assert diff_res.status_code == 200, diff_res.text
    assert diff_res.json()["active_slug"] != "camp-ps"
    assert camp_json_path.read_bytes() == orig_bytes

    # Missing snapshot refuses Resume with 409 WITHOUT switching active playset
    assert client.post("/api/playsets/active-other/activate").status_code == 200
    _write_sav(user, "empire_missing", "save.sav", mod_names=["Mod Alpha"], mtime=4000.0)
    cur_records = state.campaign_store.load()
    cur_records.campaigns["empire_missing"] = CampaignRecord(
        playset_slug="camp-ps",
        campaign_playset_slug="camp-ps",
        applied_at=3500.0,
        recorded_at=3500.0,
        enabled_mod_ids=["mod/ugc_111111111.mod"],
        mod_names={"mod/ugc_111111111.mod": "Mod Alpha"},
        frozen_refs={"mod/ugc_111111111.mod": pin_a},
    )
    state.campaign_store.save(cur_records)
    shutil.rmtree(default_frozen_root(data) / sk / dg)
    miss_resume = client.post(
        "/api/saves/resume",
        json={"campaign_dir": "empire_missing", "save_filename": "save.sav"},
    )
    assert miss_resume.status_code == 409
    assert state.active_slug == "active-other"


def test_apply_and_finalize_refuse_snapshot_with_deleted_content(tmp_path: Path, monkeypatch):
    _mock_paradox_status(monkeypatch)
    game, user, data, _exe, _roots = _setup_env(tmp_path)
    app, client = _make_client(game, user, data)
    state = app.state.codex
    monkeypatch.setattr(state, "start_background_reindex", lambda full=False: True)

    _create_playset(client, "broken", ["mod/ugc_111111111.mod"])
    fin = client.post("/api/playsets/broken/finalize")
    assert fin.status_code == 200, fin.text
    pin_a = state.store.get_playset("broken").items[0].frozen_ref
    assert pin_a is not None
    sk, dg = pin_a.split("/")

    # Delete content/ while leaving meta.json in place
    shutil.rmtree(default_frozen_root(data) / sk / dg / "content")
    assert (default_frozen_root(data) / sk / dg / "meta.json").is_file()

    # Apply must refuse (409) and write nothing to dlc_load.json
    dlc_path = user / "dlc_load.json"
    dlc_before = dlc_path.read_text(encoding="utf-8") if dlc_path.exists() else None
    app_res = client.post("/api/playsets/broken/apply", json={})
    assert app_res.status_code == 409
    dlc_after = dlc_path.read_text(encoding="utf-8") if dlc_path.exists() else None
    assert dlc_after == dlc_before

    # Finalize dry run must report the broken snapshot in missing_mods
    dry = client.post("/api/playsets/broken/finalize?dry_run=true")
    assert dry.status_code == 200, dry.text
    assert [m["registry_id"] for m in dry.json()["missing_mods"]] == ["mod/ugc_111111111.mod"]

    # Finalizing a second playset q with the same live mod repairs the damaged snapshot
    _create_playset(client, "repair", ["mod/ugc_111111111.mod"])
    fin_q = client.post("/api/playsets/repair/finalize")
    assert fin_q.status_code == 200, fin_q.text
    assert fin_q.json()["frozen_count"] == 1
    assert (default_frozen_root(data) / sk / dg / "content").is_dir()

    # Apply now succeeds for both p (broken) and q (repair)
    assert client.post("/api/playsets/broken/apply", json={}).status_code == 200
    assert client.post("/api/playsets/repair/apply", json={}).status_code == 200


def test_restore_campaign_inherits_version_and_requires_all_freezable_pinned(
    tmp_path: Path, monkeypatch
):
    _mock_paradox_status(monkeypatch)
    game, user, data, _exe, _roots = _setup_env(tmp_path)
    app, client = _make_client(game, user, data)
    state = app.state.codex
    monkeypatch.setattr(state, "start_background_reindex", lambda full=False: True)

    _create_playset(client, "src-camp", ["mod/ugc_111111111.mod", "mod/ugc_222222222.mod"])
    assert client.post("/api/playsets/src-camp/finalize").status_code == 200
    src_ps = state.store.get_playset("src-camp")
    pin_a = src_ps.items[0].frozen_ref
    pin_b = src_ps.items[1].frozen_ref
    assert pin_a and pin_b

    # Rewrite source playset metadata to an older version v4.6.2 while game_version is newer
    from dataclasses import replace as dc_replace

    src_ps.finalized_at = "2026-06-01T00:00:00Z"
    src_ps.finalized_game_version = "v4.6.2"
    state.store.save_playset(src_ps, create_auto_snapshot=False, allow_finalized_mutation=True)
    state.paths = dc_replace(
        state.paths,
        game_version=dc_replace(state.paths.game_version, raw_version="v4.9.9", version="4.9.9"),
    )

    # 1. Fully pinned campaign inherits finalized_at & finalized_game_version (v4.6.2)
    _write_sav(user, "emp_full", "s.sav", mod_names=["Mod Alpha", "Mod Beta"], mtime=5000.0)
    state.campaign_store.save(
        CampaignRecordsData(
            campaigns={
                "emp_full": CampaignRecord(
                    playset_slug="src-camp",
                    campaign_playset_slug=None,
                    applied_at=4000.0,
                    recorded_at=4000.0,
                    enabled_mod_ids=["mod/ugc_111111111.mod", "mod/ugc_222222222.mod"],
                    mod_names={
                        "mod/ugc_111111111.mod": "Mod Alpha",
                        "mod/ugc_222222222.mod": "Mod Beta",
                    },
                    frozen_refs={
                        "mod/ugc_111111111.mod": pin_a,
                        "mod/ugc_222222222.mod": pin_b,
                    },
                )
            }
        )
    )
    res_full = client.post(
        "/api/saves/restore", json={"campaign_dir": "emp_full", "save_filename": "s.sav"}
    )
    assert res_full.status_code == 200, res_full.text
    restored_full = state.store.get_playset(res_full.json()["active_slug"])
    assert restored_full.finalized is True
    assert restored_full.finalized_at == "2026-06-01T00:00:00Z"
    assert restored_full.finalized_game_version == "v4.6.2"

    # 2. Partially pinned campaign (1 pinned, 1 live Workshop mod) must NOT be finalized
    _write_sav(user, "emp_part", "s.sav", mod_names=["Mod Alpha", "Mod Beta"], mtime=6000.0)
    recs = state.campaign_store.load()
    recs.campaigns["emp_part"] = CampaignRecord(
        playset_slug="unpinned-src",
        campaign_playset_slug=None,
        applied_at=5500.0,
        recorded_at=5500.0,
        enabled_mod_ids=["mod/ugc_111111111.mod", "mod/ugc_222222222.mod"],
        mod_names={
            "mod/ugc_111111111.mod": "Mod Alpha",
            "mod/ugc_222222222.mod": "Mod Beta",
        },
        frozen_refs={"mod/ugc_111111111.mod": pin_a},
    )
    state.campaign_store.save(recs)
    res_part = client.post(
        "/api/saves/restore", json={"campaign_dir": "emp_part", "save_filename": "s.sav"}
    )
    assert res_part.status_code == 200, res_part.text
    restored_part = state.store.get_playset(res_part.json()["active_slug"])
    assert restored_part.finalized is False
    assert restored_part.finalized_at is None
    assert restored_part.finalized_game_version is None


def test_finalize_warning_token_match_and_apply_cleans_up_on_refusal(tmp_path: Path, monkeypatch):
    from stellaris_codex.api.routers import frozen_mods as frozen_router

    assert frozen_router._warning_mentions_token(
        "Missing snapshot for mod/ugc_1234.mod (1234/abcdef123456)", "mod/ugc_123.mod"
    ) is False
    assert frozen_router._warning_mentions_token(
        "Missing snapshot for mod/ugc_123.mod (123/abcdef123456)", "mod/ugc_123.mod"
    ) is True

    _mock_paradox_status(monkeypatch)
    game, user, data, _exe, _roots = _setup_env(tmp_path)
    app, client = _make_client(game, user, data)
    state = app.state.codex
    monkeypatch.setattr(state, "start_background_reindex", lambda full=False: True)

    _create_playset(client, "cleanup", ["mod/ugc_111111111.mod"])
    assert client.post("/api/playsets/cleanup/finalize").status_code == 200

    def _refuse(*_a, **_k):
        raise playsets_router.ParadoxRunningError("Game started mid-apply")

    monkeypatch.setattr(playsets_router, "apply_playset_to_paradox", _refuse)
    res = client.post("/api/playsets/cleanup/apply", json={})
    assert res.status_code == 409
    assert list((user / "mod").glob("codex_frozen_*.mod")) == []


def test_frozen_mods_progress_endpoint_and_readiness_exemption(tmp_path: Path, monkeypatch):
    _mock_paradox_status(monkeypatch)
    game, user, data, _exe, _roots = _setup_env(tmp_path)
    app, client = _make_client(game, user, data)
    state = app.state.codex
    monkeypatch.setattr(state, "start_background_reindex", lambda full=False: True)

    idle = client.get("/api/frozen-mods/progress")
    assert idle.status_code == 200
    assert idle.json() == {
        "active": False,
        "slug": None,
        "done_mods": 0,
        "total_mods": 0,
        "done_bytes": 0,
        "total_bytes": 0,
        "current_mod": None,
    }

    # Exempt from _readiness_gate while indexing
    monkeypatch.setattr(state, "is_indexing", lambda: True)
    while_idx = client.get("/api/frozen-mods/progress")
    assert while_idx.status_code == 200
    assert while_idx.json()["active"] is False
    monkeypatch.setattr(state, "is_indexing", lambda: False)

    _create_playset(client, "prog", ["mod/ugc_111111111.mod", "mod/ugc_222222222.mod"])
    orig_freeze = frozen_router.freeze_version
    seen_snapshots: list[dict[str, Any]] = []

    def _spy_freeze(*args, on_progress=None, **kwargs):
        if on_progress is not None:
            on_progress(10, "common/test.txt")
        snap = client.get("/api/frozen-mods/progress").json()
        seen_snapshots.append(snap)
        return orig_freeze(*args, on_progress=on_progress, **kwargs)

    monkeypatch.setattr(frozen_router, "freeze_version", _spy_freeze)
    fin = client.post("/api/playsets/prog/finalize")
    assert fin.status_code == 200, fin.text
    assert len(seen_snapshots) == 2
    assert seen_snapshots[0]["active"] is True
    assert seen_snapshots[0]["slug"] == "prog"
    assert seen_snapshots[0]["total_mods"] == 2
    assert seen_snapshots[0]["done_mods"] == 0
    assert seen_snapshots[0]["current_mod"] == "Mod Alpha"
    assert seen_snapshots[0]["done_bytes"] >= 10
    assert seen_snapshots[1]["done_mods"] == 1
    assert seen_snapshots[1]["current_mod"] == "Mod Beta"

    after = client.get("/api/frozen-mods/progress").json()
    assert after["active"] is False
    assert after["slug"] is None
    assert after["done_mods"] == 0
    assert after["done_bytes"] == 0
    assert after["current_mod"] is None

    # Error path also resets progress to active=False
    _create_playset(client, "prog-err", ["mod/ugc_333333333.mod"])

    def _boom_freeze(*args, on_progress=None, **kwargs):
        if on_progress is not None:
            on_progress(5, "x.txt")
        raise FrozenModError("boom")

    monkeypatch.setattr(frozen_router, "freeze_version", _boom_freeze)
    err_res = client.post("/api/playsets/prog-err/finalize")
    assert err_res.status_code == 409
    after_err = client.get("/api/frozen-mods/progress").json()
    assert after_err["active"] is False
    assert after_err["slug"] is None
    assert after_err["done_bytes"] == 0


def test_steam_launch_force_override_bypasses_guard(tmp_path: Path, monkeypatch):
    _mock_paradox_status(monkeypatch)
    game, user, data, _exe, _roots = _setup_env(tmp_path)
    _app, client = _make_client(game, user, data)
    save_skipped_frozen_items(data, ["mod/ugc_111111111.mod"])

    opened_uris: list[str] = []
    if sys.platform == "win32":
        monkeypatch.setattr(os, "startfile", lambda uri: opened_uris.append(uri))
    else:
        import webbrowser

        monkeypatch.setattr(webbrowser, "open", lambda uri: opened_uris.append(uri) or True)

    blocked = client.post("/api/launch", json={"mode": "steam"})
    assert blocked.status_code == 409
    assert opened_uris == []

    forced = client.post("/api/launch", json={"mode": "steam", "force": True})
    assert forced.status_code == 200
    assert forced.json() == {"status": "launched", "mode": "steam"}
    assert len(opened_uris) == 1


def test_apply_and_resume_remove_unused_frozen_descriptors(tmp_path: Path, monkeypatch):
    _mock_paradox_status(monkeypatch)
    game, user, data, exe_path, _roots = _setup_env(tmp_path)
    app, client = _make_client(game, user, data)
    state = app.state.codex
    monkeypatch.setattr(state, "start_background_reindex", lambda full=False: True)

    mod_dir = user / "mod"
    patch_desc = mod_dir / "codex_patch_demo.mod"
    patch_desc.write_text('name="Demo Patch"\npath="mod/codex_patch_demo"\n', encoding="utf-8")
    notes_desc = mod_dir / "codex_frozen_notes.mod"
    notes_desc.write_text("do not delete me\n", encoding="utf-8")

    # Prepare pinned playsets: AB (pins A and B), A-only (pin A), and Live (no pins)
    _create_playset(client, "ab", ["mod/ugc_111111111.mod", "mod/ugc_222222222.mod"])
    assert client.post("/api/playsets/ab/finalize").status_code == 200
    ab_ps = state.store.get_playset("ab")
    pin_a = ab_ps.items[0].frozen_ref
    pin_b = ab_ps.items[1].frozen_ref
    assert pin_a and pin_b
    sk_a, dg_a = pin_a.split("/")
    sk_b, dg_b = pin_b.split("/")
    from stellaris_codex.frozen_refs import frozen_descriptor_filename

    frozen_a = mod_dir / frozen_descriptor_filename(sk_a, dg_a)
    frozen_b = mod_dir / frozen_descriptor_filename(sk_b, dg_b)

    _create_playset(client, "a-only", ["mod/ugc_111111111.mod"])
    assert client.post("/api/playsets/a-only/finalize").status_code == 200
    _create_playset(client, "live-only", ["mod/ugc_111111111.mod"])

    # 3. Apply AB -> both present; then A-only -> B removed, A stays
    assert client.post("/api/playsets/ab/apply", json={}).status_code == 200
    assert frozen_a.is_file() and frozen_b.is_file()
    assert client.post("/api/playsets/a-only/apply", json={}).status_code == 200
    assert frozen_a.is_file()
    assert not frozen_b.exists()

    # 4. Refused/failed apply deletes no file that was already there
    def _boom(*_a, **_k):
        raise playsets_router.ParadoxRunningError("Game started")

    orig_apply = playsets_router.apply_playset_to_paradox
    monkeypatch.setattr(playsets_router, "apply_playset_to_paradox", _boom)
    assert client.post("/api/playsets/live-only/apply", json={}).status_code == 409
    assert frozen_a.is_file()
    monkeypatch.setattr(playsets_router, "apply_playset_to_paradox", orig_apply)

    # 1. Apply playset without pins -> frozen file gone, snapshot stays in store
    assert client.post("/api/playsets/live-only/apply", json={}).status_code == 200
    assert not frozen_a.exists()
    assert not frozen_b.exists()
    assert (default_frozen_root(data) / sk_a / dg_a / "meta.json").is_file()
    assert (default_frozen_root(data) / sk_b / dg_b / "meta.json").is_file()

    # 7. ugc_*, codex_patch_*, and hand-made codex_frozen_notes.mod untouched
    assert (mod_dir / "ugc_111111111.mod").is_file()
    assert patch_desc.is_file()
    assert notes_desc.is_file()

    # 2. Apply pinned playset again -> file is back and dlc_load.json names it
    assert client.post("/api/playsets/ab/apply", json={}).status_code == 200
    assert frozen_a.is_file() and frozen_b.is_file()
    dlc = json.loads((user / "dlc_load.json").read_text(encoding="utf-8"))
    assert f"mod/{frozen_a.name}" in dlc["enabled_mods"]
    assert f"mod/{frozen_b.name}" in dlc["enabled_mods"]

    # 5. Campaign Resume with no pins removes unused frozen descriptors
    import subprocess as _sp

    exe_path.write_bytes(b"")
    monkeypatch.setattr(_sp, "Popen", lambda *_a, **_k: None)
    _write_sav(user, "emp_live", "s.sav", mod_names=["Mod Alpha"], mtime=7000.0)
    res_resume = client.post(
        "/api/saves/resume", json={"campaign_dir": "emp_live", "save_filename": "s.sav"}
    )
    assert res_resume.status_code == 200, res_resume.text
    assert not frozen_a.exists()
    assert not frozen_b.exists()
    assert notes_desc.is_file() and patch_desc.is_file()

    # 6. File that cannot be deleted emits warning and Apply still succeeds
    assert client.post("/api/playsets/ab/apply", json={}).status_code == 200
    assert frozen_a.is_file()
    real_unlink = Path.unlink

    def _deny_frozen_a(self: Path, missing_ok: bool = False) -> None:
        if self.name == frozen_a.name:
            raise PermissionError(5, "Access is denied")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", _deny_frozen_a)
    warn_res = client.post("/api/playsets/live-only/apply", json={})
    assert warn_res.status_code == 200, warn_res.text
    assert any(frozen_a.name in w and "may not load" in w for w in warn_res.json().get("warnings", []))
    assert frozen_a.is_file()
    assert not frozen_b.exists()
    assert exe_path.is_file()


def test_apply_ignores_unsubscribed_duplicate_launcher_rows(tmp_path: Path, monkeypatch):
    from stellaris_codex.playsets.paradox_sync import apply_playset_to_paradox

    user = tmp_path / "user"
    user.mkdir(parents=True)
    db_path = user / "launcher-v2.sqlite"
    con = sqlite3.connect(db_path)
    con.executescript(
        """
        CREATE TABLE playsets (id TEXT PRIMARY KEY, name TEXT, isActive INTEGER, loadOrder TEXT, createdOn INTEGER);
        CREATE TABLE mods (id TEXT PRIMARY KEY, gameRegistryId TEXT, status TEXT);
        CREATE TABLE playsets_mods (playsetId TEXT, modId TEXT, enabled INTEGER, position INTEGER);
        """
    )
    reg_id = "mod/codex_frozen_111111111_abcdef123456.mod"
    con.execute("INSERT INTO mods (id, gameRegistryId, status) VALUES (?, ?, ?)", ("old-row", reg_id, "unsubscribed"))
    con.commit()
    con.close()

    ps = Playset(
        slug="p",
        name="Pinned",
        source="manual",
        updated_at="2027-01-01T00:00:00Z",
        items=[PlaysetItem(type="mod", registry_id="mod/ugc_111111111.mod", enabled=True, frozen_ref="111111111/abcdef123456")],
    )
    _mock_paradox_status(monkeypatch)

    # 1. Only stale unsubscribed row -> treated as skipped so Update Launcher guard fires
    res1 = apply_playset_to_paradox(
        ps, user, frozen_descriptor_ids={"mod/ugc_111111111.mod": reg_id}
    )
    assert reg_id in res1["skipped_unregistered_mods"]

    # 2. Launcher rescans and creates a second ready_to_play row -> picks ready_to_play, not unsubscribed
    con = sqlite3.connect(db_path)
    con.execute("INSERT INTO mods (id, gameRegistryId, status) VALUES (?, ?, ?)", ("new-row", reg_id, "ready_to_play"))
    con.commit()
    con.close()

    res2 = apply_playset_to_paradox(
        ps, user, frozen_descriptor_ids={"mod/ugc_111111111.mod": reg_id}
    )
    assert res2["skipped_unregistered_mods"] == []
    con = sqlite3.connect(db_path)
    linked = [r[0] for r in con.execute("SELECT modId FROM playsets_mods WHERE enabled = 1").fetchall()]
    con.close()
    assert linked == ["new-row"]


def test_apply_keeps_mods_whose_only_launcher_row_is_not_ready(tmp_path: Path, monkeypatch):
    """A mod mid-update (status other than ``ready_to_play``/``unsubscribed``) stays linked."""
    from stellaris_codex.playsets.paradox_sync import apply_playset_to_paradox

    user = tmp_path / "user"
    user.mkdir(parents=True)
    db_path = user / "launcher-v2.sqlite"
    con = sqlite3.connect(db_path)
    con.executescript(
        """
        CREATE TABLE playsets (id TEXT PRIMARY KEY, name TEXT, isActive INTEGER, loadOrder TEXT, createdOn INTEGER);
        CREATE TABLE mods (id TEXT PRIMARY KEY, gameRegistryId TEXT, status TEXT);
        CREATE TABLE playsets_mods (playsetId TEXT, modId TEXT, enabled INTEGER, position INTEGER);
        """
    )
    reg_id = "mod/ugc_222222222.mod"
    con.execute(
        "INSERT INTO mods (id, gameRegistryId, status) VALUES (?, ?, ?)",
        ("updating-row", reg_id, "downloading"),
    )
    con.commit()
    con.close()

    ps = Playset(
        slug="p",
        name="Live",
        source="manual",
        updated_at="2027-01-01T00:00:00Z",
        items=[PlaysetItem(type="mod", registry_id=reg_id, enabled=True)],
    )
    _mock_paradox_status(monkeypatch)

    res = apply_playset_to_paradox(ps, user)
    assert res["skipped_unregistered_mods"] == []
    con = sqlite3.connect(db_path)
    linked = [r[0] for r in con.execute("SELECT modId FROM playsets_mods WHERE enabled = 1").fetchall()]
    con.close()
    assert linked == ["updating-row"]
