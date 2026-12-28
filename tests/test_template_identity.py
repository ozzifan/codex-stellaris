"""Object identity in folders whose top-level blocks are named after their type."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stellaris_codex.formats.clausewitz import (
    TEMPLATE_IDENTITY_FIELDS,
    UNIDENTIFIED_BLOCKS_NOTE,
    extract_clausewitz_objects,
)
from stellaris_codex.index.cache import build_or_load_layer_manifest
from stellaris_codex.index.resolver import VfsLayerInput, _conflict_id, resolve_world_index
from stellaris_codex.patch.materializer import PatchEntry, choose_target_filename
from stellaris_codex.patch.smart_merge import assemble_merged_block, build_merge_preview
from stellaris_codex.patch.workspace import PatchWorkspace
from stellaris_codex.playsets.triage import PlaysetTriageStore, compute_conflict_fingerprint
from stellaris_codex.validate.baseline import audit_baseline
from stellaris_codex.validate.rules import make_evidence_hash

COMPONENTS = "common/component_templates"
CASES = [
    (folder, block_type, field)
    for folder, (block_types, field) in TEMPLATE_IDENTITY_FIELDS.items()
    for block_type in (sorted(block_types) if block_types is not None else ["defined_text"])
]


def test_identity_table_matches_spec() -> None:
    assert TEMPLATE_IDENTITY_FIELDS["common/scripted_loc"] == (None, "name")
    assert CASES == [
        (COMPONENTS, "strike_craft_component_template", "key"),
        (COMPONENTS, "utility_component_template", "key"),
        (COMPONENTS, "weapon_component_template", "key"),
        ("common/component_sets", "component_set", "key"),
        ("common/section_templates", "ship_section_template", "key"),
        ("common/message_types", "message_type", "key"),
        ("common/special_projects", "special_project", "key"),
        ("common/global_ship_designs", "ship_design", "name"),
        ("common/ship_behaviors", "ship_behavior", "name"),
        ("common/scripted_loc", "defined_text", "name"),
        ("common/ambient_objects", "ambient_object", "name"),
        ("common/random_names", "defined_text", "key"),
    ]


@pytest.mark.parametrize(("folder", "block_type", "field"), CASES)
def test_object_id_comes_from_identity_field(folder: str, block_type: str, field: str) -> None:
    text = (
        f'{block_type} = {{\n\tnested = {{ {field} = WRONG }}\n\t{field.upper()} = "Id_1"\n}}\n'
        f"{block_type} = {{ {field} = Id_2 }}\n"
    )
    objs, warnings = extract_clausewitz_objects(text, f"{folder}/sub/a.txt")
    assert [(o.object_id, o.kind, o.start_line, o.end_line) for o in objs] == [
        ("Id_1", block_type, 1, 4),
        ("Id_2", block_type, 5, 5),
    ]
    assert warnings == []


def test_scripted_loc_indexes_live_misspelled_blocks_by_name() -> None:
    text = (
        "defined_text = { name = ValidFunc }\n"
        "define_text = { name = LiveTypoOne }\n"
        "defined_txt = { name = LiveTypoTwo }\n"
        "GetDatabankNomadsDlc = { name = LiveTypoThree }\n"
        "define_text = { text = { localization_key = no_name } }\n"
    )
    objs, warnings = extract_clausewitz_objects(text, "common/scripted_loc/00_loc.txt")
    assert [(o.object_id, o.kind) for o in objs] == [
        ("ValidFunc", "defined_text"),
        ("LiveTypoOne", "define_text"),
        ("LiveTypoTwo", "defined_txt"),
        ("LiveTypoThree", "GetDatabankNomadsDlc"),
    ]
    assert warnings == [
        f"common/scripted_loc/00_loc.txt: {UNIDENTIFIED_BLOCKS_NOTE} 1 missing identity (first at line 5)"
    ]


def test_unidentified_blocks_are_skipped_with_one_note() -> None:
    text = (
        'weapon_component_template = { key = "A" }\n'
        "weapon_component_template = { inline_script = { script = x } }\n"
        'utility_component_template = { key = "" }\n'
        "define_text = { key = B }\n"
        "odd_color = rgb { 1 2 3 }\n"
    )
    objs, warnings = extract_clausewitz_objects(text, f"{COMPONENTS}/a.txt")
    assert [o.object_id for o in objs] == ["A"]
    assert warnings == [
        f"{COMPONENTS}/a.txt: {UNIDENTIFIED_BLOCKS_NOTE} 2 missing identity, 1 unlisted type `define_text` (first at line 2)"
    ]


def test_color_blocks_excluded_from_skip_notes() -> None:
    color_first = (
        "odd_color = rgb { 1 2 3 }\n"
        "weapon_component_template = { inline_script = { script = x } }\n"
    )
    objs, warnings = extract_clausewitz_objects(color_first, f"{COMPONENTS}/a.txt")
    assert objs == []
    assert warnings == [
        f"{COMPONENTS}/a.txt: {UNIDENTIFIED_BLOCKS_NOTE} 1 missing identity (first at line 2)"
    ]

    color_only = "odd_color = hsv { 0.1 0.2 0.3 }\n"
    objs_only, warnings_only = extract_clausewitz_objects(color_only, f"{COMPONENTS}/b.txt")
    assert objs_only == []
    assert warnings_only == []


def test_special_project_uppercase_key() -> None:
    text = 'special_project = {\n\tKEY = "MY_SPECIAL_PROJECT"\n\tcost = 100\n}\n'
    objs, warnings = extract_clausewitz_objects(text, "common/special_projects/00_projects.txt")
    assert [(o.object_id, o.kind) for o in objs] == [("MY_SPECIAL_PROJECT", "special_project")]
    assert warnings == []


def test_top_level_inline_script_is_skipped_silently() -> None:
    text = "inline_script = { script = x }\nmessage_type = { key = M }\n"
    objs, warnings = extract_clausewitz_objects(text, "common/message_types/a.txt")
    assert [o.object_id for o in objs] == ["M"]
    assert warnings == []


def test_event_id_and_defines_keep_existing_behavior() -> None:
    ev_objs, ev_warnings = extract_clausewitz_objects("country_event = { ID = a.1 }\n", "events/a.txt")
    assert ev_objs == []
    assert len(ev_warnings) == 1

    ev_ok, ev_ok_warnings = extract_clausewitz_objects(
        'country_event = {\n\tid = "ns.1"\n}\n', "events/a.txt"
    )
    assert [(o.object_id, o.kind) for o in ev_ok] == [("ns.1", "country_event")]
    assert ev_ok_warnings == []

    def_objs, def_warnings = extract_clausewitz_objects(
        "NGameplay = {\n\tBASE_ENV_SPEED = 10\n}\n", "common/defines/00_defines.txt"
    )
    assert [(o.object_id, o.kind) for o in def_objs] == [("NGameplay.BASE_ENV_SPEED", "NGameplay")]
    assert def_warnings == []


def _layer(tmp_path: Path, name: str, idx: int, filename: str, text: str) -> VfsLayerInput:
    root = tmp_path / name
    path = root / COMPONENTS / filename
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    manifest, _ = build_or_load_layer_manifest(tmp_path / ".cache", name, root, None)
    return VfsLayerInput(idx, name, name, root, None, (), manifest)


def test_resolver_tracks_each_template_by_key(tmp_path: Path) -> None:
    vanilla = _layer(
        tmp_path,
        "vanilla",
        0,
        "00_v.txt",
        "weapon_component_template = { key = A size = small }\nweapon_component_template = { key = B }\n",
    )
    mod = _layer(
        tmp_path,
        "mod",
        1,
        "!!_m.txt",
        "weapon_component_template = { key = A size = large }\nweapon_component_template = { key = NEW }\n",
    )
    index = resolve_world_index([vanilla, mod], compat_version="4.6")
    assert [(c.key, c.rule, c.scope, c.winner_layer) for c in index.conflicts] == [
        ("A", "FIOS", "vanilla_override", 1)
    ]
    assert set(index.winning_objects) == {(COMPONENTS, "A"), (COMPONENTS, "B"), (COMPONENTS, "NEW")}


def test_old_cache_version_is_rebuilt(tmp_path: Path) -> None:
    text = (
        "weapon_component_template = { key = A }\n"
        "weapon_component_template = { inline_script = { script = x } }\n"
    )
    layer = _layer(tmp_path, "mod", 1, "a.txt", text)
    cache_file = next((tmp_path / ".cache").glob("*.json"))
    data = json.loads(cache_file.read_text(encoding="utf-8"))
    data["cache_version"] = 5
    for item in data["files"].values():
        item["warnings"] = [
            f"{COMPONENTS}/a.txt: 1 block(s) not indexed: missing readable identity or unlisted block type (first at line 2)"
        ]
    cache_file.write_text(json.dumps(data), encoding="utf-8")
    manifest, _ = build_or_load_layer_manifest(tmp_path / ".cache", "mod", layer.root_path, None)
    assert [o.object_id for f in manifest.files.values() for o in f.objects] == ["A"]
    assert [w for f in manifest.files.values() for w in f.warnings] == [
        f"{COMPONENTS}/a.txt: {UNIDENTIFIED_BLOCKS_NOTE} 1 missing identity (first at line 2)"
    ]


def test_vanilla_wins_fios_excludes_identical_copies(tmp_path: Path) -> None:
    vanilla_text = (
        "weapon_component_template = { key = A size = small }\n"
        "weapon_component_template = { key = B size = small }\n"
    )
    mixed_mod_text = (
        "weapon_component_template = { key = A size = small }\n"
        "weapon_component_template = { key = B size = large }\n"
    )
    vanilla = _layer(tmp_path / "mixed", "vanilla", 0, "00_v.txt", vanilla_text)
    mod_mixed = _layer(tmp_path / "mixed", "mod_mixed", 1, "zz_m.txt", mixed_mod_text)
    idx_mixed = resolve_world_index([vanilla, mod_mixed], compat_version="4.6")
    report_mixed, _ = audit_baseline(
        None,
        idx_mixed,
        {},
        {},
        None,
        None,
        include_error_log=False,
    )
    fios_findings = [f for f in report_mixed.findings if f.code == "vanilla_wins_fios"]
    assert len(fios_findings) == 1
    assert fios_findings[0].evidence_hash == make_evidence_hash(
        "vanilla_wins_fios", "mod_mixed", ["B"]
    )

    ident_vanilla = _layer(tmp_path / "ident", "vanilla", 0, "00_v.txt", vanilla_text)
    ident_mod = _layer(
        tmp_path / "ident",
        "mod_ident",
        1,
        "zz_m.txt",
        "weapon_component_template = { key = A size = small }\n",
    )
    idx_ident = resolve_world_index([ident_vanilla, ident_mod], compat_version="4.6")
    report_ident, _ = audit_baseline(
        None,
        idx_ident,
        {},
        {},
        None,
        None,
        include_error_log=False,
    )
    assert [f for f in report_ident.findings if f.code == "vanilla_wins_fios"] == []


def test_collapsed_row_triage_and_patch_entry_do_not_match_per_template(tmp_path: Path) -> None:
    vanilla = _layer(
        tmp_path,
        "vanilla",
        0,
        "00_v.txt",
        "weapon_component_template = { key = MISSILE_1 size = small }\n",
    )
    mod = _layer(
        tmp_path,
        "mod",
        1,
        "!!_m.txt",
        "weapon_component_template = { key = MISSILE_1 size = large }\n",
    )
    index = resolve_world_index([vanilla, mod], compat_version="4.6")
    conflict = next(c for c in index.conflicts if c.key == "MISSILE_1")

    # Collapsed-row fingerprint does not match the per-template MISSILE_1 conflict.
    from dataclasses import replace

    collapsed_conflict = replace(
        conflict,
        conflict_id=_conflict_id("object", COMPONENTS, "weapon_component_template"),
        key="weapon_component_template",
    )
    layer_reg_map = {layer.layer_index: layer.registry_id for layer in index.layers}
    collapsed_fp = compute_conflict_fingerprint(collapsed_conflict, layer_reg_map)
    new_fp = compute_conflict_fingerprint(conflict, layer_reg_map)

    triage = PlaysetTriageStore(tmp_path / "playsets")
    triage.accept_conflicts("test-playset", {collapsed_fp: {"note": "old collapsed row"}})
    accepted = triage.accepted_conflicts_map("test-playset")
    assert collapsed_fp in accepted
    assert new_fp not in accepted

    # Collapsed-row patch entry conflict_id does not match the per-template conflict_id.
    ws = PatchWorkspace(tmp_path / "patches")
    ws.create_patch("Old Patch", slug="old-patch")
    ws.upsert_entry(
        "old-patch",
        PatchEntry(
            entry_id="old-entry",
            tier="object",
            category=COMPONENTS,
            key="weapon_component_template",
            rule="FIOS",
            conflict_id=collapsed_conflict.conflict_id,
            target_filename="!_old.txt",
            content="weapon_component_template = { key = MISSILE_1 size = large }\n",
        ),
    )
    patched_map = ws.resolve_patched_conflicts()
    assert patched_map.get(conflict.conflict_id, []) == []


def _preview(right_key: str, category: str = COMPONENTS):
    block = 'weapon_component_template = {{\n\t{field} = "MISSILE_1"\n\tsize = {size}\n}}\n'
    return build_merge_preview(
        conflict_id="c1",
        tier="object",
        rule="FIOS",
        category=category,
        object_id="MISSILE_1",
        left_layer=1,
        right_layer=2,
        left_text=block.format(field="key", size="small"),
        right_text=block.format(field=right_key, size="large"),
    )


@pytest.mark.parametrize("right_key", ["key", "KEY"])
def test_smart_merge_accepts_keyed_template(right_key: str) -> None:
    preview = _preview(right_key)
    assert preview.supported is True, preview.reason
    objs, _ = extract_clausewitz_objects(preview.default_merged_text, f"{COMPONENTS}/a.txt")
    assert [o.object_id for o in objs] == ["MISSILE_1"]


def test_smart_merge_refuses_dropping_the_identity_field() -> None:
    with pytest.raises(ValueError):
        assemble_merged_block(_preview("key"), {"key": "omit"}, category=COMPONENTS, object_id="MISSILE_1")


def test_patch_builder_picks_fios_filename_for_keyed_template() -> None:
    competing = [
        "!!_ethic_rebuild_weapon_missiles.txt",
        "000_SFT_00_weapons_missiles.txt",
        "00_weapons_missiles.txt",
    ]
    chosen = choose_target_filename(
        rule="FIOS",
        category=COMPONENTS,
        slug="my_patch",
        existing_basenames=competing,
        source_relpath=f"{COMPONENTS}/00_weapons_missiles.txt",
    )
    assert chosen.startswith("!")
    assert all(chosen < other for other in competing)
