from __future__ import annotations

import json
import os
import sqlite3
import sys
import zipfile
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from stellaris_codex.api.app import create_app
from stellaris_codex.env import discover_paths
from stellaris_codex.playsets import saves as saves_mod
from stellaris_codex.playsets.paradox_sync import SchemaMismatchError
from stellaris_codex.playsets.saves import (
    CAMPAIGN_RECORDS_FILENAME,
    CampaignRecordsData,
    LastAppliedRecord,
)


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
        VALUES ('m-1', 'mod/ugc_111111111.mod');
        INSERT INTO playsets_mods (playsetId, modId, enabled, position)
        VALUES ('ps-1', 'm-1', 1, 0);
        """
    )
    con.commit()
    con.close()


def _write_sav(
    user_dir: Path,
    campaign_dir: str,
    save_filename: str,
    *,
    empire_name: str,
    in_game_date: str = "2201.01.01",
    version: str = "Corona Borealis v4.6.2",
    mod_names: list[str] | tuple[str, ...] = (),
    mtime: float = 1000.0,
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


def _setup_env(tmp_path: Path, *, with_exe: bool = False, with_sqlite: bool = True) -> tuple[Path, Path, Path, Path]:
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
    for wid, name in [("111111111", "Mod Alpha"), ("222222222", "Mod Beta"), ("333333333", "Mod Gamma")]:
        mod_root = tmp_path / "ws" / wid
        (mod_root / "common" / "buildings").mkdir(parents=True)
        (user / "mod" / f"ugc_{wid}.mod").write_text(
            f'name="{name}"\npath="{mod_root.as_posix()}"\nremote_file_id="{wid}"\nsupported_version="v4.6.*"\n',
            encoding="utf-8",
        )

    (user / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": ["mod/ugc_111111111.mod"]}),
        encoding="utf-8",
    )
    if with_sqlite:
        _create_sqlite_db(user)
    return game, user, data, exe_path


def _mock_paradox_idle(monkeypatch) -> None:
    def idle() -> dict[str, bool]:
        return {"stellaris_running": False, "launcher_running": False, "blocked_apply": False}

    monkeypatch.setattr("stellaris_codex.api.app.get_paradox_process_status", idle)
    monkeypatch.setattr("stellaris_codex.playsets.paradox_sync.get_paradox_process_status", idle)
    monkeypatch.setattr("stellaris_codex.patch.deploy.get_paradox_process_status", idle)


def _snapshot_tree(root: Path) -> dict[str, tuple[int, bytes | None]]:
    snap: dict[str, tuple[int, bytes | None]] = {}
    if not root.exists():
        return snap
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        st = p.stat()
        snap[rel] = (st.st_mtime_ns, p.read_bytes() if p.is_file() else None)
    return snap


def test_apply_stat_filters_older_save_runs_outside_lock_and_records_last_applied(
    tmp_path: Path, monkeypatch
):
    game, user, data, _ = _setup_env(tmp_path)
    _mock_paradox_idle(monkeypatch)

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    state = app.state.codex

    # Seed last_applied at t=1000 using the active playset slug
    active_slug = state.active_slug
    assert active_slug is not None
    state.campaign_store.save(
        CampaignRecordsData(
            last_applied=LastAppliedRecord(
                playset_slug=active_slug,
                applied_at=1000.0,
                enabled_mod_ids=["mod/ugc_111111111.mod"],
                mod_names={"mod/ugc_111111111.mod": "Mod Alpha"},
            )
        )
    )

    _write_sav(user, "older_camp", "old.sav", empire_name="Old", mod_names=["Mod Alpha"], mtime=500.0)
    _write_sav(
        user,
        "newer_mismatch",
        "new.sav",
        empire_name="New",
        mod_names=["Mod Beta"],
        mtime=1500.0,
    )

    opened: list[tuple[str, bool]] = []
    orig_read = saves_mod.read_save_meta

    def spy_read(sav_path: Path, campaign_dir: str, save_filename: str):
        # Verify state._lock is NOT held by the current thread during scan
        acquired = state._lock.acquire(blocking=False)
        try:
            opened.append((campaign_dir, acquired))
        finally:
            if acquired:
                state._lock.release()
        return orig_read(sav_path, campaign_dir, save_filename)

    monkeypatch.setattr(saves_mod, "read_save_meta", spy_read)

    resp = client.post(f"/api/playsets/{active_slug}/apply")
    assert resp.status_code == 200
    assert opened == [("newer_mismatch", True)]

    loaded = state.campaign_store.load()
    assert loaded.last_applied is not None
    assert loaded.last_applied.playset_slug == active_slug
    assert loaded.last_applied.mod_names == {"mod/ugc_111111111.mod": "Mod Alpha"}


def test_get_campaigns_zero_disk_writes_and_fields(tmp_path: Path):
    game, user, data, _ = _setup_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    # Place corrupt campaign_records.json and a stale .tmp file
    (data / CAMPAIGN_RECORDS_FILENAME).write_text("{broken json", encoding="utf-8")
    (data / f".{CAMPAIGN_RECORDS_FILENAME}.stale.tmp").write_text("stale", encoding="utf-8")

    _write_sav(
        user,
        "camp_current",
        "autosave_2202.01.01.sav",
        empire_name="Current Empire",
        version="Corona Borealis v4.6.2",
        mod_names=["Mod Alpha"],
        mtime=2000.0,
    )
    _write_sav(
        user,
        "camp_old_ver",
        "save_2200.01.01.sav",
        empire_name="Old Version Empire",
        version="Cygnus v4.5.4",
        mod_names=["Mod Alpha", "Mod Beta"],
        mtime=1500.0,
    )
    (user / "continue_game.json").write_text(
        json.dumps(
            {
                "title": "save games/camp_current/autosave_2202.01.01",
                "desc": "Current Empire",
                "date": "2202.01.01",
            }
        ),
        encoding="utf-8",
    )

    data_before = _snapshot_tree(data)
    user_before = _snapshot_tree(user)

    resp = client.get("/api/saves/campaigns", params={"limit": 8})
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["campaigns"]) == 2
    assert any("corrupt" in w.lower() for w in body["warnings"])

    c0, c1 = body["campaigns"]
    assert c0["campaign_dir"] == "camp_current"
    assert c0["is_continue_target"] is True
    assert c0["version_mismatch"] is False
    assert c0["mod_count"] == 1

    assert c1["campaign_dir"] == "camp_old_ver"
    assert c1["is_continue_target"] is False
    assert c1["version_mismatch"] is True
    assert c1["mod_count"] == 2

    assert _snapshot_tree(data) == data_before
    assert _snapshot_tree(user) == user_before


def test_restore_main_untouched_422_zero_mods_and_rollback(tmp_path: Path, monkeypatch):
    game, user, data, _ = _setup_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    state = app.state.codex

    # Seed triage note on active playset to verify sidecar copy on restore
    main_slug = state.active_slug
    assert main_slug is not None
    state.triage_store.accept_conflicts(main_slug, {"fp-1": {"note": "ok"}})

    # 1. Zero installed mods for a modded save -> 422
    _write_sav(
        user,
        "camp_missing_all",
        "miss.sav",
        empire_name="Missing All",
        mod_names=["Nonexistent Mod 1", "Nonexistent Mod 2"],
        mtime=3000.0,
    )
    r422 = client.post(
        "/api/saves/restore",
        json={"campaign_dir": "camp_missing_all", "save_filename": "miss.sav"},
    )
    assert r422.status_code == 422

    # 2. Genuinely mod-less save is allowed
    _write_sav(
        user,
        "camp_vanilla",
        "van.sav",
        empire_name="Vanilla Run",
        mod_names=[],
        mtime=2500.0,
    )
    r_van = client.post(
        "/api/saves/restore",
        json={"campaign_dir": "camp_vanilla", "save_filename": "van.sav"},
    )
    assert r_van.status_code == 200
    assert r_van.json()["enabled_count"] == 0

    # Re-activate main playset
    client.post(f"/api/playsets/{main_slug}/activate")
    default_before = client.get(f"/api/playsets/{main_slug}").json()["items"]

    # 3. Rollback on error during new campaign playset creation
    _write_sav(
        user,
        "camp_boom",
        "boom.sav",
        empire_name="Boom Empire",
        mod_names=["Mod Beta", "Mod Gamma"],
        mtime=4000.0,
    )
    def boom(*_args, **_kwargs):
        raise RuntimeError("enforce boom")

    monkeypatch.setattr("stellaris_codex.api.routers.saves.enforce_links_and_save", boom)
    try:
        r_boom = client.post(
            "/api/saves/restore",
            json={"campaign_dir": "camp_boom", "save_filename": "boom.sav"},
        )
        assert r_boom.status_code == 500
    except RuntimeError:
        pass
    assert state.active_slug == main_slug
    assert not any(ps.source == "campaign" and "boom" in ps.slug for ps in state.store.list_playsets())

    monkeypatch.undo()

    # 4. Normal sav_fallback restore leaves main playset untouched and copies triage sidecar
    r_ok = client.post(
        "/api/saves/restore",
        json={"campaign_dir": "camp_boom", "save_filename": "boom.sav"},
    )
    assert r_ok.status_code == 200
    new_slug = r_ok.json()["active_slug"]
    assert r_ok.json()["match_kind"] == "sav_fallback"
    assert new_slug != main_slug
    assert client.get(f"/api/playsets/{main_slug}").json()["items"] == default_before
    copied = state.triage_store.accepted_conflicts_map(new_slug)
    assert "fp-1" in copied
    assert copied["fp-1"]["note"] == "ok"


def test_restore_resume_own_campaign_playset_drift_reuses_same_slug(tmp_path: Path):
    game, user, data, _ = _setup_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    # Initial sav_fallback creates a campaign playset
    _write_sav(
        user,
        "camp_drift",
        "d1.sav",
        empire_name="Drift Empire",
        mod_names=["Mod Beta", "Mod Gamma"],
        mtime=1000.0,
    )
    r1 = client.post(
        "/api/saves/restore",
        json={"campaign_dir": "camp_drift", "save_filename": "d1.sav"},
    )
    assert r1.status_code == 200
    first_slug = r1.json()["active_slug"]

    # Resume own campaign playset while still matching -> recorded_playset, keeps same slug
    r2 = client.post(
        "/api/saves/restore",
        json={"campaign_dir": "camp_drift", "save_filename": "d1.sav"},
    )
    assert r2.status_code == 200
    assert r2.json()["match_kind"] == "recorded_playset"
    assert r2.json()["active_slug"] == first_slug

    # Drift save mods externally -> sav_fallback, MUST reuse the same campaign playset slug
    _write_sav(
        user,
        "camp_drift",
        "d2.sav",
        empire_name="Drift Empire",
        mod_names=["Mod Alpha", "Mod Gamma"],
        mtime=2000.0,
    )
    r3 = client.post(
        "/api/saves/restore",
        json={"campaign_dir": "camp_drift", "save_filename": "d2.sav"},
    )
    assert r3.status_code == 200
    assert r3.json()["match_kind"] == "sav_fallback"
    assert r3.json()["active_slug"] == first_slug


def test_resume_preflight_blocks_and_partial_failures(tmp_path: Path, monkeypatch):
    game, user, data, exe_path = _setup_env(tmp_path, with_exe=True)
    _mock_paradox_idle(monkeypatch)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    state = app.state.codex

    _write_sav(
        user,
        "camp_r",
        "r1.sav",
        empire_name="Resume Empire",
        mod_names=["Mod Alpha"],
        mtime=1000.0,
    )
    cg_path = user / "continue_game.json"
    orig_cg = b'{"title":"original","desc":"Orig","date":"2200.01.01"}'
    cg_path.write_bytes(orig_cg)

    # 403 read_only
    state.read_only = True
    assert (
        client.post("/api/saves/resume", json={"campaign_dir": "camp_r", "save_filename": "r1.sav"}).status_code
        == 403
    )
    state.read_only = False

    # 404 missing save
    assert (
        client.post("/api/saves/resume", json={"campaign_dir": "camp_r", "save_filename": "missing.sav"}).status_code
        == 404
    )

    # 404 missing exe
    exe_path.unlink()
    assert (
        client.post("/api/saves/resume", json={"campaign_dir": "camp_r", "save_filename": "r1.sav"}).status_code
        == 404
    )
    exe_path.write_bytes(b"fake-exe")

    # 409 blocked_apply pre-flight
    monkeypatch.setattr(
        "stellaris_codex.api.app.get_paradox_process_status",
        lambda: {"stellaris_running": True, "launcher_running": False, "blocked_apply": True},
    )
    assert (
        client.post("/api/saves/resume", json={"campaign_dir": "camp_r", "save_filename": "r1.sav"}).status_code
        == 409
    )
    assert cg_path.read_bytes() == orig_cg

    # Process re-check immediately before writing continue_game.json -> 409 partial state
    calls = {"n": 0}

    def flip_running() -> dict[str, bool]:
        calls["n"] += 1
        running = calls["n"] >= 3
        return {"stellaris_running": running, "launcher_running": False, "blocked_apply": running}

    monkeypatch.setattr("stellaris_codex.api.app.get_paradox_process_status", flip_running)
    monkeypatch.setattr("stellaris_codex.playsets.paradox_sync.get_paradox_process_status", flip_running)
    r_recheck = client.post("/api/saves/resume", json={"campaign_dir": "camp_r", "save_filename": "r1.sav"})
    assert r_recheck.status_code == 409
    assert "continue_game.json was not updated" in r_recheck.json()["detail"]
    assert cg_path.read_bytes() == orig_cg

    # Popen failure restores previous continue_game.json bytes
    _mock_paradox_idle(monkeypatch)

    def fail_popen(*_args, **_kwargs):
        raise OSError("spawn failed")

    monkeypatch.setattr("stellaris_codex.api.routers.saves.subprocess.Popen", fail_popen)
    r_popen = client.post("/api/saves/resume", json={"campaign_dir": "camp_r", "save_filename": "r1.sav"})
    assert r_popen.status_code == 500
    assert "Stellaris was not launched" in r_popen.json()["detail"]
    assert cg_path.read_bytes() == orig_cg

    # Apply SchemaMismatchError -> 422 with partial state message
    def fail_schema(*_args, **_kwargs):
        raise SchemaMismatchError("schema drift")

    monkeypatch.setattr("stellaris_codex.api.routers.saves.apply_playset_to_paradox", fail_schema)
    r_schema = client.post("/api/saves/resume", json={"campaign_dir": "camp_r", "save_filename": "r1.sav"})
    assert r_schema.status_code == 422
    assert "Paradox Launcher files were not updated" in r_schema.json()["detail"]

    # Apply sqlite3.Error -> 500 with partial state message
    def fail_sqlite(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("stellaris_codex.api.routers.saves.apply_playset_to_paradox", fail_sqlite)
    r_sql = client.post("/api/saves/resume", json={"campaign_dir": "camp_r", "save_filename": "r1.sav"})
    assert r_sql.status_code == 500
    assert "Paradox Launcher files were not updated" in r_sql.json()["detail"]


def test_resume_happy_path_best_effort_record_and_xy_under_a_resume_z_edit_a(
    tmp_path: Path, monkeypatch
):
    game, user, data, exe_path = _setup_env(tmp_path, with_exe=True)
    _mock_paradox_idle(monkeypatch)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    state = app.state.codex

    # Create playset A (Alpha + Beta) and playset Z (Gamma)
    client.post("/api/playsets", json={"name": "Playset A", "slug": "playset-a"})
    client.put(
        "/api/playsets/playset-a",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111111111.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_222222222.mod", "enabled": True},
            ]
        },
    )
    client.post("/api/playsets", json={"name": "Playset Z", "slug": "playset-z"})
    client.put(
        "/api/playsets/playset-z",
        json={"items": [{"type": "mod", "registry_id": "mod/ugc_333333333.mod", "enabled": True}]},
    )

    # Seed last_applied = playset A at t=1000
    state.campaign_store.save(
        CampaignRecordsData(
            last_applied=LastAppliedRecord(
                playset_slug="playset-a",
                applied_at=1000.0,
                enabled_mod_ids=["mod/ugc_111111111.mod", "mod/ugc_222222222.mod"],
                mod_names={"mod/ugc_111111111.mod": "Mod Alpha", "mod/ugc_222222222.mod": "Mod Beta"},
            )
        )
    )

    # Play X and Y under A (after t=1000)
    _write_sav(
        user, "camp_x", "x.sav", empire_name="Empire X", mod_names=["Mod Alpha", "Mod Beta"], mtime=1100.0
    )
    _write_sav(
        user, "camp_y", "y.sav", empire_name="Empire Y", mod_names=["Mod Alpha", "Mod Beta"], mtime=1200.0
    )
    _write_sav(user, "camp_z", "z.sav", empire_name="Empire Z", mod_names=["Mod Gamma"], mtime=900.0)

    popen_calls: list[tuple[list[str], str]] = []

    def fake_popen(cmd: list[str], cwd: str | None = None):
        popen_calls.append((list(cmd), cwd or ""))
        return object()

    monkeypatch.setattr("stellaris_codex.api.routers.saves.subprocess.Popen", fake_popen)

    # Resume Z -> auto-links X and Y to A before switching last_applied to Z
    r_z = client.post("/api/saves/resume", json={"campaign_dir": "camp_z", "save_filename": "z.sav"})
    assert r_z.status_code == 200
    assert r_z.json()["launched"] is True
    assert popen_calls == [([str(exe_path), "--continuelastsave"], str(game))]

    # Edit A -> X and Y must now resolve as recorded_order
    client.put(
        "/api/playsets/playset-a",
        json={"items": [{"type": "mod", "registry_id": "mod/ugc_111111111.mod", "enabled": True}]},
    )
    listed = client.get("/api/saves/campaigns", params={"limit": 10}).json()["campaigns"]
    by_dir = {c["campaign_dir"]: c for c in listed}
    assert by_dir["camp_x"]["match_kind"] == "recorded_order"
    assert by_dir["camp_y"]["match_kind"] == "recorded_order"

    # Best-effort record write error must NOT turn a successful launch into 500
    def fail_save(_data: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(state.campaign_store, "save", fail_save)
    r_warn = client.post("/api/saves/resume", json={"campaign_dir": "camp_z", "save_filename": "z.sav"})
    assert r_warn.status_code == 200
    assert r_warn.json()["launched"] is True
    assert any("campaign records" in w.lower() for w in r_warn.json()["warnings"])


def test_restore_reuse_branch_rollback_on_enforce_failure(tmp_path: Path, monkeypatch):
    game, user, data, _ = _setup_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    state = app.state.codex
    main_slug = state.active_slug
    assert main_slug is not None

    # Create campaign playset first
    _write_sav(
        user,
        "camp_reuse_rb",
        "s1.sav",
        empire_name="Reuse RB",
        mod_names=["Mod Beta"],
        mtime=1000.0,
    )
    r1 = client.post(
        "/api/saves/restore",
        json={"campaign_dir": "camp_reuse_rb", "save_filename": "s1.sav"},
    )
    assert r1.status_code == 200
    camp_slug = r1.json()["active_slug"]
    orig_items = client.get(f"/api/playsets/{camp_slug}").json()["items"]

    # Switch back to main playset, then drift the campaign save so restore hits the reuse branch
    client.post(f"/api/playsets/{main_slug}/activate")
    _write_sav(
        user,
        "camp_reuse_rb",
        "s2.sav",
        empire_name="Reuse RB",
        mod_names=["Mod Alpha", "Mod Gamma"],
        mtime=2000.0,
    )

    def boom(*_args, **_kwargs):
        raise RuntimeError("reuse enforce boom")

    monkeypatch.setattr("stellaris_codex.api.routers.saves.enforce_links_and_save", boom)
    try:
        r_fail = client.post(
            "/api/saves/restore",
            json={"campaign_dir": "camp_reuse_rb", "save_filename": "s2.sav"},
        )
        assert r_fail.status_code == 500
    except RuntimeError:
        pass

    assert state.active_slug == main_slug
    assert client.get(f"/api/playsets/{camp_slug}").json()["items"] == orig_items


def test_restore_create_branch_rollback_on_save_active_slug_failure(tmp_path: Path, monkeypatch):
    game, user, data, _ = _setup_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    state = app.state.codex
    main_slug = state.active_slug
    assert main_slug is not None
    state.triage_store.accept_conflicts(main_slug, {"fp-create-rb": {"note": "keep"}})

    _write_sav(
        user,
        "camp_create_slug_rb",
        "c1.sav",
        empire_name="Create Slug RB",
        mod_names=["Mod Beta", "Mod Gamma"],
        mtime=2000.0,
    )

    orig_save_active = state._save_active_slug
    calls = {"n": 0}

    def fail_first_save_active(slug: str | None) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("active slug write boom")
        orig_save_active(slug)

    monkeypatch.setattr(state, "_save_active_slug", fail_first_save_active)
    try:
        r_fail = client.post(
            "/api/saves/restore",
            json={"campaign_dir": "camp_create_slug_rb", "save_filename": "c1.sav"},
        )
        assert r_fail.status_code == 500
    except RuntimeError:
        pass

    assert state.active_slug == main_slug
    assert not any(
        ps.source == "campaign" and "create-slug-rb" in ps.slug
        for ps in state.store.list_playsets()
    )
    assert state.triage_store.accepted_conflicts_map("campaign-camp-create-slug-rb") == {}
    triage_files = list(data.rglob("*create-slug-rb*"))
    assert triage_files == []
