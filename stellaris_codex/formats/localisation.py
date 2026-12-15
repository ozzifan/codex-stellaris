"""Parser for Paradox `.yml` localisation files."""

from __future__ import annotations

import hashlib
import re

from stellaris_codex.model.types import ObjectDef

_HEADER_RE = re.compile(r"^\s*l_[A-Za-z0-9_]+:\s*(?:#.*)?$")
_ENTRY_RE = re.compile(r'^\s*([A-Za-z0-9_.\-@\'+]+)(?::\d*)?\s*"(.*)"\s*(?:#[^"]*)?$')
_ENTRY_QUOTED_COMMENT_RE = re.compile(r'^\s*([A-Za-z0-9_.\-@\'+]+)(?::\d*)?\s*"((?:[^"\\]|\\.)*)"\s*#.*$')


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
        match = _ENTRY_RE.match(line) or _ENTRY_QUOTED_COMMENT_RE.match(line)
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
