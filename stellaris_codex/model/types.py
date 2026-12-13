from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class GameVersionInfo:
    version: str
    raw_version: str
    mods_compatibility_version: str


@dataclass(frozen=True)
class StellarisPaths:
    game_dir: Path | None
    user_dir: Path | None
    workshop_dir: Path | None
    appworkshop_acf: Path | None = None
    game_version: GameVersionInfo | None = None
    errors: list[str] = field(default_factory=list)


@dataclass
class ModDescriptor:
    registry_id: str
    name: str
    supported_version: str = ""
    remote_file_id: str | None = None
    tags: list[str] = field(default_factory=list)
    picture: str | None = None
    version: str | None = None
    path: Path | None = None
    archive: Path | None = None
    replace_path: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    parse_warnings: list[str] = field(default_factory=list)
    version_status: Literal["compatible", "older", "newer", "invalid", "unknown"] = "unknown"


@dataclass
class PlaysetItem:
    type: Literal["mod", "separator"]
    registry_id: str | None = None
    enabled: bool = True
    note: str = ""
    id: str | None = None
    title: str | None = None
    collapsed: bool = False
    color: str | None = None


@dataclass
class Playset:
    slug: str
    name: str
    source: str
    updated_at: str
    items: list[PlaysetItem] = field(default_factory=list)


@dataclass(frozen=True)
class ObjectDef:
    object_id: str
    kind: str
    start_line: int
    end_line: int
    normalized_hash: str


@dataclass(frozen=True)
class FileEntry:
    relpath: str       # normalized lowercase POSIX relative path
    display_path: str  # original-case POSIX relative path
    size: int
    mtime_ns: int
    sha256: str
    objects: tuple[ObjectDef, ...] = ()


@dataclass(frozen=True)
class ProvenanceEntry:
    layer_index: int
    mod_name: str
    registry_id: str
    relpath: str
    start_line: int | None
    end_line: int | None
    status: Literal["winner", "overridden", "shadowed_by_file", "suppressed_by_replace_path"]
    normalized_hash: str | None = None


@dataclass(frozen=True)
class ConflictRecord:
    conflict_id: str
    tier: Literal["file", "object"]
    scope: Literal["mod_conflict", "vanilla_override", "vanilla_wins", "additive_merge", "duplicate_ok"]
    rule: str
    category: str
    key: str
    resolution_reason: str
    identical: bool
    winner_layer: int
    losing_layers: tuple[int, ...]
    timeline: tuple[ProvenanceEntry, ...]
