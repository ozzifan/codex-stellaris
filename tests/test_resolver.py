import zipfile
from pathlib import Path
from stellaris_codex.index.rules import lookup_folder_rule
from stellaris_codex.index.cache import LayerManifest, build_or_load_layer_manifest, is_non_mod_relpath
from stellaris_codex.index.vfs import build_vfs_plan
from stellaris_codex.model.types import FileEntry
from stellaris_codex.index.resolver import read_layer_lines, resolve_world_index, VfsLayerInput
from stellaris_codex.patch.materializer import choose_target_filename


def _make_layer(tmp_path: Path, name: str, idx: int, files: dict[str, str], replace_paths: list[str] | None = None) -> VfsLayerInput:
    root = tmp_path / name
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    manifest, warns = build_or_load_layer_manifest(tmp_path / ".cache", f"layer_{name}", root, None)
    assert warns == []
    return VfsLayerInput(
        layer_index=idx,
        registry_id=name,
        mod_name=name,
        root_path=root,
        archive_path=None,
        replace_paths=tuple(replace_paths or []),
        manifest=manifest,
    )


def test_rules_longest_prefix_and_version_aware_traits():
    _, spec_civics = lookup_folder_rule("common/governments/civics/00_civics.txt", "4.5")
    _, spec_auth = lookup_folder_rule("common/governments/authorities/00_auth.txt", "4.5")
    _, spec_traits_45 = lookup_folder_rule("common/traits/00_traits.txt", "4.5")
    _, spec_traits_46 = lookup_folder_rule("common/traits/00_traits.txt", "4.6")
    _, spec_loc_rep = lookup_folder_rule("localisation/replace/my_l_english.yml", "4.5")
    _, spec_loc_fr = lookup_folder_rule("localisation/french/my_l_french.yml", "4.5")
    _, spec_loc_de = lookup_folder_rule("localisation/german/my_l_german.yml", "4.5")
    _, spec_prescripted = lookup_folder_rule("prescripted_countries/00_prescripted.txt", "4.5")
    _, spec_unk = lookup_folder_rule("common/some_future_folder/foo.txt", "4.5")
    assert spec_civics.rule == "LIOS"
    assert spec_auth.rule == "LIOS"
    assert spec_traits_45.rule == "FIOS"
    assert spec_traits_46.rule == "LIOS"
    assert spec_loc_rep.rule == "LOCA_REPLACE"
    assert spec_loc_fr.rule == "FILE_ONLY"
    assert spec_loc_de.rule == "FILE_ONLY"
    assert spec_prescripted.rule == "LIOS"
    assert spec_unk.rule == "UNKNOWN_DEFAULT"


def test_probed_folder_rules():
    assert lookup_folder_rule("common/event_chains/00_chains.txt", "4.6")[1].rule == "LIOS"
    assert lookup_folder_rule("common/event_chains/00_chains.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/start_screen_messages/00_ssm.txt", "4.6")[1].rule == "DUPL"
    assert lookup_folder_rule("common/scripted_loc/00_loc.txt", "4.6")[1].rule == "FIOS"
    assert lookup_folder_rule("common/ship_behaviors/00_b.txt", "4.6")[1].rule == "FIOS"
    assert lookup_folder_rule("common/governments/authorities/00_auth.txt", "4.6")[1].rule == "LIOS"
    cat, _ = lookup_folder_rule("common/event_chains/sub/00_chains.txt", "4.6")
    assert cat == "common/event_chains"


def test_event_chains_lios_within_one_layer(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {"common/buildings/00_b.txt": "b_x = { }\n"})
    mod = _make_layer(tmp_path, "ModA", 1, {
        "common/event_chains/00_a.txt": "codex_chain = { }\n",
        "common/event_chains/zz_b.txt": "codex_chain = { }\n",
    })
    idx = resolve_world_index([vanilla, mod], compat_version="4.6")
    assert idx.winning_objects[("common/event_chains", "codex_chain")].relpath.endswith("zz_b.txt")


def test_event_chains_fios_named_patch_loses_to_vanilla(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/event_chains/zz_x.txt": "codex_chain2 = { a = 1 }\n",
    })
    mod = _make_layer(tmp_path, "ModA", 1, {
        "common/event_chains/!00_codex_x.txt": "codex_chain2 = { a = 2 }\n",
    })
    idx = resolve_world_index([vanilla, mod], compat_version="4.6")
    c = next(c for c in idx.conflicts if c.tier == "object" and c.key == "codex_chain2")
    assert c.rule == "LIOS"
    assert c.winner_layer == 0
    assert c.scope == "vanilla_wins"


def test_authorities_last_file_wins(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/governments/authorities/00_authorities.txt": "auth_x = { election_type = none }\n",
    })
    mod = _make_layer(tmp_path, "ModA", 1, {
        "common/governments/authorities/zz_mod.txt": "auth_x = { election_type = democratic }\n",
    })
    idx = resolve_world_index([vanilla, mod], compat_version="4.6")
    c = next(c for c in idx.conflicts if c.tier == "object" and c.key == "auth_x")
    assert c.winner_layer == 1
    assert c.scope == "vanilla_override"


def test_authorities_patch_filename_sorts_last():
    category, spec = lookup_folder_rule("common/governments/authorities/zz_mod.txt", "4.6")
    existing = ["00_authorities.txt", "zz_mod.txt"]
    name = choose_target_filename(spec.rule, category, "demo", existing, "common/governments/authorities/zz_mod.txt")
    assert name == "~zz_codex_demo.txt"
    assert max([*existing, name], key=str.encode) == name


