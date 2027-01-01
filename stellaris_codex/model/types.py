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
    # Also in ``errors``. Kept apart because the web UI lets the user hide it for good.
    unused_data_notice: str | None = None


@dataclass
class ModDescriptor:
    """Parsed `.mod` descriptor metadata, resolved target path/archive, and compatibility status."""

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
    """Single entry in a playset load order: either a mod reference or a UI section separator."""

    type: Literal["mod", "separator"]
    registry_id: str | None = None
    enabled: bool = True
    note: str = ""
    id: str | None = None
    title: str | None = None
    collapsed: bool = False
    color: str | None = None
    frozen_ref: str | None = None


@dataclass
class Playset:
    """Named load order persisted under `playsets/<slug>.json`."""

    slug: str
    name: str
    source: str
    updated_at: str
    items: list[PlaysetItem] = field(default_factory=list)
    missing_dep_override_patch_ids: list[str] = field(default_factory=list)
    launcher_playset_id: str | None = None  # the row in launcher-v2.sqlite this playset is applied to
    finalized: bool = False
    finalized_at: str | None = None
    finalized_game_version: str | None = None


@dataclass(frozen=True)
class ObjectDef:
    """Top-level Clausewitz or localisation object extracted from a layer file."""

    object_id: str
    kind: str
    start_line: int
    end_line: int
    normalized_hash: str


@dataclass(frozen=True)
class FileEntry:
    """Cached metadata and parsed objects for one file in a layer.

    `sha256 == ""` indicates an unparsed binary asset whose digest is computed lazily on collision.
    """

    relpath: str       # normalized lowercase POSIX relative path
    display_path: str  # original-case POSIX relative path
    size: int
    mtime_ns: int
    sha256: str
    objects: tuple[ObjectDef, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProvenanceEntry:
    """One layer's participation in a file-level or object-level conflict timeline."""

    layer_index: int
    mod_name: str
    registry_id: str
    relpath: str
    start_line: int | None
    end_line: int | None
    status: Literal[
        "winner",
        "overridden",
        "shadowed_by_file",
        "suppressed_by_replace_path",
        "truncated",
    ]
    normalized_hash: str | None = None


@dataclass(frozen=True)
class ConflictRecord:
    """Resolved Tier 1 (`file`) or Tier 2 (`object`) collision across layers.

    `scope` classifies the collision:
    - `mod_conflict`: two or more active mods collide.
    - `vanilla_override`: one mod overrides Vanilla.
    - `vanilla_wins`: Vanilla outranks a mod (typically FIOS).
    - `additive_merge`: folder uses `MERGE` additive combination.
    - `duplicate_ok`: `DUPL` folder, intra-mod duplicate with no cross-layer conflict, or
      `FIOS_TRUNCATE` key with a single loaded winner and one or more truncated earlier definitions.
    """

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


@dataclass(frozen=True)
class TruncatedFileRecord:
    category: str
    truncated_layer: int
    truncated_mod: str
    truncated_registry_id: str
    truncated_relpath: str
    trigger_key: str
    trigger_line: int
    earlier_layer: int
    earlier_mod: str
    earlier_registry_id: str
    earlier_relpath: str
    dropped_keys: tuple[str, ...]
    lost_keys: tuple[str, ...]
