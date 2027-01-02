import os
import re
import threading
from pathlib import Path

import pytest

from stellaris_codex.index.cache import LayerManifest, save_manifest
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
    save_manifest(cache_file, manifest)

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
        save_manifest(cache_file, manifest)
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


def test_dependency_normalization_and_optional_semantics(tmp_path: Path):
    from stellaris_codex.index.cache import LayerManifest
    from stellaris_codex.index.resolver import WorldIndex
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import FileEntry, Playset, PlaysetItem
    from stellaris_codex.validate.baseline import audit_baseline

    mod_a_dir = tmp_path / "mod_a"
    mod_b_dir = tmp_path / "mod_b"
    mod_c_dir = tmp_path / "mod_c"
    for d in (mod_a_dir, mod_b_dir, mod_c_dir):
        d.mkdir()

    descriptors = {
        "mod/a.mod": ModDescriptor(
            registry_id="mod/a.mod",
            name="Mod A",
            path=mod_a_dir,
            supported_version="v4.5.*",
            dependencies=[
                "Completely Missing Mod",
                "Ethics and Civics Classic 4.6",
                "Disabled Mod",
                "Mod C",
            ],
        ),
        "mod/b.mod": ModDescriptor(
            registry_id="mod/b.mod",
            name="Ethics and Civics Classic",
            path=mod_b_dir,
            supported_version="v4.5.*",
        ),
        "mod/c.mod": ModDescriptor(
            registry_id="mod/c.mod",
            name="Mod C",
            path=mod_c_dir,
            supported_version="v4.5.*",
        ),
        "mod/disabled.mod": ModDescriptor(
            registry_id="mod/disabled.mod",
            name="Disabled Mod",
            path=tmp_path / "disabled",
            supported_version="v4.5.*",
        ),
    }

    playset = Playset(
        slug="default",
        name="Default",
        source="codex",
        updated_at="2026-12-14T00:00:00Z",
        items=[
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/c.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/disabled.mod", enabled=False),
        ],
    )

    fe_a = FileEntry(relpath="common/a.txt", display_path="common/a.txt", size=1, mtime_ns=1, sha256="a")
    fe_b = FileEntry(relpath="common/b.txt", display_path="common/b.txt", size=1, mtime_ns=1, sha256="b")
    fe_c = FileEntry(relpath="common/c.txt", display_path="common/c.txt", size=1, mtime_ns=1, sha256="c")

    layers = [
        VfsLayerInput(0, "__vanilla__", "Vanilla", None, None, (), LayerManifest("__vanilla__", "dir")),
        VfsLayerInput(1, "mod/b.mod", "Ethics and Civics Classic", mod_b_dir, None, (), LayerManifest("mod/b.mod", "dir", files={"common/b.txt": fe_b})),
        VfsLayerInput(2, "mod/a.mod", "Mod A", mod_a_dir, None, (), LayerManifest("mod/a.mod", "dir", files={"common/a.txt": fe_a})),
        VfsLayerInput(3, "mod/c.mod", "Mod C", mod_c_dir, None, (), LayerManifest("mod/c.mod", "dir", files={"common/c.txt": fe_c})),
    ]
    world_index = WorldIndex(
        layers=layers,
        active_files={
            "common/b.txt": (1, fe_b),
            "common/a.txt": (2, fe_a),
            "common/c.txt": (3, fe_c),
        },
        conflicts=[],
    )

    gv = GameVersionInfo(version="Cygnus v4.5.4", raw_version="4.5.4", mods_compatibility_version="4.5")
    report, _ = audit_baseline(
        playset=playset,
        world_index=world_index,
        descriptors=descriptors,
        steam_items={},
        game_version=gv,
        user_dir=None,
        include_error_log=False,
    )

    by_code = {f.code: f for f in report.findings}
    assert by_code["missing_dependency"].severity == "info"
    assert by_code["disabled_dependency"].severity == "info"
    assert by_code["dependency_name_mismatch"].severity == "info"
    assert by_code["late_dependency"].severity == "warning"
    assert report.summary["errors"] == 0


def test_vanilla_wins_fios_excludes_loca_and_lios(tmp_path: Path):
    from stellaris_codex.index.cache import LayerManifest
    from stellaris_codex.index.resolver import WorldIndex
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import ConflictRecord, FileEntry, Playset, PlaysetItem, ProvenanceEntry
    from stellaris_codex.validate.baseline import audit_baseline

    mod_dir = tmp_path / "mod_vw"
    mod_dir.mkdir()
    descriptors = {
        "mod/vw.mod": ModDescriptor(
            registry_id="mod/vw.mod",
            name="VW Mod",
            path=mod_dir,
            supported_version="v4.5.*",
        )
    }
    playset = Playset(
        slug="default",
        name="Default",
        source="codex",
        updated_at="2026-12-14T00:00:00Z",
        items=[PlaysetItem(type="mod", registry_id="mod/vw.mod", enabled=True)],
    )
    fe = FileEntry(relpath="common/buildings/z_mod.txt", display_path="common/buildings/z_mod.txt", size=1, mtime_ns=1, sha256="x")
    layers = [
        VfsLayerInput(0, "__vanilla__", "Vanilla", None, None, (), LayerManifest("__vanilla__", "dir")),
        VfsLayerInput(1, "mod/vw.mod", "VW Mod", mod_dir, None, (), LayerManifest("mod/vw.mod", "dir", files={"common/buildings/z_mod.txt": fe})),
    ]

    loca_conflict = ConflictRecord(
        conflict_id="c_loca",
        tier="object",
        scope="vanilla_wins",
        rule="LOCA_ORDINARY",
        category="localisation/english",
        key="KEY_LOCA",
        resolution_reason="Vanilla sorts first",
        identical=False,
        winner_layer=0,
        losing_layers=(1,),
        timeline=(
            ProvenanceEntry(0, "Vanilla", "__vanilla__", "localisation/english/a_l_english.yml", 1, 2, "winner"),
            ProvenanceEntry(1, "VW Mod", "mod/vw.mod", "localisation/english/z_l_english.yml", 1, 2, "overridden"),
        ),
    )
    lios_conflict = ConflictRecord(
        conflict_id="c_lios",
        tier="object",
        scope="vanilla_wins",
        rule="LIOS",
        category="events",
        key="evt.1",
        resolution_reason="Vanilla sorts after",
        identical=False,
        winner_layer=0,
        losing_layers=(1,),
        timeline=(
            ProvenanceEntry(0, "Vanilla", "__vanilla__", "events/zz_vanilla.txt", 1, 5, "winner"),
            ProvenanceEntry(1, "VW Mod", "mod/vw.mod", "events/00_mod.txt", 1, 5, "overridden"),
        ),
    )
    fios_conflict = ConflictRecord(
        conflict_id="c_fios",
        tier="object",
        scope="vanilla_wins",
        rule="FIOS",
        category="common/buildings",
        key="building_research_lab_1",
        resolution_reason="FIOS vanilla wins",
        identical=False,
        winner_layer=0,
        losing_layers=(1,),
        timeline=(
            ProvenanceEntry(0, "Vanilla", "__vanilla__", "common/buildings/00_buildings.txt", 1, 10, "winner"),
            ProvenanceEntry(1, "VW Mod", "mod/vw.mod", "common/buildings/z_mod.txt", 1, 10, "overridden"),
        ),
    )

    gv = GameVersionInfo(version="Cygnus v4.5.4", raw_version="4.5.4", mods_compatibility_version="4.5")

    # Only LOCA_ORDINARY + LIOS -> NO vanilla_wins_fios
    wi_no_fios = WorldIndex(layers=layers, active_files={"common/buildings/z_mod.txt": (1, fe)}, conflicts=[loca_conflict, lios_conflict])
    rep_no_fios, _ = audit_baseline(playset, wi_no_fios, descriptors, {}, gv, None, include_error_log=False)
    assert "vanilla_wins_fios" not in rep_no_fios.counts_by_code

    # With FIOS -> vanilla_wins_fios emitted as warning
    wi_fios = WorldIndex(layers=layers, active_files={"common/buildings/z_mod.txt": (1, fe)}, conflicts=[loca_conflict, lios_conflict, fios_conflict])
    rep_fios, _ = audit_baseline(playset, wi_fios, descriptors, {}, gv, None, include_error_log=False)
    assert rep_fios.counts_by_code.get("vanilla_wins_fios") == 1
    f_vw = next(f for f in rep_fios.findings if f.code == "vanilla_wins_fios")
    assert f_vw.severity == "warning"
    assert f_vw.registry_ids == ("mod/vw.mod",)


def test_error_log_cache_and_benign_filtering(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from stellaris_codex.index.cache import LayerManifest
    from stellaris_codex.index.resolver import WorldIndex
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import FileEntry, Playset, PlaysetItem
    from stellaris_codex.validate.baseline import audit_baseline, parse_error_log_cached

    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    err_log = logs_dir / "error.log"
    err_log.write_text(
        "\n".join(
            [
                "[12:00:00][game_singleobjectdatabase.h:170]: Object with key: building_foo already exists, using the one at  file: common/buildings/00_benign.txt line: 5",
                '[12:00:01][effect_impl.cpp:88]: Invalid scope in file: "common/decisions/my_dec.txt" line: 12',
                "[12:00:02][lexer.cpp:44]: Unexpected token at file: common/traits/my_traits.txt line: 3",
                "[12:00:00][game_singleobjectdatabase.h:170]: Object with key: x already exists, using the one at common/buildings/00_b.txt",
            ]
        ),
        encoding="utf-8",
    )

    counts1, mtime1, cache1 = parse_error_log_cached(err_log)
    assert mtime1 is not None
    assert "common/buildings/00_benign.txt" not in counts1
    assert "common/buildings/00_b.txt" not in counts1
    assert counts1 == {
        "common/decisions/my_dec.txt": 1,
        "common/traits/my_traits.txt": 1,
    }

    # Cache hit on unchanged (size, mtime_ns) must NOT re-read the file
    def fail_read(*args, **kwargs):
        raise AssertionError("error.log should not be re-read on cache hit")

    monkeypatch.setattr(Path, "read_text", fail_read)
    counts2, mtime2, cache2 = parse_error_log_cached(err_log, cache=cache1)
    assert counts2 == counts1
    assert mtime2 == mtime1
    assert cache2 is cache1

    mod_dir = tmp_path / "mod_err"
    mod_dir.mkdir()
    fe_dec = FileEntry(relpath="common/decisions/my_dec.txt", display_path="common/decisions/my_dec.txt", size=1, mtime_ns=1, sha256="d")
    fe_trt = FileEntry(relpath="common/traits/my_traits.txt", display_path="common/traits/my_traits.txt", size=1, mtime_ns=1, sha256="t")
    fe_ben = FileEntry(relpath="common/buildings/00_benign.txt", display_path="common/buildings/00_benign.txt", size=1, mtime_ns=1, sha256="b")

    descriptors = {
        "mod/err.mod": ModDescriptor(registry_id="mod/err.mod", name="Err Mod", path=mod_dir, supported_version="v4.5.*")
    }
    playset = Playset(
        slug="default",
        name="Default",
        source="codex",
        updated_at="2026-12-14T00:00:00Z",
        items=[PlaysetItem(type="mod", registry_id="mod/err.mod", enabled=True)],
    )
    layers = [
        VfsLayerInput(0, "__vanilla__", "Vanilla", None, None, (), LayerManifest("__vanilla__", "dir")),
        VfsLayerInput(
            1,
            "mod/err.mod",
            "Err Mod",
            mod_dir,
            None,
            (),
            LayerManifest(
                "mod/err.mod",
                "dir",
                files={
                    "common/decisions/my_dec.txt": fe_dec,
                    "common/traits/my_traits.txt": fe_trt,
                    "common/buildings/00_benign.txt": fe_ben,
                },
            ),
        ),
    ]
    wi = WorldIndex(
        layers=layers,
        active_files={
            "common/decisions/my_dec.txt": (1, fe_dec),
            "common/traits/my_traits.txt": (1, fe_trt),
            "common/buildings/00_benign.txt": (1, fe_ben),
        },
        conflicts=[],
    )
    gv = GameVersionInfo(version="Cygnus v4.5.4", raw_version="4.5.4", mods_compatibility_version="4.5")
    report, out_cache = audit_baseline(
        playset=playset,
        world_index=wi,
        descriptors=descriptors,
        steam_items={},
        game_version=gv,
        user_dir=tmp_path,
        include_error_log=True,
        error_log_cache=cache1,
    )
    assert out_cache is cache1
    assert report.error_log_mtime == mtime1
    log_findings = [f for f in report.findings if f.code == "engine_log_errors"]
    assert len(log_findings) == 1
    assert log_findings[0].severity == "info"
    assert log_findings[0].category == "logs"
    assert log_findings[0].registry_ids == ("mod/err.mod",)


def test_error_log_file_re_is_unchanged():
    from stellaris_codex.validate.baseline import _ERROR_LOG_FILE_RE

    assert _ERROR_LOG_FILE_RE.pattern == r'\bfile:\s*(?:"([^"]+)"|([^"\s,;]+))'
    assert _ERROR_LOG_FILE_RE.flags & re.IGNORECASE

    line = 'x file: "common/a b.txt" line: 3'
    m = _ERROR_LOG_FILE_RE.search(line)
    assert m is not None
    assert m.group(1) == "common/a b.txt"
    assert m.end() == line.index('"', line.index('"') + 1) + 1
    assert line[m.end():] == " line: 3"

    line = "x file: common/a.txt line: 3"
    m = _ERROR_LOG_FILE_RE.search(line)
    assert m is not None
    assert m.group(2) == "common/a.txt"
    assert line[m.end():] == " line: 3"


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ('[t][x.cpp:1]: Bad thing file: "common/buildings/My File.txt" line: 4', "common/buildings/my file.txt"),
        ("[t][x.cpp:1]: Bad thing  file: events/foo.txt line: 4", "events/foo.txt"),
        (
            "[t][e.cpp:9]: Invalid scripted effect: foo at common/scripted_effects/00_fx.txt:10",
            "common/scripted_effects/00_fx.txt",
        ),
        (
            "[t][e.cpp:9]: bad entry in Common/Scripted_Effects/My Effects.TXT line 3",
            "common/scripted_effects/my effects.txt",
        ),
        ("[t][e.cpp:9]: problem in missions/00_m.txt", "missions/00_m.txt"),
        ("[t][e.cpp:9]: problem in situation_log/categories/00_c.txt", "situation_log/categories/00_c.txt"),
        ("[t][e.cpp:9]: first common/a/x.txt then events/y.txt", "common/a/x.txt"),
        ("[t][e.cpp:9]: in folder common/scripted_effects/ while loading events/e.txt", "events/e.txt"),
        ("[t][e.cpp:9]: ui_common/foo.txt broke", None),
        ("[t][e.cpp:9]: D:/Mods/thing/common/foo.txt broke", None),
        ("[t][e.cpp:9]: nothing here", None),
        ("[t][e.cpp:9]: at common/a/x.txt:3 in file: events/y.txt", "events/y.txt"),
        ("[t][e.cpp:9]: bad (common/scripted_effects/x.txt), see", "common/scripted_effects/x.txt"),
        ("[t][e.cpp:9]: common/x.txtfoo", None),
    ],
)
def test_extract_error_log_path_cases(line: str, expected: str | None):
    from stellaris_codex.validate import extract_error_log_path

    assert extract_error_log_path(line) == expected


