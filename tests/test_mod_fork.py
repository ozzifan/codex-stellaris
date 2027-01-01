"""Unit tests for the standalone fork engine (`stellaris_codex.mod_fork`)."""

from __future__ import annotations

import os
import shutil
import stat
import time
import zipfile
from collections import namedtuple
from pathlib import Path

import pytest

from stellaris_codex import mod_fork
from stellaris_codex.formats.descriptor import parse_descriptor_text
from stellaris_codex.frozen_mods import STALE_PARTIAL_SECONDS
from stellaris_codex.mod_fork import (
    MAX_FORK_SLUG_LENGTH,
    ForkConflictError,
    ForkValidationError,
    check_fork_free_space,
    commit_fork_folder,
    parse_iso_utc_epoch,
    read_fresh_acf_timestamps,
    read_source_descriptor_text,
    resolve_fork_slug,
    stage_fork_folder,
    sweep_stale_fork_partials,
    write_fork_descriptor,
)
from stellaris_codex.playsets.mod_records import ModRecordStore

_DiskUsage = namedtuple("_DiskUsage", ["total", "used", "free"])


def test_mod_fork_has_no_fastapi_imports() -> None:
    source = Path(mod_fork.__file__).read_text(encoding="utf-8")
    assert "import fastapi" not in source
    assert "from fastapi" not in source


def test_resolve_fork_slug_fallback_and_length_cap(tmp_path: Path) -> None:
    mod_dir = tmp_path / "mod"
    mod_dir.mkdir()

    assert resolve_fork_slug("!!!", "12345", None, mod_dir) == "fork-12345"
    assert resolve_fork_slug("", "67890", None, mod_dir) == "fork-67890"
    assert resolve_fork_slug("Codex Item", "999", None, mod_dir) == "fork-999"

    long_name = "a" * (MAX_FORK_SLUG_LENGTH + 20)
    resolved = resolve_fork_slug(long_name, "111", None, mod_dir)
    assert len(resolved) == MAX_FORK_SLUG_LENGTH

    with pytest.raises(ForkValidationError, match="maximum length"):
        resolve_fork_slug("ok", "111", "a" * (MAX_FORK_SLUG_LENGTH + 1), mod_dir)


@pytest.mark.parametrize(
    "bad_slug",
    [
        "ugc_12345",
        "codex_patch_foo",
        "codex_frozen_bar",
        "con",
        "prn",
        "aux",
        "nul",
        "com1",
        "com9",
        "lpt1",
        "lpt9",
        "../escape",
        "bad slug",
    ],
)
def test_resolve_fork_slug_rejects_reserved_and_invalid(tmp_path: Path, bad_slug: str) -> None:
    mod_dir = tmp_path / "mod"
    mod_dir.mkdir()
    with pytest.raises(ForkValidationError):
        resolve_fork_slug("My Mod", "12345", bad_slug, mod_dir)


def test_resolve_fork_slug_conflict_messages(tmp_path: Path) -> None:
    mod_dir = tmp_path / "mod"
    mod_dir.mkdir()

    orphan_dir = mod_dir / "my-orphan"
    orphan_dir.mkdir()
    with pytest.raises(ForkConflictError, match=r"without a matching 'my-orphan\.mod' descriptor"):
        resolve_fork_slug("My Orphan", "123", None, mod_dir)

    desc_only = mod_dir / "desc-only.mod"
    desc_only.write_text('name="Desc Only"\n', encoding="utf-8")
    with pytest.raises(ForkConflictError, match=r"desc-only\.mod"):
        resolve_fork_slug("Desc Only", "123", None, mod_dir)

    both_dir = mod_dir / "both-exist"
    both_dir.mkdir()
    (mod_dir / "both-exist.mod").write_text('name="Both"\n', encoding="utf-8")
    with pytest.raises(ForkConflictError, match="already exists"):
        resolve_fork_slug("Both", "123", "both-exist", mod_dir)


def test_read_source_descriptor_prefers_loose_over_stale_ugc(tmp_path: Path) -> None:
    src = tmp_path / "ws_100"
    src.mkdir()
    (src / "descriptor.mod").write_text('name="Fresh Name"\nversion="2.0"\n', encoding="utf-8")
    stale_ugc = tmp_path / "ugc_100.mod"
    stale_ugc.write_text('name="Stale Name"\nversion="1.0"\n', encoding="utf-8")

    text = read_source_descriptor_text(src, is_archive=False, live_ugc_path=stale_ugc)
    assert 'name="Fresh Name"' in text
    assert 'version="2.0"' in text

    # Fallback to live_ugc_path when loose descriptor.mod is absent.
    (src / "descriptor.mod").unlink()
    fallback_text = read_source_descriptor_text(src, is_archive=False, live_ugc_path=stale_ugc)
    assert 'name="Stale Name"' in fallback_text


def test_stage_and_commit_loose_true_copy(tmp_path: Path) -> None:
    src = tmp_path / "ws_200"
    (src / "common" / "traits").mkdir(parents=True)
    data_file = src / "common" / "traits" / "00_test.txt"
    data_file.write_text("trait_a = {}\n", encoding="utf-8")
    raw_desc = (
        'name="Cool Mod"\n'
        'version="1.5"\n'
        'supported_version="3.14.*"\n'
        'tags={ "Gameplay" }\n'
        'dependencies={ "Base Mod" }\n'
        'picture="thumb.png"\n'
        'replace_path="common/traits"\n'
        'remote_file_id="200"\n'
    )
    (src / "descriptor.mod").write_text(raw_desc, encoding="utf-8")
    parsed = parse_descriptor_text(
        raw_desc, registry_id="mod/ugc_200.mod", source_name="descriptor.mod", check_targets_on_disk=False
    )

    mod_dir = tmp_path / "user" / "mod"
    partial_dir, rendered = stage_fork_folder(
        src, mod_dir, "cool-mod", is_archive=False, parsed_descriptor=parsed
    )
    assert partial_dir.name.startswith(".codex_fork_cool-mod_")
    assert partial_dir.name.endswith(".partial")
    assert 'name="Cool Mod (Fork)"' in rendered
    assert 'replace_path="common/traits"' in rendered
    assert "remote_file_id" not in rendered

    copied_file = partial_dir / "common" / "traits" / "00_test.txt"
    assert copied_file.read_text(encoding="utf-8") == "trait_a = {}\n"
    # Verify true copy (not hard-linked): mutating copy does not mutate source.
    copied_file.write_text("modified = {}\n", encoding="utf-8")
    assert data_file.read_text(encoding="utf-8") == "trait_a = {}\n"

    target_dir = mod_dir / "cool-mod"
    commit_fork_folder(partial_dir, target_dir)
    assert not partial_dir.exists()
    assert target_dir.is_dir()

    outer = write_fork_descriptor(tmp_path / "user", "cool-mod", rendered, target_dir)
    outer_text = outer.read_text(encoding="utf-8")
    assert f'path="{target_dir.as_posix()}"' in outer_text
    assert "\\\\?\\" not in outer_text
    assert "remote_file_id" not in outer_text


