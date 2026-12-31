"""Unit tests for 3-way/2-way Clausewitz field-level smart merger."""

from __future__ import annotations

import pytest

from stellaris_codex.formats.clausewitz import _tokenize_clausewitz, extract_clausewitz_objects
from stellaris_codex.patch.materializer import TRUNCATION_BLOCK_REASON
from stellaris_codex.patch.smart_merge import (
    assemble_merged_block,
    build_merge_preview,
    detect_var_collisions,
)


def test_tokenizer_character_offsets_and_shared_header_footer() -> None:
    text = "ship_section_template = { prerequisites = { tech_1 } key = SECTION_1 }next = {"
    tokens, warnings = _tokenize_clausewitz(text)
    assert warnings == []

    # Verify every token's (start, end) slice matches the source text
    assert text[tokens[0].start : tokens[0].end] == "ship_section_template"
    assert text[tokens[1].start : tokens[1].end] == "="
    assert text[tokens[2].start : tokens[2].end] == "{"
    assert text[tokens[3].start : tokens[3].end] == "prerequisites"
    assert text[tokens[6].start : tokens[6].end] == "tech_1"

    # Smart merge should slice shared header/footer cleanly
    right_text = "ship_section_template = { prerequisites = { tech_2 } key = SECTION_1 }next = {"
    preview = build_merge_preview(
        conflict_id="c-shared",
        tier="object",
        rule="FIOS",
        category="common/section_templates",
        object_id="SECTION_1",
        left_layer=1,
        right_layer=2,
        left_text=text,
        right_text=right_text,
    )
    assert preview.supported is True
    assert preview.header == "ship_section_template = {"
    assert preview.footer == "}"
    assert [f.key for f in preview.fields] == ["prerequisites", "key"]
    assert preview.fields[0].left_raw == "prerequisites = { tech_1 }"
    assert preview.fields[0].right_raw == "prerequisites = { tech_2 }"

    assembled = assemble_merged_block(
        preview,
        category="common/section_templates",
        object_id="SECTION_1",
    )
    objs, parse_warnings = extract_clausewitz_objects(assembled, "common/section_templates/test.txt")
    assert parse_warnings == []
    assert len(objs) == 1
    assert objs[0].object_id == "SECTION_1"


def test_3way_auto_merge_classifications() -> None:
    base_text = """building_lab = {
    base_buildtime = 360
    category = research
    cost = 400
    upkeep = 2
    planet_modifier = {
        planet_jobs_produces_mult = 0.1
    }
    obsolete_flag = yes
    dropped_by_right = yes
}"""
    left_text = """building_lab = {
    base_buildtime = 420
    category = research
    cost = 500
    upkeep = 2
    planet_modifier = {
        planet_jobs_produces_mult = 0.2
    }
    dropped_by_right = yes
}"""
    right_text = """building_lab = {
    base_buildtime = 360
    category = research
    cost = 600
    upkeep = 4
    planet_modifier = {
        planet_jobs_produces_mult = 0.3
    }
    obsolete_flag = yes
}"""

    preview = build_merge_preview(
        conflict_id="c-3way",
        tier="object",
        rule="FIOS",
        category="common/buildings",
        object_id="building_lab",
        base_layer=0,
        base_text=base_text,
        left_layer=1,
        left_text=left_text,
        right_layer=2,
        right_text=right_text,
    )

    assert preview.supported is True
    assert preview.mode == "3way"
    assert preview.base_layer == 0

    by_key = {f.key: f for f in preview.fields}

    assert by_key["base_buildtime"].status == "auto_left"
    assert by_key["base_buildtime"].default_choice == "left"

    assert by_key["upkeep"].status == "auto_right"
    assert by_key["upkeep"].default_choice == "right"

    assert by_key["category"].status == "agreed"
    assert by_key["category"].default_choice == "left"

    # Left removed obsolete_flag while Right kept Base -> default is "right"
    assert by_key["obsolete_flag"].status == "removed_left"
    assert by_key["obsolete_flag"].default_choice == "right"

    # Right removed dropped_by_right while Left kept Base -> default is "omit"
    assert by_key["dropped_by_right"].status == "removed_right"
    assert by_key["dropped_by_right"].default_choice == "omit"

    # Scalar conflict
    assert by_key["cost"].status == "conflict"
    assert by_key["cost"].default_choice == "right"
    assert by_key["cost"].both_warning is None

    # Block modify-vs-modify conflict with both_warning
    assert by_key["planet_modifier"].status == "conflict"
    assert by_key["planet_modifier"].default_choice == "right"
    assert by_key["planet_modifier"].repeatable is True
    assert by_key["planet_modifier"].both_raw is not None
    assert by_key["planet_modifier"].both_warning is not None

    assert preview.summary["total"] == 7
    assert preview.summary["agreed"] == 1
    assert preview.summary["conflicts"] == 2
    assert preview.summary["auto_merged"] == 4


