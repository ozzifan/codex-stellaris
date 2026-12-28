from __future__ import annotations

import io
import os
import re
import shutil
import struct
import zipfile
from pathlib import Path

from stellaris_codex.formats.descriptor import parse_descriptor_file
from stellaris_codex.formats.workshop_sync import (
    _MAX_ARCHIVE_DESCRIPTOR_BYTES,
    WorkshopSyncResult,
    sync_workshop_descriptors,
)


def _write_zip(zip_path: Path, entries: dict[str, bytes | str]) -> None:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            payload = data.encode("utf-8") if isinstance(data, str) else data
            zf.writestr(name, payload)


def _write_acf(
    acf_path: Path,
    *,
    installed: list[str] = (),
    details: list[str] = (),
    needs_download: list[str] | None = None,
    needs_update: list[str] | None = None,
) -> None:
    lines = [
        '"AppWorkshop"',
        "{",
        '\t"appid"\t\t"281990"',
        '\t"WorkshopItemsInstalled"',
        "\t{",
    ]
    for wid in installed:
        lines.extend([f'\t\t"{wid}"', "\t\t{", '\t\t\t"timeupdated"\t\t"1700000000"', "\t\t}"])
    lines.append("\t}")
    lines.append('\t"WorkshopItemDetails"')
    lines.append("\t{")
    for wid in details:
        lines.extend([f'\t\t"{wid}"', "\t\t{", '\t\t\t"timeupdated"\t\t"1700000000"', "\t\t}"])
    lines.append("\t}")
    if needs_download is not None:
        lines.append('\t"NeedsDownload"')
        lines.append("\t{")
        for wid in needs_download:
            lines.append(f'\t\t"{wid}"\t\t"1"')
        lines.append("\t}")
    else:
        lines.append('\t"NeedsDownload"\t\t"0"')
    if needs_update is not None:
        lines.append('\t"NeedsUpdate"')
        lines.append("\t{")
        for wid in needs_update:
            lines.append(f'\t\t"{wid}"\t\t"1"')
        lines.append("\t}")
    else:
        lines.append('\t"NeedsUpdate"\t\t"0"')
    lines.append("}")
    acf_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_sync_creates_loose_archive_and_skips_non_mod_dirs(tmp_path: Path):
    user = tmp_path / "user"
    ws = tmp_path / "workshop" / "content" / "281990"
    user.mkdir(parents=True)
    ws.mkdir(parents=True)

    # 1001: loose descriptor.mod with escaped quotes, backslashes, tags, dependencies, replace_path, ignored inner path
    mod1001 = ws / "1001"
    mod1001.mkdir()
    (mod1001 / "descriptor.mod").write_text(
        'name="Test \\"Quoted\\" \\\\ Mod"\n'
        'version="2.1"\n'
        'supported_version="v4.5.*"\n'
        'picture="thumb.png"\n'
        'tags={ "Balance" "Gameplay" }\n'
        'dependencies={ "Base \\"Core\\" Mod" }\n'
        'replace_path="common/traits"\n'
        'path="mod/ignored"\n'
        'remote_file_id="999999"\n',
        encoding="utf-8",
    )

    # 1002: legacy .zip archive
    _write_zip(
        ws / "1002" / "legacy.zip",
        {
            "descriptor.mod": 'name="Legacy Zip"\nsupported_version="v4.5.*"\npath="mod/ignored"\n',
        },
    )

    # 1003: legacy .bin archive with uppercase top-level DESCRIPTOR.MOD
    _write_zip(
        ws / "1003" / "legacy_pack.bin",
        {
            "DESCRIPTOR.MOD": 'name="Legacy Bin"\nsupported_version="v4.4.*"\n',
        },
    )

    # 1004: loose descriptor.mod declaring valid in-folder archive="inner.zip"
    mod1004 = ws / "1004"
    mod1004.mkdir()
    _write_zip(mod1004 / "inner.zip", {"common/dummy.txt": ""})
    (mod1004 / "descriptor.mod").write_text(
        'name="Inner Archive Mod"\n'
        'archive="inner.zip"\n'
        'supported_version="v4.5.*"\n',
        encoding="utf-8",
    )

    # 1005: loose descriptor.mod attempting archive path traversal outside 1005/
    mod1005 = ws / "1005"
    mod1005.mkdir()
    _write_zip(ws / "escape.zip", {"common/dummy.txt": ""})
    (mod1005 / "descriptor.mod").write_text(
        'name="Escaping Archive"\narchive="../escape.zip"\n',
        encoding="utf-8",
    )

    # 3709855159: non-mod tool directory
    (ws / "3709855159" / "celestial_toolbox_generator").mkdir(parents=True)

    # Non-numeric directory ignored by scanner
    (ws / "downloading").mkdir()

    res = sync_workshop_descriptors(user, ws)
    assert isinstance(res, WorkshopSyncResult)
    assert res.synced_at is not None
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", res.synced_at)
    assert res.created == [
        "mod/ugc_1001.mod",
        "mod/ugc_1002.mod",
        "mod/ugc_1003.mod",
        "mod/ugc_1004.mod",
    ]
    assert res.updated == []
    assert res.pruned == []
    assert res.skipped_non_mods == ["3709855159"]
    assert not (user / "mod" / "ugc_1005.mod").exists()
    assert not (user / "mod" / "ugc_3709855159.mod").exists()
    assert any("1005" in w for w in res.warnings)

    d1001 = parse_descriptor_file(user / "mod" / "ugc_1001.mod", user_dir=user)
    assert d1001.parse_warnings == []
    assert d1001.name == 'Test "Quoted" \\ Mod'
    assert d1001.version == "2.1"
    assert d1001.supported_version == "v4.5.*"
    assert d1001.picture == "thumb.png"
    assert d1001.tags == ["Balance", "Gameplay"]
    assert d1001.dependencies == ['Base "Core" Mod']
    assert d1001.replace_path == ["common/traits"]
    assert d1001.path == mod1001.resolve()
    assert d1001.archive is None
    assert d1001.remote_file_id == "1001"

    d1002 = parse_descriptor_file(user / "mod" / "ugc_1002.mod", user_dir=user)
    assert d1002.parse_warnings == []
    assert d1002.archive == (ws / "1002" / "legacy.zip").resolve()
    assert d1002.path is None
    assert d1002.remote_file_id == "1002"

    d1003 = parse_descriptor_file(user / "mod" / "ugc_1003.mod", user_dir=user)
    assert d1003.parse_warnings == []
    assert d1003.archive == (ws / "1003" / "legacy_pack.bin").resolve()
    assert d1003.path is None
    assert d1003.remote_file_id == "1003"

    d1004 = parse_descriptor_file(user / "mod" / "ugc_1004.mod", user_dir=user)
    assert d1004.parse_warnings == []
    assert d1004.archive == (mod1004 / "inner.zip").resolve()
    assert d1004.path is None
    assert d1004.remote_file_id == "1004"

    # Re-running sync is idempotent with zero metadata drift
    res_again = sync_workshop_descriptors(user, ws)
    assert res_again.created == []
    assert res_again.updated == []
    assert res_again.pruned == []
    assert res_again.metadata_drift == []
    assert res_again.unchanged_count == 4


