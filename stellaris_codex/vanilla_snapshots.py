"""Self-contained vanilla Stellaris version snapshot archives.

Pure-Python module (no FastAPI or ``stellaris_codex.api`` imports) that
captures compact, self-contained ``.zip`` archives under
``<data_root>/vanilla_snapshots/<snapshot_id>.zip`` matching the layout
consumed by ``stellaris_codex.validate.script_docs`` and
``stellaris_codex.validate.script_check``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import stellaris_codex
from stellaris_codex.env import read_game_version
from stellaris_codex.index.cache import (
    CACHE_VERSION,
    LayerManifest,
    parse_manifest_file_objects,
)
from stellaris_codex.model.types import GameVersionInfo
from stellaris_codex.validate.script_docs import _game_binary_mtime, load_script_docs

logger = logging.getLogger(__name__)

VANILLA_SNAPSHOTS_DIRNAME = "vanilla_snapshots"
SNAPSHOT_FORMAT_VERSION = 1
STALE_PARTIAL_SECONDS = 3600.0
RECENT_MODIFICATION_SECONDS = 120.0
MANIFEST_MEMBER = "manifest.json"
INDEX_MEMBER = "index.json"

_SNAPSHOT_ID_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)+(?:-[a-z0-9][a-z0-9_-]*)?\Z")
_VERSION_WITH_BUILD_RE = re.compile(r"v?(\d+(?:\.\d+)+)\s*\(([A-Za-z0-9_-]+)\)")
_VERSION_ONLY_RE = re.compile(r"v?(\d+(?:\.\d+)+)")

_NON_VFS_GAME_TOP_DIRS = frozenset(
    {
        "assets",
        "crash_reporter",
        "curated_save_games",
        "dlc",
        "dlc_metadata",
        "ebook",
        "licenses",
        "locales",
        "pdx_launcher",
        "pdx_online_assets",
        "plugins",
        "previewer_assets",
        "soundtrack",
        "tools",
        "tweakergui_assets",
        "wallpaper",
    }
)

SNAPSHOT_TEXT_EXTENSIONS = frozenset(
    {
        ".txt",
        ".yml",
        ".gui",
        ".gfx",
        ".asset",
        ".shader",
        ".fxh",
        ".sfx",
        ".csv",
        ".lua",
        ".json",
        ".xml",
        ".settings",
    }
)

_SKIP_DIR_NAMES = frozenset({"__macosx", "__pycache__"})
_SKIP_FILENAMES = frozenset({"thumbs.db", "desktop.ini"})

SnapshotStatus = Literal[
    "created",
    "upgraded_script_docs",
    "up_to_date",
    "awaiting_script_docs",
    "already_in_progress",
    "skipped_disabled",
    "skipped_no_game_dir",
    "skipped_unparseable_version",
    "skipped_game_running",
    "aborted_version_changed",
    "aborted_recent_modification",
    "failed",
]


@dataclass(frozen=True)
class SnapshotCaptureResult:
    """Outcome of a single ``VanillaSnapshotStore.ensure_snapshot`` call."""

    status: SnapshotStatus
    snapshot_id: str | None = None
    warnings: tuple[str, ...] = ()


def vanilla_snapshots_dir(data_root: Path) -> Path:
    """Return the vanilla snapshots directory inside ``data_root``."""
    return Path(data_root) / VANILLA_SNAPSHOTS_DIRNAME


def _iso_utc(ts: float | None = None) -> str:
    """Format a UTC timestamp as ``YYYY-MM-DDTHH:MM:SSZ``."""
    if ts is None:
        dt = datetime.now(timezone.utc)
    else:
        dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def derive_build_id(info: GameVersionInfo | None) -> str | None:
    """Extract the lower-cased parenthesized build ID from ``info.version``, if present."""
    if info is None or not info.version:
        return None
    match = _VERSION_WITH_BUILD_RE.search(info.version)
    if match is None:
        return None
    return match.group(2).lower()


def derive_snapshot_id(info: GameVersionInfo | None) -> str | None:
    """Derive a validated snapshot identifier from ``GameVersionInfo``."""
    if info is None:
        return None
    candidate: str | None = None
    if info.version:
        match = _VERSION_WITH_BUILD_RE.search(info.version)
        if match is not None:
            candidate = f"{match.group(1)}-{match.group(2).lower()}"
    if candidate is None:
        fallback_source = info.raw_version or info.version
        if fallback_source:
            match = _VERSION_ONLY_RE.search(fallback_source)
            if match is not None:
                candidate = match.group(1)
    if candidate is None or _SNAPSHOT_ID_RE.match(candidate) is None:
        return None
    return candidate


def validate_snapshot_key(snapshot_id: str) -> str:
    """Validate and return ``snapshot_id``, raising ``ValueError`` if invalid."""
    if not isinstance(snapshot_id, str) or _SNAPSHOT_ID_RE.match(snapshot_id) is None:
        raise ValueError(f"Invalid snapshot id: {snapshot_id!r}")
    return snapshot_id


def is_english_vanilla_localisation(norm_relpath: str) -> bool:
    """Return True if a normalised ``localisation/`` path is an English ``.yml`` file."""
    norm = norm_relpath.replace("\\", "/").lstrip("/").lower()
    if not norm.endswith(".yml"):
        return False
    parts = norm.split("/")
    if len(parts) < 2 or parts[0] != "localisation":
        return False
    base = parts[-1]
    if "_l_english" in base:
        return True
    if "_l_" in base:
        return False
    return len(parts) >= 3 and parts[1] in ("english", "replace")


def classify_game_relpath(norm_relpath: str) -> Literal["skip", "text", "binary"]:
    """Classify a normalised relative path under ``<game_dir>``."""
    norm = norm_relpath.replace("\\", "/").lstrip("/").lower()
    if not norm:
        return "skip"
    if "/" not in norm:
        return "text" if norm == "launcher-settings.json" else "skip"
    parts = norm.split("/")
    if any(part.startswith(".") or part in _SKIP_DIR_NAMES for part in parts):
        return "skip"
    if parts[-1] in _SKIP_FILENAMES:
        return "skip"
    if parts[0] in _NON_VFS_GAME_TOP_DIRS:
        return "skip"
    suffix = os.path.splitext(parts[-1])[1]
    if parts[0] == "localisation" and suffix == ".yml":
        if not is_english_vanilla_localisation(norm):
            return "skip"
    if suffix in SNAPSHOT_TEXT_EXTENSIONS:
        return "text"
    return "binary"


def _replace_with_retry(
    src: Path, dst: Path, *, attempts: int = 5, delay: float = 0.05
) -> None:
    """Atomically replace ``dst`` with ``src``, retrying transient Windows sharing locks."""
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt + 1 >= attempts:
                raise
            time.sleep(delay)


def _unlink_with_retry(
    path: Path, *, attempts: int = 5, delay: float = 0.05
) -> None:
    """Delete ``path``, retrying transient Windows sharing locks."""
    for attempt in range(attempts):
        try:
            path.unlink()
            return
        except PermissionError:
            if attempt + 1 >= attempts:
                raise
            time.sleep(delay)


def _cleanup_stale_partials(snapshots_dir: Path, *, now: float | None = None) -> None:
    """Remove ``*.partial`` files older than ``STALE_PARTIAL_SECONDS``."""
    if not snapshots_dir.is_dir():
        return
    current = time.time() if now is None else now
    try:
        entries = list(os.scandir(snapshots_dir))
    except OSError:
        return
    for entry in entries:
        if not entry.name.endswith(".partial"):
            continue
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            st = entry.stat(follow_symlinks=False)
            if current - st.st_mtime > STALE_PARTIAL_SECONDS:
                Path(entry.path).unlink(missing_ok=True)
        except OSError:
            continue


def _check_fresh_script_docs(
    user_dir: Path | None, game_dir: Path
) -> tuple[bool, float | None, str | None, dict[str, bytes]]:
    """Verify and read fresh ``script_documentation/{effects,triggers,scopes}.log``."""
    game_binary_mtime = _game_binary_mtime(game_dir)
    if game_binary_mtime is None or user_dir is None:
        return (False, None, None, {})

    docs_dir = Path(user_dir) / "logs" / "script_documentation"
    effects_path = docs_dir / "effects.log"
    triggers_path = docs_dir / "triggers.log"
    scopes_path = docs_dir / "scopes.log"

    try:
        effects_mtime_before = effects_path.stat().st_mtime
        triggers_mtime_before = triggers_path.stat().st_mtime
    except OSError:
        return (False, game_binary_mtime, None, {})

    min_doc_mtime = min(effects_mtime_before, triggers_mtime_before)
    if min_doc_mtime < game_binary_mtime:
        return (False, game_binary_mtime, None, {})

    if load_script_docs(user_dir=user_dir, game_dir=game_dir) is None:
        return (False, game_binary_mtime, None, {})

    members: dict[str, bytes] = {}
    try:
        members["script_documentation/effects.log"] = effects_path.read_bytes()
        members["script_documentation/triggers.log"] = triggers_path.read_bytes()
    except OSError:
        return (False, game_binary_mtime, None, {})

    try:
        if scopes_path.is_file():
            members["script_documentation/scopes.log"] = scopes_path.read_bytes()
    except OSError:
        pass

    try:
        effects_mtime_after = effects_path.stat().st_mtime
        triggers_mtime_after = triggers_path.stat().st_mtime
    except OSError:
        return (False, game_binary_mtime, None, {})

    if (
        effects_mtime_after != effects_mtime_before
        or triggers_mtime_after != triggers_mtime_before
    ):
        return (False, game_binary_mtime, None, {})

    return (True, game_binary_mtime, _iso_utc(min_doc_mtime), members)


def _is_valid_manifest(manifest: Any, expected_id: str) -> bool:
    """Return True if ``manifest`` has the minimal valid snapshot manifest schema."""
    if not isinstance(manifest, dict):
        return False
    captured_at = manifest.get("captured_at")
    if not isinstance(captured_at, str) or not captured_at:
        return False
    if manifest.get("snapshot_id") != expected_id:
        return False
    if not isinstance(manifest.get("script_docs_included"), bool):
        return False
    return True


def _read_zip_manifest(zip_path: Path, expected_id: str) -> dict[str, Any] | None:
    """Read and validate ``manifest.json`` from ``zip_path``, or return None."""
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            raw = zf.read(MANIFEST_MEMBER)
        data = json.loads(raw.decode("utf-8-sig"))
    except (OSError, zipfile.BadZipFile, RuntimeError, KeyError, ValueError):
        return None
    if not _is_valid_manifest(data, expected_id):
        return None
    return data


def _iter_game_files(
    game_dir: Path,
) -> tuple[list[tuple[str, str, Path, os.stat_result]], int, list[str]]:
    """Iteratively walk ``game_dir`` skipping symlinks and non-VFS entries.

    Returns ``(entries, skipped_count, warnings)`` where ``entries`` are sorted
    ``(norm_relpath, display_relpath, full_path, stat_result)`` tuples.
    """
    results: list[tuple[str, str, Path, os.stat_result]] = []
    skipped_count = 0
    scan_warnings: list[str] = []
    stack: list[tuple[Path, str]] = [(game_dir, "")]
    while stack:
        current_dir, rel_prefix = stack.pop()
        try:
            with os.scandir(current_dir) as it:
                entries = list(it)
        except OSError as exc:
            skipped_count += 1
            label = rel_prefix or "."
            scan_warnings.append(f"Could not list {label}: {exc}")
            continue
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                is_dir = entry.is_dir(follow_symlinks=False)
                is_file = entry.is_file(follow_symlinks=False)
            except OSError:
                continue
            display_rel = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
            norm_rel = display_rel.lower()
            if is_dir:
                if not rel_prefix and norm_rel in _NON_VFS_GAME_TOP_DIRS:
                    continue
                if entry.name.startswith(".") or norm_rel.split("/")[-1] in _SKIP_DIR_NAMES:
                    continue
                stack.append((Path(entry.path), display_rel))
                continue
            if not is_file:
                continue
            if classify_game_relpath(norm_rel) == "skip":
                continue
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError as exc:
                skipped_count += 1
                scan_warnings.append(f"Skipped unreadable file {display_rel}: {exc}")
                continue
            results.append((norm_rel, display_rel, Path(entry.path), st))
    results.sort(key=lambda item: item[0])
    return results, skipped_count, scan_warnings


def _serialize_objects(objects: tuple[Any, ...]) -> list[dict[str, Any]]:
    return [
        {
            "object_id": obj.object_id,
            "kind": obj.kind,
            "normalized_hash": obj.normalized_hash,
        }
        for obj in objects
    ]


class VanillaSnapshotStore:
    """Thread-safe manager for ``<data_root>/vanilla_snapshots/*.zip`` archives."""

    def __init__(self, data_root: Path, *, read_only: bool = False) -> None:
        self.data_root = Path(data_root)
        self.snapshots_dir = vanilla_snapshots_dir(self.data_root)
        self.read_only = bool(read_only)
        self._capture_lock = threading.Lock()
        self._io_lock = threading.Lock()
        self._capturing: bool = False
        self.last_status: str | None = None
        self.last_warnings: list[str] = []

    def is_capturing(self) -> bool:
        """Return True while a snapshot capture or upgrade is actively running."""
        return self._capturing

    def list_vanilla_snapshots(
        self, *, current_snapshot_id: str | None = None
    ) -> list[dict[str, Any]]:
        """List valid snapshots sorted newest ``(captured_at, snapshot_id)`` first."""
        if not self.snapshots_dir.is_dir():
            return []
        items: list[dict[str, Any]] = []
        with self._io_lock:
            try:
                candidates = sorted(self.snapshots_dir.glob("*.zip"))
            except OSError:
                return []
            for path in candidates:
                snapshot_id = path.stem
                if _SNAPSHOT_ID_RE.match(snapshot_id) is None:
                    continue
                try:
                    zip_size = path.stat().st_size
                except OSError:
                    logger.warning("Failed to stat vanilla snapshot %s", path.name)
                    continue
                manifest = _read_zip_manifest(path, snapshot_id)
                if manifest is None:
                    logger.warning(
                        "Skipping invalid or corrupt vanilla snapshot %s", path.name
                    )
                    continue
                items.append(
                    {
                        "snapshot_id": snapshot_id,
                        "filename": path.name,
                        "game_version": str(manifest.get("game_version") or snapshot_id),
                        "raw_version": str(manifest.get("raw_version") or ""),
                        "build_id": manifest.get("build_id"),
                        "mods_compatibility_version": str(
                            manifest.get("mods_compatibility_version") or ""
                        ),
                        "captured_at": str(manifest["captured_at"]),
                        "updated_at": str(
                            manifest.get("updated_at") or manifest["captured_at"]
                        ),
                        "size": zip_size,
                        "text_file_count": int(manifest.get("text_file_count") or 0),
                        "binary_file_count": int(manifest.get("binary_file_count") or 0),
                        "object_count": int(manifest.get("object_count") or 0),
                        "script_docs_included": bool(manifest["script_docs_included"]),
                        "is_current": (
                            current_snapshot_id is not None
                            and snapshot_id == current_snapshot_id
                        ),
                    }
                )
        items.sort(
            key=lambda item: (item["captured_at"], item["snapshot_id"]),
            reverse=True,
        )
        return items

    def ensure_snapshot(
        self,
        game_dir: Path | None,
        user_dir: Path | None = None,
        *,
        vanilla_manifest: LayerManifest | None = None,
        paradox_status_fn: Callable[[], dict[str, Any]] | None = None,
    ) -> SnapshotCaptureResult:
        """Capture or upgrade the vanilla snapshot for the currently installed build."""
        if self.read_only:
            self.last_status = "skipped_disabled"
            self.last_warnings = []
            return SnapshotCaptureResult(status="skipped_disabled")

        if game_dir is None or not Path(game_dir).is_dir():
            self.last_status = "skipped_no_game_dir"
            self.last_warnings = []
            return SnapshotCaptureResult(status="skipped_no_game_dir")

        game_path = Path(game_dir)
        version_before = read_game_version(game_path)
        snapshot_id = derive_snapshot_id(version_before)
        if version_before is None or snapshot_id is None:
            self.last_status = "skipped_unparseable_version"
            self.last_warnings = []
            return SnapshotCaptureResult(status="skipped_unparseable_version")

        if not self._capture_lock.acquire(blocking=False):
            return SnapshotCaptureResult(
                status="already_in_progress", snapshot_id=snapshot_id
            )

        self._capturing = True
        partial_path: Path | None = None
        finished_cleanly = False
        warnings: list[str] = []
        try:
            if paradox_status_fn is not None and bool(
                paradox_status_fn().get("stellaris_running")
            ):
                self.last_status = "skipped_game_running"
                self.last_warnings = []
                finished_cleanly = True
                return SnapshotCaptureResult(
                    status="skipped_game_running", snapshot_id=snapshot_id
                )

            target_zip = self.snapshots_dir / f"{snapshot_id}.zip"
            upgrading = False
            original_captured_at: str | None = None

            with self._io_lock:
                existing_manifest = (
                    _read_zip_manifest(target_zip, snapshot_id)
                    if target_zip.is_file()
                    else None
                )

            if existing_manifest is not None:
                if existing_manifest["script_docs_included"] is True:
                    self.last_status = "up_to_date"
                    self.last_warnings = []
                    finished_cleanly = True
                    return SnapshotCaptureResult(
                        status="up_to_date", snapshot_id=snapshot_id
                    )
                docs_ok, _, _, _ = _check_fresh_script_docs(user_dir, game_path)
                if not docs_ok:
                    self.last_status = "awaiting_script_docs"
                    self.last_warnings = []
                    finished_cleanly = True
                    return SnapshotCaptureResult(
                        status="awaiting_script_docs", snapshot_id=snapshot_id
                    )
                upgrading = True
                original_captured_at = str(existing_manifest["captured_at"])

            self.snapshots_dir.mkdir(parents=True, exist_ok=True)
            _cleanup_stale_partials(self.snapshots_dir)

            partial_path = self.snapshots_dir / f"{snapshot_id}.{uuid4().hex}.zip.partial"
            text_files: dict[str, dict[str, Any]] = {}
            binary_files: dict[str, dict[str, Any]] = {}
            text_bytes_total = 0
            binary_bytes_total = 0
            object_count = 0
            skipped_file_count = 0
            newest_mtime = 0.0

            can_reuse_manifest = (
                vanilla_manifest is not None
                and vanilla_manifest.cache_version == CACHE_VERSION
            )

            game_entries, scan_skipped, scan_warnings = _iter_game_files(game_path)
            skipped_file_count += scan_skipped
            warnings.extend(scan_warnings)
            with zipfile.ZipFile(
                partial_path, "w", compression=zipfile.ZIP_DEFLATED
            ) as zf:
                for norm_rel, display_rel, full_path, st in game_entries:
                    if st.st_mtime > newest_mtime:
                        newest_mtime = st.st_mtime
                    kind = classify_game_relpath(norm_rel)
                    if kind == "binary":
                        binary_files[norm_rel] = {
                            "display_path": display_rel,
                            "size": st.st_size,
                        }
                        binary_bytes_total += st.st_size
                        continue
                    if kind != "text":
                        continue

                    try:
                        raw = full_path.read_bytes()
                    except OSError as exc:
                        skipped_file_count += 1
                        warnings.append(f"Skipped unreadable file {display_rel}: {exc}")
                        continue

                    sha256_hex = hashlib.sha256(raw).hexdigest()
                    cached_entry = (
                        vanilla_manifest.files.get(norm_rel)
                        if can_reuse_manifest and vanilla_manifest is not None
                        else None
                    )
                    if (
                        cached_entry is not None
                        and cached_entry.size == st.st_size
                        and cached_entry.mtime_ns == st.st_mtime_ns
                    ):
                        objs = cached_entry.objects
                    else:
                        objs, _parse_warnings = parse_manifest_file_objects(raw, norm_rel)

                    zf.writestr(f"game/{display_rel}", raw)
                    text_files[norm_rel] = {
                        "display_path": display_rel,
                        "size": len(raw),
                        "sha256": sha256_hex,
                        "objects": _serialize_objects(objs),
                    }
                    text_bytes_total += len(raw)
                    object_count += len(objs)

                # Mid-update checks before embedding script docs or committing.
                version_after = read_game_version(game_path)
                if version_after != version_before:
                    self.last_status = "aborted_version_changed"
                    self.last_warnings = list(warnings)
                    finished_cleanly = True
                    return SnapshotCaptureResult(
                        status="aborted_version_changed",
                        snapshot_id=snapshot_id,
                        warnings=tuple(warnings),
                    )

                now_ts = time.time()
                if (
                    newest_mtime > 0.0
                    and 0.0 <= (now_ts - newest_mtime) < RECENT_MODIFICATION_SECONDS
                ):
                    self.last_status = "aborted_recent_modification"
                    self.last_warnings = list(warnings)
                    finished_cleanly = True
                    return SnapshotCaptureResult(
                        status="aborted_recent_modification",
                        snapshot_id=snapshot_id,
                        warnings=tuple(warnings),
                    )

                game_running_now = paradox_status_fn is not None and bool(
                    paradox_status_fn().get("stellaris_running")
                )
                if game_running_now:
                    docs_included = False
                    docs_written_at = None
                    docs_binary_mtime = _game_binary_mtime(game_path)
                    doc_members: dict[str, bytes] = {}
                else:
                    (
                        docs_included,
                        docs_binary_mtime,
                        docs_written_at,
                        doc_members,
                    ) = _check_fresh_script_docs(user_dir, game_path)

                if upgrading and not docs_included:
                    status_out: SnapshotStatus = (
                        "skipped_game_running"
                        if game_running_now
                        else "awaiting_script_docs"
                    )
                    self.last_status = status_out
                    self.last_warnings = list(warnings)
                    finished_cleanly = True
                    return SnapshotCaptureResult(
                        status=status_out,
                        snapshot_id=snapshot_id,
                        warnings=tuple(warnings),
                    )

                for member_name, member_bytes in sorted(doc_members.items()):
                    zf.writestr(member_name, member_bytes)

                now_iso = _iso_utc(now_ts)
                captured_at = original_captured_at or now_iso
                index_payload: dict[str, Any] = {
                    "format_version": SNAPSHOT_FORMAT_VERSION,
                    "snapshot_id": snapshot_id,
                    "cache_version": CACHE_VERSION,
                    "text_files": text_files,
                    "binary_files": binary_files,
                }
                manifest_payload: dict[str, Any] = {
                    "format_version": SNAPSHOT_FORMAT_VERSION,
                    "codex_version": stellaris_codex.__version__,
                    "snapshot_id": snapshot_id,
                    "game_version": version_before.version or version_before.raw_version,
                    "raw_version": version_before.raw_version,
                    "build_id": derive_build_id(version_before),
                    "mods_compatibility_version": version_before.mods_compatibility_version,
                    "captured_at": captured_at,
                    "updated_at": now_iso,
                    "text_file_count": len(text_files),
                    "text_bytes": text_bytes_total,
                    "binary_file_count": len(binary_files),
                    "binary_bytes": binary_bytes_total,
                    "object_count": object_count,
                    "script_docs_included": docs_included,
                    "script_docs_written_at": docs_written_at,
                    "script_docs_game_binary_mtime": docs_binary_mtime,
                    "skipped_file_count": skipped_file_count,
                    "warnings": list(warnings),
                }
                zf.writestr(INDEX_MEMBER, json.dumps(index_payload, separators=(",", ":")))
                zf.writestr(
                    MANIFEST_MEMBER, json.dumps(manifest_payload, separators=(",", ":"))
                )

            # Verify archive integrity before replacing the destination.
            with zipfile.ZipFile(partial_path, "r") as zf:
                manifest_check = json.loads(zf.read(MANIFEST_MEMBER).decode("utf-8"))
                json.loads(zf.read(INDEX_MEMBER).decode("utf-8"))
                if not _is_valid_manifest(manifest_check, snapshot_id):
                    raise ValueError("Snapshot manifest failed self-verification")
                bad_member = zf.testzip()
                if bad_member is not None:
                    raise zipfile.BadZipFile(
                        f"Snapshot archive failed CRC check on {bad_member}"
                    )

            with self._io_lock:
                _replace_with_retry(partial_path, target_zip)
                partial_path = None

            final_status: SnapshotStatus = (
                "upgraded_script_docs" if upgrading else "created"
            )
            self.last_status = final_status
            self.last_warnings = list(warnings)
            finished_cleanly = True
            return SnapshotCaptureResult(
                status=final_status,
                snapshot_id=snapshot_id,
                warnings=tuple(warnings),
            )
        finally:
            if partial_path is not None:
                try:
                    partial_path.unlink(missing_ok=True)
                except OSError:
                    pass
            if not finished_cleanly:
                self.last_status = "failed"
                self.last_warnings = list(warnings)
            self._capturing = False
            self._capture_lock.release()

    def read_snapshot_index(self, snapshot_id: str) -> dict[str, Any]:
        """Read and validate ``index.json`` from the snapshot archive for ``snapshot_id``."""
        key = validate_snapshot_key(snapshot_id)
        target = self.snapshots_dir / f"{key}.zip"
        with self._io_lock:
            if not target.is_file():
                raise FileNotFoundError(f"Vanilla snapshot not found: {key}")
            try:
                with zipfile.ZipFile(target, "r") as zf:
                    raw = zf.read(INDEX_MEMBER)
                data = json.loads(raw.decode("utf-8-sig"))
            except (
                zipfile.BadZipFile,
                RuntimeError,
                KeyError,
                UnicodeDecodeError,
                json.JSONDecodeError,
            ) as exc:
                raise ValueError(
                    f"Corrupt vanilla snapshot index for {key}: {exc}"
                ) from exc
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("text_files"), dict)
            or not isinstance(data.get("binary_files"), dict)
        ):
            raise ValueError(f"Malformed vanilla snapshot index schema for {key}")
        return data

    def read_snapshot_text(
        self,
        snapshot_id: str,
        norm_relpath: str,
        *,
        max_bytes: int = 2_000_000,
    ) -> tuple[str, bool]:
        """Read a ``game/<relpath>`` text member from ``snapshot_id`` without parsing ``index.json``."""
        key = validate_snapshot_key(snapshot_id)
        norm = norm_relpath.replace("\\", "/").lstrip("/").lower()
        target_member_norm = f"game/{norm}"
        target = self.snapshots_dir / f"{key}.zip"
        with self._io_lock:
            if not target.is_file():
                raise FileNotFoundError(f"Vanilla snapshot not found: {key}")
            with zipfile.ZipFile(target, "r") as zf:
                member = next(
                    (
                        name
                        for name in zf.namelist()
                        if name.replace("\\", "/").lstrip("/").lower()
                        == target_member_norm
                    ),
                    None,
                )
                if member is None:
                    raise FileNotFoundError(
                        f"Snapshot member not found in {key}: {norm}"
                    )
                with zf.open(member, "r") as fh:
                    raw = fh.read(max_bytes + 1)
        truncated = len(raw) > max_bytes
        if truncated:
            raw = raw[:max_bytes]
        return raw.decode("utf-8-sig", errors="replace"), truncated

    def delete_snapshot(self, snapshot_id: str) -> None:
        """Delete the snapshot archive for ``snapshot_id``."""
        if self.read_only:
            raise PermissionError("Cannot delete vanilla snapshots in read-only mode")
        key = validate_snapshot_key(snapshot_id)
        if self.is_capturing():
            raise RuntimeError("already_capturing")
        if not self._capture_lock.acquire(blocking=False):
            raise RuntimeError("already_capturing")
        try:
            target = self.snapshots_dir / f"{key}.zip"
            with self._io_lock:
                if not target.is_file():
                    raise FileNotFoundError(f"Vanilla snapshot not found: {key}")
                _unlink_with_retry(target)
        finally:
            self._capture_lock.release()
