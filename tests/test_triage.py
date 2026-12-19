from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from stellaris_codex.index.cache import build_or_load_layer_manifest
from stellaris_codex.index.resolver import resolve_world_index
from stellaris_codex.index.vfs import DigestCache, VfsLayerInput, build_vfs_plan
from stellaris_codex.model.types import ConflictRecord, Playset, PlaysetItem, ProvenanceEntry
from stellaris_codex.playsets.store import PlaysetStore
from stellaris_codex.playsets.triage import (
    PlaysetTriageStore,
    build_layer_reg_map,
    compute_conflict_fingerprint,
)


def _write_dir_layer(
    tmp_path: Path,
    folder_name: str,
    layer_index: int,
    registry_id: str,
    mod_name: str,
    text_files: dict[str, str] | None = None,
    binary_files: dict[str, bytes] | None = None,
) -> VfsLayerInput:
    root = tmp_path / folder_name
    root.mkdir(parents=True, exist_ok=True)
    for rel, content in (text_files or {}).items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    for rel, raw in (binary_files or {}).items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    manifest, warns = build_or_load_layer_manifest(
        tmp_path / ".cache",
        layer_key=f"{folder_name}_{registry_id}",
        root_path=root,
        archive_path=None,
        force_rebuild=True,
    )
    assert warns == []
    return VfsLayerInput(
        layer_index=layer_index,
        registry_id=registry_id,
        mod_name=mod_name,
        root_path=root,
        archive_path=None,
        replace_paths=(),
        manifest=manifest,
    )