def test_corrupt_sibling_zip_does_not_block_valid_archive_mod(tmp_path: Path):
    user = tmp_path / "user"
    ws = tmp_path / "workshop" / "content" / "281990"
    user.mkdir(parents=True)
    mod2001 = ws / "2001"
    mod2001.mkdir(parents=True)

    (mod2001 / "00_broken.zip").write_bytes(b"corrupt-not-a-zip")
    _write_zip(
        mod2001 / "01_valid.zip",
        {"descriptor.mod": 'name="Valid After Broken"\nsupported_version="v4.5.*"\n'},
    )

    res = sync_workshop_descriptors(user, ws)
    assert res.created == ["mod/ugc_2001.mod"]
    assert any("00_broken.zip" in w for w in res.warnings)
    parsed = parse_descriptor_file(user / "mod" / "ugc_2001.mod", user_dir=user)
    assert parsed.parse_warnings == []
    assert parsed.name == "Valid After Broken"
    assert parsed.archive == (mod2001 / "01_valid.zip").resolve()


def test_hand_edited_ugc_metadata_preserved_while_broken_pointer_repaired(tmp_path: Path):
    user = tmp_path / "user"
    mod_dir = user / "mod"
    ws = tmp_path / "workshop" / "content" / "281990"
    mod_dir.mkdir(parents=True)
    (ws / "1001").mkdir(parents=True)
    (ws / "1002").mkdir(parents=True)

    (ws / "1001" / "descriptor.mod").write_text(
        'name="Mod One"\nversion="2.0"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    (ws / "1002" / "descriptor.mod").write_text(
        'name="Mod Two"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )

    ugc_1001 = mod_dir / "ugc_1001.mod"
    ugc_1001.write_text(
        'name="Mod One"\n'
        'version="1.0"\n'
        'supported_version="v4.6.*"\n'
        f'path="{(ws / "1001").resolve().as_posix()}"\n'
        'remote_file_id="1001"\n',
        encoding="utf-8",
    )
    before_bytes = ugc_1001.read_bytes()
    before_mtime_ns = ugc_1001.stat().st_mtime_ns

    ugc_1002 = mod_dir / "ugc_1002.mod"
    ugc_1002.write_text(
        'name="Mod Two"\n'
        'supported_version="v4.5.*"\n'
        f'path="{(ws / "1002_missing").resolve().as_posix()}"\n'
        'remote_file_id="1002"\n',
        encoding="utf-8",
    )

    res = sync_workshop_descriptors(user, ws, backup_root=tmp_path / "bk")
    assert ugc_1001.read_bytes() == before_bytes
    assert ugc_1001.stat().st_mtime_ns == before_mtime_ns
    assert res.unchanged_count == 1
    assert res.metadata_drift == ["mod/ugc_1001.mod"]
    assert res.updated == ["mod/ugc_1002.mod"]

    repaired = parse_descriptor_file(ugc_1002, user_dir=user)
    assert repaired.parse_warnings == []
    assert repaired.path == (ws / "1002").resolve()


def test_case_and_slash_insensitive_pointer_match_and_prune(tmp_path: Path):
    user = tmp_path / "user"
    mod_dir = user / "mod"
    ws = tmp_path / "workshop" / "content" / "281990"
    acf = tmp_path / "workshop" / "appworkshop_281990.acf"
    mod_dir.mkdir(parents=True)
    (ws / "1001").mkdir(parents=True)
    (ws / "1001" / "descriptor.mod").write_text(
        'name="Case Test"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    _write_acf(acf, installed=["1001"], details=["1001"])

    target_str = str((ws / "1001").resolve())
    if os.name == "nt":
        target_str = target_str.swapcase().replace("/", "\\")

    ugc_1001 = mod_dir / "ugc_1001.mod"
    ugc_1001.write_text(
        'name="Case Test"\n'
        'supported_version="v4.5.*"\n'
        f'path="{target_str}"\n'
        'remote_file_id="1001"\n',
        encoding="utf-8",
    )
    before_bytes = ugc_1001.read_bytes()
    before_mtime_ns = ugc_1001.stat().st_mtime_ns

    res = sync_workshop_descriptors(user, ws, appworkshop_acf=acf)
    assert res.created == []
    assert res.updated == []
    assert res.unchanged_count == 1
    assert ugc_1001.read_bytes() == before_bytes
    assert ugc_1001.stat().st_mtime_ns == before_mtime_ns

    # Now unsubscribe/remove folder & ACF entry -> pruned
    shutil.rmtree(ws / "1001")
    _write_acf(acf, installed=[], details=[])
    res2 = sync_workshop_descriptors(
        user, ws, appworkshop_acf=acf, backup_root=tmp_path / "bk"
    )
    assert res2.pruned == ["mod/ugc_1001.mod"]
    assert not ugc_1001.exists()


def test_acf_verified_orphan_pruning_guards(tmp_path: Path):
    user = tmp_path / "user"
    mod_dir = user / "mod"
    ws = tmp_path / "workshop" / "content" / "281990"
    acf = tmp_path / "workshop" / "appworkshop_281990.acf"
    outside = tmp_path / "outside_mods"
    mod_dir.mkdir(parents=True)
    ws.mkdir(parents=True)
    (outside / "local_mod").mkdir(parents=True)
    (outside / "9999").mkdir(parents=True)

    # 1001: deleted from ws AND absent from ACF -> MUST be pruned
    (mod_dir / "ugc_1001.mod").write_text(
        f'name="Unsubscribed"\npath="{(ws / "1001").resolve().as_posix()}"\nremote_file_id="1001"\n',
        encoding="utf-8",
    )
    # 1002: missing from ws BUT present in WorkshopItemsInstalled -> MUST NOT be pruned
    (mod_dir / "ugc_1002.mod").write_text(
        f'name="In Installed"\npath="{(ws / "1002").resolve().as_posix()}"\nremote_file_id="1002"\n',
        encoding="utf-8",
    )
    # 1003: missing from ws AND present only in WorkshopItemDetails -> MUST be pruned
    (mod_dir / "ugc_1003.mod").write_text(
        f'name="In Details"\npath="{(ws / "1003").resolve().as_posix()}"\nremote_file_id="1003"\n',
        encoding="utf-8",
    )
    # 1004: missing from ws BUT present in NeedsDownload -> MUST NOT be pruned
    (mod_dir / "ugc_1004.mod").write_text(
        f'name="Downloading"\npath="{(ws / "1004").resolve().as_posix()}"\nremote_file_id="1004"\n',
        encoding="utf-8",
    )
    # 1005: missing from ws BUT present in NeedsUpdate -> MUST NOT be pruned
    (mod_dir / "ugc_1005.mod").write_text(
        f'name="Updating"\npath="{(ws / "1005").resolve().as_posix()}"\nremote_file_id="1005"\n',
        encoding="utf-8",
    )
    # Local / patch / external ugc_*.mod -> NEVER pruned
    (mod_dir / "my_local.mod").write_text(
        f'name="Local"\npath="{(outside / "local_mod").resolve().as_posix()}"\n',
        encoding="utf-8",
    )
    (mod_dir / "codex_patch_alpha.mod").write_text(
        f'name="Patch"\npath="{(mod_dir / "codex_patch_alpha").resolve().as_posix()}"\n',
        encoding="utf-8",
    )
    (mod_dir / "ugc_9999.mod").write_text(
        f'name="External Existing"\npath="{(outside / "9999").resolve().as_posix()}"\nremote_file_id="9999"\n',
        encoding="utf-8",
    )
    (mod_dir / "ugc_9998.mod").write_text(
        f'name="External Missing"\npath="{(outside / "9998").resolve().as_posix()}"\nremote_file_id="9998"\n',
        encoding="utf-8",
    )
    # Mixed in-workshop archive + external path -> MUST NOT be pruned
    (mod_dir / "ugc_9997.mod").write_text(
        'name="Mixed External Path"\n'
        f'archive="{(ws / "9997" / "mod.zip").resolve().as_posix()}"\n'
        f'path="{(outside / "9997").resolve().as_posix()}"\n'
        'remote_file_id="9997"\n',
        encoding="utf-8",
    )

    # Guard 1: missing workshop_dir -> zero files pruned, synced_at is None
    res_missing_ws = sync_workshop_descriptors(user, tmp_path / "missing_ws", appworkshop_acf=acf)
    assert res_missing_ws.pruned == []
    assert res_missing_ws.synced_at is None
    assert (mod_dir / "ugc_1001.mod").exists()

    # Guard 2: appworkshop_acf is None -> zero files pruned
    res_none_acf = sync_workshop_descriptors(user, ws, appworkshop_acf=None)
    assert res_none_acf.pruned == []
    assert (mod_dir / "ugc_1001.mod").exists()

    # Guard 3: appworkshop_acf path missing on disk -> zero files pruned
    res_missing_acf = sync_workshop_descriptors(user, ws, appworkshop_acf=acf)
    assert res_missing_acf.pruned == []
    assert (mod_dir / "ugc_1001.mod").exists()

    # Guard 4: corrupt VDF -> zero files pruned + warning
    acf.write_text('"AppWorkshop" { "broken"\n', encoding="utf-8")
    res_corrupt_acf = sync_workshop_descriptors(user, ws, appworkshop_acf=acf)
    assert res_corrupt_acf.pruned == []
    assert res_corrupt_acf.warnings
    assert (mod_dir / "ugc_1001.mod").exists()

    # Valid ACF -> ugc_1001.mod and ugc_1003.mod are pruned
    _write_acf(
        acf,
        installed=["1002"],
        details=["1003"],
        needs_download=["1004"],
        needs_update=["1005"],
    )
    res_valid = sync_workshop_descriptors(
        user, ws, appworkshop_acf=acf, backup_root=tmp_path / "bk"
    )
    assert res_valid.pruned == ["mod/ugc_1001.mod", "mod/ugc_1003.mod"]
    assert not (mod_dir / "ugc_1001.mod").exists()
    assert not (mod_dir / "ugc_1003.mod").exists()
    for preserved in (
        "ugc_1002.mod",
        "ugc_1004.mod",
        "ugc_1005.mod",
        "my_local.mod",
        "codex_patch_alpha.mod",
        "ugc_9999.mod",
        "ugc_9998.mod",
        "ugc_9997.mod",
    ):
        assert (mod_dir / preserved).exists()


def test_sync_fallback_name_oversized_zip_and_external_ugc_protection(tmp_path: Path):
    user = tmp_path / "user"
    mod_dir = user / "mod"
    ws = tmp_path / "workshop" / "content" / "281990"
    outside = tmp_path / "outside"
    mod_dir.mkdir(parents=True)
    ws.mkdir(parents=True)
    (outside / "3002").mkdir(parents=True)

    # 3001: descriptor.mod omitting name -> fallback "Workshop Mod 3001"
    (ws / "3001").mkdir()
    (ws / "3001" / "descriptor.mod").write_text('supported_version="v4.5.*"\n', encoding="utf-8")

    # 3002: workshop folder exists, but user has external ugc_3002.mod pointing outside ws -> never touched
    (ws / "3002").mkdir()
    (ws / "3002" / "descriptor.mod").write_text('name="WS 3002"\n', encoding="utf-8")
    ext_mod = mod_dir / "ugc_3002.mod"
    ext_content = (
        'name="My Local Fork"\n'
        f'path="{(outside / "3002").resolve().as_posix()}"\n'
        'remote_file_id="3002"\n'
    )
    ext_mod.write_text(ext_content, encoding="utf-8")

    # 3003: archive containing oversized descriptor.mod (> 1_048_576 bytes) -> skipped
    oversized = 'name="Too Big"\n' + ("# pad\n" * 200_000)
    assert len(oversized.encode("utf-8")) > 1_048_576
    _write_zip(ws / "3003" / "huge.zip", {"descriptor.mod": oversized})

    res = sync_workshop_descriptors(user, ws)
    assert res.created == ["mod/ugc_3001.mod"]
    assert res.updated == []
    assert ext_mod.read_text(encoding="utf-8") == ext_content
    assert not (mod_dir / "ugc_3003.mod").exists()
    assert res.skipped_non_mods == ["3003"]
    assert any("3003" in w for w in res.warnings)

    d3001 = parse_descriptor_file(mod_dir / "ugc_3001.mod", user_dir=user)
    assert d3001.name == "Workshop Mod 3001"
    assert d3001.parse_warnings == []


def test_zip_stream_cap_and_unsupported_or_truncated_zip_continues(tmp_path: Path, monkeypatch):
    user = tmp_path / "user"
    ws = tmp_path / "workshop" / "content" / "281990"
    user.mkdir(parents=True)

    # 4001: unsupported compression method (9 = Deflate64 -> NotImplementedError) before valid zip
    mod4001 = ws / "4001"
    mod4001.mkdir(parents=True)
    bad_method_zip = mod4001 / "00_deflate64.zip"
    _write_zip(bad_method_zip, {"descriptor.mod": 'name="Ignored"\n'})
    raw = bytearray(bad_method_zip.read_bytes())
    lfh = raw.index(b"PK\x03\x04")
    cdfh = raw.index(b"PK\x01\x02")
    raw[lfh + 8 : lfh + 10] = struct.pack("<H", 9)
    raw[cdfh + 10 : cdfh + 12] = struct.pack("<H", 9)
    bad_method_zip.write_bytes(bytes(raw))
    _write_zip(
        mod4001 / "01_valid.zip",
        {"descriptor.mod": 'name="Valid After Deflate64"\nsupported_version="v4.5.*"\n'},
    )

    # 4002: EOFError during zip member read before valid zip
    mod4002 = ws / "4002"
    mod4002.mkdir(parents=True)
    _write_zip(mod4002 / "00_eof.zip", {"descriptor.mod": 'name="EOF"\n'})
    _write_zip(
        mod4002 / "01_valid.zip",
        {"descriptor.mod": 'name="Valid After EOF"\nsupported_version="v4.5.*"\n'},
    )

    # 4003: spoofed small central-directory header whose stream yields > _MAX_ARCHIVE_DESCRIPTOR_BYTES
    mod4003 = ws / "4003"
    mod4003.mkdir(parents=True)
    _write_zip(mod4003 / "00_spoofed.zip", {"descriptor.mod": 'name="SmallHeader"\n'})
    _write_zip(
        mod4003 / "01_valid.zip",
        {"descriptor.mod": 'name="Valid After Spoof"\nsupported_version="v4.5.*"\n'},
    )

    real_open = zipfile.ZipFile.open

    def patched_open(self: zipfile.ZipFile, name, mode="r", pwd=None, *, force_zip64=False):
        fname = Path(self.filename).name if self.filename else ""
        if fname == "00_eof.zip":
            raise EOFError("Simulated truncated stream")
        if fname == "00_spoofed.zip":
            return io.BytesIO(b"# spoofed\n" * ((_MAX_ARCHIVE_DESCRIPTOR_BYTES // 10) + 100))
        return real_open(self, name, mode=mode, pwd=pwd, force_zip64=force_zip64)

    monkeypatch.setattr(zipfile.ZipFile, "open", patched_open)

    res = sync_workshop_descriptors(user, ws)
    assert res.created == ["mod/ugc_4001.mod", "mod/ugc_4002.mod", "mod/ugc_4003.mod"]
    assert any("00_deflate64.zip" in w for w in res.warnings)
    assert any("00_eof.zip" in w for w in res.warnings)
    assert any("00_spoofed.zip" in w for w in res.warnings)

    assert parse_descriptor_file(user / "mod" / "ugc_4001.mod", user_dir=user).archive == (
        mod4001 / "01_valid.zip"
    ).resolve()
    assert parse_descriptor_file(user / "mod" / "ugc_4002.mod", user_dir=user).archive == (
        mod4002 / "01_valid.zip"
    ).resolve()
    assert parse_descriptor_file(user / "mod" / "ugc_4003.mod", user_dir=user).archive == (
        mod4003 / "01_valid.zip"
    ).resolve()


def _setup_repair_and_prune(tmp_path: Path):
    user = tmp_path / "user"
    mod_dir = user / "mod"
    ws = tmp_path / "workshop" / "content" / "281990"
    acf = tmp_path / "workshop" / "appworkshop_281990.acf"
    mod_dir.mkdir(parents=True)
    (ws / "1002").mkdir(parents=True)
    (ws / "1002" / "descriptor.mod").write_text('name="Two"\n', encoding="utf-8")
    repair = (
        'name="Two"\nsupported_version="v9.*"\n'
        f'path="{(ws / "gone").resolve().as_posix()}"\nremote_file_id="1002"\n'
    )
    prune = (
        f'name="Old"\npath="{(ws / "1001").resolve().as_posix()}"\nremote_file_id="1001"\n'
    )
    (mod_dir / "ugc_1002.mod").write_text(repair, encoding="utf-8")
    (mod_dir / "ugc_1001.mod").write_text(prune, encoding="utf-8")
    _write_acf(acf, installed=["1002"], details=["1002"])
    return user, ws, acf, mod_dir, repair, prune


def test_prune_and_repair_back_up_originals_outside_mod_dir(tmp_path: Path):
    user, ws, acf, mod_dir, repair, prune = _setup_repair_and_prune(tmp_path)
    root = tmp_path / "backups" / "workshop_sync"
    res = sync_workshop_descriptors(user, ws, appworkshop_acf=acf, backup_root=root)
    assert res.pruned == ["mod/ugc_1001.mod"]
    assert res.updated == ["mod/ugc_1002.mod"]
    assert res.backup_dir is not None
    bdir = Path(res.backup_dir)
    assert bdir.parent == root
    assert (bdir / "ugc_1001.mod").read_text(encoding="utf-8") == prune
    assert (bdir / "ugc_1002.mod").read_text(encoding="utf-8") == repair
    assert not any(p.name.startswith("ugc_") and p.parent != mod_dir for p in mod_dir.rglob("*"))


def test_unwritable_backup_leaves_files_untouched(tmp_path: Path):
    user, ws, acf, mod_dir, repair, prune = _setup_repair_and_prune(tmp_path)
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    res = sync_workshop_descriptors(user, ws, appworkshop_acf=acf, backup_root=blocker / "sub")
    assert res.pruned == [] and res.updated == []
    assert res.backup_dir is None
    assert (mod_dir / "ugc_1001.mod").read_text(encoding="utf-8") == prune
    assert (mod_dir / "ugc_1002.mod").read_text(encoding="utf-8") == repair
    assert any("Skipped pruning mod/ugc_1001.mod" in w for w in res.warnings)
    assert any("Skipped updating mod/ugc_1002.mod" in w for w in res.warnings)


def test_missing_backup_root_fails_closed(tmp_path: Path):
    user, ws, acf, mod_dir, repair, prune = _setup_repair_and_prune(tmp_path)
    res = sync_workshop_descriptors(user, ws, appworkshop_acf=acf)
    assert res.pruned == [] and res.updated == []
    assert (mod_dir / "ugc_1001.mod").read_text(encoding="utf-8") == prune
    assert (mod_dir / "ugc_1002.mod").read_text(encoding="utf-8") == repair


def test_backup_rotation_keeps_newest_folders(tmp_path: Path):
    user, ws, acf, mod_dir, repair, prune = _setup_repair_and_prune(tmp_path)
    root = tmp_path / "backups" / "workshop_sync"
    for i in range(12):
        (root / f"2020010{i:02d}T000000000000Z").mkdir(parents=True)
    res = sync_workshop_descriptors(user, ws, appworkshop_acf=acf, backup_root=root)
    folders = sorted(p.name for p in root.iterdir())
    assert len(folders) == 10
    assert Path(res.backup_dir).name in folders
    assert "2020010" + "00T000000000000Z" not in folders


def test_present_but_invalid_workshop_folder_is_not_pruned(tmp_path: Path):
    user, ws = tmp_path / "user", tmp_path / "workshop" / "content" / "281990"
    (user / "mod").mkdir(parents=True)
    (ws / "1001").mkdir(parents=True)  # present, but holds no descriptor
    acf = tmp_path / "workshop" / "appworkshop_281990.acf"
    _write_acf(acf, installed=["2"])
    descriptor = user / "mod" / "ugc_1001.mod"
    descriptor.write_text(
        f'name="Kept"\npath="{(ws / "1001").resolve().as_posix()}"\nremote_file_id="1001"\n',
        encoding="utf-8",
    )
    res = sync_workshop_descriptors(user, ws, appworkshop_acf=acf, backup_root=tmp_path / "bak")
    assert res.pruned == []
    assert descriptor.is_file()

    (ws / "1001").rmdir()
    res = sync_workshop_descriptors(user, ws, appworkshop_acf=acf, backup_root=tmp_path / "bak")
    assert res.pruned == ["mod/ugc_1001.mod"]


def test_iterdir_oserror_on_mod_dir_fails_safe(tmp_path: Path, monkeypatch):
    user, ws = tmp_path / "user", tmp_path / "workshop" / "content" / "281990"
    mod_dir = user / "mod"
    mod_dir.mkdir(parents=True)
    ws.mkdir(parents=True)
    acf = tmp_path / "workshop" / "appworkshop_281990.acf"
    _write_acf(acf, installed=["2"])
    descriptor = mod_dir / "ugc_1001.mod"
    descriptor.write_text(
        f'name="Kept"\npath="{(ws / "1001").resolve().as_posix()}"\nremote_file_id="1001"\n',
        encoding="utf-8",
    )

    orig_iterdir = Path.iterdir

    def _failing_iterdir(self: Path):
        if self == mod_dir:
            raise OSError("permission denied")
        return orig_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", _failing_iterdir)
    res = sync_workshop_descriptors(user, ws, appworkshop_acf=acf, backup_root=tmp_path / "bak")
    assert res.pruned == []
    assert any("Failed to scan" in w for w in res.warnings)
    assert descriptor.is_file()


def test_iterdir_oserror_on_workshop_dir_fails_safe(tmp_path: Path, monkeypatch):
    user, ws = tmp_path / "user", tmp_path / "workshop" / "content" / "281990"
    mod_dir = user / "mod"
    mod_dir.mkdir(parents=True)
    ws.mkdir(parents=True)
    acf = tmp_path / "workshop" / "appworkshop_281990.acf"
    _write_acf(acf, installed=["2"])
    descriptor = mod_dir / "ugc_1001.mod"
    descriptor.write_text(
        f'name="Kept"\npath="{(ws / "1001").resolve().as_posix()}"\nremote_file_id="1001"\n',
        encoding="utf-8",
    )

    orig_iterdir = Path.iterdir

    def _failing_iterdir(self: Path):
        if self == ws:
            raise OSError("i/o error")
        return orig_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", _failing_iterdir)
    res = sync_workshop_descriptors(user, ws, appworkshop_acf=acf, backup_root=tmp_path / "bak")
    assert res.pruned == []
    assert any("Failed to scan Workshop directory" in w for w in res.warnings)
    assert descriptor.is_file()
