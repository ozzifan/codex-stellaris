"""Tests for stellaris_codex.backups: first-run and manual backups, folder rules, recycle bin."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest

from stellaris_codex import backups


def _make_user_dir(tmp_path: Path, *, wal: bool = False) -> Path:
    user = tmp_path / "user"
    (user / "mod").mkdir(parents=True)
    with closing(sqlite3.connect(user / "launcher-v2.sqlite")) as con:
        if wal:
            con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE mods (id TEXT PRIMARY KEY, gameRegistryId TEXT)")
        con.execute("INSERT INTO mods VALUES ('m-1', 'mod/ugc_1.mod')")
        con.commit()
    (user / "dlc_load.json").write_text('{"enabled_mods": [], "disabled_dlcs": []}', encoding="utf-8")
    (user / "mod" / "ugc_1.mod").write_text('name="One"\n', encoding="utf-8")
    (user / "mod" / "local.mod").write_text('name="Local"\n', encoding="utf-8")
    return user


def _make_data_root(tmp_path: Path) -> Path:
    data = tmp_path / "data"
    (data / "playsets" / ".snapshots" / "main").mkdir(parents=True)
    (data / "playsets" / ".triage").mkdir()
    (data / "playsets" / "main.json").write_text(
        json.dumps({"slug": "main", "name": "Main", "items": [{"type": "mod", "registry_id": "mod/ugc_1.mod"}]}),
        encoding="utf-8",
    )
    (data / "playsets" / ".snapshots" / "main" / "snap1.json").write_text("{}", encoding="utf-8")
    (data / "playsets" / ".triage" / "main.json").write_text("{}", encoding="utf-8")
    (data / "mod_records.json").write_text("{}", encoding="utf-8")
    return data


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------- first-run backup


def test_first_run_makes_exactly_one_backup(tmp_path: Path) -> None:
    user, data = _make_user_dir(tmp_path), _make_data_root(tmp_path)
    db_before = _digest(user / "launcher-v2.sqlite")

    first = backups.run_first_run_backup(data_root=data, user_dir=user)
    assert first["status"] == "made"
    folder = Path(first["path"])
    assert folder.parent == data / "backups"
    assert folder.name.endswith("_first-run")

    for rel in (
        "stellaris-user/launcher-v2.sqlite",
        "stellaris-user/dlc_load.json",
        "stellaris-user/mod/ugc_1.mod",
        "stellaris-user/mod/local.mod",
        "codex/playsets/main.json",
        "codex/playsets/.snapshots/main/snap1.json",
        "codex/playsets/.triage/main.json",
        "codex/mod_records.json",
        "README.txt",
        "manifest.json",
    ):
        assert (folder / rel).is_file(), rel

    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["reason"] == "first-run"
    assert "codex/campaign_records.json" in manifest["missing"]
    by_path = {f["path"]: f for f in manifest["files"]}
    assert by_path["stellaris-user/dlc_load.json"]["sha256"] == _digest(user / "dlc_load.json")
    with closing(sqlite3.connect(folder / "stellaris-user" / "launcher-v2.sqlite")) as con:
        assert con.execute("SELECT gameRegistryId FROM mods").fetchall() == [("mod/ugc_1.mod",)]

    # The originals are untouched.
    assert _digest(user / "launcher-v2.sqlite") == db_before
    assert sorted(p.name for p in user.iterdir()) == ["dlc_load.json", "launcher-v2.sqlite", "mod"]

    second = backups.run_first_run_backup(data_root=data, user_dir=user)
    assert second["status"] == "already-recorded"
    assert len(backups.list_backups(data / "backups")) == 1


def test_failed_first_run_is_not_recorded_and_retried(tmp_path: Path, monkeypatch) -> None:
    user, data = _make_user_dir(tmp_path), _make_data_root(tmp_path)

    def boom(**_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(backups, "make_backup", boom)
    result = backups.run_first_run_backup(data_root=data, user_dir=user)
    assert result["status"] == "failed"
    assert "first_run_backup" not in backups.load_settings(data)

    monkeypatch.undo()
    assert backups.run_first_run_backup(data_root=data, user_dir=user)["status"] == "made"


def test_no_user_dir_skips_without_recording(tmp_path: Path) -> None:
    data = _make_data_root(tmp_path)
    assert backups.run_first_run_backup(data_root=data, user_dir=None)["status"] == "skipped-no-user-dir"
    assert backups.run_first_run_backup(data_root=data, user_dir=tmp_path / "missing")["status"] == (
        "skipped-no-user-dir"
    )
    assert backups.load_settings(data) == {}
    assert not (data / "backups").exists() or backups.list_backups(data / "backups") == []


def test_existing_first_run_folder_found_when_settings_lost(tmp_path: Path) -> None:
    user, data = _make_user_dir(tmp_path), _make_data_root(tmp_path)
    made = backups.run_first_run_backup(data_root=data, user_dir=user)
    backups.settings_path(data).unlink()

    again = backups.run_first_run_backup(data_root=data, user_dir=user)
    assert again == {"status": "found-existing", "path": made["path"]}
    assert backups.load_settings(data)["first_run_backup"]["path"] == made["path"]
    assert len(backups.list_backups(data / "backups")) == 1


def test_clearing_cache_does_not_trigger_second_backup(tmp_path: Path) -> None:
    user, data = _make_user_dir(tmp_path), _make_data_root(tmp_path)
    (data / ".stellariscodex_cache").mkdir()
    (data / ".stellariscodex_cache" / "active_playset.json").write_text("{}", encoding="utf-8")
    backups.run_first_run_backup(data_root=data, user_dir=user)
    import shutil

    shutil.rmtree(data / ".stellariscodex_cache")
    assert backups.run_first_run_backup(data_root=data, user_dir=user)["status"] == "already-recorded"


def test_missing_first_backup_is_flagged_and_cleared_by_manual_backup(tmp_path: Path) -> None:
    import shutil

    user, data = _make_user_dir(tmp_path), _make_data_root(tmp_path)
    made = backups.run_first_run_backup(data_root=data, user_dir=user)
    shutil.rmtree(made["path"])

    settings = backups.load_settings(data)
    assert backups.first_backup_missing(settings, backups.list_backups(data / "backups"))
    # Not remade automatically.
    assert backups.run_first_run_backup(data_root=data, user_dir=user)["status"] == "already-recorded"
    assert backups.list_backups(data / "backups") == []

    backups.make_backup(data_root=data, user_dir=user, backup_dir=data / "backups", reason="manual")
    assert not backups.first_backup_missing(settings, backups.list_backups(data / "backups"))


def test_same_folder_sees_through_relative_paths(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert backups.same_folder(Path("data") / "backups", tmp_path / "data" / "backups")
    assert not backups.same_folder(Path("data") / "backups", tmp_path / "data" / "other")


# ---------------------------------------------------------------- copying details


def test_wal_database_copy_includes_committed_rows_and_keeps_source(tmp_path: Path) -> None:
    user, data = _make_user_dir(tmp_path, wal=True), _make_data_root(tmp_path)
    db = user / "launcher-v2.sqlite"
    holder = sqlite3.connect(db)
    try:
        holder.execute("PRAGMA wal_autocheckpoint=0")
        holder.execute("INSERT INTO mods VALUES ('m-2', 'mod/ugc_2.mod')")
        holder.commit()
        assert (user / "launcher-v2.sqlite-wal").stat().st_size > 0
        main_before = _digest(db)

        info = backups.make_backup(data_root=data, user_dir=user, backup_dir=data / "backups", reason="manual")
        copy = Path(info["path"]) / "stellaris-user" / "launcher-v2.sqlite"
        with closing(sqlite3.connect(copy)) as con:
            rows = sorted(r[0] for r in con.execute("SELECT gameRegistryId FROM mods"))
        assert rows == ["mod/ugc_1.mod", "mod/ugc_2.mod"]
        assert _digest(db) == main_before  # the main database file is not written
    finally:
        holder.close()
    # SQLite's own -wal/-shm working files are the only extra names that may appear.
    assert {p.name for p in user.iterdir()} <= {
        "dlc_load.json",
        "launcher-v2.sqlite",
        "launcher-v2.sqlite-wal",
        "launcher-v2.sqlite-shm",
        "mod",
    }


def test_readonly_uri_handles_odd_characters(tmp_path: Path) -> None:
    # "?" can't be in a Windows folder name; "#", "%" and spaces can, and all would break a raw URI.
    odd = tmp_path / ("odd #folder 100%" if sys.platform == "win32" else "we?ird #folder 100%")
    odd.mkdir()
    with closing(sqlite3.connect(odd / "launcher-v2.sqlite")) as con:
        con.execute("CREATE TABLE t (x)")
        con.commit()
    backups.copy_sqlite_readonly(odd / "launcher-v2.sqlite", tmp_path / "copy.sqlite")
    with closing(sqlite3.connect(tmp_path / "copy.sqlite")) as con:
        assert con.execute("SELECT name FROM sqlite_master").fetchall() == [("t",)]


def test_unc_uri_has_empty_authority() -> None:
    uri = backups._sqlite_ro_uri(Path("//server/share/user/launcher-v2.sqlite"))
    if sys.platform == "win32":
        assert uri.startswith("file:////server/share/")
    assert uri.endswith("?mode=ro")


def test_same_name_collisions_get_suffix(tmp_path: Path, monkeypatch) -> None:
    user, data = _make_user_dir(tmp_path), _make_data_root(tmp_path)
    monkeypatch.setattr(backups, "utc_stamp", lambda now=None: "20261229T101500123456Z")
    a = backups.make_backup(data_root=data, user_dir=user, backup_dir=data / "backups", reason="manual")
    b = backups.make_backup(data_root=data, user_dir=user, backup_dir=data / "backups", reason="manual")
    assert a["name"] == "20261229T101500123456Z_manual"
    assert b["name"] == "20261229T101500123456Z_manual-2"
    assert [x["name"] for x in backups.list_backups(data / "backups")] == [b["name"], a["name"]]


def test_failed_backup_leaves_nothing_behind(tmp_path: Path, monkeypatch) -> None:
    user, data = _make_user_dir(tmp_path), _make_data_root(tmp_path)

    def broken_readme(*_a, **_k):
        raise OSError("no space")

    monkeypatch.setattr(backups, "_write_readme", broken_readme)
    with pytest.raises(OSError):
        backups.make_backup(data_root=data, user_dir=user, backup_dir=data / "backups", reason="manual")
    assert list((data / "backups").iterdir()) == []


def test_partial_cleanup_only_touches_codex_names(tmp_path: Path) -> None:
    root = tmp_path / "backups"
    root.mkdir()
    stale = root / "20261229T101500123456Z_manual.partial"
    fresh = root / "20261229T101600123456Z_manual-2.partial"
    foreign = root / "holiday-photos.partial"
    for d in (stale, fresh, foreign):
        d.mkdir()
    old = time.time() - 7200
    os.utime(stale, (old, old))
    os.utime(foreign, (old, old))

    removed = backups.cleanup_partials(root)
    assert removed == [stale]
    assert fresh.is_dir() and foreign.is_dir()
    assert backups.list_backups(root) == []


# ---------------------------------------------------------------- backup folder rules


def test_normalize_location_strips_quotes_and_expands(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CODEX_TEST_DIR", str(tmp_path))
    assert backups.normalize_location(f'"{tmp_path / "a"}"') == tmp_path / "a"
    assert backups.normalize_location(f"'{tmp_path / 'b'}'  ") == tmp_path / "b"
    assert backups.normalize_location("%CODEX_TEST_DIR%/c") == tmp_path / "c"
    assert backups.normalize_location("$CODEX_TEST_DIR/d") == tmp_path / "d"
    assert backups.normalize_location("~/x") == Path(os.path.normpath(Path.home() / "x"))
    with pytest.raises(backups.BackupLocationError, match="not a full path"):
        backups.normalize_location("relative/folder")
    with pytest.raises(backups.BackupLocationError):
        backups.normalize_location('  ""  ')


def test_location_rules_refuse_user_folder_playsets_and_workshop_store(tmp_path: Path) -> None:
    user, data = _make_user_dir(tmp_path), _make_data_root(tmp_path)
    for bad in (user, user / "mod", user / "mod" / "deeper", data / "playsets", data / "backups" / "workshop_sync"):
        with pytest.raises(backups.BackupLocationError):
            backups.validate_location(str(bad), data_root=data, user_dir=user)
    ok = backups.validate_location(str(tmp_path / "elsewhere"), data_root=data, user_dir=user)
    assert ok.is_dir()
    assert list(ok.iterdir()) == []  # the probe file is gone
    assert backups.validate_location(str(data / "backups"), data_root=data, user_dir=user) == data / "backups"


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="POSIX permissions, non-root")
def test_unwritable_location_is_refused(tmp_path: Path) -> None:
    data = _make_data_root(tmp_path)
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        with pytest.raises(backups.BackupLocationError, match="can't write"):
            backups.validate_location(str(locked), data_root=data, user_dir=None)
    finally:
        locked.chmod(0o700)


def test_unusable_saved_folder_falls_back_to_default(tmp_path: Path) -> None:
    user, data = _make_user_dir(tmp_path), _make_data_root(tmp_path)
    blocker = tmp_path / "a-file"
    blocker.write_text("x", encoding="utf-8")
    folder, notice = backups.resolve_backup_dir(data, {"backup_dir": str(blocker / "sub")}, user)
    assert folder == data / "backups"
    assert notice and "can't be used" in notice
    folder, notice = backups.resolve_backup_dir(data, {"backup_dir": str(tmp_path / "ext")}, user)
    assert folder == tmp_path / "ext" and notice is None


# ---------------------------------------------------------------- recycle bin


def test_recycle_playset_and_delete_entries(tmp_path: Path) -> None:
    data = _make_data_root(tmp_path)
    bdir = data / "backups"
    entry = backups.recycle_playset(
        playsets_dir=data / "playsets", slug="main", backup_dir=bdir, name="Main", mod_count=1
    )
    folder = Path(entry["path"])
    assert folder.parent == bdir / "recycle-bin"
    assert (folder / "playsets" / "main.json").is_file()
    assert (folder / "playsets" / ".snapshots" / "main" / "snap1.json").is_file()
    assert (folder / "playsets" / ".triage" / "main.json").is_file()
    listed = backups.list_recycle_bin(bdir)
    assert [(e["name"], e["playset_name"], e["mod_count"]) for e in listed] == [(entry["name"], "Main", 1)]
    # The originals are still there; deleting them is the caller's job.
    assert (data / "playsets" / "main.json").is_file()

    for bad in ("..", "../playsets", "recycle-bin", str(folder), "20261229T101500123456Z_x/../y"):
        with pytest.raises(ValueError):
            backups.delete_recycle_entry(bdir, bad)
    with pytest.raises(KeyError):
        backups.delete_recycle_entry(bdir, "20261229T101500123456Z_not-there")

    backups.delete_recycle_entry(bdir, entry["name"])
    assert backups.list_recycle_bin(bdir) == []

    for _ in range(2):
        backups.recycle_playset(playsets_dir=data / "playsets", slug="main", backup_dir=bdir, name="Main", mod_count=1)
    (bdir / "recycle-bin" / "keep-me").mkdir()
    assert backups.empty_recycle_bin(bdir) == 2
    assert [p.name for p in (bdir / "recycle-bin").iterdir()] == ["keep-me"]


def test_unreadable_launcher_database_fails_and_is_retried(tmp_path: Path) -> None:
    user, data = _make_user_dir(tmp_path), _make_data_root(tmp_path)
    good = (user / "launcher-v2.sqlite").read_bytes()
    (user / "launcher-v2.sqlite").write_bytes(b"this is not a database at all" * 10)

    result = backups.run_first_run_backup(data_root=data, user_dir=user)
    assert result["status"] == "failed"
    assert "launcher-v2.sqlite" in result["error"]
    assert backups.first_run_outcome(data)["status"] == "failed"
    assert "first_run_backup" not in backups.load_settings(data)
    assert backups.list_backups(data / "backups") == []
    assert [p.name for p in (data / "backups").iterdir()] == []  # no partial folder left

    (user / "launcher-v2.sqlite").write_bytes(good)
    assert backups.run_first_run_backup(data_root=data, user_dir=user)["status"] == "made"
    assert backups.first_run_outcome(data)["status"] == "made"


def test_recorded_first_run_does_not_touch_the_backup_folder(tmp_path: Path, monkeypatch) -> None:
    user, data = _make_user_dir(tmp_path), _make_data_root(tmp_path)
    backups.run_first_run_backup(data_root=data, user_dir=user)

    def slow_share(*_a, **_k):
        raise AssertionError("the backup folder was touched")

    monkeypatch.setattr(backups, "resolve_backup_dir", slow_share)
    monkeypatch.setattr(backups, "list_backups", slow_share)
    monkeypatch.setattr(backups, "cleanup_partials", slow_share)
    assert backups.run_first_run_backup(data_root=data, user_dir=user)["status"] == "already-recorded"


def test_cache_folder_is_refused(tmp_path: Path) -> None:
    data = _make_data_root(tmp_path)
    with pytest.raises(backups.BackupLocationError, match="cache"):
        backups.validate_location(str(data / ".stellariscodex_cache" / "b"), data_root=data, user_dir=None)


def test_update_settings_keeps_other_keys(tmp_path: Path) -> None:
    data = _make_data_root(tmp_path)
    backups.save_settings(data, {"backup_dir": "/x", "first_run_backup": {"path": "/y"}})
    backups.update_settings(data, lambda st: st.__setitem__("last_manual_backup", {"path": "/z"}))
    assert set(backups.load_settings(data)) == {"backup_dir", "first_run_backup", "last_manual_backup"}


def test_recycle_playset_retries_temporary_permission_error(tmp_path: Path, monkeypatch) -> None:
    data = _make_data_root(tmp_path)
    bdir = data / "backups"
    real_rename, calls = Path.rename, []

    def rename(self: Path, target: Path) -> Path:
        calls.append(self)
        if len(calls) <= 2:
            raise PermissionError(5, "Access is denied")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    monkeypatch.setattr("time.sleep", lambda s: None)

    entry = backups.recycle_playset(
        playsets_dir=data / "playsets", slug="main", backup_dir=bdir, name="Main", mod_count=1
    )
    folder = Path(entry["path"])
    assert len(calls) == 3
    assert (folder / "playsets" / "main.json").is_file()
    assert not any(p.name.endswith(".partial") for p in (bdir / "recycle-bin").iterdir())


def test_recycle_playset_permanent_permission_error_cleans_partial(tmp_path: Path, monkeypatch) -> None:
    data = _make_data_root(tmp_path)
    bdir = data / "backups"
    calls: list[Path] = []

    def rename(self: Path, target: Path) -> Path:
        calls.append(self)
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr(Path, "rename", rename)
    monkeypatch.setattr("time.sleep", lambda s: None)

    with pytest.raises(PermissionError):
        backups.recycle_playset(
            playsets_dir=data / "playsets", slug="main", backup_dir=bdir, name="Main", mod_count=1
        )
    assert len(calls) == 10
    assert (data / "playsets" / "main.json").is_file()
    assert not any(p.name.endswith(".partial") for p in (bdir / "recycle-bin").iterdir())


def test_recycle_playset_file_exists_not_retried_uses_suffix(tmp_path: Path, monkeypatch) -> None:
    data = _make_data_root(tmp_path)
    bdir = data / "backups"
    real_rename, calls = Path.rename, []

    def rename(self: Path, target: Path) -> Path:
        calls.append((self, target))
        if len(calls) == 1:
            raise FileExistsError(17, "File exists")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    monkeypatch.setattr("time.sleep", lambda s: None)

    entry = backups.recycle_playset(
        playsets_dir=data / "playsets", slug="main", backup_dir=bdir, name="Main", mod_count=1
    )
    assert len(calls) == 2
    assert Path(entry["path"]).name.endswith("-2")
    assert (Path(entry["path"]) / "playsets" / "main.json").is_file()


def test_backup_copies_optional_tracked_patches_when_present_only(tmp_path: Path) -> None:
    user, data = _make_user_dir(tmp_path), _make_data_root(tmp_path)

    absent = backups.make_backup(data_root=data, user_dir=user, backup_dir=data / "backups", reason="manual")
    absent_dir = Path(absent["path"])
    assert not (absent_dir / "codex" / "tracked_patches.json").exists()
    assert not (absent_dir / "codex" / "tracked_patches").exists()
    assert "codex/tracked_patches.json" not in absent["missing"]
    assert "codex/tracked_patches/" not in absent["missing"]

    (data / "tracked_patches.json").write_text('{"format_version": 1, "patches": {}}', encoding="utf-8")
    (data / "tracked_patches" / "ext-1").mkdir(parents=True)
    (data / "tracked_patches" / "ext-1" / "e1.txt").write_text("baseline\n", encoding="utf-8")

    present = backups.make_backup(data_root=data, user_dir=user, backup_dir=data / "backups", reason="manual")
    present_dir = Path(present["path"])
    assert (present_dir / "codex" / "tracked_patches.json").is_file()
    assert (present_dir / "codex" / "tracked_patches" / "ext-1" / "e1.txt").read_text(encoding="utf-8") == (
        "baseline\n"
    )
    assert "codex/tracked_patches.json" not in present["missing"]
