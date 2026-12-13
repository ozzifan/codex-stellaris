import json
import sqlite3
from pathlib import Path

import pytest

from stellaris_codex.model.types import ModDescriptor, Playset, PlaysetItem
from stellaris_codex.playsets.paradox_sync import (
    ParadoxRunningError,
    SchemaMismatchError,
    apply_playset_to_paradox,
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
    assert (user_dir / "dlc_load.json.codex.bak").exists()
    assert (user_dir / "launcher-v2.sqlite.codex.bak").exists()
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
    result = apply_playset_to_paradox(ps, user_dir)
    assert result["skipped_unregistered_mods"] == [
        "mod/codex_patch_x.mod",
        "mod/codex_patch_disabled.mod",
    ]

    con = sqlite3.connect(user_dir / "launcher-v2.sqlite")
    row = con.execute("SELECT isActive, loadOrder, createdOn FROM playsets WHERE name='Old'").fetchone()
    con.close()
    assert row == (1, "custom", 1700000000000)
