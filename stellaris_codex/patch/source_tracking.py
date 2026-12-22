"""Helpers for recording non-patch source provenance and digests on PatchEntry."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence

from stellaris_codex.index.vfs import VfsLayerInput
from stellaris_codex.model.types import ProvenanceEntry


def _norm_relpath(relpath: str) -> str:
    return relpath.replace("\\", "/").strip("/").lower()


def is_codex_patch_registry_id(registry_id: str) -> bool:
    """Return True if registry_id refers to a Codex-generated patch mod."""
    return registry_id.startswith("mod/codex_patch_") and registry_id.endswith(".mod")


def pick_source_provenance(
    timeline: Sequence[ProvenanceEntry],
    preferred_layer: int | None,
) -> ProvenanceEntry | None:
    """The preferred layer's entry if it is not a Codex patch; otherwise the highest
    non-patch layer below it (the mod the patch overrides); otherwise the highest
    non-patch layer; otherwise None.

    Falling back to the *highest* layer matters: the lowest non-patch layer is usually
    vanilla, and tracking vanilla would miss changes to the mod the patch really overrides.
    """
    non_patch = [p for p in timeline if not is_codex_patch_registry_id(p.registry_id)]
    if not non_patch:
        return None
    if preferred_layer is not None:
        preferred = next((p for p in timeline if p.layer_index == preferred_layer), None)
        if preferred is not None and not is_codex_patch_registry_id(preferred.registry_id):
            return preferred
        below = [p for p in non_patch if p.layer_index < preferred_layer]
        if below:
            return max(below, key=lambda p: p.layer_index)
    return max(non_patch, key=lambda p: p.layer_index)


def object_hash_in_layer(
    layer: VfsLayerInput,
    relpath: str,
    object_id: str,
    start_line: int | None,
) -> str:
    """normalized_hash of the ObjectDef in layer.manifest.files[relpath.lower()]
    whose object_id matches (and whose start_line matches when given); "" if absent."""
    fe = layer.manifest.files.get(_norm_relpath(relpath))
    if fe is None:
        return ""
    for obj in fe.objects:
        if obj.object_id == object_id and (start_line is None or obj.start_line == start_line):
            return obj.normalized_hash or ""
    return ""


def sha256_bytes(raw: bytes) -> str:
    """Return lowercase hex SHA-256 digest of raw bytes."""
    return hashlib.sha256(raw).hexdigest()
