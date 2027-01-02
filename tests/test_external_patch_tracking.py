"""Unit tests for Q6 Phase 2: ExternalPatchStore, multi-source auto-disable, and override reconciliation."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from stellaris_codex.index.cache import parse_manifest_file_objects
from stellaris_codex.index.resolver import WorldIndex
from stellaris_codex.index.vfs import FileEntry, LayerManifest, VfsLayerInput
from stellaris_codex.model.types import ModDescriptor, PlaysetItem
from stellaris_codex.patch.external_tracking import (
    FORMAT_VERSION,
    TRACKED_PATCHES_DIR,
    TRACKED_PATCHES_FILE,
    ExternalPatchStore,
    ExternalTrackingStoreError,
    TrackedExternalEntry,
)
from stellaris_codex.patch.source_tracking import MAX_UPSTREAM_TEXT_BYTES, sha256_bytes
from stellaris_codex.patch.staleness import (
    auto_disable_patches_with_missing_sources,
    check_entry_staleness,
    reconcile_missing_dep_overrides,
)
from stellaris_codex.patch.upstream_diff import compute_upstream_diff
from stellaris_codex.patch.workspace import PatchWorkspace


def _ext_entry(
    entry_id: str = "e1",
    *,
    tier: str = "file",
    category: str = "common/buildings",
    key: str = "common/buildings/00_fix.txt",
    rule: str = "LOAD_ORDER",
    source_registry_id: str = "mod/ugc_111.mod",
    source_relpath: str = "common/buildings/00_fix.txt",
    source_hash: str = "abc123",
    source_pinned_at: str = "",
    source_pin_origin: str = "manual_live",
    source_is_binary: bool = False,
    source_text_omitted: bool = False,
    source_frozen_ref: str = "",
) -> TrackedExternalEntry:
    return TrackedExternalEntry(
        entry_id=entry_id,
        tier=tier,  # type: ignore[arg-type]
        category=category,
        key=key,
        rule=rule,
        source_registry_id=source_registry_id,
        source_relpath=source_relpath,
        source_hash=source_hash,
        source_pinned_at=source_pinned_at,
        source_pin_origin=source_pin_origin,  # type: ignore[arg-type]
        source_is_binary=source_is_binary,
        source_text_omitted=source_text_omitted,
        source_frozen_ref=source_frozen_ref,
    )


def _make_layer(
    tmp_path: Path,
    layer_index: int,
    registry_id: str,
    mod_name: str,
    files: dict[str, bytes],
) -> VfsLayerInput:
    root = tmp_path / f"layer_{layer_index}_{registry_id.replace('/', '_').replace('.', '_')}"
    root.mkdir(parents=True, exist_ok=True)
    file_entries: dict[str, FileEntry] = {}
    for rel, raw in files.items():
        norm_rel = rel.replace("\\", "/").strip("/").lower()
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        objs, _ = parse_manifest_file_objects(raw, norm_rel)
        is_text = b"\x00" not in raw
        file_entries[norm_rel] = FileEntry(
            relpath=norm_rel,
            display_path=rel,
            size=len(raw),
            mtime_ns=0,
            sha256=sha256_bytes(raw) if is_text else "",
            objects=objs,
        )
    manifest = LayerManifest(
        layer_key=registry_id,
        source_kind="directory",
        files=file_entries,
    )
    return VfsLayerInput(
        layer_index=layer_index,
        registry_id=registry_id,
        mod_name=mod_name,
        root_path=root,
        archive_path=None,
        replace_paths=(),
        manifest=manifest,
    )


def _desc(registry_id: str, name: str, path: Path) -> ModDescriptor:
    return ModDescriptor(
        registry_id=registry_id,
        name=name,
        supported_version="4.5.*",
        path=path,
    )


def _write_native_patch(workspace: PatchWorkspace, slug: str, name: str, entries: list[dict[str, object]]) -> None:
    patch_dir = workspace.root / slug
    entries_dir = patch_dir / "entries"
    entries_dir.mkdir(parents=True, exist_ok=True)
    (patch_dir / "patch.json").write_text(json.dumps({"slug": slug, "name": name}), encoding="utf-8")
    for raw in entries:
        (entries_dir / f"{raw['entry_id']}.json").write_text(json.dumps(raw), encoding="utf-8")


# ---------------------------------------------------------------- ExternalPatchStore


def test_store_does_not_create_files_eagerly(tmp_path: Path) -> None:
    data = tmp_path / "data"
    store = ExternalPatchStore(data)
    assert store.list_patches() == []
    assert store.get_patch_by_registry_id("mod/my_local.mod") is None
    assert not (data / TRACKED_PATCHES_FILE).exists()
    assert not (data / TRACKED_PATCHES_DIR).exists()


def test_store_crud_round_trip_and_tiers(tmp_path: Path) -> None:
    data = tmp_path / "data"
    store = ExternalPatchStore(data)

    file_entry = _ext_entry(
        "e_file",
        tier="file",
        source_frozen_ref="frozen_1",
    )
    obj_entry = _ext_entry(
        "e_obj",
        tier="object",
        key="b_1",
        rule="LIOS",
        source_pin_origin="caller",
    )
    bin_entry = _ext_entry(
        "e_bin",
        tier="file",
        key="gfx/icon.dds",
        category="gfx",
        source_relpath="gfx/icon.dds",
        source_is_binary=True,
    )
    huge_entry = _ext_entry(
        "e_huge",
        tier="file",
        key="common/buildings/huge.txt",
        source_relpath="common/buildings/huge.txt",
    )

    huge_text = "x" * (MAX_UPSTREAM_TEXT_BYTES + 10)
    saved = store.upsert_patch(
        "my-local-patch",
        "mod/my_local_patch.mod",
        "My Local Patch",
        [file_entry, obj_entry, bin_entry, huge_entry],
        upstream_texts={
            "e_file": "\ufeffline1\r\nline2\r\n",
            "e_obj": "b_1 = { cost = 10 }\n",
            "e_bin": "should not be written",
            "e_huge": huge_text,
        },
    )

    assert saved.track_id == "my-local-patch"
    assert saved.registry_id == "mod/my_local_patch.mod"
    assert saved.created_at
    assert saved.updated_at

    loaded = store.get_patch("my-local-patch")
    assert loaded.name == "My Local Patch"
    assert store.get_patch_by_registry_id("mod/my_local_patch.mod") == loaded
    by_id = {e.entry_id: e for e in loaded.entries}

    assert by_id["e_file"].source_frozen_ref == "frozen_1"
    assert by_id["e_file"].source_pinned_at
    assert store.read_upstream_text("my-local-patch", "e_file") == "line1\nline2\n"
    assert store.read_upstream_text("my-local-patch", "e_obj") == "b_1 = { cost = 10 }\n"
    assert by_id["e_bin"].source_is_binary is True
    assert not (store.texts_root / "my-local-patch" / "e_bin.txt").exists()
    assert by_id["e_huge"].source_text_omitted is True
    assert not (store.texts_root / "my-local-patch" / "e_huge.txt").exists()

    # Delete removes registry entry first, then text directory.
    store.delete_patch("my-local-patch")
    assert store.list_patches() == []
    assert not (store.texts_root / "my-local-patch").exists()
    with pytest.raises(FileNotFoundError):
        store.get_patch("my-local-patch")


def test_store_refreshes_source_pinned_at_on_repin_with_stored_timestamp(tmp_path: Path) -> None:
    store = ExternalPatchStore(tmp_path / "data")
    first_ts = "2026-01-01T00:00:00.000000Z"
    e1 = _ext_entry("e1", source_pinned_at=first_ts)
    created = store.upsert_patch("p1", "mod/p1.mod", "P1", [e1], {"e1": "v1\n"})
    stored_ts = created.entries[0].source_pinned_at
    assert stored_ts == first_ts

    # Re-pin via upsert_patch passing the exact previously stored timestamp -> refreshes.
    updated_upsert = store.upsert_patch(
        "p1",
        "mod/p1.mod",
        "P1",
        [_ext_entry("e1", source_pinned_at=stored_ts, source_hash="newhash1")],
        {"e1": "v2\n"},
    )
    ts_after_upsert = updated_upsert.entries[0].source_pinned_at
    assert ts_after_upsert != stored_ts

    # Re-pin via pin_entries passing the exact previously stored timestamp -> refreshes.
    updated_pin = store.pin_entries(
        "p1",
        [_ext_entry("e1", source_pinned_at=ts_after_upsert, source_hash="newhash2")],
        {"e1": "v3\n"},
    )
    ts_after_pin = updated_pin.entries[0].source_pinned_at
    assert ts_after_pin != ts_after_upsert


def test_store_rejects_identity_change_and_duplicate_registry_id(tmp_path: Path) -> None:
    store = ExternalPatchStore(tmp_path / "data")
    store.upsert_patch("p1", "mod/p1.mod", "P1", [_ext_entry("e1")], {"e1": "v1\n"})

    with pytest.raises(ValueError, match="already tracked"):
        store.upsert_patch("p2", "mod/p1.mod", "P2", [_ext_entry("e1")], {"e1": "v1\n"})

    for field_name, bad_val in (
        ("category", "common/traits"),
        ("key", "common/buildings/other.txt"),
        ("rule", "LIOS"),
        ("source_relpath", "common/buildings/other.txt"),
    ):
        kwargs = {field_name: bad_val}
        with pytest.raises(ValueError, match=field_name):
            store.pin_entries("p1", [_ext_entry("e1", **kwargs)])  # type: ignore[arg-type]


def test_store_rollback_restores_text_files_on_registry_write_error(tmp_path: Path) -> None:
    store = ExternalPatchStore(tmp_path / "data")
    store.upsert_patch("p1", "mod/p1.mod", "P1", [_ext_entry("e1")], {"e1": "original\n"})

    with patch("stellaris_codex.patch.external_tracking.atomic_write_json", side_effect=OSError("disk full")):
        with pytest.raises(OSError, match="disk full"):
            store.pin_entries(
                "p1",
                [
                    _ext_entry("e1", source_hash="new1"),
                    _ext_entry("e2", source_hash="new2"),
                ],
                {"e1": "modified\n", "e2": "brand new\n"},
            )

    assert store.read_upstream_text("p1", "e1") == "original\n"
    assert not (store.texts_root / "p1" / "e2.txt").exists()
    assert [e.entry_id for e in store.get_patch("p1").entries] == ["e1"]


def test_store_validates_slug_and_entry_id_against_traversal(tmp_path: Path) -> None:
    store = ExternalPatchStore(tmp_path / "data")
    for bad_id in ("../x", "/abs/path", "a/b", ""):
        with pytest.raises(ValueError):
            store.get_patch(bad_id)
        with pytest.raises(ValueError):
            store.read_upstream_text("ok-slug", bad_id)
        with pytest.raises(ValueError):
            store.upsert_patch(bad_id, "mod/x.mod", "X", [])


@pytest.mark.parametrize(
    "payload",
    [
        "{not json",
        "[]",
        json.dumps({"patches": {}}),  # missing format_version
        json.dumps({"format_version": "1", "patches": {}}),  # non-int format_version
        json.dumps({"format_version": True, "patches": {}}),  # bool format_version
        json.dumps({"format_version": 0, "patches": {}}),  # < 1
        json.dumps({"format_version": FORMAT_VERSION + 1, "patches": {}}),  # > 1
        json.dumps({"format_version": 1, "patches": []}),  # non-object patches
        json.dumps(
            {
                "format_version": 1,
                "patches": {
                    "p1": {
                        "track_id": "p1",
                        "registry_id": "mod/p1.mod",
                        "name": "P1",
                        "created_at": "",
                        "updated_at": "",
                        "entries": [
                            {
                                "entry_id": "e1",
                                "tier": "bogus",
                                "category": "common/buildings",
                                "key": "k",
                                "rule": "LOAD_ORDER",
                                "source_registry_id": "mod/ugc_1.mod",
                                "source_relpath": "a.txt",
                                "source_hash": "abc",
                                "source_pinned_at": "",
                                "source_pin_origin": "manual_live",
                            }
                        ],
                    }
                },
            }
        ),
        json.dumps(
            {
                "format_version": 1,
                "patches": {
                    "p1": {
                        "track_id": "p1",
                        "registry_id": "mod/p1.mod",
                        "name": "P1",
                        "created_at": "",
                        "updated_at": "",
                        "entries": [
                            {
                                "entry_id": "e1",
                                "tier": "file",
                                "category": "common/buildings",
                                "key": "k",
                                "rule": "LOAD_ORDER",
                                "source_registry_id": "mod/ugc_1.mod",
                                "source_relpath": "a.txt",
                                "source_hash": "abc",
                                "source_pinned_at": "",
                                "source_pin_origin": "creation",  # invalid for external
                            }
                        ],
                    }
                },
            }
        ),
        json.dumps(
            {
                "format_version": 1,
                "patches": {
                    "p1": {
                        "track_id": "p1",
                        "registry_id": "mod/p1.mod",
                        "name": "P1",
                        "created_at": "",
                        "updated_at": "",
                        "entries": [{"tier": "file"}],  # missing entry_id
                    }
                },
            }
        ),
    ],
)
def test_store_corrupt_or_invalid_schema_raises_and_refuses_writes(tmp_path: Path, payload: str) -> None:
    data = tmp_path / "data"
    data.mkdir(parents=True)
    reg = data / TRACKED_PATCHES_FILE
    reg.write_text(payload, encoding="utf-8")

    store = ExternalPatchStore(data)
    with pytest.raises(ExternalTrackingStoreError, match=TRACKED_PATCHES_FILE):
        store.list_patches()
    with pytest.raises(ExternalTrackingStoreError, match=TRACKED_PATCHES_FILE):
        store.upsert_patch("p1", "mod/p1.mod", "P1", [_ext_entry("e1")])
    # Never overwritten.
    assert reg.read_text(encoding="utf-8") == payload

    quarantined = store.quarantine_corrupt_store()
    assert quarantined.name.startswith(f"{TRACKED_PATCHES_FILE}.corrupt-")
    assert quarantined.read_text(encoding="utf-8") == payload
    assert not reg.exists()
    assert store.list_patches() == []


def test_store_read_only_refuses_all_mutations(tmp_path: Path) -> None:
    data = tmp_path / "data"
    rw = ExternalPatchStore(data)
    rw.upsert_patch("p1", "mod/p1.mod", "P1", [_ext_entry("e1")], {"e1": "v1\n"})

    ro = ExternalPatchStore(data, read_only=True)
    with pytest.raises(PermissionError):
        ro.upsert_patch("p2", "mod/p2.mod", "P2", [_ext_entry("e1")])
    with pytest.raises(PermissionError):
        ro.pin_entries("p1", [_ext_entry("e1")])
    with pytest.raises(PermissionError):
        ro.delete_patch("p1")
    with pytest.raises(PermissionError):
        ro.quarantine_corrupt_store()


def test_external_entry_reuses_staleness_and_upstream_diff(tmp_path: Path) -> None:
    old_bytes = b"b_1 = { cost = 100 }\n"
    new_bytes = b"b_1 = { cost = 200 }\n"
    layer = _make_layer(tmp_path, 1, "mod/ugc_111.mod", "Mod A", {"common/buildings/00_fix.txt": new_bytes})
    world = WorldIndex(layers=[layer], active_files={}, conflicts=[])

    store = ExternalPatchStore(tmp_path / "data")
    store.upsert_patch(
        "ext-fix",
        "mod/ext_fix.mod",
        "Ext Fix",
        [
            _ext_entry(
                "e1",
                source_hash=sha256_bytes(old_bytes),
                source_pinned_at="2026-06-01T12:00:00Z",
                source_pin_origin="manual_live",
            )
        ],
        upstream_texts={"e1": old_bytes.decode("utf-8")},
    )
    ext = store.get_patch("ext-fix")
    pe = ext.entries[0].to_patch_entry()

    staleness = check_entry_staleness(
        pe,
        world,
        compat_version="4.5",
        installed_registry_ids={"mod/ugc_111.mod"},
    )
    assert staleness is not None
    assert staleness.status == "source_changed"
    assert "2026-06-01" in staleness.detail

    diff = compute_upstream_diff(
        pe,
        world,
        old_text=store.read_upstream_text("ext-fix", "e1"),
    )
    assert diff.available is True
    assert diff.changed is True
    assert "-b_1 = { cost = 100 }" in diff.unified_diff
    assert "+b_1 = { cost = 200 }" in diff.unified_diff


# ---------------------------------------------------------------- Multi-source auto-disable


def test_auto_disable_works_with_external_store_only(tmp_path: Path) -> None:
    user_dir = tmp_path / "user"
    data = tmp_path / "data"
    store = ExternalPatchStore(data)
    store.upsert_patch(
        "ext-multi",
        "mod/ext_multi.mod",
        "External Multi Patch",
        [
            _ext_entry("e1", source_registry_id="mod/ugc_111.mod"),
            _ext_entry("e2", source_registry_id="mod/ugc_222.mod"),
        ],
    )
    desc_map = {
        "mod/ugc_111.mod": _desc("mod/ugc_111.mod", "Mod Alpha", tmp_path),
        "mod/ugc_222.mod": _desc("mod/ugc_222.mod", "Mod Beta", tmp_path),
        "mod/ext_multi.mod": _desc("mod/ext_multi.mod", "External Multi Patch", tmp_path),
    }
    items = [
        PlaysetItem(type="mod", registry_id="mod/ugc_111.mod", enabled=True),
        PlaysetItem(type="mod", registry_id="mod/ext_multi.mod", enabled=True),
    ]

    disabled = auto_disable_patches_with_missing_sources(
        items,
        desc_map,
        None,
        user_dir=user_dir,
        external_store=store,
    )
    assert len(disabled) == 1
    assert items[1].enabled is False
    assert disabled[0].slug == "ext-multi"
    assert disabled[0].registry_id == "mod/ext_multi.mod"
    assert disabled[0].missing_source_ids == ("mod/ugc_222.mod",)
    assert disabled[0].missing_source_names == ("Mod Beta",)
    assert disabled[0].active_source_ids == ("mod/ugc_111.mod",)
    assert disabled[0].active_source_names == ("Mod Alpha",)


def test_auto_disable_native_multi_source_and_new_in_patch_excluded(tmp_path: Path) -> None:
    user_dir = tmp_path / "user"
    ws = PatchWorkspace(tmp_path / "codex_patches")
    _write_native_patch(
        ws,
        "compat-multi",
        "Compat Multi",
        [
            {
                "entry_id": "e1",
                "tier": "object",
                "category": "common/buildings",
                "key": "b_1",
                "rule": "LIOS",
                "source_registry_id": "mod/ugc_111.mod",
                "source_hash": "h1",
            },
            {
                "entry_id": "e2",
                "tier": "object",
                "category": "common/buildings",
                "key": "b_2",
                "rule": "LIOS",
                "source_registry_id": "mod/ugc_222.mod",
                "source_hash": "h2",
            },
            {
                "entry_id": "e_new",
                "tier": "object",
                "category": "common/buildings",
                "key": "b_new",
                "rule": "LIOS",
                "source_registry_id": "mod/ugc_999.mod",
                "source_pin_origin": "new_in_patch",
            },
        ],
    )
    desc_map = {
        "mod/ugc_111.mod": _desc("mod/ugc_111.mod", "Mod Alpha", tmp_path),
        "mod/ugc_222.mod": _desc("mod/ugc_222.mod", "Mod Beta", tmp_path),
        "mod/ugc_999.mod": _desc("mod/ugc_999.mod", "Ignored New", tmp_path),
        "mod/codex_patch_compat-multi.mod": _desc("mod/codex_patch_compat-multi.mod", "Compat Multi", tmp_path),
    }
    items = [
        PlaysetItem(type="mod", registry_id="mod/ugc_111.mod", enabled=True),
        PlaysetItem(type="mod", registry_id="mod/codex_patch_compat-multi.mod", enabled=True),
    ]

    disabled = auto_disable_patches_with_missing_sources(items, desc_map, ws, user_dir=user_dir)
    assert len(disabled) == 1
    assert items[1].enabled is False
    assert disabled[0].missing_source_ids == ("mod/ugc_222.mod",)
    assert disabled[0].missing_source_names == ("Mod Beta",)
    assert "mod/ugc_999.mod" not in disabled[0].missing_source_ids


def test_corrupt_sidecar_skips_auto_disable_and_retains_overrides(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir(parents=True)
    (data / TRACKED_PATCHES_FILE).write_text("{corrupt", encoding="utf-8")
    store = ExternalPatchStore(data)

    desc_map = {
        "mod/ext_local.mod": _desc("mod/ext_local.mod", "Ext Local", tmp_path),
    }
    items = [PlaysetItem(type="mod", registry_id="mod/ext_local.mod", enabled=True)]

    disabled = auto_disable_patches_with_missing_sources(
        items,
        desc_map,
        None,
        user_dir=tmp_path / "user",
        external_store=store,
    )
    assert disabled == []
    assert items[0].enabled is True

    kept = reconcile_missing_dep_overrides(
        items,
        desc_map,
        None,
        ["mod/ext_local.mod"],
        user_dir=tmp_path / "user",
        external_store=store,
    )
    assert kept == ["mod/ext_local.mod"]


def test_explicit_override_and_fork_map_for_native_and_external(tmp_path: Path) -> None:
    user_dir = tmp_path / "user"
    ws = PatchWorkspace(tmp_path / "codex_patches")
    _write_native_patch(
        ws,
        "compat-nat",
        "Compat Nat",
        [
            {
                "entry_id": "e1",
                "tier": "file",
                "category": "common/buildings",
                "key": "common/buildings/00_a.txt",
                "rule": "LOAD_ORDER",
                "source_registry_id": "mod/ugc_111.mod",
                "source_hash": "h1",
            }
        ],
    )
    store = ExternalPatchStore(tmp_path / "data")
    store.upsert_patch(
        "ext-one",
        "mod/ext_one.mod",
        "Ext One",
        [_ext_entry("e1", source_registry_id="mod/ugc_222.mod")],
    )
    desc_map = {
        "mod/ugc_111.mod": _desc("mod/ugc_111.mod", "Mod A", tmp_path),
        "mod/ugc_222.mod": _desc("mod/ugc_222.mod", "Mod B", tmp_path),
        "mod/fork_222.mod": _desc("mod/fork_222.mod", "Mod B Fork", tmp_path),
        "mod/codex_patch_compat-nat.mod": _desc("mod/codex_patch_compat-nat.mod", "Compat Nat", tmp_path),
        "mod/ext_one.mod": _desc("mod/ext_one.mod", "Ext One", tmp_path),
    }

    # Explicit overrides keep both enabled and survive reconciliation.
    items = [
        PlaysetItem(type="mod", registry_id="mod/codex_patch_compat-nat.mod", enabled=True),
        PlaysetItem(type="mod", registry_id="mod/ext_one.mod", enabled=True),
    ]
    overrides = ["mod/codex_patch_compat-nat.mod", "mod/ext_one.mod"]
    assert (
        auto_disable_patches_with_missing_sources(
            items,
            desc_map,
            ws,
            user_dir=user_dir,
            explicitly_enabled_patch_ids=overrides,
            external_store=store,
        )
        == []
    )
    assert all(it.enabled for it in items)
    kept = reconcile_missing_dep_overrides(
        items,
        desc_map,
        ws,
        overrides,
        user_dir=user_dir,
        external_store=store,
    )
    assert kept == sorted(overrides)

    # Active fork satisfies upstream source via fork_upstream_map.
    items_fork = [
        PlaysetItem(type="mod", registry_id="mod/fork_222.mod", enabled=True),
        PlaysetItem(type="mod", registry_id="mod/ext_one.mod", enabled=True),
    ]
    disabled_fork = auto_disable_patches_with_missing_sources(
        items_fork,
        desc_map,
        ws,
        user_dir=user_dir,
        fork_upstream_map={"mod/ugc_222.mod": "mod/fork_222.mod"},
        external_store=store,
    )
    assert disabled_fork == []
    assert items_fork[1].enabled is True


def test_quarantine_refuses_healthy_store(tmp_path: Path) -> None:
    store = ExternalPatchStore(tmp_path)
    store.upsert_patch(
        "ext-healthy",
        "mod/ext_healthy.mod",
        "Healthy Ext",
        [
            TrackedExternalEntry(
                entry_id="e1",
                tier="file",
                category="common/buildings",
                key="common/buildings/a.txt",
                rule="LOAD_ORDER",
                source_registry_id="mod/ugc_111.mod",
                source_relpath="common/buildings/a.txt",
                source_hash="h1",
                source_pinned_at="2027-01-01T00:00:00Z",
                source_pin_origin="manual_live",
            )
        ],
    )
    with pytest.raises(ValueError, match="healthy"):
        store.quarantine_corrupt_store()
    assert store.registry_path.is_file()