def test_start_screen_messages_are_dupl(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {"common/buildings/00_b.txt": "b_x = { }\n"})
    mod_a = _make_layer(tmp_path, "ModA", 1, {
        "common/start_screen_messages/00_a.txt": 'part = { localization = "X" }\n',
    })
    mod_b = _make_layer(tmp_path, "ModB", 2, {
        "common/start_screen_messages/00_b.txt": 'part = { localization = "X" }\n',
    })
    idx = resolve_world_index([vanilla, mod_a, mod_b], compat_version="4.6")
    ssm = [c for c in idx.conflicts if c.category == "common/start_screen_messages"]
    assert ssm
    for c in ssm:
        assert c.rule == "DUPL"


def test_shadowed_file_excluded_from_tier2_and_vanilla_wins_scope(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/buildings/00_b.txt": "b_lab = { cost = 100 }\n",
        "common/component_templates/00_comp.txt": "weapon_component_template = { key = comp_laser power = -5 }\n",
    })
    mod_a = _make_layer(tmp_path, "ModA", 1, {
        "common/buildings/00_b.txt": "b_lab = { cost = 200 }\n",
        "common/component_templates/zz_comp.txt": "weapon_component_template = { key = comp_laser power = -10 }\n",
    })
    mod_b = _make_layer(tmp_path, "ModB", 2, {
        "common/buildings/00_b.txt": "b_lab = { cost = 300 }\n",
    })
    idx = resolve_world_index([vanilla, mod_a, mod_b], compat_version="4.5")

    # Tier 1 file conflict on common/buildings/00_b.txt: ModB (layer 2) wins; ModA is shadowed_by_file so no Tier 2 object conflict is emitted for b_lab
    obj_ids = {c.key for c in idx.conflicts if c.tier == "object"}
    assert "b_lab" not in obj_ids
    file_c = next(c for c in idx.conflicts if c.tier == "file" and c.key == "common/buildings/00_b.txt")
    assert file_c.winner_layer == 2
    assert file_c.rule == "LOAD_ORDER"

    # FIOS on common/component_templates: Vanilla 00_comp.txt beats ModA zz_comp.txt -> scope == vanilla_wins
    comp_c = next(c for c in idx.conflicts if c.tier == "object" and c.key == "comp_laser")
    assert comp_c.rule == "FIOS"
    assert comp_c.winner_layer == 0
    assert comp_c.scope == "vanilla_wins"


def test_file_scoped_at_vars_do_not_conflict_across_buildings(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/buildings/00_a.txt": "@cost = 10\nb_1 = { cost = @cost }\n",
        "common/scripted_variables/00_v.txt": "@global = 1\n",
    })
    mod_a = _make_layer(tmp_path, "ModA", 1, {
        "common/buildings/zz_b.txt": "@cost = 20\nb_2 = { cost = @cost }\n",
        "common/scripted_variables/zz_v.txt": "@global = 2\n",
    })
    idx = resolve_world_index([vanilla, mod_a], compat_version="4.5")
    keys = {c.key for c in idx.conflicts if c.tier == "object"}
    assert "@cost" not in keys
    assert "@global" in keys


def test_non_recursive_replace_path_and_zip_archive(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/buildings/00_b.txt": "b_old = {}\n",
        "common/buildings/sub/00_sub.txt": "b_sub = {}\n",
    })
    zip_path = tmp_path / "mod_zip.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("common/buildings/99_new.txt", "b_new = {}\n")
    manifest, _ = build_or_load_layer_manifest(tmp_path / ".cache", "layer_Zip", None, zip_path)
    mod_zip = VfsLayerInput(1, "mod/zip.mod", "ZipMod", None, zip_path, ("common/buildings",), manifest)

    idx = resolve_world_index([vanilla, mod_zip], compat_version="4.5")
    # 00_b.txt suppressed by replace_path; sub/00_sub.txt untouched
    rp = [c for c in idx.conflicts if c.rule == "REPLACE_PATH"]
    assert len(rp) == 1 and rp[0].key == "common/buildings/00_b.txt"
    assert "common/buildings/sub/00_sub.txt" in idx.active_files


def _replace_path_records(layers: list[VfsLayerInput]):
    idx = resolve_world_index(layers, compat_version="4.5")
    return idx, {c.key: c for c in idx.conflicts if c.rule == "REPLACE_PATH"}


def test_replace_path_removes_files_of_earlier_mods_only(tmp_path: Path):
    # Seen in game on 4.6.2 with the events folder: the earlier mod's file is gone, the later mod's file loads.
    idx, records = _replace_path_records([
        _make_layer(tmp_path, "Vanilla", 0, {"events/00_vanilla.txt": "namespace = van\n"}),
        _make_layer(tmp_path, "Earlier", 1, {"events/earlier.txt": "namespace = early\n"}),
        _make_layer(tmp_path, "Declarer", 2, {"events/declarer.txt": "namespace = decl\n"}, ["events"]),
        _make_layer(tmp_path, "Later", 3, {"events/later.txt": "namespace = late\n"}),
    ])

    assert set(idx.active_files) == {"events/declarer.txt", "events/later.txt"}
    assert set(records) == {"events/00_vanilla.txt", "events/earlier.txt"}
    earlier = records["events/earlier.txt"]
    assert (earlier.scope, earlier.winner_layer, earlier.losing_layers) == ("mod_conflict", 2, (1,))
    assert [(e.layer_index, e.status) for e in earlier.timeline] == [
        (1, "suppressed_by_replace_path"),
        (2, "winner"),
    ]
    vanilla = records["events/00_vanilla.txt"]
    assert (vanilla.scope, vanilla.winner_layer, vanilla.losing_layers) == ("vanilla_override", 2, (0,))