def test_bare_path_error_line_attributed_to_mod(tmp_path: Path):
    from stellaris_codex.index.cache import LayerManifest
    from stellaris_codex.index.resolver import WorldIndex
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import FileEntry, Playset, PlaysetItem
    from stellaris_codex.validate.baseline import audit_baseline

    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    (logs_dir / "error.log").write_text(
        "[12:00:01][effect_impl.cpp:88]: Invalid scripted effect: foo at common/scripted_effects/00_fx.txt:10\n",
        encoding="utf-8",
    )

    mod_dir = tmp_path / "mod_fx"
    mod_dir.mkdir()
    rel = "common/scripted_effects/00_fx.txt"
    fe = FileEntry(relpath=rel, display_path=rel, size=1, mtime_ns=1, sha256="f")
    descriptors = {
        "mod/fx.mod": ModDescriptor(registry_id="mod/fx.mod", name="Fx Mod", path=mod_dir, supported_version="v4.5.*")
    }
    playset = Playset(
        slug="default",
        name="Default",
        source="codex",
        updated_at="2026-12-21T00:00:00Z",
        items=[PlaysetItem(type="mod", registry_id="mod/fx.mod", enabled=True)],
    )
    layers = [
        VfsLayerInput(0, "__vanilla__", "Vanilla", None, None, (), LayerManifest("__vanilla__", "dir")),
        VfsLayerInput(1, "mod/fx.mod", "Fx Mod", mod_dir, None, (), LayerManifest("mod/fx.mod", "dir", files={rel: fe})),
    ]
    wi = WorldIndex(layers=layers, active_files={rel: (1, fe)}, conflicts=[])
    gv = GameVersionInfo(version="Cygnus v4.5.4", raw_version="4.5.4", mods_compatibility_version="4.5")
    report, _ = audit_baseline(
        playset=playset,
        world_index=wi,
        descriptors=descriptors,
        steam_items={},
        game_version=gv,
        user_dir=tmp_path,
        include_error_log=True,
    )
    log_findings = [f for f in report.findings if f.code == "engine_log_errors"]
    assert len(log_findings) == 1
    assert log_findings[0].registry_ids == ("mod/fx.mod",)
    assert rel in log_findings[0].detail


def test_baseline_remaining_checks_and_ro_sqlite(tmp_path: Path):
    import sqlite3
    from stellaris_codex.index.cache import LayerManifest
    from stellaris_codex.index.resolver import WorldIndex
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import ConflictRecord, FileEntry, Playset, PlaysetItem, ProvenanceEntry
    from stellaris_codex.patch.workspace import PatchWorkspace
    from stellaris_codex.validate.baseline import audit_baseline

    # Set up launcher-v2.sqlite with one registered mod and leave mod/local_unreg.mod unregistered
    db_path = tmp_path / "launcher-v2.sqlite"
    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE mods (id TEXT PRIMARY KEY, gameRegistryId TEXT)")
    con.execute("INSERT INTO mods (id, gameRegistryId) VALUES ('m1', 'mod/reg_local.mod')")
    con.commit()
    con.close()

    # Set up PatchWorkspace with one patch needing deploy and another deployed but not in playset
    patches_root = tmp_path / "codex_patches"
    ws = PatchWorkspace(patches_root)
    ws.create_patch("Needs Deploy", slug="needs_deploy")
    ws.set_deploy_state("needs_deploy", "0" * 40)
    ws.create_patch("Not In Playset", slug="not_in_playset")
    sha_nip = ws.get_patch_latest_sha("not_in_playset")
    ws.set_deploy_state("not_in_playset", sha_nip)

    dir_dup1 = tmp_path / "dup1"
    dir_dup2 = tmp_path / "dup2"
    dir_dead = tmp_path / "dead"
    dir_major = tmp_path / "major"
    dir_minor = tmp_path / "minor"
    dir_inv = tmp_path / "inv"
    dir_new = tmp_path / "new"
    dir_unreg = tmp_path / "unreg"
    for d in (dir_dup1, dir_dup2, dir_dead, dir_major, dir_minor, dir_inv, dir_new, dir_unreg):
        d.mkdir()

    descriptors = {
        "mod/missing_files.mod": ModDescriptor(
            registry_id="mod/missing_files.mod",
            name="Missing Files",
            path=tmp_path / "does_not_exist",
            supported_version="v4.5.*",
        ),
        "mod/dup1.mod": ModDescriptor(
            registry_id="mod/dup1.mod",
            name="Same Name",
            remote_file_id="12345",
            path=dir_dup1,
            supported_version="v4.5.*",
        ),
        "mod/dup2.mod": ModDescriptor(
            registry_id="mod/dup2.mod",
            name="  same   name ",
            remote_file_id="12345",
            path=dir_dup2,
            supported_version="v4.5.*",
        ),
        "mod/dead.mod": ModDescriptor(
            registry_id="mod/dead.mod",
            name="Dead Mod",
            path=dir_dead,
            supported_version="v4.5.*",
        ),
        "mod/major.mod": ModDescriptor(
            registry_id="mod/major.mod",
            name="Major Older",
            path=dir_major,
            supported_version="v3.14.*",
            remote_file_id="99999",
        ),
        "mod/minor.mod": ModDescriptor(
            registry_id="mod/minor.mod",
            name="Minor Older",
            path=dir_minor,
            supported_version="v4.4.*",
        ),
        "mod/inv.mod": ModDescriptor(
            registry_id="mod/inv.mod",
            name="Invalid Ver",
            path=dir_inv,
            supported_version="v4.x",
        ),
        "mod/new.mod": ModDescriptor(
            registry_id="mod/new.mod",
            name="Newer Ver",
            path=dir_new,
            supported_version="v4.6.*",
        ),
        "mod/reg_local.mod": ModDescriptor(
            registry_id="mod/reg_local.mod",
            name="Registered Local",
            path=dir_unreg,
            supported_version="v4.5.*",
        ),
    }

    playset = Playset(
        slug="default",
        name="Default",
        source="codex",
        updated_at="2026-12-14T00:00:00Z",
        items=[
            PlaysetItem(type="mod", registry_id="mod/missing_desc.mod", enabled=True),
            *[PlaysetItem(type="mod", registry_id=rid, enabled=True) for rid in descriptors],
        ],
    )

    fe_dead = FileEntry(relpath="common/dead.txt", display_path="common/dead.txt", size=1, mtime_ns=1, sha256="dead")
    fe_dup1 = FileEntry(relpath="common/dup1.txt", display_path="common/dup1.txt", size=1, mtime_ns=1, sha256="d1")
    layers = [
        VfsLayerInput(0, "__vanilla__", "Vanilla", None, None, (), LayerManifest("__vanilla__", "dir")),
        VfsLayerInput(1, "mod/dead.mod", "Dead Mod", dir_dead, None, (), LayerManifest("mod/dead.mod", "dir", files={"common/dead.txt": fe_dead})),
        VfsLayerInput(2, "mod/dup1.mod", "Same Name", dir_dup1, None, (), LayerManifest("mod/dup1.mod", "dir", files={"common/dup1.txt": fe_dup1})),
        VfsLayerInput(3, "mod/dup2.mod", "  same   name ", dir_dup2, None, (), LayerManifest("mod/dup2.mod", "dir")),
        VfsLayerInput(4, "mod/major.mod", "Major Older", dir_major, None, (), LayerManifest("mod/major.mod", "dir")),
        VfsLayerInput(5, "mod/minor.mod", "Minor Older", dir_minor, None, (), LayerManifest("mod/minor.mod", "dir")),
        VfsLayerInput(6, "mod/inv.mod", "Invalid Ver", dir_inv, None, (), LayerManifest("mod/inv.mod", "dir")),
        VfsLayerInput(7, "mod/new.mod", "Newer Ver", dir_new, None, (), LayerManifest("mod/new.mod", "dir")),
        VfsLayerInput(8, "mod/reg_local.mod", "Registered Local", dir_unreg, None, (), LayerManifest("mod/reg_local.mod", "dir")),
    ]

    rp_conflict = ConflictRecord(
        conflict_id="c_rp",
        tier="file",
        scope="mod_conflict",
        rule="REPLACE_PATH",
        category="common",
        key="common/dead.txt",
        resolution_reason="Suppressed by replace_path",
        identical=False,
        winner_layer=2,
        losing_layers=(1,),
        timeline=(
            ProvenanceEntry(1, "Dead Mod", "mod/dead.mod", "common/dead.txt", None, None, "suppressed_by_replace_path"),
            ProvenanceEntry(2, "Same Name", "mod/dup1.mod", "common", None, None, "winner"),
        ),
    )

    wi = WorldIndex(
        layers=layers,
        active_files={"common/dup1.txt": (2, fe_dup1)},
        conflicts=[rp_conflict],
    )

    gv = GameVersionInfo(version="Cygnus v4.5.4", raw_version="4.5.4", mods_compatibility_version="4.5")
    steam_items = {"99999": {"publishedfileid": "99999", "result": 9, "title": "Major Older"}}

    report, _ = audit_baseline(
        playset=playset,
        world_index=wi,
        descriptors=descriptors,
        steam_items=steam_items,
        game_version=gv,
        user_dir=tmp_path,
        patch_workspace=ws,
        include_error_log=False,
    )

    expected_codes = {
        "missing_descriptor",
        "missing_mod_files",
        "duplicate_workshop_id",
        "duplicate_mod_name",
        "dead_mod",
        "replace_path_clobber",
        "major_version_older",
        "minor_version_older",
        "version_invalid",
        "version_newer",
        "workshop_delisted",
        "patch_needs_deploy",
        "patch_not_in_playset",
        "unregistered_local_mod",
    }
    assert expected_codes.issubset(set(report.counts_by_code.keys()))
    assert 0 <= report.summary["health_score"] <= 100
    expected_score = max(
        0,
        100 - min(60, 15 * report.summary["errors"]) - min(40, 2 * report.summary["warnings"]),
    )
    assert report.summary["health_score"] == expected_score

    # Verify findings sorting: severity (error -> warning -> info), then code, then title
    sev_rank = {"error": 0, "warning": 1, "info": 2}
    sort_keys = [(sev_rank[f.severity], f.code, f.title) for f in report.findings]
    assert sort_keys == sorted(sort_keys)


def test_candidate_metadata_separation_and_risk_tiers(tmp_path: Path):
    from stellaris_codex.index.resolver import resolve_world_index
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import Playset, PlaysetItem
    from stellaris_codex.validate.candidates import scan_candidates

    cache_dir = tmp_path / "cache"
    vanilla_dir = tmp_path / "vanilla"
    (vanilla_dir / "common" / "buildings").mkdir(parents=True)
    (vanilla_dir / "common" / "buildings" / "00_vanilla.txt").write_text(
        "building_research_lab = { base_buildtime = 100 }\n", encoding="utf-8"
    )

    active_dir = tmp_path / "mod_active"
    (active_dir / "common" / "buildings").mkdir(parents=True)
    (active_dir / "common" / "buildings" / "01_active.txt").write_text(
        "building_active_hub = { base_buildtime = 200 }\n", encoding="utf-8"
    )
    (active_dir / "common" / "on_actions").mkdir(parents=True)
    (active_dir / "common" / "on_actions" / "01_active_oa.txt").write_text(
        "on_monthly_pulse = { events = { active.1 } }\n", encoding="utf-8"
    )
    (active_dir / "gfx" / "interface").mkdir(parents=True)
    (active_dir / "gfx" / "interface" / "icon.dds").write_bytes(b"DDS_ACTIVE")
    (active_dir / "thumbnail.png").write_bytes(b"PNG_ACTIVE")

    # 1. Clean candidate: shares thumbnail.png + README.md + MERGE on_actions only, missing optional dep
    clean_dir = tmp_path / "mod_clean"
    (clean_dir / "common" / "on_actions").mkdir(parents=True)
    (clean_dir / "common" / "on_actions" / "02_clean_oa.txt").write_text(
        "on_monthly_pulse = { events = { clean.1 } }\n", encoding="utf-8"
    )
    (clean_dir / "thumbnail.png").write_bytes(b"PNG_CLEAN")
    (clean_dir / "README.md").write_text("hello", encoding="utf-8")

    # 2. Caution candidate: gfx/ collision only + Steam confirmation/warning/delisted/outdated
    caution_dir = tmp_path / "mod_caution"
    (caution_dir / "gfx" / "interface").mkdir(parents=True)
    (caution_dir / "gfx" / "interface" / "icon.dds").write_bytes(b"DDS_CAUTION")

    # 3. Conflict candidate: common/buildings object collision
    conflict_dir = tmp_path / "mod_conflict"
    (conflict_dir / "common" / "buildings").mkdir(parents=True)
    (conflict_dir / "common" / "buildings" / "02_conflict.txt").write_text(
        "building_active_hub = { base_buildtime = 300 }\n", encoding="utf-8"
    )

    # 4. Blocked candidate: major_older (3.14 on 4.5)
    blocked_ver_dir = tmp_path / "mod_blocked_ver"
    blocked_ver_dir.mkdir(parents=True)

    # 5. Blocked candidate: missing on disk
    missing_dir = tmp_path / "does_not_exist"

    from stellaris_codex.index.cache import build_or_load_layer_manifest

    vanilla_manifest, _ = build_or_load_layer_manifest(cache_dir, "vanilla", vanilla_dir, None)
    active_manifest, _ = build_or_load_layer_manifest(cache_dir, "mod/active.mod", active_dir, None)

    wi = resolve_world_index(
        [
            VfsLayerInput(0, "vanilla", "Vanilla", vanilla_dir, None, (), vanilla_manifest),
            VfsLayerInput(1, "mod/active.mod", "Active Mod", active_dir, None, (), active_manifest),
        ],
        compat_version="4.5",
    )

    playset = Playset(
        slug="test",
        name="Test",
        source="manual",
        updated_at="",
        items=[
            PlaysetItem(type="mod", registry_id="mod/active.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/caution.mod", enabled=False),
        ],
    )

    descriptors = {
        "mod/active.mod": ModDescriptor(
            registry_id="mod/active.mod", name="Active Mod", supported_version="v4.5.*", path=active_dir
        ),
        "mod/clean.mod": ModDescriptor(
            registry_id="mod/clean.mod",
            name="Clean Mod",
            supported_version="v4.5.*",
            path=clean_dir,
            dependencies=["Optional Uninstalled Mod"],
        ),
        "mod/caution.mod": ModDescriptor(
            registry_id="mod/caution.mod",
            name="Caution Asset Mod",
            supported_version="v4.5.*",
            remote_file_id="55555",
            path=caution_dir,
        ),
        "mod/conflict.mod": ModDescriptor(
            registry_id="mod/conflict.mod",
            name="Conflict Gameplay Mod",
            supported_version="v4.5.*",
            path=conflict_dir,
        ),
        "mod/blocked_ver.mod": ModDescriptor(
            registry_id="mod/blocked_ver.mod",
            name="Old 3.14 Mod",
            supported_version="v3.14.*",
            path=blocked_ver_dir,
        ),
        "mod/blocked_missing.mod": ModDescriptor(
            registry_id="mod/blocked_missing.mod",
            name="Missing Disk Mod",
            supported_version="v4.5.*",
            path=missing_dir,
        ),
    }

    gv = GameVersionInfo(version="Cygnus v4.5.4", raw_version="4.5.4", mods_compatibility_version="4.5")
    steam_items = {
        "55555": {
            "publishedfileid": "55555",
            "title": "Caution Asset Mod",
            "description": "Updated for 4.5. This mod is abandoned.",
            "time_updated": 2000,
            "result": 9,
        }
    }

    report = scan_candidates(
        playset=playset,
        world_index=wi,
        descriptors=descriptors,
        cache_dir=cache_dir,
        steam_items=steam_items,
        game_version=gv,
        user_dir=tmp_path,
        acf_installed_times={"55555": 1000},
        acf_latest_times={"55555": 2000},
    )

    assert report.scanned is True
    assert report.total_candidates == 5
    assert report.scanned_count == 5
    assert report.tier_counts == {"Blocked": 2, "Conflict": 1, "Caution": 1, "Clean": 1}

    by_id = {item.registry_id: item for item in report.items}
    assert "mod/active.mod" not in by_id

    assert by_id["mod/clean.mod"].risk_tier == "Clean"
    assert by_id["mod/clean.mod"].mod_file_conflicts == 0
    assert by_id["mod/clean.mod"].mod_object_conflicts == 0
    assert by_id["mod/clean.mod"].asset_conflicts == 0
    assert by_id["mod/clean.mod"].missing_dependencies == ["Optional Uninstalled Mod"]
    assert by_id["mod/clean.mod"].in_playset is False

    caution = by_id["mod/caution.mod"]
    assert caution.risk_tier == "Caution"
    assert caution.asset_conflicts == 1
    assert caution.mod_file_conflicts == 0
    assert caution.mod_object_conflicts == 0
    assert caution.confirmed_for_game is True
    assert caution.author_warning is True
    assert caution.steam_delisted is True
    assert "No Workshop details (may be unlisted, hidden or removed)" in caution.reasons
    assert not any("Delisted" in r for r in caution.reasons)
    assert caution.is_outdated is True
    assert caution.in_playset is True

    conflict = by_id["mod/conflict.mod"]
    assert conflict.risk_tier == "Conflict"
    assert conflict.mod_object_conflicts == 1

    assert by_id["mod/blocked_ver.mod"].risk_tier == "Blocked"
    assert by_id["mod/blocked_ver.mod"].version_detail == "major_older"
    assert by_id["mod/blocked_missing.mod"].risk_tier == "Blocked"

    # Verify deterministic sort order: Blocked -> Conflict -> Caution -> Clean
    tiers_in_order = [item.risk_tier for item in report.items]
    assert tiers_in_order == ["Blocked", "Blocked", "Conflict", "Caution", "Clean"]


