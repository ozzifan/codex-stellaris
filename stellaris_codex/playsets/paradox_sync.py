from __future__ import annotations

import json
import ntpath
import os
import shutil
import sqlite3
import time
import uuid
from collections.abc import Collection, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil

from stellaris_codex.frozen_refs import map_dlc_or_launcher_id
from stellaris_codex.model.types import Playset, PlaysetItem
from stellaris_codex.playsets.store import _atomic_write_json, _slugify_name, drop_duplicate_mods, validate_slug
from stellaris_codex.utils import atomic_write_bytes


class ParadoxRunningError(RuntimeError):
    """Raised when attempting to write Paradox files while Stellaris or the Launcher is running."""


class SchemaMismatchError(RuntimeError):
    """Raised when launcher-v2.sqlite lacks required tables or columns."""


class LauncherDatabaseError(SchemaMismatchError):
    """Raised when launcher-v2.sqlite cannot be read: damaged, not a database, or locked.

    A subclass of `SchemaMismatchError`, so every caller that refuses a launcher database with the
    wrong tables also refuses an unreadable one, before anything is backed up or written.
    """


def _is_unreadable_db_error(exc: BaseException) -> bool:
    """True for SQLite errors about the file itself (damaged, not a database, locked, I/O).

    Constraint and programming errors are left alone: they are not about the file.
    """
    return isinstance(exc, sqlite3.OperationalError) or type(exc) is sqlite3.DatabaseError


def _launcher_db_error(db_path: Path, exc: sqlite3.Error) -> LauncherDatabaseError:
    return LauncherDatabaseError(
        f"Codex could not use {db_path} ({exc}). The file may be damaged, or another program may "
        "be using it. Close the Paradox Launcher and try again. If that doesn't help, restore "
        "launcher-v2.sqlite from a Codex backup."
    )


@contextmanager
def _open_launcher_db(db_path: Path, **kwargs: Any) -> Iterator[sqlite3.Connection]:
    """Connect to launcher-v2.sqlite, turning SQLite read errors into `LauncherDatabaseError`."""
    try:
        con = sqlite3.connect(db_path, **kwargs)
    except sqlite3.Error as exc:
        if _is_unreadable_db_error(exc):
            raise _launcher_db_error(db_path, exc) from exc
        raise
    try:
        yield con
    except sqlite3.Error as exc:
        if _is_unreadable_db_error(exc):
            raise _launcher_db_error(db_path, exc) from exc
        raise
    finally:
        con.close()


_REQUIRED_SQLITE_SCHEMA: dict[str, set[str]] = {
    "playsets": {"id", "name", "isActive", "loadOrder", "createdOn"},
    "playsets_mods": {"playsetId", "modId", "enabled", "position"},
    "mods": {"id", "gameRegistryId"},
}


_STELLARIS_EXE_NAMES = frozenset({"stellaris", "stellaris.exe"})
_LAUNCHER_EXE_NAMES = frozenset(
    {"paradox launcher", "paradox launcher.exe", "paradox launche", "dowser", "dowser.exe"}
)
_MAX_ROLLING_BACKUPS = 10


_WINE_WRAPPER_TOKENS = ("wine", "proton", "reaper", "pressure-vessel", "steam-launch-wrapper")


def get_paradox_process_status() -> dict[str, bool]:
    """Detect whether Stellaris or Paradox Launcher is currently running (fails closed on error)."""
    stellaris_running = False
    launcher_running = False
    self_pid = os.getpid()

    try:
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                info = proc.info
                if info.get("pid") == self_pid or getattr(proc, "pid", None) == self_pid:
                    continue
                proc_name = ""
                raw_name = info.get("name")
                if isinstance(raw_name, str) and raw_name.strip():
                    proc_name = raw_name.strip().lower()

                cmd0_base = ""
                raw_cmdline = info.get("cmdline")
                if isinstance(raw_cmdline, list) and raw_cmdline:
                    first_arg = raw_cmdline[0]
                    if isinstance(first_arg, str) and first_arg.strip():
                        cmd0_base = ntpath.basename(first_arg.strip().replace("\\", "/")).lower()

                candidates = [c for c in (proc_name, cmd0_base) if c]
                is_wrapper = any(
                    tok in c for c in candidates for tok in _WINE_WRAPPER_TOKENS
                )
                if is_wrapper and isinstance(raw_cmdline, list):
                    for arg in raw_cmdline[1:]:
                        if isinstance(arg, str) and arg.strip():
                            base = ntpath.basename(arg.strip().replace("\\", "/")).lower()
                            if base.endswith(".exe"):
                                candidates.append(base)

                for cand in candidates:
                    if cand in _STELLARIS_EXE_NAMES:
                        stellaris_running = True
                    elif cand in _LAUNCHER_EXE_NAMES:
                        launcher_running = True
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
    except Exception:
        return {
            "stellaris_running": False,
            "launcher_running": False,
            "check_failed": True,
            "blocked_apply": True,
        }

    return {
        "stellaris_running": stellaris_running,
        "launcher_running": launcher_running,
        "blocked_apply": stellaris_running or launcher_running,
    }


