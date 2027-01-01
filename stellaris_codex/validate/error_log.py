"""Pure-Python error.log parsing, attribution, diffing, staleness warnings, and baseline store."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from stellaris_codex.index.resolver import WorldIndex
from stellaris_codex.index.rules import lookup_folder_rule
from stellaris_codex.model.types import ModDescriptor, Playset
from stellaris_codex.playsets.paradox_sync import has_unapplied_changes
from stellaris_codex.playsets.store import validate_slug
from stellaris_codex.utils import atomic_write_json

logger = logging.getLogger(__name__)

ERROR_BASELINE_SCHEMA_VERSION = 1
ERROR_BASELINES_DIRNAME = ".error_baselines"
MAX_MESSAGE_CHARS = 500
MAX_SIGNATURES_PER_SIDE = 30_000
MAX_LINE_BUCKETS_PER_GROUP = 500

NoiseKind = Literal["duplicate_object", "descriptor", "empire_designs"]
OverrideReason = Literal["tier1_file", "tier2_object"]
CompareMode = Literal["last_run", "pinned", "all"]

_SINGLE_WINNER_RULES = frozenset(
    {"LIOS", "FIOS", "FIOS_TRUNCATE", "UNKNOWN_DEFAULT", "LOCA_REPLACE", "LOCA_ORDINARY"}
)
_READ_ONLY_MSG = "ErrorBaselineStore is in read-only mode."

_LOG_HEADER_RE = re.compile(r"^\[[^\]\r\n]+\](?:\[[^\]\r\n]+\])*:")
_WALL_CLOCK_RE = re.compile(r"^\[\d{2}:\d{2}:\d{2}\]")
_MISSING_MOD_RE = re.compile(r"Could not find files for mod:\s*([^\r\n]+)", re.IGNORECASE)
_LINE_NUM_RE = re.compile(r"\bline:?\s*(\d+)\b", re.IGNORECASE)
_BARE_LINE_SUFFIX_RE = re.compile(r":(\d+)\b")
_CPP_TAG_LINE_RE = re.compile(r"(\.(?:cpp|hpp|c|h)):\d+\]", re.IGNORECASE)
_PATH_LINE_SUFFIX_RE = re.compile(
    r"(\.(?:txt|yml|gui|gfx|asset|dds|png|tga|mesh|anim|shader|csv|wav|ogg|fnt)):\d+\b",
    re.IGNORECASE,
)
_DIGITS_RE = re.compile(r"\b\d+\b")
_HSPACE_RE = re.compile(r"[ \t]+")
_GAME_VERSION_LOG_RE = re.compile(
    r"Game Version:(?:.*\s)?(v?\d+\.\d+(?:\.\d+)?)", re.IGNORECASE
)
_MOD_FILE_RE = re.compile(r"(?:^|/)mod/[^/]+\.mod$", re.IGNORECASE)
_FILE_MARKER_RE = re.compile(r"\bfile:\s*", re.IGNORECASE)
_QUOTED_PATH_RE = re.compile(r'"([^"]+)"')
_UNQUOTED_PATH_RE = re.compile(r'([^"\s,;]+)')
_DRIVE_SPACED_PATH_RE: re.Pattern[str] | None = None


def _get_drive_spaced_path_re() -> re.Pattern[str]:
    global _DRIVE_SPACED_PATH_RE
    if _DRIVE_SPACED_PATH_RE is None:
        from stellaris_codex.validate.baseline import _BARE_EXTS

        _DRIVE_SPACED_PATH_RE = re.compile(
            rf'([a-zA-Z]:[\\/][^"\r\n]*?\.(?:{_BARE_EXTS}))(?=\s|$|[,:;])',
            re.IGNORECASE,
        )
    return _DRIVE_SPACED_PATH_RE


class ErrorBaselineSchemaError(RuntimeError):
    """Raised when attempting to overwrite a baseline sidecar written by a newer schema."""


@dataclass(frozen=True)
class RawLogGroup:
    raw_norm_path: str | None
    normalized_template: str
    sample_message: str
    occurrences: int
    line_counts: tuple[tuple[int | None, int], ...]


@dataclass(frozen=True)
class DiskRootEntry:
    prefix: str
    registry_id: str


@dataclass(frozen=True)
class AggregatedLogEntry:
    signature_hash: str
    loose_signature_hash: str
    relpath: str | None
    first_line: int | None
    message: str
    occurrences: int
    line_counts: tuple[tuple[int | None, int], ...] = ()
    explicit_source_registry_id: str | None = None


@dataclass(frozen=True)
class ErrorLogWarning:
    code: str
    message: str


@dataclass(frozen=True)
class ErrorBaselineEntry:
    signature_hash: str
    loose_signature_hash: str
    relpath: str | None
    message: str
    occurrences: int


@dataclass(frozen=True)
class ErrorBaselineSlot:
    captured_at: str
    log_mtime_ns: int
    log_size: int
    log_mtime_sec: float | None
    game_version: str | None
    enabled_mod_ids: list[str]
    total_occurrences: int
    unique_signatures: int
    truncated_signatures: int
    entries: list[ErrorBaselineEntry]


@dataclass
class ErrorBaselineRecord:
    playset_slug: str
    last_run: ErrorBaselineSlot | None = None
    pinned: ErrorBaselineSlot | None = None
    warnings: list[str] = field(default_factory=list)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def truncate_message(text: str, limit: int = MAX_MESSAGE_CHARS) -> str:
    """Truncate text exceeding `limit` characters with an ellipsis."""
    if len(text) <= limit:
        return text
    if limit <= 1:
        return text[:limit]
    return text[: limit - 1] + "…"


def group_log_entries(text: str) -> list[str]:
    """Group multi-line Stellaris log entries starting on `_LOG_HEADER_RE` lines."""
    entries: list[str] = []
    current_lines: list[str] = []

    for line in text.splitlines():
        if not line.strip():
            continue
        if _LOG_HEADER_RE.match(line):
            if current_lines:
                entries.append("\n".join(current_lines))
            current_lines = [line]
        elif current_lines:
            current_lines.append(line)
        else:
            entries.append(line)

    if current_lines:
        entries.append("\n".join(current_lines))

    return entries


def extract_raw_path_and_line(text: str) -> tuple[str | None, int | None]:
    """Extract normalized path (preserving leading `/`) and optional line number."""
    from stellaris_codex.validate.baseline import _ERROR_LOG_BARE_PATH_RE

    drive_spaced_re = _get_drive_spaced_path_re()
    raw = ""
    end_pos = 0
    used_bare = False

    for marker in _FILE_MARKER_RE.finditer(text):
        pos = marker.end()
        quoted = _QUOTED_PATH_RE.match(text, pos)
        if quoted:
            candidate = quoted.group(1).strip()
            if candidate and "file:" not in candidate.lower():
                raw = candidate
                end_pos = quoted.end()
                break
        drive = drive_spaced_re.match(text, pos)
        if drive:
            candidate = drive.group(1).strip()
            if candidate and any(ch.isspace() for ch in candidate):
                raw = candidate
                end_pos = drive.end()
                break
        unquoted = _UNQUOTED_PATH_RE.match(text, pos)
        if unquoted:
            candidate = unquoted.group(1).strip()
            if candidate:
                raw = candidate
                end_pos = unquoted.end()
                break

    if not raw:
        bare = _ERROR_LOG_BARE_PATH_RE.search(text)
        if not bare:
            return None, None
        raw = bare.group(1)
        end_pos = bare.end()
        used_bare = True

    norm = raw.strip().replace("\\", "/").lower()
    if not norm:
        return None, None

    tail = text[end_pos:]
    line_num: int | None = None
    line_match = _LINE_NUM_RE.search(tail)
    if line_match:
        line_num = int(line_match.group(1))
    elif used_bare:
        suffix_match = _BARE_LINE_SUFFIX_RE.match(tail)
        if suffix_match:
            line_num = int(suffix_match.group(1))

    return norm, line_num


def classify_noise_kind(joined: str, norm_path: str | None) -> NoiseKind | None:
    """Classify benign/noise error.log entries to exclude from active attribution."""
    from stellaris_codex.validate.baseline import _is_benign_error_log_line

    if _is_benign_error_log_line(joined):
        return "duplicate_object"

    lowered = joined.lower()
    if "could not find files for mod" in lowered:
        return "descriptor"

    if norm_path:
        if (
            norm_path == "descriptor.mod"
            or norm_path.endswith("/descriptor.mod")
            or _MOD_FILE_RE.search(norm_path)
        ):
            return "descriptor"
        if "user_empire_designs" in norm_path:
            return "empire_designs"

    return None


def _strip_wall_clock(message: str) -> str:
    return _WALL_CLOCK_RE.sub("", message, count=1)


def normalize_message_for_signature(message: str) -> str:
    """Produce a line-shift-proof, bounded template string for signature hashing."""
    bounded = truncate_message(message, MAX_MESSAGE_CHARS)
    stripped = _strip_wall_clock(bounded)
    normalized = _CPP_TAG_LINE_RE.sub(r"\1:#]", stripped)
    normalized = _LINE_NUM_RE.sub("line:#", normalized)
    normalized = _PATH_LINE_SUFFIX_RE.sub(r"\1:#", normalized)
    lines = [_HSPACE_RE.sub(" ", line).strip() for line in normalized.splitlines()]
    return "\n".join(line for line in lines if line)


def compute_signature_hashes(
    relpath: str | None, normalized_template: str
) -> tuple[str, str]:
    """Compute 16-char exact and loose SHA-256 signature digests."""
    prefix = f"{relpath or ''}||"
    exact = hashlib.sha256(f"{prefix}{normalized_template}".encode("utf-8")).hexdigest()[:16]
    loose_template = _DIGITS_RE.sub("#", normalized_template)
    loose = hashlib.sha256(f"{prefix}{loose_template}".encode("utf-8")).hexdigest()[:16]
    return exact, loose


def _merge_line_counts(
    dest: dict[int | None, int], line_num: int | None, count: int
) -> None:
    if line_num in dest:
        dest[line_num] += count
    elif len(dest) < MAX_LINE_BUCKETS_PER_GROUP:
        dest[line_num] = count
    else:
        dest[None] = dest.get(None, 0) + count


def _sorted_line_counts(counts: Mapping[int | None, int]) -> tuple[tuple[int | None, int], ...]:
    return tuple(sorted(counts.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)))


def parse_raw_log_groups(
    text: str,
) -> tuple[tuple[RawLogGroup, ...], dict[str, int], tuple[str, ...], int]:
    """Parse error.log text into bounded, deduplicated `RawLogGroup`s."""
    entries = group_log_entries(text)
    noise_counts: dict[str, int] = {}
    missing_mods: list[str] = []
    seen_missing: set[str] = set()

    # key: (raw_norm_path, normalized_template) -> [sample_message, occurrences, line_counts_dict]
    groups: dict[tuple[str | None, str], list[Any]] = {}

    for entry in entries:
        joined = " ".join(entry.splitlines())
        for mod_match in _MISSING_MOD_RE.finditer(joined):
            raw_mod = mod_match.group(1).strip().strip('"').strip("'")
            if raw_mod and raw_mod not in seen_missing:
                seen_missing.add(raw_mod)
                missing_mods.append(raw_mod)

        norm_path, line_num = extract_raw_path_and_line(joined)
        noise = classify_noise_kind(joined, norm_path)
        if noise is not None:
            noise_counts[noise] = noise_counts.get(noise, 0) + 1
            continue

        sample_msg = truncate_message(_strip_wall_clock(entry), MAX_MESSAGE_CHARS)
        template = normalize_message_for_signature(sample_msg)
        key = (norm_path, template)
        bucket = groups.get(key)
        if bucket is None:
            line_dict: dict[int | None, int] = {}
            _merge_line_counts(line_dict, line_num, 1)
            groups[key] = [sample_msg, 1, line_dict]
        else:
            bucket[1] += 1
            _merge_line_counts(bucket[2], line_num, 1)

    ordered = sorted(
        groups.items(),
        key=lambda kv: (-int(kv[1][1]), kv[0][0] or "", kv[0][1]),
    )
    truncated_groups = max(0, len(ordered) - MAX_SIGNATURES_PER_SIDE)
    if truncated_groups > 0:
        ordered = ordered[:MAX_SIGNATURES_PER_SIDE]

    raw_groups = tuple(
        RawLogGroup(
            raw_norm_path=key[0],
            normalized_template=key[1],
            sample_message=val[0],
            occurrences=val[1],
            line_counts=_sorted_line_counts(val[2]),
        )
        for key, val in ordered
    )
    return raw_groups, noise_counts, tuple(missing_mods), truncated_groups


def build_disk_roots(
    descriptors: Mapping[str, ModDescriptor],
    game_dir: Path | None,
    user_dir: Path | None,
) -> tuple[DiskRootEntry, ...]:
    """Build normalized disk-root prefixes sorted longest-first."""
    roots: list[DiskRootEntry] = []
    seen: set[tuple[str, str]] = set()

    def _add(path: Path | None, registry_id: str) -> None:
        if path is None:
            return
        prefix = path.as_posix().replace("\\", "/").rstrip("/").lower() + "/"
        if prefix == "/":
            return
        pair = (prefix, registry_id)
        if pair not in seen:
            seen.add(pair)
            roots.append(DiskRootEntry(prefix=prefix, registry_id=registry_id))

    for desc in descriptors.values():
        if desc.path is not None:
            _add(desc.path, desc.registry_id)
    _add(game_dir, "vanilla")
    _add(user_dir, "__user_dir__")

    roots.sort(key=lambda r: (-len(r.prefix), r.prefix))
    return tuple(roots)


def _compile_prefix_regex(prefix: str) -> re.Pattern[str]:
    stripped = prefix.rstrip("/")
    parts = stripped.split("/")
    sep = r"[\\/]+"
    # Preserve leading slashes (POSIX / UNC) accurately while allowing mixed separators.
    leading = r"[\\/]+" if stripped.startswith("/") else ""
    body_parts = [re.escape(p) for p in parts if p]
    pattern = leading + sep.join(body_parts) + sep + r"([^\s\"'<>|,;:]*)"
    return re.compile(pattern, re.IGNORECASE)


def aggregate_with_disk_roots(
    raw_groups: Sequence[RawLogGroup],
    disk_roots: Sequence[DiskRootEntry],
) -> tuple[list[AggregatedLogEntry], dict[str, int]]:
    """Strip disk roots from raw groups, re-normalize templates, and merge collisions."""
    prefix_regexes: list[tuple[DiskRootEntry, re.Pattern[str]]] = [
        (root, _compile_prefix_regex(root.prefix)) for root in disk_roots
    ]

    # key: (signature_hash, explicit_source_registry_id) -> mutable aggregator
    # Two distinct non-None explicit sources stay separate so neither is discarded;
    # a relative path (explicit_source=None) collapses into an existing explicit bucket
    # for the same signature_hash (or stays under (sig_hash, None) until one arrives).
    merged: dict[tuple[str, str | None], dict[str, Any]] = {}
    first_explicit_key: dict[str, tuple[str, str | None]] = {}

    for group in raw_groups:
        relpath: str | None = group.raw_norm_path
        explicit_source: str | None = None
        shortened_msg = group.sample_message

        if group.raw_norm_path is not None:
            for root, rx in prefix_regexes:
                if group.raw_norm_path.startswith(root.prefix):
                    rel_part = group.raw_norm_path[len(root.prefix) :].lstrip("/")
                    relpath = rel_part or None
                    explicit_source = root.registry_id
                    shortened_msg = rx.sub(
                        lambda m: m.group(1).replace("\\", "/"), shortened_msg
                    )
                    break
            else:
                relpath = group.raw_norm_path.lstrip("/") or None

        shortened_msg = truncate_message(shortened_msg, MAX_MESSAGE_CHARS)
        new_template = normalize_message_for_signature(shortened_msg)
        sig_hash, loose_hash = compute_signature_hashes(relpath, new_template)

        if explicit_source is not None:
            target_key = (sig_hash, explicit_source)
            if target_key not in merged:
                none_key = (sig_hash, None)
                if none_key in merged:
                    migrated = merged.pop(none_key)
                    migrated["explicit_source_registry_id"] = explicit_source
                    merged[target_key] = migrated
                first_explicit_key.setdefault(sig_hash, target_key)
        else:
            target_key = first_explicit_key.get(sig_hash, (sig_hash, None))

        bucket = merged.get(target_key)
        if bucket is None:
            line_dict: dict[int | None, int] = {}
            for line_num, cnt in group.line_counts:
                _merge_line_counts(line_dict, line_num, cnt)
            merged[target_key] = {
                "signature_hash": sig_hash,
                "loose_signature_hash": loose_hash,
                "relpath": relpath,
                "message": shortened_msg,
                "occurrences": group.occurrences,
                "line_counts": line_dict,
                "explicit_source_registry_id": explicit_source,
            }
        else:
            bucket["occurrences"] += group.occurrences
            for line_num, cnt in group.line_counts:
                _merge_line_counts(bucket["line_counts"], line_num, cnt)
            if bucket["explicit_source_registry_id"] is None and explicit_source is not None:
                bucket["explicit_source_registry_id"] = explicit_source

    entries: list[AggregatedLogEntry] = []
    for bucket in merged.values():
        line_tuple = _sorted_line_counts(bucket["line_counts"])
        first_line = next((ln for ln, _cnt in line_tuple if ln is not None), None)
        entries.append(
            AggregatedLogEntry(
                signature_hash=bucket["signature_hash"],
                loose_signature_hash=bucket["loose_signature_hash"],
                relpath=bucket["relpath"],
                first_line=first_line,
                message=bucket["message"],
                occurrences=bucket["occurrences"],
                line_counts=line_tuple,
                explicit_source_registry_id=bucket["explicit_source_registry_id"],
            )
        )

    return entries, {}


def read_session_game_version(user_dir: Path | None, fallback: str | None = None) -> str | None:
    """Extract the session game version from the first 4 KB of `<user_dir>/logs/game.log`."""
    if user_dir is None:
        return fallback
    game_log = Path(user_dir) / "logs" / "game.log"
    if not game_log.is_file():
        return fallback
    try:
        with game_log.open("r", encoding="utf-8", errors="replace") as fh:
            head = fh.read(4096)
    except OSError:
        return fallback
    match = _GAME_VERSION_LOG_RE.search(head)
    if match:
        return match.group(1)
    return fallback


def _resolve_mod_name(
    registry_id: str,
    layer_by_reg: Mapping[str, Any],
    descriptors: Mapping[str, ModDescriptor],
) -> str:
    if registry_id == "vanilla":
        return "Vanilla"
    if registry_id == "replace_path":
        return "Unknown (replace_path)"
    layer = layer_by_reg.get(registry_id)
    if layer is not None:
        return str(layer.mod_name)
    desc = descriptors.get(registry_id)
    if desc is not None:
        return desc.name
    return registry_id


def classify_error_log_entries(
    entries: Sequence[AggregatedLogEntry],
    world_index: WorldIndex,
    descriptors: Mapping[str, ModDescriptor],
    compat_version: str | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Classify entries per occurrence into active_mod, knock_on, and overridden buckets."""
    layer_by_idx: dict[int, Any] = {layer.layer_index: layer for layer in world_index.layers}
    layer_by_reg: dict[str, Any] = {
        layer.registry_id: layer for layer in world_index.layers if layer.layer_index > 0
    }

    loca_winners: dict[str, tuple[int, str]] = {}
    replace_path_owners: dict[str, str] = {}
    for c in world_index.conflicts:
        if c.tier == "object" and c.category.startswith("localisation"):
            winner_rel = ""
            for prov in c.timeline:
                if prov.status == "winner":
                    winner_rel = prov.relpath.lower()
                    break
            loca_winners[c.key] = (c.winner_layer, winner_rel)
        elif c.tier == "file" and c.rule == "REPLACE_PATH":
            owner = "replace_path"
            win_layer = layer_by_idx.get(c.winner_layer)
            if win_layer is not None:
                owner = str(win_layer.registry_id)
            else:
                for prov in c.timeline:
                    if prov.status == "winner" and prov.registry_id:
                        owner = prov.registry_id
                        break
            replace_path_owners[c.key.lower()] = owner

    rule_memo: dict[str, tuple[str, Any]] = {}

    def _get_rule(relpath: str) -> tuple[str, Any]:
        cached = rule_memo.get(relpath)
        if cached is None:
            cached = lookup_folder_rule(relpath, compat_version=compat_version)
            rule_memo[relpath] = cached
        return cached

    # Aggregators keyed by (signature_hash, bucket, override_reason, overridden_by_reg, overridden_obj_id)
    active_agg: dict[tuple[Any, ...], dict[str, Any]] = {}
    knock_on_agg: dict[tuple[Any, ...], dict[str, Any]] = {}
    overridden_agg: dict[tuple[Any, ...], dict[str, Any]] = {}

    def _add_active(
        entry: AggregatedLogEntry,
        registry_id: str,
        mod_name: str,
        load_order: int,
        occ_line: int | None,
        occ_count: int,
    ) -> None:
        key = (entry.signature_hash, "active_mod", registry_id, None, None)
        rec = active_agg.get(key)
        if rec is None:
            active_agg[key] = {
                "signature_hash": entry.signature_hash,
                "loose_signature_hash": entry.loose_signature_hash,
                "relpath": entry.relpath,
                "first_line": occ_line,
                "message": entry.message,
                "occurrences": occ_count,
                "registry_id": registry_id,
                "mod_name": mod_name,
                "load_order": load_order,
            }
        else:
            rec["occurrences"] += occ_count
            if occ_line is not None and (rec["first_line"] is None or occ_line < rec["first_line"]):
                rec["first_line"] = occ_line

    def _add_knock_on(
        entry: AggregatedLogEntry,
        is_vanilla_file: bool,
        occ_line: int | None,
        occ_count: int,
    ) -> None:
        key = (entry.signature_hash, "knock_on", is_vanilla_file, None, None)
        rec = knock_on_agg.get(key)
        if rec is None:
            knock_on_agg[key] = {
                "signature_hash": entry.signature_hash,
                "loose_signature_hash": entry.loose_signature_hash,
                "relpath": entry.relpath,
                "first_line": occ_line,
                "message": entry.message,
                "occurrences": occ_count,
                "is_vanilla_file": is_vanilla_file,
            }
        else:
            rec["occurrences"] += occ_count
            if occ_line is not None and (rec["first_line"] is None or occ_line < rec["first_line"]):
                rec["first_line"] = occ_line

    def _add_overridden(
        entry: AggregatedLogEntry,
        source_reg: str,
        overridden_by_reg: str,
        overridden_obj_id: str | None,
        override_reason: OverrideReason,
        occ_line: int | None,
        occ_count: int,
    ) -> None:
        key = (
            entry.signature_hash,
            "overridden",
            override_reason,
            overridden_by_reg,
            overridden_obj_id,
        )
        rec = overridden_agg.get(key)
        if rec is None:
            overridden_agg[key] = {
                "signature_hash": entry.signature_hash,
                "loose_signature_hash": entry.loose_signature_hash,
                "relpath": entry.relpath,
                "first_line": occ_line,
                "message": entry.message,
                "occurrences": occ_count,
                "source_registry_id": source_reg,
                "source_mod_name": _resolve_mod_name(source_reg, layer_by_reg, descriptors),
                "overridden_by_registry_id": overridden_by_reg,
                "overridden_by_mod_name": _resolve_mod_name(
                    overridden_by_reg, layer_by_reg, descriptors
                ),
                "overridden_object_id": overridden_obj_id,
                "override_reason": override_reason,
            }
        else:
            rec["occurrences"] += occ_count
            if occ_line is not None and (rec["first_line"] is None or occ_line < rec["first_line"]):
                rec["first_line"] = occ_line

    for entry in entries:
        relpath = entry.relpath
        explicit_src = entry.explicit_source_registry_id
        line_items = entry.line_counts if entry.line_counts else ((entry.first_line, entry.occurrences),)

        if relpath is None:
            _add_knock_on(entry, False, entry.first_line, entry.occurrences)
            continue

        active_hit = world_index.active_files.get(relpath)

        # Tier-1 shadowed explicit source file check
        if explicit_src is not None and explicit_src != "__user_dir__":
            src_layer = layer_by_reg.get(explicit_src)
            if src_layer is not None:
                if active_hit is not None and active_hit[0] != src_layer.layer_index:
                    win_idx = active_hit[0]
                    win_reg = (
                        "vanilla"
                        if win_idx == 0
                        else str(layer_by_idx[win_idx].registry_id)
                        if win_idx in layer_by_idx
                        else f"layer:{win_idx}"
                    )
                    _add_overridden(
                        entry,
                        src_layer.registry_id,
                        win_reg,
                        None,
                        "tier1_file",
                        entry.first_line,
                        entry.occurrences,
                    )
                    continue
                if active_hit is None:
                    win_reg = replace_path_owners.get(relpath, "replace_path")
                    _add_overridden(
                        entry,
                        src_layer.registry_id,
                        win_reg,
                        None,
                        "tier1_file",
                        entry.first_line,
                        entry.occurrences,
                    )
                    continue

        # Active VFS lookup
        if active_hit is None:
            _add_knock_on(entry, explicit_src == "vanilla", entry.first_line, entry.occurrences)
            continue

        layer_idx, fe = active_hit
        if layer_idx == 0:
            _add_knock_on(entry, True, entry.first_line, entry.occurrences)
            continue

        layer = layer_by_idx.get(layer_idx)
        if layer is None:
            _add_knock_on(entry, False, entry.first_line, entry.occurrences)
            continue

        # Tier-2 per-occurrence check
        category, rule_spec = _get_rule(relpath)
        can_check_tier2 = bool(fe.objects) and rule_spec.rule in _SINGLE_WINNER_RULES
        if not can_check_tier2:
            _add_active(
                entry,
                layer.registry_id,
                layer.mod_name,
                layer.layer_index,
                entry.first_line,
                entry.occurrences,
            )
            continue

        sorted_objs = sorted(fe.objects, key=lambda o: (o.start_line, o.end_line))
        numeric_lines = sorted(
            ((ln, cnt) for ln, cnt in line_items if ln is not None),
            key=lambda kv: kv[0],
        )
        none_count = sum(cnt for ln, cnt in line_items if ln is None)

        if none_count > 0:
            _add_active(
                entry,
                layer.registry_id,
                layer.mod_name,
                layer.layer_index,
                None,
                none_count,
            )

        is_loca = rule_spec.rule in ("LOCA_REPLACE", "LOCA_ORDINARY")
        obj_idx = 0
        n_objs = len(sorted_objs)
        for occ_line, occ_count in numeric_lines:
            while obj_idx < n_objs and sorted_objs[obj_idx].end_line < occ_line:
                obj_idx += 1
            matched_obj = None
            scan = obj_idx
            while scan < n_objs and sorted_objs[scan].start_line <= occ_line:
                if sorted_objs[scan].start_line <= occ_line <= sorted_objs[scan].end_line:
                    matched_obj = sorted_objs[scan]
                    break
                scan += 1

            overridden_winner: tuple[int, str, str] | None = None
            if matched_obj is not None:
                if is_loca:
                    loca_win = loca_winners.get(matched_obj.object_id)
                    if loca_win is not None:
                        win_layer_idx, win_rel_lower = loca_win
                        if win_layer_idx != layer_idx or win_rel_lower != relpath:
                            overridden_winner = (win_layer_idx, win_rel_lower, matched_obj.object_id)
                else:
                    win_obj = world_index.winning_objects.get((category, matched_obj.object_id))
                    if win_obj is not None:
                        win_rel_lower = win_obj.relpath.lower()
                        if win_obj.winner_layer != layer_idx or win_rel_lower != relpath:
                            overridden_winner = (
                                win_obj.winner_layer,
                                win_rel_lower,
                                matched_obj.object_id,
                            )

            if overridden_winner is not None:
                win_layer_idx, _win_rel, obj_id = overridden_winner
                win_reg = (
                    "vanilla"
                    if win_layer_idx == 0
                    else str(layer_by_idx[win_layer_idx].registry_id)
                    if win_layer_idx in layer_by_idx
                    else f"layer:{win_layer_idx}"
                )
                _add_overridden(
                    entry,
                    layer.registry_id,
                    win_reg,
                    obj_id,
                    "tier2_object",
                    occ_line,
                    occ_count,
                )
            else:
                _add_active(
                    entry,
                    layer.registry_id,
                    layer.mod_name,
                    layer.layer_index,
                    occ_line,
                    occ_count,
                )

    return list(active_agg.values()), list(knock_on_agg.values()), list(overridden_agg.values())


