from __future__ import annotations

import zipfile
from pathlib import Path


from stellaris_codex.index.cache import build_or_load_layer_manifest
from stellaris_codex.index.resolver import VfsLayerInput, resolve_world_index
from stellaris_codex.validate.script_impact import analyze_script_impact


def _make_layer(
    tmp_path: Path,
    name: str,
    idx: int,
    files: dict[str, str],
    replace_paths: list[str] | None = None,
) -> VfsLayerInput:
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    manifest, warns = build_or_load_layer_manifest(
        tmp_path / ".cache", f"layer_{name}", root, None
    )
    assert warns == []
    return VfsLayerInput(
        layer_index=idx,
        registry_id=f"mod/{name.lower()}.mod" if idx > 0 else "vanilla",
        mod_name=name,
        root_path=root,
        archive_path=None,
        replace_paths=tuple(replace_paths or []),
        manifest=manifest,
    )


def test_missing_reference_inline_script_bfs_and_tech_checks(tmp_path: Path):
    vanilla = _make_layer(
        tmp_path,
        "Vanilla",
        0,
        {
            "common/technology/00_vanilla_tech.txt": "tech_ok = { cost = 100 }\n",
        },
    )
    mod_a = _make_layer(
        tmp_path,
        "ModA",
        1,
        {
            "common/inline_scripts/existing_sub.txt": "inline_script = { script = foo/baz }\n",
            "common/buildings/00_mod_a.txt": (
                "b_test = {\n"
                "    inline_script = foo/bar\n"
                "    inline_script = existing_sub\n"
                "    inline_script = $DYNAMIC_SCRIPT$\n"
                "    inline_script = @var_script\n"
                "    prerequisites = { OR = { tech_missing } tech_ok }\n"
                "    potential = {\n"
                "        has_technology = tech_missing_2\n"
                "        has_technology = $PARAM_TECH$\n"
                "        has_technology = yes\n"
                "    }\n"
                "    effect = {\n"
                "        give_technology = { tech = tech_missing_3 }\n"
                "    }\n"
                "}\n"
            ),
            # Unreachable orphan inline script should NOT be scanned by BFS
            "common/inline_scripts/orphan_unused.txt": (
                "inline_script = { script = orphan/never_reached }\n"
            ),
        },
    )

    wi = resolve_world_index([vanilla, mod_a], compat_version="4.5")
    report = analyze_script_impact(wi, playset_slug="test-ps")

    assert report.scanned is True
    assert report.playset_slug == "test-ps"

    missing = [f for f in report.findings if f.kind == "missing_reference"]
    symbols = {f.symbol for f in missing}

    assert "foo/bar" in symbols
    assert "foo/baz" in symbols
    assert "tech_missing" in symbols
    assert "tech_missing_2" in symbols
    assert "tech_missing_3" in symbols

    # Skipped items
    assert "orphan/never_reached" not in symbols
    assert "tech_ok" not in symbols
    assert "OR" not in symbols
    assert "yes" not in symbols
    assert "$DYNAMIC_SCRIPT$" not in symbols
    assert "$PARAM_TECH$" not in symbols
    assert "@var_script" not in symbols

    for f in missing:
        assert f.severity == "error"
        assert f.tier == "script"
        assert f.rule == "MISSING_REF"
        assert f.affected_layer == 1
        assert f.call_site_count >= 1
        assert len(f.sample_call_sites) >= 1


def test_broken_reference_tier1_shadowed_and_dedups_missing_tech(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {})
    mod_a = _make_layer(
        tmp_path,
        "ModA",
        1,
        {
            "common/technology/shared_tech.txt": "my_tech = { cost = 500 }\n",
            "common/scripted_effects/shared_fx.txt": "my_effect = { add_resource = { minerals = 10 } }\n",
            "common/buildings/00_surviving.txt": (
                "b_uses_both = {\n"
                "    prerequisites = { my_tech }\n"
                "    potential = { has_technology = my_tech }\n"
                "    effect = { my_effect = yes }\n"
                "}\n"
            ),
        },
    )
    mod_b = _make_layer(
        tmp_path,
        "ModB",
        2,
        {
            # ModB replaces both files without defining my_tech or my_effect
            "common/technology/shared_tech.txt": "other_tech = { cost = 100 }\n",
            "common/scripted_effects/shared_fx.txt": "other_effect = { add_resource = { energy = 5 } }\n",
        },
    )

    wi = resolve_world_index([vanilla, mod_a, mod_b], compat_version="4.5")
    report = analyze_script_impact(wi)

    broken = [f for f in report.findings if f.kind == "broken_reference"]
    broken_syms = {(f.category, f.symbol) for f in broken}
    assert ("common/technology", "my_tech") in broken_syms
    assert ("common/scripted_effects", "my_effect") in broken_syms

    for f in broken:
        assert f.severity == "error"
        assert f.tier == "file"
        assert f.affected_layer == 1
        assert f.winning_layer == 2
        assert f.call_site_count >= 1

    # Duplicate missing_reference for ModA's my_tech must be suppressed
    missing_tech = [
        f for f in report.findings
        if f.kind == "missing_reference" and f.symbol == "my_tech"
    ]
    assert missing_tech == []


