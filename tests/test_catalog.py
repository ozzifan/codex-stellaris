from pathlib import Path

import pytest

from stellaris_codex.index.cache import build_or_load_layer_manifest
from stellaris_codex.index.resolver import VfsLayerInput, resolve_world_index


def _make_layer(
    tmp_path: Path,
    name: str,
    idx: int,
    files: dict[str, str],
    replace_paths: list[str] | None = None,
    allow_warnings: bool = False,
) -> VfsLayerInput:
    root = tmp_path / name
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    manifest, warns = build_or_load_layer_manifest(
        tmp_path / ".cache", f"layer_{name}", root, None
    )
    if not allow_warnings:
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


def test_loca_store_precedence_fmt_and_category_fallbacks(tmp_path: Path):
    from stellaris_codex.catalog.loca import build_loca_store

    vanilla = _make_layer(
        tmp_path,
        "Vanilla",
        0,
        {
            # Ordinary localisation: smallest UTF-8 basename wins (00_a < zz_z)
            "localisation/english/zz_z_l_english.yml": (
                "\ufeffl_english:\n"
                ' tech_lasers:0 "Wrong Lasers"\n'
                ' shared_key:0 "From ZZ"\n'
            ),
            "localisation/english/00_a_l_english.yml": (
                "l_english:\n"
                ' tech_lasers:0 "Red Lasers"\n'
                ' tech_lasers_desc:0 "Fires §G$tech_lasers|Y$§! with £energy£\\n\\"Ready\\""\n'
                ' shared_key:0 "From 00"\n'
                ' cycle_a:0 "$cycle_b$"\n'
                ' cycle_b:0 "$cycle_a$"\n'
                ' edict_ed_map:0 "Map the Stars"\n'
                ' edict_ed_map_desc:0 "Survey speed +25%"\n'
                ' tr_supremacy_finish_delayed:0 "Delayed supremacy text"\n'
                ' tr_discovery_adopt_effects:0 "Discovery adopt effects"\n'
                ' leader_trait_eager:0 "Eager"\n'
                ' leader_trait_eager_desc:0 "Leader upkeep -10%"\n'
                ' mod_ship_hull_mult:0 "Hull Points"\n'
                # Malformed line should be tolerated without raising
                " this is not valid yaml localisation\n"
            ),
            # Replace localisation: largest UTF-8 basename wins (zz_rep > aa_rep) and beats ordinary
            "localisation/replace/aa_rep_l_english.yml": (
                "l_english:\n"
                ' shared_key:0 "Replace AA"\n'
            ),
            "localisation/replace/zz_rep_l_english.yml": (
                "l_english:\n"
                ' shared_key:0 "Replace ZZ"\n'
            ),
            # Non-English file in replace/ must be ignored
            "localisation/replace/zz_rep_l_french.yml": (
                "l_french:\n"
                ' shared_key:0 "French Should Not Win"\n'
            ),
        },
        allow_warnings=True,
    )

    world_index = resolve_world_index([vanilla], compat_version="4.5")
    loca = build_loca_store(world_index)

    # Precedence: LOCA_ORDINARY smallest basename, LOCA_REPLACE largest basename overrides ordinary
    assert loca.raw_map["tech_lasers"] == "Red Lasers"
    assert loca.raw_map["shared_key"] == "Replace ZZ"

    # $key|fmt$ stripping + recursive expansion + §G...§! + £icon£ + \" + \n
    raw_desc, fmt_desc = loca.resolve_loc_text("tech_lasers_desc")
    assert "$tech_lasers|Y$" in raw_desc
    assert fmt_desc == 'Fires Red Lasers with [energy]\n"Ready"'

    # Cycle guard must terminate cleanly without raising
    _, cycle_fmt = loca.resolve_loc_text("cycle_a", max_depth=4)
    assert isinstance(cycle_fmt, str)

    # Case-insensitive mod_<key> lookup
    assert loca.lookup_case_insensitive("MOD_SHIP_HULL_MULT") == "Hull Points"
    assert loca.lookup_case_insensitive("mod_nonexistent") is None

    # Category-aware fallbacks
    edict_loc = loca.resolve_entity_loca("common/edicts", "ed_map")
    assert edict_loc["name"] == "Map the Stars"
    assert edict_loc["description"] == "Survey speed +25%"

    trad_delayed = loca.resolve_entity_loca("common/traditions", "tr_supremacy_finish")
    assert trad_delayed["description"] == "Delayed supremacy text"

    trad_effects = loca.resolve_entity_loca("common/traditions", "tr_discovery_adopt")
    assert trad_effects["description"] == "Discovery adopt effects"

    trait_tier = loca.resolve_entity_loca("common/traits", "leader_trait_eager_2")
    assert trait_tier["name"] == "Eager"
    assert trait_tier["description"] == "Leader upkeep -10%"

    # ['concept'] marker formatting
    loca.raw_map["concept_test"] = "Uses ['concept_unity'] to unlock"
    _, concept_fmt = loca.resolve_loc_text("concept_test")
    assert concept_fmt == "Uses concept_unity to unlock"


