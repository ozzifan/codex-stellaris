"""Server-free per-mod record store, cross-process locking, and pure link enforcement."""

from __future__ import annotations

import json
import math
import os
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Literal

from stellaris_codex.model.types import ModDescriptor, Playset, PlaysetItem
from stellaris_codex.utils import atomic_write_json

if os.name == "nt":
    import msvcrt
else:
    import fcntl

MOD_RECORDS_FILENAME = "mod_records.json"
MOD_RECORDS_LOCK_FILENAME = "mod_records.json.lock"
SCHEMA_VERSION = 1
VALID_SOURCES = frozenset({"user", "steam", "patch"})
MAX_NOTES_LENGTH = 10_000
MAX_LINKS_PER_MOD = 200
MAX_QUOTE_LENGTH = 500
DEFAULT_LOCK_TIMEOUT_SEC = 2.0
DEFAULT_LOCK_POLL_INTERVAL_SEC = 0.015
DEFAULT_PERMISSION_BACKOFF = (0.015, 0.030, 0.045, 0.060)

LinkSource = Literal["user", "steam", "patch"]


class ModRecordsUnavailableError(OSError):
    """Raised when mod_records.json cannot be locked, read, or written."""


class ModRecordsSchemaError(ValueError):
    """Raised when mod_records.json uses an unsupported newer schema version."""


class LinkCycleError(ValueError):
    """Raised when adding a load-after link would introduce a cycle."""

    def __init__(self, cycle_ids: Sequence[str], message: str | None = None) -> None:
        self.cycle_ids: tuple[str, ...] = tuple(cycle_ids)
        if message is None:
            message = f"Adding this link would create a cycle: {' -> '.join(self.cycle_ids)}"
        super().__init__(message)


@dataclass
class LoadAfterLink:
    target: str
    source: LinkSource = "user"
    quote: str = ""
    mod_updated: int | None = None
    target_updated: int | None = None


@dataclass
class ModRecordData:
    load_after: list[LoadAfterLink] = field(default_factory=list)
    dismissed: list[str] = field(default_factory=list)
    notes: str = ""
    upstream_workshop_id: str | None = None
    upstream_registry_id: str | None = None
    upstream_updated: int | None = None
    forked_at: str | None = None


def _has_record_data(rec: ModRecordData) -> bool:
    return bool(
        rec.load_after
        or rec.dismissed
        or rec.notes.strip() != ""
        or rec.upstream_workshop_id
        or rec.upstream_registry_id
        or rec.upstream_updated is not None
        or rec.forked_at
    )


def active_fork_upstream_map(
    playset: Playset | None,
    records: Mapping[str, ModRecordData],
) -> dict[str, str]:
    """Map upstream registry ID -> active fork registry ID for enabled forks in ``playset``.

    Walks enabled mod items in load order so that if two enabled forks share one
    upstream, the last fork in load order wins (matching Stellaris's layer order).
    """
    if playset is None:
        return {}
    mapping: dict[str, str] = {}
    for item in playset.items:
        if item.type != "mod" or not item.enabled or not item.registry_id:
            continue
        rec = records.get(item.registry_id)
        if rec is not None and rec.upstream_registry_id:
            mapping[rec.upstream_registry_id] = item.registry_id
    return mapping


@dataclass
class LoadedModRecords:
    records: dict[str, ModRecordData]
    acyclic_links: dict[str, tuple[str, ...]]
    cycle_edges: set[tuple[str, str]]
    warnings: list[str]


@dataclass(frozen=True)
class LinkMove:
    registry_id: str
    mod_name: str
    anchor_registry_id: str
    anchor_mod_name: str
    from_pos: int
    to_pos: int


class _CorruptFileError(ValueError):
    """Internal sentinel indicating mod_records.json bytes are invalid and may be quarantined."""


def _is_exact_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _enabled_positions_1based(items: Sequence[PlaysetItem]) -> dict[str, int]:
    positions: dict[str, int] = {}
    pos = 0
    for item in items:
        if item.type == "mod" and item.enabled and item.registry_id:
            pos += 1
            if item.registry_id not in positions:
                positions[item.registry_id] = pos
    return positions


def _display_name(registry_id: str, descriptors: Mapping[str, ModDescriptor] | None) -> str:
    if descriptors is None:
        return registry_id
    desc = descriptors.get(registry_id)
    return desc.name if desc is not None else registry_id


def build_link_reachability(links: Mapping[str, Sequence[str]]) -> dict[str, set[str]]:
    """Return `{mod_id: set_of_transitive_targets}` for contradiction checks."""
    reach: dict[str, set[str]] = {}
    for mod_id, direct in links.items():
        visited: set[str] = set()
        stack = list(direct)
        while stack:
            cur = stack.pop()
            if cur == mod_id or cur in visited:
                continue
            visited.add(cur)
            nxt = links.get(cur)
            if nxt:
                stack.extend(nxt)
        reach[mod_id] = visited
    return reach