def test_candidate_cross_folder_localisation_collision(tmp_path: Path):
    from stellaris_codex.index.cache import build_or_load_layer_manifest
    from stellaris_codex.index.resolver import resolve_world_index
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import Playset, PlaysetItem
    from stellaris_codex.validate.candidates import scan_candidates

    cache_dir = tmp_path / "cache"
    vanilla_dir = tmp_path / "vanilla"
    (vanilla_dir / "localisation" / "english").mkdir(parents=True)
    (vanilla_dir / "localisation" / "english" / "vanilla_l_english.yml").write_text(
        'l_english:\n VANILLA_KEY:0 "Vanilla"\n', encoding="utf-8-sig"
    )

    active_dir = tmp_path / "mod_active"
    (active_dir / "localisation" / "english").mkdir(parents=True)
    (active_dir / "localisation" / "english" / "mod_l_english.yml").write_text(
        'l_english:\n SHARED_KEY:0 "Active"\n', encoding="utf-8-sig"
    )

    cand_dir = tmp_path / "mod_cand"
    (cand_dir / "localisation" / "replace").mkdir(parents=True)
    (cand_dir / "localisation" / "replace" / "test_l_english.yml").write_text(
        'l_english:\n SHARED_KEY:0 "Candidate Replace"\n', encoding="utf-8-sig"
    )

    vanilla_manifest, _ = build_or_load_layer_manifest(cache_dir, "vanilla", vanilla_dir, None)
    active_manifest, _ = build_or_load_layer_manifest(cache_dir, "mod/active.mod", active_dir, None)

    wi = resolve_world_index(
        [
            VfsLayerInput(0, "vanilla", "Vanilla", vanilla_dir, None, (), vanilla_manifest),
            VfsLayerInput(1, "mod/active.mod", "Active Mod", active_dir, None, (), active_manifest),
        ],
        compat_version="4.5",
    )

    playset = Playset(
        slug="test",
        name="Test",
        source="manual",
        updated_at="",
        items=[PlaysetItem(type="mod", registry_id="mod/active.mod", enabled=True)],
    )

    descriptors = {
        "mod/active.mod": ModDescriptor(
            registry_id="mod/active.mod", name="Active Mod", supported_version="v4.5.*", path=active_dir
        ),
        "mod/cand.mod": ModDescriptor(
            registry_id="mod/cand.mod", name="Candidate Replace Mod", supported_version="v4.5.*", path=cand_dir
        ),
    }

    report = scan_candidates(
        playset=playset,
        world_index=wi,
        descriptors=descriptors,
        cache_dir=cache_dir,
        game_version=GameVersionInfo(version="Cygnus v4.5.4", raw_version="4.5.4", mods_compatibility_version="4.5"),
    )

    assert len(report.items) == 1
    cand = report.items[0]
    assert cand.registry_id == "mod/cand.mod"
    assert cand.mod_object_conflicts >= 1
    assert cand.risk_tier == "Conflict"


def test_whatif_read_only_deltas_and_error_log_isolation(tmp_path: Path):
    from stellaris_codex.index.cache import build_or_load_layer_manifest
    from stellaris_codex.index.resolver import resolve_world_index
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import Playset, PlaysetItem
    from stellaris_codex.validate.whatif import WhatIfAddMod, WhatIfReorder, WhatIfRequest, simulate_whatif

    cache_dir = tmp_path / "cache"
    vanilla_dir = tmp_path / "vanilla"
    (vanilla_dir / "common" / "buildings").mkdir(parents=True)
    (vanilla_dir / "common" / "buildings" / "00_vanilla.txt").write_text(
        "building_vanilla = { base_buildtime = 50 }\n", encoding="utf-8"
    )

    mod_a_dir = tmp_path / "mod_a"
    (mod_a_dir / "common" / "buildings").mkdir(parents=True)
    (mod_a_dir / "common" / "buildings" / "01_a.txt").write_text(
        "building_shared = { base_buildtime = 100 }\n", encoding="utf-8"
    )
    (mod_a_dir / "common" / "on_actions").mkdir(parents=True)
    (mod_a_dir / "common" / "on_actions" / "01_a.txt").write_text(
        "on_monthly_pulse = { events = { a.1 } }\n", encoding="utf-8"
    )

    mod_b_dir = tmp_path / "mod_b"
    (mod_b_dir / "common" / "buildings").mkdir(parents=True)
    (mod_b_dir / "common" / "buildings" / "02_b.txt").write_text(
        "building_shared = { base_buildtime = 200 }\nbuilding_bc = { base_buildtime = 10 }\n",
        encoding="utf-8",
    )

    mod_c_dir = tmp_path / "mod_c"
    (mod_c_dir / "common" / "buildings").mkdir(parents=True)
    (mod_c_dir / "common" / "buildings" / "03_c.txt").write_text(
        "building_shared = { base_buildtime = 300 }\nbuilding_bc = { base_buildtime = 20 }\n",
        encoding="utf-8",
    )
    (mod_c_dir / "common" / "on_actions").mkdir(parents=True)
    (mod_c_dir / "common" / "on_actions" / "03_c.txt").write_text(
        "on_monthly_pulse = { events = { c.1 } }\n", encoding="utf-8"
    )

    # Static error.log that must NOT leak into What-If audit_delta
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True)
    (logs_dir / "error.log").write_text(
        '[12:00:00][trigger.cpp:100]: Invalid trigger in file: "common/buildings/01_a.txt" line 1\n',
        encoding="utf-8",
    )

    m_van, _ = build_or_load_layer_manifest(cache_dir, "vanilla", vanilla_dir, None)
    m_a, _ = build_or_load_layer_manifest(cache_dir, "mod/a.mod", mod_a_dir, None)
    m_b, _ = build_or_load_layer_manifest(cache_dir, "mod/b.mod", mod_b_dir, None)

    wi = resolve_world_index(
        [
            VfsLayerInput(0, "vanilla", "Vanilla", vanilla_dir, None, (), m_van),
            VfsLayerInput(1, "mod/a.mod", "Mod A", mod_a_dir, None, (), m_a),
            VfsLayerInput(2, "mod/b.mod", "Mod B", mod_b_dir, None, (), m_b),
        ],
        compat_version="4.5",
    )

    playset = Playset(
        slug="main",
        name="Main",
        source="manual",
        updated_at="",
        items=[
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/c.mod", enabled=False),
        ],
    )
    orig_items_snapshot = [(i.registry_id, i.enabled) for i in playset.items]
    orig_conflict_ids = [c.conflict_id for c in wi.conflicts]

    descriptors = {
        "mod/a.mod": ModDescriptor(registry_id="mod/a.mod", name="Mod A", supported_version="v4.5.*", path=mod_a_dir),
        "mod/b.mod": ModDescriptor(registry_id="mod/b.mod", name="Mod B", supported_version="v4.5.*", path=mod_b_dir),
        "mod/c.mod": ModDescriptor(registry_id="mod/c.mod", name="Mod C", supported_version="v4.5.*", path=mod_c_dir),
    }

    # Disable B, add C at top (so C < A in load order, wait: 03_c.txt > 01_a.txt in LIOS basename!
    # Wait: in common/buildings (LIOS), basename "03_c.txt" > "01_a.txt" regardless of layer order,
    # whereas in baseline B ("02_b.txt") won over A ("01_a.txt"). So winner changes from Mod B to Mod C!)
    # Also test reorder_moves on A.
    req = WhatIfRequest(
        disable_mods=["mod/b.mod"],
        reorder_moves=[WhatIfReorder(registry_id="mod/a.mod", target_index=0)],
        add_mods=[WhatIfAddMod(registry_id="mod/c.mod", placement="top")],
    )

    gv = GameVersionInfo(version="Cygnus v4.5.4", raw_version="4.5.4", mods_compatibility_version="4.5")
    report = simulate_whatif(
        playset=playset,
        baseline_world_index=wi,
        descriptors=descriptors,
        request=req,
        cache_dir=cache_dir,
        steam_items={},
        game_version=gv,
        user_dir=tmp_path,
    )

    assert report.simulated_enabled_order == ["mod/c.mod", "mod/a.mod"]
    # Winner for building_shared changed from Mod B to Mod C
    assert report.summary["winner_changed_count"] == 1
    assert report.winner_changed[0]["key"] == "building_shared"
    assert report.winner_changed[0]["before_winner"] == "Mod B"
    assert report.winner_changed[0]["after_winner"] == "Mod C"

    # additive_merge on_actions must NOT appear in new_conflicts
    assert report.summary["new_conflicts_count"] == 0
    assert report.summary["resolved_conflicts_count"] == 0

    # error.log must NOT contaminate audit_delta
    all_delta_codes = {
        f.code for f in report.audit_delta["new_findings"] + report.audit_delta["resolved_findings"]
    }
    assert "engine_log_errors" not in all_delta_codes

    # Strict read-only check: original playset & world_index untouched
    assert [(i.registry_id, i.enabled) for i in playset.items] == orig_items_snapshot
    assert [c.conflict_id for c in wi.conflicts] == orig_conflict_ids


def test_whatif_excludes_identical_conflicts_from_deltas(tmp_path: Path):
    from stellaris_codex.index.cache import build_or_load_layer_manifest
    from stellaris_codex.index.resolver import resolve_world_index
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import Playset, PlaysetItem
    from stellaris_codex.validate.whatif import WhatIfRequest, simulate_whatif

    cache_dir = tmp_path / ".cache"
    vanilla_dir = tmp_path / "vanilla"
    mod_a = tmp_path / "mod_a"
    mod_b = tmp_path / "mod_b"
    vanilla_dir.mkdir(parents=True)
    for d in (mod_a, mod_b):
        (d / "common" / "buildings").mkdir(parents=True)
        (d / "common" / "buildings" / "00_same.txt").write_text(
            "building_identical = { cost = 100 }\n", encoding="utf-8"
        )

    descriptors = {
        "mod/a.mod": ModDescriptor("mod/a.mod", "Mod A", path=mod_a, supported_version="4.5.*"),
        "mod/b.mod": ModDescriptor("mod/b.mod", "Mod B", path=mod_b, supported_version="4.5.*"),
    }
    playset = Playset(
        slug="test",
        name="Test",
        source="local",
        updated_at="2026-12-15T00:00:00Z",
        items=[
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),
        ],
    )
    layers = [
        VfsLayerInput(0, "vanilla", "Vanilla", vanilla_dir, None, (), build_or_load_layer_manifest(cache_dir, "vanilla", vanilla_dir, None)[0]),
        VfsLayerInput(1, "mod/a.mod", "Mod A", mod_a, None, (), build_or_load_layer_manifest(cache_dir, "mod_a", mod_a, None)[0]),
        VfsLayerInput(2, "mod/b.mod", "Mod B", mod_b, None, (), build_or_load_layer_manifest(cache_dir, "mod_b", mod_b, None)[0]),
    ]
    wi = resolve_world_index(layers, compat_version="4.5")
    assert any(c.identical for c in wi.conflicts)

    gv = GameVersionInfo(version="Cygnus v4.5.4", raw_version="4.5.4", mods_compatibility_version="4.5")
    report = simulate_whatif(
        playset=playset,
        baseline_world_index=wi,
        descriptors=descriptors,
        request=WhatIfRequest(disable_mods=["mod/b.mod"]),
        cache_dir=cache_dir,
        steam_items={},
        game_version=gv,
        user_dir=tmp_path,
    )
    assert report.summary["resolved_conflicts_count"] == 0
    assert report.summary["new_conflicts_count"] == 0


