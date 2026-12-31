"""Parser for Paradox `.yml` localisation files."""

from __future__ import annotations

import hashlib
import re

from stellaris_codex.model.types import ObjectDef

_HEADER_RE = re.compile(r"^\s*l_[A-Za-z0-9_]+:\s*(?:#.*)?$")
_ENTRY_RE = re.compile(r'^\s*([A-Za-z0-9_.\-@\'+]+)(?::\d*)?\s*"(.*)"\s*(?:#[^"]*)?$')
_ENTRY_QUOTED_COMMENT_RE = re.compile(r'^\s*([A-Za-z0-9_.\-@\'+]+)(?::\d*)?\s*"((?:[^"\\]|\\.)*)"\s*#.*$')


def is_english_localisation_text(text: str, relpath: str) -> bool:
    """Check the header of a replace file whose name does not give a language."""
    norm = relpath.replace("\\", "/").lower()
    if norm.startswith("localisation/english/") and "/replace/" not in norm:
        return True
    if norm.endswith(".yml") and "_l_english" in norm.rsplit("/", 1)[-1]:
        return True
    for line in text.lstrip("\ufeff").splitlines():
        if _HEADER_RE.match(line):
            return line.strip().lower().startswith("l_english:")
    return True


def match_localisation_entry(line: str) -> re.Match[str] | None:
    """Match one `key:0 "text"` line; group 1 is the key and group 2 the text."""
    return _ENTRY_RE.match(line) or _ENTRY_QUOTED_COMMENT_RE.match(line)


def parse_localisation_yml(text: str, relpath: str) -> tuple[list[ObjectDef], list[str]]:
    """Parse Paradox localisation `.yml` text into `ObjectDef` records."""
    cleaned = text.lstrip("\ufeff")
    objects: list[ObjectDef] = []
    warnings: list[str] = []

    for ln, line in enumerate(cleaned.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if _HEADER_RE.match(line):
            continue
        match = match_localisation_entry(line)
        if not match:
            warnings.append(f"{relpath}:{ln}: Unrecognized localisation line")
            continue

        key, value = match.group(1), match.group(2)
        norm_hash = hashlib.sha256(value.encode("utf-8")).hexdigest()
        objects.append(
            ObjectDef(
                object_id=key,
                kind="loca",
                start_line=ln,
                end_line=ln,
                normalized_hash=norm_hash,
            )
        )

    return objects, warnings
