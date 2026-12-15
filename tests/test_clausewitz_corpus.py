"""Clausewitz & localisation parser corpus tests (M2, M3, M4, M5, M11, M12, M13)."""

from __future__ import annotations

from pathlib import Path

from stellaris_codex.formats.clausewitz import extract_clausewitz_objects
from stellaris_codex.formats.localisation import parse_localisation_yml
from stellaris_codex.index.cache import CACHE_VERSION, LayerManifest, build_or_load_layer_manifest
from stellaris_codex.index.resolver import VfsLayerInput, resolve_world_index
from stellaris_codex.index.rules import lookup_folder_rule
from stellaris_codex.validate.script_impact import analyze_script_impact

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "clausewitz"


def test_m3_m4_inline_script_math_and_colors_corpus() -> None:
    text = (FIXTURES_DIR / "tricky_buildings.txt").read_text(encoding="utf-8")
    objs, warns = extract_clausewitz_objects(text, "common/buildings/tricky_buildings.txt")
    assert warns == []
    # M3: top-level inline_script is ignored; M4: top_color = hsv {...} is captured
    assert [o.object_id for o in objs] == ["building_alpha", "building_alpha", "top_color"]
    assert objs[0].normalized_hash != objs[1].normalized_hash

    # Different @[ ... ] math and different rgb/hsv values must produce distinct hashes
    a_objs, _ = extract_clausewitz_objects(
        "b = { cost = @[ 1 + 2 ] col = rgb { 1 2 3 } }\n",
        "common/buildings/a.txt",
    )
    b_objs, _ = extract_clausewitz_objects(
        "b = { cost = @[ 1 + 3 ] col = rgb { 1 2 4 } }\n",
        "common/buildings/b.txt",
    )
    assert a_objs[0].normalized_hash != b_objs[0].normalized_hash