def _patch_deployed_file_newer(patch_dir: Path, error_log_mtime: float) -> bool:
    if not patch_dir.is_dir():
        return False
    try:
        for root, _dirs, files in os.walk(patch_dir):
            for fname in files:
                try:
                    if (Path(root) / fname).stat().st_mtime > error_log_mtime + 0.001:
                        return True
                except OSError:
                    continue
    except OSError:
        return False
    return False


def compute_staleness_warnings(
    user_dir: Path | None,
    error_log_mtime: float | None,
    playset: Playset | None,
    descriptors: Mapping[str, ModDescriptor],
    patches: Sequence[Mapping[str, Any]] | None,
    missing_mod_paths: Sequence[str],
) -> list[ErrorLogWarning]:
    """Compute stale-log and unloaded-mod warnings for the current error.log."""
    warnings: list[ErrorLogWarning] = []
    if error_log_mtime is None or user_dir is None:
        return warnings

    dlc_load_path = Path(user_dir) / "dlc_load.json"
    dlc_mtime: float | None = None
    if dlc_load_path.is_file():
        try:
            dlc_mtime = dlc_load_path.stat().st_mtime
        except OSError:
            dlc_mtime = None

    if dlc_mtime is not None and dlc_mtime > error_log_mtime + 0.001:
        warnings.append(
            ErrorLogWarning(
                code="dlc_load_newer",
                message=(
                    "Load order was applied to Paradox after this error.log was written. "
                    "Launch Stellaris to record a fresh log."
                ),
            )
        )
    elif playset is not None and has_unapplied_changes(playset, user_dir):
        warnings.append(
            ErrorLogWarning(
                code="load_order_mismatch",
                message=(
                    "The active playset differs from dlc_load.json; this error.log may come "
                    "from another load order. Apply to Paradox and launch to refresh."
                ),
            )
        )

    enabled_reg_set: set[str] = set()
    frozen_reg_set: set[str] = set()
    if playset is not None:
        for item in playset.items:
            if item.type == "mod" and item.enabled and item.registry_id:
                enabled_reg_set.add(item.registry_id)
                if item.frozen_ref:
                    frozen_reg_set.add(item.registry_id)

    if patches and enabled_reg_set:
        for patch in patches:
            slug = str(patch.get("slug") or "")
            reg_id = str(patch.get("registry_id") or f"mod/codex_patch_{slug}.mod")
            if reg_id not in enabled_reg_set or reg_id in frozen_reg_set:
                continue
            patch_name = str(patch.get("name") or slug)
            entry_count = int(patch.get("entry_count") or 0)
            last_deployed_sha = patch.get("last_deployed_sha")
            latest_sha = patch.get("latest_sha")
            if entry_count > 0 and (last_deployed_sha is None or last_deployed_sha != latest_sha):
                warnings.append(
                    ErrorLogWarning(
                        code="patch_undeployed",
                        message=(
                            f"Enabled patch '{patch_name}' has undeployed edits that were "
                            "not active during this game run."
                        ),
                    )
                )
            elif slug and _patch_deployed_file_newer(
                Path(user_dir) / "mod" / f"codex_patch_{slug}", error_log_mtime
            ):
                warnings.append(
                    ErrorLogWarning(
                        code="patch_deployed_after_log",
                        message=(
                            f"Enabled patch '{patch_name}' was deployed after this error.log "
                            "was written."
                        ),
                    )
                )

    if missing_mod_paths and enabled_reg_set:
        norm_missing: list[str] = []
        missing_names: set[str] = set()
        for raw in missing_mod_paths:
            norm = raw.strip().replace("\\", "/").rstrip("/").lower()
            if norm:
                norm_missing.append(norm)
                missing_names.add(norm.rsplit("/", 1)[-1])

        for reg_id in sorted(enabled_reg_set):
            desc = descriptors.get(reg_id)
            if desc is None or desc.path is None:
                continue
            desc_norm = desc.path.as_posix().replace("\\", "/").rstrip("/").lower()
            desc_base = desc_norm.rsplit("/", 1)[-1]
            if desc_norm in norm_missing or (desc_base and desc_base in missing_names):
                warnings.append(
                    ErrorLogWarning(
                        code="mod_files_not_loaded",
                        message=(
                            f"Stellaris logged 'Could not find files for mod' for '{desc.name}' "
                            "during this session. Verify deployment, Apply to Paradox, and relaunch."
                        ),
                    )
                )

    return warnings


