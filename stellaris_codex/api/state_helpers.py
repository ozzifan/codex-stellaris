"""Pure helper functions extracted from `CodexState` for version parsing, ACF times, and mod serialization."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from stellaris_codex.formats.vdf import parse_vdf
from stellaris_codex.model.types import ModDescriptor
from stellaris_codex.validate.rules import VersionSignal, classify_version_detail

_TARGET_VERSION_RE = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?$")
_COMMON_TARGET_VERSIONS = ("4.6", "4.5", "4.4", "4.3", "4.2", "4.1", "4.0", "3.14")


def normalize_target_game_version(value: str | None) -> str | None:
    """Normalize a user-chosen target Stellaris version (or None for auto/installed)."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None
    if cleaned[0] in ("v", "V"):
        cleaned = cleaned[1:].strip()
    if cleaned.endswith(".*"):
        cleaned = cleaned[:-2].strip()
    elif cleaned.endswith("*"):
        cleaned = cleaned[:-1].rstrip(".").strip()
    m = _TARGET_VERSION_RE.match(cleaned)
    if m is None:
        raise ValueError(
            f"Invalid Stellaris version {value!r}; expected M.m or M.m.p (e.g. '4.6' or '4.5.4')."
        )
    major, minor, patch = int(m.group(1)), int(m.group(2)), m.group(3)
    if patch is not None:
        return f"{major}.{minor}.{int(patch)}"
    return f"{major}.{minor}"


def parse_acf_workshop_times(acf_path: Path | None) -> tuple[dict[str, int], dict[str, int]]:
    """Extract (installed_times, latest_times) from Steam's `appworkshop_281990.acf`."""
    installed_times: dict[str, int] = {}
    latest_times: dict[str, int] = {}
    if acf_path is None or not acf_path.is_file():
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


def build_mod_summary_payload(
    desc: ModDescriptor,
    *,
    user_dir: Path | None,
    acf_installed_times: dict[str, int],
    acf_latest_times: dict[str, int],
    steam_items: dict[str, dict[str, Any]],
    win_count: int,
    loss_count: int,
    include_description: bool = False,
    version_signal: VersionSignal | None = None,
) -> dict[str, Any]:
    """Serialize a `ModDescriptor` and its Steam/conflict metadata for API responses."""
    wid = desc.remote_file_id
    steam_entry = steam_items.get(wid) if wid else None
    local_ts = acf_installed_times.get(wid) if wid else None
    if local_ts is None and user_dir is not None:
        mod_file = user_dir / desc.registry_id
        if mod_file.is_file():
            try:
                local_ts = int(mod_file.stat().st_mtime)
            except OSError:
                local_ts = None

    steam_ts = None
    if steam_entry and steam_entry.get("time_updated") is not None:
        try:
            steam_ts = int(steam_entry["time_updated"])
        except (TypeError, ValueError):
            steam_ts = None
    elif wid and wid in acf_latest_times:
        steam_ts = acf_latest_times[wid]

    is_outdated = bool(steam_ts is not None and local_ts is not None and steam_ts > local_ts)

    steam_payload: dict[str, Any] | None = None
    if steam_entry is not None:
        steam_payload = {
            "publishedfileid": steam_entry.get("publishedfileid"),
            "title": steam_entry.get("title", ""),
            "time_updated": steam_entry.get("time_updated"),
            "file_size": steam_entry.get("file_size"),
            "preview_url": steam_entry.get("preview_url", ""),
            "tags": steam_entry.get("tags", []),
        }
        if include_description:
            steam_payload["description"] = steam_entry.get("description", "")

    sig = (
        version_signal
        if version_signal is not None
        else VersionSignal(version_detail=classify_version_detail(desc.supported_version, None))
    )

    return {
        "registry_id": desc.registry_id,
        "name": desc.name,
        "supported_version": desc.supported_version,
        "version_status": desc.version_status,
        "version_detail": sig.version_detail,
        "steam_delisted": sig.steam_delisted,
        "author_warning": sig.author_warning,
        "warning_snippet": sig.warning_snippet,
        "confirmed_for_game": sig.confirmed_for_game,
        "confirmed_match": sig.confirmed_match,
        "confirmed_snippet": sig.confirmed_snippet,
        "steam_updated_at": sig.steam_updated_at,
        "remote_file_id": desc.remote_file_id,
        "tags": desc.tags,
        "picture": desc.picture,
        "version": desc.version,
        "path": str(desc.path) if desc.path else None,
        "archive": str(desc.archive) if desc.archive else None,
        "is_archive": desc.archive is not None,
        "replace_path": desc.replace_path,
        "dependencies": desc.dependencies,
        "parse_warnings": desc.parse_warnings,
        "steam": steam_payload,
        "is_outdated": is_outdated,
        "win_count": win_count,
        "loss_count": loss_count,
    }
