from pathlib import Path

from stellaris_codex.formats.clausewitz import extract_clausewitz_objects
from stellaris_codex.formats.descriptor import discover_descriptors, parse_descriptor_file
from stellaris_codex.formats.localisation import parse_localisation_yml


def test_parse_descriptor_fields_and_replace_path(tmp_path: Path):
    mod_dir = tmp_path / "mod"
    mod_dir.mkdir()
    desc = mod_dir / "ugc_123.mod"
    desc.write_text(
        'name="Test Mod"\n'
        'path="C:/mods/test_mod"\n'
        'remote_file_id="123"\n'
        'picture="thumb.png"\n'
        'supported_version="v4.5.*"\n'
        'replace_path="common/buildings"\n'
        'dependencies={ "UI Overhaul" }\n'
        'tags={ "Balance" "Gameplay" }\n',
        encoding="utf-8",
    )
    parsed = parse_descriptor_file(desc, user_dir=tmp_path, compat_version="4.5")
    assert parsed.registry_id == "mod/ugc_123.mod"
    assert parsed.name == "Test Mod"
    assert parsed.remote_file_id == "123"
    assert parsed.picture == "thumb.png"
    assert parsed.replace_path == ["common/buildings"]
    assert parsed.dependencies == ["UI Overhaul"]
    assert parsed.tags == ["Balance", "Gameplay"]
    assert parsed.version_status == "compatible"


def test_discover_descriptors_and_relative_archive_warnings(tmp_path: Path):
    mod_dir = tmp_path / "mod"
    mod_dir.mkdir()
    (mod_dir / "a_missing.mod").write_text(
        'name="Missing Archive"\n'
        'archive="mod/missing.zip"\n'
        'supported_version="v4.x"\n',
        encoding="utf-8",
    )
    existing_zip = mod_dir / "present.zip"
    existing_zip.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    (mod_dir / "b_present.mod").write_text(
        'name="Present Archive"\n'
        'archive="mod/present.zip"\n'
        'replace_path="common/buildings/"\n'
        'replace_path="common/districts"\n',
        encoding="utf-8",
    )

    found = discover_descriptors(tmp_path, compat_version="4.5")
    assert [m.registry_id for m in found] == ["mod/a_missing.mod", "mod/b_present.mod"]
    assert found[0].version_status == "invalid"
    assert any("missing" in w.lower() for w in found[0].parse_warnings)
    assert found[1].archive == existing_zip
    assert found[1].replace_path == ["common/buildings", "common/districts"]
    assert found[1].parse_warnings == []


def test_clausewitz_events_defines_and_identical_hash():
    ev_text = '''namespace = mymod
# comment ignored in hash
country_event = {
    id = mymod.1
    title = "mymod.1.name"
}
inline_script = { script = something }
carrier_event = {
    id = mymod.2
}
'''
    objs, warns = extract_clausewitz_objects(ev_text, "events/mymod_events.txt")
    assert warns == []
    assert [o.object_id for o in objs] == ["mymod.1", "mymod.2"]
    assert objs[0].kind == "country_event"
    assert objs[1].kind == "carrier_event"

    a_objs, _ = extract_clausewitz_objects(
        "NGameplay = {\n  # c1\n  MAX_TRAITS = 5\n}\n",
        "common/defines/00_defines.txt",
    )
    b_objs, _ = extract_clausewitz_objects(
        "NGameplay = {\n\tMAX_TRAITS = 5 # c2\n}\n",
        "common/defines/00_defines.txt",
    )
    assert a_objs[0].object_id == "NGameplay.MAX_TRAITS"
    assert a_objs[0].kind == "NGameplay"
    assert a_objs[0].normalized_hash == b_objs[0].normalized_hash


def test_clausewitz_missing_event_id_emits_warning():
    ev_text = """country_event = {
    title = "no_id.name"
}
planet_event = {
    id = ok.1
}
"""
    objs, warns = extract_clausewitz_objects(ev_text, "events/broken.txt")
    assert [o.object_id for o in objs] == ["ok.1"]
    assert len(warns) == 1
    assert "id" in warns[0].lower()


def test_clausewitz_scripted_variables_scoping():
    text = "@cost = 100\nbuilding_lab = { cost = @cost }\n"
    b_objs, _ = extract_clausewitz_objects(text, "common/buildings/00_labs.txt")
    assert [o.object_id for o in b_objs] == ["building_lab"]

    sv_objs, _ = extract_clausewitz_objects(text, "common/scripted_variables/00_vars.txt")
    assert [o.object_id for o in sv_objs] == ["@cost", "building_lab"]
    assert sv_objs[0].kind == "scripted_variable"


def test_parse_localisation_yml_bom_and_version_tag():
    yml = '\ufeffl_english:\n tech_lasers:0 "Red Lasers"\n tech_shields "Shields" # trailing\n'
    objs, warns = parse_localisation_yml(yml, "localisation/english/name_lists/test_l_english.yml")
    assert warns == []
    assert [o.object_id for o in objs] == ["tech_lasers", "tech_shields"]
    assert all(o.kind == "loca" for o in objs)