def test_curated_categories_ship_sizes_and_generic(tmp_path: Path):
    from stellaris_codex.catalog.categories import (
        CURATED_CATEGORIES,
        list_catalog_categories,
        map_folder_to_category,
    )

    vanilla = _make_layer(
        tmp_path,
        "Vanilla",
        0,
        {
            "common/technology/00_tech.txt": "tech_lasers = { tier = 1 }\n",
            "common/ship_sizes/00_ships.txt": "corvette = { max_hitpoints = 300 }\n",
            "common/governments/civics/00_civics.txt": "civic_meritocracy = { playable = {} }\n",
            "common/deposits/00_deposits.txt": "d_rich_mineral = { is_for_colonizeable = yes }\n",
            "events/00_events.txt": "country_event = { id = test.1 }\n",
        },
    )

    world_index = resolve_world_index([vanilla], compat_version="4.5")
    cats = list_catalog_categories(world_index)

    assert len(CURATED_CATEGORIES) == 10
    assert map_folder_to_category("common/ship_sizes") == "ships"
    assert map_folder_to_category("common/deposits") == "generic"
    assert map_folder_to_category("events") == "generic"

    by_id = {c["id"]: c for c in cats}
    assert by_id["ships"]["folders"] == ["common/ship_sizes"]
    assert by_id["ships"]["count"] == 1
    assert by_id["ships"]["curated"] is True
    assert by_id["technology"]["count"] == 1
    assert by_id["civics"]["count"] == 1

    # Generic folders appear with curated=False
    assert by_id["common/deposits"]["curated"] is False
    assert by_id["common/deposits"]["count"] == 1
    assert by_id["events"]["curated"] is False
    assert by_id["events"]["count"] == 1


def test_parse_clausewitz_block_constructs():
    from stellaris_codex.catalog.parser import parse_clausewitz_block

    raw = """
    # Leading comment
    name = "Red \\"Laser\\" Mk1" # inline comment
    tier = 2
    num_pops > 10
    minerals <= 500
    is_active != no
    compat ?= yes
    nested = {
        a = 1
        b = { c = "inner" }
    }
    bare_list = { "item_a" item_b item_c }
    empty_block = {}
    modifier = { ship_hull_mult = 0.1 }
    modifier = { ship_speed_mult = 0.25 }
    """
    parsed = parse_clausewitz_block(raw)
    assert parsed["name"] == 'Red "Laser" Mk1'
    assert parsed["tier"] == "2"
    assert parsed["num_pops"] == "> 10"
    assert parsed["minerals"] == "<= 500"
    assert parsed["is_active"] == "!= no"
    assert parsed["compat"] == "?= yes"
    assert parsed["nested"] == {"a": "1", "b": {"c": "inner"}}
    assert parsed["bare_list"] == ["item_a", "item_b", "item_c"]
    assert parsed["empty_block"] == {}
    assert parsed["modifier"] == [
        {"ship_hull_mult": "0.1"},
        {"ship_speed_mult": "0.25"},
    ]