def test_directed_mutual_dependency_finding_ids_are_unique_and_duplicate_playset_mods_deduped(
    tmp_path: Path,
):
    from stellaris_codex.index.cache import LayerManifest
    from stellaris_codex.index.resolver import WorldIndex
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import FileEntry, Playset, PlaysetItem
    from stellaris_codex.validate.baseline import audit_baseline

    alpha_dir = tmp_path / "alpha"
    beta_dir = tmp_path / "beta"
    alpha_dir.mkdir()
    beta_dir.mkdir()

    descriptors = {
        "mod/alpha.mod": ModDescriptor(
            registry_id="mod/alpha.mod",
            name="Mod Alpha",
            path=alpha_dir,
            supported_version="v4.4.*",
            dependencies=["Mod Beta [4.5]", "Uninstalled Optional Mod"],
        ),
        "mod/beta.mod": ModDescriptor(
            registry_id="mod/beta.mod",
            name="Mod Beta",
            path=beta_dir,
            supported_version="v4.5.*",
            dependencies=["Mod Alpha (4.5)"],
        ),
    }

    # Include a duplicate enabled PlaysetItem for mod/alpha.mod to ensure audit_baseline
    # deduplicates enabled_regs on first occurrence and emits zero duplicate finding_ids.
    playset = Playset(
        slug="mutual",
        name="Mutual",
        source="manual",
        updated_at="2026-12-19T00:00:00Z",
        items=[
            PlaysetItem(type="mod", registry_id="mod/alpha.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/beta.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/alpha.mod", enabled=True),
        ],
    )

    fe_a = FileEntry("common/a.txt", "common/a.txt", 1, 1, "ha")
    fe_b = FileEntry("common/b.txt", "common/b.txt", 1, 1, "hb")
    wi = WorldIndex(
        layers=[
            VfsLayerInput(0, "vanilla", "Vanilla", None, None, (), LayerManifest("vanilla", "dir")),
            VfsLayerInput(
                1,
                "mod/alpha.mod",
                "Mod Alpha",
                alpha_dir,
                None,
                (),
                LayerManifest("mod/alpha.mod", "dir", files={"common/a.txt": fe_a}),
            ),
            VfsLayerInput(
                2,
                "mod/beta.mod",
                "Mod Beta",
                beta_dir,
                None,
                (),
                LayerManifest("mod/beta.mod", "dir", files={"common/b.txt": fe_b}),
            ),
        ],
        active_files={"common/a.txt": (1, fe_a), "common/b.txt": (2, fe_b)},
        conflicts=[],
    )

    gv = GameVersionInfo(
        version="Cygnus v4.5.4", raw_version="4.5.4", mods_compatibility_version="4.5"
    )
    report, _ = audit_baseline(
        playset=playset,
        world_index=wi,
        descriptors=descriptors,
        steam_items={},
        game_version=gv,
        user_dir=None,
        include_error_log=False,
    )

    mismatches = [f for f in report.findings if f.code == "dependency_name_mismatch"]
    assert len(mismatches) == 2
    assert mismatches[0].finding_id != mismatches[1].finding_id
    assert {f.registry_ids for f in mismatches} == {
        ("mod/alpha.mod", "mod/beta.mod"),
        ("mod/beta.mod", "mod/alpha.mod"),
    }

    late = [f for f in report.findings if f.code == "late_dependency"]
    assert len(late) == 1
    assert late[0].registry_ids == ("mod/alpha.mod", "mod/beta.mod")

    # Zero duplicate finding_ids even with duplicate playset mod items
    all_ids = [f.finding_id for f in report.findings]
    assert len(all_ids) == len(set(all_ids))
    assert len([f for f in report.findings if f.code == "minor_version_older"]) == 1
    assert len([f for f in report.findings if f.code == "missing_dependency"]) == 1


