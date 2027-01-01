"""Standalone frozen mod snapshot store.

Provides immutable content-addressed snapshots of Workshop mods and deployed
Codex patches with hard-link deduplication, Windows ``\\\\?\\`` long-path I/O,
crash-safe ``.partial`` staging, fail-closed 5-source reference counting, and
paired descriptor materialization/deletion.

This module intentionally has zero FastAPI/HTTP imports.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from stellaris_codex import backups
from stellaris_codex.formats.descriptor import parse_descriptor_file, parse_descriptor_text
from stellaris_codex.formats.workshop_sync import _format_mod_descriptor
from stellaris_codex.frozen_refs import (
    DIGEST_RE,
    FROZEN_PATCH_DESC_RE,
    FROZEN_WORKSHOP_DESC_RE,
    PATCH_STORE_KEY_RE,
    WORKSHOP_STORE_KEY_RE,
    expected_store_key_for_registry_id,
    frozen_descriptor_filename,
    parse_frozen_descriptor_id,
    validate_digest,
    validate_frozen_ref,
    validate_store_key,
)
from stellaris_codex.model.types import ModDescriptor, Playset
from stellaris_codex.playsets.saves import CampaignRecordStore
from stellaris_codex.utils import atomic_write_json, atomic_write_text, rename_with_retry

__all__ = [
    "DIGEST_RE",
    "FROZEN_LAUNCH_GUARD_FILENAME",
    "FROZEN_MODS_DIRNAME",
    "FROZEN_PATCH_DESC_RE",
    "FROZEN_SETTINGS_FILENAME",
    "FROZEN_WORKSHOP_DESC_RE",
    "PATCH_STORE_KEY_RE",
    "STAGING_PARTIAL_RE",
    "STALE_PARTIAL_SECONDS",
    "WORKSHOP_STORE_KEY_RE",
    "FreezeResult",
    "FrozenModChangedError",
    "FrozenModError",
    "FrozenModLocationError",
    "FrozenModReferencedError",
    "FrozenModVersion",
    "FrozenReferenceReport",
    "check_frozen_location_rules",
    "collect_frozen_references",
    "default_frozen_root",
    "delete_frozen_version",
    "expected_store_key_for_registry_id",
    "freeze_version",
    "frozen_descriptor_filename",
    "frozen_settings_path",
    "list_frozen_versions",
    "load_frozen_descriptor",
    "load_frozen_settings",
    "load_skipped_frozen_items",
    "materialize_frozen_descriptor",
    "parse_frozen_descriptor_id",
    "resolve_descriptors_for_playset",
    "resolve_frozen_root",
    "save_frozen_settings",
    "save_skipped_frozen_items",
    "store_has_snapshots",
    "validate_digest",
    "validate_frozen_ref",
    "validate_store_key",
]

FROZEN_MODS_DIRNAME = "frozen_mods"
FROZEN_SETTINGS_FILENAME = "frozen_mods_settings.json"
FROZEN_LAUNCH_GUARD_FILENAME = "frozen_launch_guard.json"
STAGING_PARTIAL_RE = re.compile(r"^staging-[0-9a-f]{32}\.partial\Z")
STALE_PARTIAL_SECONDS = 3600.0
_COPY_CHUNK_SIZE = 1 << 20


class FrozenModError(Exception):
    """Base error for frozen mod store operations."""


class FrozenModChangedError(FrozenModError):
    """Raised when a mod's source files change while being frozen."""


class FrozenModLocationError(ValueError):
    """Raised when a configured frozen mod store folder is invalid."""


class FrozenModReferencedError(FrozenModError):
    """Raised when deleting a referenced version or when a reference source cannot be read."""


@dataclass
class FrozenModVersion:
    """Metadata for one immutable snapshot inside the frozen mod store."""

    store_key: str
    kind: Literal["workshop", "patch"]
    digest: str
    frozen_ref: str
    mod_name: str
    mod_version: str
    supported_version: str
    captured_at: str
    is_archive: bool
    archive_name: str | None
    file_count: int
    total_bytes: int
    unique_bytes: int
    descriptor: str
    snapshot_dir: Path
    exists_on_disk: bool = True


@dataclass
class FreezeResult:
    """Outcome of freezing one mod version."""

    version: FrozenModVersion
    reused: bool
    hardlinked_files: int
    copied_files: int


@dataclass
class FrozenReferenceReport:
    """Map of ``frozen_ref`` -> sorted human-readable reference source labels."""

    references: dict[str, list[str]] = field(default_factory=dict)


# ---------------------------------------------------------------- path helpers


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _long_path(path: Path | str) -> str:
    """Convert an absolute path to Windows ``\\\\?\\`` extended-length form for filesystem I/O."""
    raw = os.fspath(path)
    if sys.platform != "win32":
        return raw
    if raw.startswith("\\\\?\\"):
        return raw
    abs_str = os.path.abspath(raw)
    if abs_str.startswith("\\\\"):
        return "\\\\?\\UNC\\" + abs_str[2:]
    return "\\\\?\\" + abs_str


def _strip_long_prefix(path: Path | str) -> Path:
    """Strip any Windows ``\\\\?\\`` prefix so descriptors always contain plain paths."""
    raw = os.fspath(path)
    if raw.startswith("\\\\?\\UNC\\"):
        raw = "\\\\" + raw[8:]
    elif raw.startswith("\\\\?\\"):
        raw = raw[4:]
    return Path(raw)


def _plain_resolved(path: Path) -> Path:
    cleaned = _strip_long_prefix(path)
    try:
        return _strip_long_prefix(cleaned.resolve(strict=False))
    except OSError:
        return Path(os.path.abspath(os.fspath(cleaned)))


# ---------------------------------------------------------------- low-level long-path JSON/file helpers


def _read_text_lp(path: Path) -> str:
    with open(_long_path(path), "r", encoding="utf-8-sig") as fh:
        return fh.read()


def _read_json_lp(path: Path) -> Any:
    return json.loads(_read_text_lp(path))