def test_format_modifier_percentage_integer_and_fallback():
    from stellaris_codex.catalog.loca import LocaStore
    from stellaris_codex.catalog.parser import format_modifier

    loca = LocaStore(
        raw_map={
            "mod_ship_hull_mult": "Hull Points",
            "mod_country_alloys_produces_add": "Monthly Alloys",
        }
    )

    m_mult = format_modifier("SHIP_HULL_MULT", 0.15, loca)
    assert m_mult["label"] == "Hull Points"
    assert m_mult["value"] == "+15%"

    m_neg_mult = format_modifier("ship_hull_mult", "-0.1", loca)
    assert m_neg_mult["value"] == "-10%"

    m_add = format_modifier("country_alloys_produces_add", 4, loca)
    assert m_add["label"] == "Monthly Alloys"
    assert m_add["value"] == "+4"

    m_fallback = format_modifier("planet_jobs_unity_produces_mult", 0.05, loca)
    assert m_fallback["label"] == "Planet Jobs Unity Produces Mult"
    assert m_fallback["value"] == "+5%"


def test_parser_ship_sizes_tech_and_depth1_modifiers():
    from stellaris_codex.catalog.loca import LocaStore
    from stellaris_codex.catalog.parser import extract_entity_stats

    loca = LocaStore(
        raw_map={
            "mod_ship_hull_mult": "Hull Points",
            "mod_ship_evasion_add": "Evasion",
            "mod_ship_fire_rate_mult": "Ship Fire Rate",
            "mod_planet_jobs_physics_research_produces_mult": "Physics Research from Jobs",
            "mod_pop_happiness": "Happiness",
        }
    )

    # 1. Technology with local + global @var resolution
    tech_file = """
@local_tier = 3
@local_cost = @global_base_cost

tech_quantum_lasers = {
    area = physics
    tier = @local_tier
    cost = @local_cost
    category = { particles }
    is_rare = yes
    is_dangerous = no
    levels = 1
    prerequisites = { "tech_lasers_2" }
    modifier = {
        ship_fire_rate_mult = 0.10
    }
}
"""
    tech_block = tech_file[tech_file.index("tech_quantum_lasers") :]
    tech_stats = extract_entity_stats(
        "common/technology",
        tech_block,
        tech_file,
        {"@global_base_cost": "8000"},
        loca,
    )
    assert tech_stats["area"] == "physics"
    assert tech_stats["tier"] == 3
    assert tech_stats["cost"] == 8000
    assert tech_stats["category"] == ["particles"]
    assert tech_stats["is_rare"] is True
    assert tech_stats["is_dangerous"] is False
    assert tech_stats["levels"] == 1
    assert tech_stats["prerequisites"] == ["tech_lasers_2"]
    assert len(tech_stats["modifiers"]) == 1
    assert tech_stats["modifiers"][0]["label"] == "Ship Fire Rate"
    assert tech_stats["modifiers"][0]["value"] == "+10%"

    # 2. Ship Sizes: real fields + depth-1 modifier/ship_modifier only (ignore weight_modifier.modifier)
    ship_block = """
corvette = {
    max_hitpoints = 300
    class = shipclass_military
    fleet_slot_size = 1
    max_speed = 160
    size_multiplier = 1
    base_buildtime = 60
    resources = {
        category = ships
        cost = { alloys = 100 }
        upkeep = { energy = 0.5 alloys = 0.2 }
    }
    modifier = {
        ship_evasion_add = 60
    }
    ship_modifier = {
        ship_hull_mult = 0.15
    }
    weight_modifier = {
        modifier = {
            ship_fire_rate_mult = 9.99
        }
    }
}
"""
    ship_stats = extract_entity_stats("common/ship_sizes", ship_block, ship_block, {}, loca)
    assert ship_stats["max_hitpoints"] == 300
    assert ship_stats["class"] == "shipclass_military"
    assert ship_stats["fleet_slot_size"] == 1
    assert ship_stats["max_speed"] == 160
    assert ship_stats["size_multiplier"] == 1
    assert ship_stats["base_buildtime"] == 60
    assert ship_stats["resources"]["cost"] == {"alloys": 100}
    assert ship_stats["resources"]["upkeep"] == {"energy": 0.5, "alloys": 0.2}
    mod_keys = {m["key"] for m in ship_stats["modifiers"]}
    assert mod_keys == {"ship_evasion_add", "ship_hull_mult"}
    assert "ship_fire_rate_mult" not in mod_keys

    # 3. Buildings: ignore nested triggered_planet_modifier.modifier
    building_block = """
building_research_lab_1 = {
    base_buildtime = 360
    category = research
    resources = {
        category = planet_buildings
        cost = { minerals = 400 }
        upkeep = { energy = 4 }
    }
    planet_modifier = {
        planet_jobs_physics_research_produces_mult = 0.1
    }
    triggered_planet_modifier = {
        potential = { always = yes }
        modifier = {
            job_researcher_add = 2
        }
    }
}
"""
    bldg_stats = extract_entity_stats("buildings", building_block, building_block, {}, loca)
    assert bldg_stats["base_buildtime"] == 360
    assert bldg_stats["category"] == "research"
    assert bldg_stats["resources"]["cost"] == {"minerals": 400}
    assert bldg_stats["resources"]["upkeep"] == {"energy": 4}
    assert [m["key"] for m in bldg_stats["modifiers"]] == [
        "planet_jobs_physics_research_produces_mult"
    ]

    # 4. Traits, Civics, Traditions
    trait_block = """
trait_intelligent = {
    cost = 2
    allowed_archetypes = { BIOLOGICAL LITHOID }
    opposites = { "trait_nerve_stapled" }
    modifier = {
        planet_jobs_physics_research_produces_mult = 0.1
    }
}
"""
    trait_stats = extract_entity_stats("traits", trait_block, trait_block, {}, loca)
    assert trait_stats["cost"] == 2
    assert trait_stats["allowed_archetypes"] == ["BIOLOGICAL", "LITHOID"]
    assert trait_stats["opposites"] == ["trait_nerve_stapled"]
    assert len(trait_stats["modifiers"]) == 1

    civic_block = """
origin_prosperous_unification = {
    is_origin = yes
    description = "origin_prosperous_unification_effects"
    modifier = {
        pop_happiness = 0.05
    }
}
"""
    civic_stats = extract_entity_stats("civics", civic_block, civic_block, {}, loca)
    assert civic_stats["is_origin"] is True
    assert civic_stats["description"] == "origin_prosperous_unification_effects"
    assert len(civic_stats["modifiers"]) == 1

    trad_block = """
tr_discovery_to_boldly_go = {
    prerequisites = { "tr_discovery_adopt" }
    modifier = {
        ship_hull_mult = 0.05
    }
}
"""
    trad_stats = extract_entity_stats("traditions", trad_block, trad_block, {}, loca)
    assert trad_stats["prerequisites"] == ["tr_discovery_adopt"]
    assert len(trad_stats["modifiers"]) == 1