def test_m1_descriptor_preserves_windows_backslashes(tmp_path: Path):
    mod_dir = tmp_path / "mod"
    mod_dir.mkdir()
    desc = mod_dir / "win_paths.mod"
    desc.write_text(
        'name="Backslash Test"\n'
        + r'path="C:\new\mods\test"' + "\n"
        + r'replace_path="common\buildings"' + "\n",
        encoding="utf-8",
    )
    parsed = parse_descriptor_file(desc, user_dir=tmp_path)
    assert parsed.path == Path("C:/new/mods/test")
    assert parsed.replace_path == ["common/buildings"]

    # N11: UNC paths, trailing backslash before closing quote (with comment), and escaped quotes inside name
    unc_desc = mod_dir / "unc_trailing.mod"
    unc_desc.write_text(
        'name="Mod \\"Alpha\\""\n'
        + r'path="\\server\share\mod"' + "\n"
        + r'archive="C:\mods\trailing\" # trailing slash comment' + "\n"
        + 'version="1.2.3"\n',
        encoding="utf-8",
    )
    parsed_unc = parse_descriptor_file(unc_desc, user_dir=tmp_path)
    assert parsed_unc.name == 'Mod "Alpha"'
    assert str(parsed_unc.path).replace("/", "\\").startswith("\\\\server\\share\\mod")
    assert parsed_unc.archive == Path("C:/mods/trailing")
    assert parsed_unc.version == "1.2.3"
    assert not any("unterminated" in w.lower() for w in parsed_unc.parse_warnings)



def test_descriptor_text_fields_keep_escaped_quotes_before_hash(tmp_path: Path):
    """R1: an escaped quote followed by '#' inside a name must not end the string."""
    desc = tmp_path / "hash.mod"
    desc.write_text(
        r'name="Top \"#1\" Edition"' + "\n" + 'version="1.0"\n',
        encoding="utf-8",
    )
    parsed = parse_descriptor_file(desc, user_dir=tmp_path)
    assert parsed.name == 'Top "#1" Edition'
    assert parsed.version == "1.0"
    assert not any("unterminated" in w.lower() for w in parsed.parse_warnings)


def test_descriptor_unc_rule_only_applies_to_path_fields(tmp_path: Path):
    """R3: a text value starting with a double backslash is unescaped normally; paths stay literal."""
    desc = tmp_path / "unc.mod"
    desc.write_text(
        r'name="\\o/ yay"' + "\n"
        + r'path="C:\mods\x\" version="2.0"' + "\n"
        + r'replace_path = { "common\buildings" "events\" }' + "\n",
        encoding="utf-8",
    )
    parsed = parse_descriptor_file(desc, user_dir=tmp_path)
    assert parsed.name == r"\o/ yay"
    assert parsed.path == Path("C:/mods/x")
    assert parsed.version == "2.0"
    assert parsed.replace_path == ["common/buildings", "events"]
    assert not any("unterminated" in w.lower() for w in parsed.parse_warnings)


def test_descriptor_unc_path_collapses_doubled_separators(tmp_path: Path):
    desc = tmp_path / "unc2.mod"
    desc.write_text('name="U"\n' + r'path="\\nas\\share\\mod"' + "\n", encoding="utf-8")
    parsed = parse_descriptor_file(desc, user_dir=tmp_path)
    assert str(parsed.path).replace("/", "\\") == r"\\nas\share\mod"


def test_clausewitz_multiline_inline_math_and_comments():
    text = (
        "building_a = {\n"
        "    inline_script = {\n"
        "        script = jobs/test\n"
        "        AMOUNT = @[\n"
        "            base_rural_district_jobs # comment with ] and }\n"
        "            + 1\n"
        "        ]\n"
        "    }\n"
        "}\n"
        "building_b = {\n"
        "    cost = 100\n"
        "}\n"
    )
    objs, warns = extract_clausewitz_objects(text, "common/buildings/00_math.txt")
    assert warns == []
    assert [o.object_id for o in objs] == ["building_a", "building_b"]
    assert objs[0].start_line == 1
    assert objs[0].end_line == 9
    assert objs[1].start_line == 10
    assert objs[1].end_line == 12


def test_clausewitz_unterminated_multiline_inline_math_stops_at_braces_and_eof():
    for snippet in (
        "a = {\n    x = @[\n        1\n}\nb = {\n    y = 2\n}\n",
        "a = {\n    x = @[\n        1\n    inner = {\n        z = 3\n    }\n}\n",
        "a = {\n    x = @[\n        1\n",
    ):
        _objs, warns = extract_clausewitz_objects(snippet, "common/buildings/00_bad.txt")
        assert any("Unterminated inline math '@['" in w for w in warns)


def test_clausewitz_unclosed_inline_math_stops_before_next_field():
    text = "country_event = {\n\tx = @[ 1 + 2\n\tid = foo.1\n}\n"
    objs, warns = extract_clausewitz_objects(text, "events/broken_math.txt")
    assert [o.object_id for o in objs] == ["foo.1"]
    assert objs[0].kind == "country_event"
    assert any("Unterminated inline math '@['" in w for w in warns)