def _write_json_lp(path: Path, data: Any) -> None:
    payload = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    parent_lp = _long_path(path.parent)
    os.makedirs(parent_lp, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{uuid.uuid4().hex[:8]}.tmp"
    tmp_lp = _long_path(tmp_path)
    try:
        with open(tmp_lp, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_lp, _long_path(path))
    except Exception:
        try:
            os.unlink(tmp_lp)
        except OSError:
            pass
        raise


def _rmtree_lp(path: Path) -> None:
    target = _long_path(path)
    if os.path.exists(target):
        shutil.rmtree(target)


def _is_file_lp(path: Path) -> bool:
    return os.path.isfile(_long_path(path))


def _is_dir_lp(path: Path) -> bool:
    return os.path.isdir(_long_path(path))


# ---------------------------------------------------------------- settings & location validation


def default_frozen_root(data_root: Path) -> Path:
    """Return the default frozen mod store folder under ``data_root``."""
    return Path(data_root) / FROZEN_MODS_DIRNAME


def frozen_settings_path(data_root: Path) -> Path:
    """Return the path to ``frozen_mods_settings.json``."""
    return Path(data_root) / FROZEN_SETTINGS_FILENAME


def load_frozen_settings(data_root: Path) -> Path | None:
    """Load the saved custom frozen mod store folder, or ``None`` if unset/unreadable."""
    path = frozen_settings_path(data_root)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    value = raw.get("frozen_mods_dir")
    if isinstance(value, str) and value.strip():
        return Path(value.strip())
    return None


def save_frozen_settings(data_root: Path, location: Path | None) -> Path:
    """Persist the custom frozen mod store folder (or clear it when ``location`` is ``None``)."""
    path = frozen_settings_path(data_root)
    payload: dict[str, Any] = {
        "frozen_mods_dir": str(Path(location)) if location is not None else None
    }
    atomic_write_json(path, payload)
    return path


def resolve_frozen_root(data_root: Path) -> tuple[Path, str | None]:
    """Return ``(store_root, notice)``, falling back to default if a saved folder is unusable."""
    default = default_frozen_root(data_root)
    custom = load_frozen_settings(data_root)
    if custom is None:
        return default, None
    try:
        if not custom.is_dir():
            return default, (
                f"The saved frozen mods folder ({custom}) is missing or not a directory, "
                f"so using {default} instead."
            )
        if not os.access(custom, os.W_OK):
            return default, (
                f"The saved frozen mods folder ({custom}) is not writable, "
                f"so using {default} instead."
            )
    except OSError as exc:
        return default, (
            f"The saved frozen mods folder ({custom}) cannot be accessed ({exc}), "
            f"so using {default} instead."
        )
    return custom, None


def check_frozen_location_rules(
    candidate: Path,
    *,
    data_root: Path,
    game_dir: Path | None,
    user_dir: Path | None,
    workshop_dir: Path | None,
) -> Path:
    """Validate a candidate frozen mod store directory, raising ``FrozenModLocationError`` on failure."""
    cand = Path(candidate)
    if not cand.is_absolute():
        raise FrozenModLocationError(f"Frozen mods folder must be an absolute path: {cand}")
    try:
        backups.check_location_rules(cand, data_root=data_root, user_dir=user_dir)
    except backups.BackupLocationError as exc:
        raise FrozenModLocationError(str(exc)) from exc
    if workshop_dir is not None and backups._is_within(cand, workshop_dir):
        raise FrozenModLocationError(
            f"{cand} is inside the Steam Workshop folder ({workshop_dir}). Choose a folder outside it."
        )
    if game_dir is not None and backups._is_within(cand, game_dir):
        raise FrozenModLocationError(
            f"{cand} is inside the Stellaris game installation ({game_dir}). Choose a folder outside it."
        )
    try:
        backups.probe_writable(cand)
    except backups.BackupLocationError as exc:
        raise FrozenModLocationError(str(exc)) from exc
    return cand


def store_has_snapshots(store_root: Path) -> bool:
    """Return ``True`` if ``store_root`` contains at least one complete frozen snapshot."""
    root_lp = _long_path(store_root)
    if not os.path.isdir(root_lp):
        return False
    try:
        entries = list(os.scandir(root_lp))
    except OSError:
        return False
    for key_entry in entries:
        try:
            validate_store_key(key_entry.name)
        except ValueError:
            continue
        if not key_entry.is_dir(follow_symlinks=False):
            continue
        try:
            for snap_entry in os.scandir(key_entry.path):
                if not DIGEST_RE.match(snap_entry.name):
                    continue
                if not snap_entry.is_dir(follow_symlinks=False):
                    continue
                if os.path.isfile(os.path.join(snap_entry.path, "meta.json")):
                    return True
        except OSError:
            continue
    return False


# ---------------------------------------------------------------- descriptor rendering & re-pointing


def _resolve_live_descriptor(
    base_descriptor: ModDescriptor,
    *,
    kind: Literal["workshop", "patch"],
    store_key: str,
    user_dir: Path | None,
) -> ModDescriptor:
    """Prefer the live ``<user_dir>/mod/*.mod`` descriptor when present."""
    if user_dir is not None:
        if kind == "workshop":
            live_file = Path(user_dir) / "mod" / f"ugc_{store_key}.mod"
        else:
            slug = store_key.removeprefix("patch_")
            live_file = Path(user_dir) / "mod" / f"codex_patch_{slug}.mod"
        if live_file.is_file():
            parsed = parse_descriptor_file(live_file, user_dir=Path(user_dir))
            if not any("Failed to read descriptor" in w for w in parsed.parse_warnings):
                return parsed
    return base_descriptor


def _render_snapshot_descriptor(
    parsed: ModDescriptor,
    *,
    kind: Literal["workshop", "patch"],
    store_key: str,
    store_root: Path,
    digest: str,
    is_archive: bool,
    archive_name: str | None,
) -> str:
    content_dir = _plain_resolved(store_root) / store_key / digest / "content"
    if is_archive and archive_name:
        desired_path: Path | None = None
        desired_archive: Path | None = content_dir / archive_name
    else:
        desired_path = content_dir
        desired_archive = None
    remote_id = store_key if kind == "workshop" else None
    return _format_mod_descriptor(
        parsed,
        parsed.name,
        desired_path=desired_path,
        desired_archive=desired_archive,
        remote_file_id=remote_id,
    )


def _repoint_frozen_descriptor(
    raw_text: str,
    store_root: Path,
    store_key: str,
    digest: str,
    *,
    is_archive: bool,
    archive_name: str | None,
) -> str:
    """Rewrite a stored descriptor's ``path``/``archive`` to the current plain POSIX store root."""
    kind, _ = validate_store_key(store_key)
    validate_digest(digest)
    desc_name = frozen_descriptor_filename(store_key, digest)
    parsed = parse_descriptor_text(
        raw_text,
        registry_id=f"mod/{desc_name}",
        source_name=desc_name,
        check_targets_on_disk=False,
    )
    return _render_snapshot_descriptor(
        parsed,
        kind=kind,
        store_key=store_key,
        store_root=store_root,
        digest=digest,
        is_archive=is_archive,
        archive_name=archive_name,
    )


# ---------------------------------------------------------------- sweeping & snapshot metadata helpers


def _sweep_store_key_dir(key_dir: Path, *, now: float) -> None:
    key_lp = _long_path(key_dir)
    if not os.path.isdir(key_lp):
        return
    try:
        entries = list(os.scandir(key_lp))
    except OSError:
        return
    for entry in entries:
        if not entry.is_dir(follow_symlinks=False):
            continue
        if STAGING_PARTIAL_RE.match(entry.name):
            try:
                age = now - entry.stat(follow_symlinks=False).st_mtime
            except OSError:
                continue
            if age >= STALE_PARTIAL_SECONDS:
                shutil.rmtree(entry.path, ignore_errors=True)
        elif DIGEST_RE.match(entry.name):
            meta_path = os.path.join(entry.path, "meta.json")
            if not os.path.isfile(meta_path):
                shutil.rmtree(entry.path, ignore_errors=True)


def _sweep_store(store_root: Path, *, now: float | None = None) -> None:
    root_lp = _long_path(store_root)
    if not os.path.isdir(root_lp):
        return
    ts = time.time() if now is None else now
    try:
        entries = list(os.scandir(root_lp))
    except OSError:
        return
    for entry in entries:
        if not entry.is_dir(follow_symlinks=False):
            continue
        try:
            validate_store_key(entry.name)
        except ValueError:
            continue
        _sweep_store_key_dir(Path(entry.path), now=ts)


def _load_version_from_meta(snapshot_dir: Path, *, unique_bytes: int | None = None) -> FrozenModVersion | None:
    meta_path = snapshot_dir / "meta.json"
    if not _is_file_lp(meta_path):
        return None
    try:
        raw = _read_json_lp(meta_path)
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    try:
        store_key = str(raw["store_key"])
        digest = str(raw["digest"])
        kind, _ = validate_store_key(store_key)
        validate_digest(digest)
    except (KeyError, ValueError):
        return None
    total_bytes = int(raw.get("total_bytes", 0))
    return FrozenModVersion(
        store_key=store_key,
        kind=kind,
        digest=digest,
        frozen_ref=f"{store_key}/{digest}",
        mod_name=str(raw.get("mod_name", "")),
        mod_version=str(raw.get("mod_version", "")),
        supported_version=str(raw.get("supported_version", "")),
        captured_at=str(raw.get("captured_at", "")),
        is_archive=bool(raw.get("is_archive", False)),
        archive_name=raw.get("archive_name") if isinstance(raw.get("archive_name"), str) else None,
        file_count=int(raw.get("file_count", 0)),
        total_bytes=total_bytes,
        unique_bytes=total_bytes if unique_bytes is None else unique_bytes,
        descriptor=str(raw.get("descriptor", "")),
        snapshot_dir=_plain_resolved(snapshot_dir),
        exists_on_disk=True,
    )


def _find_newest_snapshot_files(
    key_dir: Path,
) -> tuple[Path | None, dict[str, tuple[int, str]]]:
    """Return ``(content_dir, {relpath: (size, sha256)})`` for the newest complete snapshot."""
    key_lp = _long_path(key_dir)
    if not os.path.isdir(key_lp):
        return None, {}
    candidates: list[tuple[str, float, Path]] = []
    try:
        for entry in os.scandir(key_lp):
            if not DIGEST_RE.match(entry.name) or not entry.is_dir(follow_symlinks=False):
                continue
            meta_p = Path(entry.path) / "meta.json"
            files_p = Path(entry.path) / "files.json"
            if not _is_file_lp(meta_p) or not _is_file_lp(files_p):
                continue
            try:
                meta = _read_json_lp(meta_p)
                captured_at = str(meta.get("captured_at", "")) if isinstance(meta, dict) else ""
                mtime = os.stat(_long_path(meta_p)).st_mtime
            except (OSError, ValueError):
                continue
            candidates.append((captured_at, mtime, Path(entry.path)))
    except OSError:
        return None, {}
    if not candidates:
        return None, {}
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    newest_dir = candidates[0][2]
    try:
        raw_files = _read_json_lp(newest_dir / "files.json")
    except (OSError, ValueError):
        return None, {}
    if not isinstance(raw_files, dict):
        return None, {}
    mapping: dict[str, tuple[int, str]] = {}
    for rel, info in raw_files.items():
        if (
            isinstance(rel, str)
            and isinstance(info, list)
            and len(info) == 2
            and isinstance(info[0], int)
            and isinstance(info[1], str)
        ):
            mapping[rel] = (info[0], info[1])
    return newest_dir / "content", mapping


# ---------------------------------------------------------------- source enumeration & hashing


def _collect_source_files(source_path: Path, is_archive: bool) -> list[tuple[str, Path]]:
    """Return sorted ``(relpath_posix, full_path)`` pairs for a directory or single archive."""
    if is_archive:
        return [(source_path.name, source_path)]
    root_lp = _long_path(source_path)
    results: list[tuple[str, Path]] = []

    def _walk(dir_lp: str, rel_prefix: str) -> None:
        with os.scandir(dir_lp) as it:
            for entry in it:
                rel = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    _walk(entry.path, rel)
                elif entry.is_file(follow_symlinks=False):
                    results.append((rel, Path(entry.path)))

    _walk(root_lp, "")
    results.sort(key=lambda item: item[0])
    return results


def _stat_signature(source_files: list[tuple[str, Path]]) -> dict[str, tuple[int, int]]:
    sig: dict[str, tuple[int, int]] = {}
    for rel, src in source_files:
        st = os.stat(_long_path(src))
        sig[rel] = (st.st_size, st.st_mtime_ns)
    return sig


def _sha256_file_lp(
    path: Path, *, on_chunk: Callable[[int], None] | None = None
) -> str:
    h = hashlib.sha256()
    with open(_long_path(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(_COPY_CHUNK_SIZE), b""):
            h.update(chunk)
            if on_chunk is not None:
                on_chunk(len(chunk))
    return h.hexdigest()


def _copy_and_hash_lp(
    src: Path, dst: Path, *, on_chunk: Callable[[int], None] | None = None
) -> tuple[int, str]:
    """Stream-copy ``src`` to ``dst`` while computing its SHA-256 digest in a single pass."""
    src_lp = _long_path(src)
    dst_lp = _long_path(dst)
    os.makedirs(os.path.dirname(dst_lp), exist_ok=True)
    h = hashlib.sha256()
    size = 0
    with open(src_lp, "rb") as rfh, open(dst_lp, "wb") as wfh:
        for chunk in iter(lambda: rfh.read(_COPY_CHUNK_SIZE), b""):
            wfh.write(chunk)
            h.update(chunk)
            size += len(chunk)
            if on_chunk is not None:
                on_chunk(len(chunk))
    try:
        shutil.copystat(src_lp, dst_lp)
    except OSError:
        pass
    return size, h.hexdigest()


def _compute_digest12(files_manifest: dict[str, list[Any]]) -> str:
    h = hashlib.sha256()
    for rel in sorted(files_manifest):
        size, sha = files_manifest[rel]
        h.update(f"{rel}\0{size}\0{sha}\n".encode("utf-8"))
    return h.hexdigest()[:12]


def _snapshot_content_present(snapshot_dir: Path, meta: Mapping[str, Any]) -> bool:
    """Return True if a snapshot's ``content/`` directory (and archive file, if any) exists."""
    content_dir = snapshot_dir / "content"
    if not os.path.isdir(_long_path(content_dir)):
        return False
    if meta.get("is_archive"):
        archive_name = meta.get("archive_name")
        if isinstance(archive_name, str) and archive_name:
            return _is_file_lp(content_dir / archive_name)
    return True


def _load_valid_existing_version(snapshot_dir: Path, store_key: str, digest: str) -> FrozenModVersion | None:
    meta_path = snapshot_dir / "meta.json"
    if not _is_file_lp(meta_path):
        return None
    try:
        meta = _read_json_lp(meta_path)
    except (OSError, ValueError) as exc:
        raise FrozenModError(f"Could not read metadata for {store_key}/{digest}: {exc}") from exc
    if not isinstance(meta, dict):
        raise FrozenModError(f"Invalid metadata for {store_key}/{digest}.")
    if not _snapshot_content_present(snapshot_dir, meta):
        raise FrozenModError(f"Frozen snapshot files missing: {store_key}/{digest}")
    return _load_version_from_meta(snapshot_dir)


# ---------------------------------------------------------------- freeze_version


def freeze_version(
    source_path: Path,
    *,
    kind: Literal["workshop", "patch"],
    store_key: str,
    base_descriptor: ModDescriptor,
    store_root: Path,
    user_dir: Path | None = None,
    known_digest: str | None = None,
    on_progress: Callable[[int, str], None] | None = None,
) -> FreezeResult:
    """Create (or reuse) an immutable frozen snapshot of ``source_path``."""
    actual_kind, _ = validate_store_key(store_key)
    if actual_kind != kind:
        raise ValueError(f"Store key {store_key!r} does not match kind {kind!r}.")

    plain_store_root = _plain_resolved(Path(store_root))
    plain_source = _plain_resolved(Path(source_path))
    source_lp = _long_path(plain_source)
    if not os.path.exists(source_lp):
        raise FrozenModError(f"Mod source does not exist: {plain_source}")

    key_dir = plain_store_root / store_key

    # Immediate zero-copy reuse BEFORE creating any .partial folder.
    if known_digest is not None:
        validate_digest(known_digest)
        existing_dir = key_dir / known_digest
        existing = _load_valid_existing_version(existing_dir, store_key, known_digest)
        if existing is not None:
            return FreezeResult(
                version=existing,
                reused=True,
                hardlinked_files=0,
                copied_files=0,
            )

    _sweep_store_key_dir(key_dir, now=time.time())

    is_archive = os.path.isfile(source_lp)
    if not is_archive and not os.path.isdir(source_lp):
        raise FrozenModError(f"Mod source is neither a file nor a directory: {plain_source}")
    archive_name = plain_source.name if is_archive else None

    os.makedirs(_long_path(key_dir), exist_ok=True)
    partial_dir = key_dir / f"staging-{uuid.uuid4().hex}.partial"
    partial_content = partial_dir / "content"

    try:
        os.mkdir(_long_path(partial_dir))
        os.mkdir(_long_path(partial_content))
        source_files = _collect_source_files(plain_source, is_archive)
        pre_sig = _stat_signature(source_files)
        existing_content_dir, existing_files = _find_newest_snapshot_files(key_dir)

        files_manifest: dict[str, list[Any]] = {}
        hardlinked_files = 0
        copied_files = 0
        total_bytes = 0

        for rel, src_file in source_files:
            dst_file = partial_content.joinpath(*rel.split("/"))
            os.makedirs(_long_path(dst_file.parent), exist_ok=True)
            src_size, _src_mtime = pre_sig[rel]
            chunk_cb = (
                (lambda n, r=rel: on_progress(n, r)) if on_progress is not None else None
            )
            linked = False
            prev = existing_files.get(rel)
            if (
                existing_content_dir is not None
                and prev is not None
                and prev[0] == src_size
            ):
                candidate_existing = existing_content_dir.joinpath(*rel.split("/"))
                if _is_file_lp(candidate_existing):
                    src_sha = (
                        _sha256_file_lp(src_file, on_chunk=chunk_cb)
                        if chunk_cb is not None
                        else _sha256_file_lp(src_file)
                    )
                    if src_sha == prev[1]:
                        try:
                            os.link(_long_path(candidate_existing), _long_path(dst_file))
                            linked = True
                            hardlinked_files += 1
                            files_manifest[rel] = [src_size, src_sha]
                            total_bytes += src_size
                        except OSError:
                            # Cross-drive (EXDEV) or unsupported link: fall back to copy2.
                            shutil.copy2(_long_path(src_file), _long_path(dst_file))
                            copied_files += 1
                            files_manifest[rel] = [src_size, src_sha]
                            total_bytes += src_size
                            linked = True
                    else:
                        shutil.copy2(_long_path(src_file), _long_path(dst_file))
                        copied_files += 1
                        files_manifest[rel] = [src_size, src_sha]
                        total_bytes += src_size
                        linked = True
            if not linked:
                copied_size, copied_sha = (
                    _copy_and_hash_lp(src_file, dst_file, on_chunk=chunk_cb)
                    if chunk_cb is not None
                    else _copy_and_hash_lp(src_file, dst_file)
                )
                copied_files += 1
                files_manifest[rel] = [copied_size, copied_sha]
                total_bytes += copied_size

        # Post-copy integrity check: re-stat source files.
        try:
            post_files = _collect_source_files(plain_source, is_archive)
            post_sig = _stat_signature(post_files)
        except OSError as exc:
            raise FrozenModChangedError(
                f"Source for '{store_key}' changed or vanished during copy: {exc}"
            ) from exc
        if post_sig != pre_sig:
            raise FrozenModChangedError(
                f"Source files for '{store_key}' changed during copy; snapshot aborted."
            )

        digest = _compute_digest12(files_manifest)
        final_dir = key_dir / digest
        if _is_file_lp(final_dir / "meta.json"):
            try:
                existing = _load_valid_existing_version(final_dir, store_key, digest)
            except FrozenModError:
                existing = None
            if existing is not None:
                _rmtree_lp(partial_dir)
                return FreezeResult(
                    version=existing,
                    reused=True,
                    hardlinked_files=0,
                    copied_files=0,
                )
            # Damaged snapshot: replace it with the copy just made from the live mod.
            _rmtree_lp(final_dir)

        # Verify every manifest entry exists in .partial/content with expected size
        # right before writing metadata (protects against concurrent sweep during long copies).
        for rel, (expected_size, _expected_sha) in files_manifest.items():
            dst_file = partial_content.joinpath(*rel.split("/"))
            dst_lp = _long_path(dst_file)
            if not os.path.isfile(dst_lp):
                raise FrozenModError(f"Staged file missing before finalize: {rel}")
            if os.stat(dst_lp).st_size != expected_size:
                raise FrozenModError(f"Staged file size mismatch before finalize: {rel}")

        resolved_desc = _resolve_live_descriptor(
            base_descriptor, kind=kind, store_key=store_key, user_dir=user_dir
        )
        rendered_descriptor = _render_snapshot_descriptor(
            resolved_desc,
            kind=kind,
            store_key=store_key,
            store_root=plain_store_root,
            digest=digest,
            is_archive=is_archive,
            archive_name=archive_name,
        )
        captured_at = _utc_now_iso()
        meta: dict[str, Any] = {
            "store_key": store_key,
            "kind": kind,
            "digest": digest,
            "frozen_ref": f"{store_key}/{digest}",
            "mod_name": resolved_desc.name,
            "mod_version": resolved_desc.version or "",
            "supported_version": resolved_desc.supported_version or "",
            "captured_at": captured_at,
            "is_archive": is_archive,
            "archive_name": archive_name,
            "file_count": len(files_manifest),
            "total_bytes": total_bytes,
            "descriptor": rendered_descriptor,
        }
        _write_json_lp(partial_dir / "files.json", files_manifest)
        _write_json_lp(partial_dir / "meta.json", meta)

        try:
            rename_with_retry(Path(_long_path(partial_dir)), Path(_long_path(final_dir)))
        except FileExistsError:
            _rmtree_lp(partial_dir)
            existing = _load_valid_existing_version(final_dir, store_key, digest)
            if existing is not None:
                return FreezeResult(
                    version=existing,
                    reused=True,
                    hardlinked_files=0,
                    copied_files=0,
                )
            raise FrozenModError(f"Snapshot directory already exists without metadata: {final_dir}")

        version = _load_version_from_meta(final_dir)
        if version is None:
            raise FrozenModError(f"Failed to load newly written snapshot metadata: {final_dir}")
        return FreezeResult(
            version=version,
            reused=False,
            hardlinked_files=hardlinked_files,
            copied_files=copied_files,
        )
    except Exception:
        try:
            _rmtree_lp(partial_dir)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------- listing & disk accounting


def _walk_file_stats(content_dir: Path) -> list[tuple[int, int, int]]:
    """Return ``(st_dev, st_ino, st_size)`` for every file under ``content_dir``."""
    root_lp = _long_path(content_dir)
    if not os.path.isdir(root_lp):
        return []
    stats: list[tuple[int, int, int]] = []

    def _walk(dir_lp: str) -> None:
        try:
            with os.scandir(dir_lp) as it:
                for entry in it:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        _walk(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        try:
                            st = os.stat(entry.path, follow_symlinks=False)
                            stats.append((st.st_dev, st.st_ino, st.st_size))
                        except OSError:
                            continue
        except OSError:
            return

    _walk(root_lp)
    return stats


def list_frozen_versions(
    store_root: Path,
    *,
    ref_report: FrozenReferenceReport | None = None,
    sweep: bool = True,
) -> tuple[list[FrozenModVersion], int, int]:
    """List frozen snapshots and return ``(versions, total_uncompressed_bytes, total_unique_bytes)``."""
    del ref_report  # Reserved for caller convenience; refs remain separate from store metadata.
    plain_root = _plain_resolved(Path(store_root))
    if sweep:
        _sweep_store(plain_root)
    root_lp = _long_path(plain_root)
    if not os.path.isdir(root_lp):
        return [], 0, 0

    snapshot_dirs: list[Path] = []
    try:
        for key_entry in sorted(os.scandir(root_lp), key=lambda e: e.name):
            if not key_entry.is_dir(follow_symlinks=False):
                continue
            try:
                validate_store_key(key_entry.name)
            except ValueError:
                continue
            try:
                for snap_entry in sorted(os.scandir(key_entry.path), key=lambda e: e.name):
                    if not snap_entry.is_dir(follow_symlinks=False):
                        continue
                    if not DIGEST_RE.match(snap_entry.name):
                        continue
                    if os.path.isfile(os.path.join(snap_entry.path, "meta.json")):
                        snapshot_dirs.append(Path(snap_entry.path))
            except OSError:
                continue
    except OSError:
        return [], 0, 0

    versions: list[FrozenModVersion] = []
    seen_inodes: set[tuple[int, int]] = set()
    total_uncompressed_bytes = 0
    total_unique_bytes = 0

    for snap_dir in snapshot_dirs:
        version_unique = 0
        for dev, ino, size in _walk_file_stats(snap_dir / "content"):
            if ino == 0:
                version_unique += size
                total_unique_bytes += size
            else:
                inode_key = (dev, ino)
                if inode_key not in seen_inodes:
                    seen_inodes.add(inode_key)
                    version_unique += size
                    total_unique_bytes += size
        version = _load_version_from_meta(snap_dir, unique_bytes=version_unique)
        if version is None:
            continue
        versions.append(version)
        total_uncompressed_bytes += version.total_bytes

    versions.sort(key=lambda v: (v.store_key, v.captured_at, v.digest))
    return versions, total_uncompressed_bytes, total_unique_bytes


# ---------------------------------------------------------------- fail-closed 5-source reference counting


def _add_ref(
    refs: dict[str, set[str]],
    raw_ref: Any,
    source_label: str,
    file_path: Path,
) -> None:
    if raw_ref is None:
        return
    if not isinstance(raw_ref, str):
        raise FrozenModReferencedError(
            f"Malformed frozen_ref in {file_path}: expected string, got {type(raw_ref).__name__}."
        )
    try:
        validate_frozen_ref(raw_ref)
    except ValueError as exc:
        raise FrozenModReferencedError(f"Malformed frozen_ref in {file_path}: {exc}") from exc
    refs.setdefault(raw_ref, set()).add(source_label)


def _scan_playset_json(path: Path, source_label: str, refs: dict[str, set[str]]) -> None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise FrozenModReferencedError(
            f"Cannot read playset reference source {path}: {exc}"
        ) from exc
    if not isinstance(raw, dict):
        raise FrozenModReferencedError(
            f"Invalid playset JSON in {path}: root must be an object."
        )
    items = raw.get("items", [])
    if not isinstance(items, list):
        raise FrozenModReferencedError(
            f"Invalid playset JSON in {path}: 'items' must be a list."
        )
    for item in items:
        if not isinstance(item, dict):
            raise FrozenModReferencedError(
                f"Invalid playset JSON in {path}: every item must be an object."
            )
        if "frozen_ref" in item and item["frozen_ref"] is not None:
            _add_ref(refs, item["frozen_ref"], source_label, path)


def _scan_campaign_frozen_refs(
    raw_refs: Any,
    source_label: str,
    records_path: Path,
    refs: dict[str, set[str]],
) -> None:
    if raw_refs is None:
        return
    if isinstance(raw_refs, dict):
        for value in raw_refs.values():
            _add_ref(refs, value, source_label, records_path)
    elif isinstance(raw_refs, list):
        for value in raw_refs:
            _add_ref(refs, value, source_label, records_path)
    else:
        raise FrozenModReferencedError(
            f"Malformed 'frozen_refs' in {records_path} ({source_label})."
        )


def collect_frozen_references(
    data_root: Path,
    user_dir: Path | None = None,
) -> FrozenReferenceReport:
    """Collect all references to frozen mod versions across 5 sources, failing closed on any error."""
    root = Path(data_root)
    u_dir = Path(user_dir) if user_dir is not None else None
    refs: dict[str, set[str]] = {}

    # 1. All playsets/*.json directly on disk (do NOT use list_playsets()).
    playsets_dir = root / "playsets"
    if playsets_dir.is_dir():
        try:
            playset_files = sorted(playsets_dir.glob("*.json"))
        except OSError as exc:
            raise FrozenModReferencedError(f"Cannot list {playsets_dir}: {exc}") from exc
        for p_file in playset_files:
            if p_file.is_file():
                _scan_playset_json(p_file, f"playset:{p_file.stem}", refs)

    # 2. All playsets/.snapshots/<slug>/*.json
    snapshots_dir = playsets_dir / ".snapshots"
    if snapshots_dir.is_dir():
        try:
            snap_files = sorted(snapshots_dir.glob("*/*.json"))
        except OSError as exc:
            raise FrozenModReferencedError(f"Cannot list {snapshots_dir}: {exc}") from exc
        for s_file in snap_files:
            if s_file.is_file():
                slug = s_file.parent.name
                _scan_playset_json(s_file, f"snapshot:{slug}/{s_file.name}", refs)

    # 3. Recycle bin entries in BOTH configured and default backup folders.
    backup_settings = backups.load_settings(root)
    default_bdir = backups.default_backup_dir(root)
    configured_bdir, notice = backups.resolve_backup_dir(root, backup_settings, u_dir)
    custom_backup_raw = backup_settings.get("backup_dir")
    if isinstance(custom_backup_raw, str) and custom_backup_raw.strip() and notice is not None:
        raise FrozenModReferencedError(
            f"Cannot inspect configured backup folder '{custom_backup_raw}': {notice}"
        )

    backup_dirs: list[Path] = []
    seen_bdirs: set[str] = set()
    for candidate_bdir in (configured_bdir, default_bdir):
        key = os.path.normcase(os.path.abspath(str(candidate_bdir)))
        if key not in seen_bdirs:
            seen_bdirs.add(key)
            backup_dirs.append(candidate_bdir)

    for bdir in backup_dirs:
        recycle_root = bdir / backups.RECYCLE_DIRNAME
        if not recycle_root.is_dir():
            continue
        try:
            entries = sorted(recycle_root.iterdir(), key=lambda p: p.name)
        except OSError as exc:
            raise FrozenModReferencedError(f"Cannot list {recycle_root}: {exc}") from exc
        for entry in entries:
            if not entry.is_dir():
                continue
            rec_playsets = entry / "playsets"
            if not rec_playsets.is_dir():
                continue
            try:
                rec_files = sorted(rec_playsets.rglob("*.json"))
            except OSError as exc:
                raise FrozenModReferencedError(f"Cannot list {rec_playsets}: {exc}") from exc
            for r_file in rec_files:
                if r_file.is_file():
                    rel = r_file.relative_to(rec_playsets).as_posix()
                    _scan_playset_json(r_file, f"recycle-bin:{entry.name}/{rel}", refs)

    # 4. campaign_records.json via CampaignRecordStore.load(), then read raw frozen_refs.
    records_store = CampaignRecordStore(root)
    records_path = records_store.records_path
    loaded = records_store.load()
    if loaded.corrupt_path is not None:
        raise FrozenModReferencedError(
            f"Cannot read {records_path}: {'; '.join(loaded.warnings) or 'corrupt file'}"
        )
    if loaded.has_newer_schema:
        raise FrozenModReferencedError(
            f"Cannot read {records_path}: newer schema_version {loaded.schema_version}."
        )
    if loaded.warnings:
        raise FrozenModReferencedError(
            f"Malformed campaign records in {records_path}: {'; '.join(loaded.warnings)}"
        )
    if records_path.is_file():
        try:
            raw_records = json.loads(records_path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise FrozenModReferencedError(
                f"Cannot read {records_path}: {exc}"
            ) from exc
        if not isinstance(raw_records, dict):
            raise FrozenModReferencedError(
                f"Invalid JSON in {records_path}: root must be an object."
            )
        raw_last_applied = raw_records.get("last_applied")
        if isinstance(raw_last_applied, dict) and "frozen_refs" in raw_last_applied:
            _scan_campaign_frozen_refs(
                raw_last_applied["frozen_refs"],
                "campaign:last_applied",
                records_path,
                refs,
            )
        raw_campaigns = raw_records.get("campaigns")
        if isinstance(raw_campaigns, dict):
            for c_key, c_val in raw_campaigns.items():
                if isinstance(c_val, dict) and "frozen_refs" in c_val:
                    _scan_campaign_frozen_refs(
                        c_val["frozen_refs"],
                        f"campaign:{c_key}",
                        records_path,
                        refs,
                    )

    # 5. <user_dir>/dlc_load.json
    if u_dir is not None:
        dlc_path = u_dir / "dlc_load.json"
        if dlc_path.is_file():
            try:
                raw_dlc = json.loads(dlc_path.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeDecodeError, ValueError) as exc:
                raise FrozenModReferencedError(f"Cannot read {dlc_path}: {exc}") from exc
            if not isinstance(raw_dlc, dict):
                raise FrozenModReferencedError(
                    f"Invalid JSON in {dlc_path}: root must be an object."
                )
            enabled_mods = raw_dlc.get("enabled_mods", [])
            if not isinstance(enabled_mods, list):
                raise FrozenModReferencedError(
                    f"Invalid JSON in {dlc_path}: 'enabled_mods' must be a list."
                )
            for mod_id in enabled_mods:
                if not isinstance(mod_id, str):
                    raise FrozenModReferencedError(
                        f"Malformed mod id in {dlc_path}: {mod_id!r}"
                    )
                if mod_id.lower().startswith("mod/codex_frozen_"):
                    parsed = parse_frozen_descriptor_id(mod_id)
                    if parsed is None:
                        raise FrozenModReferencedError(
                            f"Malformed frozen descriptor id in {dlc_path}: {mod_id!r}"
                        )
                    _add_ref(refs, parsed[1], "dlc_load.json", dlc_path)

    return FrozenReferenceReport(
        references={ref: sorted(sources) for ref, sources in sorted(refs.items())}
    )


# ---------------------------------------------------------------- deletion & descriptor materialization


def delete_frozen_version(
    store_root: Path,
    store_key: str,
    digest: str,
    *,
    user_dir: Path | None,
    data_root: Path,
    blocked_apply: bool,
) -> None:
    """Safely delete an unreferenced frozen snapshot and its materialized descriptor."""
    validate_store_key(store_key)
    validate_digest(digest)

    if blocked_apply:
        raise FrozenModError(
            "Cannot delete a frozen mod version while a playset apply is blocked or incomplete."
        )

    report = collect_frozen_references(data_root, user_dir=user_dir)
    frozen_ref = f"{store_key}/{digest}"
    sources = report.references.get(frozen_ref)
    if sources:
        raise FrozenModReferencedError(
            f"Frozen mod version {frozen_ref} is still referenced by: {', '.join(sources)}"
        )

    # Order removal safely: (1) descriptor, (2) meta.json, (3) snapshot dir, (4) empty parent dir.
    if user_dir is not None:
        desc_path = Path(user_dir) / "mod" / frozen_descriptor_filename(store_key, digest)
        if desc_path.is_file():
            desc_path.unlink()

    plain_root = _plain_resolved(Path(store_root))
    key_dir = plain_root / store_key
    snapshot_dir = key_dir / digest
    meta_path = snapshot_dir / "meta.json"
    if _is_file_lp(meta_path):
        os.unlink(_long_path(meta_path))
    if _is_dir_lp(snapshot_dir):
        _rmtree_lp(snapshot_dir)
    if _is_dir_lp(key_dir):
        try:
            if not any(os.scandir(_long_path(key_dir))):
                os.rmdir(_long_path(key_dir))
        except OSError:
            pass


def materialize_frozen_descriptor(
    user_dir: Path,
    store_root: Path,
    store_key: str,
    digest: str,
) -> str:
    """Write ``<user_dir>/mod/codex_frozen_*.mod`` re-pointed to ``store_root`` and return its registry id."""
    validate_store_key(store_key)
    validate_digest(digest)
    plain_root = _plain_resolved(Path(store_root))
    snapshot_dir = plain_root / store_key / digest
    meta_path = snapshot_dir / "meta.json"
    if not _is_file_lp(meta_path):
        raise FrozenModError(f"Frozen snapshot not found: {store_key}/{digest}")
    try:
        meta = _read_json_lp(meta_path)
    except (OSError, ValueError) as exc:
        raise FrozenModError(f"Could not read metadata for {store_key}/{digest}: {exc}") from exc
    if not isinstance(meta, dict):
        raise FrozenModError(f"Invalid metadata for {store_key}/{digest}.")
    if not _snapshot_content_present(snapshot_dir, meta):
        raise FrozenModError(f"Frozen snapshot files missing: {store_key}/{digest}")
    raw_desc = str(meta.get("descriptor", ""))
    is_archive = bool(meta.get("is_archive", False))
    archive_name = meta.get("archive_name") if isinstance(meta.get("archive_name"), str) else None
    repointed = _repoint_frozen_descriptor(
        raw_desc,
        plain_root,
        store_key,
        digest,
        is_archive=is_archive,
        archive_name=archive_name,
    )
    filename = frozen_descriptor_filename(store_key, digest)
    dest = Path(user_dir) / "mod" / filename
    atomic_write_text(dest, repointed)
    return f"mod/{filename}"


def remove_unused_frozen_descriptors(
    user_dir: Path,
    keep_descriptor_ids: Sequence[str] | set[str] | frozenset[str],
) -> list[str]:
    """Remove unused Codex-written ``codex_frozen_*.mod`` descriptors from ``<user_dir>/mod/``.

    Only filenames accepted by ``parse_frozen_descriptor_id`` are touched.
    Snapshots in the frozen mod store are never deleted. Returns warning strings
    for any file that could not be removed.
    """
    mod_dir = Path(user_dir) / "mod"
    if not mod_dir.is_dir():
        return []
    keep_names = {Path(str(mid)).name.casefold() for mid in keep_descriptor_ids}
    warnings: list[str] = []
    try:
        entries = list(mod_dir.iterdir())
    except OSError as exc:
        return [
            f"Could not scan mod folder '{mod_dir}' to remove unused frozen descriptors: {exc}"
        ]
    for entry in sorted(entries, key=lambda p: p.name.casefold()):
        if not entry.is_file():
            continue
        if parse_frozen_descriptor_id(f"mod/{entry.name}") is None:
            continue
        if entry.name.casefold() in keep_names:
            continue
        try:
            entry.unlink()
        except OSError as exc:
            warnings.append(
                f"Could not remove unused frozen descriptor '{entry.name}': {exc}. "
                "The live version of that mod may not load in Stellaris."
            )
    return warnings


def load_frozen_descriptor(
    store_root: Path,
    store_key: str,
    digest: str,
    base_registry_id: str,
    *,
    compat_version: str | None = None,
) -> ModDescriptor:
    """Load and parse a frozen snapshot's descriptor re-pointed to ``store_root``."""
    validate_store_key(store_key)
    validate_digest(digest)
    plain_root = _plain_resolved(Path(store_root))
    snapshot_dir = plain_root / store_key / digest
    meta_path = snapshot_dir / "meta.json"
    if not _is_file_lp(meta_path):
        raise FrozenModError(f"Frozen snapshot not found: {store_key}/{digest}")
    try:
        meta = _read_json_lp(meta_path)
    except (OSError, ValueError) as exc:
        raise FrozenModError(f"Could not read metadata for {store_key}/{digest}: {exc}") from exc
    if not isinstance(meta, dict):
        raise FrozenModError(f"Invalid metadata for {store_key}/{digest}.")
    if not _snapshot_content_present(snapshot_dir, meta):
        raise FrozenModError(f"Frozen snapshot files missing: {store_key}/{digest}")
    raw_desc = str(meta.get("descriptor", ""))
    is_archive = bool(meta.get("is_archive", False))
    archive_name = meta.get("archive_name") if isinstance(meta.get("archive_name"), str) else None
    repointed = _repoint_frozen_descriptor(
        raw_desc,
        plain_root,
        store_key,
        digest,
        is_archive=is_archive,
        archive_name=archive_name,
    )
    return parse_descriptor_text(
        repointed,
        registry_id=base_registry_id,
        source_name=frozen_descriptor_filename(store_key, digest),
        compat_version=compat_version,
        check_targets_on_disk=True,
    )


def resolve_descriptors_for_playset(
    playset: Playset | None,
    live_descriptors: Mapping[str, ModDescriptor],
    store_root: Path,
    *,
    compat_version: str | None = None,
) -> tuple[dict[str, ModDescriptor], list[str]]:
    """Resolve effective descriptors for ``playset``, substituting frozen snapshots for pinned items.

    When a pinned item fails validation or its snapshot is missing or unreadable, it is
    removed from the returned map (never falling back to the live mod) and a warning
    string is returned.
    """
    resolved = dict(live_descriptors)
    if playset is None:
        return resolved, []
    warnings: list[str] = []
    for item in playset.items:
        if item.type != "mod" or not item.registry_id or not item.frozen_ref:
            continue
        reg_id = item.registry_id
        frozen_ref = item.frozen_ref
        try:
            store_key, digest = validate_frozen_ref(frozen_ref)
            expected_key = expected_store_key_for_registry_id(reg_id)
            if expected_key is None or store_key != expected_key:
                raise ValueError(
                    f"frozen_ref store key '{store_key}' does not match '{reg_id}' (expected '{expected_key}')"
                )
            frozen_desc = load_frozen_descriptor(
                store_root,
                store_key,
                digest,
                reg_id,
                compat_version=compat_version,
            )
        except (ValueError, FrozenModError, OSError) as exc:
            resolved.pop(reg_id, None)
            warnings.append(
                f"Frozen snapshot missing or invalid for {reg_id} ({frozen_ref}): {exc}"
            )
            continue
        resolved[reg_id] = frozen_desc
        warnings.extend(frozen_desc.parse_warnings)
    return resolved, warnings


# ---------------------------------------------------------------- Steam launch guard persistence


def load_skipped_frozen_items(data_root: Path) -> list[str]:
    """Load persisted skipped-frozen items from ``<data_root>/frozen_launch_guard.json``.

    Returns ``[]`` only when the file is absent. If the file exists but cannot be
    read or parsed, fails closed with a non-empty list so Steam launch stays blocked
    until Apply rewrites it.
    """
    guard_path = Path(data_root) / FROZEN_LAUNCH_GUARD_FILENAME
    if not guard_path.exists():
        return []
    try:
        raw = json.loads(guard_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return ["(unreadable frozen launch guard — re-run Apply to clear)"]
    if not isinstance(raw, dict):
        return ["(unreadable frozen launch guard — re-run Apply to clear)"]
    skipped = raw.get("skipped")
    if not isinstance(skipped, list) or not all(isinstance(entry, str) for entry in skipped):
        return ["(unreadable frozen launch guard — re-run Apply to clear)"]
    return list(skipped)


def save_skipped_frozen_items(data_root: Path, skipped: Sequence[str]) -> None:
    """Persist ``skipped`` atomically to ``<data_root>/frozen_launch_guard.json`` (or remove when empty)."""
    guard_path = Path(data_root) / FROZEN_LAUNCH_GUARD_FILENAME
    cleaned = [str(entry) for entry in skipped]
    if not cleaned:
        guard_path.unlink(missing_ok=True)
        return
    atomic_write_json(guard_path, {"skipped": cleaned})