@pytest.mark.parametrize("ext", [".zip", ".bin"])
def test_archive_extraction_preserves_drifted_replace_path(tmp_path: Path, ext: str) -> None:
    archive_path = tmp_path / f"mod_300{ext}"
    desc_text = (
        'name="Archive Mod"\n'
        'version="3.0"\n'
        'supported_version="4.0.*"\n'
        'replace_path="common/buildings"\n'
        'replace_path="events"\n'
        'remote_file_id="300"\n'
    )
    with zipfile.ZipFile(archive_path, "w") as zf:
        zf.writestr("descriptor.mod", desc_text)
        zf.writestr("common/buildings/b.txt", "b = {}\n")

    read_text = read_source_descriptor_text(archive_path, is_archive=True)
    assert 'replace_path="common/buildings"' in read_text
    parsed = parse_descriptor_text(
        read_text, registry_id="mod/ugc_300.mod", source_name="descriptor.mod", check_targets_on_disk=False
    )

    mod_dir = tmp_path / "mod"
    partial_dir, rendered = stage_fork_folder(
        archive_path,
        mod_dir,
        "archive-mod",
        is_archive=True,
        parsed_descriptor=parsed,
        fork_name="My Custom Fork",
    )
    assert 'name="My Custom Fork"' in rendered
    assert 'replace_path="common/buildings"' in rendered
    assert 'replace_path="events"' in rendered
    assert "remote_file_id" not in rendered
    assert (partial_dir / "common" / "buildings" / "b.txt").read_text(encoding="utf-8") == "b = {}\n"


def test_archive_rejects_traversal_and_symlinks_and_cleans_partial(tmp_path: Path) -> None:
    mod_dir = tmp_path / "mod"
    mod_dir.mkdir()
    parsed = parse_descriptor_text(
        'name="Bad Archive"\n', registry_id="mod/ugc_400.mod", source_name="descriptor.mod", check_targets_on_disk=False
    )

    traversal_zip = tmp_path / "traversal.zip"
    with zipfile.ZipFile(traversal_zip, "w") as zf:
        zf.writestr("descriptor.mod", 'name="Bad"\n')
        zf.writestr("../evil.txt", "pwned")
    with pytest.raises(ForkValidationError, match=r"\.\."):
        stage_fork_folder(traversal_zip, mod_dir, "bad-trav", is_archive=True, parsed_descriptor=parsed)
    assert list(mod_dir.glob(".codex_fork_*.partial")) == []

    symlink_zip = tmp_path / "symlink.zip"
    with zipfile.ZipFile(symlink_zip, "w") as zf:
        zf.writestr("descriptor.mod", 'name="Bad"\n')
        info = zipfile.ZipInfo("common/link.txt")
        info.create_system = 3  # Unix
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(ForkValidationError, match="symlink"):
        stage_fork_folder(symlink_zip, mod_dir, "bad-sym", is_archive=True, parsed_descriptor=parsed)
    assert list(mod_dir.glob(".codex_fork_*.partial")) == []