def test_tech_graph_var_tiers_and_complex_prerequisites(tmp_path: Path):
    from stellaris_codex.catalog.loca import build_loca_store
    from stellaris_codex.catalog.tech_tree import build_tech_graph, get_tech_subgraph

    vanilla = _make_layer(
        tmp_path,
        "Vanilla",
        0,
        {
            "common/scripted_variables/00_tech_vars.txt": (
                "@tier1cost1 = 2000\n"
                "@fallentechtier = 6\n"
                "@fallentechcost = 50000\n"
            ),
            "common/technology/00_tech.txt": (
                "@local_tier = 7\n"
                "@local_cost = @fallentechcost\n\n"
                "tech_lasers_1 = {\n"
                "\tarea = physics\n"
                "\ttier = 0\n"
                "\tcost = 0\n"
                "\tcategory = { particles }\n"
                "}\n\n"
                "tech_lasers_2 = {\n"
                "\tarea = physics\n"
                "\ttier = 1\n"
                "\tcost = @tier1cost1\n"
                "\tcategory = { particles }\n"
                "\tprerequisites = { \"tech_lasers_1\" }\n"
                "}\n\n"
                "tech_fallen_core = {\n"
                "\tarea = physics\n"
                "\ttier = @fallentechtier\n"
                "\tcost = @local_cost\n"
                "\tis_rare = yes\n"
                "\tis_dangerous = yes\n"
                "\tlevels = 1\n"
                "\tprerequisites = { \"tech_lasers_2\" }\n"
                "}\n\n"
                "tech_titans = {\n"
                "\tarea = engineering\n"
                "\ttier = @local_tier\n"
                "\tcost = 40000\n"
                "\tprerequisites = {\n"
                "\t\t\"tech_lasers_2\"\n"
                "\t\tOR = {\n"
                "\t\t\t\"tech_starbase_5\"\n"
                "\t\t\t\"tech_citadel\"\n"
                "\t\t}\n"
                "\t\tNOR = { \"tech_missing_blocker\" }\n"
                "\t}\n"
                "}\n\n"
                "tech_starbase_5 = {\n"
                "\tarea = engineering\n"
                "\ttier = 4\n"
                "\tcost = 12000\n"
                "}\n\n"
                "tech_untiered_start = {\n"
                "\tarea = society\n"
                "\tcost = 0\n"
                "}\n"
            ),
            "localisation/english/00_tech_l_english.yml": (
                "l_english:\n"
                ' tech_lasers_1:0 "Red Lasers"\n'
                ' tech_lasers_1_desc:0 "Basic laser weaponry."\n'
                ' tech_titans:0 "Titans"\n'
            ),
        },
    )

    world_index = resolve_world_index([vanilla], compat_version="4.5")
    loca = build_loca_store(world_index)
    graph = build_tech_graph(world_index, loca)

    assert graph.nodes["tech_lasers_1"].name == "Red Lasers"
    assert graph.nodes["tech_lasers_1"].tier == 0
    assert graph.nodes["tech_lasers_2"].tier == 1
    assert graph.nodes["tech_lasers_2"].cost == 2000
    assert graph.nodes["tech_fallen_core"].tier == 6
    assert graph.nodes["tech_fallen_core"].raw_tier == "@fallentechtier"
    assert graph.nodes["tech_fallen_core"].cost == 50000
    assert graph.nodes["tech_fallen_core"].is_rare is True
    assert graph.nodes["tech_fallen_core"].is_dangerous is True
    assert graph.nodes["tech_untiered_start"].tier is None
    assert graph.max_tier == 7

    # Reverse unlocks
    assert "tech_lasers_2" in graph.nodes["tech_lasers_1"].unlocks
    assert "tech_fallen_core" in graph.nodes["tech_lasers_2"].unlocks
    assert "tech_titans" in graph.nodes["tech_lasers_2"].unlocks

    # Complex prerequisites: OR/NOR detected, inner IDs extracted, keywords skipped
    titans = graph.nodes["tech_titans"]
    assert titans.has_complex_prerequisites is True
    assert titans.tier == 7
    assert titans.prerequisites == [
        "tech_lasers_2",
        "tech_starbase_5",
        "tech_citadel",
        "tech_missing_blocker",
    ]
    assert "OR" not in titans.prerequisites
    assert "NOR" not in titans.prerequisites
    assert graph.nodes["tech_lasers_2"].has_complex_prerequisites is False

    # Subgraph traversal + missing_prerequisites (without OR/NOR)
    sub = get_tech_subgraph(graph, "tech_titans", max_depth=2)
    assert sub["root"] == "tech_titans"
    node_ids = {n["tech_id"] for n in sub["nodes"]}
    assert {"tech_titans", "tech_lasers_2", "tech_lasers_1", "tech_starbase_5"} <= node_ids
    assert set(sub["missing_prerequisites"]) == {"tech_citadel", "tech_missing_blocker"}
    assert "OR" not in sub["missing_prerequisites"]
    assert "NOR" not in sub["missing_prerequisites"]
    edge_pairs = {(e["source"], e["target"]) for e in sub["edges"]}
    assert ("tech_lasers_2", "tech_titans") in edge_pairs
    assert ("tech_lasers_1", "tech_lasers_2") in edge_pairs

    # Cycle guard in get_tech_subgraph
    graph.nodes["tech_lasers_1"].prerequisites.append("tech_fallen_core")
    graph.nodes["tech_fallen_core"].unlocks.append("tech_lasers_1")
    cyc_sub = get_tech_subgraph(graph, "tech_lasers_2", max_depth=4)
    assert any(n["tech_id"] == "tech_lasers_1" for n in cyc_sub["nodes"])


