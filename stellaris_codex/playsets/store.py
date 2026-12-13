from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from stellaris_codex.model.types import ModDescriptor, Playset, PlaysetItem

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*\Z")
_UGC_RE = re.compile(r"ugc_(\d+)\.mod$", re.IGNORECASE)


def validate_slug(slug: str) -> str:
    """Validate that a playset slug matches ^[a-z0-9][a-z0-9_-]*$ to prevent path traversal."""
    if not isinstance(slug, str) or not _SLUG_RE.match(slug):
        raise ValueError(f"Invalid playset slug: {slug!r}")
    return slug


def _slugify_name(name: str, fallback: str = "imported-playset") -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", name.strip().lower()).strip("-_")
    if not cleaned or not cleaned[0].isalnum():
        cleaned = re.sub(r"^[^a-z0-9]+", "", cleaned)
    return cleaned or fallback


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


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
    return PlaysetItem(
        type="mod",
        registry_id=raw.get("registry_id"),
        enabled=bool(raw.get("enabled", True)),
        note=str(raw.get("note", "")),
    )


def _playset_from_dict(raw: dict[str, Any]) -> Playset:
    slug = validate_slug(str(raw["slug"]))
    items = [_item_from_dict(item) for item in raw.get("items", [])]
    return Playset(
        slug=slug,
        name=str(raw.get("name", slug)),
        source=str(raw.get("source", "manual")),
        updated_at=str(raw.get("updated_at", "")),
        items=items,
    )


class PlaysetStore:
    """JSON-backed storage for Codex playsets."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def list_playsets(self) -> list[Playset]:
        if not self.root.exists():
            return []
        playsets: list[Playset] = []
        for path in sorted(self.root.glob("*.json")):
            if not path.is_file():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                playsets.append(_playset_from_dict(data))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return playsets

    def get_playset(self, slug: str) -> Playset:
        slug = validate_slug(slug)
        path = self.root / f"{slug}.json"
        if not path.is_file():
            raise FileNotFoundError(f"Playset not found: {slug}")
        data = json.loads(path.read_text(encoding="utf-8"))
        return _playset_from_dict(data)

    def save_playset(self, playset: Playset) -> Path:
        validate_slug(playset.slug)
        path = self.root / f"{playset.slug}.json"
        payload = asdict(playset)
        _atomic_write_json(path, payload)
        return path

    def delete_playset(self, slug: str) -> bool:
        slug = validate_slug(slug)
        path = self.root / f"{slug}.json"
        if path.is_file():
            path.unlink()
            return True
        return False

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

        raw_mods = list(data.get("mods") or [])
        indexed_mods = sorted(
            enumerate(raw_mods),
            key=lambda pair: (int(pair[1].get("position", pair[0])), pair[0]),
        )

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
            items=items,
        )