def test_dropped_producer_tier1_and_tier2_and_no_self_conflict(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {})
    mod_a = _make_layer(
        tmp_path,
        "ModA",
        1,
        {
            # Tier 1 file replacement: ModA's file sets flag_a and var_a
            "common/scripted_effects/00_shared_t1.txt": (
                "fx_t1 = {\n"
                "    set_country_flag = flag_t1\n"
                "    set_variable = { which = var_t1 value = 1 }\n"
                "}\n"
            ),
            # Tier 2 object override: ModA's 00_obj.txt defines fx_t2 with flag + var + event
            "common/scripted_effects/00_obj.txt": (
                "fx_t2 = {\n"
                "    set_country_flag = flag_t2\n"
                "    change_variable = { which = var_t2 value = 2 }\n"
                "    country_event = { id = mod_a.1 }\n"
                "}\n"
            ),
            # Self-override within ModA only (same layer wins) must NEVER be reported
            "common/scripted_effects/00_self_a.txt": (
                "fx_self_only = {\n"
                "    set_country_flag = flag_self_ignored\n"
                "}\n"
            ),
            "common/scripted_effects/01_self_b.txt": (
                "fx_self_only = {\n"
                "    add_resource = { minerals = 1 }\n"
                "}\n"
            ),
            # Surviving ModA script consuming the flags, vars, and event
            "common/decisions/00_mod_a_dec.txt": (
                "dec_check = {\n"
                "    potential = {\n"
                "        has_country_flag = flag_t1\n"
                "        has_country_flag = { flag = flag_t2 }\n"
                "        has_country_flag = flag_self_ignored\n"
                "        is_variable_set = var_t1\n"
                "        check_variable = { which = var_t2 value >= 1 }\n"
                "    }\n"
                "    effect = {\n"
                "        country_event = { id = mod_a.1 }\n"
                "    }\n"
                "}\n"
            ),
            "events/mod_a_events.txt": (
                "namespace = mod_a\n"
                "country_event = { id = mod_a.1 hide_window = yes }\n"
            ),
        },
    )
    mod_b = _make_layer(
        tmp_path,
        "ModB",
        2,
        {
            # ModB replaces 00_shared_t1.txt (Tier 1) and defines fx_t1 without flag_t1 / var_t1
            "common/scripted_effects/00_shared_t1.txt": "fx_t1 = { add_resource = { energy = 1 } }\n",
            # ModB overrides fx_t2 in zz_obj.txt (Tier 2 LIOS) without flag_t2 / var_t2 / mod_a.1
            "common/scripted_effects/zz_obj.txt": "fx_t2 = { add_resource = { alloys = 1 } }\n",
        },
    )

    wi = resolve_world_index([vanilla, mod_a, mod_b], compat_version="4.5")
    report = analyze_script_impact(wi)

    dropped = [f for f in report.findings if f.kind == "dropped_producer"]
    dropped_syms = {f.symbol for f in dropped}

    assert "flag_t1" in dropped_syms
    assert "var_t1" in dropped_syms
    assert "flag_t2" in dropped_syms
    assert "var_t2" in dropped_syms
    assert "mod_a.1" in dropped_syms
    assert "flag_self_ignored" not in dropped_syms

    for f in dropped:
        assert f.severity == "warning"
        assert f.affected_layer != f.winning_layer
        assert f.affected_layer == 1
        assert f.winning_layer == 2
        assert "not set directly in the winning block" in f.detail


def test_dropped_producer_multi_file_deterministic_strongest_loser(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {})
    mod_a = _make_layer(
        tmp_path,
        "ModA",
        1,
        {
            # Weaker loser in LIOS (00_weak.txt)
            "common/scripted_effects/00_weak.txt": (
                "fx_multi = {\n"
                "    set_country_flag = flag_from_weak\n"
                "}\n"
            ),
            # Strongest loser in LIOS (50_strong.txt)
            "common/scripted_effects/50_strong.txt": (
                "fx_multi = {\n"
                "    set_country_flag = flag_from_strong\n"
                "}\n"
            ),
            "common/decisions/00_consume.txt": (
                "dec_consume = {\n"
                "    potential = {\n"
                "        has_country_flag = flag_from_weak\n"
                "        has_country_flag = flag_from_strong\n"
                "    }\n"
                "}\n"
            ),
        },
    )
    mod_b = _make_layer(
        tmp_path,
        "ModB",
        2,
        {
            "common/scripted_effects/99_winner.txt": "fx_multi = { add_resource = { unity = 1 } }\n",
        },
    )

    wi = resolve_world_index([vanilla, mod_a, mod_b], compat_version="4.5")
    report = analyze_script_impact(wi)

    dropped_syms = {f.symbol for f in report.findings if f.kind == "dropped_producer"}
    assert "flag_from_strong" in dropped_syms
    assert "flag_from_weak" not in dropped_syms