def build_baseline_slot(
    entries: Sequence[AggregatedLogEntry],
    *,
    log_mtime_ns: int,
    log_size: int,
    log_mtime_sec: float | None,
    game_version: str | None,
    enabled_mod_ids: Sequence[str],
    captured_at: str | None = None,
    truncated_groups: int = 0,
) -> ErrorBaselineSlot:
    """Build a bounded `ErrorBaselineSlot` from aggregated log entries."""
    # Collapse duplicate signature_hashes so multi-source collisions never double-count.
    collapsed: dict[str, dict[str, Any]] = {}
    for e in entries:
        existing = collapsed.get(e.signature_hash)
        if existing is None:
            collapsed[e.signature_hash] = {
                "signature_hash": e.signature_hash,
                "loose_signature_hash": e.loose_signature_hash,
                "relpath": e.relpath,
                "message": truncate_message(e.message, MAX_MESSAGE_CHARS),
                "occurrences": e.occurrences,
            }
        else:
            existing["occurrences"] += e.occurrences

    sorted_entries = sorted(
        collapsed.values(), key=lambda d: (-d["occurrences"], d["signature_hash"])
    )
    overflow = max(0, len(sorted_entries) - MAX_SIGNATURES_PER_SIDE)
    kept = sorted_entries[:MAX_SIGNATURES_PER_SIDE]
    total_occurrences = sum(d["occurrences"] for d in collapsed.values())

    slot_entries = [
        ErrorBaselineEntry(
            signature_hash=d["signature_hash"],
            loose_signature_hash=d["loose_signature_hash"],
            relpath=d["relpath"],
            message=d["message"],
            occurrences=d["occurrences"],
        )
        for d in kept
    ]

    return ErrorBaselineSlot(
        captured_at=captured_at or _utc_now_iso(),
        log_mtime_ns=log_mtime_ns,
        log_size=log_size,
        log_mtime_sec=log_mtime_sec,
        game_version=game_version,
        enabled_mod_ids=list(enabled_mod_ids),
        total_occurrences=total_occurrences,
        unique_signatures=len(collapsed),
        truncated_signatures=truncated_groups + overflow,
        entries=slot_entries,
    )


