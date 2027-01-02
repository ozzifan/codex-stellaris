from __future__ import annotations

import os
import zipfile
from pathlib import Path

import pytest

from stellaris_codex.index.cache import LayerManifest, parse_manifest_file_objects
from stellaris_codex.index.resolver import resolve_world_index
from stellaris_codex.index.vfs import VfsLayerInput
from stellaris_codex.model.types import FileEntry, ModDescriptor, ObjectDef, Playset, PlaysetItem
from stellaris_codex.playsets.save_content import (
    ALL_SAVE_CATEGORIES,
    MAX_GAMESTATE_BYTES,
    PRIMARY_CATEGORIES,
    SAVE_CONTENT_CAVEAT,
    SHIP_DESIGN_CATEGORIES,
    ModSaveUsage,
    SaveContentCategory,
    SaveContentMatch,
    SaveTokenCache,
    collect_dlc_vanilla_ids,
    compute_playset_save_usage,
    extract_save_tokens,
    find_disabled_save_mods,
    is_matchable_object_id,
    select_default_save,
)
from stellaris_codex.playsets.saves import CampaignRecord, CampaignRecordsData, SaveMeta


def _write_gamestate_sav(sav_path: Path, gamestate: bytes | str | None, *, extra_entry: str | None = None) -> Path:
    sav_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(sav_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("meta", "name=\"Test Empire\"\n")
        if gamestate is not None:
            data = gamestate.encode("utf-8") if isinstance(gamestate, str) else gamestate
            zf.writestr("gamestate", data)
        if extra_entry is not None:
            zf.writestr(extra_entry, "dummy=yes\n")
    return sav_path


def test_constants_and_is_matchable_object_id() -> None:
    assert MAX_GAMESTATE_BYTES == 512 * 1024 * 1024
    assert "not checked" in SAVE_CONTENT_CAVEAT
    assert "Zero matches does not mean a mod can be safely removed mid-campaign." in SAVE_CONTENT_CAVEAT
    assert len(PRIMARY_CATEGORIES) == 23
    assert "common/leader_traits" in PRIMARY_CATEGORIES
    assert "common/technology" not in ALL_SAVE_CATEGORIES
    assert "common/static_modifiers" not in ALL_SAVE_CATEGORIES
    assert set(SHIP_DESIGN_CATEGORIES) == {"common/ship_sizes", "common/component_templates"}
    assert len(ALL_SAVE_CATEGORIES) == 25

    assert is_matchable_object_id("civic_foo")
    assert is_matchable_object_id("02_siphon_pilot")
    assert not is_matchable_object_id("ab")
    assert not is_matchable_object_id("12345")
    assert not is_matchable_object_id("bad id")


def test_possessive_regex_digit_prefix_quoted_keys_and_hash_in_names(tmp_path: Path) -> None:
    sav_path = _write_gamestate_sav(
        tmp_path / "tokens.sav",
        (
            'building=1\n'
            'building = 2\n'
            '"civic_foo"=3\n'
            '"civic_foo" = 4\n'
            '02_siphon_pilot=5\n'
            'count=12345\n'
            'selected="civic_val"\n'
            'civic=civic_bar\n'
            'job=02_siphon_pilot\n'
            'civics={ civic_baz }\n'
            'name="Fleet #1" civic="civic_after_hash"\n'
        ),
    )

    tokens = extract_save_tokens(sav_path)

    assert "building" not in tokens
    assert "buildin" not in tokens
    assert "civic_foo" not in tokens
    assert "12345" not in tokens
    assert "civic_val" in tokens
    assert "civic_bar" in tokens
    assert "02_siphon_pilot" in tokens
    assert "civic_baz" in tokens
    assert "civic_after_hash" in tokens


def test_chunk_boundary_splits_and_4096_peel_cutoff(tmp_path: Path) -> None:
    # With chunk_size=16, arrange splits right in the middle of a value ID,
    # right before '=' on a bare key, and right before '"=' / '=' on a quoted key.
    # Line 1: 8 bytes prefix + split value ID across byte 16
    # Line 2: pad so 'building' ends exactly at byte 32 and '=1' starts chunk 3
    # Line 3: pad so '"civic_q1"' ends right before '=' or '"=' across a chunk boundary
    chunk1 = b'x=1 val=civic_sp'  # 16 bytes -> splits 'civic_split_id'
    chunk2 = b'lit_id  building'  # 16 bytes -> 'building' ends at 32, '=' next
    chunk3 = b'=9 a="civic_qkey'  # 16 bytes -> '"civic_qkey' split before '"='
    chunk4 = b'"=7 "civic_qval"'  # 16 bytes -> '"civic_qval"' ends at 64, '=8' or ' ' next
    chunk5 = b' = 1 "ok_val" x '  # Wait: '"civic_qval" = 1' should be rejected as quoted key!
    payload_small = chunk1 + chunk2 + chunk3 + chunk4 + chunk5

    sav_small = _write_gamestate_sav(tmp_path / "small_chunks.sav", payload_small)
    tokens_small = extract_save_tokens(sav_small, chunk_size=16)

    assert "civic_split_id" in tokens_small
    assert "civic_sp" not in tokens_small
    assert "lit_id" not in tokens_small
    assert "building" not in tokens_small
    assert "buildin" not in tokens_small
    assert "civic_qkey" not in tokens_small
    assert "civic_qval" not in tokens_small
    assert "ok_val" in tokens_small

    # Also test splitting right before '"=' when quote is in chunk N and '=' is in chunk N+1
    # 16 bytes: b'k="split_qkey2" ' -> wait: put quote at byte 15: b'kkk="split_q2"' (14 bytes) -> pad
    split_quote_eq = b'aa="split_qkey2"' + b'=1 val="kept_id"'
    assert len(b'aa="split_qkey2"') == 16
    sav_quote_eq = _write_gamestate_sav(tmp_path / "split_quote_eq.sav", split_quote_eq)
    tokens_qe = extract_save_tokens(sav_quote_eq, chunk_size=16)
    assert "split_qkey2" not in tokens_qe
    assert "kept_id" in tokens_qe

    # Trailing token/whitespace run longer than 4096 bytes crossing the 5000-byte chunk boundary
    long_val = "long_val_" + ("a" * 4300)
    long_key = "long_key_" + ("b" * 4300)
    # Chunk 1 (5000 bytes): 750 bytes prefix + 4250 bytes of long_val (remaining 59 bytes in chunk 2)
    prefix = b"x=1 " + (b" " * 746)
    assert len(prefix) == 750
    long_val_bytes = long_val.encode("ascii")
    # Put 4250 bytes of long_val in chunk 1 (crossing len(buf)-4096 = 904), rest in chunk 2
    payload_long = prefix + long_val_bytes + b" " + long_key.encode("ascii") + b"=1\n"
    sav_long = _write_gamestate_sav(tmp_path / "long_peel.sav", payload_long)
    tokens_long = extract_save_tokens(sav_long, chunk_size=5000)

    assert long_val in tokens_long
    assert long_val[:4250] not in tokens_long
    assert long_key not in tokens_long


def test_corrupt_missing_empty_and_oversized_gamestate(tmp_path: Path) -> None:
    cache = SaveTokenCache(max_entries=4)

    # Missing file -> FileNotFoundError
    with pytest.raises(FileNotFoundError):
        cache.get_or_scan(tmp_path / "missing.sav")
    assert len(cache) == 0

    # Bad zip bytes -> ValueError
    bad_zip = tmp_path / "bad.sav"
    bad_zip.write_bytes(b"not a zip file at all")
    with pytest.raises(ValueError):
        cache.get_or_scan(bad_zip)
    assert len(cache) == 0

    # Valid zip with corrupted deflate gamestate payload after header -> ValueError
    corrupt_deflate = tmp_path / "corrupt_deflate.sav"
    payload = ("civic_test_token=yes\n" * 200).encode("utf-8")
    _write_gamestate_sav(corrupt_deflate, payload)
    raw_zip = bytearray(corrupt_deflate.read_bytes())
    with zipfile.ZipFile(corrupt_deflate, "r") as zf:
        info = zf.getinfo("gamestate")
        # Local header is at info.header_offset; corrupt bytes inside the compressed stream
        stream_start = info.header_offset + 30 + len(info.filename.encode("utf-8"))
        for idx in range(stream_start + 4, stream_start + min(24, info.compress_size)):
            raw_zip[idx] ^= 0xFF
    corrupt_deflate.write_bytes(bytes(raw_zip))
    with pytest.raises(ValueError):
        cache.get_or_scan(corrupt_deflate)
    assert len(cache) == 0

    # Missing gamestate entry -> ValueError
    missing_gs = _write_gamestate_sav(tmp_path / "no_gs.sav", None)
    with pytest.raises(ValueError):
        cache.get_or_scan(missing_gs)
    assert len(cache) == 0

    # Empty gamestate (0 bytes) -> ValueError
    empty_gs = _write_gamestate_sav(tmp_path / "empty_gs.sav", b"")
    with pytest.raises(ValueError):
        cache.get_or_scan(empty_gs)
    assert len(cache) == 0

    # Oversized gamestate (> max_bytes) -> ValueError
    oversized_gs = _write_gamestate_sav(tmp_path / "big_gs.sav", b"civic_big_one " * 20)
    with pytest.raises(ValueError):
        cache.get_or_scan(oversized_gs, chunk_size=32, max_bytes=100)
    assert len(cache) == 0


def test_save_token_cache_key_mtime_and_lru(tmp_path: Path) -> None:
    cache = SaveTokenCache(max_entries=4)
    sav1 = _write_gamestate_sav(tmp_path / "s1.sav", "civic=civic_one\n")

    tokens1, hit1, _ = cache.get_or_scan(sav1)
    assert not hit1
    assert "civic_one" in tokens1
    assert len(cache) == 1

    # Same (path, mtime_ns, size) -> cache hit
    tokens1_again, hit1_again, _ = cache.get_or_scan(sav1)
    assert hit1_again
    assert tokens1_again == tokens1

    # Rewrite file with different content (even same length) and advance mtime explicitly
    _write_gamestate_sav(sav1, "civic=civic_two\n")
    st = sav1.stat()
    os.utime(sav1, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    tokens1_updated, hit1_updated, _ = cache.get_or_scan(sav1)
    assert not hit1_updated
    assert "civic_two" in tokens1_updated
    assert "civic_one" not in tokens1_updated
    assert len(cache) == 2

    # Scanning 4 more distinct saves evicts older entries when max_entries=4
    saves = [sav1]
    for idx in range(2, 6):
        p = _write_gamestate_sav(tmp_path / f"s{idx}.sav", f"civic=civic_{idx}\n")
        saves.append(p)
        _, hit, _ = cache.get_or_scan(p)
        assert not hit

    assert len(cache) == 4

    # sav2 is still cached, sav1 was evicted
    _, hit2, _ = cache.get_or_scan(saves[1])
    assert hit2
    _, hit1_evicted, _ = cache.get_or_scan(saves[0])
    assert not hit1_evicted
    assert len(cache) == 4


def _make_manifest(layer_key: str, files_spec: dict[str, str | tuple[ObjectDef, ...]]) -> LayerManifest:
    files: dict[str, FileEntry] = {}
    for relpath, content in files_spec.items():
        norm = relpath.replace("\\", "/").strip("/").lower()
        if isinstance(content, str):
            objs, _ = parse_manifest_file_objects(content.encode("utf-8"), norm)
        else:
            objs = content
        files[norm] = FileEntry(
            relpath=norm,
            display_path=relpath,
            size=100,
            mtime_ns=1,
            sha256="abc",
            objects=objs,
        )
    return LayerManifest(layer_key=layer_key, source_kind="dir", files=files)


def _make_layer(
    layer_index: int,
    registry_id: str,
    name: str,
    files_spec: dict[str, str | tuple[ObjectDef, ...]],
) -> VfsLayerInput:
    return VfsLayerInput(
        layer_index=layer_index,
        registry_id=registry_id,
        mod_name=name,
        root_path=None,
        archive_path=None,
        replace_paths=(),
        manifest=_make_manifest(registry_id, files_spec),
    )


def test_overridden_vanilla_and_dlc_civic_excluded(tmp_path: Path) -> None:
    dlc_file = tmp_path / "game" / "dlc" / "dlc01" / "common" / "governments" / "civics" / "00_dlc.txt"
    dlc_file.parent.mkdir(parents=True, exist_ok=True)
    dlc_file.write_text("civic_dlc_override = { potential = {} }\n", encoding="utf-8")

    dlc_ids, warnings = collect_dlc_vanilla_ids(tmp_path / "game")
    assert warnings == []
    assert "civic_dlc_override" in dlc_ids["common/governments/civics"]

    vanilla_layer = _make_layer(
        0,
        "__vanilla__",
        "Vanilla",
        {"common/governments/civics/00_civics.txt": "civic_vanilla_override = { potential = {} }\n"},
    )
    mod_a_layer = _make_layer(
        1,
        "mod/a.mod",
        "Mod A",
        {
            "common/governments/civics/00_civics.txt": (
                "civic_vanilla_override = { potential = {} }\n"
                "civic_dlc_override = { potential = {} }\n"
                "civic_mod_unique = { potential = {} }\n"
            ),
        },
    )
    world = resolve_world_index([vanilla_layer, mod_a_layer])
    descriptors = {"mod/a.mod": ModDescriptor(registry_id="mod/a.mod", name="Mod A")}
    tokens = frozenset({"civic_vanilla_override", "civic_dlc_override", "civic_mod_unique"})

    usages = compute_playset_save_usage(world, descriptors, tokens, dlc_vanilla_ids=dlc_ids)
    assert len(usages) == 1
    u = usages[0]
    assert u.registry_id == "mod/a.mod"
    assert u.primary_match_count == 1
    assert u.checked_id_count == 1
    assert u.primary_categories == (
        SaveContentCategory(
            category="common/governments/civics",
            label="Civics & Origins",
            matches=(SaveContentMatch(id="civic_mod_unique"),),
        ),
    )


def test_collect_dlc_vanilla_ids_none_and_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert collect_dlc_vanilla_ids(None) == ({}, [])
    assert collect_dlc_vanilla_ids(tmp_path / "missing_game") == ({}, [])

    dlc1_dir = tmp_path / "game" / "dlc" / "dlc01_bad" / "common" / "traits"
    dlc1_dir.mkdir(parents=True, exist_ok=True)
    bad_file = dlc1_dir / "00_bad.txt"
    bad_file.write_text("trait_bad = {}\n", encoding="utf-8")

    dlc2_dir = tmp_path / "game" / "dlc" / "dlc02_good" / "common" / "traits"
    dlc2_dir.mkdir(parents=True, exist_ok=True)
    good_file = dlc2_dir / "00_good.txt"
    good_file.write_text("trait_good = {}\n", encoding="utf-8")

    orig_read_bytes = Path.read_bytes

    def _failing_read_bytes(self: Path) -> bytes:
        if self == bad_file:
            raise OSError("permission denied")
        return orig_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", _failing_read_bytes)

    dlc_ids, warnings = collect_dlc_vanilla_ids(tmp_path / "game")
    assert len(warnings) == 1
    assert "00_bad.txt" in warnings[0]
    assert "trait_good" in dlc_ids["common/traits"]
    assert "trait_bad" not in dlc_ids.get("common/traits", frozenset())


def test_codex_patch_redefinition_attributed_to_source_mod() -> None:
    vanilla_layer = _make_layer(0, "__vanilla__", "Vanilla", {})
    mod_a_layer = _make_layer(
        1,
        "mod/a.mod",
        "Mod A",
        {"common/buildings/00_mod_a.txt": "building_mod_x = { cost = 100 }\n"},
    )
    patch_layer = _make_layer(
        2,
        "mod/codex_patch_sort.mod",
        "Codex Patch Sort",
        {"common/buildings/00_mod_a.txt": "building_mod_x = { cost = 200 }\n"},
    )
    world = resolve_world_index([vanilla_layer, mod_a_layer, patch_layer])
    descriptors = {
        "mod/a.mod": ModDescriptor(registry_id="mod/a.mod", name="Mod A"),
        "mod/codex_patch_sort.mod": ModDescriptor(
            registry_id="mod/codex_patch_sort.mod", name="Codex Patch Sort"
        ),
    }
    tokens = frozenset({"building_mod_x"})

    usages = compute_playset_save_usage(world, descriptors, tokens)
    assert [u.registry_id for u in usages] == ["mod/a.mod"]
    u = usages[0]
    assert u.primary_match_count == 1
    assert u.shared_match_count == 0
    assert u.primary_categories == (
        SaveContentCategory(
            category="common/buildings",
            label="Buildings",
            matches=(
                SaveContentMatch(
                    id="building_mod_x",
                    also_defined_by=(),
                    also_in_patches=("Codex Patch Sort",),
                ),
            ),
        ),
    )


def test_shared_non_patch_mod_id_patched_and_filter_after_attribution() -> None:
    vanilla_layer = _make_layer(0, "__vanilla__", "Vanilla", {})
    mod_a_layer = _make_layer(
        1,
        "mod/a.mod",
        "Mod A",
        {"common/buildings/a_buildings.txt": "building_shared_y = {}\n"},
    )
    mod_b_layer = _make_layer(
        2,
        "mod/b.mod",
        "Mod B",
        {"common/buildings/b_buildings.txt": "building_shared_y = {}\n"},
    )
    patch_layer = _make_layer(
        3,
        "mod/codex_patch_sort.mod",
        "Codex Patch Sort",
        {"common/buildings/patch_buildings.txt": "building_shared_y = {}\n"},
    )
    world = resolve_world_index([vanilla_layer, mod_a_layer, mod_b_layer, patch_layer])
    descriptors = {
        "mod/a.mod": ModDescriptor(registry_id="mod/a.mod", name="Mod A"),
        "mod/b.mod": ModDescriptor(registry_id="mod/b.mod", name="Mod B"),
        "mod/codex_patch_sort.mod": ModDescriptor(
            registry_id="mod/codex_patch_sort.mod", name="Codex Patch Sort"
        ),
    }
    tokens = frozenset({"building_shared_y"})

    all_usages = compute_playset_save_usage(world, descriptors, tokens)
    assert len(all_usages) == 2
    by_id = {u.registry_id: u for u in all_usages}
    assert by_id["mod/a.mod"].primary_match_count == 0
    assert by_id["mod/a.mod"].shared_match_count == 1
    assert by_id["mod/a.mod"].shared_categories == (
        SaveContentCategory(
            category="common/buildings",
            label="Buildings",
            matches=(
                SaveContentMatch(
                    id="building_shared_y",
                    also_defined_by=("Mod B",),
                    also_in_patches=("Codex Patch Sort",),
                ),
            ),
        ),
    )
    assert by_id["mod/b.mod"].shared_categories == (
        SaveContentCategory(
            category="common/buildings",
            label="Buildings",
            matches=(
                SaveContentMatch(
                    id="building_shared_y",
                    also_defined_by=("Mod A",),
                    also_in_patches=("Codex Patch Sort",),
                ),
            ),
        ),
    )

    filtered = compute_playset_save_usage(
        world, descriptors, tokens, registry_id_filter="mod/a.mod"
    )
    assert filtered == [by_id["mod/a.mod"]]


def test_zero_match_enabled_non_patch_mod_included() -> None:
    vanilla_layer = _make_layer(0, "__vanilla__", "Vanilla", {})
    mod_z_layer = _make_layer(
        1,
        "mod/z.mod",
        "Mod Z",
        {"common/buildings/z.txt": "building_unused = {}\n"},
    )
    world = resolve_world_index([vanilla_layer, mod_z_layer])
    descriptors = {"mod/z.mod": ModDescriptor(registry_id="mod/z.mod", name="Mod Z")}

    usages = compute_playset_save_usage(world, descriptors, frozenset({"civic_other"}))
    assert usages == [
        ModSaveUsage(
            registry_id="mod/z.mod",
            name="Mod Z",
            primary_match_count=0,
            shared_match_count=0,
            ship_design_match_count=0,
            primary_categories=(),
            shared_categories=(),
            ship_design_categories=(),
            checked_id_count=1,
            unchecked_id_count=0,
        )
    ]


def test_new_primary_categories_leader_traits_and_tech_excluded() -> None:
    vanilla_layer = _make_layer(0, "__vanilla__", "Vanilla", {})
    mod_a_layer = _make_layer(
        1,
        "mod/a.mod",
        "Mod A",
        {
            "common/species_classes/00.txt": "sc_custom = {}\n",
            "common/pop_jobs/00.txt": "02_siphon_pilot = {}\n",
            "common/zones/00.txt": "zone_custom = {}\n",
            "common/country_types/00.txt": "ct_custom = {}\n",
            "common/ethics/00.txt": "ethic_custom = {}\n",
            "common/governments/authorities/00.txt": "auth_custom = {}\n",
            "common/leader_traits/00.txt": "leader_trait_custom = {}\n",
            "common/technology/00.txt": "tech_custom = {}\n",
            "common/static_modifiers/00.txt": "mod_static_custom = {}\n",
        },
    )
    world = resolve_world_index([vanilla_layer, mod_a_layer])
    descriptors = {"mod/a.mod": ModDescriptor(registry_id="mod/a.mod", name="Mod A")}
    tokens = frozenset(
        {
            "sc_custom",
            "02_siphon_pilot",
            "zone_custom",
            "ct_custom",
            "ethic_custom",
            "auth_custom",
            "leader_trait_custom",
            "tech_custom",
            "mod_static_custom",
        }
    )

    usages = compute_playset_save_usage(world, descriptors, tokens)
    assert len(usages) == 1
    u = usages[0]
    assert u.primary_match_count == 7
    assert u.checked_id_count == 7
    cats = {cat.category: [m.id for m in cat.matches] for cat in u.primary_categories}
    assert cats == {
        "common/leader_traits": ["leader_trait_custom"],
        "common/governments/authorities": ["auth_custom"],
        "common/ethics": ["ethic_custom"],
        "common/species_classes": ["sc_custom"],
        "common/country_types": ["ct_custom"],
        "common/zones": ["zone_custom"],
        "common/pop_jobs": ["02_siphon_pilot"],
    }


def test_unmatchable_id_counted_as_unchecked() -> None:
    vanilla_layer = _make_layer(0, "__vanilla__", "Vanilla", {})
    mod_a_layer = _make_layer(
        1,
        "mod/a.mod",
        "Mod A",
        {
            "common/buildings/00.txt": (
                ObjectDef("ab", "entry", 1, 2, "h1"),
                ObjectDef("12345", "entry", 3, 4, "h2"),
                ObjectDef("bad id", "entry", 5, 6, "h3"),
                ObjectDef("building_ok", "entry", 7, 8, "h4"),
            )
        },
    )
    world = resolve_world_index([vanilla_layer, mod_a_layer])
    descriptors = {"mod/a.mod": ModDescriptor(registry_id="mod/a.mod", name="Mod A")}
    tokens = frozenset({"ab", "12345", "bad id", "building_ok"})

    usages = compute_playset_save_usage(world, descriptors, tokens)
    assert len(usages) == 1
    u = usages[0]
    assert u.checked_id_count == 1
    assert u.unchecked_id_count == 3
    assert u.primary_match_count == 1


def test_ship_designs_separated_including_shared() -> None:
    vanilla_layer = _make_layer(0, "__vanilla__", "Vanilla", {})
    mod_a_layer = _make_layer(
        1,
        "mod/a.mod",
        "Mod A",
        {
            "common/ship_sizes/00.txt": "ship_sole_a = {}\nship_shared_ab = {}\n",
            "common/component_templates/00.txt": (
                'utility_component_template = { key = "COMP_A" }\n'
            ),
        },
    )
    mod_b_layer = _make_layer(
        2,
        "mod/b.mod",
        "Mod B",
        {"common/ship_sizes/00_b.txt": "ship_shared_ab = {}\n"},
    )
    world = resolve_world_index([vanilla_layer, mod_a_layer, mod_b_layer])
    descriptors = {
        "mod/a.mod": ModDescriptor(registry_id="mod/a.mod", name="Mod A"),
        "mod/b.mod": ModDescriptor(registry_id="mod/b.mod", name="Mod B"),
    }
    tokens = frozenset({"ship_sole_a", "ship_shared_ab", "COMP_A"})

    usages = compute_playset_save_usage(world, descriptors, tokens)
    by_id = {u.registry_id: u for u in usages}
    ua = by_id["mod/a.mod"]
    assert ua.primary_match_count == 0
    assert ua.shared_match_count == 0
    assert ua.ship_design_match_count == 3
    assert ua.primary_categories == ()
    assert ua.shared_categories == ()
    assert ua.ship_design_categories == (
        SaveContentCategory(
            category="common/ship_sizes",
            label="Ship Sizes",
            matches=(
                SaveContentMatch(id="ship_shared_ab", also_defined_by=("Mod B",)),
                SaveContentMatch(id="ship_sole_a"),
            ),
        ),
        SaveContentCategory(
            category="common/component_templates",
            label="Ship Components",
            matches=(SaveContentMatch(id="COMP_A"),),
        ),
    )


def test_find_disabled_save_mods() -> None:
    disabled = find_disabled_save_mods(
        ["Mod Alpha (v4.6)", "Mod Beta", "Missing Mod [3.14]"],
        ["mod alpha [4.5]", "Another Enabled Mod"],
    )
    assert disabled == ["Mod Beta", "Missing Mod [3.14]"]


def test_select_default_save_reuses_resolve_campaign_match() -> None:
    descriptors = {
        "mod/a.mod": ModDescriptor(registry_id="mod/a.mod", name="Mod A"),
        "mod/b.mod": ModDescriptor(registry_id="mod/b.mod", name="Mod B"),
    }
    active_ps = Playset(
        slug="active",
        name="Active",
        source="custom",
        updated_at="2027-01-01T00:00:00Z",
        items=[PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True)],
    )
    other_ps = Playset(
        slug="other",
        name="Other",
        source="custom",
        updated_at="2027-01-01T00:00:00Z",
        items=[PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True)],
    )

    linked_older = SaveMeta(
        campaign_dir="camp_linked",
        save_filename="autosave_1.sav",
        save_stem="autosave_1",
        empire_name="Linked Empire",
        in_game_date="2250.01.01",
        game_version="4.6.2",
        ironman=False,
        mod_names=("Mod A",),
        mtime_epoch=100.0,
    )
    newer_unrelated = SaveMeta(
        campaign_dir="camp_unrelated",
        save_filename="autosave_2.sav",
        save_stem="autosave_2",
        empire_name="Unrelated Empire",
        in_game_date="2300.01.01",
        game_version="4.6.2",
        ironman=False,
        mod_names=("Mod B",),
        mtime_epoch=300.0,
    )
    stale_record_save = SaveMeta(
        campaign_dir="camp_stale",
        save_filename="autosave_3.sav",
        save_stem="autosave_3",
        empire_name="Stale Empire",
        in_game_date="2260.01.01",
        game_version="4.6.2",
        ironman=False,
        mod_names=("Mod B",),
        mtime_epoch=200.0,
    )
    records = CampaignRecordsData(
        campaigns={
            "camp_stale": CampaignRecord(
                playset_slug="active",
                campaign_playset_slug=None,
                applied_at=50.0,
                recorded_at=50.0,
                enabled_mod_ids=["mod/a.mod"],
                mod_names={"mod/a.mod": "Mod A"},
            )
        }
    )

    selected, reason, linked_map = select_default_save(
        [newer_unrelated, stale_record_save, linked_older],
        records,
        [active_ps, other_ps],
        active_ps,
        descriptors,
    )
    assert selected == linked_older
    assert reason == "linked_campaign"
    assert linked_map == {
        ("camp_linked", "autosave_1.sav"): True,
        ("camp_unrelated", "autosave_2.sav"): False,
        ("camp_stale", "autosave_3.sav"): False,
    }

    # Stale record alone (no linked save) falls back to most recent overall
    selected_fb, reason_fb, linked_fb = select_default_save(
        [stale_record_save, newer_unrelated],
        records,
        [active_ps, other_ps],
        active_ps,
        descriptors,
    )
    assert selected_fb == newer_unrelated
    assert reason_fb == "most_recent"
    assert linked_fb == {
        ("camp_stale", "autosave_3.sav"): False,
        ("camp_unrelated", "autosave_2.sav"): False,
    }

    # Empty saves -> (None, "none", {})
    assert select_default_save([], records, [active_ps], active_ps, descriptors) == (
        None,
        "none",
        {},
    )