def test_overridden_dependency_groups_vanilla_filter_inline_exclusion_zip_and_cap(tmp_path: Path):
    vanilla = _make_layer(
        tmp_path,
        "Vanilla",
        0,
        {
            # Vanilla-originated building should be skipped for overridden_dependency
            "common/buildings/00_vanilla_b.txt": "b_vanilla = { cost = 100 }\n",
        },
    )

    # Create 505 mod-only buildings in ModA so findings exceed the 500-finding cap
    mod_a_files: dict[str, str] = {
        "common/buildings/01_mod_a_vanilla.txt": "b_vanilla = { cost = 200 }\n",
        "common/inline_scripts/shared_inline.txt": "cost = 10\n",
    }
    mod_a_blds = []
    mod_a_refs = []
    for i in range(505):
        bid = f"b_mod_a_{i:03d}"
        mod_a_blds.append(f"{bid} = {{ cost = {10 + i} }}")
        mod_a_refs.append(f"has_building = {bid}")
    mod_a_files["common/buildings/00_mod_a_many.txt"] = "\n".join(mod_a_blds) + "\n"
    mod_a_files["common/decisions/00_mod_a_refs.txt"] = (
        "dec_refs = {\n"
        "    potential = {\n"
        "        has_building = b_vanilla\n"
        + "\n".join(f"        {r}" for r in mod_a_refs)
        + "\n    }\n}\n"
    )
    mod_a = _make_layer(tmp_path, "ModA", 1, mod_a_files)

    # ModB as a .zip archive overriding all 505 ModA buildings + b_vanilla + inline_script
    zip_path = tmp_path / "mod_b.zip"
    mod_b_blds = ["b_vanilla = { cost = 300 }"]
    for i in range(505):
        mod_b_blds.append(f"b_mod_a_{i:03d} = {{ cost = {999 + i} }}")
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("common/buildings/zz_mod_b_override.txt", "\n".join(mod_b_blds) + "\n")
        zf.writestr("common/inline_scripts/shared_inline.txt", "cost = 99\n")

    manifest_b, warns = build_or_load_layer_manifest(tmp_path / ".cache", "layer_ModB", None, zip_path)
    assert warns == []
    mod_b = VfsLayerInput(
        layer_index=2,
        registry_id="mod/modb.mod",
        mod_name="ModB",
        root_path=None,
        archive_path=zip_path,
        replace_paths=(),
        manifest=manifest_b,
    )

    wi = resolve_world_index([vanilla, mod_a, mod_b], compat_version="4.5")
    report = analyze_script_impact(wi)

    assert report.truncated is True
    assert report.total_findings == 505
    assert len(report.findings) == 500
    assert report.summary["total"] == 505
    assert report.summary["infos"] == 505
    assert report.summary["overridden_dependency"] == 505

    # Vanilla-originated building & inline_scripts must not appear
    all_syms = {f.symbol for f in report.findings}
    assert "b_vanilla" not in all_syms
    assert "shared_inline" not in all_syms

    # Pre-cap override_groups must reflect all 505 findings
    assert len(report.override_groups) == 1
    grp = report.override_groups[0]
    assert grp.affected_mod == "ModA"
    assert grp.winning_mod == "ModB"
    assert grp.finding_count == 505
    assert len(grp.symbols) == 20


def test_dropped_producer_reads_inline_scripts_of_the_winner(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {})
    mod_a = _make_layer(
        tmp_path,
        "ModA",
        1,
        {
            "common/scripted_effects/00_obj.txt": (
                "fx = { set_country_flag = flag_kept set_country_flag = flag_in_code set_country_flag = flag_lost }\n"
            ),
            "common/decisions/00_dec.txt": (
                "dec = { potential = { has_country_flag = flag_kept has_country_flag = flag_in_code has_country_flag = flag_lost } }\n"
            ),
        },
    )
    mod_b = _make_layer(
        tmp_path,
        "ModB",
        2,
        {
            "common/scripted_effects/zz_obj.txt": (
                "fx = {\n"
                "    inline_script = { script = my/outer NAME = kept }\n"
                "    inline_script = {\n"
                "        script = my/toggled\n"
                "        code = \"if = { inline_script = { script = my/inner FLAG = flag_in_code } }\"\n"
                "    }\n"
                "}\n"
            ),
            "common/inline_scripts/my/outer.txt": (
                "inline_script = { script = my/inner FLAG = flag_$NAME$ }\n"
            ),
            "common/inline_scripts/my/inner.txt": "set_country_flag = $FLAG$\n",
            "common/inline_scripts/my/toggled.txt": (
                "inline_script = { script = my/case_@[ 1 * 1 ] code = \"$code$\" }\n"
            ),
        },
    )

    report = analyze_script_impact(resolve_world_index([vanilla, mod_a, mod_b], compat_version="4.5"))

    dropped = [f.symbol for f in report.findings if f.kind == "dropped_producer"]
    assert dropped == ["flag_lost"]


