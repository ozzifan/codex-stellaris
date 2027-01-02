"""Pure-Python upstream diff and source suggestion helpers for patch entries."""

from __future__ import annotations

import difflib
import re
import zipfile
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any, Literal

from stellaris_codex.index.resolver import read_layer_bytes, read_layer_lines
from stellaris_codex.index.vfs import DigestCache, VfsLayerInput
from stellaris_codex.patch.materializer import PatchEntry
from stellaris_codex.patch.source_tracking import (
    MAX_UPSTREAM_TEXT_BYTES,
    _norm_relpath,
    evaluate_source_hash,
    is_codex_patch_registry_id,
    normalize_upstream_text,
    sha256_bytes,
)

if TYPE_CHECKING:
    from stellaris_codex.index.resolver import WorldIndex

DEFAULT_DIFF_MAX_BYTES = 512_000

_WORKSHOP_ID_RE = re.compile(r"\[(\d+)\]\s*$")

SuggestionConfidence = Literal[
    "exact_match",
    "link_match",
    "name_match",
    "path_match",
    "ambiguous",
    "source_not_active",
    "source_object_missing",
    "vanilla",
    "none",
]

_CONFIDENCE_RANK: dict[str, int] = {
    "exact_match": 0,
    "link_match": 1,
    "name_match": 2,
    "path_match": 3,
    "ambiguous": 4,
    "vanilla": 5,
    "source_object_missing": 6,
    "source_not_active": 7,
    "none": 8,
}


@dataclass(frozen=True)
class UpstreamDiffResult:
    """Canonical response shape for comparing saved upstream text against the live source."""

    available: bool
    reason: str | None
    message: str
    is_binary: bool
    changed: bool
    source_registry_id: str
    source_relpath: str
    source_frozen_ref: str
    current_is_frozen: bool
    key: str
    tier: Literal["file", "object"]
    source_pinned_at: str
    source_pin_origin: str
    old_hash: str
    new_hash: str
    unified_diff: str
    diff_truncated: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SourceSuggestionCandidate:
    """Single candidate source layer for pinning an untracked patch entry."""

    registry_id: str
    mod_name: str
    confidence: SuggestionConfidence
    current_hash: str
    is_binary: bool
    is_frozen: bool
    frozen_ref: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class EntrySourceSuggestion:
    """Ranked source candidates for a single untracked or ``new_in_patch`` entry."""

    entry_id: str
    key: str
    tier: Literal["file", "object"]
    source_mod: str
    source_relpath: str
    best_confidence: SuggestionConfidence
    candidates: tuple[SourceSuggestionCandidate, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "key": self.key,
            "tier": self.tier,
            "source_mod": self.source_mod,
            "source_relpath": self.source_relpath,
            "best_confidence": self.best_confidence,
            "candidates": [c.to_dict() for c in self.candidates],
        }


@dataclass(frozen=True)
class PatchSourceSuggestions:
    """Grouped source suggestions for all untracked and ``new_in_patch`` entries in a patch."""

    untracked: tuple[EntrySourceSuggestion, ...]
    new_in_patch: tuple[EntrySourceSuggestion, ...]
    grouped_by_source: dict[str, tuple[str, ...]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "untracked": [s.to_dict() for s in self.untracked],
            "new_in_patch": [s.to_dict() for s in self.new_in_patch],
            "grouped_by_source": {k: list(v) for k, v in self.grouped_by_source.items()},
        }


def _clip_diff(text: str, max_bytes: int) -> tuple[str, bool]:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text, False
    truncated = encoded[:max_bytes].decode("utf-8", errors="ignore")
    last_nl = truncated.rfind("\n")
    if last_nl >= 0:
        truncated = truncated[:last_nl]
    return truncated, True