def _slot_meta(slot: ErrorBaselineSlot | None) -> dict[str, Any] | None:
    if slot is None:
        return None
    return {
        "captured_at": slot.captured_at,
        "log_mtime_sec": slot.log_mtime_sec,
        "game_version": slot.game_version,
        "unique_signatures": slot.unique_signatures,
        "total_occurrences": slot.total_occurrences,
    }


def _match_against_baseline(
    signature_hash: str,
    loose_signature_hash: str,
    compare_mode: CompareMode,
    exact_map: Mapping[str, int],
    loose_map: Mapping[str, int],
) -> tuple[bool, bool, int | None]:
    if compare_mode == "all":
        return True, False, None
    if signature_hash in exact_map:
        return False, False, exact_map[signature_hash]
    if loose_signature_hash in loose_map:
        return False, True, loose_map[loose_signature_hash]
    return True, False, None


def diff_error_log_report(
    *,
    log_available: bool,
    playset_slug: str | None,
    error_log_mtime: float | None,
    error_log_size: int,
    session_game_version: str | None,
    compare_mode: CompareMode,
    baseline_record: ErrorBaselineRecord | None,
    baseline_slot: ErrorBaselineSlot | None,
    staleness_warnings: Sequence[ErrorLogWarning],
    noise_counts: Mapping[str, int],
    active_items: Sequence[Mapping[str, Any]],
    knock_on_items: Sequence[Mapping[str, Any]],
    overridden_items: Sequence[Mapping[str, Any]],
    world_index: WorldIndex,
    descriptors: Mapping[str, ModDescriptor],
    truncated_groups: int = 0,
) -> dict[str, Any]:
    """Diff classified error.log buckets against an optional baseline slot."""
    del world_index, descriptors  # kept for interface consistency

    exact_map: dict[str, int] = {}
    loose_map: dict[str, int] = {}
    if compare_mode != "all" and baseline_slot is not None:
        for b_entry in baseline_slot.entries:
            exact_map[b_entry.signature_hash] = (
                exact_map.get(b_entry.signature_hash, 0) + b_entry.occurrences
            )
            loose_map[b_entry.loose_signature_hash] = (
                loose_map.get(b_entry.loose_signature_hash, 0) + b_entry.occurrences
            )

    active_new_sigs: set[str] = set()
    active_new_occurrences = 0
    active_unchanged_sigs: set[str] = set()
    active_unchanged_occurrences = 0
    active_fuzzy_matched_sigs: set[str] = set()

    groups_by_reg: dict[str, dict[str, Any]] = {}
    for item in active_items:
        is_new, fuzzy, base_occ = _match_against_baseline(
            item["signature_hash"],
            item["loose_signature_hash"],
            compare_mode,
            exact_map,
            loose_map,
        )
        occ = int(item["occurrences"])
        sig = str(item["signature_hash"])
        if is_new:
            active_new_sigs.add(sig)
            active_new_occurrences += occ
        else:
            active_unchanged_sigs.add(sig)
            active_unchanged_occurrences += occ
            if fuzzy:
                active_fuzzy_matched_sigs.add(sig)

        reg_id = str(item["registry_id"])
        grp = groups_by_reg.get(reg_id)
        if grp is None:
            grp = {
                "registry_id": reg_id,
                "mod_name": str(item["mod_name"]),
                "load_order": int(item["load_order"]),
                "new_unique": 0,
                "new_occurrences": 0,
                "unchanged_unique": 0,
                "unchanged_occurrences": 0,
                "entries": [],
            }
            groups_by_reg[reg_id] = grp

        if is_new:
            grp["new_unique"] += 1
            grp["new_occurrences"] += occ
        else:
            grp["unchanged_unique"] += 1
            grp["unchanged_occurrences"] += occ

        grp["entries"].append(
            {
                "signature_hash": item["signature_hash"],
                "relpath": item["relpath"],
                "first_line": item["first_line"],
                "message": item["message"],
                "occurrences": occ,
                "is_new": is_new,
                "matched_via_fuzzy": fuzzy,
                "baseline_occurrences": base_occ,
            }
        )

    mod_groups = list(groups_by_reg.values())
    for grp in mod_groups:
        grp["entries"].sort(
            key=lambda e: (
                not e["is_new"],
                -e["occurrences"],
                e["relpath"] or "",
                e["first_line"] or 0,
                e["signature_hash"],
            )
        )
    mod_groups.sort(
        key=lambda g: (
            -g["new_unique"],
            -g["new_occurrences"],
            g["load_order"],
            g["registry_id"],
        )
    )

    knock_on_new_sigs: set[str] = set()
    knock_on_unchanged_sigs: set[str] = set()
    knock_on_entries: list[dict[str, Any]] = []
    for item in knock_on_items:
        is_new, fuzzy, base_occ = _match_against_baseline(
            item["signature_hash"],
            item["loose_signature_hash"],
            compare_mode,
            exact_map,
            loose_map,
        )
        if is_new:
            knock_on_new_sigs.add(str(item["signature_hash"]))
        else:
            knock_on_unchanged_sigs.add(str(item["signature_hash"]))
        knock_on_entries.append(
            {
                "signature_hash": item["signature_hash"],
                "relpath": item["relpath"],
                "first_line": item["first_line"],
                "message": item["message"],
                "occurrences": int(item["occurrences"]),
                "is_new": is_new,
                "matched_via_fuzzy": fuzzy,
                "baseline_occurrences": base_occ,
                "is_vanilla_file": bool(item["is_vanilla_file"]),
            }
        )
    knock_on_entries.sort(
        key=lambda e: (
            not e["is_new"],
            -e["occurrences"],
            e["relpath"] or "",
            e["signature_hash"],
        )
    )

    overridden_new_sigs: set[str] = set()
    overridden_unchanged_sigs: set[str] = set()
    overridden_entries: list[dict[str, Any]] = []
    for item in overridden_items:
        is_new, fuzzy, base_occ = _match_against_baseline(
            item["signature_hash"],
            item["loose_signature_hash"],
            compare_mode,
            exact_map,
            loose_map,
        )
        if is_new:
            overridden_new_sigs.add(str(item["signature_hash"]))
        else:
            overridden_unchanged_sigs.add(str(item["signature_hash"]))
        overridden_entries.append(
            {
                "signature_hash": item["signature_hash"],
                "relpath": item["relpath"],
                "first_line": item["first_line"],
                "message": item["message"],
                "occurrences": int(item["occurrences"]),
                "is_new": is_new,
                "matched_via_fuzzy": fuzzy,
                "baseline_occurrences": base_occ,
                "source_registry_id": item["source_registry_id"],
                "source_mod_name": item["source_mod_name"],
                "overridden_by_registry_id": item["overridden_by_registry_id"],
                "overridden_by_mod_name": item["overridden_by_mod_name"],
                "overridden_object_id": item["overridden_object_id"],
                "override_reason": item["override_reason"],
            }
        )
    overridden_entries.sort(
        key=lambda e: (
            not e["is_new"],
            -e["occurrences"],
            e["relpath"] or "",
            e["signature_hash"],
        )
    )

    new_error_mod_count = sum(1 for g in mod_groups if g["new_unique"] > 0)
    last_run_meta = _slot_meta(baseline_record.last_run) if baseline_record else None
    pinned_meta = _slot_meta(baseline_record.pinned) if baseline_record else None

    return {
        "log_available": log_available,
        "playset_slug": playset_slug,
        "error_log_mtime": error_log_mtime,
        "error_log_size": error_log_size,
        "session_game_version": session_game_version,
        "compare_mode": compare_mode,
        "baselines": {
            "last_run": last_run_meta,
            "pinned": pinned_meta,
        },
        "staleness_warnings": [
            {"code": w.code, "message": w.message} for w in staleness_warnings
        ],
        "summary": {
            "active_new_unique": len(active_new_sigs),
            "active_new_occurrences": active_new_occurrences,
            "active_unchanged_unique": len(active_unchanged_sigs),
            "active_unchanged_occurrences": active_unchanged_occurrences,
            "active_fuzzy_matched_unique": len(active_fuzzy_matched_sigs),
            "knock_on_new_unique": len(knock_on_new_sigs),
            "knock_on_unchanged_unique": len(knock_on_unchanged_sigs),
            "overridden_new_unique": len(overridden_new_sigs),
            "overridden_unchanged_unique": len(overridden_unchanged_sigs),
            "affected_mod_count": len(mod_groups),
            "new_error_mod_count": new_error_mod_count,
            "truncated_signatures": truncated_groups,
        },
        "noise_counts": {
            "duplicate_object": int(noise_counts.get("duplicate_object", 0)),
            "descriptor": int(noise_counts.get("descriptor", 0)),
            "empire_designs": int(noise_counts.get("empire_designs", 0)),
        },
        "mod_groups": mod_groups,
        "knock_on_entries": knock_on_entries,
        "overridden_entries": overridden_entries,
    }