def test_file_provided_again_after_replace_path_wins(tmp_path: Path):
    idx, records = _replace_path_records([
        _make_layer(tmp_path, "Earlier", 1, {"events/shared.txt": "namespace = early\n"}),
        _make_layer(tmp_path, "Declarer", 2, {"events/declarer.txt": "namespace = decl\n"}, ["events"]),
        _make_layer(tmp_path, "Later", 3, {"events/shared.txt": "namespace = late\n"}),
        _make_layer(tmp_path, "Last", 4, {"events/shared.txt": "namespace = last\n"}),
    ])

    assert idx.active_files["events/shared.txt"][0] == 4
    assert [c.rule for c in idx.conflicts if c.tier == "file"] == ["REPLACE_PATH"]
    record = records["events/shared.txt"]
    assert (record.scope, record.winner_layer, record.losing_layers) == ("mod_conflict", 4, (1, 3))
    assert "#2 (Declarer)" in record.resolution_reason
    assert [(e.layer_index, e.status) for e in record.timeline] == [
        (1, "suppressed_by_replace_path"),
        (3, "shadowed_by_file"),
        (4, "winner"),
    ]


def test_two_mods_replacing_the_same_folder(tmp_path: Path):
    # Pins what Codex does; two declarers of one folder have not been tried in game.
    idx, records = _replace_path_records([
        _make_layer(tmp_path, "Vanilla", 0, {"events/00_vanilla.txt": "namespace = van\n"}),
        _make_layer(tmp_path, "First", 1, {"events/first.txt": "namespace = first\n"}, ["events"]),
        _make_layer(tmp_path, "Second", 2, {"events/second.txt": "namespace = second\n"}, ["events"]),
    ])

    assert set(idx.active_files) == {"events/second.txt"}
    assert {k: (r.scope, r.winner_layer, r.losing_layers) for k, r in records.items()} == {
        "events/00_vanilla.txt": ("vanilla_override", 2, (0,)),
        "events/first.txt": ("mod_conflict", 2, (1,)),
    }


def test_cross_language_localisation_does_not_collide_and_replace_wins(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "localisation/english/00_aaa_l_english.yml": 'l_english:\n KEY_SHARED:0 "English"\n KEY_ONLY_LANG:0 "Hello"\n',
        "localisation/french/00_aaa_l_french.yml": 'l_french:\n KEY_ONLY_LANG:0 "Bonjour"\n',
        "localisation/german/00_aaa_l_german.yml": 'l_german:\n KEY_ONLY_LANG:0 "Hallo"\n',
        "localisation/replace/french/rep_l_french.yml": 'l_french:\n KEY_ONLY_LANG:0 "Salut"\n',
    })
    mod_a = _make_layer(tmp_path, "ModA", 1, {
        "localisation/replace/zz_rep_l_english.yml": 'l_english:\n KEY_SHARED:0 "Modded"\n',
    })
    idx = resolve_world_index([vanilla, mod_a], compat_version="4.5")

    obj_conflicts = [c for c in idx.conflicts if c.tier == "object"]
    keys = {c.key for c in obj_conflicts}
    assert "KEY_ONLY_LANG" not in keys
    assert "KEY_SHARED" in keys

    c = next(c for c in obj_conflicts if c.key == "KEY_SHARED")
    assert c.rule == "LOCA_REPLACE"
    assert c.category == "localisation/english"
    assert c.winner_layer == 1
    assert c.losing_layers == (0,)
    assert c.scope == "vanilla_override"


def test_merge_dupl_identical_and_read_layer_lines(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/on_actions/00_on.txt": "on_monthly_pulse = {\n    events = { a.1 }\n}\n",
        "common/name_lists/HUM1.txt": "HUM1 = {\n    ship_names = { generic = { \"Alpha\" } }\n}\n",
        "common/buildings/00_same.txt": "b_same = {\n    cost = 100\n}\n",
    })
    mod_a = _make_layer(tmp_path, "ModA", 1, {
        "common/on_actions/99_on.txt": "on_monthly_pulse = {\n    events = { b.1 }\n}\n",
        "common/name_lists/mod_HUM1.txt": "HUM1 = {\n    ship_names = { generic = { \"Beta\" } }\n}\n",
        "common/buildings/99_same.txt": "b_same = { cost = 100 } # identical AST\n",
    })

    zip_path = tmp_path / "mod_zip.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("common/buildings/01_zip.txt", "line1\nline2\nline3\n")
    zip_manifest, _ = build_or_load_layer_manifest(tmp_path / ".cache", "layer_ZipRead", None, zip_path)
    mod_zip = VfsLayerInput(2, "mod/zipread.mod", "ZipRead", None, zip_path, (), zip_manifest)

    idx = resolve_world_index([vanilla, mod_a], compat_version="4.5")
    by_key = {c.key: c for c in idx.conflicts if c.tier == "object"}

    assert by_key["on_monthly_pulse"].rule == "MERGE"
    assert by_key["on_monthly_pulse"].scope == "additive_merge"
    assert by_key["on_monthly_pulse"].identical is False

    assert by_key["HUM1"].rule == "DUPL"
    assert by_key["HUM1"].scope == "duplicate_ok"

    assert by_key["b_same"].identical is True

    # Loose folder read_layer_lines (Path.write_text uses OS newlines on Windows)
    assert read_layer_lines(vanilla, "common/buildings/00_same.txt", 2, 2).replace("\r\n", "\n") == "    cost = 100\n"
    assert read_layer_lines(vanilla, "common/buildings/00_same.txt", None, None).replace("\r\n", "\n") == "b_same = {\n    cost = 100\n}\n"

    # Zip archive read_layer_lines
    assert read_layer_lines(mod_zip, "common/buildings/01_zip.txt", 2, 3) == "line2\nline3\n"
    assert read_layer_lines(mod_zip, "common/buildings/01_zip.txt", None, None) == "line1\nline2\nline3\n"


