"""Build patch entries from the live index: one code path for every route that creates them."""

from __future__ import annotations

import zipfile
from collections.abc import Sequence
from pathlib import Path

from stellaris_codex.index.resolver import (
    WinningObject,
    WorldIndex,
    _conflict_id,
    read_layer_bytes,
    read_layer_lines,
)
from stellaris_codex.index.rules import lookup_folder_rule
from stellaris_codex.index.vfs import VfsLayerInput
from stellaris_codex.model.types import ConflictRecord, ProvenanceEntry
from stellaris_codex.patch.materializer import (
    PatchEntry,
    _resolve_entry_relpath,
    choose_target_filename,
    extract_referenced_local_vars,
    reject_blocked_object_rule,
)
from stellaris_codex.patch.source_tracking import (
    object_hash_in_layer,
    pick_source_provenance,
    sha256_bytes,
)


def conflict_for_object(
    world_index: WorldIndex, wo: WinningObject, compat_version: str | None
) -> ConflictRecord:
    """Return the object's conflict, or a one-layer stand-in when only one layer defines it.

    The index knows no conflict for a stand-in, so callers record `wo.conflict_id` on the entry.
    """
    if wo.conflict_id:
        for conflict in world_index.conflicts:
            if conflict.conflict_id == wo.conflict_id:
                return conflict
    layer = _layer(world_index, wo.winner_layer)
    return ConflictRecord(
        conflict_id=_conflict_id("object", wo.category, wo.object_id),
        tier="object",
        scope="duplicate_ok",
        rule=lookup_folder_rule(wo.relpath, compat_version=compat_version)[1].rule,
        category=wo.category,
        key=wo.object_id,
        resolution_reason="",
        identical=False,
        winner_layer=wo.winner_layer,
        losing_layers=(),
        timeline=(
            ProvenanceEntry(
                layer_index=wo.winner_layer,
                mod_name=wo.winner_mod,
                registry_id=wo.winner_registry_id,
                relpath=wo.relpath,
                start_line=wo.start_line,
                end_line=wo.end_line,
                status="winner",
                normalized_hash=object_hash_in_layer(
                    layer, wo.relpath, wo.object_id, wo.start_line
                ),
            ),
        ),
    )


def target_filename_for(
    slug: str, conflict: ConflictRecord, rule: str, source_relpath: str
) -> str:
    """Choose the filename that beats every other participant, ignoring this patch's own file."""
    own_registry_id = f"mod/codex_patch_{slug}.mod"
    competitors = [
        Path(e.relpath.replace("\\", "/")).name
        for e in conflict.timeline
        if e.relpath and e.registry_id != own_registry_id
    ]
    return choose_target_filename(
        rule, conflict.category, slug, competitors, source_relpath=source_relpath
    )


def _layer(world_index: WorldIndex, layer_index: int) -> VfsLayerInput:
    layer = next((l for l in world_index.layers if l.layer_index == layer_index), None)
    if layer is None:
        raise FileNotFoundError(f"Layer not found: {layer_index}")
    return layer


def _participant(conflict: ConflictRecord, layer_index: int) -> ProvenanceEntry | None:
    return next((e for e in conflict.timeline if e.layer_index == layer_index), None)


def build_patch_entry(
    world_index: WorldIndex,
    slug: str,
    conflict: ConflictRecord,
    source_layer: int | None = None,
    *,
    whole_file: bool = False,
    custom_content: str | None = None,
    extra_source_layers: Sequence[int] = (),
    target_filename: str | None = None,
) -> tuple[PatchEntry, bytes | None]:
    """Build the entry that makes `source_layer` win `conflict`, plus its bytes when binary.

    Without `source_layer` the current winner is used. `whole_file` turns an object conflict into
    a full-file override of the source file.
    """
    if source_layer is None:
        source = next(e for e in conflict.timeline if e.status == "winner")
    else:
        found = _participant(conflict, source_layer)
        if found is None:
            raise FileNotFoundError(
                f"Layer {source_layer} does not participate in conflict {conflict.conflict_id}."
            )
        source = found
    layer = _layer(world_index, source.layer_index)

    is_file = whole_file or conflict.tier == "file"
    rule = "LOAD_ORDER" if is_file else conflict.rule
    if not is_file:
        reject_blocked_object_rule(rule, conflict.category)
    if target_filename is None:
        target_filename = target_filename_for(slug, conflict, rule, source.relpath)

    raw_bytes = read_layer_bytes(layer, source.relpath)
    is_binary = b"\x00" in raw_bytes
    if is_file and not is_binary:
        try:
            raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            is_binary = True

    blob_bytes: bytes | None = None
    local_vars: dict[str, str] = {}
    if custom_content is not None:
        content = custom_content
    elif is_binary:
        content = ""
        blob_bytes = raw_bytes
    elif is_file:
        content = read_layer_lines(layer, source.relpath, None, None)
    else:
        content = read_layer_lines(layer, source.relpath, source.start_line, source.end_line)
    content = content.replace("\r\n", "\n")

    if (
        not is_file
        and blob_bytes is None
        and not conflict.category.lower().startswith(("common/scripted_variables", "localisation"))
    ):
        if custom_content is not None:
            extras = [(idx, _participant(conflict, idx)) for idx in extra_source_layers]
            for idx, extra in extras:
                if extra is None:
                    raise ValueError(
                        f"Extra source layer {idx} does not participate in conflict {conflict.conflict_id}."
                    )
            for idx, extra in extras:
                if extra is not None and idx != source.layer_index:
                    extra_bytes = read_layer_bytes(_layer(world_index, idx), extra.relpath)
                    local_vars.update(
                        extract_referenced_local_vars(
                            extra_bytes.decode("utf-8-sig", errors="replace"), content
                        )
                    )
        local_vars.update(
            extract_referenced_local_vars(raw_bytes.decode("utf-8-sig", errors="replace"), content)
        )

    # Track the mod the content comes from; for a Codex patch layer, the mod below it.
    tracked = pick_source_provenance(conflict.timeline, source.layer_index)
    source_hash = ""
    if tracked is not None and not is_file:
        source_hash = tracked.normalized_hash or ""
    elif tracked is source:
        source_hash = sha256_bytes(raw_bytes)
    elif tracked is not None:
        try:
            source_hash = sha256_bytes(
                read_layer_bytes(_layer(world_index, tracked.layer_index), tracked.relpath)
            )
        except (OSError, KeyError, zipfile.BadZipFile):
            pass

    recorded = tracked if tracked is not None else source
    entry = PatchEntry(
        entry_id=conflict.conflict_id,
        tier="file" if is_file else "object",
        category=conflict.category,
        key=conflict.key,
        rule=rule,
        conflict_id=conflict.conflict_id,
        source_mod=recorded.mod_name,
        source_relpath=recorded.relpath,
        target_filename=target_filename,
        content_kind="binary" if blob_bytes is not None else "text",
        local_vars=local_vars,
        content=content,
        source_registry_id=tracked.registry_id if tracked is not None else "",
        source_hash=source_hash,
    )
    if not is_file:
        resolved = _resolve_entry_relpath(entry, slug)
        reject_blocked_object_rule(rule, conflict.category, resolved_relpath=resolved)
    return entry, blob_bytes