def _make_result(
    entry: PatchEntry,
    *,
    available: bool,
    reason: str | None,
    message: str,
    is_binary: bool = False,
    changed: bool = False,
    current_is_frozen: bool = False,
    new_hash: str = "",
    unified_diff: str = "",
    diff_truncated: bool = False,
) -> UpstreamDiffResult:
    return UpstreamDiffResult(
        available=available,
        reason=reason,
        message=message,
        is_binary=is_binary,
        changed=changed,
        source_registry_id=entry.source_registry_id,
        source_relpath=entry.source_relpath,
        source_frozen_ref=entry.source_frozen_ref,
        current_is_frozen=current_is_frozen,
        key=entry.key,
        tier=entry.tier,
        source_pinned_at=entry.source_pinned_at,
        source_pin_origin=entry.source_pin_origin,
        old_hash=entry.source_hash,
        new_hash=new_hash,
        unified_diff=unified_diff,
        diff_truncated=diff_truncated,
    )


def compute_upstream_diff(
    entry: PatchEntry,
    world_index: WorldIndex,
    *,
    old_text: str | None,
    fork_upstream_map: Mapping[str, str] | None = None,
    frozen_refs: Mapping[str, str] | None = None,
    diff_max_bytes: int = DEFAULT_DIFF_MAX_BYTES,
    digest_cache: DigestCache | None = None,
) -> UpstreamDiffResult:
    """Compare a saved upstream baseline against the active playset's live source layer."""
    frozen_map = frozen_refs or {}
    if entry.source_pin_origin == "new_in_patch":
        return _make_result(
            entry,
            available=False,
            reason="new_in_patch",
            message="This entry was marked as new in this patch (no upstream source).",
            current_is_frozen=False,
        )

    layer = next(
        (lyr for lyr in world_index.layers if lyr.registry_id == entry.source_registry_id),
        None,
    )
    fork_id = fork_upstream_map.get(entry.source_registry_id) if fork_upstream_map else None
    if layer is None and fork_id:
        layer = next(
            (lyr for lyr in world_index.layers if lyr.registry_id == fork_id),
            None,
        )
    if layer is None:
        return _make_result(
            entry,
            available=False,
            reason="source_not_in_playset",
            message=f"Source mod '{entry.source_registry_id}' is not in the active playset.",
            current_is_frozen=bool(frozen_map.get(entry.source_registry_id)),
        )

    current_is_frozen = bool(frozen_map.get(layer.registry_id))
    fe = layer.manifest.files.get(_norm_relpath(entry.source_relpath))
    if fe is None:
        return _make_result(
            entry,
            available=False,
            reason="source_object_missing",
            message=f"Source file '{entry.source_relpath}' is missing from '{layer.registry_id}'.",
            current_is_frozen=current_is_frozen,
        )

    hash_result = evaluate_source_hash(
        entry.tier,
        entry.key,
        entry.source_hash,
        layer,
        fe,
        digest_cache,
    )
    if entry.tier == "object" and not hash_result.found:
        return _make_result(
            entry,
            available=False,
            reason="source_object_missing",
            message=f"Object '{entry.key}' is missing from '{entry.source_relpath}'.",
            current_is_frozen=current_is_frozen,
        )
    if not hash_result.new_hash:
        return _make_result(
            entry,
            available=False,
            reason="digest_unavailable",
            message="Source digest unavailable.",
            current_is_frozen=current_is_frozen,
        )

    if entry.source_is_binary:
        msg = (
            "Binary file changed (no text diff available)."
            if hash_result.changed
            else "Binary file is unchanged."
        )
        return _make_result(
            entry,
            available=False,
            reason="binary",
            message=msg,
            is_binary=True,
            changed=hash_result.changed,
            current_is_frozen=current_is_frozen,
            new_hash=hash_result.new_hash,
        )

    if old_text is None:
        if entry.source_text_omitted:
            return _make_result(
                entry,
                available=False,
                reason="text_omitted",
                message="Upstream text baseline was omitted because it exceeded 2 MB.",
                changed=hash_result.changed,
                current_is_frozen=current_is_frozen,
                new_hash=hash_result.new_hash,
            )
        return _make_result(
            entry,
            available=False,
            reason="no_baseline",
            message="No saved upstream text baseline is available for this entry.",
            changed=hash_result.changed,
            current_is_frozen=current_is_frozen,
            new_hash=hash_result.new_hash,
        )

    norm_old = normalize_upstream_text(old_text)
    if len(norm_old.encode("utf-8")) > MAX_UPSTREAM_TEXT_BYTES:
        return _make_result(
            entry,
            available=False,
            reason="too_large",
            message="Saved upstream text exceeds the 2 MB diff limit.",
            changed=hash_result.changed,
            current_is_frozen=current_is_frozen,
            new_hash=hash_result.new_hash,
        )

    try:
        if entry.tier == "object":
            obj = next(
                (o for o in hash_result.objects if (o.normalized_hash or "") == entry.source_hash),
                hash_result.objects[0],
            )
            current_raw = read_layer_lines(layer, fe.relpath, obj.start_line, obj.end_line)
        else:
            current_raw = read_layer_bytes(layer, fe.relpath).decode("utf-8-sig", errors="replace")
    except (OSError, KeyError, zipfile.BadZipFile):
        return _make_result(
            entry,
            available=False,
            reason="digest_unavailable",
            message="Could not read current upstream source file.",
            changed=hash_result.changed,
            current_is_frozen=current_is_frozen,
            new_hash=hash_result.new_hash,
        )

    norm_new = normalize_upstream_text(current_raw)
    if len(norm_new.encode("utf-8")) > MAX_UPSTREAM_TEXT_BYTES:
        return _make_result(
            entry,
            available=False,
            reason="too_large",
            message="Current upstream text exceeds the 2 MB diff limit.",
            changed=hash_result.changed,
            current_is_frozen=current_is_frozen,
            new_hash=hash_result.new_hash,
        )

    if norm_old == norm_new:
        if hash_result.changed:
            return _make_result(
                entry,
                available=True,
                reason="whitespace_or_encoding_only",
                message="Only whitespace, line endings, or encoding changed.",
                changed=True,
                current_is_frozen=current_is_frozen,
                new_hash=hash_result.new_hash,
            )
        return _make_result(
            entry,
            available=True,
            reason=None,
            message="Upstream is unchanged.",
            changed=False,
            current_is_frozen=current_is_frozen,
            new_hash=hash_result.new_hash,
        )

    diff_lines = list(
        difflib.unified_diff(
            norm_old.splitlines(),
            norm_new.splitlines(),
            fromfile=f"old/{entry.source_relpath}",
            tofile=f"new/{entry.source_relpath}",
            lineterm="",
        )
    )
    unified, truncated = _clip_diff("\n".join(diff_lines), diff_max_bytes)
    if not hash_result.changed:
        return _make_result(
            entry,
            available=True,
            reason=None,
            message="Only comments changed." if norm_old != norm_new else "Upstream is unchanged.",
            is_binary=False,
            changed=False,
            current_is_frozen=current_is_frozen,
            new_hash=hash_result.new_hash,
            unified_diff=unified,
            diff_truncated=truncated,
        )

    return _make_result(
        entry,
        available=True,
        reason=None,
        message="",
        is_binary=False,
        changed=True,
        current_is_frozen=current_is_frozen,
        new_hash=hash_result.new_hash,
        unified_diff=unified,
        diff_truncated=truncated,
    )


