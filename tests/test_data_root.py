"""Where Codex keeps its own data: flag, environment variable, project folder, then the per-user folder."""

from pathlib import Path

import pytest

from stellaris_codex import cli, env
from stellaris_codex.api.state import CodexState
from stellaris_codex.env import _load_config, default_data_root, legacy_data_warning, resolve_data_root
from stellaris_codex.model.types import StellarisPaths


@pytest.fixture
def user_folder(tmp_path: Path, monkeypatch) -> Path:
    """Run from an empty folder, with every per-user location inside the test folder."""
    profile = tmp_path / "profile"
    monkeypatch.setenv("LOCALAPPDATA", str(profile))
    monkeypatch.setenv("XDG_DATA_HOME", str(profile))
    monkeypatch.setattr(Path, "home", lambda: profile)
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    folder = default_data_root()
    assert profile in folder.parents
    return folder


@pytest.fixture
def server(tmp_path: Path, monkeypatch) -> list[dict]:
    """Let ``cli.main([])`` run up to the server start and record what it passes to the app."""
    from types import SimpleNamespace

    paths = StellarisPaths(game_dir=tmp_path, user_dir=tmp_path, workshop_dir=None, errors=["Ignored config.json: bad"])
    calls: list[dict] = []
    monkeypatch.setattr(cli, "discover_paths", lambda **kwargs: paths)
    monkeypatch.setattr(
        cli, "create_app", lambda **kwargs: calls.append(kwargs) or SimpleNamespace(state=SimpleNamespace())
    )
    monkeypatch.setattr(cli, "_find_available_port", lambda host, port: port)
    monkeypatch.setattr(cli.uvicorn, "Config", lambda app, **kwargs: SimpleNamespace(app=app, kwargs=kwargs))
    monkeypatch.setattr(
        cli.uvicorn, "Server", lambda config: SimpleNamespace(config=config, should_exit=False, run=lambda: None)
    )
    return calls


@pytest.mark.parametrize(
    ("platform", "variables", "expected"),
    [
        ("win32", {"LOCALAPPDATA": "local"}, "local/StellarisCodex"),
        ("win32", {}, "home/AppData/Local/StellarisCodex"),
        ("darwin", {}, "home/Library/Application Support/StellarisCodex"),
        ("linux", {"XDG_DATA_HOME": "xdg"}, "xdg/stellaris-codex"),
        ("linux", {}, "home/.local/share/stellaris-codex"),
    ],
)
def test_per_user_folder_by_system(tmp_path: Path, monkeypatch, platform, variables, expected):
    monkeypatch.setattr(env.sys, "platform", platform)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    for name in ("LOCALAPPDATA", "XDG_DATA_HOME"):
        monkeypatch.delenv(name, raising=False)
    for name, value in variables.items():
        monkeypatch.setenv(name, str(tmp_path / value))
    assert default_data_root() == tmp_path / expected


def test_order_is_flag_then_variable_then_project_folder_then_user_folder(tmp_path: Path, user_folder, monkeypatch):
    assert resolve_data_root() == user_folder

    (Path.cwd() / "config.json").write_text("{}", encoding="utf-8")
    assert resolve_data_root() == Path.cwd()
    (Path.cwd() / "config.json").rename(Path.cwd() / "pyproject.toml")
    assert resolve_data_root() == Path.cwd()

    monkeypatch.setenv("STELLARIS_DATA_ROOT", str(tmp_path / "from_env"))
    assert resolve_data_root() == tmp_path / "from_env"
    assert resolve_data_root(tmp_path / "from_flag") == tmp_path / "from_flag"
    monkeypatch.setenv("STELLARIS_DATA_ROOT", "  ")
    assert resolve_data_root() == Path.cwd()


def test_relative_folder_becomes_absolute(user_folder):
    assert resolve_data_root(Path("data")) == Path.cwd() / "data"


def test_state_without_a_data_root_follows_the_same_rule(tmp_path: Path, user_folder):
    paths = StellarisPaths(game_dir=None, user_dir=None, workshop_dir=None)
    state = CodexState(paths=paths, read_only=True)
    assert state.data_root == user_folder
    assert not user_folder.exists(), "a read-only run must not create the folder"


def test_config_is_also_read_from_the_data_folder(user_folder):
    user_folder.mkdir(parents=True)
    (user_folder / "config.json").write_text('{"game_dir": "from data folder"}', encoding="utf-8")
    assert _load_config(None, [], user_folder) == {"game_dir": "from data folder"}

    (Path.cwd() / "config.json").write_text('{"game_dir": "from cwd"}', encoding="utf-8")
    assert _load_config(None, [], user_folder) == {"game_dir": "from cwd"}


