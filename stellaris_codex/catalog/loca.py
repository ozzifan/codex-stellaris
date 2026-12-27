"""Lazy English localisation store with Stellaris FIOS/LIOS precedence."""

from __future__ import annotations

import posixpath
import re
import zipfile
from dataclasses import dataclass, field

from stellaris_codex.formats.localisation import (
    is_english_localisation_text,
    match_localisation_entry,
)
from stellaris_codex.index.resolver import WorldIndex, read_layer_bytes
from stellaris_codex.index.rules import english_localisation_rule
from stellaris_codex.model.types import FileEntry

_REF_RE = re.compile(r"\$([^$|]+?)(?:\|[^$]*)?\$")
_COLOR_RE = re.compile(r"§(?:!|[A-Za-z0-9_])")
_CONCEPT_PAIR_RE = re.compile(r"\['[^']+',\s*'([^']+)'\]")
_CONCEPT_SINGLE_RE = re.compile(r"\['([^'\]]+)'\]")
_ICON_RE = re.compile(r"£([^£]+)£")
_TRAIT_TIER_SUFFIX_RE = re.compile(r"_(?:2|3|4)$")


def format_loca_text(text: str) -> str:
    """Format Stellaris localisation markup into clean human-readable English text."""
    out = text.replace('\\"', '"').replace("\\n", "\n")
    out = _COLOR_RE.sub("", out)
    out = _CONCEPT_PAIR_RE.sub(r"\1", out)
    out = _CONCEPT_SINGLE_RE.sub(r"\1", out)
    out = _ICON_RE.sub(r"[\1]", out)
    return out


@dataclass
class LocaStore:
    """In-memory English localisation store built from a resolved `WorldIndex`."""

    raw_map: dict[str, str] = field(default_factory=dict)
    _lower_map: dict[str, str] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if self.raw_map and not self._lower_map:
            self._lower_map = {k.lower(): k for k in self.raw_map}

    def lookup_case_insensitive(self, key: str) -> str | None:
        """Look up raw localisation text by exact key or case-insensitive fallback."""
        if key in self.raw_map:
            return self.raw_map[key]
        canonical = self._lower_map.get(key.lower())
        if canonical is not None:
            return self.raw_map.get(canonical)
        return None

    def _expand(self, text: str, depth: int, visited: frozenset[str]) -> str:
        if depth >= 0 and "$" not in text:
            return text

        def _replace(match: re.Match[str]) -> str:
            ref_key = match.group(1)
            if ref_key in visited or depth <= 0:
                return match.group(0)
            ref_raw = self.raw_map.get(ref_key)
            if ref_raw is None:
                return match.group(0)
            return self._expand(ref_raw, depth - 1, visited | {ref_key})

        return _REF_RE.sub(_replace, text)

    def resolve_loc_text(self, key: str, max_depth: int = 6) -> tuple[str, str]:
        """Return `(raw_text, formatted_text)` for `key`, expanding `$ref|fmt$` recursively."""
        raw = self.raw_map.get(key)
        if raw is None:
            return ("", "")
        expanded = self._expand(raw, max_depth, frozenset({key}))
        return (raw, format_loca_text(expanded))

    def resolve_entity_loca(
        self,
        category: str,
        object_id: str,
        custom_desc_key: str | None = None,
    ) -> dict[str, str]:
        """Resolve English `name` and `description` with category-aware key fallbacks."""
        cat = category.replace("\\", "/").strip("/").lower()
        name_keys: list[str] = []
        desc_keys: list[str] = []

        if custom_desc_key:
            desc_keys.append(custom_desc_key)

        if cat == "common/edicts" or cat.startswith("common/edicts/"):
            name_keys.extend(
                [f"edict_{object_id}", f"edict_{object_id}_name", object_id, f"{object_id}_name"]
            )
            desc_keys.extend(
                [
                    f"edict_{object_id}_desc",
                    f"edict_{object_id}_effect",
                    f"{object_id}_desc",
                    f"{object_id}_effect",
                ]
            )
        elif cat == "common/traditions" or cat.startswith("common/traditions/"):
            name_keys.extend([object_id, f"{object_id}_name"])
            desc_keys.extend(
                [
                    f"{object_id}_desc",
                    f"{object_id}_delayed",
                    f"{object_id}_effects",
                    f"{object_id}_effect",
                ]
            )
        elif cat == "common/traits" or cat.startswith("common/traits/"):
            name_keys.extend([object_id, f"{object_id}_name"])
            desc_keys.extend([f"{object_id}_desc", f"{object_id}_effect"])
            base_id = _TRAIT_TIER_SUFFIX_RE.sub("", object_id)
            if base_id != object_id:
                name_keys.extend([base_id, f"{base_id}_name"])
                desc_keys.extend([f"{base_id}_desc", f"{base_id}_effect"])
        else:
            name_keys.extend([object_id, f"{object_id}_name"])
            desc_keys.extend([f"{object_id}_desc", f"{object_id}_effect"])

        name = ""
        for k in name_keys:
            if k in self.raw_map:
                _, name = self.resolve_loc_text(k)
                break
        if not name:
            name = object_id.replace("_", " ").title()

        description = ""
        for k in desc_keys:
            if k in self.raw_map:
                _, description = self.resolve_loc_text(k)
                break

        return {"name": name, "description": description}