def test_3way_auto_both_union_rule_and_ordering() -> None:
    base_text = """building_lab = {
    triggered_planet_modifier = {
        potential = { always = yes }
        planet_jobs_produces_mult = 0.05
    }
}"""
    left_text = """building_lab = {
    triggered_planet_modifier = {
        potential = { always = yes }
        planet_jobs_produces_mult = 0.05
    }
    triggered_planet_modifier = {
        potential = { has_trait = trait_intelligent }
        planet_jobs_physics_research_produces_mult = 0.1
    }
    triggered_planet_modifier = {
        potential = { has_trait = trait_natural_engineers }
        planet_jobs_engineering_research_produces_mult = 0.1
    }
}"""
    right_text = """building_lab = {
    triggered_planet_modifier = {
        potential = { always = yes }
        planet_jobs_produces_mult = 0.05
    }
    triggered_planet_modifier = {
        potential = { has_trait = trait_natural_engineers }
        planet_jobs_engineering_research_produces_mult = 0.1
    }
    triggered_planet_modifier = {
        potential = { has_trait = trait_psionic }
        planet_jobs_society_research_produces_mult = 0.15
    }
}"""

    preview = build_merge_preview(
        conflict_id="c-union",
        tier="object",
        rule="FIOS",
        category="common/buildings",
        object_id="building_lab",
        base_layer=0,
        base_text=base_text,
        left_layer=1,
        left_text=left_text,
        right_layer=2,
        right_text=right_text,
    )

    assert preview.supported is True
    assert len(preview.fields) == 1
    field = preview.fields[0]
    assert field.key == "triggered_planet_modifier"
    assert field.repeatable is True
    assert field.status == "auto_both"
    assert field.default_choice == "both"
    assert field.both_warning is None
    assert field.both_raw is not None

    # Base -> Right additions -> Left non-duplicate additions
    # Notice trait_natural_engineers is in Right additions so it must NOT be duplicated from Left
    assert field.both_raw.count("triggered_planet_modifier") == 4
    idx_base = field.both_raw.index("planet_jobs_produces_mult = 0.05")
    idx_right_eng = field.both_raw.index("trait_natural_engineers")
    idx_right_psi = field.both_raw.index("trait_psionic")
    idx_left_int = field.both_raw.index("trait_intelligent")
    assert idx_base < idx_right_eng < idx_right_psi < idx_left_int


def test_comments_and_whitespace_treated_as_agreed() -> None:
    left_text = """my_civic = {
    # Left comment
    modifier = {
        pop_happiness = 0.05 # inline comment
    }
}"""
    right_text = """my_civic = {
    modifier = { pop_happiness = 0.05 }
}"""

    preview = build_merge_preview(
        conflict_id="c-ws",
        tier="object",
        rule="FIOS",
        category="common/governments/civics",
        object_id="my_civic",
        left_layer=1,
        left_text=left_text,
        right_layer=2,
        right_text=right_text,
    )
    assert preview.supported is True
    assert preview.mode == "2way"
    assert len(preview.fields) == 1
    assert preview.fields[0].status == "agreed"
    assert "# Left comment" in preview.default_merged_text
    assert "# inline comment" in preview.default_merged_text


