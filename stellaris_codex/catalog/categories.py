"""Curated Catalog categories and generic folder mapping."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any

from stellaris_codex.index.resolver import WorldIndex


@dataclass(frozen=True)
class CategoryDef:
    """Definition of a curated Encyclopedia category."""

    id: str
    name: str
    folders: tuple[str, ...]


CURATED_CATEGORIES: tuple[CategoryDef, ...] = (
    CategoryDef("technology", "Technologies", ("common/technology",)),
    CategoryDef(
        "traditions",
        "Traditions",
        ("common/traditions", "common/tradition_categories"),
    ),
    CategoryDef("ascension_perks", "Ascension Perks", ("common/ascension_perks",)),
    CategoryDef("civics", "Civics & Origins", ("common/governments/civics",)),
    CategoryDef("traits", "Traits", ("common/traits",)),
    CategoryDef("buildings", "Buildings", ("common/buildings",)),
    CategoryDef("districts", "Districts", ("common/districts",)),
    CategoryDef(
        "edicts_decisions",
        "Edicts & Decisions",
        ("common/edicts", "common/decisions"),
    ),
    CategoryDef("ships", "Ship Sizes", ("common/ship_sizes",)),
    CategoryDef(
        "relics_modifiers",
        "Relics & Modifiers",
        ("common/relics", "common/static_modifiers"),
    ),
)

_FOLDER_TO_CATEGORY: dict[str, str] = {
    folder: cat.id for cat in CURATED_CATEGORIES for folder in cat.folders
}

_GENERIC_TOP_FOLDERS: frozenset[str] = frozenset(
    {"events", "prescripted_countries", "missions", "situation_log", "interface"}
)


def map_folder_to_category(folder: str) -> str:
    """Map a normalized Stellaris folder to a curated category ID or `'generic'`."""
    norm = folder.replace("\\", "/").strip("/").lower()
    return _FOLDER_TO_CATEGORY.get(norm, "generic")


def _is_generic_catalog_folder(folder: str) -> bool:
    if folder in _FOLDER_TO_CATEGORY:
        return False
    if folder.startswith("common/"):
        return True
    top = folder.split("/", 1)[0]
    return top in _GENERIC_TOP_FOLDERS


def list_catalog_categories(world_index: WorldIndex) -> list[dict[str, Any]]:
    """Return the 10 curated categories plus indexed generic folders with object counts."""
    folder_counts: Counter[str] = Counter()
    for obj in world_index.winning_objects.values():
        folder_counts[obj.category] += 1

    result: list[dict[str, Any]] = []
    for cat in CURATED_CATEGORIES:
        count = sum(folder_counts.get(folder, 0) for folder in cat.folders)
        result.append(
            {
                "id": cat.id,
                "name": cat.name,
                "folders": list(cat.folders),
                "count": count,
                "curated": True,
            }
        )

    generic_folders = sorted(
        folder for folder, count in folder_counts.items() if count > 0 and _is_generic_catalog_folder(folder)
    )
    for folder in generic_folders:
        result.append(
            {
                "id": folder,
                "name": folder,
                "folders": [folder],
                "count": folder_counts[folder],
                "curated": False,
            }
        )

    return result
