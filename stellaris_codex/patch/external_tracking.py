"""Pure-Python sidecar store for tracking upstream sources of external local mods.

External local mods live outside ``codex_patches/`` and are never written to.
All tracking metadata and saved upstream text baselines live under ``<data_root>/``:

- ``<data_root>/tracked_patches.json``
- ``<data_root>/tracked_patches/<track_id>/<entry_id>.txt``

Concurrency note: ``ExternalPatchStore`` is not internally locked; API routes must
hold ``state._lock`` around all mutating calls (``upsert_patch``, ``pin_entries``,
``delete_patch``, ``quarantine_corrupt_store``).
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from stellaris_codex.patch.materializer import PatchEntry
from stellaris_codex.patch.source_tracking import (
    MAX_UPSTREAM_TEXT_BYTES,
    normalize_upstream_text,
)
from stellaris_codex.patch.workspace import validate_entry_id
from stellaris_codex.playsets.store import validate_slug
from stellaris_codex.utils import atomic_write_json, atomic_write_text, rename_with_retry

TRACKED_PATCHES_FILE = "tracked_patches.json"
TRACKED_PATCHES_DIR = "tracked_patches"
FORMAT_VERSION = 1

_VALID_TIERS = frozenset({"file", "object"})
_VALID_PIN_ORIGINS = frozenset({"manual_live", "caller", "new_in_patch"})
_IDENTITY_FIELDS = ("category", "key", "rule", "source_relpath")


class ExternalTrackingStoreError(RuntimeError):
    """Raised when ``tracked_patches.json`` is corrupt, invalid, or has an unsupported format version."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _corrupt_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def _store_error(path: Path, reason: str) -> ExternalTrackingStoreError:
    return ExternalTrackingStoreError(
        f"Cannot read {path} ({TRACKED_PATCHES_FILE}): {reason}. "
        f"To recover, rename {TRACKED_PATCHES_FILE} manually or trigger an explicit reset "
        "to quarantine the unreadable file."
    )


def _require_str(raw: Mapping[str, Any], field: str, path: Path, ctx: str, *, allow_empty: bool = True) -> str:
    if field not in raw:
        raise _store_error(path, f"missing required field '{field}' in {ctx}")
    val = raw[field]
    if not isinstance(val, str):
        raise _store_error(path, f"field '{field}' in {ctx} must be a string")
    if not allow_empty and not val.strip():
        raise _store_error(path, f"field '{field}' in {ctx} must not be empty")
    return val


def _require_bool(raw: Mapping[str, Any], field: str, path: Path, ctx: str, *, default: bool = False) -> bool:
    if field not in raw:
        return default
    val = raw[field]
    if not isinstance(val, bool):
        raise _store_error(path, f"field '{field}' in {ctx} must be a boolean")
    return val


@dataclass(frozen=True)
class TrackedExternalEntry:
    """Single pinned source entry belonging to a tracked external local mod."""

    entry_id: str
    tier: Literal["file", "object"]
    category: str
    key: str
    rule: str
    source_registry_id: str
    source_relpath: str
    source_hash: str
    source_pinned_at: str
    source_pin_origin: Literal["manual_live", "caller", "new_in_patch"]
    source_is_binary: bool = False
    source_text_omitted: bool = False
    source_frozen_ref: str = ""

    def to_patch_entry(self) -> PatchEntry:
        """Convert to a lightweight ``PatchEntry`` for staleness and upstream diff checks."""
        return PatchEntry(
            entry_id=self.entry_id,
            tier=self.tier,
            category=self.category,
            key=self.key,
            rule=self.rule,
            source_relpath=self.source_relpath,
            content_kind="binary" if self.source_is_binary else "text",
            source_registry_id=self.source_registry_id,
            source_hash=self.source_hash,
            source_pinned_at=self.source_pinned_at,
            source_pin_origin=self.source_pin_origin,
            source_is_binary=self.source_is_binary,
            source_text_omitted=self.source_text_omitted,
            source_frozen_ref=self.source_frozen_ref,
        )


@dataclass(frozen=True)
class TrackedExternalPatch:
    """Sidecar tracking record for one external local mod outside ``codex_patches/``."""

    track_id: str
    registry_id: str
    name: str
    created_at: str
    updated_at: str
    entries: list[TrackedExternalEntry]