def test_required_id_in_events_disallows_omit() -> None:
    left_text = """country_event = {
    id = my_mod.1
    title = "my_mod.1.name"
    is_triggered_only = yes
}"""
    right_text = """country_event = {
    id = my_mod.1
    title = "my_mod.1.alt"
    is_triggered_only = yes
}"""

    preview = build_merge_preview(
        conflict_id="c-event",
        tier="object",
        rule="FIOS",
        category="events",
        object_id="my_mod.1",
        left_layer=1,
        left_text=left_text,
        right_layer=2,
        right_text=right_text,
    )
    assert preview.supported is True
    by_key = {f.key: f for f in preview.fields}
    assert by_key["id"].required is True
    assert by_key["title"].required is False

    with pytest.raises(ValueError, match="required"):
        assemble_merged_block(
            preview,
            choices={"id": "omit"},
            category="events",
            object_id="my_mod.1",
        )

    assembled = assemble_merged_block(
        preview,
        choices={"title": "left"},
        category="events",
        object_id="my_mod.1",
    )
    objs, warnings = extract_clausewitz_objects(assembled, "events/test.txt")
    assert warnings == []
    assert len(objs) == 1
    assert objs[0].object_id == "my_mod.1"


def test_assemble_deterministic_key_ordering() -> None:
    base_text = """obj_1 = {
    b_key = 1
    a_key = 1
}"""
    left_text = """obj_1 = {
    b_key = 1
    a_key = 1
    l_only = 10
}"""
    right_text = """obj_1 = {
    b_key = 1
    a_key = 1
    r_only = 20
}"""

    preview = build_merge_preview(
        conflict_id="c-order",
        tier="object",
        rule="FIOS",
        category="common/buildings",
        object_id="obj_1",
        base_layer=0,
        base_text=base_text,
        left_layer=1,
        left_text=left_text,
        right_layer=2,
        right_text=right_text,
    )
    # Key order: base (b_key, a_key), then right (r_only), then left (l_only)
    assert [f.key for f in preview.fields] == ["b_key", "a_key", "r_only", "l_only"]

    assembled = assemble_merged_block(preview, category="common/buildings", object_id="obj_1")
    assert assembled.index("b_key") < assembled.index("a_key") < assembled.index("r_only") < assembled.index("l_only")

    objs, warnings = extract_clausewitz_objects(assembled, "common/buildings/test.txt")
    assert warnings == []
    assert len(objs) == 1
    assert objs[0].object_id == "obj_1"


@pytest.mark.parametrize(
    ("tier", "rule", "category", "left_text", "right_text"),
    [
        ("file", "LOAD_ORDER", "common/buildings", "a = { x = 1 }", "a = { x = 2 }"),
        ("object", "MERGE", "common/buildings", "a = { x = 1 }", "a = { x = 2 }"),
        ("object", "DUPL", "common/buildings", "a = { x = 1 }", "a = { x = 2 }"),
        ("object", "REPLACE_PATH", "common/buildings", "a = { x = 1 }", "a = { x = 2 }"),
        ("object", "FIOS", "common/defines", "NGameplay = { X = 1 }", "NGameplay = { X = 2 }"),
        ("object", "FIOS", "common/scripted_variables", "@foo = 1", "@foo = 2"),
        ("object", "FIOS", "localisation/english", 'l_english:\n foo:0 "a"', 'l_english:\n foo:0 "b"'),
        ("object", "FIOS", "common/buildings", "a = { x = { 1 }", "a = { x = 2 }"),
        ("object", "FIOS", "common/buildings", "a = { x = 1 } }", "a = { x = 2 }"),
    ],
)
def test_ineligible_conflicts_return_supported_false(
    tier: str,
    rule: str,
    category: str,
    left_text: str,
    right_text: str,
) -> None:
    preview = build_merge_preview(
        conflict_id="c-inelig",
        tier=tier,
        rule=rule,
        category=category,
        object_id="a",
        left_layer=1,
        left_text=left_text,
        right_layer=2,
        right_text=right_text,
    )
    assert preview.supported is False
    assert preview.reason


