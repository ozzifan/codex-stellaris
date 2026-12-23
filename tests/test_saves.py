from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

import pytest

from stellaris_codex.model.types import ModDescriptor, Playset, PlaysetItem
from stellaris_codex.playsets import saves as saves_mod
from stellaris_codex.playsets.saves import (
    CAMPAIGN_RECORDS_FILENAME,
    CAMPAIGN_RECORDS_SCHEMA_VERSION,
    CampaignRecord,
    CampaignRecordsData,
    CampaignRecordsSchemaError,
    CampaignRecordStore,
    LastAppliedRecord,
    SaveMeta,
    build_campaign_playset_slug_and_name,
    compute_diff_vs_current,
    is_continue_target_match,
    is_version_mismatch,
    normalize_mod_name_for_match,
    parse_save_meta,
    read_continue_game_title,
    read_save_meta,
    resolve_campaign_match,
    scan_recent_campaigns,
    validate_save_path,
    write_continue_game,
)


FIXTURE_462_META = Path(__file__).parent / "fixtures" / "stellaris_462_meta.txt"


def _write_sav(
    sav_path: Path,
    meta_text: str | bytes | None,
    *,
    mtime: float | None = None,
) -> Path:
    sav_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(sav_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if meta_text is not None:
            data = meta_text.encode("utf-8") if isinstance(meta_text, str) else meta_text
            zf.writestr("meta", data)
        zf.writestr("gamestate", "dummy = yes\n")
    if mtime is not None:
        os.utime(sav_path, (mtime, mtime))
    return sav_path


def _make_meta(
    campaign_dir: str = "empire_a",
    save_filename: str = "autosave_2201.01.01.sav",
    empire_name: str = "Empire A",
    in_game_date: str = "2201.01.01",
    game_version: str = "Corona Borealis v4.6.2",
    ironman: bool = False,
    mod_names: tuple[str, ...] = (),
    mtime_epoch: float = 1000.0,
) -> SaveMeta:
    return SaveMeta(
        campaign_dir=campaign_dir,
        save_filename=save_filename,
        save_stem=Path(save_filename).stem,
        empire_name=empire_name,
        in_game_date=in_game_date,
        game_version=game_version,
        ironman=ironman,
        mod_names=mod_names,
        mtime_epoch=mtime_epoch,
    )


def _make_desc(registry_id: str, name: str) -> ModDescriptor:
    return ModDescriptor(registry_id=registry_id, name=name)


def _make_playset(
    slug: str,
    name: str,
    enabled_ids: list[str],
    *,
    source: str = "custom",
    updated_at: str = "2026-12-01T00:00:00Z",
    disabled_ids: list[str] | None = None,
) -> Playset:
    items = [PlaysetItem(type="mod", registry_id=rid, enabled=True) for rid in enabled_ids]
    for rid in disabled_ids or []:
        items.append(PlaysetItem(type="mod", registry_id=rid, enabled=False))
    return Playset(slug=slug, name=name, source=source, updated_at=updated_at, items=items)


def test_parse_real_stellaris_462_meta_fixture():
    meta_text = FIXTURE_462_META.read_text(encoding="utf-8")
    meta = parse_save_meta(meta_text, "orbis_123", "autosave_2201.01.01.sav", 1700000000.0)
    assert meta is not None
    assert len(meta.mod_names) == 207
    assert meta.empire_name == "Orbis Customer Synergies"
    assert meta.in_game_date == "2201.01.01"
    assert meta.game_version == "Corona Borealis v4.6.2"
    assert meta.save_stem == "autosave_2201.01.01"


def test_parse_save_meta_without_mods_block_returns_empty_tuple():
    meta_text = (
        'name="Vanilla Empire"\n'
        'date="2200.01.01"\n'
        'version="v4.6.2"\n'
        'nested={ mods={ "Should Not Be Read" } }\n'
    )
    meta = parse_save_meta(meta_text, "vanilla_1", "start.sav", 100.0)
    assert meta is not None
    assert meta.empire_name == "Vanilla Empire"
    assert meta.mod_names == ()


def test_parse_save_meta_without_anchors_returns_none_and_scan_warns(tmp_path: Path):
    user_dir = tmp_path / "user"
    bad_sav = user_dir / "save games" / "camp_bad" / "bad.sav"
    _write_sav(bad_sav, 'name="No Anchor"\nmods={ "Mod A" }\n', mtime=200.0)

    assert parse_save_meta('name="No Anchor"\n', "camp_bad", "bad.sav", 200.0) is None
    metas, warnings = scan_recent_campaigns(user_dir)
    assert metas == []
    assert any("anchor" in w.lower() for w in warnings)


def test_read_save_meta_oversized_entry_skipped_with_warning(tmp_path: Path, monkeypatch):
    user_dir = tmp_path / "user"
    sav_path = user_dir / "save games" / "camp_big" / "big.sav"
    _write_sav(sav_path, 'version="v4.6.2"\ndate="2201.01.01"\nname="Big"\n', mtime=300.0)

    monkeypatch.setattr(saves_mod, "MAX_META_BYTES", 16)
    meta, warn = read_save_meta(sav_path, "camp_big", "big.sav")
    assert meta is None
    assert warn is not None and "exceed" in warn.lower()

    metas, warnings = scan_recent_campaigns(user_dir)
    assert metas == []
    assert any("exceed" in w.lower() for w in warnings)


def test_read_save_meta_corrupt_zip_skipped_with_warning(tmp_path: Path):
    user_dir = tmp_path / "user"
    sav_path = user_dir / "save games" / "camp_corrupt" / "corrupt.sav"
    sav_path.parent.mkdir(parents=True, exist_ok=True)
    sav_path.write_bytes(b"not a zip archive at all")

    meta, warn = read_save_meta(sav_path, "camp_corrupt", "corrupt.sav")
    assert meta is None
    assert warn is not None

    metas, warnings = scan_recent_campaigns(user_dir)
    assert metas == []
    assert len(warnings) == 1


def test_scan_newest_per_campaign_tie_break_and_limit_clamping(tmp_path: Path):
    user_dir = tmp_path / "user"
    # Same mtime -> tie-break by campaign_dir ascending
    _write_sav(
        user_dir / "save games" / "beta" / "old.sav",
        'name="Beta Old"\ndate="2200.01.01"\nversion="v4.6.2"\n',
        mtime=100.0,
    )
    _write_sav(
        user_dir / "save games" / "beta" / "new.sav",
        'name="Beta New"\ndate="2210.01.01"\nversion="v4.6.2"\n',
        mtime=500.0,
    )
    _write_sav(
        user_dir / "save games" / "alpha" / "latest.sav",
        'name="Alpha"\ndate="2210.01.01"\nversion="v4.6.2"\n',
        mtime=500.0,
    )
    _write_sav(
        user_dir / "save games" / "gamma" / "newest.sav",
        'name="Gamma"\ndate="2220.01.01"\nversion="v4.6.2"\n',
        mtime=900.0,
    )

    metas, warnings = scan_recent_campaigns(user_dir, limit=10)
    assert warnings == []
    assert [(m.campaign_dir, m.save_filename) for m in metas] == [
        ("gamma", "newest.sav"),
        ("alpha", "latest.sav"),
        ("beta", "new.sav"),
    ]

    # Limit clamped to >= 1
    clamped_low, _ = scan_recent_campaigns(user_dir, limit=0)
    assert len(clamped_low) == 1
    assert clamped_low[0].campaign_dir == "gamma"

    # Limit clamped to <= 25
    for idx in range(30):
        _write_sav(
            user_dir / "save games" / f"bulk_{idx:02d}" / "s.sav",
            f'name="Bulk {idx}"\ndate="2200.01.01"\nversion="v4.6.2"\n',
            mtime=10.0 + idx,
        )
    clamped_high, _ = scan_recent_campaigns(user_dir, limit=99)
    assert len(clamped_high) == 25


def test_validate_save_path_rejects_traversal_and_non_sav(tmp_path: Path):
    user_dir = tmp_path / "user"
    (user_dir / "save games" / "valid").mkdir(parents=True)

    valid = validate_save_path(user_dir, "valid", "save_1.sav")
    assert valid == user_dir / "save games" / "valid" / "save_1.sav"

    for bad_dir, bad_file in [
        ("../outside", "a.sav"),
        ("nested/dir", "a.sav"),
        ("nested\\dir", "a.sav"),
        ("", "a.sav"),
        ("valid", "../a.sav"),
        ("valid", "sub/a.sav"),
        ("valid", "a.txt"),
        ("valid", ""),
    ]:
        with pytest.raises(ValueError):
            validate_save_path(user_dir, bad_dir, bad_file)


def test_escaping_symlink_skipped_with_warning(tmp_path: Path):
    user_dir = tmp_path / "user"
    saves_root = user_dir / "save games"
    saves_root.mkdir(parents=True)
    outside = tmp_path / "outside_campaign"
    outside.mkdir()
    _write_sav(outside / "escape.sav", 'name="Escaped"\ndate="2200.01.01"\nversion="v4.6.2"\n')

    link_path = saves_root / "evil_link"
    try:
        link_path.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"OS denied symlink creation: {exc}")

    metas, warnings = scan_recent_campaigns(user_dir)
    assert metas == []
    assert any("escaping" in w.lower() for w in warnings)


