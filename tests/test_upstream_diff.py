"""Unit tests for Q6 Phase 1: upstream storage, pin API, needs_deploy diff, and upstream_diff."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

import pytest

from stellaris_codex.index.cache import parse_manifest_file_objects
from stellaris_codex.index.resolver import WorldIndex
from stellaris_codex.index.vfs import DigestCache, FileEntry, LayerManifest, VfsLayerInput
from stellaris_codex.model.types import (
    ConflictRecord,
    Playset,
    PlaysetItem,
    ProvenanceEntry,
)
from stellaris_codex.playsets.store import PlaysetStore
from stellaris_codex.patch.deploy import deploy_patch
from stellaris_codex.patch.entry_builder import build_patch_entry_with_upstream
from stellaris_codex.patch.materializer import PatchEntry
from stellaris_codex.patch.source_tracking import (
    MAX_UPSTREAM_TEXT_BYTES,
    extract_object_hash_and_slice,
    sha256_bytes,
)
from stellaris_codex.patch.staleness import check_entry_staleness
from stellaris_codex.patch.upstream_diff import compute_upstream_diff, suggest_patch_sources
from stellaris_codex.patch.workspace import (
    PatchWorkspace,
    SourcePinInput,
    _entry_from_dict,
)
from stellaris_codex.validate.error_log import compute_staleness_warnings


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


def _make_world(layers: list[VfsLayerInput]) -> WorldIndex:
    return WorldIndex(
        layers=list(layers),
        active_files={},
        conflicts=[],
    )


def _file_entry(
    entry_id: str = "e1",
    *,
    source_mod: str = "Mod A",
    source_relpath: str = "common/buildings/00_test.txt",
    content: str = "building_a = { base_buildtime = 100 }\n",
    source_registry_id: str = "",
    source_hash: str = "",
    source_pinned_at: str = "",
    source_pin_origin: str = "",
    source_is_binary: bool = False,
    source_text_omitted: bool = False,
    source_frozen_ref: str = "",
    content_kind: str = "text",
) -> PatchEntry:
    return PatchEntry(
        entry_id=entry_id,
        tier="file",
        category="common/buildings",
        key=source_relpath,
        rule="LOAD_ORDER",
        source_mod=source_mod,
        source_relpath=source_relpath,
        target_filename=source_relpath,
        content_kind=content_kind,  # type: ignore[arg-type]
        content=content,
        source_registry_id=source_registry_id,
        source_hash=source_hash,
        source_pinned_at=source_pinned_at,
        source_pin_origin=source_pin_origin,  # type: ignore[arg-type]
        source_is_binary=source_is_binary,
        source_text_omitted=source_text_omitted,
        source_frozen_ref=source_frozen_ref,
    )


# ---------------------------------------------------------------------------
# 1. Storage, round-trip, delete, rollback, deploy isolation
# ---------------------------------------------------------------------------


def test_entry_from_dict_round_trips_provenance_fields() -> None:
    entry = _file_entry(
        source_registry_id="mod/ugc_123.mod",
        source_hash="abc123",
        source_pinned_at="2027-01-02T00:00:00Z",
        source_pin_origin="manual_live",
        source_is_binary=False,
        source_text_omitted=True,
        source_frozen_ref="freeze_v1",
    )
    loaded = _entry_from_dict(asdict(entry))
    assert loaded.source_pinned_at == "2027-01-02T00:00:00Z"
    assert loaded.source_pin_origin == "manual_live"
    assert loaded.source_is_binary is False
    assert loaded.source_text_omitted is True
    assert loaded.source_frozen_ref == "freeze_v1"

    # Legacy dict without new keys defaults cleanly
    raw = asdict(entry)
    for key in (
        "source_pinned_at",
        "source_pin_origin",
        "source_is_binary",
        "source_text_omitted",
        "source_frozen_ref",
    ):
        raw.pop(key)
    legacy = _entry_from_dict(raw)
    assert legacy.source_pinned_at == ""
    assert legacy.source_pin_origin == ""
    assert legacy.source_is_binary is False
    assert legacy.source_text_omitted is False
    assert legacy.source_frozen_ref == ""


def test_upstream_write_read_normalize_and_delete(tmp_path: Path) -> None:
    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch("Test Patch", slug="test-patch")

    entry = _file_entry(
        source_registry_id="mod/ugc_1.mod",
        source_hash="h1",
        source_pin_origin="caller",
    )
    saved = ws.upsert_entry("test-patch", entry, upstream_text="\ufeffline1\r\nline2\r\n")
    assert saved.source_pinned_at != ""
    up_path = ws.root / "test-patch" / "upstream" / "e1.txt"
    assert up_path.is_file()
    assert up_path.read_bytes() == b"line1\nline2\n"
    assert ws.read_upstream_text("test-patch", "e1") == "line1\nline2\n"

    # Git checkout CRLF normalization on read
    up_path.write_bytes(b"\xef\xbb\xbfline1\r\nline2\r\n")
    assert ws.read_upstream_text("test-patch", "e1") == "line1\nline2\n"

    # deploy_patch never deploys upstream/
    user_dir = tmp_path / "user"
    user_dir.mkdir()
    ps_store = PlaysetStore(tmp_path / "playsets")
    with patch("stellaris_codex.patch.deploy._require_paradox_not_running"):
        deploy_patch(ws, "test-patch", user_dir, ps_store, None)
    deployed_dir = user_dir / "mod" / "codex_patch_test-patch"
    assert not (deployed_dir / "upstream").exists()

    # delete_entry removes upstream/<entry_id>.txt
    ws.delete_entry("test-patch", "e1")
    assert not up_path.exists()
    assert ws.read_upstream_text("test-patch", "e1") is None


def test_delete_entry_rollback_restores_upstream_file(tmp_path: Path) -> None:
    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch("Rollback Patch", slug="rb-patch")
    entry = _file_entry(
        source_registry_id="mod/ugc_1.mod",
        source_hash="h1",
        source_pin_origin="caller",
    )
    ws.upsert_entry("rb-patch", entry, upstream_text="baseline\n")
    up_path = ws.root / "rb-patch" / "upstream" / "e1.txt"
    assert up_path.read_text(encoding="utf-8") == "baseline\n"

    with (
        patch("stellaris_codex.patch.workspace.materialize_patch_tree", side_effect=RuntimeError("boom")),
        pytest.raises(RuntimeError, match="boom"),
    ):
        ws.delete_entry("rb-patch", "e1")

    assert up_path.is_file()
    assert up_path.read_text(encoding="utf-8") == "baseline\n"
    assert ws.has_entry("rb-patch", "e1")


def test_upsert_entries_batch_upstream_texts_and_clear_pins(tmp_path: Path) -> None:
    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch("Batch Patch", slug="batch-patch")

    e1 = _file_entry("e1", source_relpath="common/a.txt", source_registry_id="mod/a.mod", source_hash="ha")
    e2 = _file_entry("e2", source_relpath="common/b.txt", source_registry_id="mod/b.mod", source_hash="hb")
    ws.upsert_entries_batch(
        "batch-patch",
        [e1, e2],
        upstream_texts={"e1": "old a\n", "e2": "old b\n"},
    )
    assert ws.read_upstream_text("batch-patch", "e1") == "old a\n"
    assert ws.read_upstream_text("batch-patch", "e2") == "old b\n"

    # clear_source_pins wins even if incoming entry still carries source fields
    e1_re = _file_entry("e1", source_relpath="common/a.txt", source_registry_id="mod/a.mod", source_hash="ha")
    ws.upsert_entries_batch(
        "batch-patch",
        [e1_re],
        upstream_texts={"e1": "should not be written"},
        clear_source_pins={"e1"},
    )
    loaded = {e.entry_id: e for e in ws.load_entries("batch-patch")}
    assert loaded["e1"].source_registry_id == ""
    assert loaded["e1"].source_hash == ""
    assert loaded["e1"].source_pin_origin == ""
    assert ws.read_upstream_text("batch-patch", "e1") is None
    assert ws.read_upstream_text("batch-patch", "e2") == "old b\n"


def test_2mb_cap_and_binary_handling(tmp_path: Path) -> None:
    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch("Cap Patch", slug="cap-patch")

    oversized = "a" * (MAX_UPSTREAM_TEXT_BYTES + 1)
    big_entry = _file_entry(
        "big",
        source_registry_id="mod/ugc_1.mod",
        source_hash="hbig",
        source_pin_origin="caller",
    )
    saved_big = ws.upsert_entry("cap-patch", big_entry, upstream_text=oversized)
    assert saved_big.source_text_omitted is True
    assert ws.read_upstream_text("cap-patch", "big") is None

    bin_entry = _file_entry(
        "bin",
        source_relpath="gfx/icon.dds",
        content="",
        content_kind="binary",
        source_registry_id="mod/ugc_1.mod",
        source_hash="hbin",
        source_is_binary=True,
        source_pin_origin="caller",
    )
    saved_bin = ws.upsert_entry(
        "cap-patch",
        bin_entry,
        blob_bytes=b"\x00\x01\x02",
        upstream_text="ignored for binary",
    )
    assert saved_bin.source_is_binary is True
    assert ws.read_upstream_text("cap-patch", "bin") is None


# ---------------------------------------------------------------------------
# 2. Pin preservation rules
# ---------------------------------------------------------------------------


def test_pin_preservation_rules_on_upsert(tmp_path: Path) -> None:
    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch("Preserve", slug="preserve")

    original = _file_entry(
        "e1",
        source_mod="Original Mod",
        source_relpath="common/buildings/00_test.txt",
        source_registry_id="mod/ugc_1.mod",
        source_hash="orig_hash",
        source_pinned_at="2026-06-01T12:00:00Z",
        source_pin_origin="manual_live",
        source_frozen_ref="frozen_1",
    )
    ws.upsert_entry("preserve", original, upstream_text="original upstream\n")

    # 1. Empty incoming source fields preserve existing pin & baseline
    empty_in = _file_entry("e1", source_mod="Original Mod", content="updated patch content\n")
    kept = ws.upsert_entry("preserve", empty_in)
    assert kept.source_registry_id == "mod/ugc_1.mod"
    assert kept.source_hash == "orig_hash"
    assert kept.source_pinned_at == "2026-06-01T12:00:00Z"
    assert kept.source_pin_origin == "manual_live"
    assert kept.source_frozen_ref == "frozen_1"
    assert ws.read_upstream_text("preserve", "e1") == "original upstream\n"

    # 2. Non-empty source fields without upstream_text preserve existing pin & baseline
    partial_in = _file_entry(
        "e1",
        source_mod="Original Mod",
        source_registry_id="mod/ugc_2.mod",
        source_hash="other_hash",
    )
    kept2 = ws.upsert_entry("preserve", partial_in)
    assert kept2.source_registry_id == "mod/ugc_1.mod"
    assert kept2.source_hash == "orig_hash"
    assert ws.read_upstream_text("preserve", "e1") == "original upstream\n"

    # 3. source_mod rename keeps pin (free text ignored)
    renamed_mod = _file_entry("e1", source_mod="Renamed Display Name [1]")
    kept3 = ws.upsert_entry("preserve", renamed_mod)
    assert kept3.source_registry_id == "mod/ugc_1.mod"
    assert kept3.source_hash == "orig_hash"

    # 4. Changed source_relpath or key raises ValueError without clear_source_pin or complete new pin
    changed_path = _file_entry("e1", source_relpath="common/buildings/99_other.txt")
    with pytest.raises(ValueError, match="source_relpath or key"):
        ws.upsert_entry("preserve", changed_path)

    # 5. Changed source_relpath succeeds with complete new pin
    complete_new = _file_entry(
        "e1",
        source_relpath="common/buildings/99_other.txt",
        source_registry_id="mod/ugc_9.mod",
        source_hash="new_hash",
        source_pin_origin="caller",
    )
    replaced = ws.upsert_entry("preserve", complete_new, upstream_text="new upstream\n")
    assert replaced.source_registry_id == "mod/ugc_9.mod"
    assert replaced.source_hash == "new_hash"
    assert replaced.source_pinned_at != "2026-06-01T12:00:00Z"
    assert ws.read_upstream_text("preserve", "e1") == "new upstream\n"

    # 6. clear_source_pin=True wins over incoming source fields
    cleared = ws.upsert_entry(
        "preserve",
        _file_entry(
            "e1",
            source_relpath="common/buildings/00_test.txt",
            source_registry_id="mod/ugc_7.mod",
            source_hash="h7",
        ),
        upstream_text="should not write",
        clear_source_pin=True,
    )
    assert cleared.source_registry_id == ""
    assert cleared.source_hash == ""
    assert ws.read_upstream_text("preserve", "e1") is None


# ---------------------------------------------------------------------------
# 3. pin_entry_sources, needs_deploy, and error_log.py
# ---------------------------------------------------------------------------


def test_pin_entry_sources_preserves_patch_json_mod_tree_and_needs_deploy(tmp_path: Path) -> None:
    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch("Pin Test", slug="pin-test")
    entry = _file_entry("e1", source_mod="Orig Mod", source_relpath="common/buildings/00_test.txt")
    ws.upsert_entry("pin-test", entry)

    user_dir = tmp_path / "user"
    user_dir.mkdir()
    ps_store = PlaysetStore(tmp_path / "playsets")
    with patch("stellaris_codex.patch.deploy._require_paradox_not_running"):
        deploy_patch(ws, "pin-test", user_dir, ps_store, None)
    info_before = ws.get_patch("pin-test")
    assert info_before["needs_deploy"] is False
    deployed_sha = info_before["last_deployed_sha"]
    patch_json_before = (ws.root / "pin-test" / "patch.json").read_bytes()

    # Pre-existing dirt under <slug>/ must be committed separately first
    dirty_note = ws.root / "pin-test" / "pending.txt"
    dirty_note.write_text("pending", encoding="utf-8")

    # Pin entry sources
    pinned = ws.pin_entry_sources(
        "pin-test",
        [
            SourcePinInput(
                entry_id="e1",
                source_registry_id="mod/ugc_42.mod",
                source_hash="hash_v1",
                upstream_text="old line\n",
                source_pin_origin="caller",
                source_pinned_at="2026-01-01T00:00:00Z",
            )
        ],
    )
    assert len(pinned) == 1
    assert pinned[0].source_mod == "Orig Mod"
    assert pinned[0].source_relpath == "common/buildings/00_test.txt"
    assert pinned[0].source_registry_id == "mod/ugc_42.mod"
    assert pinned[0].source_pinned_at == "2026-01-01T00:00:00Z"
    assert (ws.root / "pin-test" / "patch.json").read_bytes() == patch_json_before

    history = ws.get_history("pin-test", limit=5)
    assert history[1]["message"] == "chore(pin-test): recover pending workspace changes"

    # needs_deploy stays False after pin-only commit
    info_after = ws.get_patch("pin-test")
    assert info_after["last_deployed_sha"] == deployed_sha
    assert info_after["latest_sha"] != deployed_sha
    assert info_after["needs_deploy"] is False

    # error_log emits no patch_undeployed warning
    playset = Playset(
        slug="ps1",
        name="Test",
        source="test",
        updated_at="2027-01-02T00:00:00Z",
        items=[PlaysetItem(type="mod", registry_id="mod/codex_patch_pin-test.mod", enabled=True)],
    )
    warnings = compute_staleness_warnings(
        user_dir=user_dir,
        error_log_mtime=9_999_999_999.0,
        playset=playset,
        descriptors={},
        patches=ws.list_patches(),
        missing_mod_paths=[],
    )
    assert not any(w.code == "patch_undeployed" for w in warnings)

    # Re-pinning updates source_pinned_at
    repinned = ws.pin_entry_sources(
        "pin-test",
        [
            SourcePinInput(
                entry_id="e1",
                source_registry_id="mod/ugc_42.mod",
                source_hash="hash_v2",
                upstream_text="new line\n",
                source_pin_origin="manual_live",
            )
        ],
    )
    assert repinned[0].source_pinned_at != "2026-01-01T00:00:00Z"
    assert ws.read_upstream_text("pin-test", "e1") == "new line\n"

    # Redeploy sets last_deployed_sha == latest_sha
    with patch("stellaris_codex.patch.deploy._require_paradox_not_running"):
        deploy_patch(ws, "pin-test", user_dir, ps_store, None)
    info_redeployed = ws.get_patch("pin-test")
    assert info_redeployed["last_deployed_sha"] == info_redeployed["latest_sha"]
    assert info_redeployed["needs_deploy"] is False

    # Unknown last_deployed_sha sets needs_deploy == True
    ws.set_deploy_state("pin-test", "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef")
    ws._needs_deploy_cache.clear()
    assert ws.get_patch("pin-test")["needs_deploy"] is True


def test_never_deployed_patch_has_needs_deploy_false_and_warns_undeployed(tmp_path: Path) -> None:
    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch("Never Deployed", slug="never-dep")
    ws.upsert_entry("never-dep", _file_entry("e1"))

    info = ws.get_patch("never-dep")
    assert info["deployed"] is False
    assert info["needs_deploy"] is False
    assert info["last_deployed_sha"] is None

    user_dir = tmp_path / "user"
    user_dir.mkdir()
    playset = Playset(
        slug="ps1",
        name="Test",
        source="test",
        updated_at="2027-01-02T00:00:00Z",
        items=[PlaysetItem(type="mod", registry_id="mod/codex_patch_never-dep.mod", enabled=True)],
    )
    warnings = compute_staleness_warnings(
        user_dir=user_dir,
        error_log_mtime=9_999_999_999.0,
        playset=playset,
        descriptors={},
        patches=ws.list_patches(),
        missing_mod_paths=[],
    )
    assert any(w.code == "patch_undeployed" for w in warnings)


def test_pin_entry_sources_commits_nothing_when_any_id_missing(tmp_path: Path) -> None:
    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch("All Or Nothing", slug="aon")
    ws.upsert_entry("aon", _file_entry("e1"))

    with pytest.raises(FileNotFoundError, match="missing_a.*missing_b"):
        ws.pin_entry_sources(
            "aon",
            [
                SourcePinInput(entry_id="e1", source_registry_id="mod/a.mod", source_hash="ha"),
                SourcePinInput(entry_id="missing_a", source_registry_id="mod/a.mod", source_hash="ha"),
                SourcePinInput(entry_id="missing_b", source_registry_id="mod/a.mod", source_hash="ha"),
            ],
        )
    loaded = {e.entry_id: e for e in ws.load_entries("aon")}
    assert loaded["e1"].source_registry_id == ""


# ---------------------------------------------------------------------------
# 4. extract_object_hash_and_slice & build_patch_entry_with_upstream
# ---------------------------------------------------------------------------


def test_extract_object_hash_and_slice_normalizes_mixed_case_path(tmp_path: Path) -> None:
    raw = b"\xef\xbb\xbfbuilding_alpha = {\r\n\tbase_buildtime = 100\r\n}\r\n"
    res = extract_object_hash_and_slice(raw, "Common\\Buildings\\00_Test.TXT", "building_alpha")
    assert res is not None
    obj_hash, slice_text = res
    assert obj_hash != ""
    assert "\r\n" not in slice_text
    assert not slice_text.startswith("\ufeff")
    assert "building_alpha" in slice_text

    # Matches check_entry_staleness
    layer = _make_layer(tmp_path, 1, "mod/ugc_1.mod", "Mod A", {"common/buildings/00_test.txt": raw})
    world = _make_world([layer])
    entry = PatchEntry(
        entry_id="e1",
        tier="object",
        category="common/buildings",
        key="building_alpha",
        rule="LIOS",
        source_registry_id="mod/ugc_1.mod",
        source_relpath="common/buildings/00_test.txt",
        source_hash=obj_hash,
    )
    assert (
        check_entry_staleness(
            entry,
            world,
            compat_version=None,
            installed_registry_ids={"mod/ugc_1.mod"},
        )
        is None
    )


def test_build_patch_entry_with_upstream_reads_from_tracked_layer_and_sets_frozen_ref(tmp_path: Path) -> None:
    mod_bytes = b"building_x = {\n\tbase_buildtime = 120\n}\n"
    patch_bytes = b"building_x = {\n\tbase_buildtime = 999\n}\n"
    mod_layer = _make_layer(tmp_path, 1, "mod/ugc_100.mod", "Source Mod", {"common/buildings/00_x.txt": mod_bytes})
    patch_layer = _make_layer(
        tmp_path,
        2,
        "mod/codex_patch_other.mod",
        "Other Codex Patch",
        {"common/buildings/00_x.txt": patch_bytes},
    )
    world = _make_world([mod_layer, patch_layer])

    mod_obj = mod_layer.manifest.files["common/buildings/00_x.txt"].objects[0]
    patch_obj = patch_layer.manifest.files["common/buildings/00_x.txt"].objects[0]
    conflict = ConflictRecord(
        conflict_id="c1",
        tier="object",
        scope="duplicate_ok",
        rule="LIOS",
        category="common/buildings",
        key="building_x",
        resolution_reason="",
        identical=False,
        winner_layer=2,
        losing_layers=(1,),
        timeline=(
            ProvenanceEntry(
                layer_index=1,
                mod_name="Source Mod",
                registry_id="mod/ugc_100.mod",
                relpath="common/buildings/00_x.txt",
                start_line=mod_obj.start_line,
                end_line=mod_obj.end_line,
                status="overridden",
                normalized_hash=mod_obj.normalized_hash,
            ),
            ProvenanceEntry(
                layer_index=2,
                mod_name="Other Codex Patch",
                registry_id="mod/codex_patch_other.mod",
                relpath="common/buildings/00_x.txt",
                start_line=patch_obj.start_line,
                end_line=patch_obj.end_line,
                status="winner",
                normalized_hash=patch_obj.normalized_hash,
            ),
        ),
    )

    entry, blob, upstream = build_patch_entry_with_upstream(
        world,
        "my-patch",
        conflict,
        source_layer=2,
        frozen_refs={"mod/ugc_100.mod": "frozen_copy_ref"},
    )
    assert blob is None
    assert entry.source_registry_id == "mod/ugc_100.mod"
    assert entry.source_hash == mod_obj.normalized_hash
    assert entry.source_pin_origin == "creation"
    assert entry.source_frozen_ref == "frozen_copy_ref"
    assert entry.source_pinned_at != ""
    assert upstream is not None
    assert "base_buildtime = 120" in upstream
    assert "999" not in upstream


# ---------------------------------------------------------------------------
# 5. compute_upstream_diff
# ---------------------------------------------------------------------------


def test_compute_upstream_diff_states(tmp_path: Path) -> None:
    rel = "common/buildings/00_d.txt"
    old_raw = b"building_d = {\n\tbase_buildtime = 100\n}\n"
    new_raw = b"building_d = {\n\tbase_buildtime = 250\n}\n"
    layer = _make_layer(tmp_path, 1, "mod/ugc_1.mod", "Mod A", {rel: new_raw})
    world = _make_world([layer])

    # File tier changed diff
    entry = _file_entry(
        source_registry_id="mod/ugc_1.mod",
        source_relpath=rel,
        source_hash=sha256_bytes(old_raw),
        source_pin_origin="manual_live",
        source_pinned_at="2027-01-01T00:00:00Z",
    )
    res = compute_upstream_diff(
        entry,
        world,
        old_text=old_raw.decode("utf-8"),
        frozen_refs={"mod/ugc_1.mod": "fref"},
    )
    assert res.available is True
    assert res.changed is True
    assert res.current_is_frozen is True
    assert "-	base_buildtime = 100" in res.unified_diff
    assert "+	base_buildtime = 250" in res.unified_diff

    # Unchanged
    same_entry = _file_entry(
        source_registry_id="mod/ugc_1.mod",
        source_relpath=rel,
        source_hash=sha256_bytes(new_raw),
    )
    same_res = compute_upstream_diff(same_entry, world, old_text=new_raw.decode("utf-8"))
    assert same_res.available is True
    assert same_res.changed is False
    assert same_res.reason is None

    # Whitespace / BOM / CRLF only
    crlf_raw = b"\xef\xbb\xbfbuilding_d = {\r\n\tbase_buildtime = 250\r\n}\r\n"
    ws_layer = _make_layer(tmp_path, 1, "mod/ugc_1.mod", "Mod A", {rel: crlf_raw})
    ws_world = _make_world([ws_layer])
    ws_entry = _file_entry(
        source_registry_id="mod/ugc_1.mod",
        source_relpath=rel,
        source_hash=sha256_bytes(new_raw),
    )
    ws_res = compute_upstream_diff(ws_entry, ws_world, old_text=new_raw.decode("utf-8"))
    assert ws_res.available is True
    assert ws_res.changed is True
    assert ws_res.reason == "whitespace_or_encoding_only"
    assert ws_res.unified_diff == ""

    # new_in_patch
    nip = _file_entry(source_pin_origin="new_in_patch")
    assert compute_upstream_diff(nip, world, old_text=None).reason == "new_in_patch"

    # no_baseline & text_omitted
    assert compute_upstream_diff(entry, world, old_text=None).reason == "no_baseline"
    omitted = _file_entry(
        source_registry_id="mod/ugc_1.mod",
        source_relpath=rel,
        source_hash=sha256_bytes(old_raw),
        source_text_omitted=True,
    )
    assert compute_upstream_diff(omitted, world, old_text=None).reason == "text_omitted"

    # binary
    bin_entry = _file_entry(
        source_registry_id="mod/ugc_1.mod",
        source_relpath=rel,
        source_hash="different_hash",
        source_is_binary=True,
    )
    bin_res = compute_upstream_diff(bin_entry, world, old_text=None)
    assert bin_res.available is False
    assert bin_res.is_binary is True
    assert bin_res.reason == "binary"
    assert bin_res.changed is True

    # too_large (skip difflib)
    big_old = "x" * (MAX_UPSTREAM_TEXT_BYTES + 1)
    assert compute_upstream_diff(entry, world, old_text=big_old).reason == "too_large"

    # Truncation
    long_old = "\n".join(f"line_{i} = old" for i in range(200)) + "\n"
    long_new = "\n".join(f"line_{i} = new" for i in range(200)) + "\n"
    long_layer = _make_layer(tmp_path, 1, "mod/ugc_1.mod", "Mod A", {rel: long_new.encode("utf-8")})
    long_entry = _file_entry(
        source_registry_id="mod/ugc_1.mod",
        source_relpath=rel,
        source_hash=sha256_bytes(long_old.encode("utf-8")),
    )
    trunc_res = compute_upstream_diff(
        long_entry,
        _make_world([long_layer]),
        old_text=long_old,
        diff_max_bytes=200,
    )
    assert trunc_res.available is True
    assert trunc_res.diff_truncated is True
    assert len(trunc_res.unified_diff.encode("utf-8")) <= 200


def test_compute_upstream_diff_duplicate_object_id_parity(tmp_path: Path) -> None:
    rel = "common/buildings/00_dup.txt"
    raw = b"dup_b = {\n\tbase_buildtime = 100\n}\ndup_b = {\n\tbase_buildtime = 200\n}\n"
    layer = _make_layer(tmp_path, 1, "mod/ugc_1.mod", "Mod A", {rel: raw})
    world = _make_world([layer])
    objs = layer.manifest.files[rel].objects
    assert len(objs) == 2

    # Hash matches the SECOND object -> both staleness and diff report unchanged
    entry_match_second = PatchEntry(
        entry_id="e_dup",
        tier="object",
        category="common/buildings",
        key="dup_b",
        rule="LIOS",
        source_registry_id="mod/ugc_1.mod",
        source_relpath=rel,
        source_hash=objs[1].normalized_hash,
    )
    assert (
        check_entry_staleness(
            entry_match_second,
            world,
            compat_version=None,
            installed_registry_ids={"mod/ugc_1.mod"},
        )
        is None
    )
    diff_res = compute_upstream_diff(
        entry_match_second,
        world,
        old_text="dup_b = {\n\tbase_buildtime = 100\n}\n",
    )
    assert diff_res.changed is False
    assert diff_res.available is True


def test_compute_upstream_diff_digest_unavailable(tmp_path: Path) -> None:
    rel = "common/buildings/00_empty.txt"
    layer = _make_layer(tmp_path, 1, "mod/ugc_1.mod", "Mod A", {rel: b"a = 1\n"})
    fe = layer.manifest.files[rel]
    layer.manifest.files[rel] = FileEntry(
        relpath=fe.relpath,
        display_path=fe.display_path,
        size=fe.size,
        mtime_ns=fe.mtime_ns,
        sha256="",
        objects=(),
    )
    # Remove file on disk so _lazy_file_sha256 returns ""
    (layer.root_path / rel).unlink()
    entry = _file_entry(source_registry_id="mod/ugc_1.mod", source_relpath=rel, source_hash="abc")
    res = compute_upstream_diff(entry, _make_world([layer]), old_text="a = 1\n", digest_cache=DigestCache())
    assert res.available is False
    assert res.reason == "digest_unavailable"


# ---------------------------------------------------------------------------
# 6. check_entry_staleness (new_in_patch + provenance details)
# ---------------------------------------------------------------------------


def test_staleness_new_in_patch_and_provenance_details(tmp_path: Path) -> None:
    rel = "common/buildings/00_s.txt"
    layer = _make_layer(tmp_path, 1, "mod/ugc_1.mod", "Mod A", {rel: b"building_s = {\n\tbase_buildtime = 200\n}\n"})
    world = _make_world([layer])

    # new_in_patch with matching rule -> None (not "unknown")
    nip_ok = PatchEntry(
        entry_id="nip1",
        tier="object",
        category="common/buildings",
        key="building_s",
        rule="LIOS",
        source_relpath=rel,
        source_pin_origin="new_in_patch",
    )
    assert check_entry_staleness(nip_ok, world, compat_version=None, installed_registry_ids={"mod/ugc_1.mod"}) is None

    # new_in_patch with changed rule -> still rule_changed!
    nip_rule = PatchEntry(
        entry_id="nip2",
        tier="object",
        category="common/buildings",
        key="building_s",
        rule="FIOS",
        source_relpath=rel,
        source_pin_origin="new_in_patch",
    )
    st_rule = check_entry_staleness(nip_rule, world, compat_version=None, installed_registry_ids={"mod/ugc_1.mod"})
    assert st_rule is not None and st_rule.status == "rule_changed"

    # Provenance-aware detail strings
    manual_entry = _file_entry(
        source_registry_id="mod/ugc_1.mod",
        source_relpath=rel,
        source_hash="old_hash",
        source_pin_origin="manual_live",
        source_pinned_at="2027-01-02T03:04:05Z",
        source_frozen_ref="freeze_1",
    )
    st_manual = check_entry_staleness(manual_entry, world, compat_version=None, installed_registry_ids={"mod/ugc_1.mod"})
    assert st_manual is not None and st_manual.status == "source_changed"
    assert "pinned on 2027-01-02 (frozen copy)" in st_manual.detail

    caller_entry = _file_entry(
        source_registry_id="mod/ugc_1.mod",
        source_relpath=rel,
        source_hash="old_hash",
        source_pin_origin="caller",
        source_pinned_at="2026-12-15T00:00:00Z",
    )
    st_caller = check_entry_staleness(caller_entry, world, compat_version=None, installed_registry_ids={"mod/ugc_1.mod"})
    assert st_caller is not None and "supplied by caller on 2026-12-15" in st_caller.detail

    creation_entry = _file_entry(
        source_registry_id="mod/ugc_1.mod",
        source_relpath=rel,
        source_hash="old_hash",
        source_pin_origin="creation",
    )
    st_creation = check_entry_staleness(creation_entry, world, compat_version=None, installed_registry_ids={"mod/ugc_1.mod"})
    assert st_creation is not None and "since this entry was created" in st_creation.detail


# ---------------------------------------------------------------------------
# 7. suggest_patch_sources
# ---------------------------------------------------------------------------


def test_suggest_patch_sources_hints_and_groups(tmp_path: Path) -> None:
    vanilla = _make_layer(tmp_path, 0, "vanilla", "Stellaris", {"common/v.txt": b"v = 1\n"})
    mod_a = _make_layer(
        tmp_path,
        1,
        "mod/ugc_111.mod",
        "Mod Alpha",
        {"common/shared.txt": b"s = a\n", "common/only_a.txt": b"a = 1\n"},
    )
    mod_b = _make_layer(
        tmp_path,
        2,
        "mod/ugc_222.mod",
        "Mod Beta",
        {"common/shared.txt": b"s = b\n"},
    )
    mod_c = _make_layer(
        tmp_path,
        3,
        "mod/ugc_333.mod",
        "Mod Gamma",
        {"common/linked.txt": b"l = 1\n"},
    )
    world = _make_world([vanilla, mod_a, mod_b, mod_c])

    entries = [
        _file_entry("e_inactive", source_mod="Missing Mod [999]", source_relpath="common/only_a.txt"),
        _file_entry("e_missing", source_mod="Mod Alpha [111]", source_relpath="common/nope.txt"),
        _file_entry("e_exact", source_mod="Mod Alpha [111]", source_relpath="common/only_a.txt"),
        _file_entry("e_link", source_mod="", source_relpath="common/linked.txt"),
        _file_entry("e_ambig", source_mod="", source_relpath="common/shared.txt"),
        _file_entry("e_nip", source_mod="Mod Alpha [111]", source_relpath="common/only_a.txt", source_pin_origin="new_in_patch"),
    ]
    res = suggest_patch_sources(
        entries,
        world,
        frozen_refs={"mod/ugc_111.mod": "f_alpha"},
        patch_link_targets={"mod/ugc_333.mod"},
    )
    by_id = {s.entry_id: s for s in res.untracked}
    assert by_id["e_inactive"].best_confidence == "source_not_active"
    assert len(by_id["e_inactive"].candidates) == 1
    assert by_id["e_inactive"].candidates[0].registry_id == "mod/ugc_999.mod"

    assert by_id["e_missing"].best_confidence == "source_object_missing"
    assert by_id["e_missing"].candidates[0].current_hash == ""

    assert by_id["e_exact"].best_confidence == "exact_match"
    assert by_id["e_exact"].candidates[0].is_frozen is True
    assert by_id["e_exact"].candidates[0].frozen_ref == "f_alpha"

    assert by_id["e_link"].best_confidence == "link_match"
    assert by_id["e_link"].candidates[0].registry_id == "mod/ugc_333.mod"

    assert by_id["e_ambig"].best_confidence == "ambiguous"
    assert len(by_id["e_ambig"].candidates) == 2

    assert [s.entry_id for s in res.new_in_patch] == ["e_nip"]
    assert "e_exact" in res.grouped_by_source["mod/ugc_111.mod"]


def test_upsert_text_omitted_replaces_existing_baseline_and_refreshes_date(tmp_path: Path) -> None:
    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch("Omit Test")
    e1 = _file_entry(
        "e_omit",
        source_registry_id="mod/ugc_111.mod",
        source_hash="h_old",
        source_pin_origin="caller",
        source_pinned_at="2026-01-01T00:00:00Z",
    )
    ws.upsert_entry("omit-test", e1, upstream_text="old text\n")
    assert ws.read_upstream_text("omit-test", "e_omit") == "old text\n"

    e2 = _file_entry(
        "e_omit",
        source_registry_id="mod/ugc_111.mod",
        source_hash="h_big",
        source_pin_origin="caller",
        source_pinned_at="2026-01-01T00:00:00Z",
        source_text_omitted=True,
    )
    ws.upsert_entry("omit-test", e2, upstream_text=None)
    loaded = ws.load_entries("omit-test")[0]
    assert loaded.source_hash == "h_big"
    assert loaded.source_text_omitted is True
    assert loaded.source_pinned_at != "2026-01-01T00:00:00Z"
    assert ws.read_upstream_text("omit-test", "e_omit") is None


def test_pin_entry_sources_without_text_removes_stale_baseline(tmp_path: Path) -> None:
    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch("Pin No Text")
    e1 = _file_entry(
        "e_pin",
        source_registry_id="mod/ugc_111.mod",
        source_hash="h_old",
        source_pin_origin="caller",
    )
    ws.upsert_entry("pin-no-text", e1, upstream_text="old text\n")
    assert ws.read_upstream_text("pin-no-text", "e_pin") == "old text\n"

    ws.pin_entry_sources(
        "pin-no-text",
        [
            SourcePinInput(
                entry_id="e_pin",
                source_registry_id="mod/ugc_222.mod",
                source_hash="h_new",
                source_pin_origin="caller",
                upstream_text=None,
            )
        ],
    )
    assert ws.read_upstream_text("pin-no-text", "e_pin") is None


def test_edit_omitted_entry_preserves_source_pinned_at(tmp_path: Path) -> None:
    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch("Keep Date")
    e1 = _file_entry(
        "e_omit_keep",
        source_registry_id="mod/ugc_111.mod",
        source_hash="h_big",
        source_pin_origin="caller",
        source_pinned_at="2026-01-01T00:00:00Z",
        source_text_omitted=True,
    )
    ws.upsert_entry("keep-date", e1, upstream_text=None)
    e2 = _file_entry(
        "e_omit_keep",
        source_registry_id="mod/ugc_111.mod",
        source_hash="h_big",
        source_pin_origin="caller",
        source_pinned_at="2026-01-01T00:00:00Z",
        source_text_omitted=True,
        content="edited content\n",
    )
    ws.upsert_entry("keep-date", e2, upstream_text=None)
    loaded = ws.load_entries("keep-date")[0]
    assert loaded.source_pinned_at == "2026-01-01T00:00:00Z"


def test_suggest_unmatched_named_mod_marks_path_and_vanilla_ambiguous(tmp_path: Path) -> None:
    world = _make_world(
        [
            _make_layer(tmp_path, 0, "vanilla", "Vanilla", {"common/only_v.txt": b"x = 1\n"}),
            _make_layer(tmp_path, 1, "mod/ugc_222.mod", "BetaMod", {"common/only_b.txt": b"x = 2\n"}),
        ]
    )
    entries = [
        _file_entry("e_b", source_mod="AlphaMod", source_relpath="common/only_b.txt"),
        _file_entry("e_v", source_mod="AlphaMod", source_relpath="common/only_v.txt"),
    ]
    res = suggest_patch_sources(entries, world)
    by_id = {s.entry_id: s for s in res.untracked}
    assert by_id["e_b"].best_confidence == "ambiguous"
    assert by_id["e_v"].best_confidence == "ambiguous"


def test_compute_upstream_diff_comment_only_reports_unchanged(tmp_path: Path) -> None:
    world = _make_world(
        [
            _make_layer(
                tmp_path,
                1,
                "mod/ugc_111.mod",
                "Mod Alpha",
                {"common/buildings/00_a.txt": b"b_1 = {\n\t# new comment\n\tcost = 100\n}\n"},
            )
        ]
    )
    fe = world.layers[0].manifest.files["common/buildings/00_a.txt"]
    orig_hash = fe.objects[0].normalized_hash
    entry = PatchEntry(
        entry_id="e_cmt",
        tier="object",
        category="common/buildings",
        key="b_1",
        rule="LIOS",
        source_mod="Mod Alpha",
        source_relpath="common/buildings/00_a.txt",
        source_registry_id="mod/ugc_111.mod",
        source_hash=orig_hash,
        source_pin_origin="caller",
    )
    diff = compute_upstream_diff(
        entry,
        world,
        old_text="b_1 = {\n\t# old comment\n\tcost = 100\n}\n",
    )
    assert diff.available is True
    assert diff.changed is False
    assert diff.message == "Only comments changed."
