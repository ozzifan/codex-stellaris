import zipfile
from pathlib import Path
from stellaris_codex.index.rules import lookup_folder_rule
from stellaris_codex.index.cache import build_or_load_layer_manifest
from stellaris_codex.index.resolver import resolve_world_index, VfsLayerInput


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
    _, spec_unk = lookup_folder_rule("common/some_future_folder/foo.txt", "4.5")
    assert spec_civics.rule == "LIOS"
    assert spec_auth.rule == "FIOS"
    assert spec_traits_45.rule == "FIOS"
    assert spec_traits_46.rule == "LIOS"
    assert spec_loc_rep.rule == "LOCA_REPLACE"
    assert spec_unk.rule == "UNKNOWN_DEFAULT"


def test_shadowed_file_excluded_from_tier2_and_vanilla_wins_scope(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/buildings/00_b.txt": "b_lab = { cost = 100 }\n",
        "common/component_templates/00_comp.txt": "comp_laser = { power = -5 }\n",
    })
    mod_a = _make_layer(tmp_path, "ModA", 1, {
        "common/buildings/00_b.txt": "b_lab = { cost = 200 }\n",
        "common/component_templates/zz_comp.txt": "comp_laser = { power = -10 }\n",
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
