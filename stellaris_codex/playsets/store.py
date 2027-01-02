from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, TypeVar
from uuid import uuid4

from stellaris_codex.frozen_refs import expected_store_key_for_registry_id, validate_frozen_ref
from stellaris_codex.model.types import ModDescriptor, Playset, PlaysetItem
from stellaris_codex.utils import atomic_write_json as _atomic_write_json
from stellaris_codex.utils import slugify_name as _base_slugify_name

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*\Z")
_SNAPSHOT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*\Z")
_UGC_RE = re.compile(r"ugc_(\d+)\.mod$", re.IGNORECASE)

_T = TypeVar("_T")

MAX_SNAPSHOTS_PER_PLAYSET = 25
AUTO_EDIT_COALESCE_SECONDS = 10.0

SnapshotReason = Literal[
    "auto_edit",
    "manual",
    "pre_restore",
    "pre_fix_deps",
    "pre_reorder_conflict",
    "pre_enforce_links",
    "pre_set_live",
]


class PlaysetFinalizedError(Exception):
    """Raised when attempting to mutate mods, load order, or pins of a finalized playset."""


@dataclass
class PlaysetSnapshot:
    snapshot_id: str
    slug: str
    name: str
    created_at: str
    reason: str
    label: str = ""
    mod_count: int = 0
    enabled_count: int = 0
    items: list[PlaysetItem] = field(default_factory=list)
    finalized: bool = False
    finalized_at: str | None = None
    finalized_game_version: str | None = None


def validate_slug(slug: str) -> str:
    """Validate that a playset slug matches ^[a-z0-9][a-z0-9_-]*$ to prevent path traversal."""
    if not isinstance(slug, str) or not _SLUG_RE.match(slug):
        raise ValueError(f"Invalid playset slug: {slug!r}")
    return slug


def validate_snapshot_id(snapshot_id: str) -> str:
    """Validate that a snapshot ID matches ^[a-z0-9][a-z0-9_-]*$ to prevent path traversal."""
    if not isinstance(snapshot_id, str) or not _SNAPSHOT_ID_RE.match(snapshot_id):
        raise ValueError(f"Invalid snapshot id: {snapshot_id!r}")
    return snapshot_id


def _slugify_name(name: str, fallback: str = "imported-playset") -> str:
    return _base_slugify_name(name, fallback=fallback)


def _item_from_dict(raw: dict[str, Any]) -> PlaysetItem:
    item_type = raw.get("type", "mod")
    if item_type == "separator":
        return PlaysetItem(
            type="separator",
            id=raw.get("id"),
            title=raw.get("title", ""),
            collapsed=bool(raw.get("collapsed", False)),
            color=raw.get("color"),
        )
    raw_frozen = raw.get("frozen_ref")
    frozen_ref = raw_frozen if isinstance(raw_frozen, str) and raw_frozen else None
    return PlaysetItem(
        type="mod",
        registry_id=raw.get("registry_id"),
        enabled=bool(raw.get("enabled", True)),
        note=str(raw.get("note", "")),
        frozen_ref=frozen_ref,
    )


def _playset_from_dict(raw: dict[str, Any]) -> Playset:
    slug = validate_slug(str(raw["slug"]))
    items = [_item_from_dict(item) for item in raw.get("items", [])]
    raw_overrides = raw.get("missing_dep_override_patch_ids", [])
    overrides = (
        [rid for rid in raw_overrides if isinstance(rid, str) and rid]
        if isinstance(raw_overrides, list)
        else []
    )
    launcher_id = raw.get("launcher_playset_id")
    raw_fin_at = raw.get("finalized_at")
    raw_fin_ver = raw.get("finalized_game_version")
    return Playset(
        slug=slug,
        name=str(raw.get("name", slug)),
        source=str(raw.get("source", "manual")),
        updated_at=str(raw.get("updated_at", "")),
        items=items,
        missing_dep_override_patch_ids=overrides,
        launcher_playset_id=launcher_id if isinstance(launcher_id, str) and launcher_id else None,
        finalized=bool(raw.get("finalized", False)),
        finalized_at=raw_fin_at if isinstance(raw_fin_at, str) and raw_fin_at else None,
        finalized_game_version=raw_fin_ver if isinstance(raw_fin_ver, str) and raw_fin_ver else None,
    )