def test_m2_intra_mod_duplicate_winner_and_scope(tmp_path: Path) -> None:
    mod_dir = tmp_path / "mod_a"
    (mod_dir / "common" / "buildings").mkdir(parents=True)
    (mod_dir / "common" / "buildings" / "00_dup.txt").write_text(
        (FIXTURES_DIR / "tricky_buildings.txt").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    cache_dir = tmp_path / "cache"
    manifest, _ = build_or_load_layer_manifest(cache_dir, "mod/a.mod", mod_dir, None)
    wi = resolve_world_index(
        [
            VfsLayerInput(0, "vanilla", "Vanilla", None, None, (), LayerManifest(layer_key="vanilla", source_kind="dir")),
            VfsLayerInput(1, "mod/a.mod", "Mod A", mod_dir, None, (), manifest),
        ]
    )
    dup_conflict = next(c for c in wi.conflicts if c.key == "building_alpha")
    # Last definition in LIOS file wins, and intra-mod duplicate is not labeled vanilla_override
    assert dup_conflict.scope == "duplicate_ok"
    winner_entry = next(e for e in dup_conflict.timeline if e.status == "winner")
    assert winner_entry.start_line == 11


def test_m5_cache_persists_warnings_and_detects_case_rename(tmp_path: Path) -> None:
    mod_dir = tmp_path / "mod_warn"
    ev_dir = mod_dir / "events"
    ev_dir.mkdir(parents=True)
    ev_file = ev_dir / "Zeta.txt"
    ev_file.write_text("country_event = {\n    title = \"missing_id\"\n}\n", encoding="utf-8")
    cache_dir = tmp_path / "cache"

    m1, w1 = build_or_load_layer_manifest(cache_dir, "mod/w.mod", mod_dir, None)
    assert m1.cache_version == CACHE_VERSION
    assert len(w1) == 1

    # Warm run must still emit the cached warning
    m2, w2 = build_or_load_layer_manifest(cache_dir, "mod/w.mod", mod_dir, None)
    assert w2 == w1
    assert m2.files["events/zeta.txt"].display_path == "events/Zeta.txt"

    # Case-only rename must invalidate the stale display_path
    ev_file.rename(ev_dir / "zeta.txt")
    m3, _ = build_or_load_layer_manifest(cache_dir, "mod/w.mod", mod_dir, None)
    assert m3.files["events/zeta.txt"].display_path == "events/zeta.txt"


def test_m11_m12_localisation_replace_and_inner_quotes() -> None:
    _, rule_spec = lookup_folder_rule("localisation/english/replace/00_fix_l_english.yml")
    assert rule_spec.rule == "LOCA_REPLACE"

    yml_text = (FIXTURES_DIR / "tricky_l_english.yml").read_text(encoding="utf-8")
    objs, warns = parse_localisation_yml(yml_text, "localisation/english/tricky_l_english.yml")
    assert warns == []
    assert [o.object_id for o in objs] == ["inner_quote_key", "plain_key"]

    # Inner-quote difference must change the normalized hash
    a_objs, _ = parse_localisation_yml('l_english:\n k:0 "He said "hi""\n', "localisation/english/a.yml")
    b_objs, _ = parse_localisation_yml('l_english:\n k:0 "He said "bye""\n', "localisation/english/b.yml")
    assert a_objs[0].normalized_hash != b_objs[0].normalized_hash

    # P2-1 + P3: no-space after version, apostrophe in key, and quoted trailing comment
    edge_yml = (
        "l_english:\n"
        ' key:0"no space"\n'
        ' NAME_Jackson\'s_Planet:0 "Jackson\'s Planet"\n'
        ' quoted_cmt:0 "Value" # a "quoted" note\n'
    )
    edge_objs, edge_warns = parse_localisation_yml(edge_yml, "localisation/english/edge_l_english.yml")
    assert edge_warns == []
    assert [o.object_id for o in edge_objs] == ["key", "NAME_Jackson's_Planet", "quoted_cmt"]


def test_m13_dropped_producer_suppressed_when_flag_still_set_elsewhere(tmp_path: Path) -> None:
    mod_a = tmp_path / "mod_a"
    mod_b = tmp_path / "mod_b"
    (mod_a / "common" / "buildings").mkdir(parents=True)
    (mod_a / "events").mkdir(parents=True)
    (mod_b / "common" / "buildings").mkdir(parents=True)

    # Mod A's building_x sets flag_kept, which is overridden by Mod B,
    # BUT Mod A still sets flag_kept in another surviving file (events/keep.txt).
    (mod_a / "common" / "buildings" / "00_a.txt").write_text(
        "building_x = {\n\tset_country_flag = flag_kept\n}\n",
        encoding="utf-8",
    )
    (mod_a / "events" / "keep.txt").write_text(
        "namespace = keep\ncountry_event = {\n\tid = keep.1\n\timmediate = { set_country_flag = flag_kept }\n}\n",
        encoding="utf-8",
    )
    (mod_a / "events" / "consume.txt").write_text(
        "namespace = cons\ncountry_event = {\n\tid = cons.1\n\ttrigger = { has_country_flag = flag_kept }\n}\n",
        encoding="utf-8",
    )
    (mod_b / "common" / "buildings" / "zz_b.txt").write_text(
        "building_x = {\n\tcost = 500\n}\n",
        encoding="utf-8",
    )

    cache_dir = tmp_path / "cache"
    man_a, _ = build_or_load_layer_manifest(cache_dir, "mod/a.mod", mod_a, None)
    man_b, _ = build_or_load_layer_manifest(cache_dir, "mod/b.mod", mod_b, None)

    wi = resolve_world_index(
        [
            VfsLayerInput(0, "vanilla", "Vanilla", None, None, (), LayerManifest(layer_key="vanilla", source_kind="dir")),
            VfsLayerInput(1, "mod/a.mod", "Mod A", mod_a, None, (), man_a),
            VfsLayerInput(2, "mod/b.mod", "Mod B", mod_b, None, (), man_b),
        ],
        collect_winning_objects=True,
    )
    report = analyze_script_impact(wi, playset_slug="default")
    assert not any(
        f.kind == "dropped_producer" and f.symbol == "flag_kept"
        for f in report.findings
    )


def test_n4_unterminated_inline_math_recovers_and_zip_cache_reemits_warnings(tmp_path: Path) -> None:
    import zipfile

    # Case 1: unclosed @[ followed by newline inside common/buildings preserves b and c
    bldg_text = (
        "building_a = {\n"
        "\tcost = @[ 10 + 20\n"
        "}\n"
        "building_b = { cost = 50 }\n"
        "building_c = { cost = @[ 2 * 3 } # unclosed before }\n"
        "building_d = { cost = 99 }\n"
    )
    objs, warns = extract_clausewitz_objects(bldg_text, "common/buildings/00_typo.txt")
    assert [o.object_id for o in objs] == ["building_a", "building_b", "building_c", "building_d"]
    assert sum("Unterminated inline math '@['" in w for w in warns) == 2

    # Case 2: unclosed @[ inside common/scripted_variables preserves following variables
    sv_text = "@bad = @[ 10 * 2\n@good = 50\n"
    sv_objs, sv_warns = extract_clausewitz_objects(sv_text, "common/scripted_variables/00_vars.txt")
    assert [o.object_id for o in sv_objs] == ["@bad", "@good"]
    assert any("Unterminated inline math '@['" in w for w in sv_warns)

    # Case 3: warm zip cache hit re-emits stored parse warnings (M5-zip)
    zip_path = tmp_path / "mod.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("common/buildings/00_typo.txt", bldg_text)
    cache_dir = tmp_path / "cache"
    _, cold_warns = build_or_load_layer_manifest(cache_dir, "mod/z.mod", None, zip_path)
    _, warm_warns = build_or_load_layer_manifest(cache_dir, "mod/z.mod", None, zip_path)
    assert any("Unterminated inline math '@['" in w for w in cold_warns)
    assert warm_warns == cold_warns