def test_baseline_overlay_evidence_hash_resurfaces_on_growth_but_ignores_layer_shift(
    tmp_path: Path,
):
    from stellaris_codex.index.cache import LayerManifest
    from stellaris_codex.index.resolver import WorldIndex
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import FileEntry, Playset, PlaysetItem
    from stellaris_codex.validate.baseline import audit_baseline, overlay_baseline_triage

    mod_zero_dir = tmp_path / "mod_zero"
    mod_a_dir = tmp_path / "mod_a"
    mod_b_dir = tmp_path / "mod_b"
    for d in (mod_zero_dir, mod_a_dir, mod_b_dir):
        d.mkdir()

    logs_dir = tmp_path / "user" / "logs"
    logs_dir.mkdir(parents=True)
    error_log = logs_dir / "error.log"
    error_log.write_text(
        '[12:00:00][trigger.cpp:10]: Bad trigger in file: "common/buildings/01_a.txt" line 1\n',
        encoding="utf-8",
    )

    descriptors = {
        "mod/zero.mod": ModDescriptor(
            registry_id="mod/zero.mod",
            name="Mod Zero",
            path=mod_zero_dir,
            supported_version="v4.5.*",
        ),
        "mod/a.mod": ModDescriptor(
            registry_id="mod/a.mod",
            name="Mod A",
            path=mod_a_dir,
            supported_version="v4.5.*",
            dependencies=["Mod B", "Missing Opt 1"],
        ),
        "mod/b.mod": ModDescriptor(
            registry_id="mod/b.mod",
            name="Mod B",
            path=mod_b_dir,
            supported_version="v3.14.*",
        ),
    }

    fe_z = FileEntry("common/z.txt", "common/z.txt", 1, 1, "hz")
    fe_a = FileEntry("common/buildings/01_a.txt", "common/buildings/01_a.txt", 1, 1, "ha")
    fe_a2 = FileEntry("common/buildings/01_a_extra.txt", "common/buildings/01_a_extra.txt", 1, 1, "ha2")
    fe_b = FileEntry("common/buildings/02_b.txt", "common/buildings/02_b.txt", 1, 1, "hb")

    playset_v1 = Playset(
        slug="main",
        name="Main",
        source="manual",
        updated_at="2026-12-19T00:00:00Z",
        items=[
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),
        ],
    )
    wi_v1 = WorldIndex(
        layers=[
            VfsLayerInput(0, "vanilla", "Vanilla", None, None, (), LayerManifest("vanilla", "dir")),
            VfsLayerInput(
                1,
                "mod/a.mod",
                "Mod A",
                mod_a_dir,
                None,
                (),
                LayerManifest(
                    "mod/a.mod",
                    "dir",
                    files={
                        "common/buildings/01_a.txt": fe_a,
                        "common/buildings/01_a_extra.txt": fe_a2,
                    },
                ),
            ),
            VfsLayerInput(
                2,
                "mod/b.mod",
                "Mod B",
                mod_b_dir,
                None,
                (),
                LayerManifest("mod/b.mod", "dir", files={"common/buildings/02_b.txt": fe_b}),
            ),
        ],
        active_files={
            "common/buildings/01_a.txt": (1, fe_a),
            "common/buildings/01_a_extra.txt": (1, fe_a2),
            "common/buildings/02_b.txt": (2, fe_b),
        },
        conflicts=[],
    )

    gv_45 = GameVersionInfo("Cygnus v4.5.4", "4.5.4", "4.5")
    report_v1, _ = audit_baseline(
        playset=playset_v1,
        world_index=wi_v1,
        descriptors=descriptors,
        steam_items={},
        game_version=gv_45,
        user_dir=tmp_path / "user",
        include_error_log=True,
    )
    codes_v1 = {f.code for f in report_v1.findings}
    assert {"late_dependency", "engine_log_errors", "missing_dependency", "major_version_older"} <= codes_v1

    ignored_map = {
        f"baseline:{f.finding_id}": {
            "source": "baseline",
            "finding_id": f.finding_id,
            "evidence_hash": f.evidence_hash,
            "code": f.code,
            "ignored_at": "2026-12-19T09:00:00Z",
        }
        for f in report_v1.findings
    }

    overlaid_hidden = overlay_baseline_triage(report_v1, ignored_map, include_ignored=False)
    assert overlaid_hidden["findings"] == []
    assert overlaid_hidden["ignored_count"] == len(report_v1.findings)
    assert overlaid_hidden["summary"] == {
        "errors": 0,
        "warnings": 0,
        "infos": 0,
        "total_findings": 0,
        "health_score": 100,
    }
    assert overlaid_hidden["counts_by_code"] == {}

    overlaid_shown = overlay_baseline_triage(report_v1, ignored_map, include_ignored=True)
    assert len(overlaid_shown["findings"]) == len(report_v1.findings)
    assert all(
        item["ignored"] is True and item["ignored_at"] == "2026-12-19T09:00:00Z"
        for item in overlaid_shown["findings"]
    )
    assert overlaid_shown["summary"]["total_findings"] == 0
    assert overlaid_shown["summary"]["health_score"] == 100

    # Shift numeric layer indices by inserting Mod Zero at layer 1 -> late_dependency stays ignored!
    playset_shifted = Playset(
        slug="main",
        name="Main",
        source="manual",
        updated_at="2026-12-19T01:00:00Z",
        items=[
            PlaysetItem(type="mod", registry_id="mod/zero.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),
        ],
    )
    wi_shifted = WorldIndex(
        layers=[
            VfsLayerInput(0, "vanilla", "Vanilla", None, None, (), LayerManifest("vanilla", "dir")),
            VfsLayerInput(
                1,
                "mod/zero.mod",
                "Mod Zero",
                mod_zero_dir,
                None,
                (),
                LayerManifest("mod/zero.mod", "dir", files={"common/z.txt": fe_z}),
            ),
            VfsLayerInput(
                2,
                "mod/a.mod",
                "Mod A",
                mod_a_dir,
                None,
                (),
                LayerManifest(
                    "mod/a.mod",
                    "dir",
                    files={
                        "common/buildings/01_a.txt": fe_a,
                        "common/buildings/01_a_extra.txt": fe_a2,
                    },
                ),
            ),
            VfsLayerInput(
                3,
                "mod/b.mod",
                "Mod B",
                mod_b_dir,
                None,
                (),
                LayerManifest("mod/b.mod", "dir", files={"common/buildings/02_b.txt": fe_b}),
            ),
        ],
        active_files={
            "common/z.txt": (1, fe_z),
            "common/buildings/01_a.txt": (2, fe_a),
            "common/buildings/01_a_extra.txt": (2, fe_a2),
            "common/buildings/02_b.txt": (3, fe_b),
        },
        conflicts=[],
    )
    report_shifted, _ = audit_baseline(
        playset=playset_shifted,
        world_index=wi_shifted,
        descriptors=descriptors,
        steam_items={},
        game_version=gv_45,
        user_dir=tmp_path / "user",
        include_error_log=True,
    )
    overlaid_shifted = overlay_baseline_triage(report_shifted, ignored_map, include_ignored=False)
    assert overlaid_shifted["findings"] == []
    assert overlaid_shifted["ignored_count"] == len(report_v1.findings)

    # Repeated error.log lines on the SAME affected path keep engine_log_errors ignored.
    error_log.write_text(
        '[12:00:00][trigger.cpp:10]: Bad trigger in file: "common/buildings/01_a.txt" line 1\n'
        '[12:01:00][trigger.cpp:20]: Second error in file: "common/buildings/01_a.txt" line 5\n',
        encoding="utf-8",
    )
    report_same_path, _ = audit_baseline(
        playset=playset_shifted,
        world_index=wi_shifted,
        descriptors=descriptors,
        steam_items={},
        game_version=gv_45,
        user_dir=tmp_path / "user",
        include_error_log=True,
    )
    overlaid_same_path = overlay_baseline_triage(
        report_same_path, ignored_map, include_ignored=False
    )
    assert overlaid_same_path["findings"] == []
    assert overlaid_same_path["ignored_count"] == len(report_v1.findings)

    # Now add a NEW affected path in error.log, another missing dependency, and bump target game version -> resurface!
    error_log.write_text(
        '[12:00:00][trigger.cpp:10]: Bad trigger in file: "common/buildings/01_a.txt" line 1\n'
        '[12:02:00][trigger.cpp:30]: New file error in file: "common/buildings/01_a_extra.txt" line 2\n',
        encoding="utf-8",
    )
    descriptors["mod/a.mod"].dependencies.append("Missing Opt 2")
    gv_46 = GameVersionInfo("Next v4.6.0", "4.6.0", "4.6")

    report_grown, _ = audit_baseline(
        playset=playset_shifted,
        world_index=wi_shifted,
        descriptors=descriptors,
        steam_items={},
        game_version=gv_46,
        user_dir=tmp_path / "user",
        include_error_log=True,
    )
    overlaid_grown = overlay_baseline_triage(report_grown, ignored_map, include_ignored=False)
    resurfaced_codes = {item["code"] for item in overlaid_grown["findings"]}
    assert "engine_log_errors" in resurfaced_codes
    assert "missing_dependency" in resurfaced_codes
    assert "major_version_older" in resurfaced_codes
    # late_dependency did NOT grow or change mods, so it stays ignored
    assert "late_dependency" not in resurfaced_codes
    assert overlaid_grown["ignored_count"] == 1

    # Changing the dependency name in Mod A's descriptor (still matching Mod B) expires late_dependency ignore!
    descriptors["mod/a.mod"].dependencies = ["Mod B [4.5]", "Missing Opt 1", "Missing Opt 2"]
    report_dep_renamed, _ = audit_baseline(
        playset=playset_shifted,
        world_index=wi_shifted,
        descriptors=descriptors,
        steam_items={},
        game_version=gv_46,
        user_dir=tmp_path / "user",
        include_error_log=True,
    )
    overlaid_dep_renamed = overlay_baseline_triage(
        report_dep_renamed, ignored_map, include_ignored=False
    )
    assert "late_dependency" in {item["code"] for item in overlaid_dep_renamed["findings"]}
    assert overlaid_dep_renamed["ignored_count"] == 0

    # Also verify replace_path_clobber and vanilla_wins_fios evidence_hash growth re-surfaces
    from stellaris_codex.model.types import ConflictRecord, ProvenanceEntry

    def _make_wi_with_clobber_and_fios(extra: bool) -> WorldIndex:
        conflicts = [
            ConflictRecord(
                conflict_id="rp1",
                tier="file",
                scope="mod_conflict",
                rule="REPLACE_PATH",
                category="common/buildings",
                key="common/buildings/01_a.txt",
                resolution_reason="replace_path",
                identical=False,
                winner_layer=3,
                losing_layers=(2,),
                timeline=(
                    ProvenanceEntry(2, "Mod A", "mod/a.mod", "common/buildings/01_a.txt", None, None, "suppressed_by_replace_path"),
                    ProvenanceEntry(3, "Mod B", "mod/b.mod", "common/buildings", None, None, "winner"),
                ),
            ),
            ConflictRecord(
                conflict_id="fios1",
                tier="object",
                scope="vanilla_wins",
                rule="FIOS",
                category="common/pop_categories",
                key="pop_cat_1",
                resolution_reason="FIOS",
                identical=False,
                winner_layer=0,
                losing_layers=(2,),
                timeline=(
                    ProvenanceEntry(0, "Vanilla", "vanilla", "common/pop_categories/00_van.txt", 1, 5, "winner"),
                    ProvenanceEntry(2, "Mod A", "mod/a.mod", "common/pop_categories/zz_a.txt", 1, 5, "overridden"),
                ),
            ),
        ]
        if extra:
            conflicts.append(
                ConflictRecord(
                    conflict_id="fios2",
                    tier="object",
                    scope="vanilla_wins",
                    rule="FIOS",
                    category="common/pop_categories",
                    key="pop_cat_2",
                    resolution_reason="FIOS",
                    identical=False,
                    winner_layer=0,
                    losing_layers=(2,),
                    timeline=(
                        ProvenanceEntry(0, "Vanilla", "vanilla", "common/pop_categories/00_van.txt", 6, 10, "winner"),
                        ProvenanceEntry(2, "Mod A", "mod/a.mod", "common/pop_categories/zz_a.txt", 6, 10, "overridden"),
                    ),
                )
            )
        return WorldIndex(
            layers=wi_shifted.layers,
            active_files=wi_shifted.active_files,
            conflicts=conflicts,
        )

    rep_cf1, _ = audit_baseline(
        playset=playset_shifted,
        world_index=_make_wi_with_clobber_and_fios(False),
        descriptors=descriptors,
        steam_items={},
        game_version=gv_45,
        user_dir=None,
        include_error_log=False,
    )
    ig_cf = {
        f"baseline:{f.finding_id}": {
            "source": "baseline",
            "finding_id": f.finding_id,
            "evidence_hash": f.evidence_hash,
        }
        for f in rep_cf1.findings
        if f.code in ("replace_path_clobber", "vanilla_wins_fios")
    }
    assert len(ig_cf) == 2
    rep_cf2, _ = audit_baseline(
        playset=playset_shifted,
        world_index=_make_wi_with_clobber_and_fios(True),
        descriptors=descriptors,
        steam_items={},
        game_version=gv_45,
        user_dir=None,
        include_error_log=False,
    )
    ov_cf2 = overlay_baseline_triage(rep_cf2, ig_cf, include_ignored=False)
    ov_cf2_codes = {item["code"] for item in ov_cf2["findings"]}
    assert "replace_path_clobber" not in ov_cf2_codes
    assert "vanilla_wins_fios" in ov_cf2_codes


def test_script_impact_overlay_backfills_and_recomputes_exactly_under_500_cap():
    from stellaris_codex.validate.script_impact import (
        ScriptCallSite,
        ScriptImpactFinding,
        ScriptImpactReport,
        _build_override_groups,
        overlay_script_impact_triage,
        script_impact_evidence_hash,
    )

    site = ScriptCallSite(relpath="common/scripted_effects/00_test.txt", line=10, context="x = yes")
    synthetic: list[ScriptImpactFinding] = []

    # 5 missing_reference errors on mod/err.mod (appear in top 500)
    for i in range(5):
        synthetic.append(
            ScriptImpactFinding(
                finding_id=f"err_fid_{i:04d}_abcd",
                kind="missing_reference",
                severity="error",
                tier="script",
                rule="MISSING_REF",
                affected_layer=1,
                affected_mod="Mod Err",
                affected_registry_id="mod/err.mod",
                winning_layer=0,
                winning_mod="",
                winning_registry_id="",
                category="common/technology",
                symbol=f"tech_missing_{i}",
                conflict_id=None,
                source_relpath=site.relpath,
                title=f"Missing technology tech_missing_{i}",
                detail="Missing tech",
                call_site_count=3,
                sample_call_sites=[site],
            )
        )

    # 500 overridden_dependency info findings on mod/a.mod -> mod/b.mod (indices 5..504)
    for i in range(500):
        synthetic.append(
            ScriptImpactFinding(
                finding_id=f"ovr_fid_{i:04d}_abcd",
                kind="overridden_dependency",
                severity="info",
                tier="object",
                rule="LIOS",
                affected_layer=2,
                affected_mod="Mod A",
                affected_registry_id="mod/a.mod",
                winning_layer=3,
                winning_mod="Mod B",
                winning_registry_id="mod/b.mod",
                category="common/buildings",
                symbol=f"b_shared_{i:03d}",
                conflict_id=f"cid_{i:04d}",
                source_relpath="common/buildings/00_a.txt",
                title=f"Overridden building b_shared_{i:03d}",
                detail="Overridden",
                call_site_count=1,
                sample_call_sites=[site],
            )
        )

    assert len(synthetic) == 505
    report = ScriptImpactReport(
        scanned=True,
        playset_slug="default",
        generated_at="2026-12-19T09:00:00Z",
        elapsed_ms=42,
        affected_mod_count=2,
        scanned_file_count=12,
        truncated=True,
        total_findings=505,
        summary={
            "total": 505,
            "errors": 5,
            "warnings": 0,
            "infos": 500,
            "missing_reference": 5,
            "broken_reference": 0,
            "dropped_producer": 0,
            "overridden_dependency": 500,
        },
        override_groups=_build_override_groups(synthetic),
        findings=synthetic[:500],
        all_findings=tuple(synthetic),
    )

    # Ignore 10 findings in the top 500 (all 5 errors on mod/err.mod + first 5 overrides on mod/a.mod)
    to_ignore = synthetic[:10]
    ignored_map = {
        f"script_impact:{f.finding_id}": {
            "source": "script_impact",
            "finding_id": f.finding_id,
            "evidence_hash": script_impact_evidence_hash(f),
            "ignored_at": "2026-12-19T09:05:00Z",
        }
        for f in to_ignore
    }

    overlaid = overlay_script_impact_triage(report, ignored_map, include_ignored=False)
    assert "all_findings" not in overlaid
    assert overlaid["total_findings"] == 495
    assert len(overlaid["findings"]) == 495
    assert overlaid["truncated"] is False
    assert overlaid["ignored_count"] == 10
    assert overlaid["affected_mod_count"] == 1
    assert overlaid["summary"] == {
        "total": 495,
        "errors": 0,
        "warnings": 0,
        "infos": 495,
        "missing_reference": 0,
        "broken_reference": 0,
        "dropped_producer": 0,
        "overridden_dependency": 495,
    }
    assert len(overlaid["override_groups"]) == 1
    assert overlaid["override_groups"][0]["finding_count"] == 495
    # Verify findings 500..504 backfilled into the visible list
    visible_ids = {item["finding_id"] for item in overlaid["findings"]}
    for backfilled in synthetic[500:]:
        assert backfilled.finding_id in visible_ids
    assert all(item["ignored"] is False and item["ignored_at"] is None for item in overlaid["findings"])

    # With include_ignored=True, visible pool is 505 -> capped at 500 with truncated=True,
    # while summary/total_findings/affected_mod_count/override_groups stay active-only!
    overlaid_all = overlay_script_impact_triage(report, ignored_map, include_ignored=True)
    assert "all_findings" not in overlaid_all
    assert len(overlaid_all["findings"]) == 500
    assert overlaid_all["truncated"] is True
    assert overlaid_all["ignored_count"] == 10
    assert overlaid_all["total_findings"] == 495
    assert overlaid_all["affected_mod_count"] == 1
    assert overlaid_all["summary"] == overlaid["summary"]
    assert overlaid_all["override_groups"] == overlaid["override_groups"]
    assert sum(1 for item in overlaid_all["findings"] if item["ignored"]) == 10

    # Unscanned report omits all_findings and includes ignored_count == 0
    unscanned = ScriptImpactReport(
        scanned=False,
        playset_slug="default",
        generated_at="",
        elapsed_ms=0,
        affected_mod_count=0,
        scanned_file_count=0,
        truncated=False,
        total_findings=0,
        summary={"total": 0},
        override_groups=[],
        findings=[],
    )
    overlaid_unscanned = overlay_script_impact_triage(unscanned, ignored_map)
    assert overlaid_unscanned["scanned"] is False
    assert overlaid_unscanned["ignored_count"] == 0
    assert "all_findings" not in overlaid_unscanned

    # Growing call_site_count invalidates script_impact_evidence_hash and resurfaces the finding
    grown_err = ScriptImpactFinding(
        **{**synthetic[0].__dict__, "call_site_count": synthetic[0].call_site_count + 1}
    )
    grown_report = ScriptImpactReport(
        **{
            **report.__dict__,
            "findings": [grown_err, *synthetic[1:500]],
            "all_findings": (grown_err, *synthetic[1:]),
        }
    )
    overlaid_grown = overlay_script_impact_triage(grown_report, ignored_map, include_ignored=False)
    assert overlaid_grown["ignored_count"] == 9
    assert overlaid_grown["total_findings"] == 496
    assert overlaid_grown["summary"]["errors"] == 1
    assert overlaid_grown["findings"][0]["finding_id"] == grown_err.finding_id


def test_baseline_previously_static_ignores_expire_when_evidence_changes(tmp_path: Path):
    import sqlite3
    from stellaris_codex.index.cache import LayerManifest
    from stellaris_codex.index.resolver import WorldIndex
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import FileEntry, Playset, PlaysetItem
    from stellaris_codex.patch.workspace import PatchWorkspace
    from stellaris_codex.validate.baseline import audit_baseline, overlay_baseline_triage

    # Launcher DB registers other active mods, leaving only mod/local.mod unregistered
    db_path = tmp_path / "launcher-v2.sqlite"
    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE mods (id TEXT PRIMARY KEY, gameRegistryId TEXT)")
    for idx, reg in enumerate(
        (
            "mod/missing.mod",
            "mod/dead.mod",
            "mod/win_a.mod",
            "mod/win_b.mod",
            "mod/codex_patch_stale_patch.mod",
        ),
        start=1,
    ):
        con.execute("INSERT INTO mods (id, gameRegistryId) VALUES (?, ?)", (f"m{idx}", reg))
    con.commit()
    con.close()

    # PatchWorkspace with patch_needs_deploy + patch_not_in_playset
    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch("Stale Patch", slug="stale_patch")
    sha_v1 = ws.get_patch_latest_sha("stale_patch")
    ws.set_deploy_state("stale_patch", "1" * 40)

    ws.create_patch("Unlisted Patch", slug="unlisted_patch")
    unlisted_sha_v1 = ws.get_patch_latest_sha("unlisted_patch")
    ws.set_deploy_state("unlisted_patch", unlisted_sha_v1)

    for name in ("dead", "win_a", "win_b", "delisted", "local_v1", "local_v2", "shift", "dup1", "dup2"):
        (tmp_path / name).mkdir()

    descriptors = {
        "mod/missing.mod": ModDescriptor(
            registry_id="mod/missing.mod",
            name="Missing Mod",
            path=tmp_path / "missing_v1",
            supported_version="v4.5.*",
        ),
        "mod/dead.mod": ModDescriptor(
            registry_id="mod/dead.mod",
            name="Dead Mod",
            path=tmp_path / "dead",
            supported_version="v4.5.*",
        ),
        "mod/win_a.mod": ModDescriptor(
            registry_id="mod/win_a.mod",
            name="Winner A",
            path=tmp_path / "win_a",
            supported_version="v4.5.*",
        ),
        "mod/win_b.mod": ModDescriptor(
            registry_id="mod/win_b.mod",
            name="Winner B",
            path=tmp_path / "win_b",
            supported_version="v4.5.*",
        ),
        "mod/delisted.mod": ModDescriptor(
            registry_id="mod/delisted.mod",
            name="Delisted Mod",
            remote_file_id="555001",
            path=tmp_path / "delisted",
            version="1.0",
            supported_version="v4.5.*",
        ),
        "mod/local.mod": ModDescriptor(
            registry_id="mod/local.mod",
            name="Local Unregistered",
            path=tmp_path / "local_v1",
            version="1.0",
            supported_version="v4.5.*",
        ),
        "mod/dup1.mod": ModDescriptor(
            registry_id="mod/dup1.mod",
            name="Shared Title",
            remote_file_id="777001",
            path=tmp_path / "dup1",
            supported_version="v4.5.*",
        ),
        "mod/dup2.mod": ModDescriptor(
            registry_id="mod/dup2.mod",
            name="  shared   title ",
            remote_file_id="777001",
            path=tmp_path / "dup2",
            supported_version="v4.5.*",
        ),
        "mod/codex_patch_stale_patch.mod": ModDescriptor(
            registry_id="mod/codex_patch_stale_patch.mod",
            name="Stale Patch",
            path=tmp_path / "win_a",
            supported_version="v4.5.*",
        ),
    }

    playset = Playset(
        slug="default",
        name="Default",
        source="manual",
        updated_at="2026-12-20T00:00:00Z",
        items=[PlaysetItem(type="mod", registry_id=rid, enabled=True) for rid in descriptors],
    )
    fe_dead = FileEntry("common/x.txt", "common/x.txt", 10, 1, "sha_dead_1")
    fe_win_a = FileEntry("common/x.txt", "common/x.txt", 12, 2, "sha_win_a")
    fe_win_b = FileEntry("common/x.txt", "common/x.txt", 14, 3, "sha_win_b")
    fe_shift = FileEntry("common/shift.txt", "common/shift.txt", 5, 1, "sha_shift")

    wi_v1 = WorldIndex(
        layers=[
            VfsLayerInput(0, "vanilla", "Vanilla", None, None, (), LayerManifest("vanilla", "dir")),
            VfsLayerInput(
                1,
                "mod/dead.mod",
                "Dead Mod",
                tmp_path / "dead",
                None,
                (),
                LayerManifest("mod/dead.mod", "dir", files={"common/x.txt": fe_dead}),
            ),
            VfsLayerInput(
                2,
                "mod/win_a.mod",
                "Winner A",
                tmp_path / "win_a",
                None,
                (),
                LayerManifest("mod/win_a.mod", "dir", files={"common/x.txt": fe_win_a}),
            ),
            VfsLayerInput(
                3,
                "mod/win_b.mod",
                "Winner B",
                tmp_path / "win_b",
                None,
                (),
                LayerManifest("mod/win_b.mod", "dir"),
            ),
        ],
        active_files={"common/x.txt": (2, fe_win_a)},
        conflicts=[],
    )
    steam_v1 = {"555001": {"publishedfileid": "555001", "result": 9}}
    gv = GameVersionInfo("Cygnus v4.5.4", "4.5.4", "4.5")

    report_v1, _ = audit_baseline(
        playset=playset,
        world_index=wi_v1,
        descriptors=descriptors,
        steam_items=steam_v1,
        game_version=gv,
        user_dir=tmp_path,
        patch_workspace=ws,
        include_error_log=False,
    )
    target_codes = {
        "patch_needs_deploy",
        "patch_not_in_playset",
        "workshop_delisted",
        "dead_mod",
        "missing_mod_files",
        "unregistered_local_mod",
        "duplicate_workshop_id",
        "duplicate_mod_name",
    }
    by_code_v1 = {f.code: f for f in report_v1.findings if f.code in target_codes}
    assert set(by_code_v1) == target_codes
    # None of these findings may fall back to evidence_hash == finding_id!
    for code, finding in by_code_v1.items():
        assert finding.evidence_hash != finding.finding_id, f"{code} used static finding_id hash"

    ignored_map = {
        f"baseline:{f.finding_id}": {
            "source": "baseline",
            "finding_id": f.finding_id,
            "evidence_hash": f.evidence_hash,
            "code": f.code,
            "ignored_at": "2026-12-20T00:00:00Z",
        }
        for f in by_code_v1.values()
    }
    assert (
        overlay_baseline_triage(report_v1, ignored_map, include_ignored=False)["findings"] == []
    )

    # Shifting numeric layer indices with an unrelated earlier mod does NOT expire dead_mod ignore.
    wi_shifted = WorldIndex(
        layers=[
            VfsLayerInput(0, "vanilla", "Vanilla", None, None, (), LayerManifest("vanilla", "dir")),
            VfsLayerInput(
                1,
                "mod/shift.mod",
                "Shift Mod",
                tmp_path / "shift",
                None,
                (),
                LayerManifest("mod/shift.mod", "dir", files={"common/shift.txt": fe_shift}),
            ),
            VfsLayerInput(
                2,
                "mod/dead.mod",
                "Dead Mod",
                tmp_path / "dead",
                None,
                (),
                LayerManifest("mod/dead.mod", "dir", files={"common/x.txt": fe_dead}),
            ),
            VfsLayerInput(
                3,
                "mod/win_a.mod",
                "Winner A",
                tmp_path / "win_a",
                None,
                (),
                LayerManifest("mod/win_a.mod", "dir", files={"common/x.txt": fe_win_a}),
            ),
        ],
        active_files={
            "common/shift.txt": (1, fe_shift),
            "common/x.txt": (3, fe_win_a),
        },
        conflicts=[],
    )
    report_shifted, _ = audit_baseline(
        playset=playset,
        world_index=wi_shifted,
        descriptors=descriptors,
        steam_items=steam_v1,
        game_version=gv,
        user_dir=tmp_path,
        patch_workspace=ws,
        include_error_log=False,
    )
    assert (
        overlay_baseline_triage(report_shifted, ignored_map, include_ignored=False)["findings"]
        == []
    )

    # Now mutate the underlying evidence of every one of the 6 codes:
    # 1. patch_needs_deploy: deploy sha_v1, then commit a new change so patch goes stale again
    ws.set_deploy_state("stale_patch", sha_v1)
    ws.update_patch_meta("stale_patch", description="updated after deploy")
    # 2. patch_not_in_playset: new deployed commit sha for unlisted_patch
    ws.update_patch_meta("unlisted_patch", description="redeployed revision")
    ws.set_deploy_state("unlisted_patch", ws.get_patch_latest_sha("unlisted_patch"))
    # 3. workshop_delisted: descriptor updated to a new Workshop ID (also delisted)
    descriptors["mod/delisted.mod"].remote_file_id = "555002"
    steam_v2 = {"555002": {"publishedfileid": "555002", "result": 9}}
    # 4. dead_mod: now shadowed by Winner B instead of Winner A
    wi_v2 = WorldIndex(
        layers=[
            VfsLayerInput(0, "vanilla", "Vanilla", None, None, (), LayerManifest("vanilla", "dir")),
            VfsLayerInput(
                1,
                "mod/dead.mod",
                "Dead Mod",
                tmp_path / "dead",
                None,
                (),
                LayerManifest("mod/dead.mod", "dir", files={"common/x.txt": fe_dead}),
            ),
            VfsLayerInput(
                2,
                "mod/win_b.mod",
                "Winner B",
                tmp_path / "win_b",
                None,
                (),
                LayerManifest("mod/win_b.mod", "dir", files={"common/x.txt": fe_win_b}),
            ),
        ],
        active_files={"common/x.txt": (2, fe_win_b)},
        conflicts=[],
    )
    # 5. missing_mod_files: descriptor retargeted to a different missing directory
    descriptors["mod/missing.mod"].path = tmp_path / "missing_v2"
    # 6. unregistered_local_mod: local mod retargeted / version bumped
    descriptors["mod/local.mod"].path = tmp_path / "local_v2"
    descriptors["mod/local.mod"].version = "2.0"
    # 7 & 8. duplicate_workshop_id and duplicate_mod_name: shared ID and shared display name change
    descriptors["mod/dup1.mod"].remote_file_id = "777002"
    descriptors["mod/dup2.mod"].remote_file_id = "777002"
    descriptors["mod/dup1.mod"].name = "Renamed Shared Title"
    descriptors["mod/dup2.mod"].name = "renamed shared title"

    report_v2, _ = audit_baseline(
        playset=playset,
        world_index=wi_v2,
        descriptors=descriptors,
        steam_items=steam_v2,
        game_version=gv,
        user_dir=tmp_path,
        patch_workspace=ws,
        include_error_log=False,
    )
    overlaid_v2 = overlay_baseline_triage(report_v2, ignored_map, include_ignored=False)
    resurfaced = {item["code"] for item in overlaid_v2["findings"]}
    assert resurfaced == target_codes
    assert overlaid_v2["ignored_count"] == 0


def test_audit_baseline_patch_source_changed_counts_gates_and_evidence(tmp_path: Path):
    from stellaris_codex.index.cache import LayerManifest
    from stellaris_codex.index.resolver import WorldIndex
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import FileEntry, ObjectDef, Playset, PlaysetItem
    from stellaris_codex.patch.materializer import PatchEntry
    from stellaris_codex.patch.workspace import PatchWorkspace
    from stellaris_codex.validate.baseline import audit_baseline

    mod_dir = tmp_path / "mod_src"
    mod_dir.mkdir()
    ws = PatchWorkspace(tmp_path / "patches")
    ws.create_patch(name="Stale Pack", slug="stale-pack")
    ws.create_patch(name="Unknown Only", slug="unknown-only")

    # Unknown-only patch must NOT emit patch_source_changed
    ws.upsert_entry(
        "unknown-only",
        PatchEntry(
            entry_id="unk1",
            tier="object",
            category="common/buildings",
            key="b_unk",
            rule="LIOS",
            source_relpath="common/buildings/00_b.txt",
            target_filename="zz_codex_patch_unknown-only.txt",
            content="b_unk = {}\n",
        ),
    )

    # Stale pack has 12 stale entries + 1 unknown entry
    for i in range(12):
        ws.upsert_entry(
            "stale-pack",
            PatchEntry(
                entry_id=f"s{i:02d}",
                tier="object",
                category="common/buildings",
                key=f"b_stale_{i:02d}",
                rule="LIOS",
                source_relpath="common/buildings/00_b.txt",
                target_filename="zz_codex_patch_stale-pack.txt",
                content=f"b_stale_{i:02d} = {{}}\n",
                source_registry_id="mod/src.mod",
                source_hash="old_hash",
            ),
        )
    ws.upsert_entry(
        "stale-pack",
        PatchEntry(
            entry_id="unk_mixed",
            tier="object",
            category="common/buildings",
            key="b_unk_mixed",
            rule="LIOS",
            source_relpath="common/buildings/00_b.txt",
            target_filename="zz_codex_patch_stale-pack.txt",
            content="b_unk_mixed = {}\n",
        ),
    )

    objs = [
        ObjectDef(f"b_stale_{i:02d}", "building", 1, 1, "new_hash")
        for i in range(12)
    ]
    fe = FileEntry("common/buildings/00_b.txt", "common/buildings/00_b.txt", 10, 1, "fh", objects=objs)
    wi = WorldIndex(
        layers=[
            VfsLayerInput(0, "vanilla", "Vanilla", None, None, (), LayerManifest("vanilla", "dir")),
            VfsLayerInput(
                1,
                "mod/src.mod",
                "Source Mod",
                mod_dir,
                None,
                (),
                LayerManifest("mod/src.mod", "dir", files={"common/buildings/00_b.txt": fe}),
            ),
        ],
        active_files={"common/buildings/00_b.txt": (1, fe)},
        conflicts=[],
    )
    descriptors = {
        "mod/src.mod": ModDescriptor("mod/src.mod", "Source Mod", path=mod_dir, supported_version="4.5.*"),
    }
    for slug in ("stale-pack", "unknown-only", "other-playset"):
        reg = f"mod/codex_patch_{slug}.mod"
        (tmp_path / f"deployed_{slug}").mkdir()
        descriptors[reg] = ModDescriptor(reg, slug, path=tmp_path / f"deployed_{slug}")
    playset = Playset(
        slug="main",
        name="Main",
        source="manual",
        updated_at="",
        items=[
            PlaysetItem(type="mod", registry_id="mod/src.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/codex_patch_stale-pack.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/codex_patch_unknown-only.mod", enabled=True),
            # Present but disabled: must be skipped like a patch from another playset.
            PlaysetItem(type="mod", registry_id="mod/codex_patch_other-playset.mod", enabled=False),
        ],
    )
    gv = GameVersionInfo("Cygnus v4.5.4", "4.5.4", "4.5")

    # A patch for another playset: its source mod is not in this playset, so every
    # entry would be source_not_in_playset. It must not produce a finding here.
    ws.create_patch(name="Other Playset", slug="other-playset")
    ws.upsert_entry(
        "other-playset",
        PatchEntry(
            entry_id="o1",
            tier="object",
            category="common/buildings",
            key="b_other",
            rule="LIOS",
            source_relpath="common/buildings/00_other.txt",
            target_filename="zz_codex_patch_other-playset.txt",
            content="b_other = {}\n",
            source_registry_id="mod/elsewhere.mod",
            source_hash="h",
        ),
    )

    report, _ = audit_baseline(
        playset=playset,
        world_index=wi,
        descriptors=descriptors,
        steam_items={},
        game_version=gv,
        user_dir=None,
        patch_workspace=ws,
        include_error_log=False,
    )
    stale_findings = [f for f in report.findings if f.code == "patch_source_changed"]
    assert len(stale_findings) == 1
    f = stale_findings[0]
    assert f.severity == "warning"
    assert f.category == "patches"
    assert f.registry_ids == ("mod/codex_patch_stale-pack.mod",)
    assert "12 stale entries" in f.detail
    assert "(+2 more)" in f.detail
    assert "b_unk_mixed" not in f.detail
    assert "b_stale_00 (source_changed)" in f.detail
    assert "b_stale_09 (source_changed)" in f.detail
    assert "b_stale_10" not in f.detail

    # Gate: index_ready=False emits no patch_source_changed
    rep_not_ready, _ = audit_baseline(
        playset=playset,
        world_index=wi,
        descriptors=descriptors,
        steam_items={},
        game_version=gv,
        user_dir=None,
        patch_workspace=ws,
        include_error_log=False,
        index_ready=False,
    )
    assert not any(x.code == "patch_source_changed" for x in rep_not_ready.findings)

    # Gate: playset=None emits no patch_source_changed
    rep_no_ps, _ = audit_baseline(
        playset=None,
        world_index=wi,
        descriptors=descriptors,
        steam_items={},
        game_version=gv,
        user_dir=None,
        patch_workspace=ws,
        include_error_log=False,
    )
    assert not any(x.code == "patch_source_changed" for x in rep_no_ps.findings)

    # Evidence hash changes after partial repair (removing one stale entry)
    ws.delete_entry("stale-pack", "s11")
    rep_repaired, _ = audit_baseline(
        playset=playset,
        world_index=wi,
        descriptors=descriptors,
        steam_items={},
        game_version=gv,
        user_dir=None,
        patch_workspace=ws,
        include_error_log=False,
    )
    f_repaired = next(x for x in rep_repaired.findings if x.code == "patch_source_changed")
    assert "11 stale entries" in f_repaired.detail
    assert f_repaired.evidence_hash != f.evidence_hash


def test_whatif_patch_source_changed_with_active_playset_and_none_playset(tmp_path: Path):
    from stellaris_codex.index.cache import build_or_load_layer_manifest
    from stellaris_codex.index.resolver import resolve_world_index
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import Playset, PlaysetItem
    from stellaris_codex.patch.materializer import PatchEntry
    from stellaris_codex.patch.workspace import PatchWorkspace
    from stellaris_codex.validate.whatif import WhatIfAddMod, WhatIfRequest, simulate_whatif

    cache_dir = tmp_path / "cache"
    vanilla_dir = tmp_path / "vanilla"
    (vanilla_dir / "common" / "buildings").mkdir(parents=True)
    mod_a = tmp_path / "mod_a"
    (mod_a / "common" / "buildings").mkdir(parents=True)
    (mod_a / "common" / "buildings" / "01_a.txt").write_text(
        "building_a = { cost = 100 }\n", encoding="utf-8"
    )
    m_van, _ = build_or_load_layer_manifest(cache_dir, "vanilla", vanilla_dir, None)
    m_a, _ = build_or_load_layer_manifest(cache_dir, "mod/a.mod", mod_a, None)
    obj_hash = m_a.files["common/buildings/01_a.txt"].objects[0].normalized_hash

    wi = resolve_world_index(
        [
            VfsLayerInput(0, "vanilla", "Vanilla", vanilla_dir, None, (), m_van),
            VfsLayerInput(1, "mod/a.mod", "Mod A", mod_a, None, (), m_a),
        ],
        compat_version="4.5",
    )
    patch_dir = tmp_path / "deployed_patch_a"
    patch_dir.mkdir()
    descriptors = {
        "mod/a.mod": ModDescriptor("mod/a.mod", "Mod A", path=mod_a, supported_version="4.5.*"),
        "mod/codex_patch_patch-a.mod": ModDescriptor(
            "mod/codex_patch_patch-a.mod", "Patch A", path=patch_dir
        ),
    }
    playset = Playset(
        slug="main",
        name="Main",
        source="manual",
        updated_at="",
        items=[
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/codex_patch_patch-a.mod", enabled=True),
        ],
    )
    gv = GameVersionInfo("Cygnus v4.5.4", "4.5.4", "4.5")

    ws = PatchWorkspace(tmp_path / "patches")
    ws.create_patch(name="Patch A", slug="patch-a")
    ws.upsert_entry(
        "patch-a",
        PatchEntry(
            entry_id="ea1",
            tier="object",
            category="common/buildings",
            key="building_a",
            rule="LIOS",
            source_relpath="common/buildings/01_a.txt",
            target_filename="zz_codex_patch_patch-a.txt",
            content="building_a = { cost = 100 }\n",
            source_registry_id="mod/a.mod",
            source_hash=obj_hash,
        ),
    )

    # Disabling source mod in active playset produces one new patch_source_changed finding
    report = simulate_whatif(
        playset=playset,
        baseline_world_index=wi,
        descriptors=descriptors,
        request=WhatIfRequest(disable_mods=["mod/a.mod"]),
        cache_dir=cache_dir,
        game_version=gv,
        patch_workspace=ws,
    )
    new_stale = [f for f in report.audit_delta["new_findings"] if f.code == "patch_source_changed"]
    assert len(new_stale) == 1
    assert new_stale[0].registry_ids == ("mod/codex_patch_patch-a.mod",)

    # With playset=None, synthetic sim_playset must NOT emit patch_source_changed
    wi_empty = resolve_world_index(
        [VfsLayerInput(0, "vanilla", "Vanilla", vanilla_dir, None, (), m_van)],
        compat_version="4.5",
    )
    report_none = simulate_whatif(
        playset=None,
        baseline_world_index=wi_empty,
        descriptors=descriptors,
        request=WhatIfRequest(add_mods=[WhatIfAddMod(registry_id="mod/a.mod")]),
        cache_dir=cache_dir,
        game_version=gv,
        patch_workspace=ws,
    )
    assert not any(
        f.code == "patch_source_changed" for f in report_none.audit_delta["new_findings"]
    )


def test_audit_baseline_acyclic_links_suppress_overridden_dependencies(tmp_path: Path) -> None:
    from stellaris_codex.index.resolver import VfsLayerInput, resolve_world_index
    from stellaris_codex.model.types import Playset, PlaysetItem
    from stellaris_codex.validate.baseline import audit_baseline

    mod_a = tmp_path / "mod_a"
    mod_b = tmp_path / "mod_b"
    mod_mid = tmp_path / "mod_mid"
    for d in (mod_a, mod_b, mod_mid):
        d.mkdir(parents=True)

    m_empty = LayerManifest(layer_key="empty", source_kind="dir")
    descriptors = {
        "mod/a.mod": ModDescriptor(
            registry_id="mod/a.mod",
            name="Mod A",
            path=mod_a,
            dependencies=["Mod B"],
        ),
        "mod/mid.mod": ModDescriptor(
            registry_id="mod/mid.mod",
            name="Mod Mid",
            path=mod_mid,
        ),
        "mod/b.mod": ModDescriptor(
            registry_id="mod/b.mod",
            name="Mod B",
            path=mod_b,
        ),
        "mod/b_copy.mod": ModDescriptor(
            registry_id="mod/b_copy.mod",
            name="Mod B",
            path=mod_b,
        ),
    }
    playset = Playset(
        slug="test",
        name="Test",
        source="manual",
        updated_at="",
        items=[
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/mid.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/b_copy.mod", enabled=False),
        ],
    )
    wi = resolve_world_index(
        [
            VfsLayerInput(1, "mod/a.mod", "Mod A", mod_a, None, (), m_empty),
            VfsLayerInput(2, "mod/mid.mod", "Mod Mid", mod_mid, None, (), m_empty),
            VfsLayerInput(3, "mod/b.mod", "Mod B", mod_b, None, (), m_empty),
        ],
        compat_version="4.5",
    )

    # Control without links: late_dependency fires
    ctrl, _ = audit_baseline(
        playset=playset,
        world_index=wi,
        descriptors=descriptors,
        steam_items={},
        game_version=None,
        user_dir=None,
        include_error_log=False,
    )
    assert any(f.code == "late_dependency" for f in ctrl.findings)

    # Direct link suppresses late_dependency (and disabled_dependency when no disabled duplicate)
    direct, _ = audit_baseline(
        playset=playset,
        world_index=wi,
        descriptors={k: v for k, v in descriptors.items() if k != "mod/b_copy.mod"},
        steam_items={},
        game_version=None,
        user_dir=None,
        include_error_log=False,
        acyclic_links={"mod/b.mod": ["mod/a.mod"]},
    )
    assert not any(f.code in ("late_dependency", "disabled_dependency") for f in direct.findings)

    # Two-hop chain through enabled mod suppresses late_dependency (and disabled_dependency
    # when no disabled duplicate copy is present in descriptors)
    two_hop, _ = audit_baseline(
        playset=playset,
        world_index=wi,
        descriptors={k: v for k, v in descriptors.items() if k != "mod/b_copy.mod"},
        steam_items={},
        game_version=None,
        user_dir=None,
        include_error_log=False,
        acyclic_links={"mod/b.mod": ["mod/mid.mod"], "mod/mid.mod": ["mod/a.mod"]},
    )
    assert not any(f.code in ("late_dependency", "disabled_dependency") for f in two_hop.findings)

    # Two installed copies: one enabled+overridden, one disabled -> enabled copy is NOT late
    # (disabled copy stays ignored by disabled_dependency when not linked)
    copy_only = Playset(
        slug="copy",
        name="Copy",
        source="manual",
        updated_at="",
        items=[
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/b_copy.mod", enabled=False),
        ],
    )
    wi_copy = resolve_world_index(
        [
            VfsLayerInput(1, "mod/a.mod", "Mod A", mod_a, None, (), m_empty),
            VfsLayerInput(2, "mod/b.mod", "Mod B", mod_b, None, (), m_empty),
        ],
        compat_version="4.5",
    )
    two_copies, _ = audit_baseline(
        playset=copy_only,
        world_index=wi_copy,
        descriptors=descriptors,
        steam_items={},
        game_version=None,
        user_dir=None,
        include_error_log=False,
        acyclic_links={"mod/b.mod": ["mod/a.mod"]},
    )
    assert not any(f.code == "late_dependency" for f in two_copies.findings)

    # Chain through a DISABLED mod must NOT suppress a real late dependency
    playset_dis = Playset(
        slug="dis",
        name="Dis",
        source="manual",
        updated_at="",
        items=[
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/mid.mod", enabled=False),
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),
        ],
    )
    wi_dis = resolve_world_index(
        [
            VfsLayerInput(1, "mod/a.mod", "Mod A", mod_a, None, (), m_empty),
            VfsLayerInput(2, "mod/b.mod", "Mod B", mod_b, None, (), m_empty),
        ],
        compat_version="4.5",
    )
    through_dis, _ = audit_baseline(
        playset=playset_dis,
        world_index=wi_dis,
        descriptors={k: v for k, v in descriptors.items() if k != "mod/b_copy.mod"},
        steam_items={},
        game_version=None,
        user_dir=None,
        include_error_log=False,
        acyclic_links={"mod/b.mod": ["mod/mid.mod"], "mod/mid.mod": ["mod/a.mod"]},
    )
    assert any(f.code == "late_dependency" for f in through_dis.findings)