def test_fingerprint_stability_invalidation_and_revert_recovery(tmp_path: Path) -> None:
    vanilla = _write_dir_layer(
        tmp_path,
        "vanilla",
        0,
        "vanilla",
        "Vanilla",
        text_files={"common/buildings/00_base.txt": "b_base = { cost = 50 }\n"},
    )
    mod_a_files = {
        "gfx/interface/shared.gui": "guiTypes = { name = a }\n",
        "gfx/interface/identical.gui": "guiTypes = { name = same }\n",
    }
    mod_b_files = {
        "gfx/interface/shared.gui": "guiTypes = { name = b }\n",
        "gfx/interface/identical.gui": "guiTypes = { name = same }\n",
    }
    mod_c_files = {
        "common/buildings/99_unrelated.txt": "b_unrelated = { cost = 75 }\n",
    }

    # Baseline order: Mod A (1), Mod B (2), Mod C (3) -> Mod B wins over Mod A
    wi_initial = resolve_world_index(
        [
            vanilla,
            _write_dir_layer(tmp_path, "mod_a", 1, "mod/a.mod", "Mod A", text_files=mod_a_files),
            _write_dir_layer(tmp_path, "mod_b", 2, "mod/b.mod", "Mod B", text_files=mod_b_files),
            _write_dir_layer(tmp_path, "mod_c", 3, "mod/c.mod", "Mod C", text_files=mod_c_files),
        ],
        compat_version="4.5",
    )
    reg_map_initial = build_layer_reg_map(wi_initial.layers)
    assert reg_map_initial[0] == "vanilla"
    by_key_initial = {c.key: c for c in wi_initial.conflicts}

    fp_shared_initial = compute_conflict_fingerprint(
        by_key_initial["gfx/interface/shared.gui"], reg_map_initial
    )
    fp_identical_initial = compute_conflict_fingerprint(
        by_key_initial["gfx/interface/identical.gui"], reg_map_initial
    )
    assert len(fp_shared_initial) == 16
    assert len(fp_identical_initial) == 16

    # 1. Move unrelated Mod C to layer 1 -> Mod A shifts to 2, Mod B shifts to 3.
    # Fingerprints MUST remain stable despite layer index shift.
    wi_shifted = resolve_world_index(
        [
            vanilla,
            _write_dir_layer(tmp_path, "mod_c", 1, "mod/c.mod", "Mod C", text_files=mod_c_files),
            _write_dir_layer(tmp_path, "mod_a", 2, "mod/a.mod", "Mod A", text_files=mod_a_files),
            _write_dir_layer(tmp_path, "mod_b", 3, "mod/b.mod", "Mod B", text_files=mod_b_files),
        ],
        compat_version="4.5",
    )
    reg_map_shifted = build_layer_reg_map(wi_shifted.layers)
    by_key_shifted = {c.key: c for c in wi_shifted.conflicts}
    assert (
        compute_conflict_fingerprint(by_key_shifted["gfx/interface/shared.gui"], reg_map_shifted)
        == fp_shared_initial
    )

    # 2. Flip Mod B (1) before Mod A (2) -> Mod A now wins, invalidating the fingerprint.
    wi_flipped = resolve_world_index(
        [
            vanilla,
            _write_dir_layer(tmp_path, "mod_b", 1, "mod/b.mod", "Mod B", text_files=mod_b_files),
            _write_dir_layer(tmp_path, "mod_a", 2, "mod/a.mod", "Mod A", text_files=mod_a_files),
        ],
        compat_version="4.5",
    )
    reg_map_flipped = build_layer_reg_map(wi_flipped.layers)
    by_key_flipped = {c.key: c for c in wi_flipped.conflicts}
    fp_shared_flipped = compute_conflict_fingerprint(
        by_key_flipped["gfx/interface/shared.gui"], reg_map_flipped
    )
    assert fp_shared_flipped != fp_shared_initial

    # 3. Revert Mod A (1) before Mod B (2) -> exact original fingerprint recovers.
    wi_reverted = resolve_world_index(
        [
            vanilla,
            _write_dir_layer(tmp_path, "mod_a", 1, "mod/a.mod", "Mod A", text_files=mod_a_files),
            _write_dir_layer(tmp_path, "mod_b", 2, "mod/b.mod", "Mod B", text_files=mod_b_files),
        ],
        compat_version="4.5",
    )
    reg_map_reverted = build_layer_reg_map(wi_reverted.layers)
    by_key_reverted = {c.key: c for c in wi_reverted.conflicts}
    assert (
        compute_conflict_fingerprint(by_key_reverted["gfx/interface/shared.gui"], reg_map_reverted)
        == fp_shared_initial
    )

    # 4. Adding a third colliding losing mod (Mod D at layer 1) changes the fingerprint.
    wi_extra_loser = resolve_world_index(
        [
            vanilla,
            _write_dir_layer(
                tmp_path,
                "mod_d",
                1,
                "mod/d.mod",
                "Mod D",
                text_files={"gfx/interface/shared.gui": "guiTypes = { name = d }\n"},
            ),
            _write_dir_layer(tmp_path, "mod_a", 2, "mod/a.mod", "Mod A", text_files=mod_a_files),
            _write_dir_layer(tmp_path, "mod_b", 3, "mod/b.mod", "Mod B", text_files=mod_b_files),
        ],
        compat_version="4.5",
    )
    reg_map_extra = build_layer_reg_map(wi_extra_loser.layers)
    by_key_extra = {c.key: c for c in wi_extra_loser.conflicts}
    assert (
        compute_conflict_fingerprint(by_key_extra["gfx/interface/shared.gui"], reg_map_extra)
        != fp_shared_initial
    )

    # 5. Identical files diverging (identical=True -> False) invalidates the fingerprint.
    mod_b_diverged = dict(mod_b_files)
    mod_b_diverged["gfx/interface/identical.gui"] = "guiTypes = { name = changed }\n"
    wi_diverged = resolve_world_index(
        [
            vanilla,
            _write_dir_layer(tmp_path, "mod_a", 1, "mod/a.mod", "Mod A", text_files=mod_a_files),
            _write_dir_layer(
                tmp_path, "mod_b_div", 2, "mod/b.mod", "Mod B", text_files=mod_b_diverged
            ),
        ],
        compat_version="4.5",
    )
    reg_map_diverged = build_layer_reg_map(wi_diverged.layers)
    by_key_diverged = {c.key: c for c in wi_diverged.conflicts}
    assert by_key_diverged["gfx/interface/identical.gui"].identical is False
    assert (
        compute_conflict_fingerprint(
            by_key_diverged["gfx/interface/identical.gui"], reg_map_diverged
        )
        != fp_identical_initial
    )