def test_check_fork_free_space_refuses_when_insufficient(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "ws_500"
    src.mkdir()
    (src / "big.bin").write_bytes(b"x" * 1024)
    mod_dir = tmp_path / "mod"
    mod_dir.mkdir()

    monkeypatch.setattr(shutil, "disk_usage", lambda _p: _DiskUsage(total=2048, used=1500, free=512))
    with pytest.raises(ForkValidationError, match="Not enough free disk space"):
        check_fork_free_space(src, mod_dir, is_archive=False)

    monkeypatch.setattr(shutil, "disk_usage", lambda _p: _DiskUsage(total=4096, used=100, free=2048))
    assert check_fork_free_space(src, mod_dir, is_archive=False) == 1024


def test_sweep_stale_fork_partials(tmp_path: Path) -> None:
    mod_dir = tmp_path / "mod"
    mod_dir.mkdir()
    now = time.time()

    stale = mod_dir / ".codex_fork_old_1234abcd.partial"
    stale.mkdir()
    os.utime(stale, (now - STALE_PARTIAL_SECONDS - 60, now - STALE_PARTIAL_SECONDS - 60))

    fresh = mod_dir / ".codex_fork_new_5678efgh.partial"
    fresh.mkdir()
    os.utime(fresh, (now - 30, now - 30))

    unrelated = mod_dir / "regular_mod"
    unrelated.mkdir()
    os.utime(unrelated, (now - STALE_PARTIAL_SECONDS - 60, now - STALE_PARTIAL_SECONDS - 60))

    removed = sweep_stale_fork_partials(mod_dir, now=now)
    assert len(removed) == 1
    assert not stale.exists()
    assert fresh.exists()
    assert unrelated.exists()


def test_read_fresh_acf_timestamps_and_parse_iso_utc_epoch(tmp_path: Path) -> None:
    workshop_root = tmp_path / "steamapps" / "workshop"
    workshop_content = workshop_root / "content" / "281990"
    workshop_content.mkdir(parents=True)
    acf = workshop_root / "appworkshop_281990.acf"
    acf.write_text(
        '"AppWorkshop"\n'
        "{\n"
        '    "WorkshopItemsInstalled"\n'
        "    {\n"
        '        "12345"\n'
        "        {\n"
        '            "timeupdated" "1700000100"\n'
        "        }\n"
        "    }\n"
        '    "WorkshopItemDetails"\n'
        "    {\n"
        '        "12345"\n'
        "        {\n"
        '            "latest_timeupdated" "1700000200"\n'
        "        }\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )

    installed, latest = read_fresh_acf_timestamps(workshop_content)
    assert installed == {"12345": 1700000100}
    assert latest == {"12345": 1700000200}

    installed2, latest2 = read_fresh_acf_timestamps(acf)
    assert installed2 == {"12345": 1700000100}
    assert latest2 == {"12345": 1700000200}

    assert parse_iso_utc_epoch("2025-01-01T00:00:00Z") == 1735689600
    assert parse_iso_utc_epoch("2025-01-01T00:00:00+00:00") == 1735689600
    assert parse_iso_utc_epoch("2025-01-01T00:00:00") == 1735689600
    assert parse_iso_utc_epoch("") is None
    assert parse_iso_utc_epoch(None) is None
    assert parse_iso_utc_epoch("not-a-timestamp") is None


@pytest.mark.parametrize("bad_ts", [True, False, "1700000000", 1700000000.5])
def test_upsert_fork_record_rejects_bool_and_non_int_timestamp(
    tmp_path: Path, bad_ts: object
) -> None:
    store = ModRecordStore(tmp_path)
    with pytest.raises(ValueError, match="upstream_updated"):
        store.upsert_fork_record(
            "mod/my-fork.mod",
            upstream_workshop_id="12345",
            upstream_registry_id="mod/ugc_12345.mod",
            upstream_updated=bad_ts,  # type: ignore[arg-type]
        )


def _setup_fork_api_env(
    tmp_path: Path,
    *,
    with_acf: bool = True,
    installed_ts: int = 1700000100,
    latest_ts: int = 1700000100,
) -> tuple[Path, Path, Path, Path]:
    import json

    game = tmp_path / "game"
    user = tmp_path / "user"
    data = tmp_path / "data"
    ws_root = tmp_path / "steamapps" / "workshop"
    ws_content = ws_root / "content" / "281990"
    (game / "common" / "buildings").mkdir(parents=True)
    (game / "launcher-settings.json").write_text(
        json.dumps({"version": "4.5.4", "rawVersion": "v4.5.4", "modsCompatibilityVersion": "4.5"}),
        encoding="utf-8",
    )
    (game / "common" / "buildings" / "00_b.txt").write_text("b_1 = { cost = 100 }\n", encoding="utf-8")

    mod1_root = ws_content / "683230077"
    (mod1_root / "common" / "buildings").mkdir(parents=True)
    (mod1_root / "common" / "buildings" / "zz_b.txt").write_text("b_1 = { cost = 200 }\n", encoding="utf-8")
    (mod1_root / "descriptor.mod").write_text(
        'name="NSC3"\nversion="1.2"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )

    mod2_root = ws_content / "999999999"
    (mod2_root / "common" / "buildings").mkdir(parents=True)
    (mod2_root / "common" / "buildings" / "mm_b.txt").write_text("b_1 = { cost = 150 }\n", encoding="utf-8")
    (mod2_root / "descriptor.mod").write_text(
        'name="OtherMod"\nversion="1.0"\ndependencies={ "NSC3" }\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )

    if with_acf:
        (ws_root / "appworkshop_281990.acf").write_text(
            '"AppWorkshop"\n'
            "{\n"
            '    "WorkshopItemsInstalled"\n'
            "    {\n"
            '        "683230077"\n'
            "        {\n"
            f'            "timeupdated" "{installed_ts}"\n'
            "        }\n"
            "    }\n"
            '    "WorkshopItemDetails"\n'
            "    {\n"
            '        "683230077"\n'
            "        {\n"
            f'            "latest_timeupdated" "{latest_ts}"\n'
            "        }\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )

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
        json.dumps(
            {
                "disabled_dlcs": [],
                "enabled_mods": ["mod/ugc_683230077.mod", "mod/ugc_999999999.mod"],
            }
        ),
        encoding="utf-8",
    )
    return game, user, data, ws_content


def test_fork_live_mod_copies_links_swaps_and_preserves_accepted_conflicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    from stellaris_codex.api import routers as api_routers
    from stellaris_codex.api.app import create_app
    from stellaris_codex.env import discover_paths
    from stellaris_codex.playsets.triage import build_layer_reg_map, compute_conflict_fingerprint

    monkeypatch.setattr(
        api_routers.playsets,
        "resolve_paradox_status_fn",
        lambda: (lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False}),
    )
    game, user, data, ws_content = _setup_fork_api_env(
        tmp_path, installed_ts=1700000100, latest_ts=1700000100
    )
    paths = discover_paths(game_dir=game, user_dir=user, workshop_dir=ws_content)
    app = create_app(paths=paths, data_root=data)
    state = app.state.codex
    monkeypatch.setattr(state, "start_background_reindex", lambda *a, **kw: True)
    headers = {"X-Codex-Request": "1"}
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers=headers)

    # Seed note on playset item, records, and accepted conflict
    ps = state.get_active_playset()
    assert ps is not None
    ps.items[0].note = "keep me"
    state.store.save_playset(ps, create_auto_snapshot=False)

    state.record_store.set_notes("mod/ugc_683230077.mod", "upstream note")
    state.record_store.dismiss_suggestion("mod/ugc_683230077.mod", "mod/ugc_999999999.mod")
    state.record_store.add_link("mod/ugc_999999999.mod", "mod/ugc_683230077.mod")

    assert state.world_index.conflicts
    c0 = state.world_index.conflicts[0]
    layer_reg_map = build_layer_reg_map(state.world_index.layers)
    old_fp = compute_conflict_fingerprint(c0, layer_reg_map)
    state.triage_store.accept_conflicts(
        ps.slug, {old_fp: {"conflict_id": c0.conflict_id, "tier": c0.tier, "category": c0.category, "key": c0.key}}
    )

    resp = client.post(
        "/api/mods/fork",
        json={"registry_id": "mod/ugc_683230077.mod", "slug": "nsc3-fork"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["registry_id"] == "mod/nsc3-fork.mod"
    assert body["slug"] == "nsc3-fork"
    assert body["source_kind"] == "live"
    assert body["swapped_in_playset"] is True
    assert body["swap_skipped_reason"] is None
    assert body["failed_step"] is None
    assert body["copied_links_count"] == 1
    assert (
        body["launcher_notice"]
        == "Open the Paradox Launcher once, close it, then click Apply to Paradox again so the launcher registers this new fork."
    )

    # True copy (not hard-linked) and descriptor has no remote_file_id
    src_file = ws_content / "683230077" / "common" / "buildings" / "zz_b.txt"
    dst_file = user / "mod" / "nsc3-fork" / "common" / "buildings" / "zz_b.txt"
    assert dst_file.is_file()
    assert os.stat(src_file).st_ino != os.stat(dst_file).st_ino
    outer_desc = (user / "mod" / "nsc3-fork.mod").read_text(encoding="utf-8")
    assert "remote_file_id" not in outer_desc
    assert "\\\\?\\" not in outer_desc

    # Records copied, inbound link copied (NOT moved!)
    loaded = state.record_store.load()
    fork_rec = loaded.records["mod/nsc3-fork.mod"]
    assert fork_rec.upstream_workshop_id == "683230077"
    assert fork_rec.upstream_registry_id == "mod/ugc_683230077.mod"
    assert fork_rec.upstream_updated == 1700000100
    assert fork_rec.notes == "upstream note"
    assert "mod/ugc_999999999.mod" in fork_rec.dismissed
    other_targets = [lnk.target for lnk in loaded.records["mod/ugc_999999999.mod"].load_after]
    assert "mod/ugc_683230077.mod" in other_targets
    assert "mod/nsc3-fork.mod" in other_targets

    # Playset swapped at exact index 0 preserving enabled & note; pre_fork snapshot only (no auto_edit)
    ps_after = state.store.get_playset(ps.slug)
    assert ps_after.items[0].registry_id == "mod/nsc3-fork.mod"
    assert ps_after.items[0].enabled is True
    assert ps_after.items[0].note == "keep me"
    assert ps_after.items[0].frozen_ref is None
    snaps = state.store.list_snapshots(ps.slug)
    reasons = [s.reason for s in snaps]
    assert "pre_fork" in reasons
    assert "auto_edit" not in reasons

    # Accepted-conflict fingerprints: both old (for Undo) and new (for fork) present
    swapped_reg_map = {
        idx: ("mod/nsc3-fork.mod" if reg == "mod/ugc_683230077.mod" else reg)
        for idx, reg in layer_reg_map.items()
    }
    new_fp = compute_conflict_fingerprint(c0, swapped_reg_map)
    accepted = state.triage_store.accepted_conflicts_map(ps.slug)
    assert old_fp in accepted
    assert new_fp in accepted


def test_fork_frozen_snapshot_and_upstream_checked_and_steam_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    from stellaris_codex.api import routers as api_routers
    from stellaris_codex.api import state as api_state
    from stellaris_codex.api.app import create_app
    from stellaris_codex.env import discover_paths
    from stellaris_codex.frozen_mods import freeze_version, resolve_frozen_root
    from stellaris_codex.mod_fork import parse_iso_utc_epoch

    monkeypatch.setattr(
        api_routers.playsets,
        "resolve_paradox_status_fn",
        lambda: (lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False}),
    )
    monkeypatch.setattr(
        api_state,
        "resolve_paradox_status_fn",
        lambda: (lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False}),
    )
    game, user, data, ws_content = _setup_fork_api_env(
        tmp_path, installed_ts=1700000100, latest_ts=1700000100
    )
    paths = discover_paths(game_dir=game, user_dir=user, workshop_dir=ws_content)
    app = create_app(paths=paths, data_root=data)
    state = app.state.codex
    monkeypatch.setattr(state, "start_background_reindex", lambda *a, **kw: True)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    # Create a real frozen snapshot using freeze_version(...)
    frozen_root, _ = resolve_frozen_root(data)
    upstream_desc = state.descriptor_map["mod/ugc_683230077.mod"]
    snap_src = tmp_path / "frozen_src_683230077"
    (snap_src / "common" / "buildings").mkdir(parents=True)
    (snap_src / "common" / "buildings" / "zz_b.txt").write_text(
        "b_1 = { cost = 222 }\n", encoding="utf-8"
    )
    (snap_src / "descriptor.mod").write_text(
        'name="NSC3"\nversion="1.1"\nsupported_version="v4.5.*"\n', encoding="utf-8"
    )
    freeze_res = freeze_version(
        snap_src,
        kind="workshop",
        store_key="683230077",
        base_descriptor=upstream_desc,
        store_root=frozen_root,
        user_dir=user,
    )
    frozen_ref = f"683230077/{freeze_res.version.digest}"
    expected_epoch = parse_iso_utc_epoch(freeze_res.version.captured_at)
    assert expected_epoch is not None

    ps = state.get_active_playset()
    assert ps is not None
    ps.items[0].frozen_ref = frozen_ref
    state.store.save_playset(ps, create_auto_snapshot=False)

    resp = client.post(
        "/api/mods/fork",
        json={"registry_id": "mod/ugc_683230077.mod", "slug": "nsc3-frozen-fork"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source_kind"] == "frozen"
    assert body["swapped_in_playset"] is True
    assert state.store.get_playset(ps.slug).items[0].frozen_ref is None
    dst_file = user / "mod" / "nsc3-frozen-fork" / "common" / "buildings" / "zz_b.txt"
    assert "222" in dst_file.read_text(encoding="utf-8")
    snap_file = frozen_root / "683230077" / freeze_res.version.digest / "content" / "common" / "buildings" / "zz_b.txt"
    assert os.stat(snap_file).st_ino != os.stat(dst_file).st_ino

    # upstream_updated comes from snapshot meta.json captured_at
    rec_resp = client.get("/api/mod-records")
    assert rec_resp.status_code == 200
    fork_dto = rec_resp.json()["records"]["mod/nsc3-frozen-fork.mod"]
    assert fork_dto["upstream_updated"] == expected_epoch
    assert fork_dto["upstream_update_available"] is False

    # Newer Steam time_updated triggers upstream_update_available
    newer_ts = expected_epoch + 100_000
    monkeypatch.setattr(
        state.steam_client,
        "cached_items",
        lambda: {"683230077": {"time_updated": newer_ts}},
    )
    rec_resp2 = client.get("/api/mod-records")
    fork_dto2 = rec_resp2.json()["records"]["mod/nsc3-frozen-fork.mod"]
    assert fork_dto2["upstream_current_updated"] == newer_ts
    assert fork_dto2["upstream_update_available"] is True

    # upstream-checked updates timestamp to max and clears badge
    chk = client.post("/api/mod-records/mod/nsc3-frozen-fork.mod/upstream-checked")
    assert chk.status_code == 200
    chk_dto = chk.json()["records"]["mod/nsc3-frozen-fork.mod"]
    assert chk_dto["upstream_updated"] == newer_ts
    assert chk_dto["upstream_update_available"] is False

    # upstream-checked returns 409 when no timestamp is known at all
    state.record_store.upsert_fork_record(
        "mod/orphan-fork.mod",
        upstream_workshop_id="555555",
        upstream_registry_id="mod/ugc_555555.mod",
        upstream_updated=100,
    )
    assert client.post("/api/mod-records/mod/orphan-fork.mod/upstream-checked").status_code == 409
    assert client.post("/api/mod-records/mod/ugc_999999999.mod/upstream-checked").status_code == 404

    # /api/steam/refresh and /api/steam/sync-workshop include upstream_workshop_id
    seen_ids: list[list[str]] = []

    def fake_fetch(ids: list[str]) -> dict[str, dict[str, object]]:
        seen_ids.append(list(ids))
        return {}

    monkeypatch.setattr(state.steam_client, "fetch_published_file_details", fake_fetch)
    assert client.post("/api/steam/refresh").status_code == 200
    assert "555555" in seen_ids[-1]
    assert client.post("/api/steam/sync-workshop").status_code == 200
    assert "555555" in seen_ids[-1]


def test_fork_swap_skip_reasons_read_only_running_and_post_rename_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    from stellaris_codex.api import routers as api_routers
    from stellaris_codex.api.app import create_app
    from stellaris_codex.env import discover_paths
    from stellaris_codex.model.types import Playset

    game, user, data, ws_content = _setup_fork_api_env(tmp_path)
    paths = discover_paths(game_dir=game, user_dir=user, workshop_dir=ws_content)

    # Read-only -> 403
    ro_app = create_app(paths=paths, data_root=data)
    ro_app.state.codex.read_only = True
    ro_client = TestClient(ro_app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    assert (
        ro_client.post("/api/mods/fork", json={"registry_id": "mod/ugc_683230077.mod"}).status_code
        == 403
    )
    assert (
        ro_client.post("/api/mod-records/mod/anything.mod/upstream-checked").status_code == 403
    )

    app = create_app(paths=paths, data_root=data)
    state = app.state.codex
    monkeypatch.setattr(state, "start_background_reindex", lambda *a, **kw: True)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    # Running Paradox/Stellaris -> 409
    monkeypatch.setattr(
        api_routers.playsets,
        "resolve_paradox_status_fn",
        lambda: (lambda: {"stellaris_running": True, "launcher_running": False, "blocked_apply": True}),
    )
    assert (
        client.post("/api/mods/fork", json={"registry_id": "mod/ugc_683230077.mod"}).status_code
        == 409
    )
    monkeypatch.setattr(
        api_routers.playsets,
        "resolve_paradox_status_fn",
        lambda: (lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False}),
    )

    # Finalized playset -> 200 with swapped_in_playset=False
    ps = state.get_active_playset()
    assert ps is not None
    ps.finalized = True
    state.store.save_playset(ps, create_auto_snapshot=False)
    r_fin = client.post(
        "/api/mods/fork",
        json={"registry_id": "mod/ugc_683230077.mod", "slug": "fin-fork"},
    )
    assert r_fin.status_code == 200
    assert r_fin.json()["swapped_in_playset"] is False
    assert r_fin.json()["swap_skipped_reason"] == "playset_finalized"

    # Upstream absent -> 200 with swap_skipped_reason
    state.store.save_playset(
        Playset(
            slug=ps.slug,
            name=ps.name,
            source=ps.source,
            updated_at=ps.updated_at,
            items=[it for it in ps.items if it.registry_id != "mod/ugc_683230077.mod"],
            finalized=False,
        ),
        create_auto_snapshot=False,
        allow_finalized_mutation=True,
    )
    r_abs = client.post(
        "/api/mods/fork",
        json={"registry_id": "mod/ugc_683230077.mod", "slug": "abs-fork"},
    )
    assert r_abs.status_code == 200
    assert r_abs.json()["swapped_in_playset"] is False
    assert r_abs.json()["swap_skipped_reason"] == "upstream_not_in_active_playset"

    # Post-rename failure returns 200 with failed_step and still records fork
    def boom(*_args: object, **_kwargs: object) -> Path:
        raise OSError("disk full writing descriptor")

    monkeypatch.setattr(api_routers.playsets, "write_fork_descriptor", boom)
    r_fail = client.post(
        "/api/mods/fork",
        json={"registry_id": "mod/ugc_683230077.mod", "slug": "fail-desc-fork"},
    )
    assert r_fail.status_code == 200
    assert r_fail.json()["failed_step"] == "descriptor"
    assert "mod/fail-desc-fork.mod" in state.record_store.load().records


def test_record_fork_and_copy_links_cycle_and_limit_skips(tmp_path: Path) -> None:
    from stellaris_codex.playsets.mod_records import MAX_LINKS_PER_MOD, ModRecordStore

    store = ModRecordStore(tmp_path)
    # Seed an acyclic graph where copying inbound link `mod/other.mod -> mod/ugc_1.mod`
    # to `mod/fork-1.mod` would create a cycle because `mod/fork-1.mod -> mod/other.mod`
    # already exists.
    store.add_link("mod/ugc_1.mod", "mod/extra.mod")
    store.add_link("mod/other.mod", "mod/ugc_1.mod")
    store.add_link("mod/fork-1.mod", "mod/other.mod")
    for i in range(MAX_LINKS_PER_MOD - 1):
        store.add_link("mod/full.mod", f"mod/t_{i}.mod")
    store.add_link("mod/full.mod", "mod/ugc_1.mod")

    _loaded, copied, skipped_cycle, skipped_limit = store.record_fork_and_copy_links(
        "mod/fork-1.mod",
        "mod/ugc_1.mod",
        upstream_workshop_id="1",
        upstream_updated=100,
        forked_at="2025-01-01T00:00:00Z",
    )
    assert copied == 1  # copied upstream -> mod/extra.mod to fork
    assert skipped_cycle == 1  # other -> fork-1 skipped because fork-1 -> other exists
    assert skipped_limit == 1  # full -> fork-1 skipped at MAX_LINKS_PER_MOD


def test_active_fork_standins_staleness_deps_and_expected_conflicts(tmp_path: Path) -> None:
    from stellaris_codex.api.routers.conflicts import _declared_dependency_layers
    from stellaris_codex.index.cache import FileEntry, LayerManifest, ObjectDef
    from stellaris_codex.index.resolver import VfsLayerInput, WorldIndex
    from stellaris_codex.model.types import ModDescriptor, Playset, PlaysetItem
    from stellaris_codex.patch.materializer import PatchEntry
    from stellaris_codex.patch.staleness import (
        auto_disable_patches_with_missing_sources,
        check_entry_staleness,
        reconcile_missing_dep_overrides,
    )
    from stellaris_codex.playsets.mod_records import ModRecordData, active_fork_upstream_map
    from stellaris_codex.validate.baseline import _check_dependencies

    upstream_id = "mod/ugc_100.mod"
    fork1_id = "mod/fork-1.mod"
    fork2_id = "mod/fork-2.mod"
    other_id = "mod/ugc_200.mod"

    records = {
        fork1_id: ModRecordData(upstream_workshop_id="100", upstream_registry_id=upstream_id),
        fork2_id: ModRecordData(upstream_workshop_id="100", upstream_registry_id=upstream_id),
    }
    ps = Playset(
        slug="main",
        name="Main",
        source="local",
        updated_at="2025-01-01T00:00:00Z",
        items=[
            PlaysetItem(type="mod", registry_id=fork1_id, enabled=True),
            PlaysetItem(type="mod", registry_id=fork2_id, enabled=True),
            PlaysetItem(type="mod", registry_id=other_id, enabled=True),
        ],
    )
    fork_map = active_fork_upstream_map(ps, records)
    # Last enabled fork in load order wins
    assert fork_map == {upstream_id: fork2_id}

    descriptors = {
        fork1_id: ModDescriptor(
            registry_id=fork1_id,
            name="Base Mod (Fork)",
            supported_version="v4.5.*",
            remote_file_id=None,
            tags=(),
            picture=None,
            version="1.0",
            path=tmp_path / "f1",
            archive=None,
            replace_path=(),
            dependencies=(),
        ),
        fork2_id: ModDescriptor(
            registry_id=fork2_id,
            name="Base Mod (Fork)",
            supported_version="v4.5.*",
            remote_file_id=None,
            tags=(),
            picture=None,
            version="1.0",
            path=tmp_path / "f2",
            archive=None,
            replace_path=(),
            dependencies=(),
        ),
        other_id: ModDescriptor(
            registry_id=other_id,
            name="Dependent Mod",
            supported_version="v4.5.*",
            remote_file_id="200",
            tags=(),
            picture=None,
            version="1.0",
            path=tmp_path / "o",
            archive=None,
            replace_path=(),
            dependencies=("Base Mod",),
        ),
    }

    # Build minimal world index with fork2 winning/matching hash
    obj_same = ObjectDef(
        object_id="b_1",
        kind="building",
        start_line=1,
        end_line=1,
        normalized_hash="abc123",
    )
    fe = FileEntry(
        relpath="common/buildings/zz.txt",
        display_path="common/buildings/zz.txt",
        size=8,
        mtime_ns=0,
        sha256="",
        objects=[obj_same],
    )
    fork2_layer = VfsLayerInput(
        layer_index=1,
        registry_id=fork2_id,
        mod_name="Base Mod (Fork)",
        root_path=tmp_path / "f2",
        archive_path=None,
        replace_paths=(),
        manifest=LayerManifest(
            layer_key=fork2_id,
            source_kind="dir",
            cache_version=1,
            archive_size=0,
            archive_mtime_ns=0,
            files={"common/buildings/zz.txt": fe},
        ),
    )
    other_layer = VfsLayerInput(
        layer_index=2,
        registry_id=other_id,
        mod_name="Dependent Mod",
        root_path=tmp_path / "o",
        archive_path=None,
        replace_paths=(),
        manifest=LayerManifest(
            layer_key=other_id,
            source_kind="dir",
            cache_version=1,
            archive_size=0,
            archive_mtime_ns=0,
            files={},
        ),
    )
    wi = WorldIndex(layers=[fork2_layer, other_layer], active_files={}, conflicts=[])

    # check_entry_staleness falls back to fork2 layer and sees matching hash
    entry = PatchEntry(
        entry_id="e1",
        tier="object",
        category="common/buildings",
        key="b_1",
        rule="LIOS",
        conflict_id="c1",
        source_mod="Base Mod",
        source_relpath="common/buildings/zz.txt",
        target_filename="zz_codex.txt",
        content_kind="text",
        local_vars={},
        content="b_1 = {}",
        blob_path="blobs/e1.txt",
        updated_at="2025-01-01T00:00:00Z",
        source_registry_id=upstream_id,
        source_hash="abc123",
    )
    assert (
        check_entry_staleness(
            entry,
            wi,
            compat_version="4.5",
            installed_registry_ids=set(descriptors.keys()),
            fork_upstream_map=fork_map,
        )
        is None
    )

    # Changing entry's expected hash detects source_changed via the fork's layer
    entry_stale = PatchEntry(
        **{**entry.__dict__, "source_hash": "different_hash"},
    )
    st = check_entry_staleness(
        entry_stale,
        wi,
        compat_version="4.5",
        installed_registry_ids=set(descriptors.keys()),
        fork_upstream_map=fork_map,
    )
    assert st is not None and st.status == "source_changed"

    # auto_disable & reconcile_missing_dep_overrides keep patch enabled when fork is active
    class _FakeWS:
        root = tmp_path

        def load_entries(self, _slug: str) -> list[PatchEntry]:
            return [entry]

    patch_item = PlaysetItem(type="mod", registry_id="mod/codex_patch_p1.mod", enabled=True)
    items = [*ps.items, patch_item]
    disabled = auto_disable_patches_with_missing_sources(
        items,
        descriptors,
        _FakeWS(),  # type: ignore[arg-type]
        user_dir=tmp_path,
        fork_upstream_map=fork_map,
    )
    assert disabled == []
    assert patch_item.enabled is True
    kept = reconcile_missing_dep_overrides(
        items,
        descriptors,
        _FakeWS(),  # type: ignore[arg-type]
        ["mod/codex_patch_p1.mod"],
        user_dir=tmp_path,
        fork_upstream_map=fork_map,
    )
    assert kept == []

    # _check_dependencies finds Base Mod via active fork2 (no missing_dependency finding)
    findings: list[object] = []
    _check_dependencies(
        findings,  # type: ignore[arg-type]
        [fork2_id, other_id],
        {fork2_id: 1, other_id: 2},
        descriptors,
        fork_upstream_map=fork_map,
    )
    assert findings == []

    # _declared_dependency_layers matches fork2's stripped base name "Base Mod"
    dep_layers = _declared_dependency_layers(wi, descriptors, fork_map)
    assert dep_layers == {2: {1}}


# --- PR #69 backend review regression tests ---


def test_resolve_fork_slug_windows_reserved_name_falls_back_when_derived(tmp_path: Path) -> None:
    mod_dir = tmp_path / "mod"
    mod_dir.mkdir()
    assert resolve_fork_slug("CON", "12345", None, mod_dir) == "fork-12345"
    assert resolve_fork_slug("aux", "67890", "", mod_dir) == "fork-67890"
    with pytest.raises(ForkValidationError, match="reserved Windows device name"):
        resolve_fork_slug("Normal Name", "12345", "con", mod_dir)


def test_sweep_stale_fork_partials_skips_active_partial(tmp_path: Path) -> None:
    mod_dir = tmp_path / "mod"
    mod_dir.mkdir()
    active_partial = mod_dir / ".codex_fork_busy_deadbeef.partial"
    active_partial.mkdir()
    now = time.time()
    os.utime(active_partial, (now - STALE_PARTIAL_SECONDS - 60, now - STALE_PARTIAL_SECONDS - 60))

    key = mod_fork._partial_key(active_partial)
    with mod_fork._ACTIVE_FORK_PARTIALS_LOCK:
        mod_fork._ACTIVE_FORK_PARTIALS.add(key)
    try:
        removed = sweep_stale_fork_partials(mod_dir, now=now)
        assert removed == []
        assert active_partial.exists()
    finally:
        with mod_fork._ACTIVE_FORK_PARTIALS_LOCK:
            mod_fork._ACTIVE_FORK_PARTIALS.discard(key)

    removed_after = sweep_stale_fork_partials(mod_dir, now=now)
    assert len(removed_after) == 1
    assert not active_partial.exists()


def test_upsert_fork_record_preserves_existing_fields_when_none(tmp_path: Path) -> None:
    store = ModRecordStore(tmp_path)
    store.upsert_fork_record(
        "mod/my-fork.mod",
        upstream_workshop_id="12345",
        upstream_registry_id="mod/ugc_12345.mod",
        upstream_updated=1700000100,
        forked_at="2025-01-01T00:00:00Z",
    )
    loaded = store.upsert_fork_record(
        "mod/my-fork.mod",
        upstream_updated=1700000999,
    )
    rec = loaded.records["mod/my-fork.mod"]
    assert rec.upstream_workshop_id == "12345"
    assert rec.upstream_registry_id == "mod/ugc_12345.mod"
    assert rec.upstream_updated == 1700000999
    assert rec.forked_at == "2025-01-01T00:00:00Z"


def test_fork_api_oserror_during_stage_returns_500_and_race_returns_409(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    from stellaris_codex.api import routers as api_routers
    from stellaris_codex.api.app import create_app
    from stellaris_codex.env import discover_paths

    monkeypatch.setattr(
        api_routers.playsets,
        "resolve_paradox_status_fn",
        lambda: (lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False}),
    )
    game, user, data, ws_content = _setup_fork_api_env(tmp_path)
    paths = discover_paths(game_dir=game, user_dir=user, workshop_dir=ws_content)
    app = create_app(paths=paths, data_root=data)
    state = app.state.codex
    monkeypatch.setattr(state, "start_background_reindex", lambda *a, **kw: True)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})

    # #3: OSError from stage_fork_folder -> 500
    orig_stage = api_routers.playsets.stage_fork_folder

    def stage_oserror(*_a: object, **_kw: object) -> tuple[Path, str]:
        raise OSError("simulated disk error")

    monkeypatch.setattr(api_routers.playsets, "stage_fork_folder", stage_oserror)
    r500 = client.post(
        "/api/mods/fork",
        json={"registry_id": "mod/ugc_683230077.mod", "slug": "err-fork"},
    )
    assert r500.status_code == 500
    assert "Failed to copy mod files" in r500.json()["detail"]

    # #6: Concurrent slug created between staging and commit -> 409 & partial removed
    created_partials: list[Path] = []

    def stage_with_race(*args: object, **kwargs: object) -> tuple[Path, str]:
        partial_dir, rendered = orig_stage(*args, **kwargs)
        created_partials.append(partial_dir)
        (user / "mod" / "race-fork").mkdir(exist_ok=True)
        return partial_dir, rendered

    monkeypatch.setattr(api_routers.playsets, "stage_fork_folder", stage_with_race)
    r409 = client.post(
        "/api/mods/fork",
        json={"registry_id": "mod/ugc_683230077.mod", "slug": "race-fork"},
    )
    assert r409.status_code == 409
    assert created_partials and not created_partials[0].exists()


def test_background_reindex_queues_pending_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    from stellaris_codex.api.state import CodexState
    from stellaris_codex.env import discover_paths

    game, user, data, ws_content = _setup_fork_api_env(tmp_path)
    paths = discover_paths(game_dir=game, user_dir=user, workshop_dir=ws_content)
    state = CodexState(paths=paths, data_root=data)

    entered = threading.Event()
    release = threading.Event()
    calls: list[bool] = []

    def fake_reindex(*, full: bool = False, log_stderr: bool = False, sync_workshop: bool = True) -> None:
        calls.append(sync_workshop)
        if len(calls) == 1:
            entered.set()
            release.wait(timeout=5)

    monkeypatch.setattr(state, "reindex", fake_reindex)
    monkeypatch.setattr(state, "start_background_vanilla_snapshot", lambda: False)

    assert state.start_background_reindex(full=False, sync_workshop=False) is True
    assert entered.wait(timeout=5)
    assert state.start_background_reindex(full=False, sync_workshop=True) is False
    release.set()

    deadline = time.time() + 5
    while len(calls) < 2 and time.time() < deadline:
        time.sleep(0.02)
    assert len(calls) == 2
    assert calls == [False, True]


def test_sorter_and_candidates_match_custom_named_fork(tmp_path: Path) -> None:
    from stellaris_codex.index.cache import LayerManifest
    from stellaris_codex.index.resolver import WorldIndex
    from stellaris_codex.model.types import ModDescriptor, Playset, PlaysetItem
    from stellaris_codex.playsets.sorter import plan_dependency_fix
    from stellaris_codex.validate.candidates import (
        build_active_lookup_maps,
        score_candidates_from_manifests,
    )

    upstream_id = "mod/ugc_100.mod"
    fork_id = "mod/custom-fork.mod"
    dep_id = "mod/ugc_200.mod"

    descriptors = {
        upstream_id: ModDescriptor(
            registry_id=upstream_id,
            name="Base Mod",
            supported_version="v4.5.*",
            remote_file_id="100",
            tags=(),
            picture=None,
            version="1.0",
            path=tmp_path / "u",
            archive=None,
            replace_path=(),
            dependencies=(),
        ),
        fork_id: ModDescriptor(
            registry_id=fork_id,
            name="My Totally Custom Name",
            supported_version="v4.5.*",
            remote_file_id=None,
            tags=(),
            picture=None,
            version="1.0",
            path=tmp_path / "f",
            archive=None,
            replace_path=(),
            dependencies=(),
        ),
        dep_id: ModDescriptor(
            registry_id=dep_id,
            name="Dependent Mod",
            supported_version="v4.5.*",
            remote_file_id="200",
            tags=(),
            picture=None,
            version="1.0",
            path=tmp_path / "d",
            archive=None,
            replace_path=(),
            dependencies=("Base Mod",),
        ),
    }
    (tmp_path / "d").mkdir()
    fork_map = {upstream_id: fork_id}

    # Sorter: dependent loaded before fork -> detected as late and fixed
    ps_sort = Playset(
        slug="s",
        name="S",
        source="local",
        updated_at="2025-01-01T00:00:00Z",
        items=[
            PlaysetItem(type="mod", registry_id=dep_id, enabled=True),
            PlaysetItem(type="mod", registry_id=fork_id, enabled=True),
        ],
    )
    plan = plan_dependency_fix(ps_sort, descriptors, fork_upstream_map=fork_map)
    assert plan.initial_late_count == 1
    assert plan.remaining_late_count == 0
    assert plan.plan_enabled_order == [fork_id, dep_id]

    # Candidates: dep_id is candidate while custom-named fork is enabled -> no disabled_dependencies
    ps_cand = Playset(
        slug="c",
        name="C",
        source="local",
        updated_at="2025-01-01T00:00:00Z",
        items=[PlaysetItem(type="mod", registry_id=fork_id, enabled=True)],
    )
    wi = WorldIndex(layers=[], active_files={}, conflicts=[])
    lookup = build_active_lookup_maps(wi, compat_version="4.5")
    report = score_candidates_from_manifests(
        playset=ps_cand,
        lookup_maps=lookup,
        descriptors=descriptors,
        manifests={
            dep_id: LayerManifest(
                layer_key=dep_id,
                source_kind="dir",
                cache_version=1,
                archive_size=0,
                archive_mtime_ns=0,
                files={},
            )
        },
        fork_upstream_map=fork_map,
    )
    dep_score = next(item for item in report.items if item.registry_id == dep_id)
    assert dep_score.disabled_dependencies == []
    assert dep_score.missing_dependencies == []
