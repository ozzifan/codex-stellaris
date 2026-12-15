"""Pydantic request and payload schemas for the Stellaris Codex API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class CreatePlaysetRequest(BaseModel):
    name: str
    slug: str | None = None
    clone_from: str | None = None


class UpdatePlaysetRequest(BaseModel):
    name: str | None = None
    items: list[dict[str, Any]] | None = None


class ImportParadoxRequest(BaseModel):
    source: str = "sqlite"
    playset_id: str | None = None
    name: str | None = None
    slug: str | None = None
    activate: bool = True


class ImportCollectionRequest(BaseModel):
    collection: str
    name: str | None = None
    slug: str | None = None
    activate: bool = True


class LaunchRequest(BaseModel):
    mode: str = "steam"


class CreatePatchRequest(BaseModel):
    name: str
    slug: str | None = None
    description: str = ""
    supported_version: str | None = None
    tags: list[str] | None = None


class UpdatePatchRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    supported_version: str | None = None
    tags: list[str] | None = None


class RevertPatchRequest(BaseModel):
    mode: Literal["revert", "restore"] = "revert"
    slug: str | None = None


class ResolveConflictRequest(BaseModel):
    conflict_id: str
    source_layer: int
    custom_content: str | None = None
    target_filename: str | None = None
    tier_override: Literal["file"] | None = None
    extra_source_layers: list[int] = Field(default_factory=list)


class MergeFieldDto(BaseModel):
    key: str
    repeatable: bool
    required: bool = False
    status: Literal[
        "agreed",
        "auto_left",
        "auto_right",
        "auto_both",
        "only_left",
        "only_right",
        "removed_left",
        "removed_right",
        "conflict",
    ]
    default_choice: Literal["left", "right", "both", "base", "omit"]
    base_raw: str | None = None
    left_raw: str | None = None
    right_raw: str | None = None
    both_raw: str | None = None
    both_warning: str | None = None


class MergePreviewResponse(BaseModel):
    conflict_id: str
    supported: bool
    reason: str | None = None
    mode: Literal["3way", "2way"]
    base_layer: int | None = None
    left_layer: int
    right_layer: int
    header: str = ""
    footer: str = ""
    fields: list[MergeFieldDto] = Field(default_factory=list)
    summary: dict[str, int] = Field(default_factory=dict)
    default_merged_text: str = ""
    var_warnings: list[str] = Field(default_factory=list)


class CreatePatchEntryRequest(BaseModel):
    tier: Literal["file", "object"] = "object"
    category: str
    key: str
    rule: str = "LIOS"
    content: str = ""
    target_filename: str | None = None
    source_mod: str = "Custom"
    source_relpath: str = ""
    local_vars: dict[str, str] = Field(default_factory=dict)


class UpdatePatchEntryRequest(BaseModel):
    content: str | None = None
    target_filename: str | None = None
    local_vars: dict[str, str] | None = None


class WhatIfAddModPayload(BaseModel):
    registry_id: str
    placement: Literal["bottom", "top", "index"] = "bottom"
    target_index: int | None = None


class WhatIfReorderPayload(BaseModel):
    registry_id: str
    target_index: int


class WhatIfRequestPayload(BaseModel):
    add_mods: list[WhatIfAddModPayload] = Field(default_factory=list)
    disable_mods: list[str] = Field(default_factory=list)
    reorder_moves: list[WhatIfReorderPayload] = Field(default_factory=list)


class SendToPatchRequest(BaseModel):
    slug: str
    category: str
    object_id: str
    source_layer: int | None = None


class TechLayoutEditItem(BaseModel):
    tech_id: str
    tier: int | str | None = None
    prerequisites: list[str] | None = None


class TechLayoutRequest(BaseModel):
    edits: list[TechLayoutEditItem] = Field(default_factory=list)


class CreateSnapshotRequest(BaseModel):
    label: str = ""


class FixDependenciesRequest(BaseModel):
    strategy: Literal["minimal", "move_requirements_up", "move_dependents_down"] = "minimal"


class TargetGameVersionRequest(BaseModel):
    target_version: str | None = None