def test_fingerprint_excludes_winner_from_losers_on_intra_mod_duplicate() -> None:
    # Intra-mod / duplicate-layer case: layer 1 and layer 3 both belong to mod/winner.mod,
    # while layer 2 and layer 4 belong to mod/z_loser.mod and mod/a_loser.mod.
    conflict_with_dup_winner = ConflictRecord(
        conflict_id="deadbeef12345678",
        tier="object",
        scope="mod_conflict",
        rule="LIOS",
        category="common/buildings",
        key="building_lab",
        resolution_reason="LIOS",
        identical=False,
        winner_layer=3,
        losing_layers=(4, 1, 2),
        timeline=(
            ProvenanceEntry(1, "Winner", "mod/winner.mod", "common/buildings/01.txt", 1, 5, "overridden", "h1"),
            ProvenanceEntry(2, "Z Loser", "mod/z_loser.mod", "common/buildings/02.txt", 1, 5, "overridden", "h2"),
            ProvenanceEntry(3, "Winner", "mod/winner.mod", "common/buildings/99.txt", 1, 5, "winner", "h3"),
            ProvenanceEntry(4, "A Loser", "mod/a_loser.mod", "common/buildings/03.txt", 1, 5, "overridden", "h4"),
        ),
    )
    conflict_clean = ConflictRecord(
        conflict_id="deadbeef12345678",
        tier="object",
        scope="mod_conflict",
        rule="LIOS",
        category="common/buildings",
        key="building_lab",
        resolution_reason="LIOS",
        identical=False,
        winner_layer=2,
        losing_layers=(1, 3),
        timeline=(
            ProvenanceEntry(1, "A Loser", "mod/a_loser.mod", "common/buildings/03.txt", 1, 5, "overridden", "h4"),
            ProvenanceEntry(2, "Winner", "mod/winner.mod", "common/buildings/99.txt", 1, 5, "winner", "h3"),
            ProvenanceEntry(3, "Z Loser", "mod/z_loser.mod", "common/buildings/02.txt", 1, 5, "overridden", "h2"),
        ),
    )

    map_dup = {
        0: "vanilla",
        1: "mod/winner.mod",
        2: "mod/z_loser.mod",
        3: "mod/winner.mod",
        4: "mod/a_loser.mod",
    }
    map_clean = {
        0: "vanilla",
        1: "mod/a_loser.mod",
        2: "mod/winner.mod",
        3: "mod/z_loser.mod",
    }

    fp_dup = compute_conflict_fingerprint(conflict_with_dup_winner, map_dup)
    fp_clean = compute_conflict_fingerprint(conflict_clean, map_clean)
    assert fp_dup == fp_clean

    # Timeline fallback when layer_reg_map omits the mod entries
    assert compute_conflict_fingerprint(conflict_clean, {}) == fp_clean