def enforce_links(
    items: Sequence[PlaysetItem],
    links: Mapping[str, Sequence[str]],
) -> tuple[list[PlaysetItem], list[tuple[str, str]]]:
    """Move each enabled linked mod that loads above one of its enabled targets to right below the lowest one."""
    result = [PlaysetItem(**asdict(i)) for i in items]
    moved_order: list[str] = []
    anchor_by_mod: dict[str, str] = {}

    def positions() -> dict[str, int]:
        out: dict[str, int] = {}
        for idx, item in enumerate(result):
            if item.type == "mod" and item.enabled and item.registry_id and item.registry_id not in out:
                out[item.registry_id] = idx
        return out

    max_passes = len(result) + 1
    for _ in range(max_passes):
        changed = False
        # Bottom-up scan preserves relative order of multiple mods linked to the same target
        # and makes the result independent of JSON key order in mod_records.json.
        current_pos = positions()
        candidates = [m for m in reversed(list(current_pos)) if m in links]
        for mod in candidates:
            pos = positions()
            present_targets = [t for t in links[mod] if t in pos]
            if not present_targets:
                continue
            anchor = max(present_targets, key=lambda t: pos[t])
            lowest = pos[anchor]
            if pos[mod] < lowest:
                result.insert(lowest, result.pop(pos[mod]))
                changed = True
                if mod not in anchor_by_mod:
                    moved_order.append(mod)
                anchor_by_mod[mod] = anchor
        if not changed:
            break

    return result, [(m, anchor_by_mod[m]) for m in moved_order]


def calculate_link_enforcement(
    items: Sequence[PlaysetItem],
    acyclic_links: Mapping[str, Sequence[str]] | None,
    descriptors: Mapping[str, ModDescriptor] | None = None,
) -> tuple[list[PlaysetItem], list[LinkMove]]:
    """Pure calculation returning `(new_items, link_moves)` without mutating disk or state."""
    if not acyclic_links:
        return [PlaysetItem(**asdict(i)) for i in items], []

    before_pos = _enabled_positions_1based(items)
    new_items, raw_moves = enforce_links(items, acyclic_links)
    after_pos = _enabled_positions_1based(new_items)

    link_moves: list[LinkMove] = []
    for mod_id, anchor_id in raw_moves:
        from_pos = before_pos.get(mod_id)
        to_pos = after_pos.get(mod_id)
        if from_pos is None or to_pos is None or from_pos == to_pos:
            continue
        link_moves.append(
            LinkMove(
                registry_id=mod_id,
                mod_name=_display_name(mod_id, descriptors),
                anchor_registry_id=anchor_id,
                anchor_mod_name=_display_name(anchor_id, descriptors),
                from_pos=from_pos,
                to_pos=to_pos,
            )
        )
    return new_items, link_moves


def _find_cycle_path(
    records: Mapping[str, ModRecordData],
    mod_id: str,
    target_id: str,
) -> list[str] | None:
    """Return `[mod_id, target_id, ..., mod_id]` if `target_id` already reaches `mod_id`."""
    queue: deque[list[str]] = deque([[target_id]])
    visited: set[str] = {target_id}
    while queue:
        path = queue.popleft()
        cur = path[-1]
        rec = records.get(cur)
        if rec is None:
            continue
        for link in rec.load_after:
            nxt = link.target
            if nxt == mod_id:
                return [mod_id, *path, mod_id]
            if nxt not in visited:
                visited.add(nxt)
                queue.append([*path, nxt])
    return None


def _filter_cycles(
    records: Mapping[str, ModRecordData],
) -> tuple[dict[str, tuple[str, ...]], set[tuple[str, str]], list[str]]:
    """Exclude self-loops and edges inside non-trivial SCCs from `acyclic_links`."""
    from stellaris_codex.playsets.sorter import _find_sccs

    adj: dict[str, list[str]] = {}
    node_set: set[str] = set()
    for mod_id, rec in records.items():
        if not rec.load_after:
            continue
        node_set.add(mod_id)
        targets = [link.target for link in rec.load_after]
        adj[mod_id] = targets
        node_set.update(targets)

    if not node_set:
        return {}, set(), []

    nodes = sorted(node_set)
    sccs = _find_sccs(nodes, adj)
    node_to_scc: dict[str, int] = {}
    nontrivial_sccs: dict[int, list[str]] = {}
    for idx, comp in enumerate(sccs):
        sorted_comp = sorted(comp)
        for node in sorted_comp:
            node_to_scc[node] = idx
        if len(sorted_comp) > 1:
            nontrivial_sccs[idx] = sorted_comp

    cycle_edges: set[tuple[str, str]] = set()
    warnings: list[str] = []
    self_loop_mods: list[str] = []

    for mod_id, rec in records.items():
        for link in rec.load_after:
            if link.target == mod_id:
                cycle_edges.add((mod_id, mod_id))
                self_loop_mods.append(mod_id)
            else:
                src_scc = node_to_scc.get(mod_id)
                dst_scc = node_to_scc.get(link.target)
                if src_scc is not None and src_scc == dst_scc and src_scc in nontrivial_sccs:
                    cycle_edges.add((mod_id, link.target))

    for mod_id in sorted(set(self_loop_mods)):
        warnings.append(f"Ignored self-loop load-after link on '{mod_id}'.")
    for scc_id in sorted(nontrivial_sccs):
        members = ", ".join(nontrivial_sccs[scc_id])
        warnings.append(f"Ignored load-after cycle involving: {members}.")

    acyclic_links: dict[str, tuple[str, ...]] = {}
    for mod_id, rec in records.items():
        kept = tuple(
            link.target for link in rec.load_after if (mod_id, link.target) not in cycle_edges
        )
        if kept:
            acyclic_links[mod_id] = kept

    return acyclic_links, cycle_edges, warnings


