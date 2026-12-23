"""Unit tests for the server-free Steam Workshop description suggestion parser."""

from __future__ import annotations

import copy
from pathlib import Path

from stellaris_codex.model.types import ModDescriptor
from stellaris_codex.playsets import steam_suggestions as ss
from stellaris_codex.playsets.mod_records import (
    LoadAfterLink,
    LoadedModRecords,
    ModRecordData,
    ModRecordStore,
    _build_loaded,
)
from stellaris_codex.playsets.steam_suggestions import (
    extract_steam_suggestions,
)


def _desc(reg_id: str, name: str, wid: str | None = None) -> ModDescriptor:
    return ModDescriptor(registry_id=reg_id, name=name, remote_file_id=wid)


def _empty_records() -> LoadedModRecords:
    return LoadedModRecords(records={}, acyclic_links={}, cycle_edges=set(), warnings=[])


def _records(data: dict[str, ModRecordData]) -> LoadedModRecords:
    return _build_loaded(data, [])


def test_steam_suggestions_is_server_free() -> None:
    source = Path(ss.__file__).read_text(encoding="utf-8")
    assert "import fastapi" not in source
    assert "from fastapi" not in source


def test_verb_stems_and_both_directions() -> None:
    descs = {
        "mod/self.mod": _desc("mod/self.mod", "My Core Mod", "100"),
        "mod/x.mod": _desc("mod/x.mod", "Alpha Framework", "200"),
        "mod/nsc.mod": _desc("mod/nsc.mod", "New Ship Classes", "300"),
    }
    cases = [
        ("This mod loads after Alpha Framework.", "mod/self.mod", "mod/x.mod"),
        ("Alpha Framework loads after this mod.", "mod/x.mod", "mod/self.mod"),
        ("Alpha Framework must be loaded before this mod.", "mod/self.mod", "mod/x.mod"),
        ("Load below Alpha Framework.", "mod/self.mod", "mod/x.mod"),
        ("Alpha Framework should be above this mod.", "mod/self.mod", "mod/x.mod"),
        (
            "New Ship Classes and related compatibility patches should be below this.",
            "mod/nsc.mod",
            "mod/self.mod",
        ),
        ("This mod should be prioritized over Alpha Framework.", "mod/self.mod", "mod/x.mod"),
        ("Load Alpha Framework below this mod.", "mod/x.mod", "mod/self.mod"),
        ("Put Alpha Framework above this.", "mod/self.mod", "mod/x.mod"),
        ("This mod loads above Alpha Framework.", "mod/x.mod", "mod/self.mod"),
    ]
    for text, expected_mod, expected_target in cases:
        steam = {"100": {"title": "My Core Mod", "description": text}}
        bundles = extract_steam_suggestions(descs, steam, _empty_records())
        assert expected_mod in bundles, f"Expected {expected_mod} for: {text!r}, got {bundles}"
        pairs = [
            (s.mod_registry_id, s.target_registry_id)
            for s in bundles[expected_mod].suggestions
        ]
        assert (expected_mod, expected_target) in pairs, f"Failed for: {text!r}, got {pairs}"


def test_dawn_of_ascension_verbatim_line_and_initials_guards() -> None:
    descs = {
        "mod/doa.mod": _desc("mod/doa.mod", "Dawn Of Ascension", "100"),
        "mod/aot.mod": _desc("mod/aot.mod", "Acquisition of Technology", "200"),
        "mod/the.mod": _desc("mod/the.mod", "Trade Hubs Expanded", "300"),
        "mod/other.mod": _desc("mod/other.mod", "Completely Different Mod", "400"),
    }
    steam = {
        "100": {
            "title": "Dawn Of Ascension",
            "description": (
                "    [*]  load order generally doesn't matter, outside of if you use "
                "Acquisition of Technology (AOT), then that needs to go below DoA "
            ),
        },
        "300": {
            "title": "Trade Hubs Expanded",
            "description": "Acquisition of Technology loads below the mod.",
        },
        "400": {
            "title": "Completely Different Mod",
            "description": "Load this mod after DoA.",
        },
    }
    bundles = extract_steam_suggestions(descs, steam, _empty_records())

    # Verbatim Dawn Of Ascension line emits Acquisition of Technology loads after Dawn Of Ascension
    aot_bundle = bundles["mod/aot.mod"]
    assert [(s.mod_registry_id, s.target_registry_id) for s in aot_bundle.suggestions] == [
        ("mod/aot.mod", "mod/doa.mod")
    ]
    assert aot_bundle.suggestions[0].source_mod_id == "mod/doa.mod"

    # Initials stop-word guard: "Trade Hubs Expanded" -> "the" ignored (no self link emitted)
    if "mod/the.mod" in bundles:
        assert bundles["mod/the.mod"].suggestions == []
        assert bundles["mod/the.mod"].conflicts == []

    # Initials negative test: "DoA" inside another mod's description does NOT resolve to DoA
    assert "mod/other.mod" not in bundles