def test_triage_store_crud_clone_delete_export_import_and_corrupt_quarantine(
    tmp_path: Path,
) -> None:
    playsets_root = tmp_path / "playsets"
    ps_store = PlaysetStore(playsets_root)
    ps_store.save_playset(
        Playset(
            slug="main",
            name="Main",
            source="manual",
            updated_at="2026-12-19T00:00:00Z",
            items=[PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True)],
        ),
        create_auto_snapshot=False,
    )
    assert ps_store.list_snapshots("main") == []

    store = PlaysetTriageStore(playsets_root)

    # Reject path-traversal slugs
    with pytest.raises(ValueError, match="Invalid playset slug"):
        store.get_triage("../escape")

    # Initial get_triage returns empty schema without creating .triage on disk
    empty = store.get_triage("main")
    assert empty["schema_version"] == 1
    assert empty["slug"] == "main"
    assert empty["accepted_conflicts"] == {}
    assert empty["ignored_findings"] == {}
    assert not (playsets_root / ".triage").exists()

    # accept_conflicts & unaccept_conflicts
    added, total = store.accept_conflicts(
        "main",
        {
            "fp_one_1234567890": {
                "conflict_id": "cid1",
                "tier": "object",
                "category": "common/buildings",
                "key": "b_lab",
                "winner_registry_id": "mod/a.mod",
            },
            "fp_two_1234567890": {
                "conflict_id": "cid2",
                "tier": "file",
                "category": "gfx/interface",
                "key": "gfx/interface/main.gui",
                "winner_registry_id": "mod/b.mod",
                "accepted_at": "2026-12-19T08:00:00Z",
            },
        },
    )
    assert set(added) == {"fp_one_1234567890", "fp_two_1234567890"}
    assert total == 2

    # Re-accepting existing + one new only reports the newly added fingerprint
    added2, total2 = store.accept_conflicts(
        "main",
        {
            "fp_one_1234567890": {"conflict_id": "cid1"},
            "fp_three_12345678": {"conflict_id": "cid3"},
        },
    )
    assert added2 == ["fp_three_12345678"]
    assert total2 == 3
    ac_map = store.accepted_conflicts_map("main")
    assert ac_map["fp_one_1234567890"]["accepted_at"].endswith("Z")
    assert ac_map["fp_two_1234567890"]["accepted_at"] == "2026-12-19T08:00:00Z"

    removed, rem_total = store.unaccept_conflicts("main", ["fp_two_1234567890", "nonexistent"])
    assert (removed, rem_total) == (1, 2)

    # Triage edits NEVER create PlaysetStore undo snapshots
    assert ps_store.list_snapshots("main") == []

    # ignore_findings & unignore_findings across baseline and script_impact
    changed_b, count_b = store.ignore_findings(
        "main",
        {
            "baseline:fid_b1": {
                "source": "baseline",
                "finding_id": "fid_b1",
                "evidence_hash": "ev_v1",
                "code": "missing_dependency",
            }
        },
        source="baseline",
    )
    assert (changed_b, count_b) == (1, 1)

    # Re-ignoring with identical evidence_hash reports changed_count == 0
    changed_same, count_b2 = store.ignore_findings(
        "main",
        {
            "baseline:fid_b1": {
                "source": "baseline",
                "finding_id": "fid_b1",
                "evidence_hash": "ev_v1",
                "code": "missing_dependency",
            }
        },
        source="baseline",
    )
    assert (changed_same, count_b2) == (0, 1)

    # Re-ignoring with updated evidence_hash reports changed_count == 1
    changed_upd, count_b3 = store.ignore_findings(
        "main",
        {
            "fid_b1": {
                "evidence_hash": "ev_v2",
                "code": "missing_dependency",
            }
        },
        source="baseline",
    )
    assert (changed_upd, count_b3) == (1, 1)

    changed_si, count_si = store.ignore_findings(
        "main",
        {
            "script_impact:fid_s1": {
                "source": "script_impact",
                "finding_id": "fid_s1",
                "evidence_hash": "ev_s1",
            }
        },
        source="script_impact",
    )
    assert (changed_si, count_si) == (1, 1)
    assert len(store.ignored_findings_map("main")) == 2
    assert set(store.ignored_findings_map("main", source="baseline")) == {"baseline:fid_b1"}
    assert set(store.ignored_findings_map("main", source="script_impact")) == {
        "script_impact:fid_s1"
    }
    assert store.ignored_findings_map("main", source="baseline")["baseline:fid_b1"][
        "ignored_at"
    ].endswith("Z")

    rem_ig, left_si = store.unignore_findings(
        "main", ["script_impact:fid_s1", "missing"], source="script_impact"
    )
    assert (rem_ig, left_si) == (1, 0)
    assert len(store.ignored_findings_map("main", source="baseline")) == 1

    # Conflicting source prefix in raw_key vs source arg or entry["source"] raises ValueError
    with pytest.raises(ValueError, match="Conflicting finding source"):
        store.ignore_findings(
            "main",
            {"baseline:fid_mismatch": {"evidence_hash": "ev_m1"}},
            source="script_impact",
        )
    with pytest.raises(ValueError, match="Conflicting finding source"):
        store.ignore_findings(
            "main",
            {"baseline:fid_mismatch": {"source": "script_impact", "evidence_hash": "ev_m1"}},
        )

    # copy_triage (existing src -> dst, and non-existent src cleans stale dst)
    store.copy_triage("main", "cloned")
    cloned = store.get_triage("cloned")
    assert cloned["slug"] == "cloned"
    assert set(cloned["accepted_conflicts"]) == {"fp_one_1234567890", "fp_three_12345678"}
    assert set(cloned["ignored_findings"]) == {"baseline:fid_b1"}

    store.copy_triage("no-sidecar", "cloned")
    assert not (playsets_root / ".triage" / "cloned.json").exists()

    # export_triage_dict & import_triage_dict (sanitizing invalid non-dict entries)
    exported = store.export_triage_dict("main")
    assert exported["schema_version"] == 1
    assert "slug" not in exported
    raw_import = {
        "schema_version": 1,
        "accepted_conflicts": {
            "fp_imp_1": {"conflict_id": "c1"},
            "bad_entry": "not-a-dict",
        },
        "ignored_findings": {
            "baseline:fid_imp": {"evidence_hash": "eh1"},
            "bad_ig": 123,
        },
    }
    store.import_triage_dict("imported", raw_import)
    imp_loaded = store.get_triage("imported")
    assert set(imp_loaded["accepted_conflicts"]) == {"fp_imp_1"}
    assert set(imp_loaded["ignored_findings"]) == {"baseline:fid_imp"}

    # delete_triage
    store.delete_triage("imported")
    assert not (playsets_root / ".triage" / "imported.json").exists()

    # Corrupt sidecar handling in read_only=True vs read_only=False
    corrupt_path = playsets_root / ".triage" / "broken.json"
    corrupt_payload = "{corrupt json: [not closed"
    corrupt_path.write_text(corrupt_payload, encoding="utf-8")

    ro_store = PlaysetTriageStore(playsets_root, read_only=True)
    ro_data = ro_store.get_triage("broken")
    assert ro_data["accepted_conflicts"] == {}
    assert ro_data["ignored_findings"] == {}
    assert len(ro_store.last_warnings) == 1
    # Disk untouched in read_only=True
    assert corrupt_path.is_file()
    assert corrupt_path.read_text(encoding="utf-8") == corrupt_payload
    assert list((playsets_root / ".triage").glob("broken.json.corrupt.*")) == []

    # Every mutating method raises PermissionError in read_only=True without touching disk
    with pytest.raises(PermissionError, match="PlaysetTriageStore is in read-only mode."):
        ro_store.accept_conflicts("broken", {"fp": {}})
    with pytest.raises(PermissionError, match="PlaysetTriageStore is in read-only mode."):
        ro_store.unaccept_conflicts("broken", ["fp"])
    with pytest.raises(PermissionError, match="PlaysetTriageStore is in read-only mode."):
        ro_store.ignore_findings("broken", {"baseline:f": {"evidence_hash": "h"}})
    with pytest.raises(PermissionError, match="PlaysetTriageStore is in read-only mode."):
        ro_store.unignore_findings("broken", ["baseline:f"])
    with pytest.raises(PermissionError, match="PlaysetTriageStore is in read-only mode."):
        ro_store.copy_triage("main", "broken")
    with pytest.raises(PermissionError, match="PlaysetTriageStore is in read-only mode."):
        ro_store.delete_triage("broken")
    with pytest.raises(PermissionError, match="PlaysetTriageStore is in read-only mode."):
        ro_store.import_triage_dict("broken", {})
    assert corrupt_path.is_file()

    # Writable store quarantines corrupt file to broken.json.corrupt.<timestamp>
    rw_store = PlaysetTriageStore(playsets_root, read_only=False)
    rw_data = rw_store.get_triage("broken")
    assert rw_data["accepted_conflicts"] == {}
    assert rw_data["ignored_findings"] == {}
    assert len(rw_store.last_warnings) == 1
    assert not corrupt_path.exists()
    quarantined = list((playsets_root / ".triage").glob("broken.json.corrupt.*"))
    assert len(quarantined) == 1
    assert quarantined[0].read_text(encoding="utf-8") == corrupt_payload

    # Also test structural corruption (JSON array or non-dict maps) gets quarantined
    corrupt_path.write_text(json.dumps({"accepted_conflicts": ["not-a-dict"]}), encoding="utf-8")
    rw_data2 = rw_store.get_triage("broken")
    assert rw_data2["accepted_conflicts"] == {}
    assert len(list((playsets_root / ".triage").glob("broken.json.corrupt.*"))) == 2


