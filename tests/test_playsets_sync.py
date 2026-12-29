import json
import sqlite3
from pathlib import Path

import pytest

from stellaris_codex.model.types import ModDescriptor, Playset, PlaysetItem
from stellaris_codex.playsets.paradox_sync import (
    ParadoxRunningError,
    LauncherDatabaseError,
    SchemaMismatchError,
    apply_playset_to_paradox,
    find_launcher_playset,
    has_unapplied_changes,
    import_from_dlc_load,
    import_from_sqlite,
    list_sqlite_playsets,
)
from stellaris_codex.playsets.store import PlaysetStore, validate_slug


def _init_mock_sqlite(db_path: Path) -> None:
    con = sqlite3.connect(db_path)
    con.executescript(
        """
        CREATE TABLE playsets (id CHAR(36) PRIMARY KEY, name TEXT, isActive BOOLEAN, loadOrder TEXT, createdOn INTEGER NOT NULL);
        CREATE TABLE mods (id CHAR(36) PRIMARY KEY, gameRegistryId TEXT, displayName TEXT);
        CREATE TABLE playsets_mods (playsetId CHAR(36), modId CHAR(36), enabled BOOLEAN, position INTEGER);
        INSERT INTO mods VALUES ('m1', 'mod/ugc_100.mod', 'Mod One'), ('m2', 'mod/ugc_200.mod', 'Mod Two');
        INSERT INTO playsets VALUES ('p1', 'Old', 1, NULL, 1700000000000);
        INSERT INTO playsets_mods VALUES ('p1', 'm1', 1, 0);
        """
    )
    con.commit()
    con.close()


def test_slug_validation_and_json_roundtrip(tmp_path: Path):
    for bad in ["../evil", "a/b", "a\\b", "has space", "", "UpperCase", "-leading-dash"]:
        with pytest.raises(ValueError):
            validate_slug(bad)

    assert validate_slug("main-pack_01") == "main-pack_01"

    store = PlaysetStore(tmp_path / "playsets")
    ps = Playset(
        "main-pack",
        "Main Pack",
        "manual",
        "2026-12-13T00:00:00Z",
        [
            PlaysetItem(type="separator", id="s1", title="Core"),
            PlaysetItem(type="mod", registry_id="mod/ugc_100.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/local_only.mod", enabled=True),
        ],
    )
    store.save_playset(ps)
    loaded = store.get_playset("main-pack")
    assert loaded.name == "Main Pack"
    assert len(loaded.items) == 3
    assert len(store.list_playsets()) == 1

    exported, warnings = store.export_paradox_json(
        ps,
        {"mod/ugc_100.mod": ("100", "Mod One"), "mod/local_only.mod": (None, "Local")},
    )
    assert exported["game"] == "stellaris"
    assert exported["name"] == "Main Pack"
    assert len(exported["mods"]) == 1 and exported["mods"][0]["steamId"] == "100"
    assert len(warnings) == 1

    reimported = store.import_paradox_json(
        exported,
        slug="reimported-pack",
        descriptors={"mod/ugc_100.mod": ModDescriptor(registry_id="mod/ugc_100.mod", name="Mod One", remote_file_id="100")},
    )
    assert reimported.slug == "reimported-pack"
    assert [i.registry_id for i in reimported.items] == ["mod/ugc_100.mod"]

    assert store.delete_playset("main-pack") is True
    assert store.delete_playset("main-pack") is False


