"""Pydantic request and payload schemas for the Codex: Stellaris API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class CreatePlaysetRequest(BaseModel):
    name: str
    slug: str | None = None
    clone_from: str | None = None
    items: list[Any] | None = None
    activate: bool = False


class UpdatePlaysetRequest(BaseModel):
    name: str | None = None
    items: list[Any] | None = None
    explicitly_enabled_patch_ids: list[str] = Field(default_factory=list)


class ForkModRequest(BaseModel):
    registry_id: str
    custom_name: str | None = None
    slug: str | None = None
    swap_in_active_playset: bool = True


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
    force: bool = False


class OpenSteamWorkshopRequest(BaseModel):
    workshop_id: str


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
    rule: str | None = None
    content: str = ""
    target_filename: str | None = None
    source_mod: str = "Custom"
    source_relpath: str = ""
    local_vars: dict[str, str] = Field(default_factory=dict)


class CreatePatchEntryFromModRequest(BaseModel):
    source_registry_id: str
    source_relpath: str
    replace: bool = False


class ModFileItemDto(BaseModel):
    relpath: str
    size: int
    is_text: bool


class ModFilesResponse(BaseModel):
    registry_id: str
    total_count: int
    truncated: bool
    files: list[ModFileItemDto]


class UpdatePatchEntryRequest(BaseModel):
    content: str | None = None
    target_filename: str | None = None
    local_vars: dict[str, str] | None = None
    rule: str | None = None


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
    include_whatif: bool = True


class TargetGameVersionRequest(BaseModel):
    target_version: str | None = None


class ConflictFilterPayload(BaseModel):
    scope: str | None = None
    tier: str | None = None
    rule: str | None = None
    category: str | None = None
    mod: str | None = None
    winner_mod: str | None = None
    loser_mod: str | None = None
    search: str | None = None
    hide_identical: bool = False
    hide_patched: bool = False
    expected_only: bool = False


class AcceptConflictsRequest(BaseModel):
    conflict_ids: list[str] = Field(default_factory=list)
    accept_filtered: bool = False
    filters: ConflictFilterPayload | None = None


class UnacceptConflictsRequest(BaseModel):
    conflict_ids: list[str] = Field(default_factory=list)
    fingerprints: list[str] = Field(default_factory=list)
    unaccept_filtered: bool = False
    filters: ConflictFilterPayload | None = None
    playset_slug: str | None = None


class RelativeReorderRequest(BaseModel):
    registry_id: str
    relation: Literal["before", "after"]
    target_registry_id: str
    dry_run: bool = False
    allow_dependency_violation: bool = False


class ValidateIgnoreRequest(BaseModel):
    source: Literal["baseline", "script_impact"]
    finding_ids: list[str] = Field(default_factory=list)


class CreateModLinkRequest(BaseModel):
    registry_id: str
    target_registry_id: str
    source: Literal["user", "steam"] = "user"
    quote: str = ""


class DismissSuggestionRequest(BaseModel):
    registry_id: str
    target_registry_id: str


class MarkModLinkCheckedRequest(BaseModel):
    registry_id: str
    target_registry_id: str


class UpdateModNotesRequest(BaseModel):
    registry_id: str
    notes: str


class ParadoxStatusResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    stellaris_running: bool
    launcher_running: bool
    blocked_apply: bool
    check_failed: bool = False


class ApplyPlaysetRequest(BaseModel):
    launcher_choice: str | None = None
    """Answer to `launcher_matches`: the id of the launcher playset to use, or "new"."""


class LauncherPlaysetMatch(BaseModel):
    id: str
    mod_count: int
    created_on: Any = None


class ApplyPlaysetResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    applied: bool
    enabled_count: int
    playset_id: str | None = None
    sqlite_updated: bool = False
    backups: list[str] = Field(default_factory=list)
    skipped_unregistered_mods: list[str] = Field(default_factory=list)
    launcher_matches: list[LauncherPlaysetMatch] = Field(default_factory=list)
    """Not empty when nothing was applied because the user has to choose first."""
    warnings: list[str] = Field(default_factory=list)
    link_moves: list[dict[str, Any]] = Field(default_factory=list)
    link_warnings: list[str] = Field(default_factory=list)


class PlaysetSummaryDto(BaseModel):
    model_config = ConfigDict(extra="allow")
    slug: str
    name: str
    source: str
    updated_at: str
    mod_count: int = 0
    enabled_count: int = 0


class PlaysetsListResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    active_slug: str | None = None
    playsets: list[PlaysetSummaryDto] = Field(default_factory=list)


class PatchSummaryDto(BaseModel):
    model_config = ConfigDict(extra="allow")
    slug: str
    name: str
    description: str = ""
    supported_version: str = ""
    tags: list[str] = Field(default_factory=list)
    entry_count: int = 0
    latest_sha: str | None = None
    last_deployed_sha: str | None = None
    deployed: bool = False
    needs_deploy: bool = False
    registry_id: str = ""
    corrupt_entries: list[str] = Field(default_factory=list)


class PatchesListResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    patches: list[PatchSummaryDto] = Field(default_factory=list)


class WorkshopSyncSummary(BaseModel):
    model_config = ConfigDict(extra="allow")
    created: list[str] = Field(default_factory=list)
    updated: list[str] = Field(default_factory=list)
    pruned: list[str] = Field(default_factory=list)
    unchanged_count: int = 0
    metadata_drift: list[str] = Field(default_factory=list)
    skipped_non_mods: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    synced_at: str | None = None
    backup_dir: str | None = None


class AutoDisabledPatchDto(BaseModel):
    slug: str
    name: str
    registry_id: str
    missing_source_ids: list[str] = Field(default_factory=list)
    missing_source_names: list[str] = Field(default_factory=list)
    active_source_ids: list[str] = Field(default_factory=list)
    active_source_names: list[str] = Field(default_factory=list)


class SyncWorkshopResponse(WorkshopSyncSummary):
    reindexed: bool = False
    refreshed_steam_count: int = 0
    auto_disabled_patches: list[AutoDisabledPatchDto] = Field(default_factory=list)
    auto_disable_seq: int = 0
    auto_disable_at: str | None = None


class StatusResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    paths: dict[str, Any]
    game_version: dict[str, Any] | None = None
    installed_game_version: dict[str, Any] | None = None
    target_game_version: str | None = None
    available_target_versions: list[str] = Field(default_factory=list)
    active_playset_slug: str | None = None
    active_playset_name: str | None = None
    has_unapplied_changes: bool = False
    total_mods: int = 0
    active_mods: int = 0
    layer_count: int = 0
    file_count: int = 0
    object_count: int = 0
    mod_conflicts: int = 0
    non_identical_mod_conflicts: int = 0
    accepted_mod_conflicts: int = 0
    unreviewed_mod_conflicts: int = 0
    accepted_conflicts_total: int = 0
    vanilla_overrides: int = 0
    vanilla_wins: int = 0
    additive_merges: int = 0
    duplicate_ok: int = 0
    parse_warnings: list[str] = Field(default_factory=list)
    indexing: dict[str, Any] = Field(default_factory=dict)
    instance_id: str | None = None
    last_workshop_sync: WorkshopSyncSummary | None = None
    auto_disabled_patches: list[AutoDisabledPatchDto] = Field(default_factory=list)
    auto_disable_seq: int = 0
    auto_disable_at: str | None = None


class SaveCampaignRequest(BaseModel):
    campaign_dir: str
    save_filename: str


class RenamedModMatchDto(BaseModel):
    save_name: str
    matched_name: str
    registry_id: str


class DiffVsCurrentDto(BaseModel):
    added_count: int
    removed_count: int
    reordered: bool
    matches_current: bool


class CampaignSaveSummaryDto(BaseModel):
    campaign_dir: str
    save_filename: str
    empire_name: str
    in_game_date: str
    game_version: str
    version_mismatch: bool
    ironman: bool
    mtime_epoch: float
    is_continue_target: bool
    mod_count: int
    match_kind: Literal["recorded_playset", "recorded_order", "exact_playset_match", "sav_fallback"]
    matched_playset_slug: str | None = None
    matched_playset_name: str | None = None
    target_playset_name: str | None = None
    missing_mod_names: list[str] = Field(default_factory=list)
    ambiguous_mod_names: list[str] = Field(default_factory=list)
    probably_renamed: list[RenamedModMatchDto] = Field(default_factory=list)
    diff_vs_current: DiffVsCurrentDto


class CampaignSavesListResponse(BaseModel):
    campaigns: list[CampaignSaveSummaryDto] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class RestoreCampaignResponse(BaseModel):
    status: str
    match_kind: Literal["recorded_playset", "recorded_order", "exact_playset_match", "sav_fallback"]
    active_slug: str
    active_playset_name: str
    enabled_count: int
    missing_mod_names: list[str] = Field(default_factory=list)
    ambiguous_mod_names: list[str] = Field(default_factory=list)
    probably_renamed: list[RenamedModMatchDto] = Field(default_factory=list)
    link_moves: list[dict[str, Any]] = Field(default_factory=list)
    link_warnings: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ResumeCampaignResponse(RestoreCampaignResponse):
    launched: bool
    skipped_unregistered_mods: list[str] = Field(default_factory=list)


class ErrorLogBaselineMeta(BaseModel):
    captured_at: str
    log_mtime_sec: float | None = None
    game_version: str | None = None
    unique_signatures: int
    total_occurrences: int


class ErrorLogBaselines(BaseModel):
    last_run: ErrorLogBaselineMeta | None = None
    pinned: ErrorLogBaselineMeta | None = None


class ErrorLogWarningItem(BaseModel):
    code: str
    message: str


class ErrorLogSummary(BaseModel):
    active_new_unique: int
    active_new_occurrences: int
    active_unchanged_unique: int
    active_unchanged_occurrences: int
    active_fuzzy_matched_unique: int
    knock_on_new_unique: int
    knock_on_unchanged_unique: int
    overridden_new_unique: int
    overridden_unchanged_unique: int
    affected_mod_count: int
    new_error_mod_count: int
    truncated_signatures: int


class ErrorLogNoiseCounts(BaseModel):
    duplicate_object: int
    descriptor: int
    empire_designs: int


class ErrorLogEntryItem(BaseModel):
    signature_hash: str
    relpath: str | None = None
    first_line: int | None = None
    message: str
    occurrences: int
    is_new: bool
    matched_via_fuzzy: bool
    baseline_occurrences: int | None = None


class ErrorLogModGroup(BaseModel):
    registry_id: str
    mod_name: str
    load_order: int
    new_unique: int
    new_occurrences: int
    unchanged_unique: int
    unchanged_occurrences: int
    entries: list[ErrorLogEntryItem] = Field(default_factory=list)


class ErrorLogKnockOnItem(BaseModel):
    signature_hash: str
    relpath: str | None = None
    first_line: int | None = None
    message: str
    occurrences: int
    is_new: bool
    matched_via_fuzzy: bool
    baseline_occurrences: int | None = None
    is_vanilla_file: bool


class ErrorLogOverriddenItem(BaseModel):
    signature_hash: str
    relpath: str | None = None
    first_line: int | None = None
    message: str
    occurrences: int
    is_new: bool
    matched_via_fuzzy: bool
    baseline_occurrences: int | None = None
    source_registry_id: str
    source_mod_name: str
    overridden_by_registry_id: str
    overridden_by_mod_name: str
    overridden_object_id: str | None = None
    override_reason: Literal["tier1_file", "tier2_object"]


class ErrorLogReportResponse(BaseModel):
    log_available: bool
    playset_slug: str | None = None
    error_log_mtime: float | None = None
    error_log_size: int
    session_game_version: str | None = None
    compare_mode: Literal["last_run", "pinned", "all"]
    baselines: ErrorLogBaselines
    staleness_warnings: list[ErrorLogWarningItem] = Field(default_factory=list)
    summary: ErrorLogSummary
    noise_counts: ErrorLogNoiseCounts
    mod_groups: list[ErrorLogModGroup] = Field(default_factory=list)
    knock_on_entries: list[ErrorLogKnockOnItem] = Field(default_factory=list)
    overridden_entries: list[ErrorLogOverriddenItem] = Field(default_factory=list)


class PinErrorLogRequest(BaseModel):
    force: bool = False


class GameUpdateScanRequest(BaseModel):
    old_snapshot_id: str | None = None
    new_snapshot_id: str | None = None
    pack_ids: list[str] | None = None


class UpdateCheckResponse(BaseModel):
    checked_at: str
    update_available: bool
    can_apply_update: bool
    latest_version: str | None = None
    latest_commit: str | None = None
    ahead_count: int | None = None
    behind_count: int | None = None
    release_url: str | None = None
    asset_name: str | None = None
    asset_url: str | None = None
    blocked_reason: str | None = None


class VersionInfoResponse(BaseModel):
    version: str
    install_mode: Literal["windows-installer", "git", "package"]
    repo_url: str
    commit_sha: str | None = None
    branch: str | None = None
    tag: str | None = None
    commits_since_tag: int | None = None
    dirty: bool | None = None
    built_at: str | None = None
    git_error: str | None = None
    restart_pending: bool = False
    last_update_check: UpdateCheckResponse | None = None


class UpdateApplyResponse(BaseModel):
    status: Literal["restarting", "updated", "already_up_to_date"]
    instance_id: str | None = None
    old_commit: str
    new_commit: str
    restart_required: bool


class FrozenModsLocationRequest(BaseModel):
    path: str | None = None


class FrozenModVersionDto(BaseModel):
    store_key: str
    kind: Literal["workshop", "patch"]
    digest: str
    frozen_ref: str
    mod_name: str
    mod_version: str
    supported_version: str
    captured_at: str
    is_archive: bool
    archive_name: str | None = None
    file_count: int
    total_bytes: int
    unique_bytes: int
    snapshot_dir: str
    exists_on_disk: bool = True
    references: list[str] = Field(default_factory=list)


class FrozenModsListResponse(BaseModel):
    location: str
    default_location: str
    is_custom: bool
    notice: str | None = None
    total_uncompressed_bytes: int = 0
    total_unique_bytes: int = 0
    versions: list[FrozenModVersionDto] = Field(default_factory=list)
    blocked_apply: bool = False
    references_error: str | None = None


class FinalizeDryRunResponse(BaseModel):
    mods_to_freeze: int
    already_frozen: int
    estimated_bytes: int
    missing_mods: list[dict[str, Any]] = Field(default_factory=list)


class FinalizePlaysetResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    slug: str
    name: str
    finalized: bool
    finalized_at: str | None = None
    finalized_game_version: str | None = None
    reused_count: int = 0
    frozen_count: int = 0
    hardlinked_files: int = 0
    copied_files: int = 0


class PinSourceItemRequest(BaseModel):
    entry_id: str
    source_registry_id: str | None = None
    mark_new_in_patch: bool = False


class PinSourcesRequest(BaseModel):
    pins: list[PinSourceItemRequest]


class ExternalPatchPinEntryRequest(BaseModel):
    entry_id: str
    tier: Literal["file", "object"] | None = None
    category: str | None = None
    key: str | None = None
    rule: str | None = None
    source_registry_id: str | None = None
    source_relpath: str | None = None
    mark_new_in_patch: bool = False


class CreateExternalPatchRequest(BaseModel):
    registry_id: str
    name: str | None = None
    track_id: str | None = None
    entries: list[ExternalPatchPinEntryRequest]


class PinExternalPatchRequest(BaseModel):
    entries: list[ExternalPatchPinEntryRequest]


class SaveContentMatchItem(BaseModel):
    id: str
    also_defined_by: list[str] = Field(default_factory=list)
    also_in_patches: list[str] = Field(default_factory=list)


class SaveContentCategoryGroup(BaseModel):
    category: str
    label: str
    matches: list[SaveContentMatchItem] = Field(default_factory=list)


class SaveContentModResult(BaseModel):
    registry_id: str
    name: str
    primary_match_count: int
    shared_match_count: int
    ship_design_match_count: int
    primary_categories: list[SaveContentCategoryGroup] = Field(default_factory=list)
    shared_categories: list[SaveContentCategoryGroup] = Field(default_factory=list)
    ship_design_categories: list[SaveContentCategoryGroup] = Field(default_factory=list)
    checked_id_count: int
    unchecked_id_count: int


class SaveContentAvailableSave(BaseModel):
    campaign_dir: str
    save_filename: str
    empire_name: str
    in_game_date: str
    game_version: str
    mtime_epoch: float
    linked_to_playset: bool = False


class SaveContentUsageResponse(BaseModel):
    available_saves: list[SaveContentAvailableSave] = Field(default_factory=list)
    selected_save: SaveContentAvailableSave | None = None
    selection_reason: Literal["linked_campaign", "most_recent", "explicit", "none"]
    cache_hit: bool = False
    token_count: int = 0
    scan_ms: int = 0
    caveat: str
    mods: list[SaveContentModResult] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)