def test_version_mismatch_and_continue_game_json(tmp_path: Path):
    assert is_version_mismatch("Corona Borealis v4.6.2", "4.6") is False
    assert is_version_mismatch("Corona Borealis v4.6.2", "4.5") is True
    assert is_version_mismatch("", "4.6") is False
    assert is_version_mismatch("Corona Borealis v4.6.2", None) is False

    user_dir = tmp_path / "user"
    user_dir.mkdir()
    assert read_continue_game_title(user_dir) is None

    meta = _make_meta(
        campaign_dir="orbis_1",
        save_filename="autosave_2205.03.01.sav",
        empire_name="Orbis Customer Synergies",
        in_game_date="2205.03.01",
    )
    write_continue_game(user_dir, meta)
    raw = json.loads((user_dir / "continue_game.json").read_text(encoding="utf-8"))
    assert raw == {
        "title": "save games/orbis_1/autosave_2205.03.01",
        "desc": "Orbis Customer Synergies",
        "date": "2205.03.01",
    }
    assert "\\" not in raw["title"]
    assert not raw["title"].endswith(".sav")
    assert read_continue_game_title(user_dir) == "save games/orbis_1/autosave_2205.03.01"


def test_is_continue_target_match_distinguishes_same_stem_across_campaigns():
    camp_a = _make_meta(campaign_dir="empire_alpha", save_filename="autosave_2201.01.01.sav")
    camp_b = _make_meta(campaign_dir="empire_beta", save_filename="autosave_2201.01.01.sav")

    title_a = "save games/empire_alpha/autosave_2201.01.01"
    assert is_continue_target_match(title_a, camp_a) is True
    assert is_continue_target_match(title_a, camp_b) is False
    # Backslashes and case differences normalize cleanly
    assert is_continue_target_match("Save Games\\Empire_Alpha\\AUTOSAVE_2201.01.01", camp_a) is True
    assert is_continue_target_match("autosave_2201.01.01", camp_a) is False
    assert is_continue_target_match(None, camp_a) is False


