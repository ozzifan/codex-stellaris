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