def test_wiki_454_rules_alignment():
    # Newly added Stellaris 4.5.4 common/* folders
    assert lookup_folder_rule("common/agreement_term_values/00_a.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/scripted_actions/00_a.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/council_agendas/00_a.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/agreement_presets/00_a.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/diplomacy_economy/00_a.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/portrait_categories/00_a.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/portrait_sets/00_a.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/frontend_backgrounds/00_a.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/missions/00_a.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/situation_log/categories/00_a.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/specimens/00_a.txt", "4.5")[1].rule == "LIOS"

    # 10 Wiki mismatch fixes
    assert lookup_folder_rule("common/ambient_objects/00_a.txt", "4.5")[1].rule == "FIOS"
    assert lookup_folder_rule("common/colors/00_c.txt", "4.5")[1].rule == "FILE_ONLY"
    assert lookup_folder_rule("common/graphical_culture/00_g.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/inline_scripts/00_a.txt", "4.5")[1].rule == "DUPL"
    assert lookup_folder_rule("common/observation_station_missions/00_o.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/opinion_modifiers/00_o.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/planet_classes/00_p.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/random_names/00_r.txt", "4.5")[1].rule == "FIOS"
    assert lookup_folder_rule("common/random_names/base/00_r.txt", "4.5")[1].rule == "MERGE"
    assert lookup_folder_rule("common/section_templates/00_s.txt", "4.5")[1].rule == "FIOS"
    assert lookup_folder_rule("common/species_names/00_s.txt", "4.5")[1].rule == "DUPL"


def test_winning_objects_exclusions_and_tech_subfolders(tmp_path: Path):
    cat_tier, spec_tier = lookup_folder_rule("common/technology/tier/00_tiers.txt", "4.5")
    cat_cat, spec_cat = lookup_folder_rule("common/technology/category/00_cats.txt", "4.5")
    assert cat_tier == "common/technology/tier"
    assert spec_tier.rule == "LIOS"
    assert cat_cat == "common/technology/category"
    assert spec_cat.rule == "LIOS"

    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "localisation/english/00_loc_l_english.yml": "l_english:\n tech_lasers:0 \"Lasers\"\n",
        "common/buildings/00_b.txt": "inline_script = { script = building_base }\nb_test = { cost = 100 }\n",
        "common/technology/00_tech.txt": "tech_lasers = { tier = 1 }\n",
        "common/technology/tier/00_tiers.txt": "tier_1 = { }\n",
        "common/technology/category/00_cats.txt": "materials = { }\n",
    })
    mod_a = _make_layer(tmp_path, "ModA", 1, {
        "common/buildings/zz_b.txt": "b_test = { cost = 250 }\n",
    })

    idx = resolve_world_index([vanilla, mod_a], compat_version="4.5")

    assert not any(cat.startswith("localisation") for cat, _ in idx.winning_objects)
    assert not any(obj_id == "inline_script" for _, obj_id in idx.winning_objects)

    tech = idx.winning_objects[("common/technology", "tech_lasers")]
    assert tech.winner_layer == 0
    assert tech.winner_mod == "Vanilla"
    assert tech.conflict_id is None
    assert tech.layer_count == 1
    assert tech.relpath == "common/technology/00_tech.txt"

    bldg = idx.winning_objects[("common/buildings", "b_test")]
    assert bldg.winner_layer == 1
    assert bldg.winner_mod == "ModA"
    assert bldg.conflict_id is not None
    assert bldg.layer_count == 2

    assert ("common/technology/tier", "tier_1") in idx.winning_objects
    assert ("common/technology/category", "materials") in idx.winning_objects
    assert ("common/technology", "tier_1") not in idx.winning_objects
    assert ("common/technology", "materials") not in idx.winning_objects

    idx_no_collect = resolve_world_index([vanilla, mod_a], compat_version="4.5", collect_winning_objects=False)
    assert idx_no_collect.winning_objects == {}


def test_non_mod_files_excluded_from_vfs_and_conflicts(tmp_path: Path):
    for relpath in (
        "thumbnail.png",
        "readme.md",
        "changelog.txt",
        ".gitattributes",
        ".idea/misc.xml",
        ".github/ci.yml",
        "__macosx/foo.txt",
        "gfx/thumbs.db",
    ):
        assert is_non_mod_relpath(relpath) is True

    assert is_non_mod_relpath("common/traits/00_traits.txt") is False
    assert is_non_mod_relpath("gfx/interface/icon.dds") is False

    # Even if non-mod files already exist in a warm LayerManifest, build_vfs_plan excludes them
    def _warm_layer(name: str, idx: int, marker: str) -> VfsLayerInput:
        files = {
            rel: FileEntry(relpath=rel, display_path=rel, size=10, mtime_ns=1, sha256=f"{rel}_{marker}", objects=())
            for rel in (
                "thumbnail.png",
                "readme.md",
                "changelog.txt",
                ".gitattributes",
                ".idea/misc.xml",
                ".github/ci.yml",
                "__macosx/foo.txt",
                "gfx/thumbs.db",
                "gfx/interface/icon.dds",
            )
        }
        return VfsLayerInput(
            layer_index=idx,
            registry_id=name,
            mod_name=name,
            root_path=tmp_path / name,
            archive_path=None,
            replace_paths=(),
            manifest=LayerManifest(layer_key=f"layer_{name}", source_kind="dir", files=files),
        )

    plan = build_vfs_plan([_warm_layer("ModA", 1, "a"), _warm_layer("ModB", 2, "b")])
    assert set(plan.active_files.keys()) == {"gfx/interface/icon.dds"}
    assert [c.key for c in plan.file_conflicts] == ["gfx/interface/icon.dds"]