def _build_loaded(records: dict[str, ModRecordData], warnings: list[str]) -> LoadedModRecords:
    acyclic_links, cycle_edges, cycle_warnings = _filter_cycles(records)
    return LoadedModRecords(
        records=records,
        acyclic_links=acyclic_links,
        cycle_edges=cycle_edges,
        warnings=[*warnings, *cycle_warnings],
    )


def _empty_loaded(warnings: list[str] | None = None) -> LoadedModRecords:
    return LoadedModRecords(
        records={},
        acyclic_links={},
        cycle_edges=set(),
        warnings=list(warnings) if warnings else [],
    )


def _parse_and_validate_text(raw_text: str) -> LoadedModRecords:
    try:
        payload = json.loads(raw_text)
    except ValueError as exc:
        raise _CorruptFileError(f"Invalid JSON: {exc}") from exc

    if not isinstance(payload, dict):
        raise _CorruptFileError("Root JSON value must be an object.")

    schema_version = payload.get("schema_version")
    if not _is_exact_int(schema_version):
        raise _CorruptFileError("Missing or non-integer 'schema_version'.")
    if schema_version > SCHEMA_VERSION:
        raise ModRecordsSchemaError(
            f"Unsupported mod_records.json schema_version {schema_version} (max supported: {SCHEMA_VERSION})."
        )
    if schema_version < 1:
        raise _CorruptFileError(f"Invalid schema_version {schema_version}.")

    mods_raw = payload.get("mods")
    if not isinstance(mods_raw, dict):
        raise _CorruptFileError("Missing or non-object 'mods' field.")

    warnings: list[str] = []
    records: dict[str, ModRecordData] = {}

    for raw_key, raw_rec in mods_raw.items():
        if not isinstance(raw_key, str):
            warnings.append(f"Ignored non-string mod key {raw_key!r} in mod_records.json.")
            continue
        mod_id = raw_key.strip()
        if not mod_id or mod_id == "vanilla":
            warnings.append(f"Ignored invalid mod key {raw_key!r} in mod_records.json.")
            continue
        if not isinstance(raw_rec, dict):
            warnings.append(f"Dropped invalid record for '{mod_id}' (expected object).")
            continue

        # notes
        raw_notes = raw_rec.get("notes", "")
        if not isinstance(raw_notes, str):
            warnings.append(f"Reset invalid 'notes' for '{mod_id}' to empty string.")
            notes = ""
        else:
            notes = raw_notes

        # dismissed
        raw_dismissed = raw_rec.get("dismissed", [])
        dismissed: list[str] = []
        seen_dismissed: set[str] = set()
        if not isinstance(raw_dismissed, list):
            warnings.append(f"Reset invalid 'dismissed' for '{mod_id}' to empty list.")
        else:
            for item in raw_dismissed:
                if not isinstance(item, str):
                    warnings.append(f"Dropped non-string dismissed entry for '{mod_id}'.")
                    continue
                d_id = item.strip()
                if not d_id or d_id == "vanilla":
                    warnings.append(f"Dropped empty or invalid dismissed entry for '{mod_id}'.")
                    continue
                if d_id not in seen_dismissed:
                    seen_dismissed.add(d_id)
                    dismissed.append(d_id)

        # load_after
        raw_links = raw_rec.get("load_after", [])
        load_after: list[LoadAfterLink] = []
        seen_targets: set[str] = set()
        if not isinstance(raw_links, list):
            warnings.append(f"Reset invalid 'load_after' for '{mod_id}' to empty list.")
        else:
            for entry in raw_links:
                if not isinstance(entry, dict):
                    warnings.append(f"Dropped non-object load_after entry for '{mod_id}'.")
                    continue
                raw_target = entry.get("target")
                if not isinstance(raw_target, str):
                    warnings.append(f"Dropped load_after entry with invalid target for '{mod_id}'.")
                    continue
                target = raw_target.strip()
                if not target or target == "vanilla" or target == mod_id:
                    warnings.append(
                        f"Dropped invalid load_after target {raw_target!r} for '{mod_id}'."
                    )
                    continue
                if target in seen_targets:
                    continue
                seen_targets.add(target)

                if "source" in entry:
                    raw_source = entry["source"]
                    if isinstance(raw_source, str) and raw_source in VALID_SOURCES:
                        source: LinkSource = raw_source  # type: ignore[assignment]
                    else:
                        warnings.append(
                            f"Defaulted invalid source {raw_source!r} on '{mod_id}' -> '{target}' to 'user'."
                        )
                        source = "user"
                else:
                    source = "user"

                raw_quote = entry.get("quote", "")
                quote = raw_quote if isinstance(raw_quote, str) else ""

                raw_mod_ts = entry.get("mod_updated")
                mod_updated = raw_mod_ts if _is_exact_int(raw_mod_ts) else None

                raw_tgt_ts = entry.get("target_updated")
                target_updated = raw_tgt_ts if _is_exact_int(raw_tgt_ts) else None

                load_after.append(
                    LoadAfterLink(
                        target=target,
                        source=source,
                        quote=quote,
                        mod_updated=mod_updated,
                        target_updated=target_updated,
                    )
                )

        raw_uw = raw_rec.get("upstream_workshop_id")
        upstream_workshop_id = raw_uw.strip() if isinstance(raw_uw, str) and raw_uw.strip() else None

        raw_ur = raw_rec.get("upstream_registry_id")
        upstream_registry_id = raw_ur.strip() if isinstance(raw_ur, str) and raw_ur.strip() else None

        raw_uu = raw_rec.get("upstream_updated")
        upstream_updated = raw_uu if _is_exact_int(raw_uu) else None

        raw_fa = raw_rec.get("forked_at")
        forked_at = raw_fa.strip() if isinstance(raw_fa, str) and raw_fa.strip() else None

        if mod_id in records:
            existing = records[mod_id]
            existing_targets = {lnk.target for lnk in existing.load_after}
            for lnk in load_after:
                if lnk.target not in existing_targets:
                    existing_targets.add(lnk.target)
                    existing.load_after.append(lnk)
            existing_dismissed = set(existing.dismissed)
            for d_id in dismissed:
                if d_id not in existing_dismissed:
                    existing_dismissed.add(d_id)
                    existing.dismissed.append(d_id)
            if not existing.notes and notes:
                existing.notes = notes
            if existing.upstream_workshop_id is None and upstream_workshop_id is not None:
                existing.upstream_workshop_id = upstream_workshop_id
            if existing.upstream_registry_id is None and upstream_registry_id is not None:
                existing.upstream_registry_id = upstream_registry_id
            if existing.upstream_updated is None and upstream_updated is not None:
                existing.upstream_updated = upstream_updated
            if existing.forked_at is None and forked_at is not None:
                existing.forked_at = forked_at
        else:
            records[mod_id] = ModRecordData(
                load_after=load_after,
                dismissed=dismissed,
                notes=notes,
                upstream_workshop_id=upstream_workshop_id,
                upstream_registry_id=upstream_registry_id,
                upstream_updated=upstream_updated,
                forked_at=forked_at,
            )

    return _build_loaded(records, warnings)