def resolve_entity_loca(
    loca: LocaStore,
    category: str,
    object_id: str,
    custom_desc_key: str | None = None,
) -> dict[str, str]:
    """Module-level convenience wrapper for `LocaStore.resolve_entity_loca`."""
    return loca.resolve_entity_loca(category, object_id, custom_desc_key=custom_desc_key)


def _read_entries(text: str) -> list[tuple[str, str]]:
    matches = (match_localisation_entry(line) for line in text.lstrip("\ufeff").splitlines())
    return [(m.group(1), m.group(2)) for m in matches if m]


def build_loca_store(world_index: WorldIndex) -> LocaStore:
    """Build a `LocaStore` from `world_index.active_files` following Stellaris precedence."""
    layer_by_idx = {layer.layer_index: layer for layer in world_index.layers}

    ordinary: list[tuple[int, FileEntry]] = []
    replace: list[tuple[int, FileEntry]] = []

    for relpath, (layer_idx, fe) in world_index.active_files.items():
        rule = english_localisation_rule(relpath)
        if rule == "LOCA_ORDINARY":
            ordinary.append((layer_idx, fe))
        elif rule == "LOCA_REPLACE":
            replace.append((layer_idx, fe))

    # LOCA_ORDINARY: smallest UTF-8 basename wins -> process descending so winner is applied last
    ordinary.sort(
        key=lambda item: (posixpath.basename(item[1].display_path).encode("utf-8"), -item[0]),
        reverse=True,
    )
    # LOCA_REPLACE: largest UTF-8 basename wins -> process ascending so winner is applied last
    replace.sort(
        key=lambda item: (posixpath.basename(item[1].display_path).encode("utf-8"), item[0]),
    )

    raw_map: dict[str, str] = {}
    # Inside one file the first line wins in an ordinary file and the last in a replace file,
    # as in `resolve_world_index`.
    for files, first_line_wins in ((ordinary, True), (replace, False)):
        for layer_idx, fe in files:
            layer = layer_by_idx.get(layer_idx)
            if layer is None:
                continue
            try:
                data = read_layer_bytes(layer, fe.display_path)
            except (FileNotFoundError, OSError, zipfile.BadZipFile):
                continue
            text = data.decode("utf-8-sig", errors="replace")
            if not is_english_localisation_text(text, fe.relpath):
                continue
            entries = _read_entries(text)
            raw_map.update(reversed(entries) if first_line_wins else entries)

    return LocaStore(raw_map=raw_map)