def test_lazy_binary_hashing_dirty_manifest_and_newline_alignment(tmp_path: Path):
    cache_dir = tmp_path / ".cache"
    mod_a = tmp_path / "ModA"
    mod_b = tmp_path / "ModB"
    (mod_a / "gfx").mkdir(parents=True)
    (mod_b / "gfx").mkdir(parents=True)
    (mod_a / "gfx" / "same.dds").write_bytes(b"DDS_SAME")
    (mod_b / "gfx" / "same.dds").write_bytes(b"DDS_SAME")
    (mod_a / "gfx" / "diff.dds").write_bytes(b"DDS_ONE")
    (mod_b / "gfx" / "diff.dds").write_bytes(b"DDS_TWO")

    manifest_a, _ = build_or_load_layer_manifest(cache_dir, "layer_a", mod_a, None)
    manifest_b, _ = build_or_load_layer_manifest(cache_dir, "layer_b", mod_b, None)
    assert manifest_a.files["gfx/same.dds"].sha256 == ""
    assert manifest_a.files["gfx/diff.dds"].sha256 == ""

    cache_files = list(cache_dir.glob("*.json"))
    assert len(cache_files) == 2
    mtimes_before = {p: p.stat().st_mtime_ns for p in cache_files}

    # Warm re-load with no file changes must NOT rewrite manifest files
    build_or_load_layer_manifest(cache_dir, "layer_a", mod_a, None)
    build_or_load_layer_manifest(cache_dir, "layer_b", mod_b, None)
    assert {p: p.stat().st_mtime_ns for p in cache_files} == mtimes_before

    plan = build_vfs_plan(
        [
            VfsLayerInput(1, "mod_a", "ModA", mod_a, None, (), manifest_a),
            VfsLayerInput(2, "mod_b", "ModB", mod_b, None, (), manifest_b),
        ]
    )
    by_key = {c.key: c for c in plan.file_conflicts}
    assert by_key["gfx/same.dds"].identical is True
    assert by_key["gfx/diff.dds"].identical is False

    # Lone CR or U+2028 inside comments must not shift read_layer_lines vs clausewitz.py
    (mod_a / "common" / "traits").mkdir(parents=True)
    trait_path = mod_a / "common" / "traits" / "00_traits.txt"
    trait_path.write_bytes(b"# comment with lone \r and \xe2\x80\xa8 sep\ntrait_test = {\n    cost = 1\n}\n")
    manifest_cr, _ = build_or_load_layer_manifest(cache_dir, "layer_cr", mod_a, None, force_rebuild=True)
    obj = manifest_cr.files["common/traits/00_traits.txt"].objects[0]
    layer_cr = VfsLayerInput(1, "mod_a", "ModA", mod_a, None, (), manifest_cr)
    extracted = read_layer_lines(layer_cr, "common/traits/00_traits.txt", obj.start_line, obj.end_line)
    assert extracted.startswith("trait_test = {")
    assert extracted.strip().endswith("}")



def test_traits_use_the_newest_rule_when_the_game_version_is_unknown():
    for version in (None, "", "unknown"):
        _, spec = lookup_folder_rule("common/traits/00_traits.txt", version)
        assert spec.rule == "LIOS"
        assert "unknown" in spec.notes.lower()


def test_non_object_manifest_file_is_rebuilt(tmp_path: Path):
    layer = _make_layer(tmp_path, "M", 0, {"common/buildings/a.txt": "b = { cost = 1 }\n"})
    (cache_file,) = (tmp_path / ".cache").glob("*.json")
    good = cache_file.read_text(encoding="utf-8")
    for bad in ("[]", '"text"', good[: good.index('"files"')] + '"files":[]}'):
        cache_file.write_text(bad, encoding="utf-8")
        manifest, warns = build_or_load_layer_manifest(
            tmp_path / ".cache", "layer_M", layer.root_path, None
        )
        assert warns == []
        assert manifest.files.keys() == layer.manifest.files.keys()


def test_english_localisation_root_and_custom_subfolders(tmp_path: Path):
    from stellaris_codex.catalog.loca import build_loca_store
    from stellaris_codex.index.rules import english_localisation_rule

    for relpath in (
        "localisation/mod_l_english.yml",
        "localisation/universal/mod_l_english.yml",
        "localisation/phantom reality/mod_l_english.yml",
        "localisation/english/oxr_mdlc_l_english_common_keys.yml",
        "localisation/english/ko_firstfounders_l_english copy.yml",
        "localisation/universal/mod_l_english_common.yml",
    ):
        category, spec = lookup_folder_rule(relpath)
        assert category == "localisation/english"
        assert spec.rule == "LOCA_ORDINARY"
        assert english_localisation_rule(relpath) == "LOCA_ORDINARY"

    rep_cat, rep_spec = lookup_folder_rule("localisation/replace/mod_l_english_common.yml")
    assert rep_cat == "localisation/replace"
    assert rep_spec.rule == "LOCA_REPLACE"
    assert english_localisation_rule("localisation/replace/mod_l_english_common.yml") == "LOCA_REPLACE"

    for non_english in (
        "localisation/universal/mod_l_french.yml",
        "localisation/english/oops_l_spanish.yml",
        "localisation/replace/oops_l_german.yml",
    ):
        assert english_localisation_rule(non_english) is None

    layers = [
        _make_layer(
            tmp_path,
            "ModA",
            0,
            {
                "localisation/00_root_l_english.yml": 'l_english:\n shared_key:0 "FromRoot"\n root_only:0 "Root"\n',
                "localisation/english/mod_l_english_common.yml": 'l_english:\n common_only:0 "Common"\n',
                "localisation/universal/mod_l_french.yml": 'l_french:\n fr_only:0 "Non"\n',
            },
        ),
        _make_layer(
            tmp_path,
            "ModB",
            1,
            {
                "localisation/universal/zz_custom_l_english.yml": 'l_english:\n shared_key:0 "FromCustom"\n custom_only:0 "Custom"\n',
            },
        ),
    ]
    index = resolve_world_index(layers)
    loca = build_loca_store(index)
    assert loca.raw_map["root_only"] == "Root"
    assert loca.raw_map["common_only"] == "Common"
    assert loca.raw_map["custom_only"] == "Custom"
    assert "fr_only" not in loca.raw_map
    # LOCA_ORDINARY picks smallest UTF-8 byte sequence filename ("00_root_l_english.yml" < "zz_custom_l_english.yml")
    assert loca.raw_map["shared_key"] == "FromRoot"
    assert any(c.key == "shared_key" and c.rule == "LOCA_ORDINARY" for c in index.conflicts)