def _extract_workshop_registry_id(source_mod: str) -> str | None:
    match = _WORKSHOP_ID_RE.search(source_mod or "")
    if not match:
        return None
    return f"mod/ugc_{match.group(1)}.mod"


def _inspect_candidate_in_layer(
    entry: PatchEntry,
    layer: VfsLayerInput,
    norm_rel: str,
    file_info_cache: dict[tuple[int, str], tuple[str, bool]],
) -> tuple[bool, str, bool]:
    """Return ``(exists, current_hash, is_binary)`` for ``entry`` in ``layer``."""
    fe = layer.manifest.files.get(norm_rel)
    if fe is None:
        return False, "", False

    if entry.tier == "object":
        obj = next((o for o in fe.objects if o.object_id == entry.key), None)
        if obj is None:
            return False, "", False
        return True, (obj.normalized_hash or ""), False

    cache_key = (layer.layer_index, norm_rel)
    cached = file_info_cache.get(cache_key)
    if cached is not None:
        return True, cached[0], cached[1]

    try:
        raw = read_layer_bytes(layer, fe.relpath)
    except (OSError, KeyError, zipfile.BadZipFile):
        file_info_cache[cache_key] = ("", False)
        return True, "", False

    is_binary = b"\x00" in raw
    if not is_binary:
        try:
            raw.decode("utf-8")
        except UnicodeDecodeError:
            is_binary = True
    digest = sha256_bytes(raw)
    file_info_cache[cache_key] = (digest, is_binary)
    return True, digest, is_binary


