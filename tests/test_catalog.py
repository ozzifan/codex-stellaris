from pathlib import Path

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
