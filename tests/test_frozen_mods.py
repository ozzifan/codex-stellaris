from __future__ import annotations

import errno
import json
import os
import shutil
import sys
import time
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from stellaris_codex import backups, frozen_mods
from stellaris_codex.formats.descriptor import discover_descriptors, parse_descriptor_file
from stellaris_codex.model.types import ModDescriptor


def _make_descriptor(
    registry_id: str,
    name: str,
    *,
    version: str = "1.0.0",
    supported_version: str = "3.14.*",
    remote_file_id: str | None = None,
    tags: list[str] | None = None,
    dependencies: list[str] | None = None,
    picture: str | None = None,
    replace_path: list[str] | None = None,
    path: Path | None = None,
    archive: Path | None = None,
) -> ModDescriptor:
    return ModDescriptor(
        registry_id=registry_id,
        name=name,
        version=version,
        supported_version=supported_version,
        remote_file_id=remote_file_id,
        tags=tags if tags is not None else ["Gameplay"],
        dependencies=dependencies if dependencies is not None else ["Base Mod"],
        picture=picture or "thumbnail.png",
        replace_path=replace_path if replace_path is not None else ["common/traits", "events"],
        path=path,
        archive=archive,
    )


def _write_loose_mod(root: Path, files: dict[str, bytes | str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            target.write_text(content, encoding="utf-8")
        else:
            target.write_bytes(content)
    return root


def _write_zip(path: Path, files: dict[str, bytes | str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, content in files.items():
            zf.writestr(rel, content.encode("utf-8") if isinstance(content, str) else content)
    return path


def test_freeze_loose_archive_and_patch_digests(tmp_path: Path) -> None:
    store = tmp_path / "frozen"
    loose_src = _write_loose_mod(
        tmp_path / "ws" / "12345",
        {"common/a.txt": "alpha", "descriptor.mod": 'name="Loose"\n'},
    )
    desc_loose = _make_descriptor("mod/ugc_12345.mod", "Loose", remote_file_id="12345", path=loose_src)
    res_loose = frozen_mods.freeze_version(
        loose_src, kind="workshop", store_key="12345", base_descriptor=desc_loose, store_root=store
    )
    assert not res_loose.reused
    assert res_loose.copied_files == 2
    assert res_loose.hardlinked_files == 0
    assert frozen_mods.DIGEST_RE.match(res_loose.version.digest)
    assert res_loose.version.frozen_ref == f"12345/{res_loose.version.digest}"
    assert not res_loose.version.is_archive

    # Archive mod
    zip_src = _write_zip(tmp_path / "ws" / "67890" / "mod.zip", {"common/b.txt": "beta"})
    desc_zip = _make_descriptor("mod/ugc_67890.mod", "Zipped", remote_file_id="67890", archive=zip_src)
    res_zip = frozen_mods.freeze_version(
        zip_src, kind="workshop", store_key="67890", base_descriptor=desc_zip, store_root=store
    )
    assert not res_zip.reused
    assert res_zip.version.is_archive
    assert res_zip.version.archive_name == "mod.zip"
    assert res_zip.copied_files == 1

    # Deployed Codex patch folder
    patch_src = _write_loose_mod(tmp_path / "patches" / "my_patch", {"common/c.txt": "gamma"})
    desc_patch = _make_descriptor(
        "mod/codex_patch_my_patch.mod", "Codex Patch", remote_file_id="999999", path=patch_src
    )
    res_patch = frozen_mods.freeze_version(
        patch_src,
        kind="patch",
        store_key="patch_my_patch",
        base_descriptor=desc_patch,
        store_root=store,
    )
    assert not res_patch.reused
    assert res_patch.version.kind == "patch"
    assert res_patch.version.frozen_ref.startswith("patch_my_patch/")
    assert "remote_file_id" not in res_patch.version.descriptor


def test_known_digest_reuse_creates_no_partial(tmp_path: Path) -> None:
    store = tmp_path / "frozen"
    src = _write_loose_mod(tmp_path / "ws" / "111", {"a.txt": "hello"})
    desc = _make_descriptor("mod/ugc_111.mod", "Reuse Mod", remote_file_id="111", path=src)

    first = frozen_mods.freeze_version(
        src, kind="workshop", store_key="111", base_descriptor=desc, store_root=store
    )
    digest = first.version.digest

    mkdir_calls: list[str] = []
    real_mkdir = os.mkdir

    def spy_mkdir(path: str, *args, **kwargs):  # type: ignore[no-untyped-def]
        mkdir_calls.append(str(path))
        return real_mkdir(path, *args, **kwargs)

    with patch("stellaris_codex.frozen_mods.os.mkdir", side_effect=spy_mkdir):
        second = frozen_mods.freeze_version(
            src,
            kind="workshop",
            store_key="111",
            base_descriptor=desc,
            store_root=store,
            known_digest=digest,
        )

    assert second.reused is True
    assert second.hardlinked_files == 0
    assert second.copied_files == 0
    assert second.version.digest == digest
    assert not any(".partial" in p for p in mkdir_calls)


def test_hardlink_dedup_and_unique_bytes_accounting(tmp_path: Path) -> None:
    store = tmp_path / "frozen"
    shared_payload = b"S" * 4096
    v1_payload = b"1" * 1024
    v2_payload = b"2" * 2048

    src = _write_loose_mod(
        tmp_path / "ws" / "222",
        {"shared.bin": shared_payload, "changing.bin": v1_payload},
    )
    desc = _make_descriptor("mod/ugc_222.mod", "Dedup Mod", remote_file_id="222", path=src)
    r1 = frozen_mods.freeze_version(
        src, kind="workshop", store_key="222", base_descriptor=desc, store_root=store
    )

    # Modify only changing.bin; shared.bin remains identical.
    (src / "changing.bin").write_bytes(v2_payload)
    r2 = frozen_mods.freeze_version(
        src, kind="workshop", store_key="222", base_descriptor=desc, store_root=store
    )
    assert r2.reused is False
    assert r2.hardlinked_files == 1
    assert r2.copied_files == 1

    s1 = os.stat(r1.version.snapshot_dir / "content" / "shared.bin")
    s2 = os.stat(r2.version.snapshot_dir / "content" / "shared.bin")
    assert (s1.st_dev, s1.st_ino) == (s2.st_dev, s2.st_ino)

    versions, total_bytes, unique_bytes = frozen_mods.list_frozen_versions(store)
    assert len(versions) == 2
    assert total_bytes == (len(shared_payload) + len(v1_payload)) + (len(shared_payload) + len(v2_payload))
    assert unique_bytes == total_bytes - len(shared_payload)


def test_hardlink_exdev_falls_back_to_copy2(tmp_path: Path) -> None:
    store = tmp_path / "frozen"
    src = _write_loose_mod(tmp_path / "ws" / "333", {"shared.txt": "same", "ver.txt": "v1"})
    desc = _make_descriptor("mod/ugc_333.mod", "Exdev Mod", remote_file_id="333", path=src)
    frozen_mods.freeze_version(
        src, kind="workshop", store_key="333", base_descriptor=desc, store_root=store
    )

    (src / "ver.txt").write_text("v2", encoding="utf-8")
    with patch("stellaris_codex.frozen_mods.os.link", side_effect=OSError(errno.EXDEV, "cross-device")):
        r2 = frozen_mods.freeze_version(
            src, kind="workshop", store_key="333", base_descriptor=desc, store_root=store
        )

    assert r2.reused is False
    assert r2.hardlinked_files == 0
    assert r2.copied_files == 2
    _, total_bytes, unique_bytes = frozen_mods.list_frozen_versions(store)
    assert unique_bytes == total_bytes


def test_source_changed_during_copy_aborts_and_cleans_partial(tmp_path: Path) -> None:
    store = tmp_path / "frozen"
    src = _write_loose_mod(tmp_path / "ws" / "444", {"data.txt": "initial"})
    desc = _make_descriptor("mod/ugc_444.mod", "Mutating Mod", remote_file_id="444", path=src)

    real_copy = frozen_mods._copy_and_hash_lp

    def mutating_copy(s: Path, d: Path) -> tuple[int, str]:
        result = real_copy(s, d)
        (src / "data.txt").write_text("mutated-mid-copy!!", encoding="utf-8")
        return result

    with patch("stellaris_codex.frozen_mods._copy_and_hash_lp", side_effect=mutating_copy):
        with pytest.raises(frozen_mods.FrozenModChangedError):
            frozen_mods.freeze_version(
                src, kind="workshop", store_key="444", base_descriptor=desc, store_root=store
            )

    key_dir = store / "444"
    assert not any(p.name.endswith(".partial") for p in key_dir.iterdir())
    assert not frozen_mods.store_has_snapshots(store)


def test_sweep_stale_partial_and_incomplete_digest(tmp_path: Path) -> None:
    store = tmp_path / "frozen"
    key_dir = store / "555"
    stale_partial = key_dir / f"staging-{'a' * 32}.partial"
    fresh_partial = key_dir / f"staging-{'b' * 32}.partial"
    incomplete_digest = key_dir / "deadbeef0123"
    stale_partial.mkdir(parents=True)
    fresh_partial.mkdir(parents=True)
    incomplete_digest.mkdir(parents=True)

    old_time = time.time() - frozen_mods.STALE_PARTIAL_SECONDS - 60
    os.utime(stale_partial, (old_time, old_time))

    # sweep=False leaves everything untouched.
    versions, _, _ = frozen_mods.list_frozen_versions(store, sweep=False)
    assert versions == []
    assert stale_partial.is_dir()
    assert fresh_partial.is_dir()
    assert incomplete_digest.is_dir()

    # sweep=True removes stale partial and incomplete digest, keeps fresh partial.
    versions, _, _ = frozen_mods.list_frozen_versions(store, sweep=True)
    assert versions == []
    assert not stale_partial.exists()
    assert fresh_partial.is_dir()
    assert not incomplete_digest.exists()


def test_missing_content_or_archive_rejected_by_load_and_reuse(tmp_path: Path) -> None:
    store = tmp_path / "frozen"
    src = _write_loose_mod(tmp_path / "ws" / "901", {"common/x.txt": "x"})
    desc = _make_descriptor("mod/ugc_901.mod", "Loose Mod", remote_file_id="901", path=src)
    res = frozen_mods.freeze_version(
        src, kind="workshop", store_key="901", base_descriptor=desc, store_root=store
    )
    shutil.rmtree(res.version.snapshot_dir / "content")
    assert (res.version.snapshot_dir / "meta.json").is_file()

    with pytest.raises(frozen_mods.FrozenModError, match="files missing"):
        frozen_mods.load_frozen_descriptor(
            store, "901", res.version.digest, "mod/ugc_901.mod"
        )
    with pytest.raises(frozen_mods.FrozenModError, match="files missing"):
        frozen_mods.freeze_version(
            src,
            kind="workshop",
            store_key="901",
            base_descriptor=desc,
            store_root=store,
            known_digest=res.version.digest,
        )

    # Archive mod missing its archive file inside content/
    arch_file = tmp_path / "ws" / "902" / "mod.zip"
    arch_file.parent.mkdir(parents=True)
    arch_file.write_bytes(b"PK\x03\x04fakezip")
    arch_desc = _make_descriptor("mod/ugc_902.mod", "Arch Mod", remote_file_id="902", archive=arch_file)
    arch_res = frozen_mods.freeze_version(
        arch_file, kind="workshop", store_key="902", base_descriptor=arch_desc, store_root=store
    )
    (arch_res.version.snapshot_dir / "content" / "mod.zip").unlink()

    with pytest.raises(frozen_mods.FrozenModError, match="files missing"):
        frozen_mods.load_frozen_descriptor(
            store, "902", arch_res.version.digest, "mod/ugc_902.mod"
        )


def test_freeze_version_retries_temporary_permission_error(tmp_path: Path, monkeypatch) -> None:
    store = tmp_path / "frozen"
    src = _write_loose_mod(tmp_path / "ws" / "888", {"common/x.txt": "hello"})
    desc = _make_descriptor("mod/ugc_888.mod", "Retry Mod", remote_file_id="888", path=src)
    real_rename, calls = Path.rename, []

    def rename(self: Path, target: Path) -> Path:
        calls.append(self)
        if len(calls) <= 2:
            raise PermissionError(5, "Access is denied")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    monkeypatch.setattr("time.sleep", lambda s: None)

    result = frozen_mods.freeze_version(
        src, kind="workshop", store_key="888", base_descriptor=desc, store_root=store
    )
    assert result.reused is False
    assert len(calls) == 3
    assert result.version.snapshot_dir.is_dir()
    assert not any(p.name.endswith(".partial") for p in (store / "888").iterdir())


def test_descriptor_prefers_live_ugc_and_repoints_on_move(tmp_path: Path) -> None:
    user_dir = tmp_path / "user"
    mod_dir = user_dir / "mod"
    mod_dir.mkdir(parents=True)
    ws_src = _write_loose_mod(tmp_path / "ws" / "777", {"common/x.txt": "x"})

    # Live ugc descriptor has user hand-edits.
    (mod_dir / "ugc_777.mod").write_text(
        'version="2.3.4"\n'
        'tags={\n\t"Balance"\n\t"UI"\n}\n'
        'name="Hand Edited Name"\n'
        'dependencies={\n\t"UI Overhaul"\n}\n'
        'picture="pic.png"\n'
        'supported_version="3.14.*"\n'
        'replace_path="common/ai"\n'
        'replace_path="events"\n'
        f'path="{ws_src.as_posix()}"\n'
        'remote_file_id="777"\n',
        encoding="utf-8",
    )

    base_desc = _make_descriptor("mod/ugc_777.mod", "Workshop Base", remote_file_id="777", path=ws_src)
    store1 = tmp_path / "store1"
    res = frozen_mods.freeze_version(
        ws_src,
        kind="workshop",
        store_key="777",
        base_descriptor=base_desc,
        store_root=store1,
        user_dir=user_dir,
    )
    rendered = res.version.descriptor
    assert 'name="Hand Edited Name"' in rendered
    assert 'version="2.3.4"' in rendered
    assert '"Balance"' in rendered and '"UI"' in rendered
    assert '"UI Overhaul"' in rendered
    assert 'picture="pic.png"' in rendered
    assert 'supported_version="3.14.*"' in rendered
    assert 'replace_path="common/ai"' in rendered
    assert 'replace_path="events"' in rendered
    assert 'remote_file_id="777"' in rendered
    assert "\\\\?\\" not in rendered

    # Move store to store2 and materialize/load descriptors.
    store2 = tmp_path / "store2"
    shutil.move(str(store1), str(store2))

    reg_id = frozen_mods.materialize_frozen_descriptor(user_dir, store2, "777", res.version.digest)
    assert reg_id == f"mod/codex_frozen_777_{res.version.digest}.mod"
    mat_path = user_dir / reg_id
    parsed_mat = parse_descriptor_file(mat_path, user_dir=user_dir)
    assert not parsed_mat.parse_warnings
    assert parsed_mat.path is not None
    assert parsed_mat.path.resolve() == (store2 / "777" / res.version.digest / "content").resolve()
    assert "\\\\?\\" not in mat_path.read_text(encoding="utf-8")

    loaded = frozen_mods.load_frozen_descriptor(
        store2, "777", res.version.digest, "mod/ugc_777.mod", compat_version="3.14"
    )
    assert not loaded.parse_warnings
    assert loaded.name == "Hand Edited Name"
    assert loaded.path is not None
    assert loaded.path.resolve() == (store2 / "777" / res.version.digest / "content").resolve()

    # discover_descriptors skips codex_frozen_*.mod
    discovered = discover_descriptors(user_dir)
    assert all(not Path(d.registry_id).name.lower().startswith("codex_frozen_") for d in discovered)


def test_parse_frozen_descriptor_id_round_trip() -> None:
    d = "0123456789ab"
    ws_id = f"mod/{frozen_mods.frozen_descriptor_filename('12345', d)}"
    assert frozen_mods.parse_frozen_descriptor_id(ws_id) == ("mod/ugc_12345.mod", f"12345/{d}")
    p_id = f"mod/{frozen_mods.frozen_descriptor_filename('patch_my-fix', d)}"
    assert frozen_mods.parse_frozen_descriptor_id(p_id) == (
        "mod/codex_patch_my-fix.mod",
        f"patch_my-fix/{d}",
    )
    assert frozen_mods.parse_frozen_descriptor_id("mod/ugc_12345.mod") is None


def test_collect_frozen_references_all_five_sources(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    user_dir = tmp_path / "user"
    custom_backup = tmp_path / "custom_backups"
    custom_backup.mkdir(parents=True)
    backups.save_settings(data_root, {"backup_dir": str(custom_backup)})

    r1 = "1001/aaaaaaaaaaaa"
    r2 = "1002/bbbbbbbbbbbb"
    r3 = "1003/cccccccccccc"
    r4 = "1004/dddddddddddd"
    r5 = "1005/eeeeeeeeeeee"
    r6 = "1006/ffffffffffff"
    r7 = "1007/111111111111"

    # 1. Playset
    p_dir = data_root / "playsets"
    p_dir.mkdir(parents=True)
    (p_dir / "main.json").write_text(
        json.dumps({"items": [{"type": "mod", "registry_id": "mod/ugc_1001.mod", "frozen_ref": r1}]}),
        encoding="utf-8",
    )

    # 2. Snapshot
    snap_dir = p_dir / ".snapshots" / "main"
    snap_dir.mkdir(parents=True)
    (snap_dir / "snap1.json").write_text(
        json.dumps({"items": [{"type": "mod", "registry_id": "mod/ugc_1002.mod", "frozen_ref": r2}]}),
        encoding="utf-8",
    )

    # 3a. Recycle bin (configured backup dir, snapshot-only entry)
    rec_custom = custom_backup / backups.RECYCLE_DIRNAME / "entry1" / "playsets" / ".snapshots" / "old"
    rec_custom.mkdir(parents=True)
    (rec_custom / "s.json").write_text(
        json.dumps({"items": [{"type": "mod", "frozen_ref": r3}]}), encoding="utf-8"
    )

    # 3b. Recycle bin (default backup dir)
    rec_default = backups.default_backup_dir(data_root) / backups.RECYCLE_DIRNAME / "entry2" / "playsets"
    rec_default.mkdir(parents=True)
    (rec_default / "deleted.json").write_text(
        json.dumps({"items": [{"type": "mod", "frozen_ref": r4}]}), encoding="utf-8"
    )

    # 4. Raw campaign_records.json (last_applied.frozen_refs & campaigns[*].frozen_refs)
    (data_root / "campaign_records.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "last_applied": {
                    "playset_slug": "main",
                    "applied_at": 1.0,
                    "enabled_mod_ids": ["mod/ugc_1005.mod"],
                    "mod_names": {"mod/ugc_1005.mod": "Mod 1005"},
                    "frozen_refs": {"mod/ugc_1005.mod": r5},
                },
                "campaigns": {
                    "camp1": {
                        "playset_slug": "main",
                        "campaign_playset_slug": "main",
                        "applied_at": 1.0,
                        "recorded_at": 2.0,
                        "enabled_mod_ids": ["mod/ugc_1006.mod"],
                        "mod_names": {"mod/ugc_1006.mod": "Mod 1006"},
                        "frozen_refs": {"mod/ugc_1006.mod": r6},
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    # 5. dlc_load.json
    user_dir.mkdir(parents=True)
    (user_dir / "dlc_load.json").write_text(
        json.dumps({"enabled_mods": [f"mod/{frozen_mods.frozen_descriptor_filename('1007', '111111111111')}"]}),
        encoding="utf-8",
    )

    report = frozen_mods.collect_frozen_references(data_root, user_dir=user_dir)
    assert report.references[r1] == ["playset:main"]
    assert report.references[r2] == ["snapshot:main/snap1.json"]
    assert report.references[r3] == ["recycle-bin:entry1/.snapshots/old/s.json"]
    assert report.references[r4] == ["recycle-bin:entry2/deleted.json"]
    assert report.references[r5] == ["campaign:last_applied"]
    assert report.references[r6] == ["campaign:camp1"]
    assert report.references[r7] == ["dlc_load.json"]


def test_collect_frozen_references_fail_closed_cases(tmp_path: Path) -> None:
    # Corrupt playset JSON
    d1 = tmp_path / "d1"
    (d1 / "playsets").mkdir(parents=True)
    bad_p = d1 / "playsets" / "broken.json"
    bad_p.write_text("{not-json", encoding="utf-8")
    with pytest.raises(frozen_mods.FrozenModReferencedError, match="broken.json"):
        frozen_mods.collect_frozen_references(d1)

    # Malformed frozen_ref
    d2 = tmp_path / "d2"
    (d2 / "playsets").mkdir(parents=True)
    bad_ref = d2 / "playsets" / "badref.json"
    bad_ref.write_text(json.dumps({"items": [{"type": "mod", "frozen_ref": "not-valid"}]}), encoding="utf-8")
    with pytest.raises(frozen_mods.FrozenModReferencedError, match="badref.json"):
        frozen_mods.collect_frozen_references(d2)

    # Corrupt campaign_records.json
    d3 = tmp_path / "d3"
    d3.mkdir(parents=True)
    bad_cr = d3 / "campaign_records.json"
    bad_cr.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(frozen_mods.FrozenModReferencedError, match="campaign_records.json"):
        frozen_mods.collect_frozen_references(d3)

    # Newer schema_version in campaign_records.json
    d4 = tmp_path / "d4"
    d4.mkdir(parents=True)
    newer_cr = d4 / "campaign_records.json"
    newer_cr.write_text(json.dumps({"schema_version": 999}), encoding="utf-8")
    with pytest.raises(frozen_mods.FrozenModReferencedError, match="newer schema_version"):
        frozen_mods.collect_frozen_references(d4)

    # Unreachable custom backup folder (inside user_dir fails check_location_rules -> notice)
    d5 = tmp_path / "d5"
    u5 = tmp_path / "u5"
    d5.mkdir(parents=True)
    u5.mkdir(parents=True)
    backups.save_settings(d5, {"backup_dir": str(u5 / "bad_backups")})
    with pytest.raises(frozen_mods.FrozenModReferencedError, match="backup folder"):
        frozen_mods.collect_frozen_references(d5, user_dir=u5)


def test_delete_frozen_version_guards_and_order(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    user_dir = tmp_path / "user"
    store = tmp_path / "frozen"
    src = _write_loose_mod(tmp_path / "ws" / "888", {"a.txt": "payload"})
    desc = _make_descriptor("mod/ugc_888.mod", "Del Mod", remote_file_id="888", path=src)
    res = frozen_mods.freeze_version(
        src, kind="workshop", store_key="888", base_descriptor=desc, store_root=store, user_dir=user_dir
    )
    digest = res.version.digest
    frozen_mods.materialize_frozen_descriptor(user_dir, store, "888", digest)
    desc_path = user_dir / "mod" / frozen_mods.frozen_descriptor_filename("888", digest)
    assert desc_path.is_file()

    # Refused when blocked_apply=True
    with pytest.raises(frozen_mods.FrozenModError):
        frozen_mods.delete_frozen_version(
            store, "888", digest, user_dir=user_dir, data_root=data_root, blocked_apply=True
        )

    # Refused when referenced
    p_dir = data_root / "playsets"
    p_dir.mkdir(parents=True)
    ref_file = p_dir / "active.json"
    ref_file.write_text(
        json.dumps({"items": [{"type": "mod", "frozen_ref": f"888/{digest}"}]}), encoding="utf-8"
    )
    with pytest.raises(frozen_mods.FrozenModReferencedError):
        frozen_mods.delete_frozen_version(
            store, "888", digest, user_dir=user_dir, data_root=data_root, blocked_apply=False
        )

    # Unreference and verify deletion order: (1) descriptor, (2) meta.json, (3) snapshot dir, (4) key dir.
    ref_file.unlink()
    events: list[str] = []
    real_unlink = Path.unlink
    real_os_unlink = os.unlink
    real_rmtree = shutil.rmtree

    def spy_path_unlink(self: Path, *args, **kwargs):  # type: ignore[no-untyped-def]
        if self.name == desc_path.name:
            events.append(f"desc:{self.name}")
        return real_unlink(self, *args, **kwargs)

    def spy_os_unlink(path: str | bytes | os.PathLike[str], *args, **kwargs):  # type: ignore[no-untyped-def]
        name = Path(str(path)).name
        if name == "meta.json":
            events.append("os_unlink:meta.json")
        return real_os_unlink(path, *args, **kwargs)

    def spy_rmtree(path: str | bytes | os.PathLike[str], *args, **kwargs):  # type: ignore[no-untyped-def]
        events.append(f"rmtree:{Path(str(path)).name}")
        return real_rmtree(path, *args, **kwargs)

    with (
        patch.object(Path, "unlink", spy_path_unlink),
        patch("stellaris_codex.frozen_mods.os.unlink", side_effect=spy_os_unlink),
        patch("stellaris_codex.frozen_mods.shutil.rmtree", side_effect=spy_rmtree),
    ):
        frozen_mods.delete_frozen_version(
            store, "888", digest, user_dir=user_dir, data_root=data_root, blocked_apply=False
        )

    assert events == [
        f"desc:{desc_path.name}",
        "os_unlink:meta.json",
        f"rmtree:{digest}",
    ]
    assert not desc_path.exists()
    assert not (store / "888" / digest).exists()
    assert not (store / "888").exists()


def test_settings_location_rules_and_has_snapshots(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    user_dir = tmp_path / "user"
    workshop_dir = tmp_path / "workshop"
    game_dir = tmp_path / "game"
    valid_dir = tmp_path / "custom_frozen"

    # Settings round-trip
    assert frozen_mods.load_frozen_settings(data_root) is None
    frozen_mods.save_frozen_settings(data_root, valid_dir)
    assert frozen_mods.load_frozen_settings(data_root) == valid_dir

    # Unusable (missing) custom dir falls back to default with notice
    resolved, notice = frozen_mods.resolve_frozen_root(data_root)
    assert resolved == frozen_mods.default_frozen_root(data_root)
    assert notice is not None

    # Create dir -> resolves cleanly
    valid_dir.mkdir()
    resolved, notice = frozen_mods.resolve_frozen_root(data_root)
    assert resolved == valid_dir
    assert notice is None

    # Location rejections
    forbidden = [
        user_dir / "frozen",
        workshop_dir / "frozen",
        game_dir / "frozen",
        data_root / "playsets" / "frozen",
        data_root / ".stellariscodex_cache" / "frozen",
        backups.workshop_store_dir(data_root) / "frozen",
    ]
    for bad in forbidden:
        with pytest.raises(frozen_mods.FrozenModLocationError):
            frozen_mods.check_frozen_location_rules(
                bad,
                data_root=data_root,
                game_dir=game_dir,
                user_dir=user_dir,
                workshop_dir=workshop_dir,
            )

    assert frozen_mods.check_frozen_location_rules(
        tmp_path / "good_frozen",
        data_root=data_root,
        game_dir=game_dir,
        user_dir=user_dir,
        workshop_dir=workshop_dir,
    ) == tmp_path / "good_frozen"

    assert not frozen_mods.store_has_snapshots(valid_dir)
    snap = valid_dir / "123" / "aaaaaaaaaaaa"
    snap.mkdir(parents=True)
    (snap / "meta.json").write_text("{}", encoding="utf-8")
    assert frozen_mods.store_has_snapshots(valid_dir)


def test_long_path_helper_and_deep_copy(tmp_path: Path) -> None:
    if sys.platform == "win32":
        lp = frozen_mods._long_path(tmp_path / "foo")
        assert lp.startswith("\\\\?\\")
        assert frozen_mods._long_path(lp) == lp
        unc = frozen_mods._long_path("\\\\server\\share\\folder")
        assert unc == "\\\\?\\UNC\\server\\share\\folder"

        # Real >260-char relative path copy test on Windows.
        deep_rel = "/".join(["d" * 45] * 6) + "/file.txt"
        assert len(deep_rel) > 260
        src = tmp_path / "ws" / "999"
        deep_file = Path(frozen_mods._long_path(src / deep_rel))
        os.makedirs(deep_file.parent, exist_ok=True)
        deep_file.write_bytes(b"deep-ok")

        store = tmp_path / "frozen"
        desc = _make_descriptor("mod/ugc_999.mod", "Deep Mod", remote_file_id="999", path=src)
        res = frozen_mods.freeze_version(
            src, kind="workshop", store_key="999", base_descriptor=desc, store_root=store
        )
        assert res.copied_files == 1
        copied = Path(frozen_mods._long_path(res.version.snapshot_dir / "content" / deep_rel))
        assert copied.read_bytes() == b"deep-ok"
    else:
        p = tmp_path / "foo"
        assert frozen_mods._long_path(p) == str(p)


def test_freeze_version_on_progress_reports_chunks_for_loose_and_archive(tmp_path: Path) -> None:
    store = tmp_path / "frozen"
    big_payload = b"x" * (frozen_mods._COPY_CHUNK_SIZE + 12345)

    # Loose mod (>1 MiB so multiple chunks are emitted)
    loose_src = _write_loose_mod(
        tmp_path / "ws" / "55555",
        {"common/big.txt": big_payload, "common/small.txt": b"tiny"},
    )
    desc_loose = _make_descriptor("mod/ugc_55555.mod", "Big Loose", remote_file_id="55555", path=loose_src)
    loose_events: list[tuple[int, str]] = []
    res_loose = frozen_mods.freeze_version(
        loose_src,
        kind="workshop",
        store_key="55555",
        base_descriptor=desc_loose,
        store_root=store,
        on_progress=lambda delta, rel: loose_events.append((delta, rel)),
    )
    assert res_loose.copied_files == 2
    assert len(loose_events) >= 3
    assert sum(d for d, _ in loose_events) == len(big_payload) + len(b"tiny")
    assert [d for d, r in loose_events if r == "common/big.txt"] == [
        frozen_mods._COPY_CHUNK_SIZE,
        12345,
    ]
    assert [d for d, r in loose_events if r == "common/small.txt"] == [len(b"tiny")]

    # Hardlink / hash path also emits chunk progress when a previous version exists with same size
    loose_events_v2: list[tuple[int, str]] = []
    res_loose_v2 = frozen_mods.freeze_version(
        loose_src,
        kind="workshop",
        store_key="55555",
        base_descriptor=desc_loose,
        store_root=store,
        on_progress=lambda delta, rel: loose_events_v2.append((delta, rel)),
    )
    assert res_loose_v2.reused is True
    assert sum(d for d, _ in loose_events_v2) == len(big_payload) + len(b"tiny")

    # Single-file archive mod (>1 MiB)
    zip_src = tmp_path / "ws" / "66666" / "mod.zip"
    zip_src.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_src, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("common/blob.bin", big_payload)
    archive_size = zip_src.stat().st_size
    assert archive_size > frozen_mods._COPY_CHUNK_SIZE
    desc_zip = _make_descriptor("mod/ugc_66666.mod", "Big Zip", remote_file_id="66666", archive=zip_src)
    zip_events: list[tuple[int, str]] = []
    res_zip = frozen_mods.freeze_version(
        zip_src,
        kind="workshop",
        store_key="66666",
        base_descriptor=desc_zip,
        store_root=store,
        on_progress=lambda delta, rel: zip_events.append((delta, rel)),
    )
    assert res_zip.copied_files == 1
    assert len(zip_events) >= 2
    assert sum(d for d, _ in zip_events) == archive_size
    assert all(r == "mod.zip" for _, r in zip_events)
