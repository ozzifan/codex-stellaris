"""Patch builder, materializer, workspace, and deployment modules."""

from stellaris_codex.patch.materializer import (
    FilenameSelectionError,
    PatchEntry,
    choose_target_filename,
    extract_referenced_local_vars,
    materialize_patch_tree,
)

__all__ = [
    "FilenameSelectionError",
    "PatchEntry",
    "choose_target_filename",
    "extract_referenced_local_vars",
    "materialize_patch_tree",
]