def test_vfs_digest_cache_avoids_rereading_colliding_assets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asset_rel = "gfx/models/ships/cruiser.mesh"
    payload = b"\x89MESH\x00\x01binary-asset-bytes" * 16

    vanilla = _write_dir_layer(tmp_path, "vanilla", 0, "vanilla", "Vanilla")
    mod_a = _write_dir_layer(
        tmp_path,
        "mod_a",
        1,
        "mod/a.mod",
        "Mod A",
        binary_files={asset_rel: payload},
    )

    zip_b_path = tmp_path / "mod_b.zip"
    with zipfile.ZipFile(zip_b_path, "w") as zf:
        zf.writestr(asset_rel, payload)
    manifest_b, warns = build_or_load_layer_manifest(
        tmp_path / ".cache", "mod_b_zip", None, zip_b_path, force_rebuild=True
    )
    assert warns == []
    mod_b = VfsLayerInput(
        layer_index=2,
        registry_id="mod/b.mod",
        mod_name="Mod B",
        root_path=None,
        archive_path=zip_b_path,
        replace_paths=(),
        manifest=manifest_b,
    )

    # Confirm binary assets have empty manifest sha256 so lazy hashing is exercised
    assert mod_a.manifest.files[asset_rel].sha256 == ""
    assert mod_b.manifest.files[asset_rel].sha256 == ""

    digest_cache: DigestCache = {}
    wi_first = resolve_world_index([vanilla, mod_a, mod_b], digest_cache=digest_cache)
    assert len(digest_cache) == 2
    assert len(wi_first.conflicts) == 1
    assert wi_first.conflicts[0].identical is True

    # Block raw disk and zip reads on the second pass: must hit digest_cache exclusively
    def _forbid_read_bytes(self: Path) -> bytes:
        raise AssertionError(f"Unexpected disk read for {self}")

    def _forbid_zip_read(self: zipfile.ZipFile, name: str, pwd: bytes | None = None) -> bytes:
        raise AssertionError(f"Unexpected zip read for {name}")

    monkeypatch.setattr(Path, "read_bytes", _forbid_read_bytes)
    monkeypatch.setattr(zipfile.ZipFile, "read", _forbid_zip_read)

    wi_second = resolve_world_index([vanilla, mod_a, mod_b], digest_cache=digest_cache)
    assert len(wi_second.conflicts) == 1
    assert wi_second.conflicts[0].identical is True

    plan = build_vfs_plan([vanilla, mod_a, mod_b], digest_cache=digest_cache)
    assert len(plan.file_conflicts) == 1
    assert plan.file_conflicts[0].identical is True
