import os
import threading
from pathlib import Path

import pytest

from stellaris_codex.index.cache import LayerManifest, _save_manifest
from stellaris_codex.model.types import GameVersionInfo, ModDescriptor
from stellaris_codex.validate.rules import (
    analyze_version_signals,
    classify_version_detail,
    extract_game_codename,
    is_asset_path,
    is_gameplay_path,
    is_ignored_metadata_path,
    match_dependency_name,
)


def test_cache_unique_tmp_and_version_signals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cache_file = tmp_path / "mod_layer.json"
    manifest = LayerManifest(layer_key="mod/test.mod", source_kind="dir")

    monkeypatch.setattr(os, "getpid", lambda: 4242)
    monkeypatch.setattr(threading, "get_ident", lambda: 9999)

    seen_tmp_paths: list[Path] = []
    orig_replace = os.replace

    def spy_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        seen_tmp_paths.append(Path(src))
        orig_replace(src, dst)

    monkeypatch.setattr(os, "replace", spy_replace)
    _save_manifest(cache_file, manifest)

    assert cache_file.is_file()
    expected_tmp = cache_file.with_name("mod_layer.4242.9999.tmp")
    assert seen_tmp_paths == [expected_tmp]
    assert not cache_file.with_suffix(".json.tmp").exists()
    assert not expected_tmp.exists()

    # Verify temp file is cleaned up on exception
    def failing_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(OSError, match="disk full"):
        _save_manifest(cache_file, manifest)
    assert not expected_tmp.exists()

    # extract_game_codename
    gv = GameVersionInfo(
        version="Cygnus v4.5.4 (1b4f)",
        raw_version="4.5.4",
        mods_compatibility_version="4.5",
    )
    assert extract_game_codename(gv) == "Cygnus"
    assert extract_game_codename(
        GameVersionInfo(version="Stellaris v4.5.4 (1b4f)", raw_version="4.5.4", mods_compatibility_version="4.5")
    ) is None
    assert extract_game_codename(None) is None

    # classify_version_detail
    assert classify_version_detail("v3.14.*", "4.5") == "major_older"
    assert classify_version_detail("v4.4.*", "4.5") == "minor_older"
    assert classify_version_detail("v4.5.*", "4.5") == "compatible"
    assert classify_version_detail("v4.6.*", "4.5") == "newer"
    assert classify_version_detail("v4.*", "4.5") == "invalid"
    assert classify_version_detail("", "4.5") == "unknown"

    # analyze_version_signals: 3.4.5 must NOT match 4.5
    desc_ok = ModDescriptor(registry_id="mod/ok.mod", name="Good Mod", supported_version="v4.4.*")
    sig_no_match = analyze_version_signals(
        desc_ok,
        gv,
        {
            "title": "Good Mod",
            "description": "Updated back in 3.4.5. This mod is broken down into 9 origins and removes obsolete modifiers.",
            "time_updated": 1700000500,
            "result": 1,
        },
    )
    assert sig_no_match.version_detail == "minor_older"
    assert sig_no_match.confirmed_for_game is False
    assert sig_no_match.author_warning is False
    assert sig_no_match.steam_delisted is False
    assert sig_no_match.steam_updated_at == 1700000500

    # analyze_version_signals: 4.5 and Cygnus match + author_warning + delisted
    sig_ver = analyze_version_signals(
        desc_ok,
        gv,
        {
            "title": "Good Mod",
            "description": "Fully updated for 4.5 Cygnus!",
            "time_updated": 1700000600,
        },
    )
    assert sig_ver.confirmed_for_game is True
    assert "4.5" in sig_ver.confirmed_snippet or "Cygnus" in sig_ver.confirmed_snippet
    assert sig_ver.steam_delisted is False

    desc_obs = ModDescriptor(registry_id="mod/obs.mod", name="[OBSOLETE] Old Mod", supported_version="v3.14.*")
    sig_obs = analyze_version_signals(
        desc_obs,
        gv,
        {
            "title": "[OBSOLETE] Old Mod",
            "description": "This mod is abandoned.",
            "result": 9,
        },
    )
    assert sig_obs.version_detail == "major_older"
    assert sig_obs.author_warning is True
    assert sig_obs.steam_delisted is True

    sig_desc_warn = analyze_version_signals(
        desc_ok,
        gv,
        {
            "title": "Some Mod",
            "description": "No longer maintained. Deprecated - use New Mod instead.",
        },
    )
    assert sig_desc_warn.author_warning is True


def test_dependency_normalization_and_path_classifiers():
    installed = {
        "Ethics and Civics Classic": ["mod/ecc.mod"],
        "UI Overhaul Dynamic": ["mod/uiod.mod"],
        "Planetary Diversity": ["mod/pd.mod"],
        "Gigastructural Engineering & More": ["mod/giga.mod"],
        "Mod": ["mod/generic.mod"],
    }

    assert match_dependency_name('"Ethics and Civics Classic"', installed) == ("exact", ["mod/ecc.mod"])
    assert match_dependency_name("ethics and civics classic", installed) == ("exact", ["mod/ecc.mod"])

    assert match_dependency_name("Ethics and Civics Classic 4.6", installed) == ("normalized", ["mod/ecc.mod"])
    assert match_dependency_name("UI Overhaul Dynamic (4.5)", installed) == ("normalized", ["mod/uiod.mod"])
    assert match_dependency_name("Planetary Diversity [4.4+]", installed) == ("normalized", ["mod/pd.mod"])
    assert match_dependency_name("Planetary Diversity - 4.5", installed) == ("normalized", ["mod/pd.mod"])
    assert match_dependency_name("UI Overhaul Dynamic v4.5.*", installed) == ("normalized", ["mod/uiod.mod"])
    assert match_dependency_name("Ethics and Civics Classic 4.6 Playable WIP", installed) == (
        "normalized",
        ["mod/ecc.mod"],
    )

    assert match_dependency_name("Gigastructural Engineering and More", installed) == ("jaccard", ["mod/giga.mod"])
    assert match_dependency_name("Mod", installed) == ("exact", ["mod/generic.mod"])
    assert match_dependency_name("Cool Mod", installed) == ("missing", [])
    assert match_dependency_name("Completely Unknown Dependency", installed) == ("missing", [])

    # Metadata / ignored paths
    for p in (
        "descriptor.mod",
        "thumbnail.png",
        "thumbnails/preview.jpg",
        "README.md",
        "LICENSE.txt",
        "changelog.md",
        "description.md",
        ".idea/workspace.xml",
        ".cwtools/rules.cwt",
        ".DS_Store",
        ".git/HEAD",
    ):
        assert is_ignored_metadata_path(p) is True, p
        assert is_gameplay_path(p) is False, p
        assert is_asset_path(p) is False, p

    # Gameplay paths
    for p in (
        "common/buildings/00_buildings.txt",
        "events/test_events.txt",
        "interface/main.gui",
        "localisation/replace/custom_l_english.yml",
    ):
        assert is_ignored_metadata_path(p) is False, p
        assert is_gameplay_path(p) is True, p
        assert is_asset_path(p) is False, p

    # Asset / non-replace localisation paths
    for p in (
        "gfx/interface/icons/icon.dds",
        "sound/fx/click.wav",
        "music/theme.ogg",
        "flags/human/flag.dds",
        "map/galaxy/base.txt",
        "prescripted_countries/00_countries.txt",
        "localisation/english/my_mod_l_english.yml",
        "localisation/french/my_mod_l_french.yml",
    ):
        assert is_ignored_metadata_path(p) is False, p
        assert is_gameplay_path(p) is False, p
        assert is_asset_path(p) is True, p