def test_subject_guards_and_over_drop() -> None:
    descs = {
        "mod/doa.mod": _desc("mod/doa.mod", "Dawn Of Ascension", "100"),
        "mod/other.mod": _desc("mod/other.mod", "Other Overhaul", "200"),
        "mod/giga.mod": _desc("mod/giga.mod", "Gigastructural Engineering", "300"),
    }
    cases = [
        ("The X patch should be placed below Other Overhaul.", True),
        (
            "If you are using Gigastructural Engineering, the ISA patch should be placed below DoA.",
            True,
        ),
        ("Please place over Other Overhaul.", False),
        ("Load over Other Overhaul.", False),
    ]
    for text, expect_advice in cases:
        steam = {"100": {"title": "Dawn Of Ascension", "description": text}}
        bundles = extract_steam_suggestions(descs, steam, _empty_records())
        for bundle in bundles.values():
            assert bundle.suggestions == [], f"Unexpected suggestion for {text!r}: {bundle.suggestions}"
        if expect_advice:
            assert "mod/doa.mod" in bundles and len(bundles["mod/doa.mod"].advice) == 1
        else:
            assert "mod/doa.mod" not in bundles


def test_negations_and_negated_directives() -> None:
    descs = {
        "mod/self.mod": _desc("mod/self.mod", "My Core Mod", "100"),
        "mod/x.mod": _desc("mod/x.mod", "Alpha Framework", "200"),
    }
    negated = [
        "Compatible with Alpha Framework (load order does not matter).",
        "Do not load this mod before Alpha Framework.",
        "just don't put it below Alpha Framework.",
        "This mod doesn't have to be loaded after Alpha Framework.",
        "This mod does not need to be loaded after Alpha Framework.",
        "This mod won't work if loaded after Alpha Framework.",
    ]
    for text in negated:
        steam = {"100": {"title": "My Core Mod", "description": text}}
        bundles = extract_steam_suggestions(descs, steam, _empty_records())
        for bundle in bundles.values():
            assert bundle.suggestions == [], f"Expected no suggestion for {text!r}: {bundle.suggestions}"


def test_single_mod_catch_all_requires_explicit_placement_wording() -> None:
    descs = {
        "mod/self.mod": _desc("mod/self.mod", "My Core Mod", "100"),
        "mod/x.mod": _desc("mod/x.mod", "Mod X Alpha", "200"),
    }
    steam = {
        "100": {
            "title": "My Core Mod",
            "description": "After this update, Mod X Alpha is fully compatible.",
        }
    }
    bundles = extract_steam_suggestions(descs, steam, _empty_records())
    assert bundles == {}


def test_bbcode_list_item_separation() -> None:
    descs = {
        "mod/self.mod": _desc("mod/self.mod", "My Core Mod", "100"),
        "mod/alpha.mod": _desc("mod/alpha.mod", "Alpha Mod", "200"),
        "mod/beta.mod": _desc("mod/beta.mod", "Beta Mod", "300"),
    }
    steam = {
        "100": {
            "title": "My Core Mod",
            "description": "[list][*]Load this after Alpha Mod[*]Put Beta Mod above this[/list]",
        }
    }
    bundles = extract_steam_suggestions(descs, steam, _empty_records())
    pairs = {
        (s.mod_registry_id, s.target_registry_id)
        for s in bundles["mod/self.mod"].suggestions
    }
    assert pairs == {
        ("mod/self.mod", "mod/alpha.mod"),
        ("mod/self.mod", "mod/beta.mod"),
    }


