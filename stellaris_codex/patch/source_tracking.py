"""Helpers for recording non-patch source provenance and digests on PatchEntry."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from stellaris_codex.index.vfs import DigestCache, VfsLayerInput, _lazy_file_sha256
from stellaris_codex.model.types import ObjectDef, ProvenanceEntry

if TYPE_CHECKING:
    from stellaris_codex.model.types import FileEntry

MAX_UPSTREAM_TEXT_BYTES = 2_000_000


def normalize_upstream_text(text: str) -> str:
    """Strip a leading UTF-8 BOM and normalize CRLF line endings to LF."""
    return text.removeprefix("\ufeff").replace("\r\n", "\n")


@dataclass(frozen=True)
class SourceHashResult:
    """Result of evaluating a pinned entry's current source hash in a layer."""

    found: bool
    new_hash: str
    changed: bool
    objects: tuple[ObjectDef, ...] = ()


def extract_object_hash_and_slice(
    raw_bytes: bytes,
    relpath: str,
    object_id: str,
    *,
    start_line: int | None = None,
) -> tuple[str, str] | None:
    """Parse raw file bytes and return ``(normalized_hash, normalized_slice)`` for ``object_id``.

    Returns ``None`` when the file yields no matching object.
    """
    from stellaris_codex.index.cache import parse_manifest_file_objects
    from stellaris_codex.index.resolver import split_lines

    norm_rel = _norm_relpath(relpath)
    objects, _errors = parse_manifest_file_objects(raw_bytes, norm_rel)
    target = next(
        (
            obj
            for obj in objects
            if obj.object_id == object_id and (start_line is None or obj.start_line == start_line)
        ),
        None,
    )
    if target is None:
        return None
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    lines = split_lines(text)
    s = max(0, target.start_line - 1)
    e = target.end_line
    slice_text = normalize_upstream_text("".join(lines[s:e]))
    return (target.normalized_hash or "", slice_text)


def evaluate_source_hash(
    tier: str,
    key: str,
    source_hash: str,
    layer: VfsLayerInput,
    fe: FileEntry,
    digest_cache: DigestCache | None = None,
) -> SourceHashResult:
    """Evaluate whether a tracked object or file in ``layer`` differs from ``source_hash``.

    Shared by ``check_entry_staleness`` and ``compute_upstream_diff`` so both agree on
    duplicate ``object_id`` handling and file SHA-256 digests.
    """
    if tier == "object":
        matches = tuple(obj for obj in fe.objects if obj.object_id == key)
        if not matches:
            return SourceHashResult(found=False, new_hash="", changed=False, objects=())
        changed = not any((obj.normalized_hash or "") == source_hash for obj in matches)
        return SourceHashResult(
            found=True,
            new_hash=matches[0].normalized_hash or "",
            changed=changed,
            objects=matches,
        )

    current = _lazy_file_sha256(layer, fe, digest_cache)
    if not current:
        return SourceHashResult(found=True, new_hash="", changed=False, objects=())
    return SourceHashResult(
        found=True,
        new_hash=current,
        changed=(current != source_hash),
        objects=(),
    )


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
