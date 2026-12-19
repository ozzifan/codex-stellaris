"""Tests for tools/release/draft_release_notes.py (used by the Draft release workflow)."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("draft_release_notes", ROOT / "tools" / "release" / "draft_release_notes.py")
drn = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drn)


def _copy_repo_bits(tmp_path: Path) -> Path:
    for rel in (
        "pyproject.toml",
        "CHANGELOG.md",
        "web/package.json",
        ".github/release-notes-template.md",
        "docs/steam-changenotes.md",
    ):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    return tmp_path


def test_current_version_renders_notes() -> None:
    version = json.loads((ROOT / "web" / "package.json").read_text(encoding="utf-8"))["version"]
    drn.check_versions(version)
    notes = drn.render_notes(version)
    assert f"## What's changed in {version}" in notes
    assert f"/blob/v{version}/CHANGELOG.md" in notes
    assert "{{" not in notes
    assert "### Fixed" in notes  # pulled from the CHANGELOG section


def test_mismatched_python_version_is_refused(tmp_path: Path) -> None:
    root = _copy_repo_bits(tmp_path)
    with pytest.raises(drn.ReleaseError, match="pyproject.toml says"):
        drn.check_versions("9.9.9", root)


def test_mismatched_web_version_is_refused(tmp_path: Path) -> None:
    root = _copy_repo_bits(tmp_path)
    pkg = root / "web" / "package.json"
    data = json.loads(pkg.read_text(encoding="utf-8"))
    py_version = data["version"]
    data["version"] = "0.0.1"
    pkg.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(drn.ReleaseError, match="web/package.json says"):
        drn.check_versions(py_version, root)


def test_missing_changelog_section_is_refused(tmp_path: Path) -> None:
    root = _copy_repo_bits(tmp_path)
    with pytest.raises(drn.ReleaseError, match=r"no '## \[9.9.9\]' section"):
        drn.changelog_section("9.9.9", root)


def test_invalid_version_is_refused() -> None:
    with pytest.raises(drn.ReleaseError, match="not a valid version"):
        drn.check_versions("banana")


def test_main_writes_file_and_strips_leading_v(tmp_path: Path) -> None:
    version = json.loads((ROOT / "web" / "package.json").read_text(encoding="utf-8"))["version"]
    out = tmp_path / "notes.md"
    assert drn.main(["x", f"v{version}", str(out)]) == 0
    assert out.read_text(encoding="utf-8").startswith("> [!WARNING]")
    assert drn.main(["x", "9.9.9", str(out)]) == 1


def test_current_version_has_a_steam_note() -> None:
    version = json.loads((ROOT / "web" / "package.json").read_text(encoding="utf-8"))["version"]
    drn.check_steam_notes(version)


def test_missing_steam_note_is_refused(tmp_path: Path) -> None:
    root = _copy_repo_bits(tmp_path)
    with pytest.raises(drn.ReleaseError, match=r"no '## \[9.9.9\]' Steam note"):
        drn.check_steam_notes("9.9.9", root)


def test_missing_steam_notes_file_is_refused(tmp_path: Path) -> None:
    root = _copy_repo_bits(tmp_path)
    (root / "docs" / "steam-changenotes.md").unlink()
    with pytest.raises(drn.ReleaseError, match="Steam note"):
        drn.check_steam_notes("0.1.0-beta.2", root)


def test_every_steam_note_is_plain_ascii() -> None:
    text = (ROOT / "docs" / "steam-changenotes.md").read_text(encoding="utf-8")
    for version in re.findall(r"^## \[([^\]]+)\]", text, re.M):
        if version != "Unreleased":
            drn.steam_note(version)


def test_non_ascii_steam_note_is_refused(tmp_path: Path) -> None:
    root = _copy_repo_bits(tmp_path)
    notes = root / "docs" / "steam-changenotes.md"
    notes.write_text(
        notes.read_text(encoding="utf-8").replace("[b]0.1.0-beta.2[/b]", "[b]0.1.0-beta.2\u2026[/b]"),
        encoding="utf-8",
    )
    with pytest.raises(drn.ReleaseError, match="characters Steam may drop"):
        drn.steam_note("0.1.0-beta.2", root)