def test_rewrite_tech_block_surgical_and_cycle_detection():
    from stellaris_codex.catalog.parser import parse_clausewitz_block
    from stellaris_codex.catalog.tech_tree import detect_cycle_from_nodes, rewrite_tech_block

    block = (
        "tech_quantum_lasers = {\n"
        "\tarea = physics # keep comment\n"
        "\ttier = @tier2\n"
        "\tcost = @tier2cost1\n"
        "\tprerequisites = { \"tech_lasers_1\" }\n"
        "\tweight_modifier = {\n"
        "\t\tfactor = 1.5\n"
        "\t\tmodifier = {\n"
        "\t\t\ttier = 99 # nested must not be touched\n"
        "\t\t}\n"
        "\t}\n"
        "}"
    )

    # 1. Update existing tier and prerequisites, preserving @vars, comments, nested blocks
    updated = rewrite_tech_block(
        block,
        new_tier=3,
        new_prerequisites=["tech_lasers_1", "tech_lasers_2"],
    )
    assert "tier = 3" in updated
    assert "tier = @tier2" not in updated
    assert 'prerequisites = { "tech_lasers_1" "tech_lasers_2" }' in updated
    assert "cost = @tier2cost1" in updated
    assert "# keep comment" in updated
    assert "tier = 99 # nested must not be touched" in updated

    # 2. An empty list is written out: the game merges technology fields, so a missing
    # line could leave the earlier definition's prerequisites in force.
    cleared = rewrite_tech_block(updated, new_prerequisites=[])
    assert cleared == updated.replace('{ "tech_lasers_1" "tech_lasers_2" }', "{}")
    assert rewrite_tech_block("t = {\n\ttier = 1\n}", new_prerequisites=[]) == (
        "t = {\n\tprerequisites = {}\n\ttier = 1\n}"
    )
    doubled = "t = {\n\tprerequisites = { a }\n\tprerequisites = { b }\n\ttier = 1\n}"
    assert rewrite_tech_block(doubled, new_prerequisites=[]) == (
        "t = {\n\tprerequisites = {}\n\ttier = 1\n}"
    )
    assert "tier = 3" in cleared
    assert "cost = @tier2cost1" in cleared

    # 3. Insert missing tier and prerequisites when absent
    minimal = (
        "tech_start = {\n"
        "\tarea = society\n"
        "\tcost = 500\n"
        "}"
    )
    inserted = rewrite_tech_block(minimal, new_tier=1, new_prerequisites=["tech_root"])
    parsed = parse_clausewitz_block(inserted)["tech_start"]
    assert parsed["tier"] == "1"
    assert parsed["prerequisites"] == ["tech_root"]
    assert parsed["area"] == "society"
    assert parsed["cost"] == "500"

    # 4. Cycle detection: ignore unrelated cycles, catch reachable cycles
    adj = {
        "tech_a": ["tech_b"],
        "tech_b": ["tech_c"],
        "tech_c": [],
        # Unrelated pre-existing cycle
        "mod_x": ["mod_y"],
        "mod_y": ["mod_x"],
    }
    assert detect_cycle_from_nodes(adj, {"tech_a", "tech_b"}) is None

    adj_with_cycle = {
        **adj,
        "tech_c": ["tech_a"],
    }
    cyc = detect_cycle_from_nodes(adj_with_cycle, {"tech_a"})
    assert cyc is not None
    assert cyc[0] == cyc[-1]
    assert set(cyc) == {"tech_a", "tech_b", "tech_c"}




