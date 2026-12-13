import json
from pathlib import Path

from stellaris_codex.env import (
    classify_supported_version,
    discover_paths,
    read_game_version,
)
from stellaris_codex.formats.vdf import parse_vdf


def test_parse_vdf_libraryfolders_and_acf():
    vdf_text = '''
    // Steam library folders
    "libraryfolders"
    {
        "0"
        {
            "path"      "D:\\\\Steam"
            "apps"
            {
                "281990"    "12345678"
            }
        }
    }
    '''
    parsed = parse_vdf(vdf_text)
    assert parsed["libraryfolders"]["0"]["path"] == "D:\\Steam"
    assert parsed["libraryfolders"]["0"]["apps"]["281990"] == "12345678"


def test_discover_paths_cli_and_config_precedence(tmp_path: Path, monkeypatch):
    game = tmp_path / "game"
    user = tmp_path / "user"
    ws = tmp_path / "workshop"
    for p in (game / "common", user / "mod", ws):
        p.mkdir(parents=True)
    (game / "launcher-settings.json").write_text(
        json.dumps(
            {
                "version": "Cygnus v4.5.4 (1b4f)",
                "rawVersion": "v4.5.4",
                "modsCompatibilityVersion": "4.5",
            }
        ),
        encoding="utf-8",
    )
    cfg = tmp_path / "config.json"
    cfg.write_text(
        json.dumps({"game_dir": str(game), "user_dir": str(user), "workshop_dir": str(ws)}),
        encoding="utf-8",
    )

    paths = discover_paths(config_path=cfg)
    assert paths.game_dir == game
    assert paths.user_dir == user
    assert paths.workshop_dir == ws
    assert paths.game_version is not None
    assert paths.game_version.version == "Cygnus v4.5.4 (1b4f)"
    assert paths.game_version.raw_version == "v4.5.4"
    assert paths.game_version.mods_compatibility_version == "4.5"

    override_ws = tmp_path / "ws2"
    override_ws.mkdir()
    monkeypatch.setenv("STELLARIS_WORKSHOP", str(override_ws))
    paths2 = discover_paths(config_path=cfg)
    assert paths2.workshop_dir == override_ws

    cli_ws = tmp_path / "ws3"
    cli_ws.mkdir()
    paths3 = discover_paths(workshop_dir=cli_ws, config_path=cfg)
    assert paths3.workshop_dir == cli_ws


def test_read_game_version_missing_returns_none(tmp_path: Path):
    assert read_game_version(tmp_path) is None


def test_classify_supported_version_four_states():
    assert classify_supported_version("v4.5.*", "4.5") == "compatible"
    assert classify_supported_version("4.5.4", "4.5") == "compatible"
    assert classify_supported_version("v4.4.*", "4.5") == "older"
    assert classify_supported_version("v4.6.2", "4.5") == "newer"
    assert classify_supported_version("v4.*", "4.5") == "invalid"
    assert classify_supported_version("not-a-version", "4.5") == "invalid"
    assert classify_supported_version(None, "4.5") == "unknown"
    assert classify_supported_version("", "4.5") == "unknown"
    assert classify_supported_version("v4.5.*", None) == "unknown"
    assert classify_supported_version("v4.5.*", "") == "unknown"