def test_interface_resource_groups_indexed_as_lios(tmp_path: Path):
    category, spec = lookup_folder_rule("interface/resource_groups/topbar_other_resource_groups.txt")
    assert category == "interface/resource_groups"
    assert spec.rule == "LIOS"

    layers = [
        _make_layer(
            tmp_path,
            "Vanilla",
            0,
            {
                "interface/resource_groups/00_topbar_other_resource_groups.txt": "tb_others_group = {\n\tphenomenon = energy\n}\n",
            },
        ),
        _make_layer(
            tmp_path,
            "ModA",
            1,
            {
                "interface/resource_groups/zz_topbar_other_resource_groups.txt": "tb_others_group = {\n\tphenomenon = alloys\n}\n",
            },
        ),
    ]
    index = resolve_world_index(layers)
    conflicts = [c for c in index.conflicts if c.key == "tb_others_group"]
    assert len(conflicts) == 1
    assert conflicts[0].category == "interface/resource_groups"
    assert conflicts[0].rule == "LIOS"
    assert conflicts[0].winner_layer == 1


def test_solar_system_initializers_rule_and_helpers():
    from stellaris_codex.index.rules import (
        FIRST_WINS_RULES,
        TRUNCATION_FOLDERS,
        is_truncation_folder,
    )

    cat, spec = lookup_folder_rule("common/solar_system_initializers/00_test.txt", "4.6")
    assert cat == "common/solar_system_initializers"
    assert spec.rule == "FIOS_TRUNCATE"
    assert FIRST_WINS_RULES == frozenset({"FIOS", "FIOS_TRUNCATE"})
    assert "common/solar_system_initializers" in TRUNCATION_FOLDERS
    assert is_truncation_folder("common/solar_system_initializers") is True
    assert is_truncation_folder("common\\SOLAR_SYSTEM_INITIALIZERS\\sub\\00_a.txt") is True
    assert is_truncation_folder("common/solar_system_initializers_extra/00_a.txt") is False
    assert is_truncation_folder("common/buildings") is False


def test_fios_truncate_basic_drop_shared_and_object_count(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/solar_system_initializers/00_a.txt": "sys_1 = { a = 1 }\n",
        "common/solar_system_initializers/02_c.txt": "sys_3 = { c = 1 }\n",
    })
    mod = _make_layer(tmp_path, "ModA", 1, {
        "common/solar_system_initializers/01_b.txt": (
            "sys_1 = { a = 2 }\n"
            "sys_2 = { b = 2 }\n"
            "sys_3 = { c = 1 }\n"
        ),
    })

    idx = resolve_world_index([vanilla, mod], compat_version="4.6")

    # object_count still counts all parsed objects including dropped tail objects
    assert idx.object_count == 5

    # sys_2 was dropped and never loaded anywhere
    assert ("common/solar_system_initializers", "sys_2") not in idx.winning_objects
    assert not any(c.key == "sys_2" for c in idx.conflicts)

    # sys_3 loads uncontested from 02_c.txt, with 01_b.txt attached as truncated
    sys3_win = idx.winning_objects[("common/solar_system_initializers", "sys_3")]
    assert sys3_win.relpath == "common/solar_system_initializers/02_c.txt"
    assert sys3_win.winner_layer == 0
    assert sys3_win.layer_count == 2
    assert sys3_win.conflict_id is not None

    sys3_c = next(c for c in idx.conflicts if c.key == "sys_3")
    assert sys3_c.rule == "FIOS_TRUNCATE"
    assert sys3_c.scope == "duplicate_ok"
    assert sys3_c.losing_layers == ()
    assert sys3_c.identical is True
    assert [(e.layer_index, e.status) for e in sys3_c.timeline] == [
        (0, "winner"),
        (1, "truncated"),
    ]

    # TruncatedFileRecord records dropped_keys and lost_keys
    assert len(idx.truncated_files) == 1
    rec = idx.truncated_files[0]
    assert rec.truncated_relpath == "common/solar_system_initializers/01_b.txt"
    assert rec.earlier_relpath == "common/solar_system_initializers/00_a.txt"
    assert rec.trigger_key == "sys_1"
    assert rec.dropped_keys == ("sys_2", "sys_3")
    assert rec.lost_keys == ("sys_2",)

    # Trigger conflict mentions truncation in resolution_reason
    sys1_c = next(c for c in idx.conflicts if c.key == "sys_1")
    assert sys1_c.rule == "FIOS_TRUNCATE"
    assert sys1_c.scope == "vanilla_wins"
    assert sys1_c.winner_layer == 0
    assert sys1_c.losing_layers == (1,)
    assert "; truncates 1 later file(s) (2 tail system(s) dropped)" in sys1_c.resolution_reason