def _validate_entry_values(entry: TrackedExternalEntry) -> None:
    validate_entry_id(entry.entry_id)
    if entry.tier not in _VALID_TIERS:
        raise ValueError(f"Invalid tier for entry '{entry.entry_id}': {entry.tier!r}")
    if entry.source_pin_origin not in _VALID_PIN_ORIGINS:
        raise ValueError(
            f"Invalid source_pin_origin for entry '{entry.entry_id}': {entry.source_pin_origin!r}"
        )


def _parse_entry(raw: Any, path: Path, ctx: str) -> TrackedExternalEntry:
    if not isinstance(raw, dict):
        raise _store_error(path, f"{ctx} must be an object")
    entry_id = _require_str(raw, "entry_id", path, ctx, allow_empty=False)
    try:
        validate_entry_id(entry_id)
    except ValueError as exc:
        raise _store_error(path, f"invalid entry_id {entry_id!r} in {ctx}") from exc

    tier = _require_str(raw, "tier", path, f"{ctx} ({entry_id})", allow_empty=False)
    if tier not in _VALID_TIERS:
        raise _store_error(path, f"invalid tier {tier!r} in {ctx} ({entry_id})")

    origin = _require_str(raw, "source_pin_origin", path, f"{ctx} ({entry_id})", allow_empty=False)
    if origin not in _VALID_PIN_ORIGINS:
        raise _store_error(path, f"invalid source_pin_origin {origin!r} in {ctx} ({entry_id})")

    frozen_ref = ""
    if "source_frozen_ref" in raw:
        frozen_ref = _require_str(raw, "source_frozen_ref", path, f"{ctx} ({entry_id})")

    return TrackedExternalEntry(
        entry_id=entry_id,
        tier=tier,  # type: ignore[arg-type]
        category=_require_str(raw, "category", path, f"{ctx} ({entry_id})"),
        key=_require_str(raw, "key", path, f"{ctx} ({entry_id})"),
        rule=_require_str(raw, "rule", path, f"{ctx} ({entry_id})"),
        source_registry_id=_require_str(raw, "source_registry_id", path, f"{ctx} ({entry_id})"),
        source_relpath=_require_str(raw, "source_relpath", path, f"{ctx} ({entry_id})"),
        source_hash=_require_str(raw, "source_hash", path, f"{ctx} ({entry_id})"),
        source_pinned_at=_require_str(raw, "source_pinned_at", path, f"{ctx} ({entry_id})"),
        source_pin_origin=origin,  # type: ignore[arg-type]
        source_is_binary=_require_bool(raw, "source_is_binary", path, f"{ctx} ({entry_id})"),
        source_text_omitted=_require_bool(raw, "source_text_omitted", path, f"{ctx} ({entry_id})"),
        source_frozen_ref=frozen_ref,
    )


def _parse_patch(key: Any, raw: Any, path: Path) -> TrackedExternalPatch:
    if not isinstance(key, str):
        raise _store_error(path, f"patch key {key!r} must be a string")
    try:
        validate_slug(key)
    except ValueError as exc:
        raise _store_error(path, f"invalid track_id key {key!r}") from exc
    if not isinstance(raw, dict):
        raise _store_error(path, f"patch '{key}' must be an object")

    track_id = _require_str(raw, "track_id", path, f"patch '{key}'", allow_empty=False)
    if track_id != key:
        raise _store_error(path, f"patch key '{key}' does not match track_id '{track_id}'")

    registry_id = _require_str(raw, "registry_id", path, f"patch '{key}'", allow_empty=False)
    name = _require_str(raw, "name", path, f"patch '{key}'")
    created_at = _require_str(raw, "created_at", path, f"patch '{key}'")
    updated_at = _require_str(raw, "updated_at", path, f"patch '{key}'")

    raw_entries = raw.get("entries")
    if not isinstance(raw_entries, list):
        raise _store_error(path, f"field 'entries' in patch '{key}' must be a list")

    entries: list[TrackedExternalEntry] = []
    seen_entry_ids: set[str] = set()
    for idx, raw_entry in enumerate(raw_entries):
        entry = _parse_entry(raw_entry, path, f"patch '{key}' entries[{idx}]")
        if entry.entry_id in seen_entry_ids:
            raise _store_error(path, f"duplicate entry_id '{entry.entry_id}' in patch '{key}'")
        seen_entry_ids.add(entry.entry_id)
        entries.append(entry)

    return TrackedExternalPatch(
        track_id=track_id,
        registry_id=registry_id,
        name=name,
        created_at=created_at,
        updated_at=updated_at,
        entries=entries,
    )


