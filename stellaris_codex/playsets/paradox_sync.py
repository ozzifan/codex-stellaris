from __future__ import annotations

import csv
import io
import json
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from stellaris_codex.model.types import Playset, PlaysetItem
from stellaris_codex.playsets.store import _atomic_write_json, _slugify_name, validate_slug


class ParadoxRunningError(RuntimeError):
    """Raised when attempting to write Paradox files while Stellaris or the Launcher is running."""


class SchemaMismatchError(RuntimeError):
    """Raised when launcher-v2.sqlite lacks required tables or columns."""


_REQUIRED_SQLITE_SCHEMA: dict[str, set[str]] = {
    "playsets": {"id", "name", "isActive", "loadOrder", "createdOn"},
    "playsets_mods": {"playsetId", "modId", "enabled", "position"},
    "mods": {"id", "gameRegistryId"},
}


def get_paradox_process_status() -> dict[str, bool]:
    """Detect whether Stellaris or Paradox Launcher is currently running."""
    stellaris_running = False
    launcher_running = False

    try:
        if sys.platform == "win32":
            proc = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0:
                reader = csv.reader(io.StringIO(proc.stdout))
                for row in reader:
                    if not row:
                        continue
                    exe = row[0].strip().lower()
                    if exe == "stellaris.exe":
                        stellaris_running = True
                    elif exe in {"paradox launcher.exe", "dowser.exe"}:
                        launcher_running = True
        else:
            proc = subprocess.run(
                ["ps", "-eo", "comm="],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0:
                for line in proc.stdout.splitlines():
                    comm = Path(line.strip()).name.lower()
                    if comm == "stellaris":
                        stellaris_running = True
                    elif comm in {"dowser", "paradox launcher"}:
                        launcher_running = True
    except (OSError, subprocess.SubprocessError):
        pass

    return {
        "stellaris_running": stellaris_running,
        "launcher_running": launcher_running,
        "blocked_apply": stellaris_running or launcher_running,
    }


def _check_sqlite_schema(con: sqlite3.Connection) -> None:
    for table, required_cols in _REQUIRED_SQLITE_SCHEMA.items():
        rows = con.execute(f"PRAGMA table_info({table})").fetchall()
        existing_cols = {row[1] for row in rows}
        missing = required_cols - existing_cols
        if missing:
            raise SchemaMismatchError(
                f"launcher-v2.sqlite table '{table}' is missing required columns: {sorted(missing)}"
            )


def list_sqlite_playsets(user_dir: Path) -> list[dict[str, Any]]:
    """List playsets stored in Paradox Launcher's launcher-v2.sqlite."""
    db_path = Path(user_dir) / "launcher-v2.sqlite"
    if not db_path.is_file():
        return []

    con = sqlite3.connect(db_path)
    try:
        _check_sqlite_schema(con)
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
    finally:
        con.close()


def import_from_sqlite(
    user_dir: Path,
    playset_id: str | None = None,
    slug: str | None = None,
) -> Playset:
    """Import a playset from launcher-v2.sqlite (defaults to active playset)."""
    db_path = Path(user_dir) / "launcher-v2.sqlite"
    if not db_path.is_file():
        raise FileNotFoundError(f"launcher-v2.sqlite not found in {user_dir}")

    con = sqlite3.connect(db_path)
    try:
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
    finally:
        con.close()

    items = [
        PlaysetItem(type="mod", registry_id=str(reg_id), enabled=bool(enabled))
        for reg_id, enabled in mod_rows
        if reg_id
    ]
    resolved_slug = validate_slug(slug) if slug is not None else validate_slug(_slugify_name(name))
    updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return Playset(
        slug=resolved_slug,
        name=name,
        source="paradox:sqlite",
        updated_at=updated_at,
        items=items,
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
    items = [PlaysetItem(type="mod", registry_id=reg_id, enabled=True) for reg_id in enabled_mods]
    updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return Playset(
        slug=resolved_slug,
        name=name,
        source="paradox:dlc_load",
        updated_at=updated_at,
        items=items,
    )


def _extract_ordered_mods(playset: Playset) -> tuple[list[str], list[str]]:
    enabled: list[str] = []
    disabled: list[str] = []
    for item in playset.items:
        if item.type != "mod" or not item.registry_id:
            continue
        if item.enabled:
            enabled.append(item.registry_id)
        else:
            disabled.append(item.registry_id)
    return enabled, disabled


def has_unapplied_changes(playset: Playset, user_dir: Path) -> bool:
    """Compare playset's ordered enabled mods against dlc_load.json."""
    enabled_mods, _ = _extract_ordered_mods(playset)
    dlc_path = Path(user_dir) / "dlc_load.json"
    if not dlc_path.is_file():
        return bool(enabled_mods)
    try:
        data = json.loads(dlc_path.read_text(encoding="utf-8"))
        current = [str(m) for m in data.get("enabled_mods", [])]
    except (OSError, ValueError, TypeError):
        return True
    return enabled_mods != current


def apply_playset_to_paradox(
    playset: Playset,
    user_dir: Path,
    force_check_processes: bool = True,
) -> dict[str, Any]:
    """Safely apply a playset to dlc_load.json and launcher-v2.sqlite with process & schema guards."""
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
        con_check = sqlite3.connect(db_path)
        try:
            _check_sqlite_schema(con_check)
        finally:
            con_check.close()

    backups: list[str] = []
    if dlc_path.is_file():
        dlc_bak = user_dir / "dlc_load.json.codex.bak"
        shutil.copy2(dlc_path, dlc_bak)
        backups.append(str(dlc_bak))
    if db_path.is_file():
        db_bak = user_dir / "launcher-v2.sqlite.codex.bak"
        shutil.copy2(db_path, db_bak)
        backups.append(str(db_bak))

    enabled_mods, disabled_mods = _extract_ordered_mods(playset)

    disabled_dlcs: list[Any] = []
    if dlc_path.is_file():
        try:
            existing_dlc = json.loads(dlc_path.read_text(encoding="utf-8"))
            disabled_dlcs = list(existing_dlc.get("disabled_dlcs", []))
        except (OSError, ValueError, TypeError):
            disabled_dlcs = []

    _atomic_write_json(
        dlc_path,
        {
            "disabled_dlcs": disabled_dlcs,
            "enabled_mods": enabled_mods,
        },
    )

    playset_id: str | None = None
    sqlite_updated = False
    skipped_unregistered_mods: list[str] = []
    if db_path.is_file():
        con = sqlite3.connect(db_path, isolation_level=None)
        try:
            con.execute("BEGIN")
            now_ms = int(time.time() * 1000)
            row = con.execute(
                "SELECT id FROM playsets WHERE name = ?",
                (playset.name,),
            ).fetchone()

            con.execute("UPDATE playsets SET isActive = 0")
            if row is not None:
                playset_id = str(row[0])
                con.execute(
                    "UPDATE playsets SET isActive = 1, loadOrder = ? WHERE id = ?",
                    ("custom", playset_id),
                )
            else:
                playset_id = str(uuid.uuid4())
                con.execute(
                    "INSERT INTO playsets (id, name, isActive, loadOrder, createdOn) VALUES (?, ?, 1, ?, ?)",
                    (playset_id, playset.name, "custom", now_ms),
                )

            con.execute("DELETE FROM playsets_mods WHERE playsetId = ?", (playset_id,))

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

            con.execute("COMMIT")
            sqlite_updated = True
        except Exception:
            try:
                con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            con.close()

    return {
        "applied": True,
        "enabled_count": len(enabled_mods),
        "playset_id": playset_id,
        "sqlite_updated": sqlite_updated,
        "backups": backups,
        "skipped_unregistered_mods": skipped_unregistered_mods,
    }
