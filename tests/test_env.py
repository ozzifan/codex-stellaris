import json
from pathlib import Path

import pytest

from stellaris_codex.env import (
    classify_supported_version,
    discover_paths,
    read_game_version,
)
from stellaris_codex.formats.vdf import parse_vdf
from stellaris_codex.validate import classify_version_detail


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
    assert classify_supported_version("not-a-version", "4.5") == "invalid"
    assert classify_supported_version(None, "4.5") == "unknown"
    assert classify_supported_version("", "4.5") == "unknown"
    assert classify_supported_version("v4.5.*", None) == "unknown"
    assert classify_supported_version("v4.5.*", "") == "unknown"


@pytest.mark.parametrize(
    ("supported", "status", "detail"),
    [
        ("*", "compatible", "compatible"),
        ("v*", "compatible", "compatible"),
        ("v*.*", "compatible", "compatible"),
        ("v*.*.*", "compatible", "compatible"),
        ("v4.*", "compatible", "compatible"),
        ("v4.*.*", "compatible", "compatible"),
        ("v4.**.*", "compatible", "compatible"),
        ("v4.6*", "compatible", "compatible"),
        ("v4.5*", "older", "minor_older"),
        ("v3.*", "older", "major_older"),
        ("v5.*", "newer", "newer"),
        ("4", "invalid", "invalid"),
        ("v4.", "invalid", "invalid"),
        ("v4.x", "invalid", "invalid"),
        ("not-a-version", "invalid", "invalid"),
    ],
)
def test_wildcard_supported_version(supported, status, detail):
    assert classify_supported_version(supported, "4.6") == status
    assert classify_version_detail(supported, "4.6") == detail


def _make_host_steam(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    host_lib = tmp_path / "host_steam"
    host_game = host_lib / "steamapps" / "common" / "Stellaris"
    host_ws = host_lib / "steamapps" / "workshop" / "content" / "281990"
    host_acf = host_lib / "steamapps" / "workshop" / "appworkshop_281990.acf"
    host_game.mkdir(parents=True)
    host_ws.mkdir(parents=True)
    host_acf.write_text('"AppWorkshop" { "appid" "281990" }\n', encoding="utf-8")
    return host_game, host_ws, host_acf, host_lib


def _clear_env_overrides(monkeypatch) -> None:
    for var in ("STELLARIS_GAME", "STELLARIS_USER", "STELLARIS_WORKSHOP"):
        monkeypatch.delenv(var, raising=False)


def test_discover_paths_isolates_explicit_game_and_user_sandbox(tmp_path: Path, monkeypatch):
    _clear_env_overrides(monkeypatch)
    host_game, host_ws, host_acf, host_lib = _make_host_steam(tmp_path)
    monkeypatch.setattr(
        "stellaris_codex.env._discover_steam_paths",
        lambda: (host_game, host_ws, host_acf, [host_lib]),
    )

    sandbox_game = tmp_path / "sandbox" / "game"
    sandbox_user = tmp_path / "sandbox" / "user"
    sandbox_game.mkdir(parents=True)
    sandbox_user.mkdir(parents=True)

    paths = discover_paths(
        game_dir=sandbox_game,
        user_dir=sandbox_user,
        config_path=tmp_path / "missing_config.json",
    )
    assert paths.game_dir == sandbox_game
    assert paths.user_dir == sandbox_user
    assert paths.workshop_dir is None
    assert paths.appworkshop_acf is None


def test_discover_paths_derives_sibling_workshop_from_explicit_steam_game_dir(
    tmp_path: Path, monkeypatch
):
    _clear_env_overrides(monkeypatch)
    host_game, host_ws, host_acf, host_lib = _make_host_steam(tmp_path)
    monkeypatch.setattr(
        "stellaris_codex.env._discover_steam_paths",
        lambda: (host_game, host_ws, host_acf, [host_lib]),
    )

    steamlib = tmp_path / "alt_steamlib"
    explicit_game = steamlib / "steamapps" / "common" / "Stellaris"
    sibling_ws = steamlib / "steamapps" / "workshop" / "content" / "281990"
    sibling_acf = steamlib / "steamapps" / "workshop" / "appworkshop_281990.acf"
    explicit_game.mkdir(parents=True)
    sibling_ws.mkdir(parents=True)
    sibling_acf.write_text('"AppWorkshop" { "appid" "281990" }\n', encoding="utf-8")

    custom_user = tmp_path / "custom_user"
    custom_user.mkdir()

    paths = discover_paths(
        game_dir=explicit_game,
        user_dir=custom_user,
        config_path=tmp_path / "missing_config.json",
    )
    assert paths.game_dir == explicit_game
    assert paths.user_dir == custom_user
    assert paths.workshop_dir == sibling_ws
    assert paths.appworkshop_acf == sibling_acf


def test_discover_paths_preserves_host_steam_when_only_user_dir_overridden(
    tmp_path: Path, monkeypatch
):
    _clear_env_overrides(monkeypatch)
    host_game, host_ws, host_acf, host_lib = _make_host_steam(tmp_path)
    monkeypatch.setattr(
        "stellaris_codex.env._discover_steam_paths",
        lambda: (host_game, host_ws, host_acf, [host_lib]),
    )

    custom_user = tmp_path / "custom_user"
    custom_user.mkdir()

    paths = discover_paths(
        user_dir=custom_user,
        config_path=tmp_path / "missing_config.json",
    )
    assert paths.game_dir == host_game
    assert paths.user_dir == custom_user
    assert paths.workshop_dir == host_ws
    assert paths.appworkshop_acf == host_acf


def test_suite_ignores_config_json_in_the_working_directory(tmp_path: Path, monkeypatch) -> None:
    game, user, ws = (tmp_path / n for n in ("game", "user", "ws"))
    for d in (game, user, ws):
        d.mkdir()
    (tmp_path / "config.json").write_text(json.dumps({"workshop_dir": str(ws)}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert discover_paths(game_dir=game, user_dir=user).workshop_dir is None