@pytest.mark.parametrize(
    "block",
    [
        "tech_x = { area = physics cost = 0 }\n",
        "tech_x = { potential = {\n\t\talways = yes\n\t}\n\tcost = 0\n}\n",
        "tech_x = {}\n",
    ],
)
def test_rewrite_inserts_inside_a_block_without_a_free_first_line(block: str):
    from stellaris_codex.catalog.parser import parse_clausewitz_block
    from stellaris_codex.catalog.tech_tree import rewrite_tech_block

    before = parse_clausewitz_block(block)["tech_x"] or {}
    rewritten = rewrite_tech_block(block, 2, ["tech_y"])
    assert "\n\n" not in rewritten
    after = parse_clausewitz_block(rewritten)
    assert after == {"tech_x": {**before, "tier": "2", "prerequisites": ["tech_y"]}}


def test_rewrite_inserts_tier_and_prerequisites_without_blank_line():
    from stellaris_codex.catalog.tech_tree import rewrite_tech_block

    rewritten = rewrite_tech_block(
        "tech_x = { area = physics }\n",
        new_tier=2,
        new_prerequisites=["tech_y"],
    )
    assert "\n\n" not in rewritten
    assert rewritten == 'tech_x = {\n\ttier = 2\n\tprerequisites = { "tech_y" }\n area = physics }\n'