def test_server_start_creates_and_prints_the_folder_and_shows_config_warnings(user_folder, server, capsys):
    assert cli.main(["--no-open"]) == 0
    assert user_folder.is_dir()
    assert server[0]["data_root"] == user_folder
    out, err = capsys.readouterr()
    assert str(user_folder) in out
    assert "Ignored config.json: bad" in err


def test_server_start_reports_an_unusable_folder(tmp_path: Path, server, capsys):
    blocked = tmp_path / "file"
    blocked.write_text("", encoding="utf-8")
    assert cli.main(["--no-open", "--data-root", str(blocked)]) == 1
    assert str(blocked) in capsys.readouterr().err
    assert server == []


@pytest.mark.parametrize("name", [".stellariscodex_cache", "playsets", "codex_patches"])
def test_data_left_in_the_current_folder_is_pointed_out(user_folder, server, name):
    (Path.cwd() / name).mkdir()
    assert cli.main(["--no-open"]) == 0
    warning = server[0]["paths"].errors[-1]
    assert str(Path.cwd()) in warning and str(user_folder) in warning and "--data-root" in warning


def test_no_warning_when_the_current_folder_is_used_or_empty(user_folder):
    assert legacy_data_warning(user_folder) is None
    (Path.cwd() / "playsets").mkdir()
    assert legacy_data_warning(Path.cwd()) is None
    assert legacy_data_warning(user_folder) is not None


def test_switch_away_from_the_user_folder_is_pointed_out(user_folder, server):
    (user_folder / "playsets").mkdir(parents=True)
    (Path.cwd() / "config.json").write_text("{}", encoding="utf-8")
    assert cli.main(["--no-open"]) == 0
    warning = server[0]["paths"].errors[-1]
    assert f"{user_folder} holds Codex data" in warning and f'--data-root "{user_folder}"' in warning
    # The web UI needs to tell this notice from real errors to let the user hide it.
    paths = server[0]["paths"]
    assert paths.unused_data_notice == warning
    status = CodexState(paths=paths, data_root=Path.cwd(), read_only=True).status_payload()
    assert status["paths"]["unused_data_notice"] == warning
    assert warning in status["paths"]["errors"]


def test_no_switch_warning_when_the_folder_was_chosen(user_folder, server, monkeypatch):
    (user_folder / "playsets").mkdir(parents=True)
    (Path.cwd() / "playsets").mkdir()
    assert cli.main(["--no-open", "--data-root", str(Path.cwd())]) == 0
    assert cli.main(["--no-open", "--data-root", str(user_folder)]) == 0
    monkeypatch.setenv("STELLARIS_DATA_ROOT", str(Path.cwd()))
    assert cli.main(["--no-open"]) == 0
    assert all(call["paths"].errors == ["Ignored config.json: bad"] for call in server)
    assert all(call["paths"].unused_data_notice is None for call in server)


def test_validate_prints_the_warnings(tmp_path: Path, user_folder, server, capsys):
    (tmp_path / "mod").mkdir()
    (Path.cwd() / "playsets").mkdir()
    assert cli.main(["--validate"]) == 0
    out = capsys.readouterr().out
    assert "Path warning: Ignored config.json: bad" in out
    assert f"Path warning: {Path.cwd()} holds Codex data" in out


def test_legacy_data_warning_treats_equivalent_resolved_paths_as_same(tmp_path: Path, monkeypatch):
    real_dir = tmp_path / "real"
    (real_dir / "playsets").mkdir(parents=True)
    alias = real_dir / "."
    monkeypatch.chdir(real_dir)
    monkeypatch.setattr(env, "default_data_root", lambda: alias)
    assert legacy_data_warning(real_dir) is None


def test_state_discovers_config_from_explicit_data_root(tmp_path: Path, monkeypatch):
    game = tmp_path / "game"
    user = tmp_path / "user"
    data = tmp_path / "data"
    game.mkdir()
    user.mkdir()
    data.mkdir()
    (data / "config.json").write_text(
        f'{{"game_dir": "{game.as_posix()}", "user_dir": "{user.as_posix()}"}}',
        encoding="utf-8",
    )
    called_with: list[Path | None] = []
    real_discover = env.discover_paths

    def spy_discover(*args, **kwargs):
        called_with.append(kwargs.get("data_root"))
        return real_discover(*args, **kwargs)

    monkeypatch.setattr("stellaris_codex.api.state.discover_paths", spy_discover)
    state = CodexState(data_root=data, read_only=True, defer_index=True)
    assert called_with == [data]
    assert state.data_root == data