def _snapshot_from_dict(raw: dict[str, Any]) -> PlaysetSnapshot:
    slug = validate_slug(str(raw["slug"]))
    snapshot_id = validate_snapshot_id(str(raw["snapshot_id"]))
    items = [_item_from_dict(item) for item in raw.get("items", [])]
    mod_count = sum(1 for item in items if item.type == "mod")
    enabled_count = sum(1 for item in items if item.type == "mod" and item.enabled)
    raw_fin_at = raw.get("finalized_at")
    raw_fin_ver = raw.get("finalized_game_version")
    return PlaysetSnapshot(
        snapshot_id=snapshot_id,
        slug=slug,
        name=str(raw.get("name", slug)),
        created_at=str(raw.get("created_at", "")),
        reason=str(raw.get("reason", "manual")),
        label=str(raw.get("label", "")),
        mod_count=int(raw.get("mod_count", mod_count)),
        enabled_count=int(raw.get("enabled_count", enabled_count)),
        items=items,
        finalized=bool(raw.get("finalized", False)),
        finalized_at=raw_fin_at if isinstance(raw_fin_at, str) and raw_fin_at else None,
        finalized_game_version=raw_fin_ver if isinstance(raw_fin_ver, str) and raw_fin_ver else None,
    )


def _parse_utc(ts: str) -> datetime:
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _items_equal(a: list[PlaysetItem], b: list[PlaysetItem]) -> bool:
    return [asdict(item) for item in a] == [asdict(item) for item in b]


def find_duplicate_mod_registry_ids(items: Sequence[PlaysetItem]) -> list[str]:
    """Return duplicate non-empty `registry_id`s across `item.type == 'mod'` items in encounter order."""
    seen: set[str] = set()
    dups: list[str] = []
    dup_set: set[str] = set()
    for item in items:
        if item.type != "mod" or not item.registry_id:
            continue
        reg = str(item.registry_id).strip()
        if not reg:
            continue
        if reg in seen:
            if reg not in dup_set:
                dup_set.add(reg)
                dups.append(reg)
        else:
            seen.add(reg)
    return dups


def drop_duplicate_mods(items: Sequence[PlaysetItem]) -> list[PlaysetItem]:
    """Keep the first mod item for each `registry_id`; imports use this, edits reject duplicates."""
    seen: set[str] = set()
    kept: list[PlaysetItem] = []
    for item in items:
        reg = str(item.registry_id or "").strip()
        if item.type == "mod" and reg:
            if reg in seen:
                continue
            seen.add(reg)
        kept.append(item)
    return kept


def _finalized_mod_signature(items: Sequence[PlaysetItem]) -> tuple[tuple[str, bool, str | None], ...]:
    return tuple(
        (item.registry_id or "", item.enabled, item.frozen_ref)
        for item in items
        if item.type == "mod"
    )