def test_authoritative_sav_drift_guard_bypasses_stale_record():
    descriptors = {
        "mod/a.mod": _make_desc("mod/a.mod", "Mod A"),
        "mod/b.mod": _make_desc("mod/b.mod", "Mod B"),
        "mod/c.mod": _make_desc("mod/c.mod", "Mod C"),
    }
    ps = _make_playset("main", "Main", ["mod/a.mod", "mod/b.mod"])
    records = CampaignRecordsData(
        campaigns={
            "camp1": CampaignRecord(
                playset_slug="main",
                campaign_playset_slug=None,
                applied_at=100.0,
                recorded_at=110.0,
                enabled_mod_ids=["mod/a.mod", "mod/b.mod"],
                mod_names={"mod/a.mod": "Mod A", "mod/b.mod": "Mod B"},
            )
        }
    )
    # Save was externally modified to contain Mod C instead of Mod B
    meta = _make_meta(campaign_dir="camp1", mod_names=("Mod A", "Mod C"))
    res = resolve_campaign_match(meta, records, [ps], ps, descriptors)
    assert res.match_kind == "sav_fallback"
    assert res.target_enabled_ids == ["mod/a.mod", "mod/c.mod"]


def test_renamed_mod_with_valid_record_matches_and_restores_by_registry_id():
    assert normalize_mod_name_for_match("UI Overhaul Dynamic (4.6.*)") == "ui overhaul dynamic"
    assert normalize_mod_name_for_match("Gigastructures [Updated 4.6]") == "gigastructures"

    descriptors = {
        "mod/ui.mod": _make_desc("mod/ui.mod", "UI Overhaul Dynamic (4.6)"),
        "mod/giga.mod": _make_desc("mod/giga.mod", "Gigastructures v4.6"),
    }
    ps = _make_playset("main", "Main", ["mod/ui.mod", "mod/giga.mod"])
    records = CampaignRecordsData(
        campaigns={
            "camp_renamed": CampaignRecord(
                playset_slug="main",
                campaign_playset_slug=None,
                applied_at=100.0,
                recorded_at=110.0,
                enabled_mod_ids=["mod/ui.mod", "mod/giga.mod"],
                mod_names={"mod/ui.mod": "UI Overhaul Dynamic (4.5)", "mod/giga.mod": "Gigastructures v4.5"},
            )
        }
    )
    # Exact match against recorded name
    meta_exact = _make_meta(
        campaign_dir="camp_renamed",
        mod_names=("UI Overhaul Dynamic (4.5)", "Gigastructures v4.5"),
    )
    res_exact = resolve_campaign_match(meta_exact, records, [ps], ps, descriptors)
    assert res_exact.match_kind == "recorded_playset"
    assert res_exact.target_enabled_ids == ["mod/ui.mod", "mod/giga.mod"]

    # Normalized near-miss match against recorded name
    meta_norm = _make_meta(
        campaign_dir="camp_renamed",
        mod_names=("UI Overhaul Dynamic (4.6.*)", "Gigastructures [Updated 4.6]"),
    )
    res_norm = resolve_campaign_match(meta_norm, records, [ps], ps, descriptors)
    assert res_norm.match_kind == "recorded_playset"
    assert res_norm.target_enabled_ids == ["mod/ui.mod", "mod/giga.mod"]