def _suggest_for_entry(
    entry: PatchEntry,
    *,
    active_layers_by_id: Mapping[str, VfsLayerInput],
    mod_layers: Sequence[VfsLayerInput],
    vanilla_layer: VfsLayerInput | None,
    frozen_map: Mapping[str, str],
    link_targets: set[str],
    file_info_cache: dict[tuple[int, str], tuple[str, bool]],
) -> EntrySourceSuggestion:
    norm_rel = _norm_relpath(entry.source_relpath)
    candidates: list[SourceSuggestionCandidate] = []

    def _cand(
        layer: VfsLayerInput,
        confidence: SuggestionConfidence,
        current_hash: str,
        is_binary: bool,
    ) -> SourceSuggestionCandidate:
        fref = frozen_map.get(layer.registry_id, "")
        return SourceSuggestionCandidate(
            registry_id=layer.registry_id,
            mod_name=layer.mod_name,
            confidence=confidence,
            current_hash=current_hash,
            is_binary=is_binary,
            is_frozen=bool(fref),
            frozen_ref=fref,
        )

    # Hint 1: Embedded Workshop ID in source_mod
    ugc_id = _extract_workshop_registry_id(entry.source_mod)
    if ugc_id is not None:
        target_layer = active_layers_by_id.get(ugc_id)
        if target_layer is None:
            cand = SourceSuggestionCandidate(
                registry_id=ugc_id,
                mod_name=entry.source_mod,
                confidence="source_not_active",
                current_hash="",
                is_binary=False,
                is_frozen=False,
                frozen_ref="",
            )
            return EntrySourceSuggestion(
                entry_id=entry.entry_id,
                key=entry.key,
                tier=entry.tier,
                source_mod=entry.source_mod,
                source_relpath=entry.source_relpath,
                best_confidence="source_not_active",
                candidates=(cand,),
            )

        exists, cur_hash, is_bin = _inspect_candidate_in_layer(
            entry, target_layer, norm_rel, file_info_cache
        )
        if not exists:
            cand = _cand(target_layer, "source_object_missing", "", False)
            return EntrySourceSuggestion(
                entry_id=entry.entry_id,
                key=entry.key,
                tier=entry.tier,
                source_mod=entry.source_mod,
                source_relpath=entry.source_relpath,
                best_confidence="source_object_missing",
                candidates=(cand,),
            )
        candidates.append(_cand(target_layer, "exact_match", cur_hash, is_bin))

    # Hints 2, 3, 4: Non-patch mod layers matching path/object
    seen_ids = {c.registry_id for c in candidates}
    if norm_rel:
        link_matches: list[SourceSuggestionCandidate] = []
        name_matches: list[SourceSuggestionCandidate] = []
        path_matches: list[SourceSuggestionCandidate] = []
        source_mod_cf = entry.source_mod.casefold() if entry.source_mod else ""

        for layer in mod_layers:
            if layer.registry_id in seen_ids:
                continue
            exists, cur_hash, is_bin = _inspect_candidate_in_layer(
                entry, layer, norm_rel, file_info_cache
            )
            if not exists:
                continue
            if layer.registry_id in link_targets:
                link_matches.append(_cand(layer, "link_match", cur_hash, is_bin))
            elif source_mod_cf and layer.mod_name.casefold() == source_mod_cf:
                name_matches.append(_cand(layer, "name_match", cur_hash, is_bin))
            else:
                path_matches.append(_cand(layer, "path_match", cur_hash, is_bin))

        has_tiebreaker = bool(candidates or link_matches or name_matches)
        unmatched_named_mod = bool(source_mod_cf) and not has_tiebreaker
        if (not has_tiebreaker and len(path_matches) > 1) or unmatched_named_mod:
            path_matches = [
                SourceSuggestionCandidate(
                    registry_id=c.registry_id,
                    mod_name=c.mod_name,
                    confidence="ambiguous",
                    current_hash=c.current_hash,
                    is_binary=c.is_binary,
                    is_frozen=c.is_frozen,
                    frozen_ref=c.frozen_ref,
                )
                for c in path_matches
            ]

        candidates.extend(link_matches)
        candidates.extend(name_matches)
        candidates.extend(path_matches)

    # Hint 5: Vanilla fallback when no mod layer matched
    if not candidates and vanilla_layer is not None and norm_rel:
        exists, cur_hash, is_bin = _inspect_candidate_in_layer(
            entry, vanilla_layer, norm_rel, file_info_cache
        )
        if exists:
            vanilla_conf: SuggestionConfidence = "ambiguous" if source_mod_cf else "vanilla"
            candidates.append(_cand(vanilla_layer, vanilla_conf, cur_hash, is_bin))

    candidates.sort(key=lambda c: _CONFIDENCE_RANK.get(c.confidence, 99))
    best_confidence: SuggestionConfidence = candidates[0].confidence if candidates else "none"
    return EntrySourceSuggestion(
        entry_id=entry.entry_id,
        key=entry.key,
        tier=entry.tier,
        source_mod=entry.source_mod,
        source_relpath=entry.source_relpath,
        best_confidence=best_confidence,
        candidates=tuple(candidates),
    )