def parse_and_validate_playset_items(
    raw_items: Sequence[Any],
    existing_items: Sequence[PlaysetItem] | None = None,
) -> list[PlaysetItem]:
    """Strictly parse and validate an incoming playset items sequence before persisting."""
    if isinstance(raw_items, (str, bytes, bytearray)) or not isinstance(raw_items, Sequence):
        raise ValueError("Playset items must be a list of item objects.")

    existing_frozen_by_reg: dict[str, str | None] = {}
    if existing_items is not None:
        for existing in existing_items:
            if existing.type == "mod" and existing.registry_id:
                existing_frozen_by_reg[existing.registry_id] = existing.frozen_ref

    items: list[PlaysetItem] = []
    seen_sep_ids: set[str] = set()

    for idx, raw in enumerate(raw_items):
        if not isinstance(raw, dict):
            raise ValueError(f"Playset item at index {idx} must be an object.")

        raw_type = raw.get("type")
        if raw_type is None:
            item_type = "mod"
        elif isinstance(raw_type, str) and raw_type in ("mod", "separator"):
            item_type = raw_type
        else:
            raise ValueError(
                f"Playset item at index {idx} has invalid type {raw_type!r}; expected 'mod' or 'separator'."
            )

        if item_type == "mod":
            raw_reg = raw.get("registry_id")
            if not isinstance(raw_reg, str) or not raw_reg.strip():
                raise ValueError(f"Mod item at index {idx} requires a non-empty string registry_id.")
            reg_id = raw_reg.strip()

            raw_enabled = raw.get("enabled")
            if raw_enabled is None:
                enabled = True
            elif isinstance(raw_enabled, bool):
                enabled = raw_enabled
            else:
                raise ValueError(
                    f"Mod item at index {idx} requires boolean enabled, got {type(raw_enabled).__name__}."
                )

            raw_note = raw.get("note")
            if raw_note is None:
                note = ""
            elif isinstance(raw_note, str):
                note = raw_note
            else:
                raise ValueError(
                    f"Mod item at index {idx} requires string note, got {type(raw_note).__name__}."
                )

            if "frozen_ref" not in raw:
                frozen_ref = existing_frozen_by_reg.get(reg_id)
            else:
                raw_frozen = raw.get("frozen_ref")
                if raw_frozen is None:
                    frozen_ref = None
                elif not isinstance(raw_frozen, str):
                    raise ValueError(
                        f"Mod item at index {idx} requires string or null frozen_ref, got {type(raw_frozen).__name__}."
                    )
                else:
                    store_key, _digest = validate_frozen_ref(raw_frozen)
                    expected_key = expected_store_key_for_registry_id(reg_id)
                    if expected_key is None:
                        raise ValueError(
                            f"Mod item at index {idx} ({reg_id}) cannot be pinned to a frozen version."
                        )
                    if store_key != expected_key:
                        raise ValueError(
                            f"Mod item at index {idx} ({reg_id}) frozen_ref store key "
                            f"{store_key!r} does not match expected {expected_key!r}."
                        )
                    frozen_ref = raw_frozen

            items.append(
                PlaysetItem(
                    type="mod",
                    registry_id=reg_id,
                    enabled=enabled,
                    note=note,
                    frozen_ref=frozen_ref,
                )
            )
        else:
            raw_id = raw.get("id")
            if raw_id is not None and not isinstance(raw_id, str):
                raise ValueError(
                    f"Separator item at index {idx} requires string id, got {type(raw_id).__name__}."
                )

            raw_title = raw.get("title")
            if raw_title is None:
                title = ""
            elif isinstance(raw_title, str):
                title = raw_title
            else:
                raise ValueError(
                    f"Separator item at index {idx} requires string title, got {type(raw_title).__name__}."
                )

            raw_color = raw.get("color")
            if raw_color is not None and not isinstance(raw_color, str):
                raise ValueError(
                    f"Separator item at index {idx} requires string color, got {type(raw_color).__name__}."
                )

            raw_collapsed = raw.get("collapsed")
            if raw_collapsed is None:
                collapsed = False
            elif isinstance(raw_collapsed, bool):
                collapsed = raw_collapsed
            else:
                raise ValueError(
                    f"Separator item at index {idx} requires boolean collapsed, got {type(raw_collapsed).__name__}."
                )

            sep_id = raw_id.strip() if isinstance(raw_id, str) else ""
            while not sep_id or sep_id in seen_sep_ids:
                sep_id = f"sep-{uuid4().hex[:8]}"
            seen_sep_ids.add(sep_id)

            items.append(
                PlaysetItem(
                    type="separator",
                    id=sep_id,
                    title=title,
                    collapsed=collapsed,
                    color=raw_color,
                )
            )

    dups = find_duplicate_mod_registry_ids(items)
    if dups:
        raise ValueError(f"Duplicate mod registry_id in playset: {dups[0]}")

    return items


def _read_json_dir(folder: Path, parse: Callable[[Any], _T]) -> list[_T]:
    """Parse every `*.json` in `folder`, skipping files that cannot be read."""
    parsed: list[_T] = []
    for path in sorted(folder.glob("*.json")):
        if not path.is_file():
            continue
        try:
            parsed.append(parse(json.loads(path.read_text(encoding="utf-8"))))
        except FileNotFoundError:
            continue  # deleted while listing
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue  # `unreadable_files` names them
    return parsed


