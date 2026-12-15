"""codex; Stellaris index package: folder rules, incremental cache, VFS, and conflict resolver."""

from stellaris_codex.index.cache import CACHE_VERSION, LayerManifest, build_or_load_layer_manifest
from stellaris_codex.index.resolver import WorldIndex, read_layer_lines, resolve_world_index
from stellaris_codex.index.rules import RuleSpec, lookup_folder_rule
from stellaris_codex.index.vfs import VfsLayerInput, VfsPlan, build_vfs_plan

__all__ = [
    "CACHE_VERSION",
    "LayerManifest",
    "RuleSpec",
    "VfsLayerInput",
    "VfsPlan",
    "WorldIndex",
    "build_or_load_layer_manifest",
    "build_vfs_plan",
    "lookup_folder_rule",
    "read_layer_lines",
    "resolve_world_index",
]