def _serialize_registry(patches: Mapping[str, TrackedExternalPatch]) -> dict[str, Any]:
    return {
        "format_version": FORMAT_VERSION,
        "patches": {
            tid: {
                "track_id": patch.track_id,
                "registry_id": patch.registry_id,
                "name": patch.name,
                "created_at": patch.created_at,
                "updated_at": patch.updated_at,
                "entries": [asdict(entry) for entry in patch.entries],
            }
            for tid, patch in sorted(patches.items())
        },
    }


def _snapshot_files(paths: Sequence[Path]) -> dict[Path, bytes | None]:
    snapshot: dict[Path, bytes | None] = {}
    for p in paths:
        if p in snapshot:
            continue
        snapshot[p] = p.read_bytes() if p.is_file() else None
    return snapshot


def _restore_files(snapshot: Mapping[Path, bytes | None]) -> None:
    for p, content in snapshot.items():
        if content is None:
            p.unlink(missing_ok=True)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(content)


class ExternalPatchStore:
    """Sidecar registry and upstream text store for tracked external local mods."""

    def __init__(self, data_root: Path, *, read_only: bool = False) -> None:
        self.data_root = Path(data_root)
        self.read_only = read_only
        self.registry_path = self.data_root / TRACKED_PATCHES_FILE
        self.texts_root = self.data_root / TRACKED_PATCHES_DIR

    def _require_writable(self) -> None:
        if self.read_only:
            raise PermissionError("External patch store is read-only.")

    def _text_path(self, track_id: str, entry_id: str) -> Path:
        validate_slug(track_id)
        validate_entry_id(entry_id)
        return self.texts_root / track_id / f"{entry_id}.txt"

    def _load_registry(self) -> dict[str, TrackedExternalPatch]:
        if not self.registry_path.exists():
            return {}
        try:
            raw_text = self.registry_path.read_text(encoding="utf-8")
            data = json.loads(raw_text)
        except (OSError, ValueError) as exc:
            raise _store_error(self.registry_path, str(exc)) from exc

        if not isinstance(data, dict):
            raise _store_error(self.registry_path, "root JSON value must be an object")

        version = data.get("format_version")
        if isinstance(version, bool) or not isinstance(version, int):
            raise _store_error(self.registry_path, f"invalid or missing format_version: {version!r}")
        if version != FORMAT_VERSION:
            raise _store_error(
                self.registry_path,
                f"unsupported format_version {version} (expected {FORMAT_VERSION})",
            )

        raw_patches = data.get("patches")
        if not isinstance(raw_patches, dict):
            raise _store_error(self.registry_path, "field 'patches' must be an object")

        patches: dict[str, TrackedExternalPatch] = {}
        seen_registry_ids: dict[str, str] = {}
        for key, raw_patch in raw_patches.items():
            patch = _parse_patch(key, raw_patch, self.registry_path)
            if patch.registry_id in seen_registry_ids:
                other = seen_registry_ids[patch.registry_id]
                raise _store_error(
                    self.registry_path,
                    f"duplicate registry_id '{patch.registry_id}' shared by '{other}' and '{patch.track_id}'",
                )
            seen_registry_ids[patch.registry_id] = patch.track_id
            patches[patch.track_id] = patch
        return patches

    def list_patches(self) -> list[TrackedExternalPatch]:
        """Return all tracked external patches, or ``[]`` if the sidecar file does not exist."""
        patches = self._load_registry()
        return [patches[tid] for tid in sorted(patches)]

    def get_patch(self, track_id: str) -> TrackedExternalPatch:
        """Return one tracked external patch by ``track_id``."""
        validate_slug(track_id)
        patches = self._load_registry()
        patch = patches.get(track_id)
        if patch is None:
            raise FileNotFoundError(f"Tracked external patch not found: {track_id!r}")
        return patch

    def get_patch_by_registry_id(self, registry_id: str) -> TrackedExternalPatch | None:
        """Return the tracked external patch matching ``registry_id``, or ``None``."""
        patches = self._load_registry()
        for patch in patches.values():
            if patch.registry_id == registry_id:
                return patch
        return None

    def read_upstream_text(self, track_id: str, entry_id: str) -> str | None:
        """Read normalized upstream baseline text for an external entry, or ``None`` if absent."""
        path = self._text_path(track_id, entry_id)
        if not path.is_file():
            return None
        try:
            raw = path.read_bytes().decode("utf-8-sig", errors="replace")
        except OSError:
            return None
        return normalize_upstream_text(raw)

    def _prepare_entry_and_text(
        self,
        entry: TrackedExternalEntry,
        existing_entry: TrackedExternalEntry | None,
        upstream_text: str | None,
        now: str,
    ) -> tuple[TrackedExternalEntry, str | None, bool]:
        """Return ``(final_entry, normalized_text_to_write_or_none, should_unlink_text)``."""
        pinned_at = entry.source_pinned_at
        if not pinned_at or (existing_entry is not None and pinned_at == existing_entry.source_pinned_at):
            pinned_at = now

        is_binary = entry.source_is_binary
        text_omitted = entry.source_text_omitted
        text_to_write: str | None = None
        unlink_text = False

        if entry.source_pin_origin == "new_in_patch" or is_binary:
            unlink_text = True
        elif upstream_text is not None:
            norm = normalize_upstream_text(upstream_text)
            if len(norm.encode("utf-8")) > MAX_UPSTREAM_TEXT_BYTES:
                text_omitted = True
                unlink_text = True
            else:
                text_omitted = False
                text_to_write = norm
        elif text_omitted:
            unlink_text = True

        final_entry = TrackedExternalEntry(
            entry_id=entry.entry_id,
            tier=entry.tier,
            category=entry.category,
            key=entry.key,
            rule=entry.rule,
            source_registry_id=entry.source_registry_id,
            source_relpath=entry.source_relpath,
            source_hash=entry.source_hash,
            source_pinned_at=pinned_at,
            source_pin_origin=entry.source_pin_origin,
            source_is_binary=is_binary,
            source_text_omitted=text_omitted,
            source_frozen_ref=entry.source_frozen_ref,
        )
        return final_entry, text_to_write, unlink_text

    def _write_patch_with_rollback(
        self,
        patches: dict[str, TrackedExternalPatch],
        text_ops: Sequence[tuple[Path, str | None, bool]],
    ) -> None:
        touched_paths = [p for p, _txt, _unlink in text_ops]
        snapshot = _snapshot_files(touched_paths)
        try:
            for path, text_to_write, unlink_text in text_ops:
                if text_to_write is not None:
                    atomic_write_text(path, text_to_write)
                elif unlink_text:
                    path.unlink(missing_ok=True)
            atomic_write_json(self.registry_path, _serialize_registry(patches))
        except BaseException:
            _restore_files(snapshot)
            raise

    def upsert_patch(
        self,
        track_id: str,
        registry_id: str,
        name: str,
        entries: Sequence[TrackedExternalEntry],
        upstream_texts: Mapping[str, str | None] | None = None,
    ) -> TrackedExternalPatch:
        """Create or replace a tracked external patch record atomically."""
        self._require_writable()
        validate_slug(track_id)
        if not isinstance(registry_id, str) or not registry_id.strip():
            raise ValueError(f"Invalid registry_id: {registry_id!r}")
        if not isinstance(name, str):
            raise ValueError(f"Invalid name: {name!r}")

        seen_ids: set[str] = set()
        for entry in entries:
            _validate_entry_values(entry)
            if entry.entry_id in seen_ids:
                raise ValueError(f"Duplicate entry_id in patch '{track_id}': {entry.entry_id!r}")
            seen_ids.add(entry.entry_id)

        patches = self._load_registry()
        for other_id, other_patch in patches.items():
            if other_id != track_id and other_patch.registry_id == registry_id:
                raise ValueError(
                    f"registry_id '{registry_id}' is already tracked under '{other_id}'"
                )

        existing = patches.get(track_id)
        existing_entries = {e.entry_id: e for e in existing.entries} if existing is not None else {}
        now = _utc_now_iso()
        texts_map = upstream_texts or {}

        final_entries: list[TrackedExternalEntry] = []
        text_ops: list[tuple[Path, str | None, bool]] = []
        for entry in entries:
            final_entry, text_to_write, unlink_text = self._prepare_entry_and_text(
                entry,
                existing_entries.get(entry.entry_id),
                texts_map.get(entry.entry_id),
                now,
            )
            final_entries.append(final_entry)
            text_ops.append((self._text_path(track_id, entry.entry_id), text_to_write, unlink_text))
        for old_id in existing_entries:
            if old_id not in seen_ids:
                text_ops.append((self._text_path(track_id, old_id), None, True))

        patch = TrackedExternalPatch(
            track_id=track_id,
            registry_id=registry_id,
            name=name,
            created_at=existing.created_at if existing is not None and existing.created_at else now,
            updated_at=now,
            entries=final_entries,
        )
        patches[track_id] = patch
        self._write_patch_with_rollback(patches, text_ops)
        return patch

    def pin_entries(
        self,
        track_id: str,
        entries: Sequence[TrackedExternalEntry],
        upstream_texts: Mapping[str, str | None] | None = None,
    ) -> TrackedExternalPatch:
        """Add or re-pin entries on an existing tracked external patch without altering identity fields."""
        self._require_writable()
        validate_slug(track_id)

        seen_ids: set[str] = set()
        for entry in entries:
            _validate_entry_values(entry)
            if entry.entry_id in seen_ids:
                raise ValueError(f"Duplicate entry_id in pin_entries for '{track_id}': {entry.entry_id!r}")
            seen_ids.add(entry.entry_id)

        patches = self._load_registry()
        existing = patches.get(track_id)
        if existing is None:
            raise FileNotFoundError(f"Tracked external patch not found: {track_id!r}")

        by_id: dict[str, TrackedExternalEntry] = {e.entry_id: e for e in existing.entries}
        order: list[str] = [e.entry_id for e in existing.entries]
        now = _utc_now_iso()
        texts_map = upstream_texts or {}
        text_ops: list[tuple[Path, str | None, bool]] = []

        for entry in entries:
            prev = by_id.get(entry.entry_id)
            if prev is not None:
                for field_name in _IDENTITY_FIELDS:
                    if getattr(entry, field_name) != getattr(prev, field_name):
                        raise ValueError(
                            f"Cannot change identity field '{field_name}' for entry "
                            f"'{entry.entry_id}' in tracked patch '{track_id}'"
                        )
            else:
                order.append(entry.entry_id)

            final_entry, text_to_write, unlink_text = self._prepare_entry_and_text(
                entry,
                prev,
                texts_map.get(entry.entry_id),
                now,
            )
            by_id[entry.entry_id] = final_entry
            text_ops.append((self._text_path(track_id, entry.entry_id), text_to_write, unlink_text))

        updated = TrackedExternalPatch(
            track_id=existing.track_id,
            registry_id=existing.registry_id,
            name=existing.name,
            created_at=existing.created_at,
            updated_at=now,
            entries=[by_id[eid] for eid in order],
        )
        patches[track_id] = updated
        self._write_patch_with_rollback(patches, text_ops)
        return updated

    def delete_patch(self, track_id: str) -> None:
        """Remove a tracked external patch from the registry first, then delete its text directory."""
        self._require_writable()
        validate_slug(track_id)
        patches = self._load_registry()
        if track_id not in patches:
            raise FileNotFoundError(f"Tracked external patch not found: {track_id!r}")
        del patches[track_id]
        atomic_write_json(self.registry_path, _serialize_registry(patches))
        patch_dir = self.texts_root / track_id
        if patch_dir.exists():
            shutil.rmtree(patch_dir, ignore_errors=True)

    def quarantine_corrupt_store(self) -> Path:
        """Explicit recovery helper that renames an unreadable ``tracked_patches.json`` aside."""
        self._require_writable()
        if not self.registry_path.exists():
            raise FileNotFoundError(f"No sidecar file to quarantine at {self.registry_path}")
        try:
            self._load_registry()
        except ExternalTrackingStoreError:
            pass
        else:
            raise ValueError(
                f"Sidecar file '{self.registry_path}' is valid; refusing to quarantine a healthy store."
            )
        target = self.data_root / f"{TRACKED_PATCHES_FILE}.corrupt-{_corrupt_stamp()}"
        rename_with_retry(self.registry_path, target)
        return target