def _backup_sqlite_file(src_db: Path, dst_db: Path) -> None:
    """Safely copy an SQLite database including WAL journal state via sqlite3.Connection.backup."""
    src_con = sqlite3.connect(src_db)
    dst_con = sqlite3.connect(dst_db)
    try:
        src_con.backup(dst_con)
    finally:
        dst_con.close()
        src_con.close()


def _create_file_backups(src_path: Path, backups: list[str], *, is_sqlite: bool = False) -> None:
    """Create a one-time .codex.orig.bak and rolling timestamped backups (keeping newest 10)."""
    orig_bak = src_path.with_name(f"{src_path.name}.codex.orig.bak")
    if not orig_bak.exists():
        # A partial file under the final name would count as the original forever.
        partial = orig_bak.with_name(f"{orig_bak.name}.tmp")
        try:
            if is_sqlite:
                _backup_sqlite_file(src_path, partial)
            else:
                shutil.copy2(src_path, partial)
            partial.replace(orig_bak)
        finally:
            partial.unlink(missing_ok=True)
        backups.append(str(orig_bak))

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    ts_bak = src_path.with_name(f"{src_path.name}.codex.{ts}.bak")
    if is_sqlite:
        _backup_sqlite_file(src_path, ts_bak)
    else:
        shutil.copy2(src_path, ts_bak)
    backups.append(str(ts_bak))

    prefix = f"{src_path.name}.codex."
    ts_files = sorted(
        p
        for p in src_path.parent.glob(f"{prefix}*.bak")
        if p.name != orig_bak.name
    )
    if len(ts_files) > _MAX_ROLLING_BACKUPS:
        for old_bak in ts_files[: len(ts_files) - _MAX_ROLLING_BACKUPS]:
            try:
                old_bak.unlink()
            except OSError:
                pass


def _check_sqlite_schema(con: sqlite3.Connection) -> None:
    for table, required_cols in _REQUIRED_SQLITE_SCHEMA.items():
        rows = con.execute(f"PRAGMA table_info({table})").fetchall()
        existing_cols = {row[1] for row in rows}
        missing = required_cols - existing_cols
        if missing:
            raise SchemaMismatchError(
                f"launcher-v2.sqlite table '{table}' is missing required columns: {sorted(missing)}"
            )


def _live_playsets(con: sqlite3.Connection) -> list[tuple[str, str]]:
    """(id, name) of the launcher playsets that were not removed, oldest first."""
    columns = {row[1] for row in con.execute("PRAGMA table_info(playsets)")}
    live = []
    if "isRemoved" in columns:
        live.append("NOT COALESCE(isRemoved, 0)")
    if "state" in columns:
        live.append("COALESCE(state, '') <> 'removedByUser'")
    where = f"WHERE {' AND '.join(live)}" if live else ""
    rows = con.execute(f"SELECT id, name FROM playsets {where} ORDER BY createdOn, id")
    return [(str(row[0]), str(row[1])) for row in rows]


