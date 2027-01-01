"""Synchronize `<user_dir>/mod/ugc_<id>.mod` descriptors from Steam Workshop content."""

from __future__ import annotations

import os
import re
import shutil
import zipfile
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from stellaris_codex.formats.descriptor import parse_descriptor_file, parse_descriptor_text
from stellaris_codex.formats.vdf import parse_vdf
from stellaris_codex.model.types import ModDescriptor
from stellaris_codex.utils import atomic_write_text

_WORKSHOP_ID_RE = re.compile(r"^[1-9]\d*\Z")
_UGC_MOD_FILE_RE = re.compile(r"^ugc_([1-9]\d*)\.mod\Z")
_MAX_ARCHIVE_DESCRIPTOR_BYTES = 1_048_576
_MISSING_NAME_WARNING_PREFIX = "Missing 'name' field in "
_MAX_WORKSHOP_BACKUP_FOLDERS = 10


@dataclass
class WorkshopSyncResult:
    """Summary of a Steam Workshop descriptor synchronization pass."""

    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    pruned: list[str] = field(default_factory=list)
    unchanged_count: int = 0
    metadata_drift: list[str] = field(default_factory=list)
    skipped_non_mods: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    synced_at: str | None = None
    backup_dir: str | None = None


class _DescriptorBackup:
    """Lazily creates one timestamped backup folder outside `mod/` per sync pass."""

    def __init__(self, backup_root: Path | None) -> None:
        self._root = backup_root
        self._dir: Path | None = None

    @property
    def backup_dir(self) -> Path | None:
        return self._dir

    def save(self, src: Path) -> str | None:
        """Copy `src` into the backup folder. Return None on success or an error message."""
        if self._root is None:
            return "no backup location is configured"
        try:
            if self._dir is None:
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
                new_dir = self._root / stamp
                new_dir.mkdir(parents=True, exist_ok=False)
                self._dir = new_dir
            shutil.copy2(src, self._dir / src.name)
        except OSError as exc:
            return str(exc)
        return None

    def rotate(self) -> None:
        if self._root is None or not self._root.is_dir():
            return
        try:
            folders = sorted(p for p in self._root.iterdir() if p.is_dir())
        except OSError:
            return
        for old in folders[: max(0, len(folders) - _MAX_WORKSHOP_BACKUP_FOLDERS)]:
            shutil.rmtree(old, ignore_errors=True)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normcase_resolved(path: Path) -> Path:
    return Path(os.path.normcase(str(path.resolve())))


def _is_within_dir(candidate: Path, parent_dir: Path, *, strict: bool = False) -> bool:
    """Return True when resolved `candidate` resides inside resolved `parent_dir`."""
    try:
        cand_norm = _normcase_resolved(candidate)
        parent_norm = _normcase_resolved(parent_dir)
    except OSError:
        return False
    if strict and cand_norm == parent_norm:
        return False
    return cand_norm.is_relative_to(parent_norm)


def _paths_match(a: Path, b: Path) -> bool:
    try:
        return _normcase_resolved(a) == _normcase_resolved(b)
    except OSError:
        return False


