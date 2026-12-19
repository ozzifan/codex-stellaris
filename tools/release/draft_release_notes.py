"""Check a release version and write its draft release notes.

Used by .github/workflows/release-draft.yml. It can also be run locally:

    python tools/release/draft_release_notes.py 0.1.0-beta.2 notes.md

It stops with a clear message if the version in pyproject.toml or
web/package.json doesn't match, or if CHANGELOG.md or docs/steam-changenotes.md
has no section for it.
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

from packaging.version import InvalidVersion, Version

ROOT = Path(__file__).resolve().parents[2]


class ReleaseError(Exception):
    pass


def check_versions(version: str, root: Path = ROOT) -> None:
    """Fail unless the Python and web package versions both equal `version`."""
    try:
        wanted = Version(version)
    except InvalidVersion as exc:
        raise ReleaseError(f"'{version}' is not a valid version number.") from exc

    py_version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if Version(py_version) != wanted:
        raise ReleaseError(
            f"pyproject.toml says {py_version}, not {version}. Bump the version in a pull request first."
        )

    web_version = json.loads((root / "web" / "package.json").read_text(encoding="utf-8"))["version"]
    if web_version != version:
        raise ReleaseError(
            f"web/package.json says {web_version}, not {version}. Bump the version in a pull request first."
        )


def changelog_section(version: str, root: Path = ROOT) -> str:
    """Return the body of the `## [version]` section of CHANGELOG.md."""
    text = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    pattern = re.compile(rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", re.S | re.M)
    match = pattern.search(text)
    if not match or not match.group(1).strip():
        raise ReleaseError(f"CHANGELOG.md has no '## [{version}]' section with content.")
    return match.group(1).strip()


def steam_note(version: str, root: Path = ROOT) -> str:
    """Return the Steam note (the text in the grey box) for `version` from docs/steam-changenotes.md.

    Fails if the note is missing or contains anything but plain ASCII, which Steam may drop.
    """
    path = root / "docs" / "steam-changenotes.md"
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    pattern = re.compile(rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", re.S | re.M)
    match = pattern.search(text)
    box = re.search(r"^```text\n(.*?)^```", match.group(1), re.S | re.M) if match else None
    if not box or "[list]" not in box.group(1):
        raise ReleaseError(
            f"docs/steam-changenotes.md has no '## [{version}]' Steam note. "
            "Rename its [Unreleased] section to this version in the version-bump pull request."
        )
    note = box.group(1).strip()
    bad = sorted({ch for ch in note if ord(ch) > 127})
    if bad:
        raise ReleaseError(
            f"The '## [{version}]' Steam note contains characters Steam may drop: {' '.join(bad)}. "
            "Use plain ASCII (for example ... instead of \u2026, ' instead of \u2019)."
        )
    return note


def check_steam_notes(version: str, root: Path = ROOT) -> None:
    """Fail unless docs/steam-changenotes.md has a plain-ASCII `## [version]` Steam note."""
    steam_note(version, root)


def render_notes(version: str, root: Path = ROOT) -> str:
    template = (root / ".github" / "release-notes-template.md").read_text(encoding="utf-8")
    return (
        template.replace("{{CHANGES}}", changelog_section(version, root))
        .replace("{{VERSION}}", version)
        .replace("{{TAG}}", f"v{version}")
    )


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("Usage: draft_release_notes.py VERSION OUTPUT_FILE", file=sys.stderr)
        return 2
    version = argv[1].removeprefix("v")
    try:
        check_versions(version)
        check_steam_notes(version)
        notes = render_notes(version)
    except ReleaseError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    Path(argv[2]).write_text(notes, encoding="utf-8")
    print(f"Wrote release notes for v{version} to {argv[2]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