def test_simulate_whatif_enforces_links_forwards_to_audit_and_is_pure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from stellaris_codex.index.resolver import VfsLayerInput, resolve_world_index
    from stellaris_codex.model.types import Playset, PlaysetItem
    from stellaris_codex.validate import whatif as whatif_mod
    from stellaris_codex.validate.whatif import WhatIfAddMod, WhatIfRequest, simulate_whatif

    mod_base = tmp_path / "base"
    mod_patch = tmp_path / "patch"
    for d in (mod_base, mod_patch):
        d.mkdir(parents=True)
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    m_empty = LayerManifest(layer_key="empty", source_kind="dir")

    descriptors = {
        "mod/base.mod": ModDescriptor(
            registry_id="mod/base.mod",
            name="Base Mod",
            path=mod_base,
            dependencies=["Patch Mod"],
        ),
        "mod/patch.mod": ModDescriptor(
            registry_id="mod/patch.mod",
            name="Patch Mod",
            path=mod_patch,
        ),
    }
    orig_items = [PlaysetItem(type="mod", registry_id="mod/base.mod", enabled=True)]
    playset = Playset(
        slug="wi",
        name="WI",
        source="manual",
        updated_at="",
        items=list(orig_items),
    )
    wi = resolve_world_index(
        [VfsLayerInput(1, "mod/base.mod", "Base Mod", mod_base, None, (), m_empty)],
        compat_version="4.5",
    )

    seen_links: list[object] = []
    orig_audit = whatif_mod.audit_baseline

    def spy_audit(*args, **kwargs):
        seen_links.append(kwargs.get("acyclic_links"))
        return orig_audit(*args, **kwargs)

    monkeypatch.setattr(whatif_mod, "audit_baseline", spy_audit)

    links = {"mod/patch.mod": ["mod/base.mod"]}
    report = simulate_whatif(
        playset=playset,
        baseline_world_index=wi,
        descriptors=descriptors,
        request=WhatIfRequest(add_mods=[WhatIfAddMod(registry_id="mod/patch.mod", placement="top")]),
        cache_dir=cache_dir,
        manifests={"mod/base.mod": m_empty, "mod/patch.mod": m_empty},
        acyclic_links=links,
    )
    # Enforced below target, reported in link_moves, forwarded to both audit_baseline calls
    assert report.simulated_enabled_order == ["mod/base.mod", "mod/patch.mod"]
    assert len(report.link_moves) == 1
    assert report.link_moves[0]["registry_id"] == "mod/patch.mod"
    assert report.link_moves[0]["anchor_registry_id"] == "mod/base.mod"
    assert seen_links == [links, links]
    assert not any(
        f.code in ("late_dependency", "disabled_dependency")
        for f in report.audit_delta["new_findings"]
    )
    # Pure: original playset untouched
    assert playset.items == orig_items

    # Disabling the only enabled target prevents enforcement move
    playset_both = Playset(
        slug="wi2",
        name="WI2",
        source="manual",
        updated_at="",
        items=[
            PlaysetItem(type="mod", registry_id="mod/patch.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/base.mod", enabled=True),
        ],
    )
    wi_both = resolve_world_index(
        [
            VfsLayerInput(1, "mod/patch.mod", "Patch Mod", mod_patch, None, (), m_empty),
            VfsLayerInput(2, "mod/base.mod", "Base Mod", mod_base, None, (), m_empty),
        ],
        compat_version="4.5",
    )
    report_dis = simulate_whatif(
        playset=playset_both,
        baseline_world_index=wi_both,
        descriptors=descriptors,
        request=WhatIfRequest(disable_mods=["mod/base.mod"]),
        cache_dir=cache_dir,
        manifests={"mod/base.mod": m_empty, "mod/patch.mod": m_empty},
        acyclic_links=links,
    )
    assert report_dis.simulated_enabled_order == ["mod/patch.mod"]
    assert report_dis.link_moves == []