def test_workshop_url_resolution_and_duplicate_wid_ambiguous() -> None:
    descs = {
        "mod/self.mod": _desc("mod/self.mod", "My Core Mod", "100"),
        "mod/other.mod": _desc("mod/other.mod", "Other Unique Mod", "200"),
        "mod/dup1.mod": _desc("mod/dup1.mod", "Dup Copy One", "999"),
        "mod/dup2.mod": _desc("mod/dup2.mod", "Dup Copy Two", "999"),
    }
    steam = {
        "100": {
            "title": "My Core Mod",
            "description": (
                "Load this mod after [url=https://steamcommunity.com/sharedfiles/filedetails/?id=200]click here[/url].\n"
                "Load this mod after [url=https://steamcommunity.com/sharedfiles/filedetails/?id=999]dup[/url].\n"
                "Load this mod after https://steamcommunity.com/sharedfiles/filedetails/?id=100.\n"
                "See https://steamcommunity.com/sharedfiles/filedetails/discussion/12345/?id=200 for details.\n"
                "[h2]Load Order[/h2]\n"
                "[olist]\n"
                "[*]https://steamcommunity.com/workshop/filedetails/?id=200\n"
                "[*]This mod\n"
                "[*]https://steamcommunity.com/sharedfiles/filedetails/?id=999\n"
                "[/olist]"
            ),
        }
    }
    bundles = extract_steam_suggestions(descs, steam, _empty_records())
    suggs = bundles["mod/self.mod"].suggestions
    assert len(suggs) == 1
    assert suggs[0].target_registry_id == "mod/other.mod"
    # Pass A (olist) wins deduplication over Pass B (sentence)
    assert suggs[0].kind == "olist"


def test_longest_name_first_regex_special_chars_and_duplicate_names() -> None:
    descs = {
        "mod/self.mod": _desc("mod/self.mod", "Patch Mod", "100"),
        "mod/short.mod": _desc("mod/short.mod", "UI Overhaul Dynamic", "200"),
        "mod/long.mod": _desc("mod/long.mod", "UI Overhaul Dynamic + Tiny Outliner", "300"),
        "mod/dup_a.mod": _desc("mod/dup_a.mod", "Shared Name Mod", "400"),
        "mod/dup_b.mod": _desc("mod/dup_b.mod", "Shared Name Mod", "500"),
    }
    steam = {
        "100": {
            "title": "Patch Mod",
            "description": (
                "Load this mod after UI Overhaul Dynamic + Tiny Outliner.\n"
                "Load this mod after Shared Name Mod."
            ),
        }
    }
    bundles = extract_steam_suggestions(descs, steam, _empty_records())
    suggs = bundles["mod/self.mod"].suggestions
    assert [(s.mod_registry_id, s.target_registry_id) for s in suggs] == [
        ("mod/self.mod", "mod/long.mod")
    ]
    # Duplicate name emits advice-only
    assert len(bundles["mod/self.mod"].advice) == 1


def test_pass_a_olist_self_plus_other_on_one_line_and_unordered_list_ignored() -> None:
    descs = {
        "mod/self.mod": _desc("mod/self.mod", "My Core Mod", "100"),
        "mod/alpha.mod": _desc("mod/alpha.mod", "Alpha Mod", "200"),
        "mod/beta.mod": _desc("mod/beta.mod", "Beta Mod", "300"),
        "mod/nsc.mod": _desc("mod/nsc.mod", "New Ship Classes", "400"),
    }
    steam = {
        "100": {
            "title": "My Core Mod",
            "description": (
                "[h2]Load Order[/h2]\n"
                "[olist]\n"
                "[*]Alpha Mod\n"
                "[*]This mod (requires New Ship Classes)\n"
                "[*]Uninstalled Middle Mod\n"
                "[*]Beta Mod\n"
                "[/olist]\n"
                "[b]Load Order[/b]\n"
                "[list]\n"
                "[*]New Ship Classes\n"
                "[*]Alpha Mod\n"
                "[/list]\n"
                "Load Order:\n"
                "1. Alpha Mod\n"
                "2. Uninstalled Thing\n"
                "3. New Ship Classes\n"
            ),
        }
    }
    bundles = extract_steam_suggestions(descs, steam, _empty_records())
    # From [olist]: Alpha -> Beta (middle ambiguous self+NSC line & uninstalled skipped)
    beta_pairs = [
        (s.mod_registry_id, s.target_registry_id, s.kind)
        for s in bundles["mod/beta.mod"].suggestions
    ]
    assert beta_pairs == [("mod/beta.mod", "mod/alpha.mod", "olist")]

    # From numbered 1. 2. 3.: Alpha -> New Ship Classes (uninstalled 2 skipped)
    nsc_pairs = [
        (s.mod_registry_id, s.target_registry_id, s.kind)
        for s in bundles["mod/nsc.mod"].suggestions
    ]
    assert nsc_pairs == [("mod/nsc.mod", "mod/alpha.mod", "olist")]

    # Plain [list] produced no suggestion on Alpha from NSC
    assert "mod/alpha.mod" not in bundles


