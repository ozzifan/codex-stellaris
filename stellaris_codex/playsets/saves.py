"""Pure, server-free Stellaris save scanner, continue_game.json helpers, and CampaignRecordStore."""

from __future__ import annotations

import json
import os
import re
import time
import zipfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from stellaris_codex.model.types import ModDescriptor, Playset, PlaysetItem
from stellaris_codex.utils import atomic_write_json, slugify_name

CAMPAIGN_RECORDS_FILENAME = "campaign_records.json"
CAMPAIGN_RECORDS_SCHEMA_VERSION = 1
MAX_META_BYTES = 16 * 1024 * 1024

_MAJOR_MINOR_RE = re.compile(r"v?(\d+)\.(\d+)")
_TAG_STRIP_RE = re.compile(
    r"\s*[\(\[]"
    r"\s*(?:"
    r"(?:(?:updated|outdated|fork|fixed|fix|patch|beta|alpha|temp|wip|reupload|reborn|for|ver\.?|version|v)[\s:_\-/]*)*"
    r"v?\d+(?:\.(?:\d+|\*)){0,3}\+?"
    r"(?:\s*(?:updated|outdated|fork|fixed|fix|patch|beta|alpha|temp|wip|compat))?"
    r"|"
    r"(?:updated|outdated)(?:\s+for\s+[\w.*+]+|\s+v?\d+(?:\.(?:\d+|\*)){0,3}\+?)?"
    r")"
    r"\s*[\)\]]",
    re.IGNORECASE,
)
_STANDALONE_VERSION_RE = re.compile(r"(?<!\w)v?\d+\.\d+(?:\.(?:\d+|\*))?\+?(?!\w)", re.IGNORECASE)
_TRAILING_V_RE = re.compile(r"(?<!\w)v\d+\+?\s*$", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")


class CampaignRecordsSchemaError(RuntimeError):
    """Raised when attempting to overwrite a campaign_records.json with a newer schema version."""


@dataclass(frozen=True)
class SaveMeta:
    """Parsed metadata extracted from a Stellaris `.sav` archive's `meta` entry."""

    campaign_dir: str
    save_filename: str
    save_stem: str
    empire_name: str
    in_game_date: str
    game_version: str
    ironman: bool
    mod_names: tuple[str, ...]
    mtime_epoch: float


@dataclass
class LastAppliedRecord:
    """Snapshot of the most recently applied playset for campaign auto-linking."""

    playset_slug: str
    applied_at: float
    enabled_mod_ids: list[str]
    mod_names: dict[str, str]
    frozen_refs: dict[str, str] = field(default_factory=dict)


@dataclass
class CampaignRecord:
    """Recorded playset binding associated with a specific save campaign directory."""

    playset_slug: str
    campaign_playset_slug: str | None
    applied_at: float
    recorded_at: float
    enabled_mod_ids: list[str]
    mod_names: dict[str, str]
    frozen_refs: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class AutoLinkCandidate:
    """Pre-lock scan result carrying the exact `last_applied` snapshot it matched against."""

    campaign_dir: str
    source_applied_at: float
    source_record: LastAppliedRecord


@dataclass
class CampaignRecordsData:
    """In-memory representation of `campaign_records.json`."""

    schema_version: int = CAMPAIGN_RECORDS_SCHEMA_VERSION
    last_applied: LastAppliedRecord | None = None
    campaigns: dict[str, CampaignRecord] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    corrupt_path: Path | None = None
    has_newer_schema: bool = False


@dataclass(frozen=True)
class RenamedModMatch:
    """Mod matched via normalized name fallback during `sav_fallback` resolution."""

    save_name: str
    matched_name: str
    registry_id: str


@dataclass(frozen=True)
class DiffVsCurrent:
    """Difference between a campaign's installed target mods and the currently active playset."""

    added_count: int
    removed_count: int
    reordered: bool
    matches_current: bool


@dataclass
class CampaignResolution:
    """Result of resolving a save campaign against records, playsets, and descriptors."""

    match_kind: str
    matched_playset_slug: str | None
    matched_playset_name: str | None
    target_playset_name: str
    target_enabled_ids: list[str]
    missing_mod_names: list[str]
    ambiguous_mod_names: list[str]
    probably_renamed: list[RenamedModMatch]
    diff_vs_current: DiffVsCurrent
    source_playset_slug: str | None
    recorded_mod_names: dict[str, str]
    existing_campaign_playset_slug: str | None
    target_frozen_refs: dict[str, str] = field(default_factory=dict)
    adopt_playset_pins: bool = False
    missing_snapshot_refs: list[str] = field(default_factory=list)


def _unescape_quoted(text: str) -> str:
    """Unescape `\\\"` and `\\\\` inside a quoted Clausewitz string."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n and text[i + 1] in ('"', "\\"):
            out.append(text[i + 1])
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _read_quoted_string(text: str, start: int) -> tuple[str, int] | None:
    """Read a double-quoted string starting at `text[start] == '\"'`; return (value, next_index)."""
    n = len(text)
    if start >= n or text[start] != '"':
        return None
    i = start + 1
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == '"':
            return _unescape_quoted(text[start + 1 : i]), i + 1
        i += 1
    return None


def validate_save_path(user_dir: Path, campaign_dir: str, save_filename: str) -> Path:
    """Validate and resolve `<user_dir>/save games/<campaign_dir>/<save_filename>` safely."""
    for label, value in (("campaign_dir", campaign_dir), ("save_filename", save_filename)):
        if not isinstance(value, str) or not value:
            raise ValueError(f"Invalid {label}: must be a non-empty string.")
        if "\x00" in value or "/" in value or "\\" in value or ".." in value or value == ".":
            raise ValueError(f"Invalid {label}: path traversal characters are not allowed.")
    if not save_filename.lower().endswith(".sav"):
        raise ValueError(f"Invalid save_filename {save_filename!r}: must end with '.sav'.")

    saves_root = Path(user_dir) / "save games"
    candidate = saves_root / campaign_dir / save_filename
    if not candidate.resolve().is_relative_to(saves_root.resolve()):
        raise ValueError("Resolved save path escapes the save games directory.")
    return candidate


def parse_save_meta(
    meta_text: str,
    campaign_dir: str,
    save_filename: str,
    mtime_epoch: float,
) -> SaveMeta | None:
    """Parse a Stellaris `.sav` `meta` entry at brace depth 0.

    Requires at least one anchor field (`date="..."` or `version="..."`); returns `None` otherwise.
    """
    empire_name = ""
    in_game_date = ""
    game_version = ""
    ironman = False
    has_anchor = False
    mod_names: list[str] = []

    depth = 0
    in_mods_block = False
    mods_depth = 0
    pending_key: str | None = None
    waiting_for_value_key: str | None = None

    i = 0
    n = len(meta_text)
    while i < n:
        ch = meta_text[i]

        if ch in " \t\r\n":
            i += 1
            continue

        if ch == "#":
            while i < n and meta_text[i] != "\n":
                i += 1
            continue

        if ch == "{":
            if depth == 0 and waiting_for_value_key == "mods":
                in_mods_block = True
                mods_depth = 1
            depth += 1
            waiting_for_value_key = None
            pending_key = None
            i += 1
            continue

        if ch == "}":
            if depth > 0:
                if in_mods_block and depth == mods_depth:
                    in_mods_block = False
                depth -= 1
            waiting_for_value_key = None
            pending_key = None
            i += 1
            continue

        if ch == '"':
            parsed = _read_quoted_string(meta_text, i)
            if parsed is None:
                break
            value, next_i = parsed
            i = next_i
            if in_mods_block and depth == mods_depth:
                mod_names.append(value)
            elif depth == 0 and waiting_for_value_key is not None:
                if waiting_for_value_key == "name":
                    empire_name = value
                elif waiting_for_value_key == "date":
                    in_game_date = value
                    has_anchor = True
                elif waiting_for_value_key == "version":
                    game_version = value
                    has_anchor = True
                waiting_for_value_key = None
            pending_key = None
            continue

        if ch == "=":
            if depth == 0 and pending_key is not None:
                waiting_for_value_key = pending_key
            pending_key = None
            i += 1
            continue

        # Read bare token
        start = i
        while i < n and meta_text[i] not in " \t\r\n={}\"#":
            i += 1
        token = meta_text[start:i]

        if depth == 0:
            if waiting_for_value_key is not None:
                if waiting_for_value_key == "ironman":
                    ironman = token.lower() == "yes"
                waiting_for_value_key = None
            else:
                pending_key = token

    if not has_anchor:
        return None

    return SaveMeta(
        campaign_dir=campaign_dir,
        save_filename=save_filename,
        save_stem=Path(save_filename).stem,
        empire_name=empire_name,
        in_game_date=in_game_date,
        game_version=game_version,
        ironman=ironman,
        mod_names=tuple(mod_names),
        mtime_epoch=mtime_epoch,
    )


def read_save_meta(
    sav_path: Path,
    campaign_dir: str,
    save_filename: str,
) -> tuple[SaveMeta | None, str | None]:
    """Read and parse the `meta` entry from a `.sav` zip file safely."""
    try:
        mtime_epoch = sav_path.stat().st_mtime
    except OSError as exc:
        return None, f"Could not stat save '{campaign_dir}/{save_filename}': {exc}"

    try:
        with zipfile.ZipFile(sav_path, "r") as zf:
            try:
                info = zf.getinfo("meta")
            except KeyError:
                return None, f"Save '{campaign_dir}/{save_filename}' is missing a 'meta' entry."

            if info.file_size > MAX_META_BYTES:
                return (
                    None,
                    f"Save '{campaign_dir}/{save_filename}' meta entry exceeds {MAX_META_BYTES} bytes.",
                )

            with zf.open(info, "r") as fh:
                raw = fh.read(MAX_META_BYTES + 1)
            if len(raw) > MAX_META_BYTES:
                return (
                    None,
                    f"Save '{campaign_dir}/{save_filename}' meta entry exceeded {MAX_META_BYTES} bytes when read.",
                )
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, ValueError) as exc:
        return None, f"Could not read save '{campaign_dir}/{save_filename}': {exc}"

    text = raw.decode("utf-8-sig", errors="replace")
    meta = parse_save_meta(text, campaign_dir, save_filename, mtime_epoch)
    if meta is None:
        return None, f"Save '{campaign_dir}/{save_filename}' meta entry is missing date/version anchors."
    return meta, None


def list_campaign_dir_names(user_dir: Path) -> set[str] | None:
    """Return campaign subdirectory names in `<user_dir>/save games/`, or None if it can't be read."""
    saves_root = Path(user_dir) / "save games"
    names: set[str] = set()
    try:
        saves_root_resolved = saves_root.resolve()
        entries = list(saves_root.iterdir())
    except OSError:
        return None
    for entry in entries:
        try:
            if not (entry.is_dir() or entry.is_symlink()):
                continue
            if not entry.resolve().is_relative_to(saves_root_resolved):
                continue
            if entry.is_dir():
                names.add(entry.name)
        except OSError:
            names.add(entry.name)  # Unreadable is not deleted: keep its record
    return names


def scan_recent_campaigns(
    user_dir: Path,
    limit: int = 8,
    *,
    min_mtime: float | None = None,
) -> tuple[list[SaveMeta], list[str]]:
    """Scan `<user_dir>/save games/` and return the newest `.sav` metadata per campaign."""
    effective_limit = None if min_mtime is not None else max(1, min(25, limit))
    saves_root = Path(user_dir) / "save games"
    if not saves_root.is_dir():
        return [], []

    saves_root_resolved = saves_root.resolve()
    warnings: list[str] = []
    candidates: list[tuple[float, str, Path]] = []

    try:
        entries = list(saves_root.iterdir())
    except OSError as exc:
        return [], [f"Could not list save games directory: {exc}"]

    for entry in entries:
        try:
            if not (entry.is_dir() or entry.is_symlink()):
                continue
            if not entry.resolve().is_relative_to(saves_root_resolved):
                warnings.append(f"Skipped campaign entry escaping save games root: {entry.name}")
                continue
            if not entry.is_dir():
                continue
        except OSError as exc:
            warnings.append(f"Could not inspect campaign directory '{entry.name}': {exc}")
            continue

        newest_mtime: float | None = None
        newest_sav: Path | None = None
        try:
            children = list(entry.iterdir())
        except OSError as exc:
            warnings.append(f"Could not list campaign directory '{entry.name}': {exc}")
            continue

        for child in children:
            if not child.name.lower().endswith(".sav"):
                continue
            try:
                if not child.resolve().is_relative_to(saves_root_resolved):
                    warnings.append(
                        f"Skipped save escaping save games root: {entry.name}/{child.name}"
                    )
                    continue
                if not child.is_file():
                    continue
                st_mtime = child.stat().st_mtime
            except OSError as exc:
                warnings.append(f"Could not stat save '{entry.name}/{child.name}': {exc}")
                continue
            if newest_mtime is None or st_mtime > newest_mtime:
                newest_mtime = st_mtime
                newest_sav = child

        if newest_sav is None or newest_mtime is None:
            continue
        if min_mtime is not None and newest_mtime < min_mtime:
            continue
        candidates.append((newest_mtime, entry.name, newest_sav))

    candidates.sort(key=lambda item: (-item[0], item[1]))

    results: list[SaveMeta] = []
    for _mtime, campaign_dir, sav_path in candidates:
        meta, warn = read_save_meta(sav_path, campaign_dir, sav_path.name)
        if warn is not None:
            warnings.append(warn)
        if meta is not None:
            results.append(meta)
            if effective_limit is not None and len(results) >= effective_limit:
                break

    return results, warnings


def is_version_mismatch(game_version: str | None, compat_version: str | None) -> bool:
    """Return True when the save's major.minor version differs from `compat_version`."""
    if not game_version or not compat_version:
        return False
    gm = _MAJOR_MINOR_RE.search(game_version)
    cm = _MAJOR_MINOR_RE.search(compat_version)
    if not gm or not cm:
        return False
    return (int(gm.group(1)), int(gm.group(2))) != (int(cm.group(1)), int(cm.group(2)))


def read_continue_game_title(user_dir: Path) -> str | None:
    """Read the `title` field from `<user_dir>/continue_game.json`, or `None` if unavailable."""
    cg_path = Path(user_dir) / "continue_game.json"
    if not cg_path.is_file():
        return None
    try:
        data = json.loads(cg_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError, ValueError):
        return None
    if isinstance(data, dict) and isinstance(data.get("title"), str):
        return data["title"]
    return None


def is_continue_target_match(continue_title: str | None, meta: SaveMeta) -> bool:
    """Return True when `continue_game.json`'s `title` points to this exact campaign save."""
    if not continue_title:
        return False
    normalized = continue_title.replace("\\", "/").casefold()
    expected = f"save games/{meta.campaign_dir}/{meta.save_stem}".replace("\\", "/").casefold()
    return normalized == expected


def write_continue_game(user_dir: Path, save_meta: SaveMeta) -> None:
    """Atomically write `<user_dir>/continue_game.json` with exact keys `title`, `desc`, `date`."""
    cg_path = Path(user_dir) / "continue_game.json"
    payload = {
        "title": f"save games/{save_meta.campaign_dir}/{save_meta.save_stem}",
        "desc": save_meta.empire_name,
        "date": save_meta.in_game_date,
    }
    atomic_write_json(cg_path, payload)


def normalize_mod_name_for_match(name: str) -> str:
    """Strip common version/status tags, collapse whitespace, and case-fold a mod name."""
    s = name
    prev = None
    while prev != s:
        prev = s
        s = _TAG_STRIP_RE.sub(" ", s)
    s = _STANDALONE_VERSION_RE.sub(" ", s)
    s = _TRAILING_V_RE.sub(" ", s)
    s = _WHITESPACE_RE.sub(" ", s).strip().casefold()
    return s


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _is_str_dict(value: Any) -> bool:
    return isinstance(value, dict) and all(
        isinstance(k, str) and isinstance(v, str) for k, v in value.items()
    )


def _parse_last_applied(raw: Any, warnings: list[str]) -> LastAppliedRecord | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        warnings.append("Ignored malformed 'last_applied' entry in campaign_records.json.")
        return None
    playset_slug = raw.get("playset_slug")
    applied_at = raw.get("applied_at")
    enabled_mod_ids = raw.get("enabled_mod_ids")
    mod_names = raw.get("mod_names")
    raw_frozen_refs = raw.get("frozen_refs")
    if (
        not isinstance(playset_slug, str)
        or not _is_number(applied_at)
        or not _is_str_list(enabled_mod_ids)
        or not _is_str_dict(mod_names)
        or (raw_frozen_refs is not None and not _is_str_dict(raw_frozen_refs))
    ):
        warnings.append("Ignored malformed 'last_applied' fields in campaign_records.json.")
        return None
    return LastAppliedRecord(
        playset_slug=playset_slug,
        applied_at=float(applied_at),
        enabled_mod_ids=list(enabled_mod_ids),
        mod_names=dict(mod_names),
        frozen_refs=dict(raw_frozen_refs) if raw_frozen_refs is not None else {},
    )


def _parse_campaign_record(key: str, raw: Any, warnings: list[str]) -> CampaignRecord | None:
    if not isinstance(raw, dict):
        warnings.append(f"Ignored malformed campaign record for '{key}'.")
        return None
    playset_slug = raw.get("playset_slug")
    campaign_playset_slug = raw.get("campaign_playset_slug")
    applied_at = raw.get("applied_at")
    recorded_at = raw.get("recorded_at")
    enabled_mod_ids = raw.get("enabled_mod_ids")
    mod_names = raw.get("mod_names")
    raw_frozen_refs = raw.get("frozen_refs")
    if (
        not isinstance(playset_slug, str)
        or (campaign_playset_slug is not None and not isinstance(campaign_playset_slug, str))
        or not _is_number(applied_at)
        or not _is_number(recorded_at)
        or not _is_str_list(enabled_mod_ids)
        or not _is_str_dict(mod_names)
        or (raw_frozen_refs is not None and not _is_str_dict(raw_frozen_refs))
    ):
        warnings.append(f"Ignored malformed campaign record fields for '{key}'.")
        return None
    return CampaignRecord(
        playset_slug=playset_slug,
        campaign_playset_slug=campaign_playset_slug,
        applied_at=float(applied_at),
        recorded_at=float(recorded_at),
        enabled_mod_ids=list(enabled_mod_ids),
        mod_names=dict(mod_names),
        frozen_refs=dict(raw_frozen_refs) if raw_frozen_refs is not None else {},
    )


class CampaignRecordStore:
    """Persistence store for `campaign_records.json` without an OS lockfile.

    Callers are responsible for serializing writes (e.g. via `state._lock`).
    """

    def __init__(self, data_root: Path) -> None:
        self.data_root = Path(data_root)
        self.records_path = self.data_root / CAMPAIGN_RECORDS_FILENAME

    def load(self) -> CampaignRecordsData:
        """Load `campaign_records.json`, handling missing, corrupt, and newer-schema files."""
        if not self.records_path.is_file():
            return CampaignRecordsData()

        try:
            text = self.records_path.read_text(encoding="utf-8-sig")
            raw = json.loads(text)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            return CampaignRecordsData(
                warnings=[f"Corrupt or unreadable {CAMPAIGN_RECORDS_FILENAME}: {exc}"],
                corrupt_path=self.records_path,
            )

        if not isinstance(raw, dict):
            return CampaignRecordsData(
                warnings=[f"Corrupt {CAMPAIGN_RECORDS_FILENAME}: root value must be a JSON object."],
                corrupt_path=self.records_path,
            )

        schema_version = raw.get("schema_version", CAMPAIGN_RECORDS_SCHEMA_VERSION)
        if isinstance(schema_version, bool) or not isinstance(schema_version, int):
            return CampaignRecordsData(
                warnings=[f"Corrupt {CAMPAIGN_RECORDS_FILENAME}: invalid schema_version."],
                corrupt_path=self.records_path,
            )

        if schema_version > CAMPAIGN_RECORDS_SCHEMA_VERSION:
            return CampaignRecordsData(
                schema_version=schema_version,
                warnings=[
                    f"{CAMPAIGN_RECORDS_FILENAME} uses newer schema_version {schema_version} "
                    f"(supported: {CAMPAIGN_RECORDS_SCHEMA_VERSION}). Refusing to overwrite."
                ],
                has_newer_schema=True,
            )

        warnings: list[str] = []
        last_applied = _parse_last_applied(raw.get("last_applied"), warnings)

        campaigns: dict[str, CampaignRecord] = {}
        raw_campaigns = raw.get("campaigns")
        if raw_campaigns is not None:
            if not isinstance(raw_campaigns, dict):
                warnings.append("Ignored malformed 'campaigns' map in campaign_records.json.")
            else:
                for key, value in raw_campaigns.items():
                    if not isinstance(key, str):
                        warnings.append("Ignored non-string campaign key in campaign_records.json.")
                        continue
                    parsed = _parse_campaign_record(key, value, warnings)
                    if parsed is not None:
                        campaigns[key] = parsed

        return CampaignRecordsData(
            schema_version=schema_version,
            last_applied=last_applied,
            campaigns=campaigns,
            warnings=warnings,
        )

    def _quarantine_corrupt_file(self) -> None:
        if not self.records_path.is_file():
            return
        ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        dest = self.data_root / f"{CAMPAIGN_RECORDS_FILENAME}.corrupt-{ts}"
        counter = 1
        while dest.exists():
            dest = self.data_root / f"{CAMPAIGN_RECORDS_FILENAME}.corrupt-{ts}-{counter}"
            counter += 1
        os.replace(self.records_path, dest)

    def _sweep_stale_tmp_files(self) -> None:
        prefix = f".{CAMPAIGN_RECORDS_FILENAME}."
        try:
            for entry in self.data_root.iterdir():
                if entry.name.startswith(prefix) and entry.name.endswith(".tmp"):
                    try:
                        entry.unlink(missing_ok=True)
                    except OSError:
                        pass
        except OSError:
            pass

    def save(self, data: CampaignRecordsData) -> None:
        """Persist `data` atomically, refusing newer schemas and quarantining corrupt files."""
        if data.has_newer_schema or data.schema_version > CAMPAIGN_RECORDS_SCHEMA_VERSION:
            raise CampaignRecordsSchemaError(
                f"Cannot overwrite {CAMPAIGN_RECORDS_FILENAME} with newer schema_version "
                f"{data.schema_version} (supported: {CAMPAIGN_RECORDS_SCHEMA_VERSION})."
            )

        need_quarantine = data.corrupt_path is not None
        if self.records_path.is_file():
            try:
                on_disk = json.loads(self.records_path.read_text(encoding="utf-8-sig"))
                if not isinstance(on_disk, dict):
                    need_quarantine = True
                else:
                    disk_ver = on_disk.get("schema_version", CAMPAIGN_RECORDS_SCHEMA_VERSION)
                    if isinstance(disk_ver, bool) or not isinstance(disk_ver, int):
                        need_quarantine = True
                    elif disk_ver > CAMPAIGN_RECORDS_SCHEMA_VERSION:
                        raise CampaignRecordsSchemaError(
                            f"On-disk {CAMPAIGN_RECORDS_FILENAME} has newer schema_version "
                            f"{disk_ver} (supported: {CAMPAIGN_RECORDS_SCHEMA_VERSION})."
                        )
            except CampaignRecordsSchemaError:
                raise
            except (OSError, json.JSONDecodeError, UnicodeDecodeError, ValueError):
                need_quarantine = True

        if need_quarantine:
            self._quarantine_corrupt_file()
            data.corrupt_path = None

        payload: dict[str, Any] = {
            "schema_version": CAMPAIGN_RECORDS_SCHEMA_VERSION,
            "last_applied": (
                {
                    "playset_slug": data.last_applied.playset_slug,
                    "applied_at": data.last_applied.applied_at,
                    "enabled_mod_ids": list(data.last_applied.enabled_mod_ids),
                    "mod_names": dict(data.last_applied.mod_names),
                    "frozen_refs": dict(data.last_applied.frozen_refs),
                }
                if data.last_applied is not None
                else None
            ),
            "campaigns": {
                key: {
                    "playset_slug": rec.playset_slug,
                    "campaign_playset_slug": rec.campaign_playset_slug,
                    "applied_at": rec.applied_at,
                    "recorded_at": rec.recorded_at,
                    "enabled_mod_ids": list(rec.enabled_mod_ids),
                    "mod_names": dict(rec.mod_names),
                    "frozen_refs": dict(rec.frozen_refs),
                }
                for key, rec in data.campaigns.items()
            },
        }
        atomic_write_json(self.records_path, payload)
        self._sweep_stale_tmp_files()

    @staticmethod
    def prune_missing_campaigns(
        data: CampaignRecordsData,
        existing_campaign_dirs: set[str],
    ) -> int:
        """Remove campaign records whose directory no longer exists under `save games/`."""
        missing = [key for key in data.campaigns if key not in existing_campaign_dirs]
        for key in missing:
            del data.campaigns[key]
        return len(missing)


def _enabled_mod_ids(playset: Playset) -> list[str]:
    return [
        item.registry_id
        for item in playset.items
        if item.type == "mod" and item.enabled and item.registry_id
    ]


def mod_name_sets_match(
    save_mod_names: Sequence[str],
    expected_mod_names: Sequence[str],
) -> bool:
    """Return True if save and expected mod names match exactly (case-folded) or normalized."""
    save_cf = {n.strip().casefold() for n in save_mod_names}
    expected_cf = {n.strip().casefold() for n in expected_mod_names}
    if save_cf == expected_cf:
        return True
    save_norm = {normalize_mod_name_for_match(n) for n in save_mod_names}
    expected_norm = {normalize_mod_name_for_match(n) for n in expected_mod_names}
    return save_norm == expected_norm


def compute_diff_vs_current(
    target_ids: Sequence[str],
    active_enabled_ids: Sequence[str],
    *,
    ordered: bool,
    missing_count: int,
) -> DiffVsCurrent:
    """Compute diff between installed target mod IDs and the currently active playset."""
    target_set = set(target_ids)
    active_set = set(active_enabled_ids)
    added_count = len(target_set - active_set)
    removed_count = len(active_set - target_set)
    reordered = False
    if ordered:
        target_common = [rid for rid in target_ids if rid in active_set]
        active_common = [rid for rid in active_enabled_ids if rid in target_set]
        reordered = target_common != active_common
    matches_current = (
        added_count == 0 and removed_count == 0 and not reordered and missing_count == 0
    )
    return DiffVsCurrent(
        added_count=added_count,
        removed_count=removed_count,
        reordered=reordered,
        matches_current=matches_current,
    )


def build_campaign_playset_slug_and_name(
    campaign_dir: str,
    empire_name: str,
    existing_playsets: Sequence[Playset],
    unique_slug_fn: Callable[[str], str],
    existing_binding: str | None = None,
) -> tuple[str, str]:
    """Return `(slug, display_name)` for a reusable campaign playset."""
    by_slug = {ps.slug: ps for ps in existing_playsets}
    if (
        existing_binding
        and existing_binding in by_slug
        and by_slug[existing_binding].source == "campaign"
        and not by_slug[existing_binding].finalized
    ):
        return existing_binding, by_slug[existing_binding].name

    base_slug = f"campaign-{slugify_name(campaign_dir, fallback='save')}"
    slug = unique_slug_fn(base_slug)

    base_name = f"{empire_name.strip() or campaign_dir} (campaign)"
    taken_names = {ps.name.casefold() for ps in existing_playsets}
    if base_name.casefold() not in taken_names:
        return slug, base_name

    short_dir = campaign_dir[:12].strip() or slug[-8:]
    candidate = f"{base_name} [{short_dir}]"
    if candidate.casefold() not in taken_names:
        return slug, candidate

    index = 2
    while f"{candidate} #{index}".casefold() in taken_names:
        index += 1
    return slug, f"{candidate} #{index}"


def _enabled_mod_pins(playset: Playset) -> dict[str, str]:
    return {
        item.registry_id: item.frozen_ref
        for item in playset.items
        if item.type == "mod" and item.enabled and item.registry_id and item.frozen_ref
    }


def resolve_campaign_match(
    meta: SaveMeta,
    records_data: CampaignRecordsData,
    playsets: Sequence[Playset],
    active_playset: Playset | None,
    descriptors: dict[str, ModDescriptor],
    *,
    compat_version: str | None = None,
    frozen_root: Path | None = None,
    effective_cache: dict[str, tuple[dict[str, ModDescriptor], list[str]]] | None = None,
) -> CampaignResolution:
    """Resolve a save campaign against recorded state, existing playsets, and descriptors."""
    by_slug = {ps.slug: ps for ps in playsets}
    active_enabled_ids = _enabled_mod_ids(active_playset) if active_playset is not None else []
    active_enabled_set = set(active_enabled_ids)

    def _effective_for_playset(ps: Playset | None) -> tuple[dict[str, ModDescriptor], list[str]]:
        if frozen_root is None or ps is None:
            return descriptors, []
        if effective_cache is not None and ps.slug in effective_cache:
            return effective_cache[ps.slug]
        from stellaris_codex.frozen_mods import resolve_descriptors_for_playset

        resolved = resolve_descriptors_for_playset(
            ps, descriptors, frozen_root, compat_version=compat_version
        )
        if effective_cache is not None:
            effective_cache[ps.slug] = resolved
        return resolved

    record = records_data.campaigns.get(meta.campaign_dir)
    existing_binding = record.campaign_playset_slug if record is not None else None

    def _fallback_target_name() -> str:
        if (
            existing_binding
            and existing_binding in by_slug
            and by_slug[existing_binding].source == "campaign"
            and not by_slug[existing_binding].finalized
        ):
            return by_slug[existing_binding].name
        return f"{meta.empire_name.strip() or meta.campaign_dir} (campaign)"

    # Step 1: Recorded campaign binding, or in-memory last_applied match (never writes on GET).
    candidate: CampaignRecord | LastAppliedRecord | None = None
    if record is not None and mod_name_sets_match(meta.mod_names, list(record.mod_names.values())):
        candidate = record
    elif (
        record is None
        and records_data.last_applied is not None
        and meta.mtime_epoch >= records_data.last_applied.applied_at
        and mod_name_sets_match(meta.mod_names, list(records_data.last_applied.mod_names.values()))
    ):
        candidate = records_data.last_applied

    if candidate is not None:
        cand_frozen_refs = {
            rid: candidate.frozen_refs[rid]
            for rid in candidate.enabled_mod_ids
            if rid in candidate.frozen_refs
        }
        matched_ps = by_slug.get(candidate.playset_slug)
        if matched_ps is not None and _enabled_mod_ids(matched_ps) == candidate.enabled_mod_ids:
            ps_pins = _enabled_mod_pins(matched_ps)
            conflicting_pin = any(
                rid in cand_frozen_refs and cand_frozen_refs[rid] != ps_pins.get(rid)
                for rid in candidate.enabled_mod_ids
            )
            if not conflicting_pin:
                eff_desc, missing_snaps = _effective_for_playset(matched_ps)
                installed_target_ids = [rid for rid in candidate.enabled_mod_ids if rid in eff_desc]
                missing_mod_names = [
                    candidate.mod_names.get(rid, rid)
                    for rid in candidate.enabled_mod_ids
                    if rid not in eff_desc
                ]
                diff = compute_diff_vs_current(
                    installed_target_ids,
                    active_enabled_ids,
                    ordered=True,
                    missing_count=len(missing_mod_names),
                )
                adopt_pins = any(
                    rid not in cand_frozen_refs and rid in ps_pins
                    for rid in candidate.enabled_mod_ids
                )
                return CampaignResolution(
                    match_kind="recorded_playset",
                    matched_playset_slug=matched_ps.slug,
                    matched_playset_name=matched_ps.name,
                    target_playset_name=matched_ps.name,
                    target_enabled_ids=installed_target_ids,
                    missing_mod_names=missing_mod_names,
                    ambiguous_mod_names=[],
                    probably_renamed=[],
                    diff_vs_current=diff,
                    source_playset_slug=candidate.playset_slug,
                    recorded_mod_names=dict(candidate.mod_names),
                    existing_campaign_playset_slug=existing_binding,
                    target_frozen_refs=dict(ps_pins),
                    adopt_playset_pins=adopt_pins,
                    missing_snapshot_refs=list(missing_snaps),
                )

        if frozen_root is not None and cand_frozen_refs:
            synth_ps = Playset(
                slug="__candidate__",
                name="__candidate__",
                source="campaign",
                updated_at="",
                items=[
                    PlaysetItem(
                        type="mod",
                        registry_id=rid,
                        enabled=True,
                        frozen_ref=cand_frozen_refs.get(rid),
                    )
                    for rid in candidate.enabled_mod_ids
                ],
            )
            eff_desc, missing_snaps = _effective_for_playset(synth_ps)
        else:
            eff_desc, missing_snaps = descriptors, []
        installed_target_ids = [rid for rid in candidate.enabled_mod_ids if rid in eff_desc]
        missing_mod_names = [
            candidate.mod_names.get(rid, rid)
            for rid in candidate.enabled_mod_ids
            if rid not in eff_desc
        ]
        diff = compute_diff_vs_current(
            installed_target_ids,
            active_enabled_ids,
            ordered=True,
            missing_count=len(missing_mod_names),
        )
        return CampaignResolution(
            match_kind="recorded_order",
            matched_playset_slug=None,
            matched_playset_name=None,
            target_playset_name=_fallback_target_name(),
            target_enabled_ids=installed_target_ids,
            missing_mod_names=missing_mod_names,
            ambiguous_mod_names=[],
            probably_renamed=[],
            diff_vs_current=diff,
            source_playset_slug=candidate.playset_slug,
            recorded_mod_names=dict(candidate.mod_names),
            existing_campaign_playset_slug=existing_binding,
            target_frozen_refs=dict(cand_frozen_refs),
            adopt_playset_pins=False,
            missing_snapshot_refs=list(missing_snaps),
        )

    # Step 2: Exact playset match (only when every enabled mod exists in descriptors).
    save_names_cf = {n.strip().casefold() for n in meta.mod_names}
    exact_matches: list[Playset] = []
    for ps in playsets:
        enabled_ids = _enabled_mod_ids(ps)
        eff_desc, _ = _effective_for_playset(ps)
        if not all(rid in eff_desc for rid in enabled_ids):
            continue
        ps_names_cf = {eff_desc[rid].name.strip().casefold() for rid in enabled_ids}
        if ps_names_cf == save_names_cf:
            exact_matches.append(ps)

    if exact_matches:
        chosen: Playset | None = None
        if active_playset is not None:
            for ps in exact_matches:
                if ps.slug == active_playset.slug:
                    chosen = ps
                    break
        if chosen is None:
            chosen = max(exact_matches, key=lambda ps: (ps.updated_at or "", ps.slug))
        enabled_ids = _enabled_mod_ids(chosen)
        chosen_desc, chosen_missing = _effective_for_playset(chosen)
        diff = compute_diff_vs_current(
            enabled_ids,
            active_enabled_ids,
            ordered=True,
            missing_count=0,
        )
        return CampaignResolution(
            match_kind="exact_playset_match",
            matched_playset_slug=chosen.slug,
            matched_playset_name=chosen.name,
            target_playset_name=chosen.name,
            target_enabled_ids=enabled_ids,
            missing_mod_names=[],
            ambiguous_mod_names=[],
            probably_renamed=[],
            diff_vs_current=diff,
            source_playset_slug=chosen.slug,
            recorded_mod_names={rid: chosen_desc[rid].name for rid in enabled_ids},
            existing_campaign_playset_slug=existing_binding,
            target_frozen_refs=_enabled_mod_pins(chosen),
            missing_snapshot_refs=list(chosen_missing),
        )

    # Step 3: sav_fallback with exact name matching, ambiguity handling, and renamed-mod fallback.
    exact_index: dict[str, list[ModDescriptor]] = {}
    norm_index: dict[str, list[ModDescriptor]] = {}
    for desc in sorted(descriptors.values(), key=lambda d: d.registry_id):
        cf_key = desc.name.strip().casefold()
        exact_index.setdefault(cf_key, []).append(desc)
        norm_key = normalize_mod_name_for_match(desc.name)
        if norm_key:
            norm_index.setdefault(norm_key, []).append(desc)

    target_ids: list[str] = []
    seen_target_ids: set[str] = set()
    missing_mod_names = []
    ambiguous_mod_names: list[str] = []
    probably_renamed: list[RenamedModMatch] = []
    recorded_mod_names: dict[str, str] = {}

    for save_name in meta.mod_names:
        cf_key = save_name.strip().casefold()
        hits = exact_index.get(cf_key, [])
        chosen_desc: ModDescriptor | None = None
        if len(hits) == 1:
            chosen_desc = hits[0]
        elif len(hits) > 1:
            in_active = [d for d in hits if d.registry_id in active_enabled_set]
            if len(in_active) == 1:
                chosen_desc = in_active[0]
            else:
                chosen_desc = hits[0]
                ambiguous_mod_names.append(save_name)
        else:
            norm_key = normalize_mod_name_for_match(save_name)
            nhits = norm_index.get(norm_key, []) if norm_key else []
            if len(nhits) == 1:
                chosen_desc = nhits[0]
                probably_renamed.append(
                    RenamedModMatch(
                        save_name=save_name,
                        matched_name=chosen_desc.name,
                        registry_id=chosen_desc.registry_id,
                    )
                )
            elif len(nhits) > 1:
                ambiguous_mod_names.append(save_name)
            else:
                missing_mod_names.append(save_name)

        if chosen_desc is not None and chosen_desc.registry_id not in seen_target_ids:
            seen_target_ids.add(chosen_desc.registry_id)
            target_ids.append(chosen_desc.registry_id)
            recorded_mod_names[chosen_desc.registry_id] = chosen_desc.name

    diff = compute_diff_vs_current(
        target_ids,
        active_enabled_ids,
        ordered=False,
        missing_count=len(missing_mod_names),
    )
    return CampaignResolution(
        match_kind="sav_fallback",
        matched_playset_slug=None,
        matched_playset_name=None,
        target_playset_name=_fallback_target_name(),
        target_enabled_ids=target_ids,
        missing_mod_names=missing_mod_names,
        ambiguous_mod_names=ambiguous_mod_names,
        probably_renamed=probably_renamed,
        diff_vs_current=diff,
        source_playset_slug=None,
        recorded_mod_names=recorded_mod_names,
        existing_campaign_playset_slug=existing_binding,
    )


def collect_auto_link_candidates(
    user_dir: Path,
    last_applied: LastAppliedRecord | None,
) -> tuple[list[AutoLinkCandidate], set[str] | None, list[str]]:
    """Scan save games outside `state._lock` for campaigns played under `last_applied`."""
    existing_dirs = list_campaign_dir_names(user_dir)
    if last_applied is None:
        return [], existing_dirs, []

    metas, warnings = scan_recent_campaigns(user_dir, min_mtime=last_applied.applied_at)
    expected_names = list(last_applied.mod_names.values())
    candidates: list[AutoLinkCandidate] = []
    for meta in metas:
        if meta.mtime_epoch >= last_applied.applied_at and mod_name_sets_match(
            meta.mod_names, expected_names
        ):
            candidates.append(
                AutoLinkCandidate(
                    campaign_dir=meta.campaign_dir,
                    source_applied_at=last_applied.applied_at,
                    source_record=last_applied,
                )
            )
    return candidates, existing_dirs, warnings


def apply_auto_link_candidates(
    data: CampaignRecordsData,
    candidates: Sequence[AutoLinkCandidate],
    existing_campaign_dirs: set[str] | None,
    *,
    now_epoch: float | None = None,
) -> bool:
    """Apply pre-lock auto-link candidates if `last_applied.applied_at` still matches."""
    changed = False
    if data.last_applied is not None:
        current_applied_at = data.last_applied.applied_at
        now_ts = time.time() if now_epoch is None else now_epoch
        for cand in candidates:
            if cand.source_applied_at != current_applied_at:
                continue
            existing = data.campaigns.get(cand.campaign_dir)
            if existing is not None and cand.source_applied_at <= existing.applied_at:
                continue
            src = cand.source_record
            data.campaigns[cand.campaign_dir] = CampaignRecord(
                playset_slug=src.playset_slug,
                campaign_playset_slug=(
                    existing.campaign_playset_slug if existing is not None else None
                ),
                applied_at=src.applied_at,
                recorded_at=now_ts,
                enabled_mod_ids=list(src.enabled_mod_ids),
                mod_names=dict(src.mod_names),
                frozen_refs=dict(src.frozen_refs),
            )
            changed = True

    # None: the save folder could not be read, so no campaign is known to be deleted
    if (
        existing_campaign_dirs is not None
        and CampaignRecordStore.prune_missing_campaigns(data, existing_campaign_dirs) > 0
    ):
        changed = True
    return changed