def test_sav_fallback_probably_renamed_and_ambiguous_normalized_matches():
    descriptors = {
        "mod/ui_new.mod": _make_desc("mod/ui_new.mod", "UI Overhaul Dynamic (4.6)"),
        "mod/dup_1.mod": _make_desc("mod/dup_1.mod", "Fancy Mod (4.5)"),
        "mod/dup_2.mod": _make_desc("mod/dup_2.mod", "Fancy Mod (4.6)"),
    }
    meta = _make_meta(
        campaign_dir="camp_fb",
        mod_names=("UI Overhaul Dynamic (4.5)", "Fancy Mod (4.4)", "Totally Missing"),
    )
    res = resolve_campaign_match(meta, CampaignRecordsData(), [], None, descriptors)
    assert res.match_kind == "sav_fallback"
    assert res.target_enabled_ids == ["mod/ui_new.mod"]
    assert len(res.probably_renamed) == 1
    assert res.probably_renamed[0].save_name == "UI Overhaul Dynamic (4.5)"
    assert res.probably_renamed[0].registry_id == "mod/ui_new.mod"
    assert res.ambiguous_mod_names == ["Fancy Mod (4.4)"]
    assert res.missing_mod_names == ["Totally Missing"]


def test_pruned_snapshot_recorded_order_restores_exact_ids():
    descriptors = {
        "mod/a.mod": _make_desc("mod/a.mod", "Mod A"),
        "mod/b.mod": _make_desc("mod/b.mod", "Mod B"),
        "mod/c.mod": _make_desc("mod/c.mod", "Mod C"),
    }
    # User later modified "main" playset to add Mod C and reorder
    modified_ps = _make_playset("main", "Main", ["mod/b.mod", "mod/a.mod", "mod/c.mod"])
    records = CampaignRecordsData(
        campaigns={
            "camp_pruned": CampaignRecord(
                playset_slug="main",
                campaign_playset_slug=None,
                applied_at=100.0,
                recorded_at=110.0,
                enabled_mod_ids=["mod/a.mod", "mod/b.mod"],
                mod_names={"mod/a.mod": "Mod A", "mod/b.mod": "Mod B"},
            )
        }
    )
    meta = _make_meta(campaign_dir="camp_pruned", mod_names=("Mod A", "Mod B"))
    res = resolve_campaign_match(meta, records, [modified_ps], modified_ps, descriptors)
    assert res.match_kind == "recorded_order"
    assert res.target_enabled_ids == ["mod/a.mod", "mod/b.mod"]
    assert res.source_playset_slug == "main"