def test_rewrite_replaces_an_inline_math_tier_whole():
    from stellaris_codex.catalog.tech_tree import rewrite_tech_block

    block = "tech_x = {\n\ttier = @[ base + 1 ]\n\tcost = @[ base * 2 ]\n}\n"
    assert rewrite_tech_block(block, new_tier=3) == block.replace("@[ base + 1 ]", "3")


def test_tech_graph_counts_lines_like_the_index(tmp_path: Path):
    from stellaris_codex.catalog.loca import build_loca_store
    from stellaris_codex.catalog.tech_tree import build_tech_graph

    text = "# odd\rbreaks\u2028here\ntech_a = {\n\ttier = 1\n}\ntech_b = {\n\ttier = 4\n}\n"
    index = resolve_world_index([_make_layer(tmp_path, "M", 0, {"common/technology/t.txt": text})])
    graph = build_tech_graph(index, build_loca_store(index))
    assert {k: n.tier for k, n in graph.nodes.items()} == {"tech_a": 1, "tech_b": 4}


@pytest.mark.parametrize(
    ("relpath", "text", "expected"),
    [
        ("localisation/english/replace/x_l_english.yml", 'l_english:\n k:0 "Fix"\n', "Fix"),
        ("localisation/replace/fix.yml", 'l_english:\n k:0 "Fix"\n', "Fix"),
        ("localisation/replace/fix.yml", 'l_french:\n k:0 "Fix"\n', "Base"),
        ("localisation/replace/english/x_l_french.yml", 'l_french:\n k:0 "Fix"\n', "Base"),
        # A comment that holds quotes; repeated keys: the last line wins in a replace file ...
        ("localisation/replace/x_l_english.yml", 'l_english:\n k:0 "Fix" # was "Old" before\n', "Fix"),
        ("localisation/replace/x_l_english.yml", 'l_english:\n k:0 "One"\n k:0 "Two"\n', "Two"),
        # ... and the first line wins in an ordinary one.
        ("localisation/english/00_l_english.yml", 'l_english:\n k:0 "One"\n k:0 "Two"\n', "One"),
    ],
)
def test_conflict_winner_and_loca_store_agree(tmp_path: Path, relpath: str, text: str, expected: str):
    from stellaris_codex.catalog.loca import build_loca_store
    from stellaris_codex.index.resolver import read_layer_lines

    base = 'l_english:\n k:0 "Base"\n'
    layers = [
        _make_layer(tmp_path, "Vanilla", 0, {"localisation/english/mm_l_english.yml": base}),
        _make_layer(tmp_path, "Other", 1, {"localisation/english/nn_l_english.yml": base}),
        _make_layer(tmp_path, "Mod", 2, {relpath: text}),
    ]
    index = resolve_world_index(layers)
    assert build_loca_store(index).raw_map["k"] == expected
    (conflict,) = [c for c in index.conflicts if c.key == "k"]
    (winner,) = [e for e in conflict.timeline if e.status == "winner"]
    line = read_layer_lines(
        layers[winner.layer_index], winner.relpath, winner.start_line, winner.end_line
    )
    assert f'"{expected}"' in line


