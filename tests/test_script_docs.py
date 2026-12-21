"""Unit tests for stellaris_codex.validate.script_docs."""

from __future__ import annotations

import os
import zipfile
from pathlib import Path

from stellaris_codex.validate.script_docs import (
    ScriptDocEntry,
    ScriptDocs,
    _parse_doc_entries,
    load_script_docs,
)

SAMPLE_EFFECTS = """\
== EFFECTS ==

add_minerals - Adds minerals to the country.
  Supported Scopes: country
  Example: add_minerals = 100


add_minerals - Duplicate definition that must be ignored.
  Supported Scopes: planet

namespace:custom_effect - Effect with colon in its name.
  Line two of description.
"""

SAMPLE_TRIGGERS = """\
has_ethic - Checks if country has an ethic.
  Supported Scopes: country

scope:has_flag - Trigger with colon in name.
"""

SAMPLE_SCOPES = """\
Owner - Switches to the owner scope.
  Input Scopes: planet, ship

Capital_Scope - Switches to the capital planet.
"""


def _write_log(path: Path, text: str, *, bom: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoding = "utf-8-sig" if bom else "utf-8"
    path.write_text(text, encoding=encoding)


def test_parse_doc_entries_multiline_colons_duplicates_and_trimming() -> None:
    entries = _parse_doc_entries(SAMPLE_EFFECTS)
    assert set(entries.keys()) == {"add_minerals", "namespace:custom_effect"}

    first = entries["add_minerals"]
    assert isinstance(first, ScriptDocEntry)
    assert first.name == "add_minerals"
    assert "Adds minerals to the country." in first.text
    assert "Supported Scopes: country" in first.text
    assert "Duplicate definition" not in first.text
    assert not first.text.endswith("\n")

    colon = entries["namespace:custom_effect"]
    assert colon.name == "namespace:custom_effect"
    assert "Line two of description." in colon.text


def test_load_script_docs_from_user_dir_and_scopes(tmp_path: Path) -> None:
    docs_dir = tmp_path / "user" / "logs" / "script_documentation"
    _write_log(docs_dir / "effects.log", SAMPLE_EFFECTS, bom=True)
    _write_log(docs_dir / "triggers.log", SAMPLE_TRIGGERS)
    _write_log(docs_dir / "scopes.log", SAMPLE_SCOPES)

    docs = load_script_docs(user_dir=tmp_path / "user")
    assert isinstance(docs, ScriptDocs)
    assert "add_minerals" in docs.effects
    assert "namespace:custom_effect" in docs.effects
    assert "has_ethic" in docs.triggers
    assert "scope:has_flag" in docs.triggers
    assert docs.scopes == frozenset({"owner", "capital_scope"})
    assert docs.source_label == str(docs_dir)
    assert docs.effects_mtime is not None
    assert docs.game_binary_mtime is None
    assert docs.is_stale is False


def test_modifiers_log_is_completely_ignored(tmp_path: Path) -> None:
    docs_dir = tmp_path / "docs"
    _write_log(docs_dir / "effects.log", SAMPLE_EFFECTS)
    _write_log(docs_dir / "triggers.log", SAMPLE_TRIGGERS)
    # Create an invalid/directory modifiers.log to prove it is never opened or parsed.
    (docs_dir / "modifiers.log").mkdir(parents=True)

    docs = load_script_docs(docs_dir=docs_dir)
    assert docs is not None
    assert "add_minerals" in docs.effects
    assert "has_ethic" in docs.triggers
    assert docs.scopes == frozenset()


def test_load_returns_none_when_required_logs_missing_or_empty(tmp_path: Path) -> None:
    # Missing everything
    assert load_script_docs() is None

    # Missing triggers.log
    d1 = tmp_path / "missing_triggers"
    _write_log(d1 / "effects.log", SAMPLE_EFFECTS)
    assert load_script_docs(docs_dir=d1) is None

    # Missing effects.log
    d2 = tmp_path / "missing_effects"
    _write_log(d2 / "triggers.log", SAMPLE_TRIGGERS)
    assert load_script_docs(docs_dir=d2) is None

    # 0-byte effects.log
    d3 = tmp_path / "empty_effects"
    _write_log(d3 / "effects.log", "")
    _write_log(d3 / "triggers.log", SAMPLE_TRIGGERS)
    assert load_script_docs(docs_dir=d3) is None

    # Zero-entry effects.log (headers only, no valid entries)
    d4 = tmp_path / "no_entries"
    _write_log(d4 / "effects.log", "== EFFECTS ==\njust some prose without headers\n")
    _write_log(d4 / "triggers.log", SAMPLE_TRIGGERS)
    assert load_script_docs(docs_dir=d4) is None

    # Corrupt zip
    bad_zip = tmp_path / "corrupt.zip"
    bad_zip.write_bytes(b"not a valid zip file")
    assert load_script_docs(snapshot_zip=bad_zip) is None


def test_staleness_against_stellaris_exe_and_launcher_settings_fallback(tmp_path: Path) -> None:
    docs_dir = tmp_path / "docs"
    _write_log(docs_dir / "effects.log", SAMPLE_EFFECTS)
    _write_log(docs_dir / "triggers.log", SAMPLE_TRIGGERS)

    game_dir = tmp_path / "game"
    game_dir.mkdir()
    exe = game_dir / "stellaris.exe"
    exe.write_bytes(b"MZ")

    # effects.log older than stellaris.exe -> stale
    os.utime(docs_dir / "effects.log", (1_700_000_000, 1_700_000_000))
    os.utime(exe, (1_700_001_000, 1_700_001_000))
    stale_docs = load_script_docs(docs_dir=docs_dir, game_dir=game_dir)
    assert stale_docs is not None
    assert stale_docs.is_stale is True
    assert stale_docs.effects_mtime == 1_700_000_000
    assert stale_docs.game_binary_mtime == 1_700_001_000

    # effects.log newer than stellaris.exe -> not stale
    os.utime(docs_dir / "effects.log", (1_700_002_000, 1_700_002_000))
    fresh_docs = load_script_docs(docs_dir=docs_dir, game_dir=game_dir)
    assert fresh_docs is not None
    assert fresh_docs.is_stale is False

    # Fallback to launcher-settings.json when binary is absent
    exe.unlink()
    launcher = game_dir / "launcher-settings.json"
    launcher.write_text('{"version": "3.14"}', encoding="utf-8")
    os.utime(docs_dir / "effects.log", (1_700_000_000, 1_700_000_000))
    os.utime(launcher, (1_700_003_000, 1_700_003_000))
    fallback_docs = load_script_docs(docs_dir=docs_dir, game_dir=game_dir)
    assert fallback_docs is not None
    assert fallback_docs.is_stale is True
    assert fallback_docs.game_binary_mtime == 1_700_003_000


def test_load_script_docs_from_snapshot_zip_case_insensitive(tmp_path: Path) -> None:
    snap = tmp_path / "vanilla-snapshot.zip"
    with zipfile.ZipFile(snap, "w") as zf:
        zf.writestr("Script_Documentation/Effects.log", SAMPLE_EFFECTS)
        zf.writestr("script_documentation/triggers.log", SAMPLE_TRIGGERS)
        zf.writestr("script_documentation/SCOPES.LOG", SAMPLE_SCOPES)
        zf.writestr("script_documentation/modifiers.log", "mod_only_modifier - Should be ignored\n")

    docs = load_script_docs(snapshot_zip=snap)
    assert docs is not None
    assert "add_minerals" in docs.effects
    assert "has_ethic" in docs.triggers
    assert docs.scopes == frozenset({"owner", "capital_scope"})
    assert docs.source_label == str(snap)
    assert docs.effects_mtime is None
    assert docs.game_binary_mtime is None
    assert docs.is_stale is False


def test_load_script_docs_from_snapshot_zip_missing_required_member(tmp_path: Path) -> None:
    snap = tmp_path / "incomplete.zip"
    with zipfile.ZipFile(snap, "w") as zf:
        zf.writestr("script_documentation/effects.log", SAMPLE_EFFECTS)

    assert load_script_docs(snapshot_zip=snap) is None
