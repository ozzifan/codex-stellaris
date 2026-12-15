"""Codex: Stellaris Catalog & Tech Whiteboard package."""

from stellaris_codex.catalog.categories import (
    CURATED_CATEGORIES,
    CategoryDef,
    list_catalog_categories,
    map_folder_to_category,
)
from stellaris_codex.catalog.loca import (
    LocaStore,
    build_loca_store,
    format_loca_text,
    resolve_entity_loca,
)
from stellaris_codex.catalog.parser import (
    extract_entity_stats,
    format_modifier,
    parse_clausewitz_block,
)
from stellaris_codex.catalog.tech_tree import (
    TechGraph,
    TechNode,
    build_tech_graph,
    detect_cycle_from_nodes,
    get_tech_subgraph,
    rewrite_tech_block,
)

__all__ = [
    "CURATED_CATEGORIES",
    "CategoryDef",
    "LocaStore",
    "TechGraph",
    "TechNode",
    "build_loca_store",
    "build_tech_graph",
    "detect_cycle_from_nodes",
    "extract_entity_stats",
    "format_loca_text",
    "format_modifier",
    "get_tech_subgraph",
    "list_catalog_categories",
    "map_folder_to_category",
    "parse_clausewitz_block",
    "resolve_entity_loca",
    "rewrite_tech_block",
]