def test_fios_truncate_restoration_file_clears_lost_keys(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/solar_system_initializers/00_a.txt": "sys_1 = { a = 1 }\n",
    })
    mod = _make_layer(tmp_path, "ModA", 1, {
        "common/solar_system_initializers/01_b.txt": "sys_1 = { a = 2 }\nsys_2 = { b = 2 }\n",
    })
    restore = _make_layer(tmp_path, "Restore", 2, {
        "common/solar_system_initializers/~zz_restore.txt": "sys_2 = { b = 2 }\n",
    })

    idx = resolve_world_index([vanilla, mod, restore], compat_version="4.6")
    sys2_win = idx.winning_objects[("common/solar_system_initializers", "sys_2")]
    assert sys2_win.relpath == "common/solar_system_initializers/~zz_restore.txt"
    assert sys2_win.winner_layer == 2
    assert len(idx.truncated_files) == 1
    assert idx.truncated_files[0].dropped_keys == ("sys_2",)
    assert idx.truncated_files[0].lost_keys == ()


def test_fios_truncate_identical_copies_still_truncate(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/solar_system_initializers/00_a.txt": "sys_1 = { a = 1 }\n",
    })
    mod = _make_layer(tmp_path, "ModA", 1, {
        "common/solar_system_initializers/01_b.txt": "sys_1 = { a = 1 }\nsys_2 = { b = 2 }\n",
    })

    idx = resolve_world_index([vanilla, mod], compat_version="4.6")
    assert ("common/solar_system_initializers", "sys_2") not in idx.winning_objects
    assert len(idx.truncated_files) == 1
    assert idx.truncated_files[0].lost_keys == ("sys_2",)


def test_fios_truncate_dropped_tail_does_not_propagate(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/solar_system_initializers/00_a.txt": "sys_1 = { a = 1 }\n",
    })
    mod_a = _make_layer(tmp_path, "ModA", 1, {
        "common/solar_system_initializers/01_b.txt": "sys_1 = { a = 2 }\nsys_3 = { c = 1 }\n",
    })
    mod_b = _make_layer(tmp_path, "ModB", 2, {
        "common/solar_system_initializers/02_c.txt": "sys_3 = { c = 2 }\nsys_4 = { d = 1 }\n",
    })

    idx = resolve_world_index([vanilla, mod_a, mod_b], compat_version="4.6")
    # 01_b.txt's dropped sys_3 must NOT truncate 02_c.txt's sys_4
    assert ("common/solar_system_initializers", "sys_4") in idx.winning_objects
    assert len(idx.truncated_files) == 1
    assert idx.truncated_files[0].truncated_relpath == "common/solar_system_initializers/01_b.txt"


def test_fios_truncate_intra_file_duplicate_does_not_truncate(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/solar_system_initializers/00_a.txt": (
            "sys_1 = { a = 1 }\n"
            "sys_1 = { a = 2 }\n"
            "sys_2 = { b = 1 }\n"
        ),
    })

    idx = resolve_world_index([vanilla], compat_version="4.6")
    assert idx.truncated_files == []
    assert ("common/solar_system_initializers", "sys_2") in idx.winning_objects


def test_fios_truncate_sorts_first_wins_not_unknown_default(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/solar_system_initializers/00_a.txt": "sys_1 = { a = 1 }\n",
    })
    mod = _make_layer(tmp_path, "ModA", 1, {
        "common/solar_system_initializers/zz_b.txt": "sys_1 = { a = 2 }\nsys_2 = { b = 2 }\n",
    })

    idx = resolve_world_index([vanilla, mod], compat_version="4.6")
    sys1_c = next(c for c in idx.conflicts if c.key == "sys_1")
    assert sys1_c.rule == "FIOS_TRUNCATE"
    assert sys1_c.winner_layer == 0
    assert sys1_c.scope == "vanilla_wins"
    assert ("common/solar_system_initializers", "sys_2") not in idx.winning_objects


def test_fios_truncate_mod_before_vanilla_truncates_vanilla(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/solar_system_initializers/10_vanilla.txt": (
            "sys_1 = { a = 1 }\n"
            "sys_v = { v = 1 }\n"
        ),
    })
    mod = _make_layer(tmp_path, "ModA", 1, {
        "common/solar_system_initializers/00_mod.txt": "sys_1 = { a = 2 }\n",
    })

    idx = resolve_world_index([vanilla, mod], compat_version="4.6")
    assert ("common/solar_system_initializers", "sys_v") not in idx.winning_objects
    assert len(idx.truncated_files) == 1
    rec = idx.truncated_files[0]
    assert rec.truncated_layer == 0
    assert rec.earlier_layer == 1
    assert rec.lost_keys == ("sys_v",)


def test_fios_truncate_restoration_file_with_trigger_key_is_truncated(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/solar_system_initializers/00_a.txt": "sys_1 = { a = 1 }\n",
    })
    mod = _make_layer(tmp_path, "ModA", 1, {
        "common/solar_system_initializers/01_b.txt": "sys_1 = { a = 2 }\nsys_2 = { b = 1 }\n",
    })
    bad_restore = _make_layer(tmp_path, "Restore", 2, {
        "common/solar_system_initializers/~zz_restore.txt": "sys_1 = { a = 3 }\nsys_2 = { b = 1 }\n",
    })

    idx = resolve_world_index([vanilla, mod, bad_restore], compat_version="4.6")
    assert ("common/solar_system_initializers", "sys_2") not in idx.winning_objects
    assert [r.truncated_relpath for r in idx.truncated_files] == [
        "common/solar_system_initializers/01_b.txt",
        "common/solar_system_initializers/~zz_restore.txt",
    ]
    assert all(r.lost_keys == ("sys_2",) for r in idx.truncated_files)