def test_simulate_whatif_write_cache_guard(tmp_path: Path) -> None:
    from stellaris_codex.index.cache import cache_filename
    from stellaris_codex.index.resolver import VfsLayerInput, resolve_world_index
    from stellaris_codex.model.types import Playset, PlaysetItem
    from stellaris_codex.validate.whatif import WhatIfAddMod, WhatIfRequest, simulate_whatif

    mod_base = tmp_path / "base"
    mod_add = tmp_path / "add"
    (mod_base / "common" / "buildings").mkdir(parents=True)
    (mod_add / "common" / "buildings").mkdir(parents=True)
    (mod_add / "common" / "buildings" / "00_add.txt").write_text("b_add = { cost = 10 }\n", encoding="utf-8")

    m_base = LayerManifest(layer_key="mod/base.mod", source_kind="dir")
    descriptors = {
        "mod/base.mod": ModDescriptor(registry_id="mod/base.mod", name="Base", path=mod_base),
        "mod/add.mod": ModDescriptor(registry_id="mod/add.mod", name="Add", path=mod_add),
    }
    playset = Playset(
        slug="wc",
        name="WC",
        source="manual",
        updated_at="",
        items=[PlaysetItem(type="mod", registry_id="mod/base.mod", enabled=True)],
    )
    wi = resolve_world_index(
        [VfsLayerInput(1, "mod/base.mod", "Base", mod_base, None, (), m_base)],
        compat_version="4.5",
    )
    req = WhatIfRequest(add_mods=[WhatIfAddMod(registry_id="mod/add.mod", placement="bottom")])
    expected_name = cache_filename("mod/add.mod")

    ro_cache = tmp_path / "ro_cache"
    ro_cache.mkdir()
    report_ro = simulate_whatif(
        playset=playset,
        baseline_world_index=wi,
        descriptors=descriptors,
        request=req,
        cache_dir=ro_cache,
        manifests={"mod/base.mod": m_base},
        write_cache=False,
    )
    assert report_ro.simulated_enabled_order == ["mod/base.mod", "mod/add.mod"]
    assert not (ro_cache / expected_name).exists()

    rw_cache = tmp_path / "rw_cache"
    rw_cache.mkdir()
    report_rw = simulate_whatif(
        playset=playset,
        baseline_world_index=wi,
        descriptors=descriptors,
        request=req,
        cache_dir=rw_cache,
        manifests={"mod/base.mod": m_base},
        write_cache=True,
    )
    assert report_rw.simulated_enabled_order == ["mod/base.mod", "mod/add.mod"]
    assert (rw_cache / expected_name).is_file()


def test_make_finding_id_discriminator_preserves_legacy_hash():
    import hashlib

    from stellaris_codex.validate.rules import make_finding_id

    expected_legacy = hashlib.sha256(b"vanilla_wins_fios:mod/a.mod").hexdigest()[:16]
    assert make_finding_id("vanilla_wins_fios", ("mod/a.mod",)) == expected_legacy
    assert (
        make_finding_id("vanilla_wins_fios", ("mod/a.mod",), discriminator=None)
        == expected_legacy
    )
    disc_id = make_finding_id(
        "vanilla_wins_fios", ("mod/a.mod",), discriminator="FIOS_TRUNCATE"
    )
    assert disc_id != expected_legacy
    assert (
        disc_id
        == hashlib.sha256(b"vanilla_wins_fios:mod/a.mod:FIOS_TRUNCATE").hexdigest()[:16]
    )


def test_error_log_single_winner_rules_include_fios_truncate():
    from stellaris_codex.validate.error_log import _SINGLE_WINNER_RULES

    assert "FIOS_TRUNCATE" in _SINGLE_WINNER_RULES


def test_count_distinct_lost_systems_deduplicates_across_files():
    from stellaris_codex.model.types import TruncatedFileRecord
    from stellaris_codex.validate.baseline import count_distinct_lost_systems

    recs = [
        TruncatedFileRecord(
            category="common/solar_system_initializers",
            truncated_layer=1,
            truncated_mod="Mod A",
            truncated_registry_id="mod/a.mod",
            truncated_relpath="common/solar_system_initializers/01_a.txt",
            trigger_key="sys_trig",
            trigger_line=1,
            earlier_layer=0,
            earlier_mod="Vanilla",
            earlier_registry_id="vanilla",
            earlier_relpath="common/solar_system_initializers/00_v.txt",
            dropped_keys=("sys_shared", "sys_only_a"),
            lost_keys=("sys_shared", "sys_only_a"),
        ),
        TruncatedFileRecord(
            category="common/solar_system_initializers",
            truncated_layer=2,
            truncated_mod="Mod B",
            truncated_registry_id="mod/b.mod",
            truncated_relpath="common/solar_system_initializers/02_b.txt",
            trigger_key="sys_trig",
            trigger_line=1,
            earlier_layer=0,
            earlier_mod="Vanilla",
            earlier_registry_id="vanilla",
            earlier_relpath="common/solar_system_initializers/00_v.txt",
            dropped_keys=("sys_shared", "sys_only_b"),
            lost_keys=("sys_shared", "sys_only_b"),
        ),
    ]
    assert count_distinct_lost_systems(recs) == 3