class ModRecordStore:
    """Cross-process locked JSON store for `<data_root>/mod_records.json`."""

    def __init__(
        self,
        data_root: Path,
        *,
        read_only: bool = False,
        lock_timeout_sec: float = DEFAULT_LOCK_TIMEOUT_SEC,
        lock_poll_interval_sec: float = DEFAULT_LOCK_POLL_INTERVAL_SEC,
        permission_backoff: Sequence[float] = DEFAULT_PERMISSION_BACKOFF,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.data_root = Path(data_root)
        self.records_path = self.data_root / MOD_RECORDS_FILENAME
        self.lock_path = self.data_root / MOD_RECORDS_LOCK_FILENAME
        self.read_only = read_only
        self.lock_timeout_sec = lock_timeout_sec
        self.lock_poll_interval_sec = lock_poll_interval_sec
        self.permission_backoff = tuple(permission_backoff)
        self._sleep_fn = sleep_fn
        self._thread_lock = threading.RLock()
        self._lock_owner: int | None = None
        self._lock_depth: int = 0
        self._lock_fh: BinaryIO | None = None

    def _require_writable(self) -> None:
        if self.read_only:
            raise PermissionError("Cannot modify mod_records.json in read-only mode.")

    def _try_acquire_os_lock(self, fh: BinaryIO) -> None:
        if os.name == "nt":
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _release_os_lock(self, fh: BinaryIO) -> None:
        if os.name == "nt":
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    @contextmanager
    def _file_lock(self) -> Iterator[None]:
        self._require_writable()
        tid = threading.get_ident()
        with self._thread_lock:
            if self._lock_depth > 0 and self._lock_owner == tid:
                self._lock_depth += 1
                try:
                    yield
                finally:
                    self._lock_depth -= 1
                return

            fh: BinaryIO | None = None
            acquired = False
            try:
                try:
                    self.data_root.mkdir(parents=True, exist_ok=True)
                    fh = open(self.lock_path, "a+b")
                    if os.name == "nt":
                        fh.seek(0, os.SEEK_END)
                        if fh.tell() == 0:
                            fh.write(b"\0")
                            fh.flush()
                except OSError as exc:
                    if fh is not None:
                        fh.close()
                        fh = None
                    raise ModRecordsUnavailableError(
                        f"Failed to open lockfile {self.lock_path}: {exc}"
                    ) from exc

                if self.lock_poll_interval_sec > 0:
                    max_attempts = max(
                        1, int(math.ceil(self.lock_timeout_sec / self.lock_poll_interval_sec))
                    )
                else:
                    max_attempts = 1

                for attempt in range(max_attempts):
                    try:
                        self._try_acquire_os_lock(fh)
                        acquired = True
                        break
                    except OSError as exc:
                        if attempt + 1 >= max_attempts:
                            raise ModRecordsUnavailableError(
                                f"Timed out acquiring lock {self.lock_path}: {exc}"
                            ) from exc
                        self._sleep_fn(self.lock_poll_interval_sec)

                self._lock_owner = tid
                self._lock_depth = 1
                self._lock_fh = fh
                yield
            finally:
                if acquired and fh is not None:
                    self._lock_owner = None
                    self._lock_depth = 0
                    self._lock_fh = None
                    try:
                        self._release_os_lock(fh)
                    except OSError:
                        pass
                if fh is not None:
                    try:
                        fh.close()
                    except OSError:
                        pass

    def _read_text_with_retry(self) -> str:
        delays: tuple[float, ...] = (*self.permission_backoff, 0.0)
        for idx, delay in enumerate(delays):
            try:
                return self.records_path.read_text(encoding="utf-8-sig")
            except FileNotFoundError:
                raise
            except UnicodeDecodeError as exc:
                raise _CorruptFileError(f"Invalid UTF-8 encoding: {exc}") from exc
            except PermissionError as exc:
                if idx >= len(self.permission_backoff):
                    raise ModRecordsUnavailableError(
                        f"Permission denied reading {self.records_path}: {exc}"
                    ) from exc
                self._sleep_fn(delay)
            except OSError as exc:
                raise ModRecordsUnavailableError(
                    f"Failed reading {self.records_path}: {exc}"
                ) from exc
        raise ModRecordsUnavailableError(f"Failed reading {self.records_path}.")

    def _write_records_locked(self, records: Mapping[str, ModRecordData]) -> None:
        mods_payload: dict[str, dict[str, Any]] = {}
        for mod_id in sorted(records):
            rec = records[mod_id]
            if not _has_record_data(rec):
                continue
            entry_payload: dict[str, Any] = {
                "load_after": [
                    {
                        "target": lnk.target,
                        "source": lnk.source,
                        "quote": lnk.quote,
                        "mod_updated": lnk.mod_updated,
                        "target_updated": lnk.target_updated,
                    }
                    for lnk in rec.load_after
                ],
                "dismissed": list(rec.dismissed),
                "notes": rec.notes,
            }
            if rec.upstream_workshop_id is not None:
                entry_payload["upstream_workshop_id"] = rec.upstream_workshop_id
            if rec.upstream_registry_id is not None:
                entry_payload["upstream_registry_id"] = rec.upstream_registry_id
            if rec.upstream_updated is not None:
                entry_payload["upstream_updated"] = rec.upstream_updated
            if rec.forked_at is not None:
                entry_payload["forked_at"] = rec.forked_at
            mods_payload[mod_id] = entry_payload
        payload = {"schema_version": SCHEMA_VERSION, "mods": mods_payload}

        try:
            self.data_root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ModRecordsUnavailableError(
                f"Failed to create data directory {self.data_root}: {exc}"
            ) from exc

        delays: tuple[float, ...] = (*self.permission_backoff, 0.0)
        for idx, delay in enumerate(delays):
            try:
                atomic_write_json(self.records_path, payload)
                return
            except PermissionError as exc:
                if idx >= len(self.permission_backoff):
                    raise ModRecordsUnavailableError(
                        f"Permission denied writing {self.records_path}: {exc}"
                    ) from exc
                self._sleep_fn(delay)
            except OSError as exc:
                raise ModRecordsUnavailableError(
                    f"Failed writing {self.records_path}: {exc}"
                ) from exc

    def _quarantine_file_locked(self, reason: str) -> str:
        base_name = f"{MOD_RECORDS_FILENAME}.corrupt.{_utc_stamp()}"
        dest = self.data_root / base_name
        suffix = 1
        while dest.exists():
            dest = self.data_root / f"{base_name}-{suffix}"
            suffix += 1
        try:
            os.replace(self.records_path, dest)
        except OSError as exc:
            raise ModRecordsUnavailableError(
                f"Failed to quarantine corrupt {self.records_path}: {exc}"
            ) from exc
        return f"Quarantined corrupt {MOD_RECORDS_FILENAME} to {dest.name}: {reason}"

    def _load_internal(self) -> LoadedModRecords:
        try:
            return _parse_and_validate_text(self._read_text_with_retry())
        except FileNotFoundError:
            return _empty_loaded()
        except _CorruptFileError as exc:
            if self.read_only:
                return _empty_loaded([f"Corrupt {MOD_RECORDS_FILENAME} ignored (read-only): {exc}"])
            with self._file_lock():
                try:
                    return _parse_and_validate_text(self._read_text_with_retry())
                except FileNotFoundError:
                    return _empty_loaded(
                        [f"Corrupt {MOD_RECORDS_FILENAME} was already quarantined by another process."]
                    )
                except _CorruptFileError as re_exc:
                    warning = self._quarantine_file_locked(str(re_exc))
                    return _empty_loaded([warning])

    def load(self) -> LoadedModRecords:
        """Read and validate mod_records.json fresh from disk."""
        return self._load_internal()

    def load_acyclic_links_safe(self) -> tuple[dict[str, tuple[str, ...]], list[str]]:
        """Fail-open loader returning `(acyclic_links, warnings)` for playset enforcement callers."""
        try:
            loaded = self.load()
            return loaded.acyclic_links, loaded.warnings
        except (ModRecordsUnavailableError, ModRecordsSchemaError, OSError) as exc:
            return {}, [f"Could not load {MOD_RECORDS_FILENAME}: {exc}"]

    def add_link(
        self,
        mod_id: str,
        target_id: str,
        *,
        source: str = "user",
        quote: str = "",
        mod_updated: int | None = None,
        target_updated: int | None = None,
    ) -> LoadedModRecords:
        """Add or upsert a load-after link, preserving existing source and non-None timestamps."""
        self._require_writable()
        clean_mod = mod_id.strip()
        clean_target = target_id.strip()
        if not clean_mod or clean_mod == "vanilla":
            raise ValueError(f"Invalid mod_id: {mod_id!r}")
        if not clean_target or clean_target == "vanilla":
            raise ValueError(f"Invalid target_id: {target_id!r}")
        if clean_mod == clean_target:
            raise ValueError(f"Cannot link '{clean_mod}' to itself.")
        if source not in VALID_SOURCES:
            raise ValueError(f"Invalid link source: {source!r}")
        quote = (quote or "").strip()[:MAX_QUOTE_LENGTH]

        with self._file_lock():
            loaded = self._load_internal()
            records = loaded.records
            warnings = loaded.warnings
            rec = records.get(clean_mod)
            if rec is None:
                rec = ModRecordData()
                records[clean_mod] = rec

            for existing in rec.load_after:
                if existing.target == clean_target:
                    changed = False
                    if existing.mod_updated is None and mod_updated is not None:
                        existing.mod_updated = mod_updated
                        changed = True
                    if existing.target_updated is None and target_updated is not None:
                        existing.target_updated = target_updated
                        changed = True
                    if not existing.quote and quote:
                        existing.quote = quote
                        changed = True
                    if clean_target in rec.dismissed:
                        rec.dismissed = [d for d in rec.dismissed if d != clean_target]
                        changed = True
                    if changed:
                        self._write_records_locked(records)
                    return _build_loaded(records, warnings)

            if len(rec.load_after) >= MAX_LINKS_PER_MOD:
                raise ValueError(
                    f"Mod '{clean_mod}' already has the maximum of {MAX_LINKS_PER_MOD} load-after links."
                )

            cycle_path = _find_cycle_path(records, clean_mod, clean_target)
            if cycle_path is not None:
                raise LinkCycleError(cycle_path)

            if clean_target in rec.dismissed:
                rec.dismissed = [d for d in rec.dismissed if d != clean_target]

            rec.load_after.append(
                LoadAfterLink(
                    target=clean_target,
                    source=source,  # type: ignore[arg-type]
                    quote=quote,
                    mod_updated=mod_updated,
                    target_updated=target_updated,
                )
            )
            self._write_records_locked(records)
            return _build_loaded(records, warnings)

    def dismiss_suggestion(self, mod_id: str, target_id: str) -> LoadedModRecords:
        """Persist `target_id` in `mod_id`'s `dismissed` list so suggestions stay suppressed."""
        self._require_writable()
        clean_mod = mod_id.strip()
        clean_target = target_id.strip()
        if not clean_mod or clean_mod == "vanilla":
            raise ValueError(f"Invalid mod_id: {mod_id!r}")
        if not clean_target or clean_target == "vanilla":
            raise ValueError(f"Invalid target_id: {target_id!r}")
        if clean_mod == clean_target:
            raise ValueError(f"Cannot dismiss '{clean_mod}' for itself.")

        with self._file_lock():
            loaded = self._load_internal()
            records = loaded.records
            warnings = loaded.warnings
            rec = records.get(clean_mod)
            if rec is None:
                rec = ModRecordData()
                records[clean_mod] = rec
            if clean_target in rec.dismissed:
                return _build_loaded(records, warnings)
            if len(rec.dismissed) >= MAX_LINKS_PER_MOD:
                raise ValueError(
                    f"Mod '{clean_mod}' already has the maximum of {MAX_LINKS_PER_MOD} dismissed suggestions."
                )
            rec.dismissed.append(clean_target)
            self._write_records_locked(records)
            return _build_loaded(records, warnings)

    def remove_link(self, mod_id: str, target_id: str) -> tuple[bool, LoadedModRecords]:
        """Remove `target_id` from `mod_id`'s `load_after` list."""
        self._require_writable()
        clean_mod = mod_id.strip()
        clean_target = target_id.strip()
        with self._file_lock():
            loaded = self._load_internal()
            records = loaded.records
            warnings = loaded.warnings
            rec = records.get(clean_mod)
            if rec is None:
                return False, loaded
            before = len(rec.load_after)
            rec.load_after = [lnk for lnk in rec.load_after if lnk.target != clean_target]
            if len(rec.load_after) == before:
                return False, loaded
            if not _has_record_data(rec):
                records.pop(clean_mod, None)
            self._write_records_locked(records)
            return True, _build_loaded(records, warnings)

    def mark_link_checked(
        self,
        mod_id: str,
        target_id: str,
        *,
        mod_updated: int | None,
        target_updated: int | None,
    ) -> tuple[bool, LoadedModRecords]:
        """Overwrite stored timestamps for an existing load-after link."""
        self._require_writable()
        clean_mod = mod_id.strip()
        clean_target = target_id.strip()
        with self._file_lock():
            loaded = self._load_internal()
            records = loaded.records
            warnings = loaded.warnings
            rec = records.get(clean_mod)
            if rec is None:
                return False, loaded
            for lnk in rec.load_after:
                if lnk.target == clean_target:
                    lnk.mod_updated = mod_updated
                    lnk.target_updated = target_updated
                    self._write_records_locked(records)
                    return True, _build_loaded(records, warnings)
            return False, loaded

    def set_notes(self, mod_id: str, notes: str) -> LoadedModRecords:
        """Set or clear notes for `mod_id` (enforcing `MAX_NOTES_LENGTH`)."""
        self._require_writable()
        clean_mod = mod_id.strip()
        if not clean_mod or clean_mod == "vanilla":
            raise ValueError(f"Invalid mod_id: {mod_id!r}")
        if len(notes) > MAX_NOTES_LENGTH:
            raise ValueError(
                f"Notes exceed maximum length of {MAX_NOTES_LENGTH} characters."
            )
        with self._file_lock():
            loaded = self._load_internal()
            records = loaded.records
            warnings = loaded.warnings
            rec = records.get(clean_mod)
            if rec is None:
                if notes.strip() == "":
                    return loaded
                rec = ModRecordData(notes=notes)
                records[clean_mod] = rec
            else:
                rec.notes = notes
                if not _has_record_data(rec):
                    records.pop(clean_mod, None)
            self._write_records_locked(records)
            return _build_loaded(records, warnings)

    def delete_mod_and_inbound_links(self, mod_id: str) -> tuple[bool, LoadedModRecords]:
        """Remove `mod_id`'s own record and all inbound `load_after` / `dismissed` references."""
        self._require_writable()
        clean_mod = mod_id.strip()
        with self._file_lock():
            loaded = self._load_internal()
            records = loaded.records
            warnings = loaded.warnings
            if not clean_mod or clean_mod == "vanilla":
                return False, loaded
            changed = records.pop(clean_mod, None) is not None
            empty_keys: list[str] = []
            for other_id, rec in records.items():
                before_links = len(rec.load_after)
                rec.load_after = [lnk for lnk in rec.load_after if lnk.target != clean_mod]
                before_dismissed = len(rec.dismissed)
                rec.dismissed = [d for d in rec.dismissed if d != clean_mod]
                if len(rec.load_after) != before_links or len(rec.dismissed) != before_dismissed:
                    changed = True
                if not _has_record_data(rec):
                    empty_keys.append(other_id)
            for key in empty_keys:
                records.pop(key, None)
            if changed:
                self._write_records_locked(records)
                return True, _build_loaded(records, warnings)
            return False, loaded

    def upsert_fork_record(
        self,
        mod_id: str,
        *,
        upstream_workshop_id: str | None = None,
        upstream_registry_id: str | None = None,
        upstream_updated: int | None = None,
        forked_at: str | None = None,
    ) -> LoadedModRecords:
        """Store or update upstream fork metadata for ``mod_id`` under the cross-process lock."""
        self._require_writable()
        clean_mod = mod_id.strip()
        if not clean_mod or clean_mod == "vanilla":
            raise ValueError(f"Invalid mod_id: {mod_id!r}")
        if upstream_updated is not None and not _is_exact_int(upstream_updated):
            raise ValueError(
                f"Invalid upstream_updated: {upstream_updated!r} (expected int or None)."
            )
        clean_uw = upstream_workshop_id.strip() if isinstance(upstream_workshop_id, str) and upstream_workshop_id.strip() else None
        clean_ur = upstream_registry_id.strip() if isinstance(upstream_registry_id, str) and upstream_registry_id.strip() else None
        clean_fa = forked_at.strip() if isinstance(forked_at, str) and forked_at.strip() else None
        with self._file_lock():
            loaded = self._load_internal()
            records = loaded.records
            warnings = loaded.warnings
            rec = records.get(clean_mod)
            if rec is None:
                rec = ModRecordData()
                records[clean_mod] = rec
            if upstream_workshop_id is not None:
                rec.upstream_workshop_id = clean_uw
            if upstream_registry_id is not None:
                rec.upstream_registry_id = clean_ur
            if upstream_updated is not None:
                rec.upstream_updated = upstream_updated
            if forked_at is not None:
                rec.forked_at = clean_fa
            if not _has_record_data(rec):
                records.pop(clean_mod, None)
            self._write_records_locked(records)
            return _build_loaded(records, warnings)

    def record_fork_and_copy_links(
        self,
        fork_id: str,
        upstream_id: str,
        *,
        upstream_workshop_id: str,
        upstream_updated: int | None,
        forked_at: str,
    ) -> tuple[LoadedModRecords, int, int, int]:
        """Atomically record a fork's metadata, copy upstream notes/links/dismissals, and copy inbound links.

        Never moves or removes links targeting ``upstream_id`` so other playsets keep their order.
        Returns ``(loaded, copied_links_count, skipped_cycle_copies, skipped_limit_copies)``.
        """
        self._require_writable()
        clean_fork = fork_id.strip()
        clean_upstream = upstream_id.strip()
        if not clean_fork or clean_fork == "vanilla":
            raise ValueError(f"Invalid fork_id: {fork_id!r}")
        if not clean_upstream or clean_upstream == "vanilla":
            raise ValueError(f"Invalid upstream_id: {upstream_id!r}")
        if clean_fork == clean_upstream:
            raise ValueError("fork_id and upstream_id must differ.")
        if upstream_updated is not None and not _is_exact_int(upstream_updated):
            raise ValueError(
                f"Invalid upstream_updated: {upstream_updated!r} (expected int or None)."
            )

        with self._file_lock():
            loaded = self._load_internal()
            records = loaded.records
            warnings = loaded.warnings
            upstream_rec = records.get(clean_upstream)
            fork_rec = records.get(clean_fork)
            if fork_rec is None:
                fork_rec = ModRecordData()
                records[clean_fork] = fork_rec

            fork_rec.upstream_workshop_id = upstream_workshop_id.strip()
            fork_rec.upstream_registry_id = clean_upstream
            fork_rec.upstream_updated = upstream_updated
            fork_rec.forked_at = forked_at.strip()

            copied_links_count = 0
            skipped_cycle_copies = 0
            skipped_limit_copies = 0

            if upstream_rec is not None:
                if not fork_rec.notes and upstream_rec.notes:
                    fork_rec.notes = upstream_rec.notes

                existing_dismissed = set(fork_rec.dismissed)
                for d_id in upstream_rec.dismissed:
                    if d_id == clean_fork or d_id in existing_dismissed:
                        continue
                    if len(fork_rec.dismissed) >= MAX_LINKS_PER_MOD:
                        break
                    fork_rec.dismissed.append(d_id)
                    existing_dismissed.add(d_id)

                existing_targets = {lnk.target for lnk in fork_rec.load_after}
                for lnk in upstream_rec.load_after:
                    if lnk.target == clean_fork or lnk.target in existing_targets:
                        continue
                    if len(fork_rec.load_after) >= MAX_LINKS_PER_MOD:
                        skipped_limit_copies += 1
                        continue
                    if _find_cycle_path(records, clean_fork, lnk.target) is not None:
                        skipped_cycle_copies += 1
                        continue
                    fork_rec.load_after.append(
                        LoadAfterLink(
                            target=lnk.target,
                            source=lnk.source,
                            quote=lnk.quote,
                            mod_updated=lnk.mod_updated,
                            target_updated=lnk.target_updated,
                        )
                    )
                    existing_targets.add(lnk.target)
                    copied_links_count += 1

            for other_id, other_rec in records.items():
                if other_id in (clean_fork, clean_upstream):
                    continue
                src_link = next(
                    (lnk for lnk in other_rec.load_after if lnk.target == clean_upstream),
                    None,
                )
                if src_link is None:
                    continue
                if any(lnk.target == clean_fork for lnk in other_rec.load_after):
                    continue
                if len(other_rec.load_after) >= MAX_LINKS_PER_MOD:
                    skipped_limit_copies += 1
                    continue
                if _find_cycle_path(records, other_id, clean_fork) is not None:
                    skipped_cycle_copies += 1
                    continue
                other_rec.load_after.append(
                    LoadAfterLink(
                        target=clean_fork,
                        source=src_link.source,
                        quote=src_link.quote,
                        mod_updated=src_link.mod_updated,
                        target_updated=src_link.target_updated,
                    )
                )
                copied_links_count += 1

            self._write_records_locked(records)
            return (
                _build_loaded(records, warnings),
                copied_links_count,
                skipped_cycle_copies,
                skipped_limit_copies,
            )