def test_detect_var_collisions() -> None:
    left_file = "@cost = 100\n@shared = 10\nb_1 = { cost = @cost upkeep = @shared }\n"
    left_block = "b_1 = { cost = @cost upkeep = @shared }"
    right_file = "@cost = 250\n@shared = 10\nb_1 = { cost = @cost upkeep = @shared }\n"
    right_block = "b_1 = { cost = @cost upkeep = @shared }"

    warnings = detect_var_collisions(left_file, left_block, right_file, right_block)
    assert len(warnings) == 1
    assert "@cost" in warnings[0]
    assert "100" in warnings[0]
    assert "250" in warnings[0]


def test_assemble_preserves_multiline_quoted_string_literals() -> None:
    left = 'b_str = {\n    cost = 100\n    desc = "line one\nline two"\n}'
    right = 'b_str = {\n    cost = 200\n    desc = "line one\nline two"\n}'
    preview = build_merge_preview(
        conflict_id="c-str",
        tier="object",
        rule="LIOS",
        category="common/buildings",
        object_id="b_str",
        left_layer=1,
        left_text=left,
        right_layer=2,
        right_text=right,
    )
    assert preview.supported is True
    assembled = assemble_merged_block(preview, {"cost": "left"}, category="common/buildings", object_id="b_str")
    assert 'desc = "line one\nline two"' in assembled
    assert '    line two"' not in assembled


def test_c1_smart_merge_preserves_if_else_order_and_comments() -> None:
    if_else_block = (
        "b_cond = {\n"
        "    if = { limit = { a = 1 } x = 1 }\n"
        "    else = { x = 2 }\n"
        "    if = { limit = { b = 1 } y = 1 }\n"
        "    else = { y = 2 }\n"
        "}"
    )
    p_else = build_merge_preview(
        conflict_id="c-else",
        tier="object",
        rule="LIOS",
        category="common/buildings",
        object_id="b_cond",
        left_layer=1,
        left_text=if_else_block,
        right_layer=2,
        right_text=if_else_block,
    )
    assert p_else.supported is True
    assert p_else.summary["conflicts"] == 0
    merged_else = p_else.default_merged_text
    assert (
        merged_else.index("a = 1")
        < merged_else.index("x = 2")
        < merged_else.index("b = 1")
        < merged_else.index("y = 2")
    )

    comment_block = (
        "b_cmt = {\n"
        "    # leading note\n"
        "    cost = 5 # important note\n"
        "}"
    )
    p_cmt = build_merge_preview(
        conflict_id="c-cmt",
        tier="object",
        rule="LIOS",
        category="common/buildings",
        object_id="b_cmt",
        left_layer=1,
        left_text=comment_block,
        right_layer=2,
        right_text="b_cmt = {\n    cost = 5\n}",
    )
    assert p_cmt.supported is True
    assert p_cmt.summary["conflicts"] == 0
    assert "# leading note" in p_cmt.default_merged_text
    assert "# important note" in p_cmt.default_merged_text

    # 3-way merge where right edits an if/else_if/else chain while left edits cost
    base_3way = (
        "b_3way = {\n"
        "    cost = 100\n"
        "    if = { limit = { a = 1 } x = 1 }\n"
        "    else_if = { limit = { a = 2 } x = 2 }\n"
        "    else = { x = 3 }\n"
        "}"
    )
    left_3way = (
        "b_3way = {\n"
        "    cost = 200\n"
        "    if = { limit = { a = 1 } x = 1 }\n"
        "    else_if = { limit = { a = 2 } x = 2 }\n"
        "    else = { x = 3 }\n"
        "}"
    )
    right_3way = (
        "b_3way = {\n"
        "    cost = 100\n"
        "    if = { limit = { a = 1 } x = 1 }\n"
        "    else_if = { limit = { a = 2 } x = 99 }\n"
        "    else = { x = 3 }\n"
        "}"
    )
    p_3way = build_merge_preview(
        conflict_id="c-3way-else",
        tier="object",
        rule="LIOS",
        category="common/buildings",
        object_id="b_3way",
        base_layer=0,
        base_text=base_3way,
        left_layer=1,
        left_text=left_3way,
        right_layer=2,
        right_text=right_3way,
    )
    assert p_3way.supported is True
    assert p_3way.summary["conflicts"] == 0
    assert "cost = 200" in p_3way.default_merged_text
    assert "x = 99" in p_3way.default_merged_text
    assert (
        p_3way.default_merged_text.index("if = {")
        < p_3way.default_merged_text.index("else_if = {")
        < p_3way.default_merged_text.index("else = {")
    )