def test_baseline_truncation_findings_and_vanilla_wins_fios_split(tmp_path: Path):
    from stellaris_codex.index.cache import build_or_load_layer_manifest
    from stellaris_codex.index.resolver import resolve_world_index
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import GameVersionInfo, ModDescriptor, Playset, PlaysetItem
    from stellaris_codex.validate.baseline import TRUNCATION_ADVICE, audit_baseline
    from stellaris_codex.validate.rules import make_evidence_hash, make_finding_id

    cache_dir = tmp_path / "cache"
    vanilla_dir = tmp_path / "vanilla"
    mod_a_dir = tmp_path / "mod_a"
    mod_b_dir = tmp_path / "mod_b"

    # Vanilla defines sys_trig, sys_trig_b (00_v.txt) and var_x (00_vars.txt)
    (vanilla_dir / "common" / "solar_system_initializers").mkdir(parents=True)
    (vanilla_dir / "common" / "solar_system_initializers" / "00_v.txt").write_text(
        "sys_trig = { class = rl_standard_stars }\n"
        "sys_trig_b = { class = rl_standard_stars }\n",
        encoding="utf-8",
    )
    (vanilla_dir / "common" / "scripted_variables").mkdir(parents=True)
    (vanilla_dir / "common" / "scripted_variables" / "00_vars.txt").write_text(
        "@var_x = 1\n", encoding="utf-8"
    )

    # Mod A has:
    # - plain FIOS loss on @var_x (01_vars.txt sorts after 00_vars.txt)
    # - FIOS_TRUNCATE loss on sys_trig (01_a.txt sorts after 00_v.txt) + loses sys_lost_1, sys_lost_2
    # - FIOS_TRUNCATE trigger-only at end of file (02_end.txt) -> dropped_keys=() -> no finding
    (mod_a_dir / "common" / "scripted_variables").mkdir(parents=True)
    (mod_a_dir / "common" / "scripted_variables" / "01_vars.txt").write_text(
        "@var_x = 2\n", encoding="utf-8"
    )
    (mod_a_dir / "common" / "solar_system_initializers").mkdir(parents=True)
    (mod_a_dir / "common" / "solar_system_initializers" / "01_a.txt").write_text(
        "sys_trig = { class = sc_black_hole }\n"
        "sys_lost_1 = { class = rl_standard_stars }\n"
        "sys_lost_2 = { class = rl_standard_stars }\n",
        encoding="utf-8",
    )
    (mod_a_dir / "common" / "solar_system_initializers" / "02_end.txt").write_text(
        "sys_trig = { class = sc_neutron_star }\n",
        encoding="utf-8",
    )

    # Mod B has a truncated file whose dropped key differs from Vanilla/Mod A, but is restored elsewhere
    (mod_b_dir / "common" / "solar_system_initializers").mkdir(parents=True)
    (mod_b_dir / "common" / "solar_system_initializers" / "03_b.txt").write_text(
        "sys_trig_b = { class = sc_pulsar }\n"
        "sys_restored = { class = sc_black_hole }\n",
        encoding="utf-8",
    )
    (mod_b_dir / "common" / "solar_system_initializers" / "~zz_restore.txt").write_text(
        "sys_restored = { class = rl_standard_stars }\n",
        encoding="utf-8",
    )

    m_v, _ = build_or_load_layer_manifest(cache_dir, "vanilla", vanilla_dir, None)
    m_a, _ = build_or_load_layer_manifest(cache_dir, "mod/a.mod", mod_a_dir, None)
    m_b, _ = build_or_load_layer_manifest(cache_dir, "mod/b.mod", mod_b_dir, None)

    wi = resolve_world_index(
        [
            VfsLayerInput(0, "vanilla", "Vanilla", vanilla_dir, None, (), m_v),
            VfsLayerInput(1, "mod/a.mod", "Mod A", mod_a_dir, None, (), m_a),
            VfsLayerInput(2, "mod/b.mod", "Mod B", mod_b_dir, None, (), m_b),
        ],
        compat_version="4.5",
    )
    descriptors = {
        "mod/a.mod": ModDescriptor(
            registry_id="mod/a.mod", name="Mod A", supported_version="v4.5.*", path=mod_a_dir
        ),
        "mod/b.mod": ModDescriptor(
            registry_id="mod/b.mod", name="Mod B", supported_version="v4.5.*", path=mod_b_dir
        ),
    }
    playset = Playset(
        slug="test",
        name="Test",
        source="manual",
        updated_at="",
        items=[
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),
        ],
    )
    gv = GameVersionInfo(version="v4.5.0", raw_version="4.5.0", mods_compatibility_version="4.5")
    report, _ = audit_baseline(
        playset=playset,
        world_index=wi,
        descriptors=descriptors,
        steam_items={},
        game_version=gv,
        user_dir=tmp_path,
        include_error_log=False,
    )

    trunc_findings = [f for f in report.findings if f.code == "solar_system_initializer_truncation"]
    assert len(trunc_findings) == 1
    tf = trunc_findings[0]
    assert tf.severity == "warning"
    assert tf.category == "conflicts"
    assert tf.registry_ids == ("mod/a.mod",)
    assert tf.suggested_action == TRUNCATION_ADVICE
    assert "01_a.txt" in tf.title and "Mod A" in tf.title
    assert "sys_trig" in tf.detail and "00_v.txt" in tf.detail
    assert "sys_lost_1" in tf.detail and "sys_lost_2" in tf.detail
    assert tf.finding_id == make_finding_id(
        "solar_system_initializer_truncation",
        ("mod/a.mod",),
        discriminator="common/solar_system_initializers/01_a.txt",
    )
    assert tf.evidence_hash == make_evidence_hash(
        "solar_system_initializer_truncation",
        "common/solar_system_initializers/01_a.txt",
        "sys_trig",
        ["sys_lost_1", "sys_lost_2"],
    )

    # vanilla_wins_fios split: Mod A gets plain FIOS and FIOS_TRUNCATE findings with distinct IDs
    vwf = [f for f in report.findings if f.code == "vanilla_wins_fios" and f.registry_ids == ("mod/a.mod",)]
    assert len(vwf) == 2
    by_id = {f.finding_id: f for f in vwf}
    plain_id = make_finding_id("vanilla_wins_fios", ("mod/a.mod",))
    trunc_id = make_finding_id("vanilla_wins_fios", ("mod/a.mod",), discriminator="FIOS_TRUNCATE")
    assert plain_id in by_id and trunc_id in by_id
    assert by_id[plain_id].suggested_action != TRUNCATION_ADVICE
    assert by_id[trunc_id].suggested_action == TRUNCATION_ADVICE
    assert by_id[trunc_id].evidence_hash == make_evidence_hash(
        "vanilla_wins_fios", "mod/a.mod", "FIOS_TRUNCATE", ["sys_trig", "sys_trig"]
    )


def test_baseline_truncation_vanilla_truncated_by_mod_only_attributes_mod(tmp_path: Path):
    from stellaris_codex.index.cache import build_or_load_layer_manifest
    from stellaris_codex.index.resolver import resolve_world_index
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import GameVersionInfo, ModDescriptor, Playset, PlaysetItem
    from stellaris_codex.validate.baseline import audit_baseline

    cache_dir = tmp_path / "cache"
    vanilla_dir = tmp_path / "vanilla"
    mod_dir = tmp_path / "mod_early"
    (vanilla_dir / "common" / "solar_system_initializers").mkdir(parents=True)
    (vanilla_dir / "common" / "solar_system_initializers" / "zz_v.txt").write_text(
        "sys_trig = { class = rl_standard_stars }\n"
        "sys_vanilla_lost = { class = rl_standard_stars }\n",
        encoding="utf-8",
    )
    (mod_dir / "common" / "solar_system_initializers").mkdir(parents=True)
    (mod_dir / "common" / "solar_system_initializers" / "00_early.txt").write_text(
        "sys_trig = { class = sc_black_hole }\n",
        encoding="utf-8",
    )

    m_v, _ = build_or_load_layer_manifest(cache_dir, "vanilla", vanilla_dir, None)
    m_m, _ = build_or_load_layer_manifest(cache_dir, "mod/early.mod", mod_dir, None)
    wi = resolve_world_index(
        [
            VfsLayerInput(0, "vanilla", "Vanilla", vanilla_dir, None, (), m_v),
            VfsLayerInput(1, "mod/early.mod", "Early Mod", mod_dir, None, (), m_m),
        ],
        compat_version="4.5",
    )
    report, _ = audit_baseline(
        playset=Playset(
            slug="test",
            name="Test",
            source="manual",
            updated_at="",
            items=[PlaysetItem(type="mod", registry_id="mod/early.mod", enabled=True)],
        ),
        world_index=wi,
        descriptors={
            "mod/early.mod": ModDescriptor(
                registry_id="mod/early.mod",
                name="Early Mod",
                supported_version="v4.5.*",
                path=mod_dir,
            )
        },
        steam_items={},
        game_version=GameVersionInfo(
            version="v4.5.0", raw_version="4.5.0", mods_compatibility_version="4.5"
        ),
        user_dir=tmp_path,
        include_error_log=False,
    )
    trunc = [f for f in report.findings if f.code == "solar_system_initializer_truncation"]
    assert len(trunc) == 1
    assert trunc[0].registry_ids == ("mod/early.mod",)


def test_whatif_participant_count_excludes_truncated():
    from stellaris_codex.model.types import ConflictRecord, ProvenanceEntry
    from stellaris_codex.validate.whatif import _serialize_conflict_summary

    c = ConflictRecord(
        conflict_id="c1",
        tier="object",
        scope="duplicate_ok",
        rule="FIOS_TRUNCATE",
        category="common/solar_system_initializers",
        key="sys_3",
        resolution_reason="truncated",
        identical=True,
        winner_layer=2,
        losing_layers=(),
        timeline=[
            ProvenanceEntry(
                layer_index=1,
                mod_name="Mod A",
                registry_id="mod/a.mod",
                relpath="common/solar_system_initializers/01_a.txt",
                start_line=2,
                end_line=4,
                status="truncated",
            ),
            ProvenanceEntry(
                layer_index=2,
                mod_name="Mod B",
                registry_id="mod/b.mod",
                relpath="common/solar_system_initializers/02_b.txt",
                start_line=1,
                end_line=3,
                status="winner",
            ),
        ],
    )
    assert _serialize_conflict_summary(c)["participant_count"] == 1


def test_extract_game_codename_ignores_synthetic_target_prefix():
    gv = GameVersionInfo(
        version="Target v4.5",
        raw_version="4.5",
        mods_compatibility_version="4.5",
    )
    assert extract_game_codename(gv) is None

    desc = ModDescriptor(registry_id="mod/target.mod", name="Target Test", supported_version="v4.4.*")
    sig = analyze_version_signals(desc, gv, {"description": "Target audience: everyone"})
    assert sig.confirmed_for_game is False
    assert sig.confirmed_match == ""


def test_analyze_version_signals_sets_confirmed_match_for_version_and_codename():
    desc = ModDescriptor(registry_id="mod/compat.mod", name="Compat Test", supported_version="v4.5.*")

    gv_ver = GameVersionInfo(
        version="Stellaris v4.6.0",
        raw_version="4.6.0",
        mods_compatibility_version="4.6",
    )
    sig_ver = analyze_version_signals(desc, gv_ver, {"description": "Known issue: broken in 4.6 right now."})
    assert sig_ver.confirmed_for_game is True
    assert sig_ver.confirmed_match == "4.6"
    assert "broken in 4.6" in sig_ver.confirmed_snippet

    gv_code = GameVersionInfo(
        version="Stellaris v4.6.0 (Cygnus)",
        raw_version="4.6.0",
        mods_compatibility_version="4.6",
    )
    sig_code = analyze_version_signals(desc, gv_code, {"description": "Fully updated for Cygnus!"})
    assert sig_code.confirmed_for_game is True
    assert sig_code.confirmed_match == "Cygnus"


def test_baseline_workshop_unavailable_and_author_warning_info(tmp_path: Path):
    from stellaris_codex.index.resolver import WorldIndex
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import Playset, PlaysetItem
    from stellaris_codex.validate.baseline import audit_baseline

    mod_a_id = "mod/ugc_1001.mod"
    mod_b_id = "mod/ugc_1002.mod"
    mod_c_id = "mod/local_c.mod"

    dir_a = tmp_path / "mod_a"
    dir_b = tmp_path / "mod_b"
    dir_c = tmp_path / "mod_c"
    for d in (dir_a, dir_b, dir_c):
        d.mkdir(parents=True)

    descriptors = {
        mod_a_id: ModDescriptor(
            registry_id=mod_a_id,
            name="Mod A",
            path=dir_a,
            remote_file_id="1001",
            supported_version="4.5.*",
        ),
        mod_b_id: ModDescriptor(
            registry_id=mod_b_id,
            name="Legacy Mod",
            path=dir_b,
            remote_file_id="1002",
            supported_version="4.5.*",
        ),
        mod_c_id: ModDescriptor(
            registry_id=mod_c_id,
            name="[OBSOLETE] Local Only",
            path=dir_c,
            remote_file_id=None,
            supported_version="4.5.*",
        ),
    }
    playset = Playset(
        slug="main",
        name="Main",
        source="manual",
        updated_at="",
        items=[
            PlaysetItem(type="mod", registry_id=mod_a_id, enabled=True),
            PlaysetItem(type="mod", registry_id=mod_b_id, enabled=True),
            PlaysetItem(type="mod", registry_id=mod_c_id, enabled=True),
        ],
    )
    wi = WorldIndex(
        layers=[
            VfsLayerInput(0, "vanilla", "Vanilla", None, None, (), LayerManifest("vanilla", "dir")),
            VfsLayerInput(1, mod_a_id, "Mod A", dir_a, None, (), LayerManifest(mod_a_id, "dir")),
            VfsLayerInput(2, mod_b_id, "Legacy Mod", dir_b, None, (), LayerManifest(mod_b_id, "dir")),
            VfsLayerInput(3, mod_c_id, "[OBSOLETE] Local Only", dir_c, None, (), LayerManifest(mod_c_id, "dir")),
        ],
        active_files={},
        conflicts=[],
    )
    steam_items = {
        "1001": {"publishedfileid": "1001", "result": 9, "title": "Mod A"},
        "1002": {"publishedfileid": "1002", "result": 1, "title": "[OBSOLETE] Legacy Mod"},
    }
    gv = GameVersionInfo("Cygnus v4.5.4", "4.5.4", "4.5")

    report, _ = audit_baseline(
        playset=playset,
        world_index=wi,
        descriptors=descriptors,
        steam_items=steam_items,
        game_version=gv,
        user_dir=tmp_path,
        include_error_log=False,
    )

    delisted = [f for f in report.findings if f.code == "workshop_delisted"]
    assert len(delisted) == 1
    assert delisted[0].severity == "info"
    assert "No Workshop details" in delisted[0].title
    assert "Steam's public API returns no details" in delisted[0].detail
    assert "unlisted, hidden or removed" in delisted[0].detail

    author_warnings = {f.registry_ids: f for f in report.findings if f.code == "author_warning"}
    assert set(author_warnings) == {(mod_b_id,), (mod_c_id,)}

    warn_b = author_warnings[(mod_b_id,)]
    assert warn_b.severity == "info"
    assert warn_b.category == "versions"
    assert warn_b.registry_ids == (mod_b_id,)
    assert warn_b.suggested_action == ""
    assert "OBSOLETE" in warn_b.detail

    warn_c = author_warnings[(mod_c_id,)]
    assert warn_c.severity == "info"
    assert warn_c.registry_ids == (mod_c_id,)
    assert "OBSOLETE" in warn_c.detail