def _serialize_slot(slot: ErrorBaselineSlot | None) -> dict[str, Any] | None:
    if slot is None:
        return None
    return {
        "captured_at": slot.captured_at,
        "log_mtime_ns": slot.log_mtime_ns,
        "log_size": slot.log_size,
        "log_mtime_sec": slot.log_mtime_sec,
        "game_version": slot.game_version,
        "enabled_mod_ids": list(slot.enabled_mod_ids),
        "total_occurrences": slot.total_occurrences,
        "unique_signatures": slot.unique_signatures,
        "truncated_signatures": slot.truncated_signatures,
        "entries": [
            {
                "signature_hash": e.signature_hash,
                "loose_signature_hash": e.loose_signature_hash,
                "relpath": e.relpath,
                "message": e.message,
                "occurrences": e.occurrences,
            }
            for e in slot.entries
        ],
    }


def _validate_slot(raw: Any, label: str) -> tuple[ErrorBaselineSlot | None, str | None]:
    if raw is None:
        return None, None
    if not isinstance(raw, dict):
        return None, f"{label} must be an object or null"

    captured_at = raw.get("captured_at")
    log_mtime_ns = raw.get("log_mtime_ns")
    log_size = raw.get("log_size")
    log_mtime_sec = raw.get("log_mtime_sec")
    game_version = raw.get("game_version")
    enabled_mod_ids = raw.get("enabled_mod_ids")
    total_occurrences = raw.get("total_occurrences")
    unique_signatures = raw.get("unique_signatures")
    truncated_signatures = raw.get("truncated_signatures")
    entries_raw = raw.get("entries")

    if not isinstance(captured_at, str):
        return None, f"{label}.captured_at must be a string"
    if not _is_int(log_mtime_ns) or not _is_int(log_size):
        return None, f"{label}.log_mtime_ns and log_size must be integers"
    if log_mtime_sec is not None and not _is_num(log_mtime_sec):
        return None, f"{label}.log_mtime_sec must be a number or null"
    if game_version is not None and not isinstance(game_version, str):
        return None, f"{label}.game_version must be a string or null"
    if not isinstance(enabled_mod_ids, list) or any(
        not isinstance(x, str) for x in enabled_mod_ids
    ):
        return None, f"{label}.enabled_mod_ids must be a list of strings"
    if (
        not _is_int(total_occurrences)
        or not _is_int(unique_signatures)
        or not _is_int(truncated_signatures)
    ):
        return None, f"{label} counts must be integers"
    if not isinstance(entries_raw, list):
        return None, f"{label}.entries must be a list"

    entries: list[ErrorBaselineEntry] = []
    for idx, item in enumerate(entries_raw):
        if not isinstance(item, dict):
            return None, f"{label}.entries[{idx}] must be an object"
        sig = item.get("signature_hash")
        loose = item.get("loose_signature_hash")
        rel = item.get("relpath")
        msg = item.get("message")
        occ = item.get("occurrences")
        if not isinstance(sig, str) or not isinstance(loose, str):
            return None, f"{label}.entries[{idx}] signature hashes must be strings"
        if rel is not None and not isinstance(rel, str):
            return None, f"{label}.entries[{idx}].relpath must be a string or null"
        if not isinstance(msg, str) or not _is_int(occ):
            return None, f"{label}.entries[{idx}] message must be str and occurrences int"
        entries.append(
            ErrorBaselineEntry(
                signature_hash=sig,
                loose_signature_hash=loose,
                relpath=rel,
                message=msg,
                occurrences=occ,
            )
        )

    return (
        ErrorBaselineSlot(
            captured_at=captured_at,
            log_mtime_ns=log_mtime_ns,
            log_size=log_size,
            log_mtime_sec=float(log_mtime_sec) if log_mtime_sec is not None else None,
            game_version=game_version,
            enabled_mod_ids=list(enabled_mod_ids),
            total_occurrences=total_occurrences,
            unique_signatures=unique_signatures,
            truncated_signatures=truncated_signatures,
            entries=entries,
        ),
        None,
    )