def test_general_advice_and_suppression_by_existing_link_or_dismissed() -> None:
    descs = {
        "mod/self.mod": _desc("mod/self.mod", "My Core Mod", "100"),
        "mod/a.mod": _desc("mod/a.mod", "Alpha Mod", "200"),
        "mod/b.mod": _desc("mod/b.mod", "Beta Mod", "300"),
    }
    loaded = _records(
        {
            "mod/self.mod": ModRecordData(
                load_after=[LoadAfterLink(target="mod/a.mod", source="user")],
                dismissed=["mod/b.mod"],
            )
        }
    )
    steam = {
        "100": {
            "title": "My Core Mod",
            "description": (
                "Should be placed last in the load order.\n"
                "Load this mod after Alpha Mod.\n"
                "Slightly reworded: please load this mod after Beta Mod."
            ),
        }
    }
    bundles = extract_steam_suggestions(descs, steam, loaded)
    assert bundles["mod/self.mod"].suggestions == []
    assert bundles["mod/self.mod"].conflicts == []
    assert len(bundles["mod/self.mod"].advice) == 1
    assert "placed last" in bundles["mod/self.mod"].advice[0].quote.casefold()


def test_partial_cache_item_missing_title_and_html_kept_as_plain_text() -> None:
    descs = {
        "mod/self.mod": _desc("mod/self.mod", "My Core Mod", "100"),
        "mod/partial.mod": _desc("mod/partial.mod", "Partial Mod", "200"),
    }
    steam = {
        "100": {
            "description": "[b]Load[/b] this mod after Partial Mod <script>alert(1)</script>.",
        },
        "200": {"time_updated": 2000},
    }
    bundles = extract_steam_suggestions(descs, steam, _empty_records())
    suggs = bundles["mod/self.mod"].suggestions
    assert len(suggs) == 1
    assert "[b]" not in suggs[0].quote
    assert "<script>alert(1)</script>" in suggs[0].quote


def test_loop_closing_suggestion_routed_to_conflicts_including_injected_cycle() -> None:
    descs = {
        "mod/a.mod": _desc("mod/a.mod", "Alpha Mod", "100"),
        "mod/b.mod": _desc("mod/b.mod", "Beta Mod", "200"),
        "mod/c.mod": _desc("mod/c.mod", "Gamma Mod", "300"),
    }
    # Injected cycle A <-> B, plus C -> A
    loaded = _records(
        {
            "mod/a.mod": ModRecordData(load_after=[LoadAfterLink(target="mod/b.mod")]),
            "mod/b.mod": ModRecordData(load_after=[LoadAfterLink(target="mod/a.mod")]),
            "mod/c.mod": ModRecordData(load_after=[LoadAfterLink(target="mod/a.mod")]),
        }
    )
    steam = {
        "100": {
            "title": "Alpha Mod",
            "description": "Load this mod after Gamma Mod.",
        }
    }
    bundles = extract_steam_suggestions(descs, steam, loaded)
    assert bundles["mod/a.mod"].suggestions == []
    assert len(bundles["mod/a.mod"].conflicts) == 1
    c = bundles["mod/a.mod"].conflicts[0]
    assert c.conflict_cycle == ("mod/a.mod", "mod/c.mod", "mod/a.mod")
    assert c.conflict_cycle_names == ("Alpha Mod", "Gamma Mod", "Alpha Mod")