def _escape_clausewitz_str(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _normalize_zip_entry_name(name: str) -> str:
    norm = name.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def _decode_descriptor_bytes(raw_bytes: bytes, source_label: str, warnings: list[str]) -> str:
    try:
        return raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        warnings.append(f"Invalid UTF-8 bytes replaced while reading {source_label}")
        return raw_bytes.decode("utf-8", errors="replace")


def _parse_workshop_descriptor(
    text: str,
    wid: str,
    source_name: str,
    *,
    user_dir: Path | None,
    warnings: list[str],
) -> tuple[ModDescriptor, str]:
    parsed = parse_descriptor_text(
        text,
        registry_id=f"mod/ugc_{wid}.mod",
        source_name=source_name,
        user_dir=user_dir,
        check_targets_on_disk=False,
    )
    resolved_name = parsed.name
    for warn in parsed.parse_warnings:
        if warn.startswith(_MISSING_NAME_WARNING_PREFIX):
            resolved_name = f"Workshop Mod {wid}"
        else:
            warnings.append(f"{source_name}: {warn}")
    return parsed, resolved_name


def _discover_wid_mod(
    wid: str,
    wid_dir: Path,
    warnings: list[str],
) -> tuple[str, tuple[ModDescriptor, str, Path | None, Path | None] | None]:
    """Classify `<workshop_dir>/<wid>` as `('mod' | 'non_mod' | 'invalid', payload)`."""
    loose_desc = wid_dir / "descriptor.mod"
    if loose_desc.is_file():
        try:
            raw_bytes = loose_desc.read_bytes()
        except OSError as exc:
            warnings.append(f"Failed to read Workshop descriptor {wid}/descriptor.mod: {exc}")
            return "invalid", None
        text = _decode_descriptor_bytes(raw_bytes, f"{wid}/descriptor.mod", warnings)
        parsed, name = _parse_workshop_descriptor(
            text, wid, f"{wid}/descriptor.mod", user_dir=wid_dir, warnings=warnings
        )
        if parsed.archive is not None:
            if not _is_within_dir(parsed.archive, wid_dir, strict=True) or not parsed.archive.is_file():
                warnings.append(
                    f"Skipped Workshop mod {wid}: invalid or missing archive target {parsed.archive}"
                )
                return "invalid", None
            return "mod", (parsed, name, None, parsed.archive.resolve())
        return "mod", (parsed, name, wid_dir.resolve(), None)

    try:
        entries = list(wid_dir.iterdir())
    except OSError as exc:
        warnings.append(f"Failed to scan Workshop directory {wid}: {exc}")
        return "invalid", None

    archive_candidates = sorted(
        (p for p in entries if p.is_file() and p.suffix.lower() in (".zip", ".bin")),
        key=lambda p: p.name,
    )
    for archive_file in archive_candidates:
        try:
            with zipfile.ZipFile(archive_file, "r") as zf:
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
                    continue
                if desc_info.file_size > _MAX_ARCHIVE_DESCRIPTOR_BYTES:
                    warnings.append(
                        f"Skipped oversized descriptor.mod in {wid}/{archive_file.name} "
                        f"({desc_info.file_size} bytes)"
                    )
                    continue
                with zf.open(desc_info, "r") as fh:
                    raw_bytes = fh.read(_MAX_ARCHIVE_DESCRIPTOR_BYTES + 1)
                if len(raw_bytes) > _MAX_ARCHIVE_DESCRIPTOR_BYTES:
                    warnings.append(
                        f"Skipped oversized descriptor.mod in {wid}/{archive_file.name} "
                        f"(exceeds {_MAX_ARCHIVE_DESCRIPTOR_BYTES} bytes)"
                    )
                    continue
        except (
            zipfile.BadZipFile,
            zlib.error,
            RuntimeError,
            OSError,
            NotImplementedError,
            EOFError,
        ) as exc:
            warnings.append(f"Failed to read Workshop archive {wid}/{archive_file.name}: {exc}")
            continue

        text = _decode_descriptor_bytes(
            raw_bytes, f"{wid}/{archive_file.name}:descriptor.mod", warnings
        )
        parsed, name = _parse_workshop_descriptor(
            text, wid, f"{wid}/{archive_file.name}:descriptor.mod", user_dir=None, warnings=warnings
        )
        return "mod", (parsed, name, None, archive_file.resolve())

    return "non_mod", None


def _format_mod_descriptor(
    parsed: ModDescriptor,
    desired_name: str,
    *,
    desired_path: Path | None,
    desired_archive: Path | None,
    remote_file_id: str | None = None,
) -> str:
    lines: list[str] = []
    if parsed.version:
        lines.append(f'version="{_escape_clausewitz_str(parsed.version)}"')
    if parsed.tags:
        lines.append("tags={")
        for tag in parsed.tags:
            lines.append(f'\t"{_escape_clausewitz_str(tag)}"')
        lines.append("}")
    lines.append(f'name="{_escape_clausewitz_str(desired_name)}"')
    if parsed.dependencies:
        lines.append("dependencies={")
        for dep in parsed.dependencies:
            lines.append(f'\t"{_escape_clausewitz_str(dep)}"')
        lines.append("}")
    if parsed.picture:
        lines.append(f'picture="{_escape_clausewitz_str(parsed.picture)}"')
    if parsed.supported_version:
        lines.append(f'supported_version="{_escape_clausewitz_str(parsed.supported_version)}"')
    for rp in parsed.replace_path:
        clean_rp = rp.replace("\\", "/").replace('"', "")
        if clean_rp:
            lines.append(f'replace_path="{clean_rp}"')
    if desired_archive is not None:
        lines.append(f'archive="{desired_archive.as_posix()}"')
    elif desired_path is not None:
        lines.append(f'path="{desired_path.as_posix()}"')
    if remote_file_id:
        lines.append(f'remote_file_id="{_escape_clausewitz_str(remote_file_id)}"')
    return "\n".join(lines) + "\n"


def _format_ugc_descriptor(
    parsed: ModDescriptor,
    name: str,
    wid: str,
    desired_path: Path | None,
    desired_archive: Path | None,
) -> str:
    return _format_mod_descriptor(
        parsed,
        name,
        desired_path=desired_path,
        desired_archive=desired_archive,
        remote_file_id=wid,
    )


def _is_valid_pointer(
    existing: ModDescriptor,
    wid: str,
    desired_path: Path | None,
    desired_archive: Path | None,
) -> bool:
    if existing.parse_warnings or existing.remote_file_id != wid:
        return False
    if desired_path is not None:
        return (
            existing.archive is None
            and existing.path is not None
            and _paths_match(existing.path, desired_path)
        )
    if desired_archive is not None:
        return (
            existing.path is None
            and existing.archive is not None
            and _paths_match(existing.archive, desired_archive)
        )
    return False


def _has_metadata_drift(existing: ModDescriptor, desired_name: str, parsed: ModDescriptor) -> bool:
    return (
        existing.name != desired_name
        or (existing.version or "") != (parsed.version or "")
        or existing.supported_version != parsed.supported_version
        or (existing.picture or "") != (parsed.picture or "")
        or existing.tags != parsed.tags
        or existing.dependencies != parsed.dependencies
        or existing.replace_path != parsed.replace_path
    )


def _targets_within_workshop(existing: ModDescriptor, workshop_dir: Path) -> bool:
    targets = [t for t in (existing.archive, existing.path) if t is not None]
    if not targets:
        return False
    return all(_is_within_dir(t, workshop_dir, strict=True) for t in targets)


def _load_acf_known_ids(appworkshop_acf: Path | None, warnings: list[str]) -> set[str] | None:
    if appworkshop_acf is None:
        return None
    if not appworkshop_acf.is_file():
        warnings.append(
            f"Skipped Workshop orphan pruning because appworkshop ACF was not found: {appworkshop_acf}"
        )
        return None
    try:
        parsed = parse_vdf(appworkshop_acf.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        warnings.append(
            f"Skipped Workshop orphan pruning because appworkshop ACF could not be parsed "
            f"({appworkshop_acf}): {exc}"
        )
        return None
    root = parsed.get("AppWorkshop")
    if not isinstance(root, dict):
        warnings.append(
            f"Skipped Workshop orphan pruning because appworkshop ACF lacks an AppWorkshop root "
            f"({appworkshop_acf})"
        )
        return None

    known_ids: set[str] = set()
    for section in ("WorkshopItemsInstalled", "NeedsDownload", "NeedsUpdate"):
        block = root.get(section)
        if isinstance(block, dict):
            known_ids.update(str(k) for k in block.keys())
    return known_ids


def _prune_orphan_descriptors(
    user_dir: Path,
    workshop_dir: Path,
    valid_wids: set[str],
    acf_known_ids: set[str],
    result: WorkshopSyncResult,
    backup: _DescriptorBackup,
) -> None:
    mod_dir = user_dir / "mod"
    if not mod_dir.is_dir():
        return
    try:
        mod_files = sorted(mod_dir.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        result.warnings.append(f"Failed to scan {mod_dir} for orphan Workshop descriptors: {exc}")
        return

    for mod_file in mod_files:
        if not mod_file.is_file():
            continue
        match = _UGC_MOD_FILE_RE.match(mod_file.name)
        if match is None:
            continue
        wid = match.group(1)
        if wid in valid_wids or wid in acf_known_ids or (workshop_dir / wid).exists():
            continue

        existing = parse_descriptor_file(mod_file, user_dir=user_dir)
        if not _targets_within_workshop(existing, workshop_dir):
            continue

        err = backup.save(mod_file)
        if err is not None:
            result.warnings.append(
                f"Skipped pruning mod/{mod_file.name}: could not back it up first ({err})."
            )
            continue
        try:
            mod_file.unlink()
        except OSError as exc:
            result.warnings.append(f"Failed to prune orphan descriptor mod/{mod_file.name}: {exc}")
            continue
        result.pruned.append(f"mod/{mod_file.name}")


def sync_workshop_descriptors(
    user_dir: Path,
    workshop_dir: Path,
    *,
    appworkshop_acf: Path | None = None,
    backup_root: Path | None = None,
) -> WorkshopSyncResult:
    """Synchronize `<user_dir>/mod/ugc_<id>.mod` files from `<workshop_dir>` safely.

    Before an existing descriptor is overwritten or deleted it is copied to
    `<backup_root>/<UTC timestamp>/`. If that copy fails (or `backup_root` is None)
    the file is left untouched and a warning is reported.
    """
    if user_dir is None or workshop_dir is None:
        return WorkshopSyncResult()
    user_dir = Path(user_dir)
    workshop_dir = Path(workshop_dir)
    acf_path = Path(appworkshop_acf) if appworkshop_acf is not None else None

    if not user_dir.is_dir() or not workshop_dir.is_dir():
        return WorkshopSyncResult()

    result = WorkshopSyncResult(synced_at=_utc_now_iso())
    backup = _DescriptorBackup(Path(backup_root) if backup_root is not None else None)

    try:
        ws_entries = sorted(workshop_dir.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        result.warnings.append(f"Failed to scan Workshop directory {workshop_dir}: {exc}")
        return result

    mod_dir = user_dir / "mod"
    if mod_dir.exists() and not mod_dir.is_dir():
        result.warnings.append(f"Expected directory at {mod_dir}, found non-directory.")
        return result

    valid_wids: set[str] = set()
    for entry in ws_entries:
        if not _WORKSHOP_ID_RE.match(entry.name) or not entry.is_dir():
            continue
        wid = entry.name
        kind, payload = _discover_wid_mod(wid, entry, result.warnings)
        if kind == "non_mod":
            result.skipped_non_mods.append(wid)
            continue
        if kind != "mod" or payload is None:
            continue

        parsed, desired_name, desired_path, desired_archive = payload
        valid_wids.add(wid)

        registry_id = f"mod/ugc_{wid}.mod"
        ugc_path = mod_dir / f"ugc_{wid}.mod"
        rendered = _format_ugc_descriptor(
            parsed, desired_name, wid, desired_path, desired_archive
        )

        if ugc_path.is_file():
            existing = parse_descriptor_file(ugc_path, user_dir=user_dir)
            if _is_valid_pointer(existing, wid, desired_path, desired_archive):
                result.unchanged_count += 1
                if _has_metadata_drift(existing, desired_name, parsed):
                    result.metadata_drift.append(registry_id)
                continue
            if not _targets_within_workshop(existing, workshop_dir):
                result.warnings.append(
                    f"Skipped updating {registry_id}: target is missing or outside workshop_dir."
                )
                continue
            err = backup.save(ugc_path)
            if err is not None:
                result.warnings.append(
                    f"Skipped updating {registry_id}: could not back it up first ({err})."
                )
                continue
            try:
                atomic_write_text(ugc_path, rendered)
            except OSError as exc:
                result.warnings.append(f"Failed to update {registry_id}: {exc}")
                continue
            result.updated.append(registry_id)
        elif ugc_path.exists():
            result.warnings.append(f"Skipped {registry_id}: existing entry is not a file.")
        else:
            try:
                atomic_write_text(ugc_path, rendered)
            except OSError as exc:
                result.warnings.append(f"Failed to create {registry_id}: {exc}")
                continue
            result.created.append(registry_id)

    acf_known_ids = _load_acf_known_ids(acf_path, result.warnings)
    if acf_known_ids is not None:
        _prune_orphan_descriptors(
            user_dir, workshop_dir, valid_wids, acf_known_ids, result, backup
        )

    if backup.backup_dir is not None:
        result.backup_dir = str(backup.backup_dir)
        backup.rotate()

    result.created.sort()
    result.updated.sort()
    result.pruned.sort()
    result.metadata_drift.sort()
    result.skipped_non_mods.sort()
    return result