class ErrorBaselineStore:
    """Thread-safe sidecar store (`<playsets_root>/.error_baselines/<slug>.json`)."""

    def __init__(self, playsets_root: Path, *, read_only: bool = False) -> None:
        self.playsets_root = Path(playsets_root)
        self.read_only = bool(read_only)
        self._lock = threading.RLock()
        self.last_warnings: list[str] = []

    def _require_writable(self) -> None:
        if self.read_only:
            raise PermissionError(_READ_ONLY_MSG)

    def _sidecar_path(self, slug: str) -> Path:
        validated = validate_slug(slug)
        return self.playsets_root / ERROR_BASELINES_DIRNAME / f"{validated}.json"

    def _quarantine_corrupt_unlocked(self, slug: str, path: Path, reason: str) -> str:
        if self.read_only:
            msg = (
                f"Corrupt error baseline sidecar for playset '{slug}' ({path.name}): "
                f"{reason}; ignored in read-only mode."
            )
            logger.warning(msg)
            self.last_warnings.append(msg)
            return msg

        ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        quarantine_path = path.with_name(f"{slug}.json.corrupt.{ts}")
        suffix = 1
        while quarantine_path.exists():
            quarantine_path = path.with_name(f"{slug}.json.corrupt.{ts}-{suffix}")
            suffix += 1
        try:
            os.replace(path, quarantine_path)
            msg = (
                f"Quarantined corrupt error baseline sidecar for playset '{slug}' "
                f"to '{quarantine_path.name}': {reason}"
            )
        except OSError as exc:
            msg = (
                f"Failed to quarantine corrupt error baseline sidecar for playset '{slug}' "
                f"({path.name}): {exc}"
            )
        logger.warning(msg)
        self.last_warnings.append(msg)
        return msg

    def _load_unlocked(
        self, slug: str, *, raise_on_newer_schema: bool = False
    ) -> ErrorBaselineRecord:
        path = self._sidecar_path(slug)
        if not path.is_file():
            return ErrorBaselineRecord(playset_slug=slug)

        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            msg = self._quarantine_corrupt_unlocked(slug, path, str(exc))
            return ErrorBaselineRecord(playset_slug=slug, warnings=[msg])

        if not isinstance(raw, dict):
            msg = self._quarantine_corrupt_unlocked(
                slug, path, "Root JSON value is not an object"
            )
            return ErrorBaselineRecord(playset_slug=slug, warnings=[msg])

        schema_version = raw.get("schema_version")
        if not _is_int(schema_version):
            msg = self._quarantine_corrupt_unlocked(
                slug, path, "schema_version must be an integer"
            )
            return ErrorBaselineRecord(playset_slug=slug, warnings=[msg])

        if schema_version > ERROR_BASELINE_SCHEMA_VERSION:
            msg = (
                f"Error baseline sidecar for playset '{slug}' uses newer schema version "
                f"{schema_version} (supported: {ERROR_BASELINE_SCHEMA_VERSION})."
            )
            if raise_on_newer_schema:
                raise ErrorBaselineSchemaError(msg)
            logger.warning(msg)
            self.last_warnings.append(msg)
            return ErrorBaselineRecord(playset_slug=slug, warnings=[msg])

        if schema_version < 1:
            msg = self._quarantine_corrupt_unlocked(
                slug, path, f"Unsupported schema_version: {schema_version}"
            )
            return ErrorBaselineRecord(playset_slug=slug, warnings=[msg])

        last_run, err = _validate_slot(raw.get("last_run"), "last_run")
        if err is not None:
            msg = self._quarantine_corrupt_unlocked(slug, path, err)
            return ErrorBaselineRecord(playset_slug=slug, warnings=[msg])

        pinned, err = _validate_slot(raw.get("pinned"), "pinned")
        if err is not None:
            msg = self._quarantine_corrupt_unlocked(slug, path, err)
            return ErrorBaselineRecord(playset_slug=slug, warnings=[msg])

        return ErrorBaselineRecord(
            playset_slug=slug,
            last_run=last_run,
            pinned=pinned,
        )

    def _save_unlocked(self, record: ErrorBaselineRecord) -> None:
        self._require_writable()
        path = self._sidecar_path(record.playset_slug)
        payload = {
            "schema_version": ERROR_BASELINE_SCHEMA_VERSION,
            "playset_slug": record.playset_slug,
            "last_run": _serialize_slot(record.last_run),
            "pinned": _serialize_slot(record.pinned),
        }
        atomic_write_json(path, payload)

    def load(self, slug: str) -> ErrorBaselineRecord:
        slug = validate_slug(slug)
        with self._lock:
            return self._load_unlocked(slug, raise_on_newer_schema=False)

    def save_last_run(self, slug: str, slot: ErrorBaselineSlot) -> ErrorBaselineRecord:
        self._require_writable()
        slug = validate_slug(slug)
        with self._lock:
            record = self._load_unlocked(slug, raise_on_newer_schema=True)
            record.last_run = slot
            self._save_unlocked(record)
            return record

    def save_pinned(self, slug: str, slot: ErrorBaselineSlot) -> ErrorBaselineRecord:
        self._require_writable()
        slug = validate_slug(slug)
        with self._lock:
            record = self._load_unlocked(slug, raise_on_newer_schema=True)
            record.pinned = slot
            self._save_unlocked(record)
            return record

    def clear_pinned(self, slug: str) -> ErrorBaselineRecord:
        self._require_writable()
        slug = validate_slug(slug)
        with self._lock:
            record = self._load_unlocked(slug, raise_on_newer_schema=True)
            record.pinned = None
            path = self._sidecar_path(slug)
            if record.last_run is None:
                if path.is_file():
                    path.unlink(missing_ok=True)
            else:
                self._save_unlocked(record)
            return record

    def delete_baseline(self, slug: str) -> bool:
        self._require_writable()
        slug = validate_slug(slug)
        with self._lock:
            path = self._sidecar_path(slug)
            if path.is_file():
                path.unlink(missing_ok=True)
                return True
            return False