def find_unreadable(
    paths: Iterable[Path],
    load: Callable[[Path], object],
    known_good: dict[Path, tuple[int, int]],
) -> list[Path]:
    """The files that `load` cannot read. `known_good` spares unchanged files a second read."""
    bad: list[Path] = []
    for path in paths:
        try:
            stat = path.stat()
            signature = (stat.st_mtime_ns, stat.st_size)
            if known_good.get(path) != signature:
                load(path)
                known_good[path] = signature
        except FileNotFoundError:
            continue  # deleted while listing
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            bad.append(path)
    return bad


class DamagedPlaysetFileError(ValueError):
    """A playset or snapshot file exists but cannot be read. The file is never overwritten."""


def _load_file(path: Path, parse: Callable[[Any], _T]) -> _T:
    try:
        return parse(json.loads(path.read_text(encoding="utf-8")))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise DamagedPlaysetFileError(f"The file is damaged and was left as it is: {path}") from exc


class PlaysetStore:
    """JSON-backed storage for Codex playsets."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._known_good: dict[Path, tuple[int, int]] = {}

    def _snapshots_dir(self, slug: str) -> Path:
        return self.root / ".snapshots" / validate_slug(slug)

    def list_playsets(self) -> list[Playset]:
        if not self.root.exists():
            return []
        return _read_json_dir(self.root, _playset_from_dict)

    def claimed_launcher_ids(self, except_slug: str) -> set[str]:
        """Launcher playset ids that the other readable playsets are linked to."""
        return {
            ps.launcher_playset_id
            for ps in self.list_playsets()
            if ps.slug != except_slug and ps.launcher_playset_id
        }

    def unreadable_files(self) -> list[Path]:
        """Playset and snapshot files that the lists skip because they cannot be read."""


        def load(path: Path) -> object:
            parse = _playset_from_dict if path.parent == self.root else _snapshot_from_dict
            return parse(json.loads(path.read_text(encoding="utf-8")))

        paths = [*sorted(self.root.glob("*.json")), *sorted(self.root.glob(".snapshots/*/*.json"))]
        return find_unreadable((p for p in paths if p.is_file()), load, self._known_good)

    def get_playset(self, slug: str) -> Playset:
        slug = validate_slug(slug)
        path = self.root / f"{slug}.json"
        if not path.is_file():
            raise FileNotFoundError(f"Playset not found: {slug}")
        return _load_file(path, _playset_from_dict)

    def save_playset(
        self,
        playset: Playset,
        create_auto_snapshot: bool = True,
        *,
        allow_finalized_mutation: bool = False,
    ) -> Path:
        validate_slug(playset.slug)
        path = self.root / f"{playset.slug}.json"
        if path.is_file():
            existing = _load_file(path, _playset_from_dict)
            if existing.finalized and not allow_finalized_mutation:
                if playset.finalized != existing.finalized or (
                    _finalized_mod_signature(playset.items) != _finalized_mod_signature(existing.items)
                ):
                    raise PlaysetFinalizedError(
                        f"Playset '{playset.slug}' is finalized. Un-finalize it before editing "
                        "its mods, load order, or frozen versions."
                    )
            if create_auto_snapshot and (
                existing.name != playset.name or not _items_equal(existing.items, playset.items)
            ):
                now = datetime.now(timezone.utc)
                snaps = self.list_snapshots(playset.slug)
                if snaps and snaps[0].reason == "auto_edit":
                    try:
                        age = (now - _parse_utc(snaps[0].created_at)).total_seconds()
                    except ValueError:
                        age = AUTO_EDIT_COALESCE_SECONDS + 1.0
                    # Within the window, keep the pre-burst snapshot so Undo reverts the whole burst.
                    if age > AUTO_EDIT_COALESCE_SECONDS:
                        self.create_snapshot(playset.slug, reason="auto_edit", playset=existing)
                else:
                    self.create_snapshot(playset.slug, reason="auto_edit", playset=existing)

        payload = asdict(playset)
        _atomic_write_json(path, payload)
        return path

    def delete_playset(self, slug: str) -> bool:
        slug = validate_slug(slug)
        path = self.root / f"{slug}.json"
        snap_dir = self._snapshots_dir(slug)
        if snap_dir.exists():
            shutil.rmtree(snap_dir, ignore_errors=True)
        if path.is_file():
            path.unlink()
            return True
        return False

    def _write_snapshot(
        self,
        snapshot_id: str,
        slug: str,
        playset: Playset,
        reason: str,
        label: str,
        now: datetime,
    ) -> PlaysetSnapshot:
        mod_count = sum(1 for item in playset.items if item.type == "mod")
        enabled_count = sum(1 for item in playset.items if item.type == "mod" and item.enabled)
        snap = PlaysetSnapshot(
            snapshot_id=snapshot_id,
            slug=slug,
            name=playset.name,
            created_at=now.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            reason=reason,
            label=label,
            mod_count=mod_count,
            enabled_count=enabled_count,
            items=[PlaysetItem(**asdict(item)) for item in playset.items],
            finalized=playset.finalized,
            finalized_at=playset.finalized_at,
            finalized_game_version=playset.finalized_game_version,
        )
        snap_path = self._snapshots_dir(slug) / f"{snapshot_id}.json"
        _atomic_write_json(snap_path, asdict(snap))
        return snap

    def _prune_snapshots(self, slug: str) -> None:
        snaps = list(reversed(self.list_snapshots(slug)))  # oldest first
        snap_dir = self._snapshots_dir(slug)
        while len(snaps) > MAX_SNAPSHOTS_PER_PLAYSET:
            non_manual_idx = next((i for i, s in enumerate(snaps) if s.reason != "manual"), None)
            victim_idx = non_manual_idx if non_manual_idx is not None else 0
            victim = snaps.pop(victim_idx)
            (snap_dir / f"{victim.snapshot_id}.json").unlink(missing_ok=True)

    def list_snapshots(self, slug: str) -> list[PlaysetSnapshot]:
        snap_dir = self._snapshots_dir(slug)
        if not snap_dir.is_dir():
            return []
        snaps = _read_json_dir(snap_dir, _snapshot_from_dict)

        def _sort_key(s: PlaysetSnapshot) -> tuple[datetime, str]:
            try:
                dt = _parse_utc(s.created_at)
            except ValueError:
                dt = datetime.min.replace(tzinfo=timezone.utc)
            return (dt, s.snapshot_id)

        snaps.sort(key=_sort_key, reverse=True)
        return snaps

    def get_snapshot(self, slug: str, snapshot_id: str) -> PlaysetSnapshot:
        slug = validate_slug(slug)
        snapshot_id = validate_snapshot_id(snapshot_id)
        path = self._snapshots_dir(slug) / f"{snapshot_id}.json"
        if not path.is_file():
            raise FileNotFoundError(f"Snapshot not found: {slug}/{snapshot_id}")
        return _load_file(path, _snapshot_from_dict)

    def create_snapshot(
        self,
        slug: str,
        reason: str = "manual",
        label: str = "",
        playset: Playset | None = None,
    ) -> PlaysetSnapshot:
        slug = validate_slug(slug)
        target_playset = playset if playset is not None else self.get_playset(slug)
        now = datetime.now(timezone.utc)
        snapshot_id = f"{now:%Y%m%d-%H%M%S-%f}-{uuid4().hex[:6]}"
        snap = self._write_snapshot(
            snapshot_id=snapshot_id,
            slug=slug,
            playset=target_playset,
            reason=reason,
            label=label,
            now=now,
        )
        self._prune_snapshots(slug)
        return snap

    def restore_snapshot(self, slug: str, snapshot_id: str) -> Playset:
        slug = validate_slug(slug)
        snapshot_id = validate_snapshot_id(snapshot_id)
        target = self.get_snapshot(slug, snapshot_id)
        current = self.get_playset(slug)
        if current.finalized and (
            _finalized_mod_signature(target.items) != _finalized_mod_signature(current.items)
        ):
            raise PlaysetFinalizedError(
                f"Playset '{current.slug}' is finalized. Un-finalize it before editing "
                "its mods, load order, or frozen versions."
            )
        self.create_snapshot(
            slug,
            reason="pre_restore",
            label=f"Before restoring {snapshot_id}",
            playset=current,
        )
        restored = Playset(
            slug=slug,
            name=target.name,
            source=current.source,
            updated_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            items=[PlaysetItem(**asdict(item)) for item in target.items],
            missing_dep_override_patch_ids=list(current.missing_dep_override_patch_ids),
            launcher_playset_id=current.launcher_playset_id,
            finalized=current.finalized,
            finalized_at=current.finalized_at,
            finalized_game_version=current.finalized_game_version,
        )
        self.save_playset(restored, create_auto_snapshot=False)
        return restored

    def export_paradox_json(
        self,
        playset: Playset,
        mod_lookup: dict[str, tuple[str | None, str] | ModDescriptor] | None = None,
    ) -> tuple[dict[str, Any], list[str]]:
        """Export playset to Paradox/Irony JSON format, skipping local-only mods with a warning."""
        mods_out: list[dict[str, Any]] = []
        warnings: list[str] = []
        lookup = mod_lookup or {}
        position = 0

        for item in playset.items:
            if item.type != "mod" or not item.registry_id:
                continue

            entry = lookup.get(item.registry_id)
            if isinstance(entry, ModDescriptor):
                steam_id = entry.remote_file_id
                display_name = entry.name
            elif isinstance(entry, tuple):
                steam_id, display_name = entry
            else:
                match = _UGC_RE.search(item.registry_id)
                steam_id = match.group(1) if match else None
                display_name = item.registry_id

            if not steam_id:
                warnings.append(f"Skipped local-only mod without steamId: {item.registry_id}")
                continue

            mods_out.append(
                {
                    "displayName": display_name,
                    "enabled": bool(item.enabled),
                    "position": position,
                    "steamId": str(steam_id),
                }
            )
            position += 1

        return {"game": "stellaris", "name": playset.name, "mods": mods_out}, warnings

    def import_paradox_json(
        self,
        data: dict[str, Any],
        slug: str | None = None,
        descriptors: dict[str, ModDescriptor] | None = None,
        source: str = "paradox:json",
    ) -> Playset:
        """Import a Paradox/Irony JSON playset payload into a Codex Playset."""
        name = str(data.get("name") or "Imported Playset")
        resolved_slug = validate_slug(slug) if slug is not None else validate_slug(_slugify_name(name))

        steam_to_registry: dict[str, str] = {}
        if descriptors:
            for desc in descriptors.values():
                if desc.remote_file_id:
                    steam_to_registry[str(desc.remote_file_id)] = desc.registry_id

        raw_mods = data.get("mods") or []
        if not isinstance(raw_mods, list):
            raise ValueError("The playset's 'mods' must be a list.")
        positions: list[int] = []
        for idx, mod_entry in enumerate(raw_mods):
            if not isinstance(mod_entry, dict):
                raise ValueError(f"Entry {idx} in 'mods' must be an object.")
            try:
                positions.append(int(mod_entry.get("position", idx)))
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"Entry {idx} in 'mods' has a position that is not a number.") from exc
        indexed_mods = sorted(enumerate(raw_mods), key=lambda pair: (positions[pair[0]], pair[0]))

        items: list[PlaysetItem] = []
        for _, mod_entry in indexed_mods:
            steam_id = str(mod_entry.get("steamId") or "").strip()
            if not steam_id:
                continue
            registry_id = steam_to_registry.get(steam_id, f"mod/ugc_{steam_id}.mod")
            items.append(
                PlaysetItem(
                    type="mod",
                    registry_id=registry_id,
                    enabled=bool(mod_entry.get("enabled", True)),
                )
            )

        updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return Playset(
            slug=resolved_slug,
            name=name,
            source=source,
            updated_at=updated_at,
            items=drop_duplicate_mods(items),
        )
