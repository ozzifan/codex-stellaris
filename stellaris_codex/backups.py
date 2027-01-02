"""Automatic and manual backups of the Paradox launcher files and Codex's own data.

Backups go in one folder outside the Stellaris user folder (by default ``<data_root>/backups``):
a ``<UTC stamp>_first-run`` folder made once on first start, ``<UTC stamp>_manual`` folders made by
**Back up now**, and a ``recycle-bin`` folder for deleted playsets. Nothing here writes to the
Stellaris user folder; see ``docs/specs/2026-12-29-backups-design.md``.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from stellaris_codex import __version__
from stellaris_codex.playsets.store import validate_slug
from stellaris_codex.utils import atomic_write_json, atomic_write_text, rename_with_retry

logger = logging.getLogger(__name__)

SETTINGS_FILENAME = "backup_settings.json"
BACKUPS_DIRNAME = "backups"
WORKSHOP_STORE_DIRNAME = "workshop_sync"
RECYCLE_DIRNAME = "recycle-bin"
MANIFEST_FILENAME = "manifest.json"
README_FILENAME = "README.txt"
ENTRY_FILENAME = "entry.json"
FORMAT_VERSION = 1
REASONS = ("first-run", "manual")

_STAMP = r"\d{8}T\d{12}Z"
_BACKUP_NAME_RE = re.compile(rf"^(?P<stamp>{_STAMP})_(?P<reason>first-run|manual)(?:-\d+)?$")
_RECYCLE_NAME_RE = re.compile(rf"^(?P<stamp>{_STAMP})_(?P<slug>[a-z0-9][a-z0-9_-]*)$")
_PARTIAL_SUFFIX = ".partial"
_STALE_PARTIAL_SECONDS = 3600.0
_SQLITE_ATTEMPTS = 3
_SQLITE_RETRY_DELAY = 1.0
_CODEX_FILES = ("mod_records.json", "campaign_records.json")
_OPTIONAL_CODEX_FILES = ("tracked_patches.json",)


class BackupError(Exception):
    """A backup, or a recycle-bin step, could not be completed."""


class BackupLocationError(ValueError):
    """A chosen backup folder can't be used."""


# ---------------------------------------------------------------- settings and folders


