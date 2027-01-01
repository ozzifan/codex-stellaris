"""Unit tests for VanillaSnapshotStore read helpers and vanilla_diff engine."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

from stellaris_codex.index.cache import CACHE_VERSION, LayerManifest, parse_manifest_file_objects
from stellaris_codex.index.resolver import resolve_world_index
from stellaris_codex.index.vfs import VfsLayerInput
from stellaris_codex.model.types import FileEntry
from stellaris_codex.validate.vanilla_diff import (
    analyze_vanilla_overlap,
    build_winner_lookup,
    classify_hit_winner,
    group_category_for_relpath,
    load_overlap_diff,
    parse_snapshot_version_tuple,
    round_robin_cap,
)
from stellaris_codex.vanilla_snapshots import (
    INDEX_MEMBER,
    MANIFEST_MEMBER,
    VanillaSnapshotStore,
)


def _write_snapshot_zip(
    store: VanillaSnapshotStore,
    snapshot_id: str,
    files: dict[str, str],
    *,
    cache_version: int = CACHE_VERSION,
    index_override: dict[str, Any] | str | None = None,
    raw_members: dict[str, bytes] | None = None,
    parse_objects: bool = True,
) -> Path:
    """Create a minimal valid snapshot zip under ``store.snapshots_dir``."""
    store.snapshots_dir.mkdir(parents=True, exist_ok=True)
    zip_path = store.snapshots_dir / f"{snapshot_id}.zip"
    text_files: dict[str, dict[str, Any]] = {}
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for display_rel, content in files.items():
            norm_rel = display_rel.replace("\\", "/").lstrip("/").lower()
            raw = content.encode("utf-8")
            zf.writestr(f"game/{display_rel}", raw)
            objs = parse_manifest_file_objects(raw, norm_rel)[0] if parse_objects else ()
            text_files[norm_rel] = {
                "display_path": display_rel,
                "size": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "objects": [
                    {
                        "object_id": o.object_id,
                        "kind": o.kind,
                        "normalized_hash": o.normalized_hash,
                    }
                    for o in objs
                ],
            }
        if raw_members:
            for member_name, member_bytes in raw_members.items():
                zf.writestr(member_name, member_bytes)
        if index_override is None:
            index_payload: dict[str, Any] = {
                "format_version": 1,
                "snapshot_id": snapshot_id,
                "cache_version": cache_version,
                "text_files": text_files,
                "binary_files": {},
            }
            zf.writestr(INDEX_MEMBER, json.dumps(index_payload))
        elif isinstance(index_override, str):
            zf.writestr(INDEX_MEMBER, index_override)
        else:
            zf.writestr(INDEX_MEMBER, json.dumps(index_override))
        manifest_payload = {
            "format_version": 1,
            "snapshot_id": snapshot_id,
            "captured_at": "2027-01-01T00:00:00Z",
            "script_docs_included": False,
        }
        zf.writestr(MANIFEST_MEMBER, json.dumps(manifest_payload))
    return zip_path


def _make_layer(
    tmp_path: Path,
    layer_index: int,
    registry_id: str,
    mod_name: str,
    files: dict[str, str],
    *,
    replace_path: tuple[str, ...] = (),
) -> VfsLayerInput:
    """Create a real directory-backed VfsLayerInput with parsed FileEntry objects."""
    root = tmp_path / f"layer_{layer_index}_{registry_id}"
    root.mkdir(parents=True, exist_ok=True)
    manifest_files: dict[str, FileEntry] = {}
    for display_rel, content in files.items():
        norm_rel = display_rel.replace("\\", "/").lstrip("/").lower()
        target = root / display_rel
        target.parent.mkdir(parents=True, exist_ok=True)
        raw = content.encode("utf-8")
        target.write_bytes(raw)
        objs, warns = parse_manifest_file_objects(raw, norm_rel)
        manifest_files[norm_rel] = FileEntry(
            relpath=norm_rel,
            display_path=display_rel,
            size=len(raw),
            mtime_ns=target.stat().st_mtime_ns,
            sha256=hashlib.sha256(raw).hexdigest(),
            objects=objs,
            warnings=tuple(warns),
        )
    manifest = LayerManifest(layer_key=registry_id, source_kind="dir", files=manifest_files)
    return VfsLayerInput(
        layer_index=layer_index,
        registry_id=registry_id,
        mod_name=mod_name,
        manifest=manifest,
        root_path=root,
        archive_path=None,
        replace_paths=replace_path,
    )


# ---------------------------------------------------------------------------
# VanillaSnapshotStore read helpers
# ---------------------------------------------------------------------------


def test_read_snapshot_index_happy_and_errors(tmp_path: Path) -> None:
    store = VanillaSnapshotStore(tmp_path)
    _write_snapshot_zip(
        store,
        "4.6.1-1111",
        {"common/buildings/00_test.txt": "b_test = { cost = 100 }\n"},
    )
    idx = store.read_snapshot_index("4.6.1-1111")
    assert "common/buildings/00_test.txt" in idx["text_files"]
    assert idx["binary_files"] == {}

    with pytest.raises(ValueError):
        store.read_snapshot_index("../escape")

    with pytest.raises(FileNotFoundError):
        store.read_snapshot_index("4.9.9-0000")

    corrupt_zip = store.snapshots_dir / "4.6.2-bad1.zip"
    corrupt_zip.write_bytes(b"not a zip file")
    with pytest.raises(ValueError):
        store.read_snapshot_index("4.6.2-bad1")

    _write_snapshot_zip(store, "4.6.3-bad2", {}, index_override="{bad json")
    with pytest.raises(ValueError):
        store.read_snapshot_index("4.6.3-bad2")

    _write_snapshot_zip(store, "4.6.4-bad3", {}, index_override={"text_files": []})
    with pytest.raises(ValueError):
        store.read_snapshot_index("4.6.4-bad3")


def test_read_snapshot_text_case_insensitive_no_index_parse_and_truncation(
    tmp_path: Path,
) -> None:
    store = VanillaSnapshotStore(tmp_path)
    content = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    _write_snapshot_zip(
        store,
        "4.6.1-1111",
        {"Common/Buildings/00_Mixed.txt": content},
        # Invalid index.json proves read_snapshot_text never parses it.
        index_override="INVALID JSON {{{",
    )

    text, truncated = store.read_snapshot_text(
        "4.6.1-1111", "common/buildings/00_mixed.txt", max_bytes=100
    )
    assert text == content
    assert truncated is False

    text_exact, truncated_exact = store.read_snapshot_text(
        "4.6.1-1111", "common/buildings/00_mixed.txt", max_bytes=len(content)
    )
    assert text_exact == content
    assert truncated_exact is False

    text_trunc, truncated_flag = store.read_snapshot_text(
        "4.6.1-1111", "common/buildings/00_mixed.txt", max_bytes=10
    )
    assert text_trunc == "ABCDEFGHIJ"
    assert truncated_flag is True

    with pytest.raises(FileNotFoundError):
        store.read_snapshot_text("4.6.1-1111", "common/buildings/missing.txt")

    with pytest.raises(FileNotFoundError):
        store.read_snapshot_text("4.9.9-0000", "common/buildings/00_mixed.txt")

    with pytest.raises(ValueError):
        store.read_snapshot_text("bad/key", "common/buildings/00_mixed.txt")


# ---------------------------------------------------------------------------
# Pure helper tests
# ---------------------------------------------------------------------------


def test_parse_snapshot_version_tuple() -> None:
    assert parse_snapshot_version_tuple("4.6.2-9281") == (4, 6, 2)
    assert parse_snapshot_version_tuple("3.14.159") == (3, 14, 159)
    assert parse_snapshot_version_tuple("invalid") is None


def test_round_robin_cap_is_deterministic() -> None:
    buckets = {
        "mod_b": ["b1", "b2", "b3"],
        "mod_a": ["a1", "a2", "a3"],
        "mod_c": ["c1"],
    }
    picked, truncated = round_robin_cap(buckets, 4)
    assert truncated is True
    assert picked == ["a1", "b1", "c1", "a2"]

    all_items, truncated_all = round_robin_cap(buckets, 10)
    assert truncated_all is False
    assert all_items == ["a1", "a2", "a3", "b1", "b2", "b3", "c1"]

    none_items, truncated_none = round_robin_cap(buckets, 0)
    assert none_items == []
    assert truncated_none is True


# ---------------------------------------------------------------------------
# analyze_vanilla_overlap
# ---------------------------------------------------------------------------


def test_analyze_vanilla_overlap_changes_cross_file_and_moved_objects(
    tmp_path: Path,
) -> None:
    store = VanillaSnapshotStore(tmp_path)
    old_files = {
        "common/buildings/00_cap.txt": (
            "b_changed = {\n\tbase_buildtime = 360\n}\n"
            "b_moved = {\n\tbase_buildtime = 100\n}\n"
        ),
        "common/buildings/00_removed.txt": "b_removed = {\n\tbase_buildtime = 50\n}\n",
        "interface/old.gui": "guiTypes = { }\n",
    }
    new_files = {
        "common/buildings/00_cap.txt": (
            "b_changed = {\n\tbase_buildtime = 720\n}\n"
        ),
        "common/buildings/00_moved_dest.txt": (
            "b_moved = {\n\tbase_buildtime = 100\n}\n"
            "b_new = {\n\tbase_buildtime = 200\n}\n"
        ),
        "common/buildings/00_added.txt": "b_added_file = {\n\tbase_buildtime = 90\n}\n",
        "interface/old.gui": "guiTypes = { position = { x = 1 y = 2 } }\n",
    }
    _write_snapshot_zip(store, "4.6.1-1000", old_files, cache_version=CACHE_VERSION)
    _write_snapshot_zip(store, "4.6.2-2000", new_files, cache_version=CACHE_VERSION)

    vanilla = _make_layer(tmp_path, 0, "vanilla", "Vanilla", new_files)
    mod = _make_layer(
        tmp_path,
        1,
        "mod_one",
        "Mod One",
        {
            # Cross-file Tier 2 override of b_changed (changed), b_moved (moved, same hash -> ignored!)
            "common/buildings/zz_mod.txt": (
                "b_changed = {\n\tbase_buildtime = 500\n}\n"
                "b_moved = {\n\tbase_buildtime = 100\n}\n"
            ),
            # Tier 1 same-path on removed file
            "common/buildings/00_removed.txt": "b_removed = {\n\tbase_buildtime = 50\n}\n",
            # Tier 1 same-path on added file
            "common/buildings/00_added.txt": "b_added_file = {\n\tbase_buildtime = 10\n}\n",
            # FILE_ONLY folder
            "interface/old.gui": "guiTypes = { position = { x = 9 y = 9 } }\n",
        },
    )
    world_index = resolve_world_index([vanilla, mod])
    report = analyze_vanilla_overlap(store, world_index, "4.6.1-1000", "4.6.2-2000")

    assert report.available is True
    assert report.reason is None
    assert report.modified_vanilla_file_count == 2  # 00_cap.txt, old.gui
    assert report.removed_vanilla_file_count == 1  # 00_removed.txt
    assert report.added_vanilla_file_count == 2  # 00_moved_dest.txt, 00_added.txt
    assert report.changed_vanilla_file_count == 5
    assert report.warnings == []

    # Moved object with identical hash must NOT appear.
    assert not any(item.object_id == "b_moved" for item in report.items)

    # Cross-file Tier 2 hit on b_changed.
    b_changed_hits = [
        item for item in report.items if item.object_id == "b_changed"
    ]
    assert len(b_changed_hits) == 1
    assert b_changed_hits[0].overlap_scope == "object"
    assert b_changed_hits[0].vanilla_relpath == "common/buildings/00_cap.txt"
    assert b_changed_hits[0].mod_relpath == "common/buildings/zz_mod.txt"
    assert b_changed_hits[0].object_change == "modified"
    assert b_changed_hits[0].is_winner is True

    # FILE_ONLY hit on interface/old.gui.
    gui_hits = [
        item for item in report.items if item.mod_relpath == "interface/old.gui"
    ]
    assert len(gui_hits) == 1
    assert gui_hits[0].overlap_scope == "file"
    assert gui_hits[0].vanilla_change == "modified"

    # Removed and added files emit file-level items too.
    assert any(
        i.mod_relpath == "common/buildings/00_removed.txt"
        and i.overlap_scope == "file"
        and i.vanilla_change == "removed"
        for i in report.items
    )
    assert any(
        i.mod_relpath == "common/buildings/00_added.txt"
        and i.overlap_scope == "file"
        and i.vanilla_change == "added"
        for i in report.items
    )


def test_analyze_vanilla_overlap_cache_version_and_reverse_warnings(
    tmp_path: Path,
) -> None:
    store = VanillaSnapshotStore(tmp_path)
    same_content = "b_same = {\n\tbase_buildtime = 100\n}\n"
    _write_snapshot_zip(
        store,
        "4.6.1-1000",
        {"common/buildings/00_same.txt": same_content},
        cache_version=CACHE_VERSION - 1,
        parse_objects=False,
    )
    _write_snapshot_zip(
        store,
        "4.6.2-2000",
        {"common/buildings/00_same.txt": same_content},
        cache_version=CACHE_VERSION,
        parse_objects=True,
    )
    vanilla = _make_layer(
        tmp_path, 0, "vanilla", "Vanilla", {"common/buildings/00_same.txt": same_content}
    )
    mod = _make_layer(
        tmp_path, 1, "mod_a", "Mod A", {"common/buildings/00_same.txt": same_content}
    )
    world_index = resolve_world_index([vanilla, mod])

    # Reversed order (new -> old) AND differing cache_version.
    report = analyze_vanilla_overlap(store, world_index, "4.6.2-2000", "4.6.1-1000")
    assert report.available is True
    # Byte-identical file must produce zero changed files / zero false "added" objects!
    assert report.changed_vanilla_file_count == 0
    assert report.total_overlaps == 0
    assert any("cache version" in w.lower() for w in report.warnings)
    assert any("newer than" in w.lower() for w in report.warnings)


def test_analyze_vanilla_overlap_missing_or_corrupt_snapshot(tmp_path: Path) -> None:
    store = VanillaSnapshotStore(tmp_path)
    _write_snapshot_zip(store, "4.6.1-1000", {})
    (store.snapshots_dir / "4.6.2-bad.zip").write_bytes(b"corrupt")
    vanilla = _make_layer(tmp_path, 0, "vanilla", "Vanilla", {})
    world_index = resolve_world_index([vanilla])

    report_missing = analyze_vanilla_overlap(store, world_index, "4.9.9-0000", "4.6.1-1000")
    assert report_missing.available is False
    assert report_missing.reason is not None

    report_corrupt = analyze_vanilla_overlap(store, world_index, "4.6.1-1000", "4.6.2-bad")
    assert report_corrupt.available is False
    assert report_corrupt.reason is not None


def test_winner_classification_tier1_replace_path_merge_and_localisation(
    tmp_path: Path,
) -> None:
    vanilla = _make_layer(
        tmp_path,
        0,
        "vanilla",
        "Vanilla",
        {
            "common/buildings/00_b.txt": "shared_key = {\n\tbase_buildtime = 10\n}\n",
            "localisation/english/vanilla_l_english.yml": (
                "l_english:\n shared_key:0 \"Vanilla Loca\"\n"
            ),
            "common/on_actions/00_oa.txt": "on_game_start = {\n\tevents = { a }\n}\n",
            "common/suppressed/00_s.txt": "s_obj = {\n\tval = 1\n}\n",
        },
    )
    mod_a = _make_layer(
        tmp_path,
        1,
        "mod_a",
        "Mod A",
        {
            "common/buildings/00_b.txt": "shared_key = {\n\tbase_buildtime = 20\n}\n",
            "localisation/english/a_l_english.yml": (
                "l_english:\n shared_key:0 \"Mod A Loca\"\n"
            ),
            "common/on_actions/00_oa.txt": "on_game_start = {\n\tevents = { b }\n}\n",
            "common/suppressed/00_s.txt": "s_obj = {\n\tval = 2\n}\n",
        },
    )
    mod_b = _make_layer(
        tmp_path,
        2,
        "mod_b",
        "Mod B",
        {
            # Tier 1 shadows mod_a's 00_b.txt
            "common/buildings/00_b.txt": "shared_key = {\n\tbase_buildtime = 30\n}\n",
            # Higher-priority LOCA_REPLACE wins over mod_a's ordinary loca
            "localisation/english/replace/z_l_english.yml": (
                "l_english:\n shared_key:0 \"Mod B Loca\"\n"
            ),
            # Suppresses mod_a's common/suppressed/
            "common/suppressed/01_keep.txt": "s_other = {\n\tval = 3\n}\n",
        },
        replace_path=("common/suppressed",),
    )

    world_index = resolve_world_index([vanilla, mod_a, mod_b])
    lookup = build_winner_lookup(world_index)

    # Tier 1 shadowing
    fe_a_b = mod_a.manifest.files["common/buildings/00_b.txt"]
    gc_b, rs_b = group_category_for_relpath(fe_a_b.relpath)
    assert classify_hit_winner(
        world_index, lookup, mod_a, fe_a_b, group_category=gc_b, rule_spec=rs_b
    ) == (False, "Mod B")

    # replace_path suppression
    fe_a_s = mod_a.manifest.files["common/suppressed/00_s.txt"]
    gc_s, rs_s = group_category_for_relpath(fe_a_s.relpath)
    is_win, by = classify_hit_winner(
        world_index, lookup, mod_a, fe_a_s, group_category=gc_s, rule_spec=rs_s
    )
    assert is_win is False
    assert by == "Mod B"

    # MERGE folder stays active
    fe_a_oa = mod_a.manifest.files["common/on_actions/00_oa.txt"]
    gc_oa, rs_oa = group_category_for_relpath(fe_a_oa.relpath)
    assert rs_oa.rule == "MERGE"
    assert classify_hit_winner(
        world_index,
        lookup,
        mod_a,
        fe_a_oa,
        group_category=gc_oa,
        rule_spec=rs_oa,
        object_id="on_game_start",
    ) == (True, None)

    # Localisation conflict via ConflictRecord (no collision with common/buildings shared_key)
    fe_a_loca = mod_a.manifest.files["localisation/english/a_l_english.yml"]
    gc_loca, rs_loca = group_category_for_relpath(fe_a_loca.relpath)
    assert gc_loca == "localisation/english"
    assert classify_hit_winner(
        world_index,
        lookup,
        mod_a,
        fe_a_loca,
        group_category=gc_loca,
        rule_spec=rs_loca,
        object_id="shared_key",
    ) == (False, "Mod B")

    fe_b_loca = mod_b.manifest.files["localisation/english/replace/z_l_english.yml"]
    assert classify_hit_winner(
        world_index,
        lookup,
        mod_b,
        fe_b_loca,
        group_category=gc_loca,
        rule_spec=rs_loca,
        object_id="shared_key",
    ) == (True, None)


def test_pre_cap_per_mod_counts_and_round_robin_cap(tmp_path: Path) -> None:
    store = VanillaSnapshotStore(tmp_path)
    old_files = {f"common/buildings/00_{i}.txt": f"b_{i} = {{ val = 1 }}\n" for i in range(6)}
    new_files = {f"common/buildings/00_{i}.txt": f"b_{i} = {{ val = 2 }}\n" for i in range(6)}
    _write_snapshot_zip(store, "4.6.1-1000", old_files)
    _write_snapshot_zip(store, "4.6.2-2000", new_files)

    vanilla = _make_layer(tmp_path, 0, "vanilla", "Vanilla", new_files)
    mod_a = _make_layer(tmp_path, 1, "mod_a", "Mod A", new_files)
    mod_b = _make_layer(tmp_path, 2, "mod_b", "Mod B", new_files)
    world_index = resolve_world_index([vanilla, mod_a, mod_b])

    report = analyze_vanilla_overlap(
        store, world_index, "4.6.1-1000", "4.6.2-2000", max_items=4
    )
    assert report.truncated is True
    assert report.total_items == 12
    assert report.total_overlaps == 12
    assert len(report.items) == 4
    # mod_b wins Tier 1 on all 6 files; mod_a is overridden on all 6.
    assert report.per_mod_counts["mod_a"] == {"active": 0, "overridden": 6}
    assert report.per_mod_counts["mod_b"] == {"active": 6, "overridden": 0}
    # Round-robin keeps representation from both mods.
    assert {item.registry_id for item in report.items} == {"mod_a", "mod_b"}


# ---------------------------------------------------------------------------
# load_overlap_diff
# ---------------------------------------------------------------------------


def test_load_overlap_diff_cross_file_slicing_and_truncation(tmp_path: Path) -> None:
    store = VanillaSnapshotStore(tmp_path)
    old_txt = (
        "b_alpha = {\n\tcost = 100\n}\n"
        "b_beta = {\n\tcost = 10\n}\n"
    )
    new_txt = (
        "b_alpha = {\n\tcost = 200\n}\n"
        "b_beta = {\n\tcost = 10\n}\n"
    )
    mod_txt = "b_alpha = {\n\tcost = 300\n}\n"

    _write_snapshot_zip(store, "4.6.1-1000", {"common/buildings/00_cap.txt": old_txt})
    _write_snapshot_zip(store, "4.6.2-2000", {"common/buildings/00_cap.txt": new_txt})

    vanilla = _make_layer(tmp_path, 0, "vanilla", "Vanilla", {"common/buildings/00_cap.txt": new_txt})
    mod = _make_layer(tmp_path, 1, "mod_one", "Mod One", {"common/buildings/zz_mod.txt": mod_txt})
    world_index = resolve_world_index([vanilla, mod])

    res = load_overlap_diff(
        store,
        world_index,
        "4.6.1-1000",
        "4.6.2-2000",
        "common/buildings/00_cap.txt",
        "common/buildings/zz_mod.txt",
        "mod_one",
        object_id="b_alpha",
    )
    assert res.object_slice_fallback is False
    assert "-	cost = 100" in res.old_vs_new_diff
    assert "+	cost = 200" in res.old_vs_new_diff
    assert "b_beta" not in res.old_vs_new_diff
    assert "-	cost = 200" in res.new_vs_mod_diff
    assert "+	cost = 300" in res.new_vs_mod_diff
    assert res.mod_truncated is False
    assert res.diff_truncated is False

    # Missing object triggers object_slice_fallback=True
    fb = load_overlap_diff(
        store,
        world_index,
        "4.6.1-1000",
        "4.6.2-2000",
        "common/buildings/00_cap.txt",
        "common/buildings/zz_mod.txt",
        "mod_one",
        object_id="does_not_exist",
    )
    assert fb.object_slice_fallback is True

    # Byte truncation flags
    trunc = load_overlap_diff(
        store,
        world_index,
        "4.6.1-1000",
        "4.6.2-2000",
        "common/buildings/00_cap.txt",
        "common/buildings/zz_mod.txt",
        "mod_one",
        read_max_bytes=22,
        diff_max_bytes=40,
    )
    assert trunc.old_vanilla_truncated is True
    assert trunc.new_vanilla_truncated is True
    assert trunc.mod_truncated is True
    assert trunc.diff_truncated is True
    assert len(trunc.old_vs_new_diff.encode("utf-8")) <= 40


def test_load_overlap_diff_security_and_error_guards(tmp_path: Path) -> None:
    store = VanillaSnapshotStore(tmp_path)
    _write_snapshot_zip(store, "4.6.1-1000", {"common/buildings/00_cap.txt": "a = {}\n"})
    _write_snapshot_zip(store, "4.6.2-2000", {"common/buildings/00_cap.txt": "a = {}\n"})

    vanilla = _make_layer(tmp_path, 0, "vanilla", "Vanilla", {"common/buildings/00_cap.txt": "a = {}\n"})
    mod = _make_layer(tmp_path, 1, "mod_one", "Mod One", {"common/buildings/zz_mod.txt": "a = {}\n"})
    # Create an unmanifested secret file inside the mod directory to ensure traversal is refused.
    (mod.root_path / "secret.txt").write_text("SECRET", encoding="utf-8")
    world_index = resolve_world_index([vanilla, mod])

    # Invalid snapshot key -> ValueError
    with pytest.raises(ValueError):
        load_overlap_diff(
            store,
            world_index,
            "../bad",
            "4.6.2-2000",
            "common/buildings/00_cap.txt",
            "common/buildings/zz_mod.txt",
            "mod_one",
        )

    # Non-mod layer (layer_index == 0) -> FileNotFoundError
    with pytest.raises(FileNotFoundError):
        load_overlap_diff(
            store,
            world_index,
            "4.6.1-1000",
            "4.6.2-2000",
            "common/buildings/00_cap.txt",
            "common/buildings/00_cap.txt",
            "vanilla",
        )

    # Unmanifested / traversal mod_relpath -> FileNotFoundError
    for bad_path in ("secret.txt", "../secret.txt", "common/buildings/missing.txt"):
        with pytest.raises(FileNotFoundError):
            load_overlap_diff(
                store,
                world_index,
                "4.6.1-1000",
                "4.6.2-2000",
                "common/buildings/00_cap.txt",
                bad_path,
                "mod_one",
            )

    # Missing snapshot zip -> FileNotFoundError
    with pytest.raises(FileNotFoundError):
        load_overlap_diff(
            store,
            world_index,
            "4.9.9-0000",
            "4.6.2-2000",
            "common/buildings/00_cap.txt",
            "common/buildings/zz_mod.txt",
            "mod_one",
        )


def test_load_overlap_diff_removed_and_added_object_in_surviving_file(
    tmp_path: Path,
) -> None:
    store = VanillaSnapshotStore(tmp_path)
    old_txt = (
        "b_sibling = {\n\tcost = 50\n}\n"
        "b_removed = {\n\tcost = 100\n}\n"
    )
    new_txt = (
        "b_sibling = {\n\tcost = 50\n}\n"
        "b_added = {\n\tcost = 250\n}\n"
    )
    mod_removed_txt = "b_removed = {\n\tcost = 100\n}\n"
    mod_added_txt = "b_added = {\n\tcost = 300\n}\n"

    _write_snapshot_zip(store, "4.6.1-1000", {"common/buildings/00_cap.txt": old_txt})
    _write_snapshot_zip(store, "4.6.2-2000", {"common/buildings/00_cap.txt": new_txt})

    vanilla = _make_layer(
        tmp_path, 0, "vanilla", "Vanilla", {"common/buildings/00_cap.txt": new_txt}
    )
    mod = _make_layer(
        tmp_path,
        1,
        "mod_one",
        "Mod One",
        {
            "common/buildings/zz_removed.txt": mod_removed_txt,
            "common/buildings/zz_added.txt": mod_added_txt,
        },
    )
    world_index = resolve_world_index([vanilla, mod])

    removed_res = load_overlap_diff(
        store,
        world_index,
        "4.6.1-1000",
        "4.6.2-2000",
        "common/buildings/00_cap.txt",
        "common/buildings/zz_removed.txt",
        "mod_one",
        object_id="b_removed",
    )
    assert removed_res.object_slice_fallback is False
    assert "-b_removed = {" in removed_res.old_vs_new_diff
    assert "b_sibling" not in removed_res.old_vs_new_diff
    assert "b_sibling" not in removed_res.new_vs_mod_diff

    added_res = load_overlap_diff(
        store,
        world_index,
        "4.6.1-1000",
        "4.6.2-2000",
        "common/buildings/00_cap.txt",
        "common/buildings/zz_added.txt",
        "mod_one",
        object_id="b_added",
    )
    assert added_res.object_slice_fallback is False
    assert "+b_added = {" in added_res.old_vs_new_diff
    assert "b_sibling" not in added_res.old_vs_new_diff
    assert "b_sibling" not in added_res.new_vs_mod_diff


def test_moved_and_modified_object_diff_uses_old_and_new_vanilla_paths(
    tmp_path: Path,
) -> None:
    store = VanillaSnapshotStore(tmp_path)
    old_files = {
        "common/buildings/00_b.txt": "b_moved = {\n\tcost = 100\n}\n",
    }
    new_files = {
        "common/buildings/01_c.txt": "b_moved = {\n\tcost = 200\n}\n",
    }
    _write_snapshot_zip(store, "4.6.1-1000", old_files)
    _write_snapshot_zip(store, "4.6.2-2000", new_files)

    vanilla = _make_layer(tmp_path, 0, "vanilla", "Vanilla", new_files)
    mod = _make_layer(
        tmp_path,
        1,
        "mod_one",
        "Mod One",
        {"common/buildings/zz_mod.txt": "b_moved = {\n\tcost = 300\n}\n"},
    )
    world_index = resolve_world_index([vanilla, mod])

    report = analyze_vanilla_overlap(store, world_index, "4.6.1-1000", "4.6.2-2000")
    hits = [i for i in report.items if i.object_id == "b_moved"]
    assert len(hits) == 1
    item = hits[0]
    assert item.old_vanilla_relpath == "common/buildings/00_b.txt"
    assert item.new_vanilla_relpath == "common/buildings/01_c.txt"
    assert item.vanilla_relpath == "common/buildings/01_c.txt"

    diff = load_overlap_diff(
        store,
        world_index,
        "4.6.1-1000",
        "4.6.2-2000",
        item.vanilla_relpath,
        item.mod_relpath,
        item.registry_id,
        object_id=item.object_id,
        old_vanilla_relpath=item.old_vanilla_relpath,
        new_vanilla_relpath=item.new_vanilla_relpath,
    )
    assert diff.object_slice_fallback is False
    assert "-\tcost = 100" in diff.old_vs_new_diff
    assert "+\tcost = 200" in diff.old_vs_new_diff
    assert "-\tcost = 200" in diff.new_vs_mod_diff
    assert "+\tcost = 300" in diff.new_vs_mod_diff


def test_fios_truncate_dropped_key_is_marked_overridden(tmp_path: Path) -> None:
    from stellaris_codex.model.types import TruncatedFileRecord

    vanilla = _make_layer(tmp_path, 0, "vanilla", "Vanilla", {})
    mod_a = _make_layer(
        tmp_path,
        1,
        "mod_a",
        "Mod A",
        {
            "common/buildings/00_a.txt": (
                "b_trigger = {\n\tcost = 10\n}\n"
                "b_dropped = {\n\tcost = 20\n}\n"
            ),
        },
    )
    base_index = resolve_world_index([vanilla, mod_a])
    trunc_rec = TruncatedFileRecord(
        category="common/buildings",
        truncated_layer=1,
        truncated_mod="Mod A",
        truncated_registry_id="mod_a",
        truncated_relpath="common/buildings/00_a.txt",
        trigger_key="b_trigger",
        trigger_line=1,
        earlier_layer=0,
        earlier_mod="Earlier Mod",
        earlier_registry_id="earlier",
        earlier_relpath="common/buildings/00_earlier.txt",
        dropped_keys=("b_dropped",),
        lost_keys=(),
    )
    from dataclasses import replace

    # Remove b_dropped from winning_objects to ensure truncated_objects alone handles it.
    winning_without_dropped = {
        k: v for k, v in base_index.winning_objects.items() if k[1] != "b_dropped"
    }
    index = replace(
        base_index,
        winning_objects=winning_without_dropped,
        truncated_files=(trunc_rec,),
    )
    lookup = build_winner_lookup(index)
    fe = mod_a.manifest.files["common/buildings/00_a.txt"]
    gc, rs = group_category_for_relpath(fe.relpath)

    is_win, reason = classify_hit_winner(
        index, lookup, mod_a, fe, group_category=gc, rule_spec=rs, object_id="b_dropped"
    )
    assert is_win is False
    assert reason == "truncated by Earlier Mod (b_trigger)"


def test_new_vanilla_object_lost_to_same_path_mod_file_emits_file_row(
    tmp_path: Path,
) -> None:
    store = VanillaSnapshotStore(tmp_path)
    old_files = {
        "common/buildings/a.txt": "x = {\n\tcost = 100\n}\n",
    }
    new_files = {
        "common/buildings/a.txt": (
            "x = {\n\tcost = 200\n}\n"
            "y_new = {\n\tcost = 300\n}\n"
        ),
    }
    _write_snapshot_zip(store, "4.6.1-1000", old_files)
    _write_snapshot_zip(store, "4.6.2-2000", new_files)

    vanilla = _make_layer(tmp_path, 0, "vanilla", "Vanilla", new_files)
    mod = _make_layer(
        tmp_path,
        1,
        "mod_one",
        "Mod One",
        {"common/buildings/a.txt": "x = {\n\tcost = 150\n}\n"},
    )
    world_index = resolve_world_index([vanilla, mod])
    report = analyze_vanilla_overlap(store, world_index, "4.6.1-1000", "4.6.2-2000")

    obj_rows = [
        i
        for i in report.items
        if i.overlap_scope == "object" and i.object_id == "x"
    ]
    file_rows = [
        i
        for i in report.items
        if i.overlap_scope == "file" and i.mod_relpath == "common/buildings/a.txt"
    ]
    assert len(obj_rows) == 1
    assert len(file_rows) == 1
    assert file_rows[0].vanilla_change == "modified"


def test_moved_into_file_vanilla_object_lost_to_same_path_mod_file_emits_file_row(
    tmp_path: Path,
) -> None:
    store = VanillaSnapshotStore(tmp_path)
    old_files = {
        "common/buildings/a.txt": "x = {\n\tcost = 100\n}\n",
        "common/buildings/b.txt": "z = {\n\tcost = 50\n}\n",
    }
    new_files = {
        "common/buildings/a.txt": (
            "x = {\n\tcost = 200\n}\n"
            "z = {\n\tcost = 50\n}\n"
        ),
        "common/buildings/b.txt": "",
    }
    _write_snapshot_zip(store, "4.6.1-1000", old_files)
    _write_snapshot_zip(store, "4.6.2-2000", new_files)

    vanilla = _make_layer(tmp_path, 0, "vanilla", "Vanilla", new_files)
    mod = _make_layer(
        tmp_path,
        1,
        "mod_one",
        "Mod One",
        {"common/buildings/a.txt": "x = {\n\tcost = 150\n}\n"},
    )
    world_index = resolve_world_index([vanilla, mod])
    report = analyze_vanilla_overlap(store, world_index, "4.6.1-1000", "4.6.2-2000")

    obj_rows = [
        i
        for i in report.items
        if i.overlap_scope == "object" and i.object_id == "x"
    ]
    file_rows = [
        i
        for i in report.items
        if i.overlap_scope == "file" and i.mod_relpath == "common/buildings/a.txt"
    ]
    assert len(obj_rows) == 1
    assert len(file_rows) == 1
    assert file_rows[0].vanilla_change == "modified"