def test_campaign_playset_collision_safety_and_non_ascii_names():
    user_ps = _make_playset("campaign", "Campaign", ["mod/a.mod"], source="custom")
    camp_ps = _make_playset(
        "campaign-empire-1",
        "帝国 (campaign)",
        ["mod/a.mod"],
        source="campaign",
    )
    used_slugs = {user_ps.slug, camp_ps.slug}

    def unique_slug(base: str) -> str:
        slug = base
        idx = 2
        while slug in used_slugs:
            slug = f"{base}-{idx}"
            idx += 1
        used_slugs.add(slug)
        return slug

    # Must NEVER reuse user playset even if passed as existing_binding
    slug_1, name_1 = build_campaign_playset_slug_and_name(
        "帝国_2",
        "帝国",
        [user_ps, camp_ps],
        unique_slug,
        existing_binding="campaign",
    )
    assert slug_1 != "campaign"
    assert slug_1 != camp_ps.slug
    assert name_1 != camp_ps.name
    assert "(campaign)" in name_1

    # Reuses existing binding when source == "campaign"
    slug_2, name_2 = build_campaign_playset_slug_and_name(
        "帝国_1",
        "帝国",
        [user_ps, camp_ps],
        unique_slug,
        existing_binding="campaign-empire-1",
    )
    assert slug_2 == "campaign-empire-1"
    assert name_2 == "帝国 (campaign)"


def test_diff_vs_current_excludes_missing_and_exact_match_skips_descriptorless():
    diff = compute_diff_vs_current(
        target_ids=["mod/a.mod", "mod/b.mod"],
        active_enabled_ids=["mod/a.mod", "mod/b.mod"],
        ordered=True,
        missing_count=2,
    )
    assert diff.added_count == 0
    assert diff.removed_count == 0
    assert diff.reordered is False
    assert diff.matches_current is False

    # Playset containing a descriptor-less enabled mod must be skipped by exact_playset_match
    descriptors = {"mod/a.mod": _make_desc("mod/a.mod", "Mod A")}
    ps_with_ghost = _make_playset("ghost", "Ghost", ["mod/a.mod", "mod/uninstalled.mod"])
    meta = _make_meta(campaign_dir="camp_exact", mod_names=("Mod A",))
    res = resolve_campaign_match(meta, CampaignRecordsData(), [ps_with_ghost], ps_with_ghost, descriptors)
    assert res.match_kind == "sav_fallback"
    assert res.target_enabled_ids == ["mod/a.mod"]


def test_in_memory_last_applied_match_and_prune_missing_campaigns():
    descriptors = {
        "mod/a.mod": _make_desc("mod/a.mod", "Mod A"),
        "mod/b.mod": _make_desc("mod/b.mod", "Mod B"),
    }
    ps = _make_playset("active", "Active", ["mod/a.mod", "mod/b.mod"])
    records = CampaignRecordsData(
        last_applied=LastAppliedRecord(
            playset_slug="active",
            applied_at=500.0,
            enabled_mod_ids=["mod/a.mod", "mod/b.mod"],
            mod_names={"mod/a.mod": "Mod A", "mod/b.mod": "Mod B"},
        ),
        campaigns={
            "deleted_dir": CampaignRecord(
                playset_slug="active",
                campaign_playset_slug=None,
                applied_at=100.0,
                recorded_at=100.0,
                enabled_mod_ids=["mod/a.mod"],
                mod_names={"mod/a.mod": "Mod A"},
            ),
            "kept_dir": CampaignRecord(
                playset_slug="active",
                campaign_playset_slug=None,
                applied_at=100.0,
                recorded_at=100.0,
                enabled_mod_ids=["mod/a.mod"],
                mod_names={"mod/a.mod": "Mod A"},
            ),
        },
    )
    meta = _make_meta(campaign_dir="new_camp", mod_names=("Mod A", "Mod B"), mtime_epoch=600.0)
    res = resolve_campaign_match(meta, records, [ps], ps, descriptors)
    assert res.match_kind == "recorded_playset"
    assert res.matched_playset_slug == "active"

    pruned = CampaignRecordStore.prune_missing_campaigns(records, {"kept_dir"})
    assert pruned == 1
    assert "deleted_dir" not in records.campaigns
    assert "kept_dir" in records.campaigns