def utc_stamp(now: datetime | None = None) -> str:
    """Return a sortable UTC stamp with microseconds and no ``:``, e.g. ``20261229T101500123456Z``."""
    return (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%S%fZ")


def _stamp_to_iso(stamp: str) -> str:
    try:
        dt = datetime.strptime(stamp, "%Y%m%dT%H%M%S%fZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return ""
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def default_backup_dir(data_root: Path) -> Path:
    return Path(data_root) / BACKUPS_DIRNAME


def workshop_store_dir(data_root: Path) -> Path:
    """Workshop sync's own rotating backup store, which always stays in the data folder."""
    return default_backup_dir(data_root) / WORKSHOP_STORE_DIRNAME


def settings_path(data_root: Path) -> Path:
    return Path(data_root) / SETTINGS_FILENAME


def load_settings(data_root: Path) -> dict[str, Any]:
    path = settings_path(data_root)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("Could not read %s; using default backup settings.", path)
        return {}
    return data if isinstance(data, dict) else {}


def save_settings(data_root: Path, settings: dict[str, Any]) -> None:
    atomic_write_json(settings_path(data_root), settings)


_SETTINGS_LOCK = threading.Lock()


def update_settings(data_root: Path, change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    """Load, change and save the settings file under one lock, so concurrent requests don't lose a key."""
    with _SETTINGS_LOCK:
        settings = load_settings(data_root)
        change(settings)
        save_settings(data_root, settings)
        return settings


_FIRST_RUN_OUTCOMES: dict[str, dict[str, Any]] = {}


def first_run_outcome(data_root: Path) -> dict[str, Any] | None:
    """What the first-run check did when this process started, for the Backups window."""
    return _FIRST_RUN_OUTCOMES.get(_norm(Path(data_root)))


def _expand_percent_vars(text: str) -> str:
    return re.sub(r"%([^%]+)%", lambda m: os.environ.get(m.group(1), m.group(0)), text)


def normalize_location(raw: str) -> Path:
    """Turn a typed or pasted folder path into an absolute Path, or raise BackupLocationError."""
    text = (raw or "").strip()
    while len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    if not text:
        raise BackupLocationError("Enter the full path of a folder.")
    text = os.path.expanduser(os.path.expandvars(_expand_percent_vars(text)))
    path = Path(text)
    if not path.is_absolute():
        raise BackupLocationError(
            f"'{raw.strip()}' is not a full path. Enter one that starts at a drive or the top folder, "
            "for example D:\\Backups\\Codex or /home/you/codex-backups."
        )
    return Path(os.path.normpath(path))


def _norm(path: Path) -> str:
    try:
        resolved = Path(path).resolve(strict=False)
    except OSError:
        resolved = Path(os.path.abspath(path))
    return os.path.normcase(str(resolved)).rstrip("\\/")


def same_folder(a: Path, b: Path) -> bool:
    """True when both paths name one folder, whatever the letter case, relative form or symlinks."""
    return _norm(a) == _norm(b)


def _is_within(child: Path, parent: Path) -> bool:
    c, p = _norm(child), _norm(parent)
    return c == p or c.startswith(p + os.sep) or c.startswith(p + "/")


def check_location_rules(path: Path, *, data_root: Path, user_dir: Path | None) -> None:
    """Refuse folders that would share a home with the originals or Workshop sync's store."""
    if user_dir is not None and _is_within(path, user_dir):
        raise BackupLocationError(
            f"{path} is inside the Stellaris user folder ({user_dir}). Backups there could be lost "
            "with the originals, so choose a folder outside it."
        )
    cache = Path(data_root) / ".stellariscodex_cache"
    if _is_within(path, cache):
        raise BackupLocationError(
            f"{path} is inside Codex's cache folder ({cache}), which can be cleared. Choose a different folder."
        )
    playsets = Path(data_root) / "playsets"
    if _is_within(path, playsets):
        raise BackupLocationError(
            f"{path} is inside Codex's playsets folder ({playsets}), which every backup copies. "
            "Choose a different folder."
        )
    store = workshop_store_dir(data_root)
    if _is_within(path, store):
        raise BackupLocationError(
            f"{path} overlaps Workshop sync's own backup store ({store}), which deletes old folders "
            "by itself. Choose a different folder."
        )


def probe_writable(path: Path) -> None:
    """Create `path` if needed and write then delete a small file in it."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".codex-write-test-{uuid.uuid4().hex[:8]}"
        probe.write_bytes(b"ok")
        probe.unlink()
    except OSError as exc:
        raise BackupLocationError(f"Codex can't write to {path}: {exc}") from exc


def validate_location(raw: str, *, data_root: Path, user_dir: Path | None) -> Path:
    path = normalize_location(raw)
    check_location_rules(path, data_root=data_root, user_dir=user_dir)
    probe_writable(path)
    return path


def resolve_backup_dir(
    data_root: Path, settings: dict[str, Any], user_dir: Path | None
) -> tuple[Path, str | None]:
    """Return the folder to use now and, if the saved choice can't be used, a notice explaining why."""
    default = default_backup_dir(data_root)
    custom = settings.get("backup_dir")
    if not isinstance(custom, str) or not custom.strip():
        return default, None
    path = Path(custom)
    try:
        check_location_rules(path, data_root=data_root, user_dir=user_dir)
        path.mkdir(parents=True, exist_ok=True)
        if not os.access(path, os.W_OK):
            raise BackupLocationError(f"Codex can't write to {path}.")
    except (BackupLocationError, OSError) as exc:
        return default, (
            f"The chosen backup folder can't be used right now ({exc}), so backups go to {default} "
            "until it is available again."
        )
    return path, None


# ---------------------------------------------------------------- copying


def _sqlite_ro_uri(path: Path) -> str:
    posix = quote(Path(path).absolute().as_posix(), safe="/:")
    if posix.startswith("//"):  # UNC: an empty authority, then the //server/share path
        posix = "//" + posix
    return f"file:{posix}?mode=ro"


def copy_sqlite_readonly(src: Path, dst: Path) -> None:
    """Copy a live SQLite database with the online backup API, opening the source read-only."""
    last_exc: sqlite3.Error | None = None
    for attempt in range(_SQLITE_ATTEMPTS):
        dst.unlink(missing_ok=True)
        try:
            with closing(sqlite3.connect(_sqlite_ro_uri(src), uri=True, timeout=5.0)) as src_con:
                with closing(sqlite3.connect(dst)) as dst_con:
                    src_con.backup(dst_con)
            return
        except sqlite3.Error as exc:
            last_exc = exc
            dst.unlink(missing_ok=True)
            if attempt + 1 < _SQLITE_ATTEMPTS:
                time.sleep(_SQLITE_RETRY_DELAY)
    raise BackupError(f"Could not copy {src.name}: {last_exc}")


def _ignore_temp_files(_dir: str, names: list[str]) -> set[str]:
    return {n for n in names if n.endswith(".tmp")}


def _copytree(src: Path, dst: Path) -> None:
    shutil.copytree(src, dst, ignore=_ignore_temp_files, copy_function=shutil.copy2)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _iter_files(root: Path) -> Iterator[Path]:
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            yield path


def _folder_size(root: Path) -> int:
    total = 0
    for path in _iter_files(root):
        try:
            total += path.stat().st_size
        except OSError:
            pass
    return total


def _claim_folder(parent: Path, base: str) -> tuple[str, Path]:  # returns (name, partial folder)
    """Reserve `<parent>/<base>.partial` (or a `-N` suffix of it) with an exclusive mkdir."""
    parent.mkdir(parents=True, exist_ok=True)
    for n in range(1, 1000):
        name = base if n == 1 else f"{base}-{n}"
        if (parent / name).exists():
            continue
        partial = parent / f"{name}{_PARTIAL_SUFFIX}"
        try:
            partial.mkdir(exist_ok=False)
        except FileExistsError:
            continue
        return name, partial
    raise BackupError(f"Could not find a free folder name for {base} in {parent}.")


def _finish_folder(parent: Path, base: str, name: str, partial: Path) -> tuple[str, Path]:
    """Rename a filled `.partial` folder into place, picking a suffix if the name was taken meanwhile."""
    candidates = [name, *(f"{base}-{n}" for n in range(2, 1000))]
    for candidate in candidates:
        final = parent / candidate
        if final.exists():
            continue
        try:
            rename_with_retry(partial, final)
        except FileExistsError:
            continue
        except OSError:
            if final.exists():
                continue
            raise
        return candidate, final
    raise BackupError(f"Could not find a free folder name for {name} in {parent}.")


def cleanup_partials(parent: Path, *, recycle: bool = False, now: float | None = None) -> list[Path]:
    """Remove stale `.partial` folders Codex left behind. Only names Codex generates are touched."""
    pattern = _RECYCLE_NAME_RE if recycle else _BACKUP_NAME_RE
    removed: list[Path] = []
    if not parent.is_dir():
        return removed
    cutoff = (now if now is not None else time.time()) - _STALE_PARTIAL_SECONDS
    for child in parent.iterdir():
        name = child.name
        if not name.endswith(_PARTIAL_SUFFIX) or not child.is_dir() or child.is_symlink():
            continue
        stem = name[: -len(_PARTIAL_SUFFIX)]
        if not pattern.match(stem):
            continue
        try:
            if child.stat().st_mtime > cutoff:
                continue  # possibly another Codex process still filling it
        except OSError:
            continue
        shutil.rmtree(child, ignore_errors=True)
        removed.append(child)
    return removed


# ---------------------------------------------------------------- backups


_README_TEMPLATE = """Codex: Stellaris backup
=======================

Made: {created} (UTC)
Reason: {reason}
Codex version: {version}

What is in this folder
----------------------
stellaris-user/   copies of files from your Stellaris user folder:
                  {user_dir}
codex/            copies of Codex's own data from:
                  {data_root}
manifest.json     every file's size and SHA-256 checksum

Note: Full backups exclude frozen_mods/ (frozen mod snapshots are stored
separately under <data_root>/frozen_mods/ or the configured frozen mods folder).

How to restore by hand
----------------------
First close Codex: Stellaris, the Paradox Launcher and Stellaris.

Launcher files:
  1. In your Stellaris user folder, delete launcher-v2.sqlite-wal and
     launcher-v2.sqlite-shm if they are there. A leftover -wal file next to a
     restored database can damage it or undo the restore.
  2. Copy stellaris-user/launcher-v2.sqlite and stellaris-user/dlc_load.json
     back into the Stellaris user folder, replacing the files there.

Mod descriptors:
  Copy any .mod files you want from stellaris-user/mod/ back into the mod
  folder inside your Stellaris user folder.

A Codex playset:
  1. Copy codex/playsets/<name>.json back into the playsets folder of Codex's
     data folder. Keep the same file name: the name is also stored inside the
     file, and a renamed file will not load correctly.
  2. Only do this if no playset with that name is there now.
  3. If you want its history, conflict decisions and error baselines too, also copy
     codex/playsets/.snapshots/<name>/, codex/playsets/.triage/<name>.json and
     codex/playsets/.error_baselines/<name>.json to the same places. Codex gives
     a triage or error baseline file to whichever playset has that name.
"""


def _write_readme(folder: Path, *, created: str, reason: str, user_dir: Path | None, data_root: Path) -> None:
    atomic_write_text(
        folder / README_FILENAME,
        _README_TEMPLATE.format(
            created=created,
            reason=reason,
            version=__version__,
            user_dir=user_dir if user_dir is not None else "(not found)",
            data_root=data_root,
        ),
    )


def make_backup(
    *,
    data_root: Path,
    user_dir: Path | None,
    backup_dir: Path,
    reason: str,
    codex_lock: AbstractContextManager[Any] | None = None,
) -> dict[str, Any]:
    """Make one complete backup folder and return its description.

    `codex_lock` is held only while Codex's own files are copied (on Windows a playset save fails while
    another handle has the file open). The launcher database is copied after it is released.
    """
    if reason not in REASONS:
        raise ValueError(f"Unknown backup reason: {reason!r}")
    data_root = Path(data_root)
    now = datetime.now(timezone.utc)
    stamp = utc_stamp(now)
    created = now.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    base = f"{stamp}_{reason}"
    name, partial = _claim_folder(Path(backup_dir), base)
    missing: list[str] = []
    warnings: list[str] = []
    try:
        codex_dst = partial / "codex"
        codex_dst.mkdir()
        with codex_lock if codex_lock is not None else contextlib.nullcontext():
            playsets = data_root / "playsets"
            if playsets.is_dir():
                _copytree(playsets, codex_dst / "playsets")
            else:
                missing.append("codex/playsets/")
            for filename in _CODEX_FILES:
                src = data_root / filename
                if src.is_file():
                    shutil.copy2(src, codex_dst / filename)
                else:
                    missing.append(f"codex/{filename}")
            for filename in _OPTIONAL_CODEX_FILES:
                src = data_root / filename
                if src.is_file():
                    shutil.copy2(src, codex_dst / filename)
            tracked_dir = data_root / "tracked_patches"
            if tracked_dir.is_dir():
                _copytree(tracked_dir, codex_dst / "tracked_patches")

        user_dst = partial / "stellaris-user"
        user_dst.mkdir()
        if user_dir is None or not Path(user_dir).is_dir():
            missing.append("stellaris-user/ (no Stellaris user folder was found)")
        else:
            user_dir = Path(user_dir)
            db = user_dir / "launcher-v2.sqlite"
            if db.is_file():
                # The one file this backup exists to protect: if it is there but can't be copied, fail
                # the whole backup so the first run is retried and Back up now reports why.
                copy_sqlite_readonly(db, user_dst / db.name)
            else:
                missing.append("stellaris-user/launcher-v2.sqlite")
            dlc = user_dir / "dlc_load.json"
            if dlc.is_file():
                shutil.copy2(dlc, user_dst / dlc.name)
            else:
                missing.append("stellaris-user/dlc_load.json")
            mod_dir = user_dir / "mod"
            if mod_dir.is_dir():
                descriptors = sorted(p for p in mod_dir.glob("*.mod") if p.is_file())
                if descriptors:
                    (user_dst / "mod").mkdir()
                    for desc in descriptors:
                        try:
                            shutil.copy2(desc, user_dst / "mod" / desc.name)
                        except OSError as exc:
                            warnings.append(f"Could not copy mod/{desc.name}: {exc}")

        _write_readme(partial, created=created, reason=reason, user_dir=user_dir, data_root=data_root)
        files = [
            {
                "path": path.relative_to(partial).as_posix(),
                "size": path.stat().st_size,
                "sha256": _sha256(path),
            }
            for path in _iter_files(partial)
        ]
        manifest = {
            "format_version": FORMAT_VERSION,
            "codex_version": __version__,
            "reason": reason,
            "created_at": created,
            "sources": {
                "stellaris_user_dir": str(user_dir) if user_dir is not None else None,
                "data_root": str(data_root),
            },
            "files": files,
            "missing": missing,
            "warnings": warnings,
        }
        atomic_write_json(partial / MANIFEST_FILENAME, manifest)
        name, final = _finish_folder(Path(backup_dir), base, name, partial)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    return {
        "name": name,
        "path": str(final),
        "reason": reason,
        "created_at": created,
        "size": sum(f["size"] for f in files),
        "missing": missing,
        "warnings": warnings,
    }


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def list_backups(backup_dir: Path) -> list[dict[str, Any]]:
    """List finished backups in `backup_dir`, newest first."""
    backup_dir = Path(backup_dir)
    if not backup_dir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for child in backup_dir.iterdir():
        match = _BACKUP_NAME_RE.match(child.name)
        if not match or not child.is_dir() or child.is_symlink():
            continue
        manifest = _read_json(child / MANIFEST_FILENAME) or {}
        out.append(
            {
                "name": child.name,
                "path": str(child),
                "reason": match.group("reason"),
                "created_at": _stamp_to_iso(match.group("stamp")),
                "size": _folder_size(child),
                "missing": [str(m) for m in manifest.get("missing", []) if isinstance(m, str)],
                "warnings": [str(w) for w in manifest.get("warnings", []) if isinstance(w, str)],
                "complete": bool(manifest),
            }
        )
    out.sort(key=lambda b: b["name"], reverse=True)
    return out


def first_backup_missing(settings: dict[str, Any], backups: list[dict[str, Any]]) -> bool:
    """True when the first-run backup is gone and no other backup is known.

    The last manual backup counts even when it sits in another folder: earlier backups stay where
    they were when the backup folder is changed.
    """
    if backups:
        return False
    record = settings.get("first_run_backup")
    if not isinstance(record, dict) or not isinstance(record.get("path"), str):
        return False
    manual = settings.get("last_manual_backup")
    known = [record["path"]]
    if isinstance(manual, dict) and isinstance(manual.get("path"), str) and manual["path"]:
        known.append(manual["path"])
    return not any(Path(path).is_dir() for path in known)


def run_first_run_backup(*, data_root: Path, user_dir: Path | None) -> dict[str, Any]:
    """Make the one automatic backup if none has ever been recorded. Never raises.

    Once a first-run backup is recorded this returns without touching the backup folder, so a saved
    folder on an unreachable network share can't slow every start. The outcome is kept for the
    Backups window (`first_run_outcome`).
    """
    data_root = Path(data_root)
    outcome = _first_run(data_root, user_dir)
    _FIRST_RUN_OUTCOMES[_norm(data_root)] = outcome
    return outcome


def _first_run(data_root: Path, user_dir: Path | None) -> dict[str, Any]:
    try:
        record = load_settings(data_root).get("first_run_backup")
        if isinstance(record, dict) and record.get("path"):
            return {"status": "already-recorded", "path": record.get("path")}
        settings = load_settings(data_root)
        backup_dir, notice = resolve_backup_dir(data_root, settings, user_dir)
        if notice:
            logger.warning(notice)
        cleanup_partials(backup_dir)
        cleanup_partials(backup_dir / RECYCLE_DIRNAME, recycle=True)
        existing = [b for b in list_backups(backup_dir) if b["reason"] == "first-run"]
        if existing:
            oldest = existing[-1]
            entry = {"created_at": oldest["created_at"], "path": oldest["path"]}
            update_settings(data_root, lambda st: st.__setitem__("first_run_backup", entry))
            return {"status": "found-existing", "path": oldest["path"]}
        if user_dir is None or not Path(user_dir).is_dir():
            return {"status": "skipped-no-user-dir", "path": None}
        info = make_backup(data_root=data_root, user_dir=user_dir, backup_dir=backup_dir, reason="first-run")
        entry = {"created_at": info["created_at"], "path": info["path"]}
        update_settings(data_root, lambda st: st.__setitem__("first_run_backup", entry))
        logger.info("Made the first-run backup in %s", info["path"])
        for warning in info["warnings"]:
            logger.warning("First-run backup: %s", warning)
        return {"status": "made", "path": info["path"], "warnings": info["warnings"]}
    except Exception as exc:  # a backup must never stop Codex from starting
        logger.warning("Could not make the first-run backup: %s", exc, exc_info=True)
        return {"status": "failed", "path": None, "error": str(exc)}


# ---------------------------------------------------------------- recycle bin


def recycle_dir(backup_dir: Path) -> Path:
    return Path(backup_dir) / RECYCLE_DIRNAME


def recycle_playset(
    *, playsets_dir: Path, slug: str, backup_dir: Path, name: str, mod_count: int
) -> dict[str, Any]:
    """Copy a playset, its snapshots and its triage file into the recycle bin. Raises on failure."""
    slug = validate_slug(slug)
    playsets_dir = Path(playsets_dir)
    src_json = playsets_dir / f"{slug}.json"
    if not src_json.is_file():
        raise BackupError(f"Playset file not found: {src_json}")
    bin_dir = recycle_dir(backup_dir)
    now = datetime.now(timezone.utc)
    base = f"{utc_stamp(now)}_{slug}"
    entry_name, partial = _claim_folder(bin_dir, base)
    try:
        dst = partial / "playsets"
        dst.mkdir()
        shutil.copy2(src_json, dst / src_json.name)
        snaps = playsets_dir / ".snapshots" / slug
        if snaps.is_dir():
            _copytree(snaps, dst / ".snapshots" / slug)
        triage = playsets_dir / ".triage" / f"{slug}.json"
        if triage.is_file():
            (dst / ".triage").mkdir()
            shutil.copy2(triage, dst / ".triage" / triage.name)
        err_baseline = playsets_dir / ".error_baselines" / f"{slug}.json"
        if err_baseline.is_file():
            (dst / ".error_baselines").mkdir()
            shutil.copy2(err_baseline, dst / ".error_baselines" / err_baseline.name)
        atomic_write_json(
            partial / ENTRY_FILENAME,
            {
                "format_version": FORMAT_VERSION,
                "codex_version": __version__,
                "slug": slug,
                "name": name,
                "mod_count": mod_count,
                "deleted_at": now.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            },
        )
        entry_name, final = _finish_folder(bin_dir, base, entry_name, partial)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    return {"name": entry_name, "path": str(final)}


def list_recycle_bin(backup_dir: Path) -> list[dict[str, Any]]:
    bin_dir = recycle_dir(backup_dir)
    if not bin_dir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for child in bin_dir.iterdir():
        match = _RECYCLE_NAME_RE.match(child.name)
        if not match or not child.is_dir() or child.is_symlink():
            continue
        entry = _read_json(child / ENTRY_FILENAME) or {}
        out.append(
            {
                "name": child.name,
                "path": str(child),
                "slug": str(entry.get("slug") or match.group("slug")),
                "playset_name": str(entry.get("name") or entry.get("slug") or match.group("slug")),
                "mod_count": entry.get("mod_count") if isinstance(entry.get("mod_count"), int) else None,
                "deleted_at": str(entry.get("deleted_at") or _stamp_to_iso(match.group("stamp"))),
                "size": _folder_size(child),
            }
        )
    out.sort(key=lambda e: e["name"], reverse=True)
    return out


def _remove_entry_dir(bin_dir: Path, path: Path) -> None:
    if path.is_symlink() or not path.is_dir() or _norm(path.parent) != _norm(bin_dir):
        raise BackupError(f"Refusing to delete {path}: it is not a recycle-bin entry.")
    shutil.rmtree(path)


def delete_recycle_entry(backup_dir: Path, entry: str) -> None:
    """Delete one recycle-bin entry forever. Raises KeyError if it isn't listed, ValueError if invalid."""
    if not isinstance(entry, str) or not _RECYCLE_NAME_RE.match(entry):
        raise ValueError(f"Invalid recycle-bin entry name: {entry!r}")
    listed = {e["name"] for e in list_recycle_bin(backup_dir)}
    if entry not in listed:
        raise KeyError(entry)
    bin_dir = recycle_dir(backup_dir)
    _remove_entry_dir(bin_dir, bin_dir / entry)


def empty_recycle_bin(backup_dir: Path) -> int:
    bin_dir = recycle_dir(backup_dir)
    count = 0
    for entry in list_recycle_bin(backup_dir):
        _remove_entry_dir(bin_dir, bin_dir / entry["name"])
        count += 1
    return count
