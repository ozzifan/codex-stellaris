"""Standalone single-mod fork engine.

Creates true-copy independent forks of Steam Workshop mods (loose directories,
``.zip``/``.bin`` archives, and frozen snapshots) with safe slug validation,
archive traversal/symlink rejection, stale staging cleanup, descriptor
generation, and fresh upstream timestamp helpers.

This module intentionally has zero FastAPI/HTTP imports.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import threading
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from stellaris_codex.formats.descriptor import parse_descriptor_text
from stellaris_codex.formats.vdf import parse_vdf
from stellaris_codex.formats.workshop_sync import _format_mod_descriptor, _normalize_zip_entry_name
from stellaris_codex.frozen_mods import (
    STALE_PARTIAL_SECONDS,
    _collect_source_files,
    _copy_and_hash_lp,
    _long_path,
    _rmtree_lp,
    _stat_signature,
    _strip_long_prefix,
)
from stellaris_codex.model.types import ModDescriptor
from stellaris_codex.patch.materializer import FilenameSelectionError, _validate_safe_relpath
from stellaris_codex.playsets.store import validate_slug
from stellaris_codex.utils import atomic_write_text, rename_with_retry, slugify_name

__all__ = [
    "MAX_FORK_SLUG_LENGTH",
    "ForkConflictError",
    "ForkValidationError",
    "check_fork_free_space",
    "commit_fork_folder",
    "parse_iso_utc_epoch",
    "read_fresh_acf_timestamps",
    "read_source_descriptor_text",
    "resolve_fork_slug",
    "stage_fork_folder",
    "sweep_stale_fork_partials",
    "write_fork_descriptor",
]

MAX_FORK_SLUG_LENGTH = 64
_COPY_CHUNK_SIZE = 1 << 20
_FORK_PARTIAL_PREFIX = ".codex_fork_"
_FORK_PARTIAL_SUFFIX = ".partial"
_FORK_PARTIAL_RE = re.compile(r"^\.codex_fork_[A-Za-z0-9_-]+\.partial\Z")
_RESERVED_PREFIXES = ("ugc_", "codex_patch_", "codex_frozen_")
_WINDOWS_RESERVED_SLUGS = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)

_ACTIVE_FORK_PARTIALS_LOCK = threading.Lock()
_ACTIVE_FORK_PARTIALS: set[str] = set()


def _partial_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(_strip_long_prefix(Path(path))))


class ForkValidationError(ValueError):
    """Raised when fork inputs, slugs, archive entries, or disk checks fail validation."""


class ForkConflictError(RuntimeError):
    """Raised when the target fork folder or descriptor already exists."""


def _decode_descriptor_bytes(raw_bytes: bytes) -> str:
    try:
        return raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw_bytes.decode("utf-8", errors="replace")


def _validate_fork_slug_value(slug: str) -> str:
    try:
        valid = validate_slug(slug)
    except ValueError as exc:
        raise ForkValidationError(f"Invalid fork slug {slug!r}: {exc}") from exc
    if len(valid) > MAX_FORK_SLUG_LENGTH:
        raise ForkValidationError(
            f"Fork slug {valid!r} exceeds maximum length of {MAX_FORK_SLUG_LENGTH} characters."
        )
    lower = valid.lower()
    for prefix in _RESERVED_PREFIXES:
        if lower.startswith(prefix):
            raise ForkValidationError(
                f"Fork slug {valid!r} cannot start with reserved prefix {prefix!r}."
            )
    stem = lower.split(".", 1)[0]
    if stem in _WINDOWS_RESERVED_SLUGS:
        raise ForkValidationError(
            f"Fork slug {valid!r} uses a reserved Windows device name."
        )
    return valid


def resolve_fork_slug(
    name: str,
    workshop_id: str,
    requested_slug: str | None,
    mod_dir: Path,
) -> str:
    """Resolve and validate the destination slug for a new fork under ``mod_dir``."""
    fallback_slug = f"fork-{workshop_id}"
    if requested_slug is not None and requested_slug.strip() != "":
        candidate = _validate_fork_slug_value(requested_slug.strip())
    else:
        derived = slugify_name(name, fallback="")
        if not derived or derived == "codex-item":
            candidate = fallback_slug
        else:
            candidate = derived[:MAX_FORK_SLUG_LENGTH].rstrip("-_")
            if not candidate:
                candidate = fallback_slug[:MAX_FORK_SLUG_LENGTH]
            elif candidate.lower().split(".", 1)[0] in _WINDOWS_RESERVED_SLUGS:
                candidate = fallback_slug[:MAX_FORK_SLUG_LENGTH]
        candidate = _validate_fork_slug_value(candidate)

    folder_path = Path(mod_dir) / candidate
    desc_path = Path(mod_dir) / f"{candidate}.mod"
    has_folder = os.path.exists(_long_path(folder_path))
    has_desc = os.path.exists(_long_path(desc_path))
    if has_folder and not has_desc:
        raise ForkConflictError(
            f"Fork folder '{candidate}' already exists in {mod_dir} without a matching "
            f"'{candidate}.mod' descriptor."
        )
    if has_desc and not has_folder:
        raise ForkConflictError(
            f"Fork descriptor '{candidate}.mod' already exists in {mod_dir}."
        )
    if has_folder and has_desc:
        raise ForkConflictError(
            f"Fork '{candidate}' already exists in {mod_dir}."
        )
    return candidate


def sweep_stale_fork_partials(mod_dir: Path, *, now: float | None = None) -> list[Path]:
    """Remove ``.codex_fork_*.partial`` directories older than ``STALE_PARTIAL_SECONDS``."""
    dir_lp = _long_path(mod_dir)
    if not os.path.isdir(dir_lp):
        return []
    ts = time.time() if now is None else now
    removed: list[Path] = []
    try:
        entries = list(os.scandir(dir_lp))
    except OSError:
        return []
    for entry in entries:
        if not _FORK_PARTIAL_RE.match(entry.name):
            continue
        entry_path = Path(entry.path)
        with _ACTIVE_FORK_PARTIALS_LOCK:
            if _partial_key(entry_path) in _ACTIVE_FORK_PARTIALS:
                continue
        try:
            if not entry.is_dir(follow_symlinks=False):
                continue
            age = ts - entry.stat(follow_symlinks=False).st_mtime
        except OSError:
            continue
        if age >= STALE_PARTIAL_SECONDS:
            _rmtree_lp(entry_path)
            removed.append(Path(_strip_long_prefix(entry_path)))
    return removed


def read_source_descriptor_text(
    source_path: Path,
    *,
    is_archive: bool,
    live_ugc_path: Path | None = None,
) -> str:
    """Read raw descriptor text from a loose folder, inside an archive, or a fallback ``ugc_*.mod``."""
    src = Path(source_path)
    if is_archive:
        try:
            with zipfile.ZipFile(_long_path(src), "r") as zf:
                desc_info = next(
                    (
                        info
                        for info in zf.infolist()
                        if not info.is_dir()
                        and _normalize_zip_entry_name(info.filename).lower() == "descriptor.mod"
                    ),
                    None,
                )
                if desc_info is None:
                    raise ForkValidationError(
                        f"Archive {src} does not contain a descriptor.mod file."
                    )
                if stat.S_ISLNK(desc_info.external_attr >> 16):
                    raise ForkValidationError(
                        f"Refusing to read symlink descriptor.mod inside archive {src}."
                    )
                raw = zf.read(desc_info)
        except ForkValidationError:
            raise
        except (zipfile.BadZipFile, OSError, RuntimeError, EOFError) as exc:
            raise ForkValidationError(f"Failed to read archive descriptor from {src}: {exc}") from exc
        return _decode_descriptor_bytes(raw)

    inner_desc = src / "descriptor.mod"
    if os.path.isfile(_long_path(inner_desc)):
        try:
            with open(_long_path(inner_desc), "rb") as fh:
                return _decode_descriptor_bytes(fh.read())
        except OSError as exc:
            raise ForkValidationError(f"Failed to read descriptor {inner_desc}: {exc}") from exc

    if live_ugc_path is not None and os.path.isfile(_long_path(live_ugc_path)):
        try:
            with open(_long_path(live_ugc_path), "rb") as fh:
                return _decode_descriptor_bytes(fh.read())
        except OSError as exc:
            raise ForkValidationError(f"Failed to read descriptor {live_ugc_path}: {exc}") from exc

    raise ForkValidationError(f"Could not locate descriptor.mod for {src}.")


def _estimate_fork_bytes(source_path: Path, *, is_archive: bool) -> int:
    src = Path(source_path)
    if is_archive:
        try:
            with zipfile.ZipFile(_long_path(src), "r") as zf:
                return sum(info.file_size for info in zf.infolist() if not info.is_dir())
        except (zipfile.BadZipFile, OSError, RuntimeError, EOFError) as exc:
            raise ForkValidationError(f"Failed to inspect archive {src}: {exc}") from exc

    total = 0
    for _rel, file_path in _collect_source_files(src, is_archive=False):
        try:
            total += os.stat(_long_path(file_path)).st_size
        except OSError:
            continue
    return total


def _existing_usage_probe(target: Path) -> Path:
    cur = Path(target)
    while not cur.exists() and cur != cur.parent:
        cur = cur.parent
    return cur


def check_fork_free_space(source_path: Path, mod_dir: Path, *, is_archive: bool) -> int:
    """Verify sufficient free space exists for a full true copy of ``source_path``."""
    required = _estimate_fork_bytes(source_path, is_archive=is_archive)
    probe = _existing_usage_probe(mod_dir)
    try:
        free = shutil.disk_usage(probe).free
    except OSError as exc:
        raise ForkValidationError(f"Could not check free disk space in {probe}: {exc}") from exc
    if required > free:
        raise ForkValidationError(
            f"Not enough free disk space in {probe}: need {required} bytes, only {free} bytes available."
        )
    return required


def stage_fork_folder(
    source_path: Path,
    mod_dir: Path,
    slug: str,
    *,
    is_archive: bool,
    parsed_descriptor: ModDescriptor,
    fork_name: str | None = None,
    check_source_unchanged: bool = True,
) -> tuple[Path, str]:
    """Copy a Workshop mod or archive into a ``.codex_fork_*.partial`` staging directory.

    Always performs a true copy (never hard-links). For archives, validates every
    member path with ``_validate_safe_relpath`` and rejects symlink entries.
    Returns ``(partial_dir, rendered_descriptor_text)``.
    """
    src = Path(source_path)
    dst_root = Path(mod_dir)
    os.makedirs(_long_path(dst_root), exist_ok=True)
    partial_dir = dst_root / f"{_FORK_PARTIAL_PREFIX}{slug}_{uuid.uuid4().hex[:8]}{_FORK_PARTIAL_SUFFIX}"
    partial_key = _partial_key(partial_dir)
    with _ACTIVE_FORK_PARTIALS_LOCK:
        _ACTIVE_FORK_PARTIALS.add(partial_key)
    try:
        os.mkdir(_long_path(partial_dir))
    except Exception:
        with _ACTIVE_FORK_PARTIALS_LOCK:
            _ACTIVE_FORK_PARTIALS.discard(partial_key)
        raise

    try:
        if is_archive:
            pre_sig = _stat_signature([(src.name, src)]) if check_source_unchanged else None
            try:
                with zipfile.ZipFile(_long_path(src), "r") as zf:
                    for info in zf.infolist():
                        if stat.S_ISLNK(info.external_attr >> 16):
                            raise ForkValidationError(
                                f"Refusing to extract symlink entry from archive: {info.filename!r}"
                            )
                        raw_name = info.filename.replace("\\", "/")
                        if info.is_dir():
                            stripped = raw_name.rstrip("/")
                            if stripped:
                                try:
                                    _validate_safe_relpath(stripped)
                                except FilenameSelectionError as exc:
                                    raise ForkValidationError(str(exc)) from exc
                            continue
                        try:
                            safe_rel = _validate_safe_relpath(raw_name)
                        except FilenameSelectionError as exc:
                            raise ForkValidationError(str(exc)) from exc
                        out_file = partial_dir.joinpath(*safe_rel.split("/"))
                        out_lp = _long_path(out_file)
                        os.makedirs(os.path.dirname(out_lp), exist_ok=True)
                        with zf.open(info, "r") as rfh, open(out_lp, "wb") as wfh:
                            for chunk in iter(lambda: rfh.read(_COPY_CHUNK_SIZE), b""):
                                wfh.write(chunk)
            except ForkValidationError:
                raise
            except (zipfile.BadZipFile, OSError, RuntimeError, EOFError) as exc:
                raise ForkValidationError(f"Failed to extract archive {src}: {exc}") from exc

            if check_source_unchanged and pre_sig is not None:
                try:
                    post_sig = _stat_signature([(src.name, src)])
                except OSError as exc:
                    raise ForkValidationError(
                        f"Source archive changed or vanished while copying: {exc}"
                    ) from exc
                if post_sig != pre_sig:
                    raise ForkValidationError("Source archive changed while copying.")
        else:
            source_files = _collect_source_files(src, is_archive=False)
            pre_sig = _stat_signature(source_files) if check_source_unchanged else None
            for rel, src_file in source_files:
                try:
                    safe_rel = _validate_safe_relpath(rel)
                except FilenameSelectionError as exc:
                    raise ForkValidationError(str(exc)) from exc
                out_file = partial_dir.joinpath(*safe_rel.split("/"))
                _copy_and_hash_lp(src_file, out_file)

            if check_source_unchanged and pre_sig is not None:
                try:
                    post_files = _collect_source_files(src, is_archive=False)
                    post_sig = _stat_signature(post_files)
                except OSError as exc:
                    raise ForkValidationError(
                        f"Source folder changed or vanished while copying: {exc}"
                    ) from exc
                if post_sig != pre_sig:
                    raise ForkValidationError("Source mod folder changed while copying.")

        resolved_name = (
            fork_name.strip()
            if fork_name is not None and fork_name.strip()
            else f"{parsed_descriptor.name} (Fork)"
        )
        rendered_inner = _format_mod_descriptor(
            parsed_descriptor,
            resolved_name,
            desired_path=None,
            desired_archive=None,
            remote_file_id=None,
        )
        inner_desc_lp = _long_path(partial_dir / "descriptor.mod")
        with open(inner_desc_lp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(rendered_inner)
        return partial_dir, rendered_inner
    except Exception:
        _rmtree_lp(partial_dir)
        raise
    finally:
        with _ACTIVE_FORK_PARTIALS_LOCK:
            _ACTIVE_FORK_PARTIALS.discard(partial_key)


def commit_fork_folder(partial_dir: Path, target_dir: Path) -> None:
    """Atomically rename a staged fork directory into its final location."""
    rename_with_retry(Path(partial_dir), Path(target_dir))


def write_fork_descriptor(
    user_dir: Path,
    slug: str,
    rendered_descriptor: str,
    target_dir: Path,
) -> Path:
    """Write ``<user_dir>/mod/<slug>.mod`` with plain POSIX ``path=`` and no ``remote_file_id``."""
    plain_target = _strip_long_prefix(Path(target_dir))
    parsed = parse_descriptor_text(
        rendered_descriptor,
        registry_id=f"mod/{slug}.mod",
        source_name=f"{slug}.mod",
        check_targets_on_disk=False,
    )
    outer_text = _format_mod_descriptor(
        parsed,
        parsed.name,
        desired_path=plain_target,
        desired_archive=None,
        remote_file_id=None,
    )
    desc_path = Path(user_dir) / "mod" / f"{slug}.mod"
    atomic_write_text(desc_path, outer_text)
    return desc_path


def _resolve_acf_path(path_or_workshop_dir: Path | None) -> Path | None:
    if path_or_workshop_dir is None:
        return None
    candidate = Path(path_or_workshop_dir)
    if candidate.is_file():
        return candidate
    if candidate.is_dir():
        direct = candidate / "appworkshop_281990.acf"
        if direct.is_file():
            return direct
        parent_two = candidate.parent.parent / "appworkshop_281990.acf"
        if parent_two.is_file():
            return parent_two
    return None


def read_fresh_acf_timestamps(
    workshop_dir_or_acf: Path | None,
) -> tuple[dict[str, int], dict[str, int]]:
    """Parse ``appworkshop_281990.acf`` fresh and return ``(installed_times, latest_times)``."""
    acf_path = _resolve_acf_path(workshop_dir_or_acf)
    installed_times: dict[str, int] = {}
    latest_times: dict[str, int] = {}
    if acf_path is None:
        return installed_times, latest_times
    try:
        parsed = parse_vdf(acf_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return installed_times, latest_times
    root = parsed.get("AppWorkshop") or {}
    if not isinstance(root, dict):
        return installed_times, latest_times
    installed = root.get("WorkshopItemsInstalled") or {}
    if isinstance(installed, dict):
        for wid, info in installed.items():
            if isinstance(info, dict) and info.get("timeupdated") is not None:
                try:
                    installed_times[str(wid)] = int(info["timeupdated"])
                except (TypeError, ValueError):
                    pass
    details = root.get("WorkshopItemDetails") or {}
    if isinstance(details, dict):
        for wid, info in details.items():
            if isinstance(info, dict):
                raw_ts = info.get("latest_timeupdated") or info.get("timeupdated")
                if raw_ts is not None:
                    try:
                        latest_times[str(wid)] = int(raw_ts)
                    except (TypeError, ValueError):
                        pass
    return installed_times, latest_times


def parse_iso_utc_epoch(iso_str: str | None) -> int | None:
    """Parse an ISO-8601 UTC timestamp string into integer epoch seconds."""
    if not isinstance(iso_str, str):
        return None
    cleaned = iso_str.strip()
    if not cleaned:
        return None
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())