def test_catalog_categories_include_interface_resource_groups(tmp_path: Path):
    from stellaris_codex.catalog.categories import list_catalog_categories

    vanilla = _make_layer(
        tmp_path,
        "Vanilla",
        0,
        {
            "interface/resource_groups/topbar_other_resource_groups.txt": (
                "tb_others_group = {\n\tphenomenon = energy\n}\n"
            ),
        },
    )
    world_index = resolve_world_index([vanilla])
    cats = list_catalog_categories(world_index)
    rg = [c for c in cats if c["id"] == "interface/resource_groups"]
    assert len(rg) == 1
    assert rg[0]["count"] == 1
    assert rg[0]["curated"] is False


def test_catalog_entity_timeline_includes_status(tmp_path: Path):
    from fastapi.testclient import TestClient

    from stellaris_codex.api.app import create_app
    from stellaris_codex.env import discover_paths

    game = tmp_path / "game"
    user = tmp_path / "user"
    data = tmp_path / "data"
    (game / "common" / "solar_system_initializers").mkdir(parents=True)
    (game / "common" / "solar_system_initializers" / "00_v.txt").write_text(
        "sys_solo = { class = rl_standard_stars }\n", encoding="utf-8"
    )
    (user / "mod").mkdir(parents=True)
    mod_a = tmp_path / "mods" / "a"
    mod_b = tmp_path / "mods" / "b"
    (mod_a / "common" / "solar_system_initializers").mkdir(parents=True)
    (mod_a / "common" / "solar_system_initializers" / "01_a.txt").write_text(
        "sys_solo = { class = sc_black_hole }\nsys_shared = { class = sc_black_hole }\n",
        encoding="utf-8",
    )
    (mod_b / "common" / "solar_system_initializers").mkdir(parents=True)
    (mod_b / "common" / "solar_system_initializers" / "02_b.txt").write_text(
        "sys_shared = { class = rl_standard_stars }\n", encoding="utf-8"
    )
    (user / "mod" / "a.mod").write_text(f'name="Mod A"\npath="{mod_a.as_posix()}"\n', encoding="utf-8")
    (user / "mod" / "b.mod").write_text(f'name="Mod B"\npath="{mod_b.as_posix()}"\n', encoding="utf-8")

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    client.post(
        "/api/playsets",
        json={
            "name": "Test",
            "slug": "test",
            "activate": True,
            "items": [
                {"type": "mod", "registry_id": "mod/a.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/b.mod", "enabled": True},
            ],
        },
    )

    detail = client.get(
        "/api/catalog/entity",
        params={"category": "common/solar_system_initializers", "object_id": "sys_shared"},
    )
    assert detail.status_code == 200
    statuses = {e["registry_id"]: e["status"] for e in detail.json()["timeline"]}
    assert statuses == {"mod/a.mod": "truncated", "mod/b.mod": "winner"}
