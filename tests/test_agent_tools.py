"""The tools/agent scripts that build a CodexState must leave the Paradox user folder untouched."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from stellaris_codex.env import discover_paths
from stellaris_codex.index import cache as cache_mod

TOOLS = Path(__file__).resolve().parents[1] / "tools" / "agent"


@pytest.fixture
def sandbox(tmp_path: Path, monkeypatch):
    """Fake game/user/Workshop folders where a normal startup would write ugc_123456789.mod."""
    game = tmp_path / "game"
    user = tmp_path / "user"
    ws_mod = tmp_path / "workshop" / "123456789"
    (game / "common" / "buildings").mkdir(parents=True)
    (game / "common" / "buildings" / "00_b.txt").write_text("b_1 = { cost = 100 }\n", encoding="utf-8")
    ws_mod.mkdir(parents=True)
    (ws_mod / "descriptor.mod").write_text('name="Workshop Mod"\n', encoding="utf-8")
    (user / "logs").mkdir(parents=True)
    (user / "logs" / "error.log").write_text("", encoding="utf-8")
    (user / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": ["mod/ugc_123456789.mod"]}), encoding="utf-8"
    )
    # A running launcher would skip the sync and hide a regression.
    monkeypatch.setattr("stellaris_codex.api.app.get_paradox_process_status", lambda: {"blocked_apply": False})
    return discover_paths(game_dir=game, user_dir=user, workshop_dir=ws_mod.parent), tmp_path / "data"


def _run(name: str, paths, monkeypatch, *argv: str) -> int:
    spec = importlib.util.spec_from_file_location(f"agent_{name}", TOOLS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "discover_paths", lambda: paths)
    monkeypatch.setattr(sys, "argv", [name, *argv])
    return module.main()


def _tree(root: Path) -> dict[str, bytes | None]:
    return {p.relative_to(root).as_posix(): p.read_bytes() if p.is_file() else None for p in root.rglob("*")}


def test_check_resolver_oracle_leaves_user_dir_untouched(sandbox, monkeypatch):
    paths, data = sandbox
    before = _tree(paths.user_dir)
    assert _run("check_resolver_oracle", paths, monkeypatch, "--data-root", str(data)) == 0
    assert _tree(paths.user_dir) == before


def test_measure_index_timing_leaves_user_dir_untouched_and_warm_run_uses_cache(sandbox, monkeypatch):
    paths, data = sandbox
    before = _tree(paths.user_dir)
    assert _run("measure_index_timing", paths, monkeypatch, "--data-root", str(data)) == 0
    assert _tree(paths.user_dir) == before

    def no_parse(*_args):
        raise AssertionError("warm run parsed a file instead of loading the cached manifest")

    monkeypatch.setattr(cache_mod, "_parse_file_objects", no_parse)
    assert _run("measure_index_timing", paths, monkeypatch, "--data-root", str(data), "--warm-only") == 0
    assert _tree(paths.user_dir) == before