def test_non_mutation_of_inputs_and_records_file(tmp_path: Path) -> None:
    store = ModRecordStore(tmp_path)
    store.add_link("mod/a.mod", "mod/b.mod")
    records_path = tmp_path / "mod_records.json"
    before_bytes = records_path.read_bytes()

    descs = {
        "mod/a.mod": _desc("mod/a.mod", "Alpha Mod", "100"),
        "mod/b.mod": _desc("mod/b.mod", "Beta Mod", "200"),
        "mod/c.mod": _desc("mod/c.mod", "Gamma Mod", "300"),
    }
    steam = {
        "100": {"title": "Alpha Mod", "description": "Load this mod after Gamma Mod."}
    }
    loaded = store.load()
    descs_snap = copy.deepcopy(descs)
    loaded_snap = copy.deepcopy(loaded)

    bundles = extract_steam_suggestions(descs, steam, loaded)
    assert "mod/a.mod" in bundles
    assert descs == descs_snap
    assert loaded == loaded_snap
    assert records_path.read_bytes() == before_bytes


def test_self_aliases_fix_hotfix_submod_and_immediate_adverbs() -> None:
    descs = {
        "mod/fix1.mod": _desc("mod/fix1.mod", "My Compat Fix", "100"),
        "mod/fix2.mod": _desc("mod/fix2.mod", "Another Compat Fix", "101"),
        "mod/sub.mod": _desc("mod/sub.mod", "Extra Submod", "102"),
        "mod/hot.mod": _desc("mod/hot.mod", "Quick Hotfix", "103"),
        "mod/base.mod": _desc("mod/base.mod", "Alpha Framework", "200"),
    }
    steam_items = {
        "100": {
            "title": "My Compat Fix",
            "description": "Place this fix below Alpha Framework.",
        },
        "101": {
            "title": "Another Compat Fix",
            "description": "This fix must load below Alpha Framework.",
        },
        "102": {
            "title": "Extra Submod",
            "description": "Place immediately after Alpha Framework.",
        },
        "103": {
            "title": "Quick Hotfix",
            "description": "Load this hotfix directly below Alpha Framework.",
        },
    }
    bundles = extract_steam_suggestions(descs, steam_items, _empty_records())
    for mod_id in ("mod/fix1.mod", "mod/fix2.mod", "mod/sub.mod", "mod/hot.mod"):
        sugs = bundles[mod_id].suggestions
        assert len(sugs) == 1
        assert (sugs[0].mod_registry_id, sugs[0].target_registry_id) == (
            mod_id,
            "mod/base.mod",
        )


def test_olist_quote_preserves_original_item_numbers_when_items_skipped() -> None:
    descs = {
        "mod/a.mod": _desc("mod/a.mod", "Alpha Framework", "100"),
        "mod/b.mod": _desc("mod/b.mod", "Secrets of the Shroud", "200"),
    }
    steam_items = {
        "100": {
            "title": "Alpha Framework",
            "description": (
                "[h2]Load Order[/h2]\n"
                "[olist]\n"
                "[*]Alpha Framework\n"
                "[*]Uninstalled Mod One\n"
                "[*]Uninstalled Mod Two\n"
                "[*]Secrets of the Shroud\n"
                "[/olist]"
            ),
        },
    }
    bundles = extract_steam_suggestions(descs, steam_items, _empty_records())
    sugs = bundles["mod/b.mod"].suggestions
    assert len(sugs) == 1
    assert sugs[0].quote == "Load Order list: 1. Alpha Framework -> 4. Secrets of the Shroud"


def test_excluded_load_order_headings_reverse_bottom_to_top_changelog() -> None:
    descs = {
        "mod/a.mod": _desc("mod/a.mod", "Alpha Framework", "100"),
        "mod/b.mod": _desc("mod/b.mod", "Beta Expansion", "200"),
    }
    steam_items = {
        "100": {
            "title": "Alpha Framework",
            "description": (
                "[h2]Load order (bottom to top)[/h2]\n"
                "[olist]\n"
                "[*]Beta Expansion\n"
                "[*]Alpha Framework\n"
                "[/olist]\n\n"
                "[h2]Reverse Load Order[/h2]\n"
                "[olist]\n"
                "[*]Beta Expansion\n"
                "[*]Alpha Framework\n"
                "[/olist]\n\n"
                "[h2]Load Order Changelog[/h2]\n"
                "[olist]\n"
                "[*]Alpha Framework\n"
                "[*]Beta Expansion\n"
                "[/olist]"
            ),
        },
    }
    bundles = extract_steam_suggestions(descs, steam_items, _empty_records())
    assert bundles == {}