def find_launcher_playset(
    playset: Playset, user_dir: Path, claimed_ids: Collection[str]
) -> tuple[str | None, list[dict[str, Any]]]:
    """Return the linked launcher playset's id, or the unclaimed ones that share the name.

    `claimed_ids` are the launcher playsets that other Codex playsets are linked to. Only reads.
    """
    db_path = Path(user_dir) / "launcher-v2.sqlite"
    if not db_path.is_file():
        return None, []
    with _open_launcher_db(db_path) as con:
        _check_sqlite_schema(con)
        free = [(pid, name) for pid, name in _live_playsets(con) if pid not in claimed_ids]
        if playset.launcher_playset_id in {pid for pid, _ in free}:
            return playset.launcher_playset_id, []
        details = {str(row["id"]): row for row in _query_sqlite_playsets(con)}
    return None, [
        {
            "id": pid,
            "mod_count": details[pid]["mod_count"],
            "created_on": details[pid]["created_on"],
        }
        for pid, name in free
        if name == playset.name
    ]


def _query_sqlite_playsets(con: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = con.execute(
        """
        SELECT p.id, p.name, p.isActive, p.loadOrder, p.createdOn, COUNT(pm.modId)
        FROM playsets p
        LEFT JOIN playsets_mods pm ON pm.playsetId = p.id
        GROUP BY p.id
        ORDER BY p.isActive DESC, p.createdOn DESC
        """
    ).fetchall()
    return [
        {
            "id": row[0],
            "name": row[1],
            "is_active": bool(row[2]),
            "load_order": row[3],
            "created_on": row[4],
            "mod_count": int(row[5]),
        }
        for row in rows
    ]


def list_sqlite_playsets(user_dir: Path) -> list[dict[str, Any]]:
    """List playsets stored in Paradox Launcher's launcher-v2.sqlite."""
    db_path = Path(user_dir) / "launcher-v2.sqlite"
    if not db_path.is_file():
        return []

    with _open_launcher_db(db_path) as con:
        _check_sqlite_schema(con)
        return _query_sqlite_playsets(con)


def import_from_sqlite(
    user_dir: Path,
    playset_id: str | None = None,
    slug: str | None = None,
) -> Playset:
    """Import a playset from launcher-v2.sqlite (defaults to active playset)."""
    db_path = Path(user_dir) / "launcher-v2.sqlite"
    if not db_path.is_file():
        raise FileNotFoundError(f"launcher-v2.sqlite not found in {user_dir}")

    with _open_launcher_db(db_path) as con:
        _check_sqlite_schema(con)
        if playset_id is not None:
            ps_row = con.execute(
                "SELECT id, name FROM playsets WHERE id = ?",
                (playset_id,),
            ).fetchone()
        else:
            ps_row = con.execute(
                "SELECT id, name FROM playsets ORDER BY isActive DESC, createdOn DESC LIMIT 1"
            ).fetchone()

        if ps_row is None:
            raise ValueError("No matching playset found in launcher-v2.sqlite")

        target_id, name = ps_row[0], str(ps_row[1] or "Paradox Playset")
        mod_rows = con.execute(
            """
            SELECT m.gameRegistryId, pm.enabled
            FROM playsets_mods pm
            JOIN mods m ON m.id = pm.modId
            WHERE pm.playsetId = ?
            ORDER BY pm.position ASC
            """,
            (target_id,),
        ).fetchall()

    items: list[PlaysetItem] = []
    for reg_id, enabled in mod_rows:
        if not reg_id:
            continue
        base_reg_id, frozen_ref = map_dlc_or_launcher_id(str(reg_id))
        items.append(
            PlaysetItem(
                type="mod",
                registry_id=base_reg_id,
                enabled=bool(enabled),
                frozen_ref=frozen_ref,
            )
        )
    resolved_slug = validate_slug(slug) if slug is not None else validate_slug(_slugify_name(name))
    updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return Playset(
        slug=resolved_slug,
        name=name,
        source="paradox:sqlite",
        updated_at=updated_at,
        items=drop_duplicate_mods(items),
        launcher_playset_id=str(target_id),
    )


def import_from_dlc_load(
    user_dir: Path,
    name: str = "Imported dlc_load",
    slug: str = "imported-dlc-load",
) -> Playset:
    """Import enabled_mods from dlc_load.json."""
    resolved_slug = validate_slug(slug)
    dlc_path = Path(user_dir) / "dlc_load.json"
    if not dlc_path.is_file():
        raise FileNotFoundError(f"dlc_load.json not found in {user_dir}")

    data = json.loads(dlc_path.read_text(encoding="utf-8"))
    enabled_mods = [str(m) for m in data.get("enabled_mods", []) if m]
    items: list[PlaysetItem] = []
    for reg_id in enabled_mods:
        base_reg_id, frozen_ref = map_dlc_or_launcher_id(reg_id)
        items.append(
            PlaysetItem(
                type="mod",
                registry_id=base_reg_id,
                enabled=True,
                frozen_ref=frozen_ref,
            )
        )
    updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return Playset(
        slug=resolved_slug,
        name=name,
        source="paradox:dlc_load",
        updated_at=updated_at,
        items=drop_duplicate_mods(items),
    )


def _extract_ordered_mods(
    playset: Playset,
    frozen_descriptor_ids: Mapping[str, str] | None = None,
) -> tuple[list[str], list[str]]:
    enabled: list[str] = []
    disabled: list[str] = []
    for item in playset.items:
        if item.type != "mod" or not item.registry_id:
            continue
        if item.enabled:
            target_id = (
                frozen_descriptor_ids[item.registry_id]
                if frozen_descriptor_ids and item.registry_id in frozen_descriptor_ids
                else item.registry_id
            )
            enabled.append(target_id)
        else:
            disabled.append(item.registry_id)
    return enabled, disabled


def has_unapplied_changes(playset: Playset, user_dir: Path) -> bool:
    """Compare playset's ordered enabled mods and frozen pins against dlc_load.json."""
    expected = [
        (item.registry_id, item.frozen_ref)
        for item in playset.items
        if item.type == "mod" and item.registry_id and item.enabled
    ]
    dlc_path = Path(user_dir) / "dlc_load.json"
    if not dlc_path.is_file():
        return bool(expected)
    try:
        data = json.loads(dlc_path.read_text(encoding="utf-8"))
        current = [map_dlc_or_launcher_id(str(m)) for m in data.get("enabled_mods", [])]
    except (OSError, ValueError, TypeError):
        return True
    return expected != current


def _put_back(path: Path, previous: bytes | None) -> None:
    """Undo a write to `path`: restore its previous bytes, or remove it when there was no file."""
    try:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            atomic_write_bytes(path, previous)
    except OSError as exc:
        raise RuntimeError(
            f"The launcher database could not be updated, and {path} could not be put back ({exc}). "
            "Apply again, or restore its newest .bak file."
        ) from exc


def apply_playset_to_paradox(
    playset: Playset,
    user_dir: Path,
    force_check_processes: bool = True,
    *,
    launcher_playset_id: str | None = None,
    frozen_descriptor_ids: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Safely apply a playset to dlc_load.json and launcher-v2.sqlite with process & schema guards.

    Writes to the launcher playset `launcher_playset_id`, or to a new one when that is None or was
    removed. Playsets that only share the name are left alone; see `find_launcher_playset`.
    """
    user_dir = Path(user_dir)
    if force_check_processes:
        status = get_paradox_process_status()
        if status.get("blocked_apply"):
            raise ParadoxRunningError(
                "Cannot apply playset while Stellaris or Paradox Launcher is running."
            )

    dlc_path = user_dir / "dlc_load.json"
    db_path = user_dir / "launcher-v2.sqlite"

    # Run schema guard BEFORE modifying or backing up any files.
    if db_path.is_file():
        with _open_launcher_db(db_path) as con_check:
            _check_sqlite_schema(con_check)

    backups: list[str] = []
    if dlc_path.is_file():
        _create_file_backups(dlc_path, backups, is_sqlite=False)
    if db_path.is_file():
        _create_file_backups(db_path, backups, is_sqlite=True)

    enabled_mods, disabled_mods = _extract_ordered_mods(
        playset, frozen_descriptor_ids=frozen_descriptor_ids
    )

    warnings: list[str] = []
    disabled_dlcs: list[Any] = []
    if dlc_path.is_file():
        try:
            existing_dlc = json.loads(dlc_path.read_text(encoding="utf-8"))
            disabled_dlcs = list(existing_dlc.get("disabled_dlcs", []))
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            warnings.append(
                f"Could not read the disabled DLC list in {dlc_path} ({exc}), so every DLC is now "
                "enabled. The previous file was backed up first."
            )

    if force_check_processes:
        status = get_paradox_process_status()
        if status.get("blocked_apply"):
            raise ParadoxRunningError(
                "Cannot apply playset while Stellaris or Paradox Launcher is running."
            )

    dlc_load = {"disabled_dlcs": disabled_dlcs, "enabled_mods": enabled_mods}
    playset_id: str | None = None
    sqlite_updated = False
    skipped_unregistered_mods: list[str] = []
    if db_path.is_file():
        previous_dlc = dlc_path.read_bytes() if dlc_path.is_file() else None
        dlc_written = False
        con = sqlite3.connect(db_path, isolation_level=None)
        try:
            con.execute("BEGIN")
            now_ms = int(time.time() * 1000)
            live_ids = {pid for pid, _ in _live_playsets(con)}

            con.execute("UPDATE playsets SET isActive = 0")
            if launcher_playset_id in live_ids:
                playset_id = launcher_playset_id
                con.execute(
                    "UPDATE playsets SET name = ?, isActive = 1, loadOrder = ? WHERE id = ?",
                    (playset.name, "custom", playset_id),
                )
            else:
                playset_id = str(uuid.uuid4())
                con.execute(
                    "INSERT INTO playsets (id, name, isActive, loadOrder, createdOn) VALUES (?, ?, 1, ?, ?)",
                    (playset_id, playset.name, "custom", now_ms),
                )

            con.execute("DELETE FROM playsets_mods WHERE playsetId = ?", (playset_id,))

            mod_cols = {row[1] for row in con.execute("PRAGMA table_info(mods)")}
            if "status" in mod_cols:
                # Skip stale `unsubscribed` rows; when a mod has several rows, the
                # `ready_to_play` one sorts last and wins in `reg_to_mod_id` below.
                mod_rows = con.execute(
                    "SELECT id, gameRegistryId FROM mods "
                    "WHERE status IS NULL OR status != 'unsubscribed' "
                    "ORDER BY status = 'ready_to_play'"
                ).fetchall()
            else:
                mod_rows = con.execute("SELECT id, gameRegistryId FROM mods").fetchall()
            reg_to_mod_id = {str(reg): str(mid) for mid, reg in mod_rows if reg}

            seen_mod_ids: set[str] = set()
            position = 0
            for reg_id in enabled_mods:
                mod_id = reg_to_mod_id.get(reg_id)
                if mod_id is None:
                    skipped_unregistered_mods.append(reg_id)
                elif mod_id not in seen_mod_ids:
                    con.execute(
                        "INSERT INTO playsets_mods (playsetId, modId, enabled, position) VALUES (?, ?, 1, ?)",
                        (playset_id, mod_id, position),
                    )
                    seen_mod_ids.add(mod_id)
                    position += 1

            for reg_id in disabled_mods:
                mod_id = reg_to_mod_id.get(reg_id)
                if mod_id is None:
                    skipped_unregistered_mods.append(reg_id)
                elif mod_id not in seen_mod_ids:
                    con.execute(
                        "INSERT INTO playsets_mods (playsetId, modId, enabled, position) VALUES (?, ?, 0, ?)",
                        (playset_id, mod_id, position),
                    )
                    seen_mod_ids.add(mod_id)
                    position += 1

            for reg_id, mod_id in reg_to_mod_id.items():
                if mod_id not in seen_mod_ids:
                    con.execute(
                        "INSERT INTO playsets_mods (playsetId, modId, enabled, position) VALUES (?, ?, 0, ?)",
                        (playset_id, mod_id, position),
                    )
                    seen_mod_ids.add(mod_id)
                    position += 1

            # Before the commit, so that a failed write leaves no launcher playset without a stored id.
            _atomic_write_json(dlc_path, dlc_load)
            dlc_written = True
            con.execute("COMMIT")
            sqlite_updated = True
        except Exception as exc:
            try:
                con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            if dlc_written:
                _put_back(dlc_path, previous_dlc)
            if isinstance(exc, sqlite3.Error) and _is_unreadable_db_error(exc):
                raise _launcher_db_error(db_path, exc) from exc
            raise
        finally:
            con.close()
    else:
        _atomic_write_json(dlc_path, dlc_load)

    return {
        "applied": True,
        "enabled_count": len(enabled_mods),
        "playset_id": playset_id,
        "sqlite_updated": sqlite_updated,
        "backups": backups,
        "skipped_unregistered_mods": skipped_unregistered_mods,
        "warnings": warnings,
    }