def test_apply_to_paradox_sqlite_epoch_ms_and_schema_guard(tmp_path: Path, monkeypatch):
    user_dir = tmp_path / "user"
    user_dir.mkdir()
    (user_dir / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": ["dlc/x.dlc"], "enabled_mods": []}),
        encoding="utf-8",
    )
    _init_mock_sqlite(user_dir / "launcher-v2.sqlite")

    ps = Playset(
        "custom",
        "Custom Pack",
        "manual",
        "2026-12-13T00:00:00Z",
        [
            PlaysetItem(type="separator", id="s1", title="Top"),
            PlaysetItem(type="mod", registry_id="mod/ugc_200.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/ugc_100.mod", enabled=False),
        ],
    )
    assert has_unapplied_changes(ps, user_dir) is True

    monkeypatch.setattr(
        "stellaris_codex.playsets.paradox_sync.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )
    apply_playset_to_paradox(ps, user_dir)

    assert has_unapplied_changes(ps, user_dir) is False
    assert (user_dir / "dlc_load.json.codex.orig.bak").exists()
    assert (user_dir / "launcher-v2.sqlite.codex.orig.bak").exists()
    assert any(p.name != "dlc_load.json.codex.orig.bak" for p in user_dir.glob("dlc_load.json.codex.*.bak"))
    assert any(p.name != "launcher-v2.sqlite.codex.orig.bak" for p in user_dir.glob("launcher-v2.sqlite.codex.*.bak"))
    dlc = json.loads((user_dir / "dlc_load.json").read_text(encoding="utf-8"))
    assert dlc["enabled_mods"] == ["mod/ugc_200.mod"]
    assert dlc["disabled_dlcs"] == ["dlc/x.dlc"]

    con = sqlite3.connect(user_dir / "launcher-v2.sqlite")
    row = con.execute("SELECT name, isActive, loadOrder, createdOn FROM playsets WHERE name='Custom Pack'").fetchone()
    assert row[1] == 1 and row[2] == "custom" and isinstance(row[3], int) and row[3] > 1_000_000_000_000
    pm = con.execute(
        "SELECT modId, enabled, position FROM playsets_mods WHERE playsetId=(SELECT id FROM playsets WHERE name='Custom Pack') ORDER BY position"
    ).fetchall()
    assert pm == [("m2", 1, 0), ("m1", 0, 1)]
    con.close()

    # Import helpers
    listed = list_sqlite_playsets(user_dir)
    assert any(p["name"] == "Custom Pack" and p["is_active"] for p in listed)
    imported_sql = import_from_sqlite(user_dir)
    assert imported_sql.name == "Custom Pack"
    assert [(i.registry_id, i.enabled) for i in imported_sql.items] == [
        ("mod/ugc_200.mod", True),
        ("mod/ugc_100.mod", False),
    ]
    imported_dlc = import_from_dlc_load(user_dir)
    assert [i.registry_id for i in imported_dlc.items] == ["mod/ugc_200.mod"]

    # Running process guard -> ParadoxRunningError
    monkeypatch.setattr(
        "stellaris_codex.playsets.paradox_sync.get_paradox_process_status",
        lambda: {"stellaris_running": True, "launcher_running": False, "blocked_apply": True},
    )
    with pytest.raises(ParadoxRunningError):
        apply_playset_to_paradox(ps, user_dir)

    # Schema guard -> SchemaMismatchError (before modifying files)
    con = sqlite3.connect(user_dir / "launcher-v2.sqlite")
    con.execute("DROP TABLE playsets_mods")
    con.execute("CREATE TABLE playsets_mods (playsetId CHAR(36), modId CHAR(36))")
    con.commit()
    con.close()
    monkeypatch.setattr(
        "stellaris_codex.playsets.paradox_sync.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )
    with pytest.raises(SchemaMismatchError):
        apply_playset_to_paradox(ps, user_dir)


def test_apply_preserves_existing_created_on_and_reports_unregistered_mods(tmp_path: Path, monkeypatch):
    user_dir = tmp_path / "user"
    user_dir.mkdir()
    (user_dir / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": []}),
        encoding="utf-8",
    )
    _init_mock_sqlite(user_dir / "launcher-v2.sqlite")

    monkeypatch.setattr(
        "stellaris_codex.playsets.paradox_sync.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )

    ps = Playset(
        "old",
        "Old",
        "manual",
        "2026-12-14T00:00:00Z",
        [
            PlaysetItem(type="mod", registry_id="mod/ugc_100.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/codex_patch_x.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/codex_patch_disabled.mod", enabled=False),
        ],
    )
    result = apply_playset_to_paradox(ps, user_dir, launcher_playset_id="p1")
    assert result["skipped_unregistered_mods"] == [
        "mod/codex_patch_x.mod",
        "mod/codex_patch_disabled.mod",
    ]

    con = sqlite3.connect(user_dir / "launcher-v2.sqlite")
    row = con.execute("SELECT isActive, loadOrder, createdOn FROM playsets WHERE name='Old'").fetchone()
    con.close()
    assert row == (1, "custom", 1700000000000)


def test_c3_sqlite_failure_does_not_modify_dlc_load(tmp_path: Path, monkeypatch):
    user_dir = tmp_path / "user"
    user_dir.mkdir()
    orig_dlc = {"disabled_dlcs": [], "enabled_mods": ["mod/ugc_100.mod"]}
    (user_dir / "dlc_load.json").write_text(json.dumps(orig_dlc), encoding="utf-8")

    con = sqlite3.connect(user_dir / "launcher-v2.sqlite")
    con.executescript(
        """
        CREATE TABLE playsets (id CHAR(36) PRIMARY KEY, name TEXT, isActive BOOLEAN, loadOrder TEXT, createdOn INTEGER NOT NULL, requiredExtra TEXT NOT NULL);
        CREATE TABLE mods (id CHAR(36) PRIMARY KEY, gameRegistryId TEXT, displayName TEXT);
        CREATE TABLE playsets_mods (playsetId CHAR(36), modId CHAR(36), enabled BOOLEAN, position INTEGER);
        """
    )
    con.commit()
    con.close()

    monkeypatch.setattr(
        "stellaris_codex.playsets.paradox_sync.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )
    ps = Playset("new-ps", "New Pack", "manual", "2026-12-15T00:00:00Z", [PlaysetItem(type="mod", registry_id="mod/ugc_200.mod", enabled=True)])
    with pytest.raises(sqlite3.IntegrityError):
        apply_playset_to_paradox(ps, user_dir)

    # dlc_load.json must remain untouched on SQLite failure
    assert json.loads((user_dir / "dlc_load.json").read_text(encoding="utf-8")) == orig_dlc


@pytest.mark.parametrize("previous", [b'{"disabled_dlcs": [],\r\n "enabled_mods": ["mod/ugc_100.mod"]}', None])
def test_failed_commit_puts_dlc_load_back(tmp_path: Path, monkeypatch, previous: bytes | None):
    db_path = tmp_path / "launcher-v2.sqlite"
    dlc_path = tmp_path / "dlc_load.json"
    _init_mock_sqlite(db_path)
    if previous is not None:
        dlc_path.write_bytes(previous)
    real_connect = sqlite3.connect
    monkeypatch.setattr(
        "stellaris_codex.playsets.paradox_sync.sqlite3.connect",
        lambda *args, **kwargs: real_connect(*args, **{"timeout": 0.05, **kwargs}),
    )
    ps = Playset("new-ps", "New Pack", "manual", "", [PlaysetItem(type="mod", registry_id="mod/ugc_200.mod", enabled=True)])

    # An open read lets every step succeed except the COMMIT.
    reader = real_connect(db_path, isolation_level=None)
    try:
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM playsets").fetchall()
        with pytest.raises(LauncherDatabaseError, match="locked") as info:
            apply_playset_to_paradox(ps, tmp_path, force_check_processes=False)
        assert isinstance(info.value.__cause__, sqlite3.OperationalError)
        assert (dlc_path.read_bytes() if dlc_path.exists() else None) == previous
        assert reader.execute("SELECT id, name, isActive FROM playsets").fetchall() == [("p1", "Old", 1)]
    finally:
        reader.close()

    assert apply_playset_to_paradox(ps, tmp_path, force_check_processes=False)["applied"]
    assert json.loads(dlc_path.read_text(encoding="utf-8"))["enabled_mods"] == ["mod/ugc_200.mod"]


def test_c4_orig_backup_never_overwritten_and_wal_sqlite_backed_up(tmp_path: Path, monkeypatch):
    user_dir = tmp_path / "user"
    user_dir.mkdir()
    orig_dlc = {"disabled_dlcs": [], "enabled_mods": ["mod/orig.mod"]}
    (user_dir / "dlc_load.json").write_text(json.dumps(orig_dlc), encoding="utf-8")
    _init_mock_sqlite(user_dir / "launcher-v2.sqlite")

    # Enable WAL and insert uncommitted-checkpoint row so WAL file has data
    con = sqlite3.connect(user_dir / "launcher-v2.sqlite")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("INSERT INTO mods VALUES ('m3', 'mod/ugc_300.mod', 'Mod Three')")
    con.commit()
    con.close()

    monkeypatch.setattr(
        "stellaris_codex.playsets.paradox_sync.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )

    ps1 = Playset("p1", "Pack 1", "manual", "2026-12-15T00:00:00Z", [PlaysetItem(type="mod", registry_id="mod/ugc_100.mod", enabled=True)])
    ps2 = Playset("p2", "Pack 2", "manual", "2026-12-15T00:00:00Z", [PlaysetItem(type="mod", registry_id="mod/ugc_200.mod", enabled=True)])
    apply_playset_to_paradox(ps1, user_dir)
    apply_playset_to_paradox(ps2, user_dir)

    # .codex.orig.bak must still hold the original pre-apply state
    assert json.loads((user_dir / "dlc_load.json.codex.orig.bak").read_text(encoding="utf-8")) == orig_dlc
    # SQLite backup must include m3 from WAL
    bak_con = sqlite3.connect(user_dir / "launcher-v2.sqlite.codex.orig.bak")
    m3 = bak_con.execute("SELECT gameRegistryId FROM mods WHERE id='m3'").fetchone()
    bak_con.close()
    assert m3 == ("mod/ugc_300.mod",)


def test_h2_process_guard_detects_proton_and_fails_closed(monkeypatch):
    import os
    from types import SimpleNamespace
    from stellaris_codex.playsets.paradox_sync import get_paradox_process_status

    # N3: folder args ending in 'Stellaris' and our own PID must NOT trigger false positives
    benign_procs = [
        SimpleNamespace(
            pid=os.getpid(),
            info={"pid": os.getpid(), "name": "stellaris", "cmdline": ["stellaris"]},
        ),
        SimpleNamespace(
            pid=99991,
            info={
                "pid": 99991,
                "name": "python.exe",
                "cmdline": [
                    "C:\\Python313\\python.exe",
                    "-m",
                    "stellaris_codex",
                    "--user-dir",
                    "C:\\Users\\me\\Documents\\Paradox Interactive\\Stellaris",
                    "--game-dir",
                    "D:\\Steam\\steamapps\\common\\Stellaris",
                ],
            },
        ),
        SimpleNamespace(
            pid=99992,
            info={
                "pid": 99992,
                "name": "reaper",
                "cmdline": [
                    "/home/deck/.local/share/Steam/ubuntu12_32/reaper",
                    "--",
                    "/home/deck/.local/share/Paradox Interactive/Stellaris",
                ],
            },
        ),
    ]
    monkeypatch.setattr("stellaris_codex.playsets.paradox_sync.psutil.process_iter", lambda attrs: iter(benign_procs))
    st_benign = get_paradox_process_status()
    assert st_benign["stellaris_running"] is False
    assert st_benign["launcher_running"] is False
    assert st_benign["blocked_apply"] is False

    # Proton / Wine cmdline detection (.exe under wine64-preloader)
    fake_procs = [
        SimpleNamespace(
            pid=99993,
            info={"pid": 99993, "name": "wine64-preloader", "cmdline": ["wine64-preloader", "Z:\\games\\Stellaris\\stellaris.exe", "-gdpr"]},
        ),
    ]
    monkeypatch.setattr("stellaris_codex.playsets.paradox_sync.psutil.process_iter", lambda attrs: iter(fake_procs))
    st = get_paradox_process_status()
    assert st["stellaris_running"] is True
    assert st["blocked_apply"] is True

    # Fail closed on process_iter error
    def _boom(attrs):
        raise RuntimeError("procfs unavailable")

    monkeypatch.setattr("stellaris_codex.playsets.paradox_sync.psutil.process_iter", _boom)
    st_err = get_paradox_process_status()
    assert st_err["blocked_apply"] is True
    assert st_err.get("check_failed") is True


def test_m14_snapshot_coalescing_uses_fixed_burst_window(tmp_path: Path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from stellaris_codex.playsets import store as store_mod

    store = PlaysetStore(tmp_path / "playsets")
    base_time = datetime(2026, 12, 15, 0, 0, 0, tzinfo=timezone.utc)

    class _FakeDateTime(datetime):
        current = base_time

        @classmethod
        def now(cls, tz=None):
            return cls.current

    monkeypatch.setattr(store_mod, "datetime", _FakeDateTime)

    ps = Playset("burst", "Burst", "manual", "2026-12-15T00:00:00Z", [PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True)])
    store.save_playset(ps)

    # First edit at +0s creates snapshot #1
    ps.items[0].enabled = False
    store.save_playset(ps)
    # Second edit at +6s coalesces into snapshot #1 (preserving original created_at at +0s)
    _FakeDateTime.current = base_time + timedelta(seconds=6)
    ps.items[0].enabled = True
    store.save_playset(ps)
    assert len(store.list_snapshots("burst")) == 1

    # Third edit at +12s (> 10s from burst start +0s, even though 6s after previous edit) creates snapshot #2
    _FakeDateTime.current = base_time + timedelta(seconds=12)
    ps.items[0].enabled = False
    store.save_playset(ps)
    assert len(store.list_snapshots("burst")) == 2




def _idle_launcher(monkeypatch) -> None:
    monkeypatch.setattr(
        "stellaris_codex.playsets.paradox_sync.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )


@pytest.mark.parametrize("name", ["dlc_load.json", "launcher-v2.sqlite"])
def test_failed_first_backup_leaves_no_partial_original(tmp_path: Path, monkeypatch, name: str):
    _idle_launcher(monkeypatch)
    (tmp_path / "dlc_load.json").write_text("{}", encoding="utf-8")
    if name.endswith(".sqlite"):
        _init_mock_sqlite(tmp_path / name)

    def _partial(_src, dst):
        Path(dst).write_bytes(b"partial")
        raise OSError("disk full")

    target = "_backup_sqlite_file" if name.endswith(".sqlite") else "shutil.copy2"
    monkeypatch.setattr(f"stellaris_codex.playsets.paradox_sync.{target}", _partial)
    ps = Playset("p", "P", "manual", "2026-12-14T00:00:00Z", [])
    with pytest.raises(OSError, match="disk full"):
        apply_playset_to_paradox(ps, tmp_path)
    assert list(tmp_path.glob(f"{name}.codex.orig.bak*")) == []

    monkeypatch.undo()
    _idle_launcher(monkeypatch)
    original = (tmp_path / "dlc_load.json").read_bytes()
    apply_playset_to_paradox(ps, tmp_path)
    assert (tmp_path / "dlc_load.json.codex.orig.bak").read_bytes() == original


@pytest.mark.parametrize("content", ["{ not json", "[]", '{"disabled_dlcs": null}'])
def test_apply_warns_when_disabled_dlcs_could_not_be_read(tmp_path: Path, monkeypatch, content: str):
    _idle_launcher(monkeypatch)
    dlc = tmp_path / "dlc_load.json"
    dlc.write_text(content, encoding="utf-8")
    ps = Playset("p", "P", "manual", "2026-12-14T00:00:00Z", [])
    first = apply_playset_to_paradox(ps, tmp_path)
    assert len(first["warnings"]) == 1 and "dlc_load.json" in first["warnings"][0]
    assert apply_playset_to_paradox(ps, tmp_path)["warnings"] == []


def _launcher_playset(slug: str, name: str, launcher_id: str | None = None) -> Playset:
    return Playset(
        slug,
        name,
        "manual",
        "2026-12-26T00:00:00Z",
        [PlaysetItem(type="mod", registry_id="mod/ugc_200.mod", enabled=True)],
        launcher_playset_id=launcher_id,
    )


def test_launcher_id_round_trips_and_ignores_bad_values(tmp_path: Path):
    store = PlaysetStore(tmp_path / "playsets")
    path = store.save_playset(_launcher_playset("a", "A", "p1"))
    assert store.get_playset("a").launcher_playset_id == "p1"

    raw = json.loads(path.read_text(encoding="utf-8"))
    for bad in (5, [], "", None):
        path.write_text(json.dumps({**raw, "launcher_playset_id": bad}), encoding="utf-8")
        assert store.get_playset("a").launcher_playset_id is None
    del raw["launcher_playset_id"]
    path.write_text(json.dumps(raw), encoding="utf-8")
    assert store.get_playset("a").launcher_playset_id is None


def test_restore_snapshot_keeps_launcher_id(tmp_path: Path):
    store = PlaysetStore(tmp_path / "playsets")
    store.save_playset(_launcher_playset("a", "A"))
    snap = store.create_snapshot("a", reason="manual")
    store.save_playset(_launcher_playset("a", "A", "p1"))
    assert store.restore_snapshot("a", snap.snapshot_id).launcher_playset_id == "p1"
    assert store.get_playset("a").launcher_playset_id == "p1"


def test_claimed_launcher_ids_skips_self_and_damaged_files(tmp_path: Path):
    store = PlaysetStore(tmp_path / "playsets")
    store.save_playset(_launcher_playset("a", "A", "p1"))
    store.save_playset(_launcher_playset("b", "B", "p2"))
    store.save_playset(_launcher_playset("c", "C"))
    (store.root / "broken.json").write_text('{"launcher_playset_id": "p3"', encoding="utf-8")
    assert store.claimed_launcher_ids("a") == {"p2"}


def test_import_from_sqlite_fills_in_the_launcher_id(tmp_path: Path):
    _init_mock_sqlite(tmp_path / "launcher-v2.sqlite")
    assert import_from_sqlite(tmp_path).launcher_playset_id == "p1"


def _launcher_db(user_dir: Path, *inserts: str, removal_columns: bool = True) -> Path:
    """The mock launcher database ('p1' is "Old", holding mod m1) plus extra rows."""
    db = user_dir / "launcher-v2.sqlite"
    _init_mock_sqlite(db)
    con = sqlite3.connect(db)
    if removal_columns:
        con.execute("ALTER TABLE playsets ADD COLUMN isRemoved BOOLEAN NOT NULL DEFAULT false")
        con.execute("ALTER TABLE playsets ADD COLUMN state TEXT NOT NULL DEFAULT 'private'")
    for sql in inserts:
        con.execute(sql)
    con.commit()
    con.close()
    return db


def _rows(db: Path, query: str) -> list[tuple]:
    con = sqlite3.connect(db)
    try:
        return con.execute(query).fetchall()
    finally:
        con.close()


@pytest.fixture
def paradox_idle(monkeypatch):
    monkeypatch.setattr(
        "stellaris_codex.playsets.paradox_sync.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )


OLD = {"id": "p1", "mod_count": 1, "created_on": 1700000000000}


@pytest.mark.parametrize(
    ("name", "stored", "claimed", "extra", "expected"),
    [
        ("Renamed", "p1", set(), [], ("p1", [])),
        ("Old", "p1", {"p1"}, [], (None, [])),
        ("Old", "gone", set(), [], (None, [OLD])),
        ("Old", None, set(), [], (None, [OLD])),
        ("Other", None, set(), [], (None, [])),
        ("Old", "p1", set(), ["UPDATE playsets SET isRemoved = 1"], (None, [])),
        ("Old", "p1", set(), ["UPDATE playsets SET state = 'removedByUser'"], (None, [])),
        (
            "Old",
            None,
            set(),
            ["INSERT INTO playsets (id, name, createdOn) VALUES ('p0', 'Old', 1600000000000)"],
            (None, [{"id": "p0", "mod_count": 0, "created_on": 1600000000000}, OLD]),
        ),
        (
            "Old",
            None,
            {"p1"},
            ["INSERT INTO playsets (id, name, createdOn) VALUES ('p0', 'Old', 1600000000000)"],
            (None, [{"id": "p0", "mod_count": 0, "created_on": 1600000000000}]),
        ),
    ],
)
def test_find_launcher_playset(tmp_path: Path, name, stored, claimed, extra, expected):
    _launcher_db(tmp_path, *extra)
    assert find_launcher_playset(_launcher_playset("a", name, stored), tmp_path, claimed) == expected


def test_find_launcher_playset_without_removal_columns_or_database(tmp_path: Path):
    ps = _launcher_playset("a", "Old", "p1")
    assert find_launcher_playset(ps, tmp_path, set()) == (None, [])
    assert not (tmp_path / "launcher-v2.sqlite").exists()
    _launcher_db(tmp_path, removal_columns=False)
    assert find_launcher_playset(ps, tmp_path, set()) == ("p1", [])


def test_find_launcher_playset_uses_single_sqlite_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _launcher_db(tmp_path)
    real_connect = sqlite3.connect
    connect_calls = 0

    def spy_connect(*args, **kwargs):
        nonlocal connect_calls
        connect_calls += 1
        return real_connect(*args, **kwargs)

    monkeypatch.setattr("stellaris_codex.playsets.paradox_sync.sqlite3.connect", spy_connect)
    # Trigger the name-match fallback so details are queried too
    found_id, matches = find_launcher_playset(_launcher_playset("a", "Old", None), tmp_path, set())
    assert (found_id, matches) == (None, [OLD])
    assert connect_calls == 1


def test_apply_without_id_leaves_same_name_playset_alone(tmp_path: Path, paradox_idle):
    db = _launcher_db(tmp_path)
    result = apply_playset_to_paradox(_launcher_playset("a", "Old"), tmp_path)
    assert result["playset_id"] != "p1"
    assert _rows(db, "SELECT id, isActive FROM playsets WHERE name = 'Old' ORDER BY createdOn") == [
        ("p1", 0),
        (result["playset_id"], 1),
    ]
    assert _rows(db, "SELECT modId, enabled FROM playsets_mods WHERE playsetId = 'p1'") == [("m1", 1)]


def test_apply_with_id_updates_and_renames_that_playset(tmp_path: Path, paradox_idle):
    db = _launcher_db(tmp_path)
    result = apply_playset_to_paradox(
        _launcher_playset("a", "Renamed"), tmp_path, launcher_playset_id="p1"
    )
    assert result["playset_id"] == "p1"
    assert _rows(db, "SELECT id, name, isActive FROM playsets") == [("p1", "Renamed", 1)]
    assert _rows(db, "SELECT modId, enabled FROM playsets_mods ORDER BY position") == [
        ("m2", 1),
        ("m1", 0),
    ]


def test_apply_with_removed_id_creates_a_playset(tmp_path: Path, paradox_idle):
    db = _launcher_db(tmp_path, "UPDATE playsets SET isRemoved = 1")
    result = apply_playset_to_paradox(
        _launcher_playset("a", "Old"), tmp_path, launcher_playset_id="p1"
    )
    assert result["playset_id"] != "p1"
    assert len(_rows(db, "SELECT id FROM playsets")) == 2
