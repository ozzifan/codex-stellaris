"""Unit tests for vanilla Stellaris snapshot capture, filtering, upgrades, and safety guards."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import zipfile
from pathlib import Path

import pytest

from stellaris_codex.backups import make_backup
from stellaris_codex.index.cache import CACHE_VERSION, LayerManifest, parse_manifest_file_objects
from stellaris_codex.model.types import FileEntry, GameVersionInfo
from stellaris_codex.validate.script_check import check_mod_script_docs, learn_vanilla_context
from stellaris_codex.validate.script_docs import load_script_docs
from stellaris_codex.vanilla_snapshots import (
    INDEX_MEMBER,
    MANIFEST_MEMBER,
    STALE_PARTIAL_SECONDS,
    VanillaSnapshotStore,
    _check_fresh_script_docs,
    classify_game_relpath,
    derive_build_id,
    derive_snapshot_id,
    is_english_vanilla_localisation,
    validate_snapshot_key,
)

OLD_TS = time.time() - 600.0

EFFECTS_LOG = (
    "add_modifier - Adds a modifier\n"
    "Scopes: country planet\n"
    "add_resource - Adds a resource\n"
)
TRIGGERS_LOG = (
    "is_ai - Checks if country is AI\n"
    "has_civic - Checks if country has civic\n"
)
SCOPES_LOG = "country - Country scope\nplanet - Planet scope\n"


def _write_backdated(path: Path, data: str | bytes, mtime: float = OLD_TS) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(data, encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def _make_game_dir(
    root: Path,
    *,
    version: str = "Corona Borealis v4.6.2 (9281)",
    raw_version: str = "v4.6.2",
    compat: str = "4.6",
    mtime: float = OLD_TS,
) -> Path:
    game_dir = root / "game"
    game_dir.mkdir(parents=True, exist_ok=True)
    settings = {
        "version": version,
        "rawVersion": raw_version,
        "modsCompatibilityVersion": compat,
    }
    _write_backdated(game_dir / "launcher-settings.json", json.dumps(settings), mtime)
    _write_backdated(
        game_dir / "common" / "buildings" / "00_capital.txt",
        "building_capital = {\n\tbase_buildtime = 360\n}\n",
        mtime,
    )
    _write_backdated(
        game_dir / "common" / "scripted_effects" / "00_effects.txt",
        "my_vanilla_effect = {\n\tadd_modifier = { modifier = test_mod }\n}\n",
        mtime,
    )
    _write_backdated(
        game_dir / "common" / "scripted_triggers" / "00_triggers.txt",
        "my_vanilla_trigger = {\n\tis_ai = yes\n}\n",
        mtime,
    )
    _write_backdated(
        game_dir / "common" / "inline_scripts" / "jobs" / "test_inline.txt",
        "add_resource = { energy = 10 }\n",
        mtime,
    )
    _write_backdated(
        game_dir / "events" / "test_events.txt",
        (
            "namespace = test_ev\n"
            "country_event = {\n"
            "\tid = test_ev.1\n"
            "\ttrigger = {\n"
            "\t\tis_ai = yes\n"
            "\t\thas_civic = civic_test\n"
            "\t}\n"
            "\timmediate = {\n"
            "\t\tadd_modifier = { modifier = test_mod }\n"
            "\t\tinline_script = jobs/test_inline\n"
            "\t\tmy_vanilla_effect = yes\n"
            "\t\tcustom_tooltip = test_tip\n"
            "\t}\n"
            "}\n"
        ),
        mtime,
    )
    _write_backdated(
        game_dir / "interface" / "planet_view.gui",
        "guiTypes = { containerWindowType = { name = \"pv\" } }\n",
        mtime,
    )
    _write_backdated(
        game_dir / "interface" / "icons.gfx",
        "spriteTypes = { spriteType = { name = \"GFX_test\" } }\n",
        mtime,
    )
    _write_backdated(
        game_dir / "localisation" / "english" / "test_l_english.yml",
        "l_english:\n test_key:0 \"Hello\"\n",
        mtime,
    )
    _write_backdated(
        game_dir / "gfx" / "interface" / "icon.dds",
        b"DDS \x7c\x00\x00\x00" + b"\x00" * 32,
        mtime,
    )
    return game_dir


def _write_script_docs(
    user_dir: Path,
    *,
    effects_mtime: float = OLD_TS + 60.0,
    triggers_mtime: float = OLD_TS + 60.0,
    scopes_mtime: float = OLD_TS + 60.0,
    include_scopes: bool = True,
    include_modifiers: bool = True,
) -> Path:
    docs_dir = user_dir / "logs" / "script_documentation"
    _write_backdated(docs_dir / "effects.log", EFFECTS_LOG, effects_mtime)
    _write_backdated(docs_dir / "triggers.log", TRIGGERS_LOG, triggers_mtime)
    if include_scopes:
        _write_backdated(docs_dir / "scopes.log", SCOPES_LOG, scopes_mtime)
    if include_modifiers:
        _write_backdated(docs_dir / "modifiers.log", "mod_a - from mod\n", effects_mtime)
    return docs_dir


def _read_zip_json(zip_path: Path, member: str) -> dict:
    with zipfile.ZipFile(zip_path, "r") as zf:
        return json.loads(zf.read(member).decode("utf-8"))


# ---------------------------------------------------------------------------
# Identity & validation helpers
# ---------------------------------------------------------------------------


def test_derive_snapshot_id_build_id_and_validate_key():
    steam = GameVersionInfo(
        version="Corona Borealis v4.6.2 (9281)",
        raw_version="v4.6.2",
        mods_compatibility_version="4.6",
    )
    assert derive_snapshot_id(steam) == "4.6.2-9281"
    assert derive_build_id(steam) == "9281"

    steam_hex = GameVersionInfo(
        version="Phoenix v4.0.1 (A1B2)",
        raw_version="v4.0.1",
        mods_compatibility_version="4.0",
    )
    assert derive_snapshot_id(steam_hex) == "4.0.1-a1b2"
    assert derive_build_id(steam_hex) == "a1b2"

    buildless = GameVersionInfo(
        version="v4.6.2",
        raw_version="v4.6.2",
        mods_compatibility_version="4.6",
    )
    assert derive_snapshot_id(buildless) == "4.6.2"
    assert derive_build_id(buildless) is None

    assert derive_snapshot_id(None) is None
    assert derive_build_id(None) is None
    assert derive_snapshot_id(GameVersionInfo(version="unknown", raw_version="", mods_compatibility_version="")) is None

    assert validate_snapshot_key("4.6.2-9281") == "4.6.2-9281"
    assert validate_snapshot_key("4.6.2") == "4.6.2"
    for bad in ("", "../4.6.2", "4.6.2/foo", "4.6.2\\foo", "foo", "4.6.2-", "4.6.2-UPPER", "4"):
        with pytest.raises(ValueError):
            validate_snapshot_key(bad)


# ---------------------------------------------------------------------------
# File filtering, zero-read binary, symlinks, per-file OSError, manifest reuse
# ---------------------------------------------------------------------------


def test_file_filtering_and_localisation_rules():
    assert classify_game_relpath("launcher-settings.json") == "text"
    assert classify_game_relpath("stellaris.exe") == "skip"
    assert classify_game_relpath("steam_api64.dll") == "skip"
    assert classify_game_relpath("soundtrack/track01.flac") == "skip"
    assert classify_game_relpath("dlc/dlc001/content.zip") == "skip"
    assert classify_game_relpath("pdx_launcher/launcher.exe") == "skip"
    assert classify_game_relpath("wallpaper/bg.png") == "skip"
    assert classify_game_relpath("common/.hidden/a.txt") == "skip"
    assert classify_game_relpath("common/__pycache__/a.txt") == "skip"
    assert classify_game_relpath("common/thumbs.db") == "skip"
    assert classify_game_relpath("common/buildings/00.txt") == "text"
    assert classify_game_relpath("gfx/icons/a.dds") == "binary"

    assert is_english_vanilla_localisation("localisation/english/a_l_english.yml") is True
    assert is_english_vanilla_localisation("localisation/replace/a_l_english.yml") is True
    assert is_english_vanilla_localisation("localisation/replace/override.yml") is True
    assert is_english_vanilla_localisation("localisation/replace/a_l_french.yml") is False
    assert is_english_vanilla_localisation("localisation/a_l_english.yml") is True
    assert is_english_vanilla_localisation("localisation/a_l_german.yml") is False
    assert is_english_vanilla_localisation("localisation/french/a_l_french.yml") is False
    assert is_english_vanilla_localisation("localisation/english/a_l_spanish.yml") is False


def test_capture_filters_files_hashes_text_and_zero_reads_binaries(tmp_path: Path, monkeypatch):
    game_dir = _make_game_dir(tmp_path)
    _write_backdated(game_dir / "stellaris.exe", b"MZ\x00\x00")
    _write_backdated(game_dir / "soundtrack" / "theme.ogg", b"OggS")
    _write_backdated(game_dir / "dlc" / "dlc001" / "dlc.txt", "dlc = yes\n")
    _write_backdated(game_dir / "localisation" / "french" / "fr_l_french.yml", "l_french:\n k:0 \"Bonjour\"\n")
    _write_backdated(game_dir / "localisation" / "replace" / "rep_l_english.yml", "l_english:\n r:0 \"Rep\"\n")
    _write_backdated(game_dir / "localisation" / "replace" / "rep_l_german.yml", "l_german:\n r:0 \"De\"\n")
    _write_backdated(game_dir / "localisation" / "root_l_english.yml", "l_english:\n rt:0 \"Root\"\n")
    _write_backdated(game_dir / "localisation" / "root_l_russian.yml", "l_russian:\n rt:0 \"Ru\"\n")

    # Symlink escaping game_dir should be skipped.
    outside = tmp_path / "outside.txt"
    _write_backdated(outside, "escaped = yes\n")
    link_path = game_dir / "common" / "escape_link.txt"
    try:
        link_path.symlink_to(outside)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"OS denied symlink creation: {exc}")

    # Inject a per-file OSError on one text file and make the .dds raise if read_bytes is called.
    bad_txt = game_dir / "common" / "buildings" / "99_unreadable.txt"
    _write_backdated(bad_txt, "bad_building = {}\n")
    dds_file = game_dir / "gfx" / "interface" / "icon.dds"

    orig_read_bytes = Path.read_bytes

    def _patched_read_bytes(self: Path) -> bytes:
        if self == bad_txt:
            raise OSError("locked by antivirus")
        if self == dds_file:
            raise AssertionError("binary .dds file must never be read")
        return orig_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", _patched_read_bytes)

    store = VanillaSnapshotStore(tmp_path / "data")
    res = store.ensure_snapshot(game_dir)
    assert res.status == "created"
    assert res.snapshot_id == "4.6.2-9281"
    assert len(res.warnings) == 1
    assert "99_unreadable.txt" in res.warnings[0]

    zip_path = store.snapshots_dir / "4.6.2-9281.zip"
    assert zip_path.is_file()
    manifest = _read_zip_json(zip_path, MANIFEST_MEMBER)
    index = _read_zip_json(zip_path, INDEX_MEMBER)

    assert manifest["skipped_file_count"] == 1
    assert len(manifest["warnings"]) == 1
    assert manifest["script_docs_included"] is False
    assert "script_docs_mods_known" not in manifest
    assert "script_docs_enabled_mods" not in manifest

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
    assert "game/launcher-settings.json" in names
    assert "game/stellaris.exe" not in names
    assert "game/soundtrack/theme.ogg" not in names
    assert "game/dlc/dlc001/dlc.txt" not in names
    assert "game/common/escape_link.txt" not in names
    assert "game/common/buildings/00_capital.txt" in names
    assert "game/common/buildings/99_unreadable.txt" not in names
    assert "game/interface/planet_view.gui" in names
    assert "game/interface/icons.gfx" in names
    assert "game/localisation/english/test_l_english.yml" in names
    assert "game/localisation/replace/rep_l_english.yml" in names
    assert "game/localisation/root_l_english.yml" in names
    assert "game/localisation/french/fr_l_french.yml" not in names
    assert "game/localisation/replace/rep_l_german.yml" not in names
    assert "game/localisation/root_l_russian.yml" not in names
    assert "game/gfx/interface/icon.dds" not in names

    # Binary .dds recorded by size only, no read warning.
    assert index["binary_files"]["gfx/interface/icon.dds"] == {
        "display_path": "gfx/interface/icon.dds",
        "size": 40,
    }
    # SHA-256 and objects recorded for text files.
    bldg_path = game_dir / "common" / "buildings" / "00_capital.txt"
    bldg_raw = orig_read_bytes(bldg_path)
    bldg_entry = index["text_files"]["common/buildings/00_capital.txt"]
    assert bldg_entry["sha256"] == hashlib.sha256(bldg_raw).hexdigest()
    assert any(o["object_id"] == "building_capital" for o in bldg_entry["objects"])


def test_capture_reuses_matching_vanilla_manifest(tmp_path: Path, monkeypatch):
    game_dir = _make_game_dir(tmp_path)
    bldg_path = game_dir / "common" / "buildings" / "00_capital.txt"
    st = bldg_path.stat()
    raw = bldg_path.read_bytes()
    objs, _ = parse_manifest_file_objects(raw, "common/buildings/00_capital.txt")
    vm = LayerManifest(
        layer_key="vanilla",
        source_kind="dir",
        cache_version=CACHE_VERSION,
        files={
            "common/buildings/00_capital.txt": FileEntry(
                relpath="common/buildings/00_capital.txt",
                display_path="common/buildings/00_capital.txt",
                size=st.st_size,
                mtime_ns=st.st_mtime_ns,
                sha256=hashlib.sha256(raw).hexdigest(),
                objects=objs,
            )
        },
    )

    parsed_rels: list[str] = []
    orig_parse = parse_manifest_file_objects

    def _spy(data: bytes, relpath: str):
        parsed_rels.append(relpath)
        return orig_parse(data, relpath)

    monkeypatch.setattr("stellaris_codex.vanilla_snapshots.parse_manifest_file_objects", _spy)

    store = VanillaSnapshotStore(tmp_path / "data")
    res = store.ensure_snapshot(game_dir, vanilla_manifest=vm)
    assert res.status == "created"
    assert "common/buildings/00_capital.txt" not in parsed_rels
    assert "localisation/english/test_l_english.yml" in parsed_rels


# ---------------------------------------------------------------------------
# script_documentation lifecycle & upgraded-zip compatibility round-trip
# ---------------------------------------------------------------------------


def test_check_fresh_script_docs_none_binary_mtime(tmp_path: Path):
    empty_game = tmp_path / "empty_game"
    empty_game.mkdir()
    user_dir = tmp_path / "user"
    _write_script_docs(user_dir)
    ok, bin_mtime, written_at, members = _check_fresh_script_docs(user_dir, empty_game)
    assert ok is False
    assert bin_mtime is None
    assert written_at is None
    assert members == {}


def test_first_capture_with_already_fresh_docs(tmp_path: Path):
    game_dir = _make_game_dir(tmp_path)
    user_dir = tmp_path / "user"
    _write_script_docs(user_dir, include_modifiers=True)

    store = VanillaSnapshotStore(tmp_path / "data")
    res = store.ensure_snapshot(game_dir, user_dir=user_dir)
    assert res.status == "created"

    zip_path = store.snapshots_dir / "4.6.2-9281.zip"
    manifest = _read_zip_json(zip_path, MANIFEST_MEMBER)
    assert manifest["script_docs_included"] is True
    assert manifest["script_docs_game_binary_mtime"] == pytest.approx(OLD_TS)
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
    assert "script_documentation/effects.log" in names
    assert "script_documentation/triggers.log" in names
    assert "script_documentation/scopes.log" in names
    assert "script_documentation/modifiers.log" not in names


def test_effects_fresh_triggers_stale_stays_without_docs(tmp_path: Path):
    game_dir = _make_game_dir(tmp_path)
    user_dir = tmp_path / "user"
    _write_script_docs(user_dir, effects_mtime=OLD_TS + 60.0, triggers_mtime=OLD_TS - 60.0)

    store = VanillaSnapshotStore(tmp_path / "data")
    res = store.ensure_snapshot(game_dir, user_dir=user_dir)
    assert res.status == "created"
    manifest = _read_zip_json(store.snapshots_dir / "4.6.2-9281.zip", MANIFEST_MEMBER)
    assert manifest["script_docs_included"] is False


def test_script_docs_upgrade_lifecycle_and_roundtrip_compat(tmp_path: Path):
    game_dir = _make_game_dir(tmp_path)
    user_dir = tmp_path / "user"
    # Initially stale docs.
    _write_script_docs(user_dir, effects_mtime=OLD_TS - 30.0, triggers_mtime=OLD_TS - 30.0)

    store = VanillaSnapshotStore(tmp_path / "data")
    res1 = store.ensure_snapshot(game_dir, user_dir=user_dir)
    assert res1.status == "created"
    zip_path = store.snapshots_dir / "4.6.2-9281.zip"
    m1 = _read_zip_json(zip_path, MANIFEST_MEMBER)
    assert m1["script_docs_included"] is False
    original_captured_at = m1["captured_at"]

    # Still stale -> O(1) awaiting_script_docs.
    res2 = store.ensure_snapshot(game_dir, user_dir=user_dir)
    assert res2.status == "awaiting_script_docs"

    # Running game blocks upgrade rebuild too.
    _write_script_docs(user_dir, effects_mtime=OLD_TS + 60.0, triggers_mtime=OLD_TS + 60.0)
    res_running = store.ensure_snapshot(
        game_dir, user_dir=user_dir, paradox_status_fn=lambda: {"stellaris_running": True}
    )
    assert res_running.status == "skipped_game_running"

    # Atomic upgrade rebuild once game is closed and docs are fresh.
    res3 = store.ensure_snapshot(game_dir, user_dir=user_dir)
    assert res3.status == "upgraded_script_docs"
    m3 = _read_zip_json(zip_path, MANIFEST_MEMBER)
    assert m3["script_docs_included"] is True
    assert m3["captured_at"] == original_captured_at
    assert m3["script_docs_game_binary_mtime"] == pytest.approx(OLD_TS)
    with zipfile.ZipFile(zip_path, "r") as zf:
        assert "script_documentation/modifiers.log" not in zf.namelist()

    # Subsequent run is O(1) up_to_date.
    res4 = store.ensure_snapshot(game_dir, user_dir=user_dir)
    assert res4.status == "up_to_date"

    # Drop-in compatibility round-trip on the upgraded zip.
    docs_from_zip = load_script_docs(snapshot_zip=zip_path)
    assert docs_from_zip is not None
    assert "add_modifier" in docs_from_zip.effects
    assert "is_ai" in docs_from_zip.triggers

    ctx_dir = learn_vanilla_context(docs_from_zip, game_dir=game_dir)
    ctx_zip = learn_vanilla_context(docs_from_zip, snapshot_zip=zip_path)
    for field_name in (
        "anchors",
        "allowed",
        "seen",
        "inline_scripts",
        "vanilla_scripted_effects",
        "vanilla_scripted_triggers",
    ):
        val_dir = getattr(ctx_dir, field_name)
        val_zip = getattr(ctx_zip, field_name)
        assert val_dir, f"Expected non-empty {field_name} in fixture"
        assert val_zip == val_dir, f"Mismatch for {field_name}: {val_zip!r} != {val_dir!r}"

    # check_mod_script_docs against upgraded snapshot zip succeeds and flags unknown effect.
    mod_dir = tmp_path / "mod"
    _write_backdated(
        mod_dir / "events" / "mod_events.txt",
        (
            "namespace = m\n"
            "country_event = {\n"
            "\tid = m.1\n"
            "\timmediate = {\n"
            "\t\tmy_vanilla_effect = yes\n"
            "\t\ttotally_fake_effect = yes\n"
            "\t}\n"
            "}\n"
        ),
    )
    findings = check_mod_script_docs(mod_dir, snapshot_zip=zip_path)
    assert any(f.name == "totally_fake_effect" for f in findings)
    assert not any(f.name == "my_vanilla_effect" for f in findings)


# ---------------------------------------------------------------------------
# Safety guards, corruption handling, delete_snapshot, backup isolation
# ---------------------------------------------------------------------------


def test_read_only_and_basic_skips(tmp_path: Path):
    data_root = tmp_path / "data"
    ro_store = VanillaSnapshotStore(data_root, read_only=True)
    assert not ro_store.snapshots_dir.exists()
    game_dir = _make_game_dir(tmp_path)
    assert ro_store.ensure_snapshot(game_dir).status == "skipped_disabled"
    assert not ro_store.snapshots_dir.exists()

    rw_store = VanillaSnapshotStore(data_root)
    assert not rw_store.snapshots_dir.exists()
    assert rw_store.ensure_snapshot(None).status == "skipped_no_game_dir"
    assert rw_store.ensure_snapshot(tmp_path / "missing").status == "skipped_no_game_dir"

    bad_game = tmp_path / "bad_game"
    _write_backdated(bad_game / "launcher-settings.json", json.dumps({"version": "unknown"}))
    assert rw_store.ensure_snapshot(bad_game).status == "skipped_unparseable_version"

    assert (
        rw_store.ensure_snapshot(
            game_dir, paradox_status_fn=lambda: {"stellaris_running": True}
        ).status
        == "skipped_game_running"
    )
    # paradox_status_fn=None proceeds normally.
    assert rw_store.ensure_snapshot(game_dir, paradox_status_fn=None).status == "created"


def test_already_in_progress_guard(tmp_path: Path):
    game_dir = _make_game_dir(tmp_path)
    store = VanillaSnapshotStore(tmp_path / "data")
    assert store._capture_lock.acquire(blocking=False)
    try:
        res = store.ensure_snapshot(game_dir)
        assert res.status == "already_in_progress"
    finally:
        store._capture_lock.release()


def test_mid_scan_version_change_aborts_and_cleans_partial(tmp_path: Path, monkeypatch):
    game_dir = _make_game_dir(tmp_path)
    store = VanillaSnapshotStore(tmp_path / "data")

    calls = 0
    orig_read_version = __import__(
        "stellaris_codex.env", fromlist=["read_game_version"]
    ).read_game_version

    def _changing_version(path: Path):
        nonlocal calls
        calls += 1
        if calls >= 2:
            return GameVersionInfo(
                version="Corona Borealis v4.6.3 (9999)",
                raw_version="v4.6.3",
                mods_compatibility_version="4.6",
            )
        return orig_read_version(path)

    monkeypatch.setattr("stellaris_codex.vanilla_snapshots.read_game_version", _changing_version)
    res = store.ensure_snapshot(game_dir)
    assert res.status == "aborted_version_changed"
    assert list(store.snapshots_dir.glob("*.partial")) == []
    assert not (store.snapshots_dir / "4.6.2-9281.zip").exists()


def test_recent_modification_aborts_but_future_mtime_allowed(tmp_path: Path):
    game_dir = _make_game_dir(tmp_path, mtime=time.time() - 5.0)
    store = VanillaSnapshotStore(tmp_path / "data")
    res_recent = store.ensure_snapshot(game_dir)
    assert res_recent.status == "aborted_recent_modification"
    assert list(store.snapshots_dir.glob("*.partial")) == []

    # Future mtime is allowed (clock skew tolerance).
    future_game = _make_game_dir(tmp_path / "future", mtime=time.time() + 3600.0)
    res_future = store.ensure_snapshot(future_game)
    assert res_future.status == "created"


def test_stale_partial_cleanup_and_corrupt_zip_handling(tmp_path: Path, caplog):
    game_dir = _make_game_dir(tmp_path)
    store = VanillaSnapshotStore(tmp_path / "data")
    store.snapshots_dir.mkdir(parents=True)

    stale = store.snapshots_dir / "4.6.2-9281.deadbeef.zip.partial"
    stale.write_bytes(b"partial")
    os.utime(stale, (time.time() - STALE_PARTIAL_SECONDS - 60, time.time() - STALE_PARTIAL_SECONDS - 60))

    fresh = store.snapshots_dir / "4.6.2-9281.cafebabe.zip.partial"
    fresh.write_bytes(b"partial")

    corrupt = store.snapshots_dir / "4.5.0-1111.zip"
    corrupt.write_bytes(b"not a zip")

    with caplog.at_level(logging.WARNING):
        listed = store.list_vanilla_snapshots()
    assert listed == []
    assert any("4.5.0-1111.zip" in rec.message for rec in caplog.records)

    res = store.ensure_snapshot(game_dir)
    assert res.status == "created"
    assert not stale.exists()
    assert fresh.exists()


def test_invalid_manifest_triggers_rebuild(tmp_path: Path):
    game_dir = _make_game_dir(tmp_path)
    store = VanillaSnapshotStore(tmp_path / "data")
    store.snapshots_dir.mkdir(parents=True)
    bad_zip = store.snapshots_dir / "4.6.2-9281.zip"
    # Missing captured_at and mismatched snapshot_id.
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr(
            MANIFEST_MEMBER,
            json.dumps({"snapshot_id": "4.0.0-0000", "script_docs_included": True}),
        )

    res = store.ensure_snapshot(game_dir)
    assert res.status == "created"
    manifest = _read_zip_json(bad_zip, MANIFEST_MEMBER)
    assert manifest["snapshot_id"] == "4.6.2-9281"
    assert manifest["captured_at"]


def test_unexpected_exception_cleans_partial_releases_lock_and_sets_failed(
    tmp_path: Path, monkeypatch
):
    game_dir = _make_game_dir(tmp_path)
    store = VanillaSnapshotStore(tmp_path / "data")

    def _boom(src: Path, dst: Path, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr("stellaris_codex.vanilla_snapshots._replace_with_retry", _boom)
    with pytest.raises(RuntimeError, match="disk full"):
        store.ensure_snapshot(game_dir)

    assert store.is_capturing() is False
    assert store.last_status == "failed"
    assert list(store.snapshots_dir.glob("*.partial")) == []
    # Lock must be released so a subsequent capture can acquire it.
    assert store._capture_lock.acquire(blocking=False)
    store._capture_lock.release()


def test_delete_snapshot_guards_and_success(tmp_path: Path):
    game_dir = _make_game_dir(tmp_path)
    store = VanillaSnapshotStore(tmp_path / "data")
    assert store.ensure_snapshot(game_dir).status == "created"
    zip_path = store.snapshots_dir / "4.6.2-9281.zip"
    assert zip_path.is_file()

    ro_store = VanillaSnapshotStore(tmp_path / "data", read_only=True)
    with pytest.raises(PermissionError):
        ro_store.delete_snapshot("4.6.2-9281")

    with pytest.raises(ValueError):
        store.delete_snapshot("../4.6.2-9281")

    with pytest.raises(FileNotFoundError):
        store.delete_snapshot("4.0.0-0000")

    # Active capture raises RuntimeError("already_capturing").
    store._capturing = True
    try:
        with pytest.raises(RuntimeError, match="already_capturing"):
            store.delete_snapshot("4.6.2-9281")
    finally:
        store._capturing = False

    # Use a thread to ensure delete works cleanly after capture completes.
    errors: list[Exception] = []

    def _del():
        try:
            store.delete_snapshot("4.6.2-9281")
        except Exception as exc:  # pragma: no cover - assertion below
            errors.append(exc)

    t = threading.Thread(target=_del)
    t.start()
    t.join(timeout=5)
    assert not errors
    assert not zip_path.exists()


def test_backups_make_backup_excludes_vanilla_snapshots(tmp_path: Path):
    data_root = tmp_path / "data"
    data_root.mkdir()
    snap_dir = data_root / "vanilla_snapshots"
    snap_dir.mkdir()
    (snap_dir / "4.6.2-9281.zip").write_bytes(b"zip-bytes")
    (data_root / "playsets").mkdir()
    (data_root / "playsets" / "test.json").write_text("{}", encoding="utf-8")

    backup_root = tmp_path / "backups"
    backup_root.mkdir()
    info = make_backup(
        data_root=data_root,
        user_dir=None,
        backup_dir=backup_root,
        reason="manual",
    )
    backup_folder = backup_root / info["name"]
    assert (backup_folder / "codex" / "playsets" / "test.json").is_file()
    assert not (backup_folder / "codex" / "vanilla_snapshots").exists()