def test_campaign_record_store_schema_guard_quarantine_validation_and_tmp_sweep(tmp_path: Path):
    data_root = tmp_path / "data"
    data_root.mkdir()
    store = CampaignRecordStore(data_root)

    # Newer schema refused on save
    store.records_path.write_text(
        json.dumps({"schema_version": CAMPAIGN_RECORDS_SCHEMA_VERSION + 5, "campaigns": {}}),
        encoding="utf-8",
    )
    loaded_newer = store.load()
    assert loaded_newer.has_newer_schema is True
    assert any("newer schema_version" in w for w in loaded_newer.warnings)
    with pytest.raises(CampaignRecordsSchemaError):
        store.save(loaded_newer)
    with pytest.raises(CampaignRecordsSchemaError):
        store.save(CampaignRecordsData())

    # Corrupt JSON quarantined on save + stale .tmp sweep
    store.records_path.write_text("{corrupt json", encoding="utf-8")
    stale_tmp = data_root / f".{CAMPAIGN_RECORDS_FILENAME}.old123.tmp"
    stale_tmp.write_text("stale", encoding="utf-8")
    corrupt_data = store.load()
    assert corrupt_data.corrupt_path == store.records_path
    assert any("corrupt" in w.lower() for w in corrupt_data.warnings)

    corrupt_data.last_applied = LastAppliedRecord(
        playset_slug="default",
        applied_at=123.0,
        enabled_mod_ids=["mod/a.mod"],
        mod_names={"mod/a.mod": "Mod A"},
    )
    store.save(corrupt_data)
    quarantined = list(data_root.glob(f"{CAMPAIGN_RECORDS_FILENAME}.corrupt-*"))
    assert len(quarantined) == 1
    assert not stale_tmp.exists()

    # Per-record validation skips malformed entries while keeping valid ones
    store.records_path.write_text(
        json.dumps(
            {
                "schema_version": CAMPAIGN_RECORDS_SCHEMA_VERSION,
                "last_applied": "bad-type",
                "campaigns": {
                    "bad_rec": {"playset_slug": 123},
                    "good_rec": {
                        "playset_slug": "main",
                        "campaign_playset_slug": None,
                        "applied_at": 10.0,
                        "recorded_at": 20.0,
                        "enabled_mod_ids": ["mod/a.mod"],
                        "mod_names": {"mod/a.mod": "Mod A"},
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    validated = store.load()
    assert validated.last_applied is None
    assert list(validated.campaigns.keys()) == ["good_rec"]
    assert len(validated.warnings) >= 2


def _records_with(*campaign_dirs: str) -> CampaignRecordsData:
    records = CampaignRecordsData()
    for name in campaign_dirs:
        records.campaigns[name] = CampaignRecord(
            playset_slug="p",
            campaign_playset_slug=None,
            applied_at=1.0,
            recorded_at=1.0,
            enabled_mod_ids=[],
            mod_names={},
        )
    return records


def _scan_and_apply(user_dir: Path, records: CampaignRecordsData) -> bool:
    candidates, existing_dirs, _ = saves_mod.collect_auto_link_candidates(user_dir, None)
    return saves_mod.apply_auto_link_candidates(records, candidates, existing_dirs)


def test_missing_save_folder_keeps_campaign_records(tmp_path: Path):
    records = _records_with("camp_1")
    assert _scan_and_apply(tmp_path, records) is False
    assert set(records.campaigns) == {"camp_1"}


def test_unreadable_save_folder_keeps_campaign_records(tmp_path: Path, monkeypatch):
    saves_root = tmp_path / "save games"
    saves_root.mkdir()
    real_iterdir = Path.iterdir

    def iterdir(self: Path):
        if self == saves_root:
            raise PermissionError("locked")
        return real_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", iterdir)
    records = _records_with("camp_1")
    assert _scan_and_apply(tmp_path, records) is False
    assert set(records.campaigns) == {"camp_1"}


def test_unreadable_campaign_folder_keeps_its_record(tmp_path: Path, monkeypatch):
    camp = tmp_path / "save games" / "camp_1"
    camp.mkdir(parents=True)
    real_resolve = Path.resolve

    def resolve(self: Path, *args, **kwargs):
        if self == camp:
            raise PermissionError("locked")
        return real_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    records = _records_with("camp_1", "deleted")
    assert _scan_and_apply(tmp_path, records) is True
    assert set(records.campaigns) == {"camp_1"}


def test_empty_save_folder_still_prunes_deleted_campaigns(tmp_path: Path):
    (tmp_path / "save games").mkdir()
    records = _records_with("camp_1")
    assert _scan_and_apply(tmp_path, records) is True
    assert records.campaigns == {}
