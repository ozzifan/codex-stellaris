"""Object identity for `random_list` blocks inside `common/planet_classes`."""

from __future__ import annotations

from pathlib import Path

from stellaris_codex.formats.clausewitz import (
    UNIDENTIFIED_BLOCKS_NOTE,
    extract_clausewitz_objects,
)
from stellaris_codex.index.cache import build_or_load_layer_manifest
from stellaris_codex.index.resolver import VfsLayerInput, resolve_world_index
from stellaris_codex.patch.smart_merge import build_merge_preview

PLANET_CLASSES = "common/planet_classes"


def _layer(tmp_path: Path, name: str, idx: int, filename: str, text: str) -> VfsLayerInput:
    root = tmp_path / name
    path = root / PLANET_CLASSES / filename
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    manifest, _ = build_or_load_layer_manifest(tmp_path / ".cache", name, root, None)
    return VfsLayerInput(idx, name, name, root, None, (), manifest)


def test_planet_classes_random_list_identity_and_pc_entries() -> None:
    text = (
        'pc_continental = {\n\tentity = "continental_planet"\n\tclimate = wet\n}\n'
        'random_list = {\n\tname = "rl_habitable_planets"\n\tplanets = { "pc_continental" }\n}\n'
        'random_list = {\n\tplans = { nested = { name = "nested_ignored" } }\n}\n'
    )
    objs, warnings = extract_clausewitz_objects(text, f"{PLANET_CLASSES}/00_planet_classes.txt")
    assert [(o.object_id, o.kind, o.start_line, o.end_line) for o in objs] == [
        ("pc_continental", "entry", 1, 4),
        ("rl_habitable_planets", "random_list", 5, 8),
    ]
    assert warnings == [
        f"{PLANET_CLASSES}/00_planet_classes.txt: {UNIDENTIFIED_BLOCKS_NOTE} 1 missing identity (first at line 9)"
    ]


def test_resolver_distinguishes_planet_class_random_lists_by_name(tmp_path: Path) -> None:
    vanilla = _layer(
        tmp_path,
        "vanilla",
        0,
        "00_planet_classes.txt",
        (
            'random_list = {\n\tname = "rl_all_planets"\n\tplanets = { "pc_continental" }\n}\n'
            'random_list = {\n\tname = "rl_barren_planets"\n\tplanets = { "pc_barren" }\n}\n'
        ),
    )
    mod_override = _layer(
        tmp_path,
        "mod_override",
        1,
        "zz_override.txt",
        'random_list = {\n\tname = "rl_all_planets"\n\tplanets = { "pc_continental" "pc_ocean" }\n}\n',
    )
    mod_distinct = _layer(
        tmp_path,
        "mod_distinct",
        2,
        "zz_distinct.txt",
        'random_list = {\n\tname = "rl_mod_custom_planets"\n\tplanets = { "pc_mod_custom" }\n}\n',
    )

    index = resolve_world_index([vanilla, mod_override, mod_distinct], compat_version="4.6")
    assert [(c.key, c.rule, c.scope, c.winner_layer) for c in index.conflicts] == [
        ("rl_all_planets", "LIOS", "vanilla_override", 1)
    ]
    assert set(index.winning_objects) == {
        (PLANET_CLASSES, "rl_all_planets"),
        (PLANET_CLASSES, "rl_barren_planets"),
        (PLANET_CLASSES, "rl_mod_custom_planets"),
    }


def test_smart_merge_supports_planet_classes_random_list_and_pc_entry() -> None:
    left_rl = (
        'random_list = {\n\tname = "rl_all_planets"\n\tplanets = { "pc_continental" }\n}\n'
    )
    right_rl = (
        'random_list = {\n\tname = "rl_all_planets"\n\tplanets = { "pc_continental" "pc_ocean" }\n}\n'
    )
    rl_preview = build_merge_preview(
        conflict_id="c-rl",
        tier="object",
        rule="LIOS",
        category=PLANET_CLASSES,
        object_id="rl_all_planets",
        left_layer=1,
        right_layer=2,
        left_text=left_rl,
        right_text=right_rl,
    )
    assert rl_preview.supported is True, rl_preview.reason
    rl_objs, rl_warnings = extract_clausewitz_objects(
        rl_preview.default_merged_text, f"{PLANET_CLASSES}/merged.txt"
    )
    assert rl_warnings == []
    assert [(o.object_id, o.kind) for o in rl_objs] == [("rl_all_planets", "random_list")]

    left_pc = 'pc_continental = {\n\tentity = "continental_planet"\n\tclimate = wet\n}\n'
    right_pc = 'pc_continental = {\n\tentity = "continental_planet_hd"\n\tclimate = wet\n}\n'
    pc_preview = build_merge_preview(
        conflict_id="c-pc",
        tier="object",
        rule="LIOS",
        category=PLANET_CLASSES,
        object_id="pc_continental",
        left_layer=1,
        right_layer=2,
        left_text=left_pc,
        right_text=right_pc,
    )
    assert pc_preview.supported is True, pc_preview.reason
    pc_objs, pc_warnings = extract_clausewitz_objects(
        pc_preview.default_merged_text, f"{PLANET_CLASSES}/merged.txt"
    )
    assert pc_warnings == []
    assert [(o.object_id, o.kind) for o in pc_objs] == [("pc_continental", "entry")]
