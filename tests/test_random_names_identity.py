"""Name lists are identified by `key`; `*_name_format` blocks have no identity."""

from stellaris_codex.formats.clausewitz import extract_clausewitz_objects

NAMES = """federation_name_parts_list = {
\tkey = "my_names_1"
\tparts = { Red = 1 }
}
federation_name_parts_list = {
\tkey = "my_names_2"
\tparts = { Union = 1 }
}
federation_name_format = {
\trandom_weight = { factor = 1 }
\tformat = "{<my_names_1> {<my_names_2>}}"
}
"""


def test_name_lists_are_identified_by_key_and_formats_are_skipped_quietly() -> None:
    objects, warnings = extract_clausewitz_objects(NAMES, "common/random_names/my_names.txt")
    assert [o.object_id for o in objects] == ["my_names_1", "my_names_2"]
    assert warnings == []


def test_random_names_base_keeps_the_block_name() -> None:
    text = 'black_hole_names = {\n\t"Demons_Maw"\n}\n'
    objects, warnings = extract_clausewitz_objects(text, "common/random_names/base/my_names.txt")
    assert [o.object_id for o in objects] == ["black_hole_names"]
    assert warnings == []


def test_name_list_without_key_is_reported() -> None:
    text = "war_name_parts_list = {\n\tparts = { War = 1 }\n}\n"
    objects, warnings = extract_clausewitz_objects(text, "common/random_names/my_names.txt")
    assert objects == []
    assert len(warnings) == 1 and "1 missing identity" in warnings[0]