def test_n2_refuses_interleaved_repeated_keys_and_n8_preserves_right_and_trailing_comments() -> None:
    # N2: interleaved effect sequence (set_country_flag ... if ... remove_country_flag ... set_country_flag)
    effect_block = (
        "on_event_effect = {\n"
        "    set_country_flag = a\n"
        "    if = { limit = { has_country_flag = a } log = \"ok\" }\n"
        "    remove_country_flag = a\n"
        "    set_country_flag = b\n"
        "}"
    )
    p_interleaved = build_merge_preview(
        conflict_id="c-n2-effects",
        tier="object",
        rule="LIOS",
        category="common/scripted_effects",
        object_id="on_event_effect",
        left_layer=1,
        left_text=effect_block,
        right_layer=2,
        right_text=effect_block,
    )
    assert p_interleaved.supported is False
    assert p_interleaved.reason is not None
    assert "set_country_flag" in p_interleaved.reason

    # N2 variation: interleaved triggered_planet_modifier separated by potential
    interleaved_tpm = (
        "building_x = {\n"
        "    triggered_planet_modifier = { potential = { always = yes } planet_amenities_add = 2 }\n"
        "    potential = { exists = owner }\n"
        "    triggered_planet_modifier = { potential = { always = yes } planet_stability_add = 5 }\n"
        "}"
    )
    p_tpm = build_merge_preview(
        conflict_id="c-n2-tpm",
        tier="object",
        rule="LIOS",
        category="common/buildings",
        object_id="building_x",
        left_layer=1,
        left_text="building_x = { potential = { exists = owner } }",
        right_layer=2,
        right_text=interleaved_tpm,
    )
    assert p_tpm.supported is False
    assert "triggered_planet_modifier" in (p_tpm.reason or "")

    # N8: right-only comment on agreed field + trailing standalone comments before closing '}'
    left_n8 = (
        "b_n8 = {\n"
        "    cost = 100\n"
        "    # left footer note\n"
        "}"
    )
    right_n8 = (
        "b_n8 = {\n"
        "    # right leading note\n"
        "    cost = 100 # right inline note\n"
        "    # right footer note\n"
        "}"
    )
    p_n8 = build_merge_preview(
        conflict_id="c-n8",
        tier="object",
        rule="LIOS",
        category="common/buildings",
        object_id="b_n8",
        left_layer=1,
        left_text=left_n8,
        right_layer=2,
        right_text=right_n8,
    )
    assert p_n8.supported is True
    assert "# right leading note" in p_n8.default_merged_text
    assert "# right inline note" in p_n8.default_merged_text
    assert "# left footer note" in p_n8.default_merged_text
    assert "# right footer note" in p_n8.default_merged_text


def test_smart_merge_rejects_truncation_folder_and_rule() -> None:
    for rule, category in (
        ("FIOS", "common/solar_system_initializers"),
        ("FIOS_TRUNCATE", "common/solar_system_initializers"),
        ("FIOS_TRUNCATE", "common/buildings"),
    ):
        preview = build_merge_preview(
            conflict_id="c-trunc",
            tier="object",
            rule=rule,
            category=category,
            object_id="sys_1",
            left_layer=1,
            left_text="sys_1 = { class = rl_standard_stars }",
            right_layer=2,
            right_text="sys_1 = { class = sc_black_hole }",
        )
        assert preview.supported is False
        assert preview.reason == TRUNCATION_BLOCK_REASON