def suggest_patch_sources(
    entries: Sequence[PatchEntry],
    world_index: WorldIndex,
    *,
    frozen_refs: Mapping[str, str] | None = None,
    patch_link_targets: Collection[str] = (),
    digest_cache: DigestCache | None = None,
) -> PatchSourceSuggestions:
    """Suggest source layers for untracked entries and return ``new_in_patch`` entries separately."""
    _ = digest_cache  # Reserved for caller symmetry; local cache avoids redundant reads.
    frozen_map = frozen_refs or {}
    link_targets = set(patch_link_targets)
    active_layers_by_id = {layer.registry_id: layer for layer in world_index.layers}
    mod_layers = [
        layer
        for layer in world_index.layers
        if layer.layer_index > 0 and not is_codex_patch_registry_id(layer.registry_id)
    ]
    vanilla_layer = next((layer for layer in world_index.layers if layer.layer_index == 0), None)
    file_info_cache: dict[tuple[int, str], tuple[str, bool]] = {}

    untracked: list[EntrySourceSuggestion] = []
    new_in_patch: list[EntrySourceSuggestion] = []
    grouped: dict[str, list[str]] = {}

    for entry in entries:
        is_new_in_patch = entry.source_pin_origin == "new_in_patch"
        is_untracked = (not entry.source_registry_id or not entry.source_hash) and not is_new_in_patch
        if not is_new_in_patch and not is_untracked:
            continue

        suggestion = _suggest_for_entry(
            entry,
            active_layers_by_id=active_layers_by_id,
            mod_layers=mod_layers,
            vanilla_layer=vanilla_layer,
            frozen_map=frozen_map,
            link_targets=link_targets,
            file_info_cache=file_info_cache,
        )
        if is_new_in_patch:
            new_in_patch.append(suggestion)
        else:
            untracked.append(suggestion)
            if suggestion.candidates and suggestion.best_confidence != "none":
                grouped.setdefault(suggestion.candidates[0].registry_id, []).append(entry.entry_id)

    return PatchSourceSuggestions(
        untracked=tuple(untracked),
        new_in_patch=tuple(new_in_patch),
        grouped_by_source={k: tuple(v) for k, v in grouped.items()},
    )
