"""HTTP tests for the Backups window endpoints and the playset recycle bin."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from stellaris_codex import backups
from stellaris_codex.api.app import create_app
from stellaris_codex.cli import main as cli_main
from stellaris_codex.env import discover_paths
from stellaris_codex.model.types import StellarisPaths


def _env(tmp_path: Path) -> tuple[Path, Path, Path]:
    game, user, data = tmp_path / "game", tmp_path / "user", tmp_path / "data"
    game.mkdir(parents=True)
    (user / "mod").mkdir(parents=True)
    with closing(sqlite3.connect(user / "launcher-v2.sqlite")) as con:
        con.execute("CREATE TABLE mods (id TEXT PRIMARY KEY, gameRegistryId TEXT)")
        con.commit()
    (user / "dlc_load.json").write_text('{"enabled_mods": []}', encoding="utf-8")
    return game, user, data


def _client(tmp_path: Path, **kwargs):
    game, user, data = _env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data, **kwargs)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    return app, client, user, data


def test_creating_the_app_makes_no_backup(tmp_path: Path) -> None:
    _app, client, _user, data = _client(tmp_path)
    payload = client.get("/api/backups").json()
    assert payload["backups"] == []
    assert payload["first_run_backup"] is None
    assert payload["is_default"] is True
    assert payload["backup_dir"] == str(data / "backups")


def test_back_up_now_and_listing(tmp_path: Path) -> None:
    _app, client, _user, data = _client(tmp_path)
    res = client.post("/api/backups")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["backup"]["reason"] == "manual"
    assert Path(body["backup"]["path"], "stellaris-user", "launcher-v2.sqlite").is_file()
    assert [b["name"] for b in body["backups"]] == [body["backup"]["name"]]
    assert body["total_size"] > 0
    assert backups.load_settings(data)["last_manual_backup"]["path"] == body["backup"]["path"]


def test_backup_routes_answer_while_indexing(tmp_path: Path) -> None:
    app, client, _user, _data = _client(tmp_path, defer_index=True)
    app.state.codex.is_indexing = lambda: True
    assert client.get("/api/playsets").status_code == 503
    assert client.get("/api/backups").status_code == 200
    assert client.post("/api/backups").status_code == 200


def test_location_validation_and_effect(tmp_path: Path) -> None:
    _app, client, user, data = _client(tmp_path)
    for bad in (str(user), str(user / "mod"), "relative/path", "", str(data / "playsets")):
        if not bad:
            continue
        res = client.put("/api/backups/location", json={"path": bad})
        assert res.status_code == 400, bad

    ext = tmp_path / "external backups"
    res = client.put("/api/backups/location", json={"path": f'"{ext}"'})
    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["backup_dir"] == str(ext)
    assert payload["is_default"] is False
    assert payload["previous_backup_dir"] == str(data / "backups")

    made = client.post("/api/backups").json()["backup"]
    assert Path(made["path"]).parent == ext

    back = client.put("/api/backups/location", json={"path": None}).json()
    assert back["is_default"] is True
    assert "backup_dir" not in backups.load_settings(data)


def test_open_folder_is_loopback_only(tmp_path: Path, monkeypatch) -> None:
    from stellaris_codex.api.routers import backups as backups_router

    opened: list[Path] = []
    monkeypatch.setattr(backups_router, "_open_folder", opened.append)
    game, user, data = _env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(
        app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"}, client=("127.0.0.1", 50000)
    )
    assert client.post("/api/backups/open").status_code == 200
    assert opened == [data / "backups"]

    game, user, data2 = _env(tmp_path / "lan")
    lan_app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data2)
    lan = TestClient(
        lan_app,
        base_url="http://127.0.0.1:8765",
        headers={"X-Codex-Request": "1"},
        client=("192.168.1.20", 50000),
    )
    assert lan.post("/api/backups/open").status_code == 403
    assert len(opened) == 1


def test_deleting_a_playset_fills_the_recycle_bin(tmp_path: Path) -> None:
    _app, client, _user, data = _client(tmp_path)
    assert client.post("/api/playsets", json={"name": "Doomed", "slug": "doomed"}).status_code == 200
    res = client.delete("/api/playsets/doomed")
    assert res.status_code == 200, res.text
    recycled = Path(res.json()["recycled"])
    assert (recycled / "playsets" / "doomed.json").is_file()
    assert not (data / "playsets" / "doomed.json").exists()

    listing = client.get("/api/backups").json()["recycle_bin"]
    assert [e["playset_name"] for e in listing] == ["Doomed"]

    assert client.delete("/api/backups/recycle-bin/..%2F..%2Fplaysets").status_code in (400, 404, 405)
    assert client.delete("/api/backups/recycle-bin/not a codex entry").status_code == 400
    assert (data / "playsets").is_dir()
    assert client.delete("/api/backups/recycle-bin/20261229T101500123456Z_nope").status_code == 404
    entry = listing[0]["name"]
    assert client.delete(f"/api/backups/recycle-bin/{entry}").status_code == 200
    assert client.get("/api/backups").json()["recycle_bin"] == []

    client.post("/api/playsets", json={"name": "Again", "slug": "again"})
    client.delete("/api/playsets/again")
    res = client.delete("/api/backups/recycle-bin")
    assert res.status_code == 200 and res.json()["deleted_count"] == 1


def test_failed_recycle_copy_keeps_the_playset(tmp_path: Path, monkeypatch) -> None:
    _app, client, _user, data = _client(tmp_path)
    client.post("/api/playsets", json={"name": "Keep", "slug": "keep"})

    def fail(**_kwargs):
        raise OSError("backup drive unplugged")

    monkeypatch.setattr(backups, "recycle_playset", fail)
    res = client.delete("/api/playsets/keep")
    assert res.status_code == 500
    assert "was not deleted" in res.json()["detail"]
    assert (data / "playsets" / "keep.json").is_file()


def test_triage_failure_removes_the_unused_recycle_copy(tmp_path: Path, monkeypatch) -> None:
    app, client, _user, data = _client(tmp_path)
    client.post("/api/playsets", json={"name": "Stay", "slug": "stay"})

    def fail_delete(_slug: str) -> None:
        raise OSError("locked")

    monkeypatch.setattr(app.state.codex.triage_store, "delete_triage", fail_delete)
    assert client.delete("/api/playsets/stay").status_code == 500
    assert (data / "playsets" / "stay.json").is_file()
    assert client.get("/api/backups").json()["recycle_bin"] == []


def test_check_mode_makes_no_backup(tmp_path: Path, monkeypatch) -> None:
    import stellaris_codex.cli as cli

    calls: list[dict] = []
    # Replace the autouse stub with a spy, so this test fails if --check ever reaches the backup.
    monkeypatch.setattr(cli, "run_first_run_backup", lambda **kw: calls.append(kw) or {"status": "made", "path": ""})
    game, user, data = _env(tmp_path)
    rc = cli_main(["--check", "--game-dir", str(game), "--user-dir", str(user), "--data-root", str(data)])
    assert rc in (0, 1)
    assert calls == []
    rc = cli_main(["--validate", "--game-dir", str(game), "--user-dir", str(user), "--data-root", str(data)])
    assert calls == []
    assert not (data / "backups").exists() or backups.list_backups(data / "backups") == []
    assert "first_run_backup" not in backups.load_settings(data)


def test_server_path_runs_first_run_backup_before_create_app(tmp_path: Path, monkeypatch) -> None:
    import stellaris_codex.cli as cli

    game, user, data = _env(tmp_path)
    order: list[str] = []

    def fake_backup(**kwargs):
        order.append("backup")
        assert kwargs["user_dir"] == user
        return {"status": "made", "path": str(data / "backups" / "x")}

    class _StopError(Exception):
        pass

    def fake_create_app(**_kwargs):
        order.append("create_app")
        raise _StopError

    monkeypatch.setattr(cli, "run_first_run_backup", fake_backup)
    monkeypatch.setattr(cli, "create_app", fake_create_app)
    try:
        cli_main(["--no-open", "--game-dir", str(game), "--user-dir", str(user), "--data-root", str(data)])
    except _StopError:
        pass
    assert order == ["backup", "create_app"]


def test_read_only_state_refuses_changes(tmp_path: Path) -> None:
    from stellaris_codex.api.state import CodexState

    game, user, data = _env(tmp_path)
    app = create_app(paths=StellarisPaths(game_dir=game, user_dir=user, workshop_dir=None), data_root=data)
    app.state.codex.read_only = True
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    assert client.post("/api/backups").status_code == 403
    assert client.put("/api/backups/location", json={"path": str(tmp_path / "x")}).status_code == 403
    assert isinstance(app.state.codex, CodexState)


def test_unavailable_folder_does_not_report_first_backup_missing(tmp_path: Path) -> None:
    app, client, _user, data = _client(tmp_path)
    blocker = tmp_path / "a-file"
    blocker.write_text("x", encoding="utf-8")
    backups.save_settings(
        data,
        {"backup_dir": str(blocker / "share"), "first_run_backup": {"path": str(blocker / "share" / "x_first-run")}},
    )
    payload = client.get("/api/backups").json()
    assert payload["location_notice"]
    assert payload["first_backup_missing"] is False


def test_manual_backup_in_an_earlier_folder_keeps_the_missing_notice_away(tmp_path: Path) -> None:
    import shutil

    _app, client, user, data = _client(tmp_path)
    first = backups.run_first_run_backup(data_root=data, user_dir=user)
    shutil.rmtree(first["path"])
    assert client.get("/api/backups").json()["first_backup_missing"] is True

    manual = client.post("/api/backups").json()["backup"]["path"]
    moved = client.put("/api/backups/location", json={"path": str(tmp_path / "new folder")}).json()
    assert moved["backups"] == []
    assert moved["first_backup_missing"] is False

    # With that backup gone too, there is no known backup left, so the notice is right again.
    shutil.rmtree(manual)
    assert client.get("/api/backups").json()["first_backup_missing"] is True


def test_first_run_outcome_is_reported(tmp_path: Path) -> None:
    game, user, data = _env(tmp_path)
    db = user / "launcher-v2.sqlite"
    good = db.read_bytes()
    db.write_bytes(b"not a database" * 20)
    backups.run_first_run_backup(data_root=data, user_dir=user)
    db.write_bytes(good)  # Codex itself can't start with a damaged database, so the app gets a good one
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    outcome = client.get("/api/backups").json()["first_run_outcome"]
    assert outcome["status"] == "failed"
    assert "launcher-v2.sqlite" in outcome["error"]

    db.write_bytes(b"not a database" * 20)
    res = client.post("/api/backups")
    assert res.status_code == 500
    assert "launcher-v2.sqlite" in res.json()["detail"]


def test_tray_open_backup_folder_creates_it_and_never_raises(tmp_path: Path, monkeypatch) -> None:
    from stellaris_codex import tray

    opened: list[Path] = []
    monkeypatch.setattr(tray, "_open_path", opened.append)
    data = tmp_path / "data"
    tray.open_backup_folder(data)
    assert opened == [data / "backups"]
    assert (data / "backups").is_dir()

    def broken(_path: Path) -> None:
        raise FileNotFoundError("gone")

    monkeypatch.setattr(tray, "_open_path", broken)
    tray.open_backup_folder(data)  # logged, not raised