def test_missing_inline_script_marked_as_placeholder_is_not_reported(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {})
    mod_a = _make_layer(
        tmp_path,
        "ModA",
        1,
        {
            "common/scripted_effects/00_obj.txt": (
                "fx = {\n"
                "    # Placeholder script for compatibility with other mods\n"
                "    inline_script = overwrites/optional\n"
                "    # Script for Compatibility with other mods\n"
                "    inline_script = \"overwrites/also_optional\"\n"
                "    # Placeholder script for compatibility with other mods\n"
                "    inline_script = overwrites/also_called_elsewhere\n"
                "    # Adds the jobs\n"
                "    inline_script = jobs/gone\n"
                "}\n"
                "fx_2 = {\n"
                "    inline_script = overwrites/also_called_elsewhere\n"
                "}\n"
            ),
        },
    )

    report = analyze_script_impact(resolve_world_index([vanilla, mod_a], compat_version="4.5"))

    missing = {f.symbol: f.call_site_count for f in report.findings if f.kind == "missing_reference"}
    assert missing == {"jobs/gone": 1, "overwrites/also_called_elsewhere": 1}


def test_script_impact_skips_truncated_tail_lines(tmp_path: Path):
    from stellaris_codex.index.resolver import resolve_world_index
    from stellaris_codex.validate.script_impact import analyze_script_impact

    vanilla = _make_layer(tmp_path, "Vanilla", 0, {})
    mod_a = _make_layer(
        tmp_path,
        "Mod A",
        1,
        {
            "common/solar_system_initializers/00_a.txt": (
                "sys_trig = { class = rl_standard_stars }\n"
            ),
            "common/scripted_triggers/00_t.txt": (
                "dead_tail_trigger = { always = yes }\n"
            ),
        },
    )
    mod_b = _make_layer(
        tmp_path,
        "Mod B",
        2,
        {
            "common/solar_system_initializers/01_b.txt": (
                "sys_trig = {\n"
                "\tclass = sc_black_hole\n"
                "}\n"
                "sys_dead = {\n"
                "\tinit_effect = {\n"
                "\t\tset_global_flag = dead_tail_flag\n"
                "\t\thas_global_flag = never_set_dead_tail_flag\n"
                "\t}\n"
                "}\n"
            ),
        },
    )
    wi = resolve_world_index([vanilla, mod_a, mod_b], compat_version="4.5")
    report = analyze_script_impact(wi)
    dead_symbols = {f.symbol for f in report.findings}
    assert "never_set_dead_tail_flag" not in dead_symbols
    assert "dead_tail_flag" not in dead_symbols


def test_script_impact_excludes_truncated_status_from_overridden_dependency(tmp_path: Path):
    from stellaris_codex.index.resolver import resolve_world_index
    from stellaris_codex.validate.script_impact import analyze_script_impact

    vanilla = _make_layer(tmp_path, "Vanilla", 0, {})
    mod_a = _make_layer(
        tmp_path,
        "Mod A",
        1,
        {
            "common/solar_system_initializers/00_a.txt": (
                "sys_trig = { class = rl_standard_stars }\n"
            ),
        },
    )
    mod_b = _make_layer(
        tmp_path,
        "Mod B",
        2,
        {
            "common/solar_system_initializers/01_b.txt": (
                "sys_trig = { class = sc_black_hole }\n"
                "sys_shared = { class = sc_neutron_star }\n"
            ),
        },
    )
    mod_c = _make_layer(
        tmp_path,
        "Mod C",
        3,
        {
            "common/solar_system_initializers/02_c.txt": (
                "sys_shared = { class = rl_standard_stars }\n"
            ),
        },
    )
    wi = resolve_world_index([vanilla, mod_a, mod_b, mod_c], compat_version="4.5")
    report = analyze_script_impact(wi)
    assert not any(
        f.kind == "overridden_dependency" and f.symbol == "sys_shared" for f in report.findings
    )