def test_fios_truncate_trigger_at_end_has_empty_dropped_keys(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/solar_system_initializers/00_a.txt": "sys_1 = { a = 1 }\n",
    })
    mod = _make_layer(tmp_path, "ModA", 1, {
        "common/solar_system_initializers/01_b.txt": "sys_only = { b = 1 }\nsys_1 = { a = 2 }\n",
    })

    idx = resolve_world_index([vanilla, mod], compat_version="4.6")
    assert ("common/solar_system_initializers", "sys_only") in idx.winning_objects
    assert len(idx.truncated_files) == 1
    assert idx.truncated_files[0].dropped_keys == ()
    assert idx.truncated_files[0].lost_keys == ()


def test_fios_truncate_key_dropped_by_two_files_no_conflict(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/solar_system_initializers/00_a.txt": "sys_1 = { a = 1 }\n",
    })
    mod_a = _make_layer(tmp_path, "ModA", 1, {
        "common/solar_system_initializers/01_b.txt": "sys_1 = { a = 2 }\nsys_lost = { x = 1 }\n",
    })
    mod_b = _make_layer(tmp_path, "ModB", 2, {
        "common/solar_system_initializers/02_c.txt": "sys_1 = { a = 3 }\nsys_lost = { x = 2 }\n",
    })

    idx = resolve_world_index([vanilla, mod_a, mod_b], compat_version="4.6")
    assert ("common/solar_system_initializers", "sys_lost") not in idx.winning_objects
    assert not any(c.key == "sys_lost" for c in idx.conflicts)


def test_fios_truncate_differing_dropped_copy_noted_in_reason(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/solar_system_initializers/00_a.txt": "sys_1 = { a = 1 }\n",
        "common/solar_system_initializers/02_c.txt": "sys_3 = { c = 1 }\n",
    })
    mod = _make_layer(tmp_path, "ModA", 1, {
        "common/solar_system_initializers/01_b.txt": "sys_1 = { a = 2 }\nsys_3 = { c = 999 }\n",
    })

    idx = resolve_world_index([vanilla, mod], compat_version="4.6")
    sys3_c = next(c for c in idx.conflicts if c.key == "sys_3")
    assert sys3_c.scope == "duplicate_ok"
    assert sys3_c.identical is False
    assert "Dropped copy differs and was not loaded." in sys3_c.resolution_reason


def test_fios_truncate_inline_script_omitted_and_guarded(tmp_path: Path):
    from stellaris_codex.model.types import ObjectDef

    # Real parser omits top-level inline_script blocks
    layer = _make_layer(tmp_path, "ModA", 1, {
        "common/solar_system_initializers/00_a.txt": (
            "inline_script = { script = foo }\n"
            "sys_1 = { a = 1 }\n"
        ),
        "common/solar_system_initializers/01_b.txt": (
            "inline_script = { script = foo }\n"
            "sys_2 = { b = 1 }\n"
        ),
    })
    assert all(
        obj.object_id != "inline_script"
        for fe in layer.manifest.files.values()
        for obj in fe.objects
    )

    # Synthetic FileEntry containing inline_script still must not trigger truncation
    def _synthetic_layer(name: str, idx: int, rel: str, obj_id: str) -> VfsLayerInput:
        fe = FileEntry(
            relpath=rel.lower(),
            display_path=rel,
            size=10,
            mtime_ns=1,
            sha256=name,
            objects=(
                ObjectDef("inline_script", "inline_script", 1, 1, "h_inline"),
                ObjectDef(obj_id, "solar_system_initializer", 2, 2, f"h_{obj_id}"),
            ),
        )
        return VfsLayerInput(
            layer_index=idx,
            registry_id=name,
            mod_name=name,
            root_path=tmp_path / name,
            archive_path=None,
            replace_paths=(),
            manifest=LayerManifest(layer_key=name, source_kind="dir", files={rel.lower(): fe}),
        )

    idx = resolve_world_index([
        _synthetic_layer("A", 0, "common/solar_system_initializers/00_a.txt", "sys_1"),
        _synthetic_layer("B", 1, "common/solar_system_initializers/01_b.txt", "sys_2"),
    ], compat_version="4.6")
    assert idx.truncated_files == []
    assert ("common/solar_system_initializers", "sys_1") in idx.winning_objects
    assert ("common/solar_system_initializers", "sys_2") in idx.winning_objects


def test_fios_truncate_multiple_loaded_entries_with_truncated(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/solar_system_initializers/00_a.txt": "sys_1 = { a = 1 }\n",
        "common/solar_system_initializers/02_c.txt": "sys_3 = { c = 1 }\n",
    })
    mod_a = _make_layer(tmp_path, "ModA", 1, {
        "common/solar_system_initializers/01_b.txt": "sys_1 = { a = 2 }\nsys_3 = { c = 999 }\n",
    })
    mod_b = _make_layer(tmp_path, "ModB", 2, {
        "common/solar_system_initializers/03_d.txt": "sys_3 = { c = 1 }\n",
    })

    idx = resolve_world_index([vanilla, mod_a, mod_b], compat_version="4.6")
    sys3_c = next(c for c in idx.conflicts if c.key == "sys_3")
    # Loaded entries are Vanilla (0) and ModB (2), both identical ({ c = 1 })
    assert sys3_c.rule == "FIOS_TRUNCATE"
    assert sys3_c.scope == "vanilla_wins"
    assert sys3_c.winner_layer == 0
    assert sys3_c.losing_layers == (2,)
    assert sys3_c.identical is True
    assert [(e.layer_index, e.status) for e in sys3_c.timeline] == [
        (0, "winner"),
        (1, "truncated"),
        (2, "overridden"),
    ]
    sys3_win = idx.winning_objects[("common/solar_system_initializers", "sys_3")]
    assert sys3_win.layer_count == 3
