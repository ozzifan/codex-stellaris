"""Tests for tools/release/build_workshop_kit.py (used by the Draft release workflow)."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "release"))
_spec = importlib.util.spec_from_file_location("build_workshop_kit", ROOT / "tools" / "release" / "build_workshop_kit.py")
bwk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bwk)

VERSION = json.loads((ROOT / "web" / "package.json").read_text(encoding="utf-8"))["version"]


def _copy_repo_bits(tmp_path: Path) -> Path:
    for rel in ("README.md", "docs/steam-changenotes.md", "workshop/descriptor.mod", "workshop/thumbnail.png", "workshop/UPDATE_STEPS.txt", "workshop/page-description.txt"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    return tmp_path


def test_kit_for_current_version(tmp_path: Path) -> None:
    out = bwk.build_kit(VERSION, tmp_path / "kit")
    mod = out / "codex_stellaris_workshop"
    descriptor = (mod / "descriptor.mod").read_text(encoding="utf-8")
    assert f'version="{VERSION}"' in descriptor
    assert 'remote_file_id="3856599731"' in descriptor
    assert "path=" not in descriptor
    outer = (out / "codex_stellaris_workshop.mod").read_text(encoding="utf-8")
    assert outer.startswith(descriptor.rstrip("\n"))
    assert outer.endswith('path="mod/codex_stellaris_workshop"\n')
    assert (mod / "README.md").read_bytes() == (ROOT / "README.md").read_bytes()
    assert (mod / "thumbnail.png").read_bytes() == (ROOT / "workshop" / "thumbnail.png").read_bytes()
    notes = (out / "STEAM_CHANGE_NOTES.txt").read_bytes()
    assert notes.startswith(f"[b]{VERSION}".encode()) and b"\r\n" in notes
    page = (out / "STEAM_PAGE_DESCRIPTION.txt").read_bytes().decode("ascii")
    assert "Setup.exe" in page and "\r\n" in page and "no installer yet" not in page
    for tag in ("b", "i", "h2", "url", "list", "olist"):
        assert len(re.findall(rf"\[{tag}[\]=]", page)) == page.count(f"[/{tag}]"), tag
    steps = (out / "UPDATE_STEPS.txt").read_bytes().decode("ascii")
    assert VERSION in steps and "{{" not in steps


def test_kit_needs_remote_file_id(tmp_path: Path) -> None:
    root = _copy_repo_bits(tmp_path / "repo")
    desc = root / "workshop" / "descriptor.mod"
    desc.write_text(desc.read_text(encoding="utf-8").replace('remote_file_id="3856599731"\n', ""), encoding="utf-8")
    with pytest.raises(bwk.ReleaseError, match="remote_file_id"):
        bwk.build_kit(VERSION, tmp_path / "kit", root)


def test_kit_needs_a_steam_note(tmp_path: Path) -> None:
    root = _copy_repo_bits(tmp_path / "repo")
    with pytest.raises(bwk.ReleaseError, match="Steam note"):
        bwk.build_kit("9.9.9", tmp_path / "kit", root)


@pytest.mark.parametrize(("text", "message"), [("", "empty"), ("It\u2019s", "ASCII"), ("x" * 8001, "longer")])
def test_kit_refuses_a_bad_page_description(tmp_path: Path, text: str, message: str) -> None:
    root = _copy_repo_bits(tmp_path / "repo")
    (root / "workshop" / "page-description.txt").write_text(text, encoding="utf-8")
    with pytest.raises(bwk.ReleaseError, match=message):
        bwk.build_kit(VERSION, tmp_path / "kit", root)
    assert not (tmp_path / "kit").exists()


def test_kit_refuses_non_empty_folder(tmp_path: Path) -> None:
    out = tmp_path / "kit"
    out.mkdir()
    (out / "old.txt").write_text("x", encoding="utf-8")
    with pytest.raises(bwk.ReleaseError, match="not empty"):
        bwk.build_kit(VERSION, out)
