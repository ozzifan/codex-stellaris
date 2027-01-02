export interface PathsInfo {
  game_dir: string | null;
  user_dir: string | null;
  workshop_dir: string | null;
  appworkshop_acf: string | null;
  /** Also listed in `errors`. The user can hide it for good. */
  unused_data_notice?: string | null;
  errors: string[];
}

export interface GameVersionInfo {
  version: string;
  raw_version: string;
  mods_compatibility_version: string;
}

export interface IndexingProgressDto {
  state: "idle" | "indexing" | "ready" | "error";
  phase: "idle" | "descriptors" | "vanilla" | "mods" | "resolving" | "ready" | "error";
  completed_layers: number;
  total_layers: number;
  current_layer_name: string;
  elapsed_ms: number;
  error: string | null;
}

export interface WorkshopSyncSummary {
  created: string[];
  updated: string[];
  pruned: string[];
  unchanged_count: number;
  metadata_drift: string[];
  skipped_non_mods: string[];
  warnings: string[];
  synced_at: string | null;
}

export interface AutoDisabledPatchDto {
  slug: string;
  name: string;
  registry_id: string;
  missing_source_ids: string[];
  missing_source_names: string[];
  active_source_ids: string[];
  active_source_names: string[];
}

export interface StatusResponse {
  paths: PathsInfo;
  game_version: GameVersionInfo | null;
  installed_game_version?: GameVersionInfo | null;
  target_game_version?: string | null;
  available_target_versions?: string[];
  active_playset_slug: string | null;
  active_playset_name: string | null;
  has_unapplied_changes: boolean;
  active_mods: number;
  total_mods: number;
  layer_count: number;
  file_count: number;
  object_count: number;
  mod_conflicts: number;
  non_identical_mod_conflicts?: number;
  accepted_mod_conflicts?: number;
  unreviewed_mod_conflicts?: number;
  accepted_conflicts_total?: number;
  vanilla_overrides: number;
  vanilla_wins: number;
  additive_merges: number;
  duplicate_ok: number;
  parse_warnings: string[];
  indexing?: IndexingProgressDto;
  last_workshop_sync?: WorkshopSyncSummary | null;
  instance_id?: string;
  auto_disabled_patches?: AutoDisabledPatchDto[];
  auto_disable_at?: string | null;
  frozen_snapshot_warnings?: string[];
  frozen_root_notice?: string | null;
  game_version_drift_warning?: string | null;
  last_apply_skipped_frozen?: string[];
}

export interface ParadoxStatus {
  stellaris_running: boolean;
  launcher_running: boolean;
  blocked_apply: boolean;
  check_failed?: boolean;
}

export interface PlaysetSummary {
  slug: string;
  name: string;
  source: string;
  updated_at: string;
  mod_count: number;
  enabled_count: number;
}

export interface PlaysetListResponse {
  active_slug: string | null;
  playsets: PlaysetSummary[];
}

export interface PlaysetItemDto {
  type: "mod" | "separator";
  registry_id: string | null;
  enabled: boolean;
  note: string;
  id: string | null;
  title: string | null;
  collapsed: boolean;
  color: string | null;
  frozen_ref?: string | null;
}

export interface PlaysetDetail {
  slug: string;
  name: string;
  source: string;
  updated_at: string;
  items: PlaysetItemDto[];
  finalized?: boolean;
  finalized_at?: string | null;
  finalized_game_version?: string | null;
  link_moves?: LinkMoveDto[];
  link_warnings?: string[];
  auto_disabled_patches?: AutoDisabledPatchDto[];
}

export interface CreatePlaysetResponse extends PlaysetDetail {
  activated?: boolean;
  triage_warning?: string;
}

export interface SqlitePlaysetSummary {
  id: string;
  name: string;
  is_active: boolean;
  load_order: string | null;
  created_on: number | null;
  mod_count: number;
}

export interface ParadoxPlaysetsResponse {
  sqlite_playsets: SqlitePlaysetSummary[];
  dlc_load_available: boolean;
}

export interface ImportCollectionResponse {
  playset: PlaysetDetail;
  missing_ids: string[];
  warnings: string[];
}

export interface ExportPlaysetResponse {
  export: Record<string, unknown>;
  warnings: string[];
}

export interface LauncherPlaysetMatch {
  id: string;
  mod_count: number;
  created_on: number | string | null;
}

export interface ApplyPlaysetResponse {
  applied: boolean;
  enabled_count: number;
  playset_id: string | null;
  sqlite_updated: boolean;
  backups: string[];
  skipped_unregistered_mods: string[];
  /** Not empty when nothing was applied because the user has to choose first. */
  launcher_matches?: LauncherPlaysetMatch[];
  warnings?: string[];
  link_moves?: LinkMoveDto[];
  link_warnings?: string[];
}

export interface SteamMetaDto {
  publishedfileid?: string;
  title: string;
  time_updated?: number | string | null;
  file_size?: number | string | null;
  preview_url: string;
  tags: unknown[];
  description?: string;
}

export type VersionStatus = "compatible" | "older" | "newer" | "invalid" | "unknown";

export interface ModSummary {
  registry_id: string;
  name: string;
  supported_version: string;
  version_status: VersionStatus;
  version_detail?: VersionDetail;
  steam_delisted?: boolean;
  author_warning?: boolean;
  warning_snippet?: string;
  confirmed_for_game?: boolean;
  confirmed_match?: string;
  confirmed_snippet?: string;
  steam_updated_at?: number | null;
  remote_file_id: string | null;
  tags: string[];
  picture: string | null;
  version: string | null;
  path: string | null;
  archive: string | null;
  is_archive: boolean;
  replace_path: string[];
  dependencies: string[];
  parse_warnings: string[];
  steam: SteamMetaDto | null;
  is_outdated: boolean;
  win_count: number;
  loss_count: number;
}

export type ModDetail = ModSummary;

export interface SteamRefreshResponse {
  refreshed_count: number;
  warnings: string[];
}

export interface SyncWorkshopResponse extends WorkshopSyncSummary {
  reindexed: boolean;
  refreshed_steam_count: number;
  auto_disabled_patches?: AutoDisabledPatchDto[];
  auto_disable_at?: string | null;
}

export interface ProvenanceEntryDto {
  layer_index: number;
  mod_name: string;
  registry_id: string;
  relpath: string;
  start_line: number | null;
  end_line: number | null;
  status:
    | "winner"
    | "overridden"
    | "shadowed_by_file"
    | "suppressed_by_replace_path"
    | "truncated";
  normalized_hash: string | null;
}

export type ConflictScope =
  | "mod_conflict"
  | "vanilla_override"
  | "vanilla_wins"
  | "additive_merge"
  | "duplicate_ok";

export interface PatchedByBadge {
  slug: string;
  name: string;
  entry_id: string;
  deployed: boolean;
}

export interface ConflictRecordDto {
  conflict_id: string;
  tier: "file" | "object";
  scope: ConflictScope;
  rule: string;
  category: string;
  key: string;
  resolution_reason: string;
  identical: boolean;
  winner_layer: number;
  losing_layers: number[];
  timeline: ProvenanceEntryDto[];
  patched_by?: PatchedByBadge[];
  resolution_fingerprint?: string;
  accepted?: boolean;
  accepted_at?: string | null;
  expected?: boolean;
}

export interface CategoryCountDto {
  category: string;
  count: number;
}

export interface ConflictListResponse {
  total: number;
  limit: number;
  offset: number;
  accepted_count?: number;
  unaccepted_count?: number;
  category_counts?: CategoryCountDto[];
  items: ConflictRecordDto[];
}

export interface ConflictDiffResponse {
  conflict_id: string;
  left_layer: number;
  right_layer: number;
  left_text: string;
  right_text: string;
  timeline: ProvenanceEntryDto[];
  resolution_fingerprint?: string;
  accepted?: boolean;
  accepted_at?: string | null;
}

export interface ConflictFilterPayload {
  scope?: string | null;
  tier?: string | null;
  rule?: string | null;
  category?: string | null;
  mod?: string | null;
  winner_mod?: string | null;
  loser_mod?: string | null;
  search?: string | null;
  hide_identical?: boolean;
  hide_patched?: boolean;
  expected_only?: boolean;
}

export type AcceptConflictsRequest =
  | { conflict_ids: string[]; accept_filtered?: false; filters?: undefined }
  | { accept_filtered: true; filters: ConflictFilterPayload; conflict_ids?: undefined };

export interface AcceptConflictsResponse {
  playset_slug: string;
  accepted_added: number;
  total_accepted: number;
  added_fingerprints: string[];
}

export type UnacceptConflictsRequest =
  | {
      conflict_ids: string[];
      fingerprints?: string[];
      playset_slug?: string | null;
      unaccept_filtered?: false;
      filters?: undefined;
    }
  | {
      fingerprints: string[];
      conflict_ids?: string[];
      playset_slug?: string | null;
      unaccept_filtered?: false;
      filters?: undefined;
    }
  | {
      unaccept_filtered: true;
      filters: ConflictFilterPayload;
      playset_slug?: string | null;
      conflict_ids?: undefined;
      fingerprints?: undefined;
    };

export interface UnacceptConflictsResponse {
  playset_slug: string;
  unaccepted_removed: number;
  total_accepted: number;
}

export interface RelativeReorderRequest {
  registry_id: string;
  relation: "before" | "after";
  target_registry_id: string;
  dry_run?: boolean;
  allow_dependency_violation?: boolean;
}

export interface RelativeReorderResponse {
  applied: boolean;
  slug: string;
  moved: string;
  moved_name: string;
  relation: "before" | "after";
  target: string;
  target_name: string;
  snapshot_id: string | null;
  pair_conflicts_flipped: number;
  collateral_file_winner_changes: number;
  collateral_file_samples: { relpath: string; before_mod: string; after_mod: string }[];
  collateral_object_winner_changes: number;
  resurfaced_accepted_conflicts: number;
  new_late_dependencies: {
    mod: string;
    registry_id: string;
    depends_on: string;
    depends_on_registry_id: string;
  }[];
  replace_path_crossings: number;
  invalidates_caches: boolean;
  link_moves?: LinkMoveDto[];
  link_warnings?: string[];
  undone_by_link?: boolean;
  undone_by_link_detail?: string | null;
}

export type MergeFieldStatus =
  | "agreed"
  | "auto_left"
  | "auto_right"
  | "auto_both"
  | "only_left"
  | "only_right"
  | "removed_left"
  | "removed_right"
  | "conflict";

export type MergeChoice = "left" | "right" | "both" | "base" | "omit";

export interface MergeFieldDto {
  key: string;
  repeatable: boolean;
  required: boolean;
  status: MergeFieldStatus;
  default_choice: MergeChoice;
  base_raw: string | null;
  left_raw: string | null;
  right_raw: string | null;
  both_raw: string | null;
  both_warning: string | null;
}

export interface MergePreviewResponse {
  conflict_id: string;
  supported: boolean;
  reason: string | null;
  mode: "3way" | "2way";
  base_layer: number | null;
  left_layer: number;
  right_layer: number;
  header: string;
  footer: string;
  fields: MergeFieldDto[];
  summary: Record<string, number>;
  default_merged_text: string;
  var_warnings: string[];
}

export interface PatchSummary {
  slug: string;
  name: string;
  description: string;
  supported_version: string;
  tags: string[];
  entry_count: number;
  latest_sha: string | null;
  last_deployed_sha: string | null;
  deployed: boolean;
  needs_deploy: boolean;
  registry_id: string;
  /** Entry files in entries/ that could not be read; each can be deleted by its file stem. */
  corrupt_entries?: string[];
}

export interface PatchMetaDto {
  slug: string;
  name: string;
  description: string;
  supported_version: string;
  tags: string[];
  created_at: string;
  updated_at: string;
}

export type StalenessStatus =
  | "rule_changed"
  | "source_not_installed"
  | "source_not_in_playset"
  | "source_object_missing"
  | "source_changed"
  | "unknown";

export interface EntryStalenessDto {
  status: StalenessStatus;
  detail: string;
  live_rule?: string | null;
  current_hash?: string | null;
}

export interface PatchEntryDto {
  entry_id: string;
  tier: "file" | "object";
  category: string;
  key: string;
  rule: string;
  conflict_id: string | null;
  source_mod: string;
  source_relpath: string;
  target_filename: string;
  content_kind: "text" | "binary";
  local_vars: Record<string, string>;
  content: string;
  blob_path: string | null;
  updated_at: string;
  source_registry_id?: string;
  source_hash?: string;
  source_pinned_at?: string;
  source_pin_origin?: "" | "creation" | "manual_live" | "caller" | "new_in_patch";
  source_is_binary?: boolean;
  source_text_omitted?: boolean;
  source_frozen_ref?: string;
  staleness?: EntryStalenessDto | null;
}

export interface PatchDetail {
  meta: PatchMetaDto;
  entries: PatchEntryDto[];
  files: string[];
  latest_sha: string | null;
  last_deployed_sha: string | null;
  deployed: boolean;
  needs_deploy: boolean;
  registry_id: string;
  /** Entry files in entries/ that could not be read; each can be deleted by its file stem. */
  corrupt_entries?: string[];
}

export interface PatchCommitDto {
  sha: string;
  short_sha: string;
  message: string;
  author_date: string;
  files_changed: string[];
}

export interface ResolveConflictRequest {
  conflict_id: string;
  source_layer: number;
  extra_source_layers?: number[];
  custom_content?: string | null;
  target_filename?: string | null;
  tier_override?: "file" | null;
}

export interface CreatePatchEntryRequest {
  tier: "file" | "object";
  category: string;
  key: string;
  rule?: string;
  content?: string;
  target_filename?: string | null;
  source_mod?: string;
  source_relpath?: string;
  local_vars?: Record<string, string>;
}

export interface UpdatePatchEntryRequest {
  content?: string;
  target_filename?: string;
  local_vars?: Record<string, string>;
  rule?: string | null;
}

export interface DeployPatchResponse {
  deployed: boolean;
  slug: string;
  registry_id: string;
  target_dir: string;
  mod_file: string;
  last_deployed_sha: string | null;
  last_deployed_at: string;
  link_moves?: LinkMoveDto[];
  link_warnings?: string[];
  finalized_playsets_keeping_frozen?: string[];
}

export interface UndeployPatchResponse {
  undeployed: boolean;
  slug?: string;
  registry_id?: string;
  other_playsets_referencing?: string[];
  finalized_playsets_keeping_frozen?: string[];
  [key: string]: unknown;
}

export interface RevertPatchResponse {
  mode: "revert" | "restore";
  target_sha: string;
  new_sha: string;
  slug: string | null;
}

export type Severity = "error" | "warning" | "info";
export type RiskTier = "Blocked" | "Conflict" | "Caution" | "Clean";
export type VersionDetail =
  | "major_older"
  | "minor_older"
  | "compatible"
  | "newer"
  | "invalid"
  | "unknown";

export interface AuditFinding {
  finding_id: string;
  code: string;
  severity: Severity;
  category: string;
  title: string;
  detail: string;
  registry_ids: string[];
  suggested_action: string;
  evidence_hash?: string;
  ignored?: boolean;
  ignored_at?: string | null;
}

export type ErrorLogCompareMode = "auto" | "last_run" | "pinned" | "all";

export interface ErrorLogSummaryMeta {
  log_available: boolean;
  compare_mode: "last_run" | "pinned" | "all";
  has_baseline: boolean;
  active_new_unique: number;
  active_total_unique: number;
}

export interface ErrorLogBaselineMeta {
  captured_at: string;
  log_mtime_sec: number | null;
  game_version: string | null;
  unique_signatures: number;
  total_occurrences: number;
}

export interface ErrorLogBaselines {
  last_run: ErrorLogBaselineMeta | null;
  pinned: ErrorLogBaselineMeta | null;
}

export interface ErrorLogWarningItem {
  code: string;
  message: string;
}

export interface ErrorLogSummary {
  active_new_unique: number;
  active_new_occurrences: number;
  active_unchanged_unique: number;
  active_unchanged_occurrences: number;
  active_fuzzy_matched_unique: number;
  knock_on_new_unique: number;
  knock_on_unchanged_unique: number;
  overridden_new_unique: number;
  overridden_unchanged_unique: number;
  affected_mod_count: number;
  new_error_mod_count: number;
  truncated_signatures: number;
}

export interface ErrorLogNoiseCounts {
  duplicate_object: number;
  descriptor: number;
  empire_designs: number;
}

export interface ErrorLogEntryItem {
  signature_hash: string;
  relpath: string | null;
  first_line: number | null;
  message: string;
  occurrences: number;
  is_new: boolean;
  matched_via_fuzzy: boolean;
  baseline_occurrences: number | null;
}

export interface ErrorLogModGroup {
  registry_id: string;
  mod_name: string;
  load_order: number;
  new_unique: number;
  new_occurrences: number;
  unchanged_unique: number;
  unchanged_occurrences: number;
  entries: ErrorLogEntryItem[];
}

export interface ErrorLogKnockOnItem {
  signature_hash: string;
  relpath: string | null;
  first_line: number | null;
  message: string;
  occurrences: number;
  is_new: boolean;
  matched_via_fuzzy: boolean;
  baseline_occurrences: number | null;
  is_vanilla_file: boolean;
}

export interface ErrorLogOverriddenItem {
  signature_hash: string;
  relpath: string | null;
  first_line: number | null;
  message: string;
  occurrences: number;
  is_new: boolean;
  matched_via_fuzzy: boolean;
  baseline_occurrences: number | null;
  source_registry_id: string;
  source_mod_name: string;
  overridden_by_registry_id: string;
  overridden_by_mod_name: string;
  overridden_object_id: string | null;
  override_reason: "tier1_file" | "tier2_object";
}

export interface ErrorLogReportResponse {
  log_available: boolean;
  playset_slug: string | null;
  error_log_mtime: number | null;
  error_log_size: number;
  session_game_version: string | null;
  compare_mode: "last_run" | "pinned" | "all";
  baselines: ErrorLogBaselines;
  staleness_warnings: ErrorLogWarningItem[];
  summary: ErrorLogSummary;
  noise_counts: ErrorLogNoiseCounts;
  mod_groups: ErrorLogModGroup[];
  knock_on_entries: ErrorLogKnockOnItem[];
  overridden_entries: ErrorLogOverriddenItem[];
}

export interface BaselineReport {
  summary: {
    errors: number;
    warnings: number;
    infos: number;
    total_findings: number;
    health_score: number;
  };
  counts_by_code: Record<string, number>;
  findings: AuditFinding[];
  error_log_mtime: number | null;
  ignored_count?: number;
  error_log_summary?: ErrorLogSummaryMeta | null;
}

export interface CandidateScore {
  registry_id: string;
  name: string;
  risk_tier: RiskTier;
  reasons: string[];
  mod_file_conflicts: number;
  mod_object_conflicts: number;
  asset_conflicts: number;
  vanilla_overrides: number;
  missing_dependencies: string[];
  disabled_dependencies: string[];
  supported_version: string;
  version_detail: VersionDetail;
  confirmed_for_game: boolean;
  confirmed_snippet: string;
  author_warning: boolean;
  warning_snippet: string;
  steam_delisted: boolean;
  steam_updated_at: number | null;
  is_outdated: boolean;
  in_playset: boolean;
}

export interface CandidatesReport {
  scanned: boolean;
  total_candidates: number;
  scanned_count: number;
  tier_counts: Record<RiskTier, number>;
  items: CandidateScore[];
}

export interface WhatIfAddMod {
  registry_id: string;
  placement: "bottom" | "top" | "index";
  target_index?: number | null;
}

export interface WhatIfReorder {
  registry_id: string;
  target_index: number;
}

export interface WhatIfRequest {
  add_mods?: WhatIfAddMod[];
  disable_mods?: string[];
  reorder_moves?: WhatIfReorder[];
}

export interface WhatIfConflictSummary {
  conflict_id: string;
  tier: "file" | "object";
  scope: ConflictScope;
  rule: string;
  category: string;
  key: string;
  winner_mod: string;
  winner_registry_id: string;
  resolution_reason: string;
  participant_count: number;
}

export interface WhatIfWinnerChange {
  conflict_id: string;
  tier: "file" | "object";
  category: string;
  key: string;
  rule: string;
  before_winner: string;
  after_winner: string;
  before_winner_registry_id: string;
  after_winner_registry_id: string;
  resolution_reason: string;
}

export interface WhatIfDeltaSummary {
  baseline_mod_conflicts: number;
  simulated_mod_conflicts: number;
  delta_mod_conflicts: number;
  new_conflicts_count: number;
  resolved_conflicts_count: number;
  winner_changed_count: number;
  new_audit_errors: number;
  resolved_audit_errors: number;
}

export interface WhatIfReport {
  summary: WhatIfDeltaSummary;
  new_conflicts: WhatIfConflictSummary[];
  resolved_conflicts: WhatIfConflictSummary[];
  winner_changed: WhatIfWinnerChange[];
  audit_delta: {
    new_findings: AuditFinding[];
    resolved_findings: AuditFinding[];
  };
  simulated_enabled_order: string[];
  link_moves?: LinkMoveDto[];
  link_warnings?: string[];
}

export interface CatalogCategory {
  id: string;
  name: string;
  folders: string[];
  count: number;
  curated: boolean;
}

export interface CatalogEntrySummary {
  category: string;
  category_id: string;
  object_id: string;
  name: string;
  description: string;
  kind: string;
  winner_layer: number;
  winner_mod: string;
  winner_registry_id: string;
  relpath: string;
  conflict_id: string | null;
  layer_count: number;
}

export interface CatalogEntriesResponse {
  total: number;
  limit: number;
  offset: number;
  items: CatalogEntrySummary[];
}

export interface CatalogFormattedModifier {
  key: string;
  label: string;
  value: string;
}

export interface CatalogTimelineEntry {
  layer_index: number;
  mod_name: string;
  registry_id: string;
  relpath: string;
  start_line: number | null;
  end_line: number | null;
  status?: ProvenanceEntryDto["status"];
}

export interface CatalogEntityDetail {
  category: string;
  category_id: string;
  object_id: string;
  name: string;
  description: string;
  kind: string;
  rule: string;
  winner_layer: number;
  winner_mod: string;
  winner_registry_id: string;
  relpath: string;
  start_line: number | null;
  end_line: number | null;
  conflict_id: string | null;
  layer_count: number;
  stats: Record<string, unknown>;
  modifiers: CatalogFormattedModifier[];
  raw_block: string;
  timeline: CatalogTimelineEntry[];
}

export interface SendCatalogToPatchRequest {
  slug: string;
  category: string;
  object_id: string;
  source_layer?: number | null;
}

export interface TechNodeDto {
  tech_id: string;
  name: string;
  description: string;
  area: string | null;
  tier: number | null;
  raw_tier: string | null;
  cost: number | null;
  raw_cost: string | null;
  category: string[];
  is_rare: boolean;
  is_dangerous: boolean;
  levels: number | string | null;
  winner_layer: number;
  winner_mod: string;
  relpath: string;
  prerequisites: string[];
  has_complex_prerequisites: boolean;
  unlocks: string[];
}

export interface TechTreeResponse {
  areas: string[];
  max_tier: number;
  total: number;
  nodes: TechNodeDto[];
}

export interface TechEdgeDto {
  source: string;
  target: string;
}

export interface TechSubgraphResponse {
  root: string;
  nodes: TechNodeDto[];
  edges: TechEdgeDto[];
  missing_prerequisites: string[];
}

export interface TechLayoutEdit {
  tech_id: string;
  tier?: number | string | null;
  prerequisites?: string[] | null;
}

export interface TechLayoutRequest {
  edits: TechLayoutEdit[];
}

export interface TechLayoutResponse {
  updated_count: number;
  entries: PatchEntryDto[];
  patch: PatchDetail;
}

export type ScriptImpactKind =
  | "missing_reference"
  | "broken_reference"
  | "dropped_producer"
  | "overridden_dependency";

export interface ScriptCallSiteDto {
  relpath: string;
  line: number;
  context: string;
}

export interface ScriptImpactFindingDto {
  finding_id: string;
  kind: ScriptImpactKind;
  severity: Severity;
  tier: "file" | "object" | "script";
  rule: string;
  affected_layer: number;
  affected_mod: string;
  affected_registry_id: string;
  winning_layer: number;
  winning_mod: string;
  winning_registry_id: string;
  category: string;
  symbol: string;
  conflict_id: string | null;
  source_relpath: string;
  title: string;
  detail: string;
  call_site_count: number;
  sample_call_sites: ScriptCallSiteDto[];
  ignored?: boolean;
  ignored_at?: string | null;
}

export interface OverrideImpactGroupDto {
  affected_registry_id: string;
  affected_mod: string;
  winning_registry_id: string;
  winning_mod: string;
  finding_count: number;
  symbols: string[];
}

export interface ScriptImpactReportDto {
  scanned: boolean;
  playset_slug: string | null;
  generated_at: string;
  elapsed_ms: number;
  affected_mod_count: number;
  scanned_file_count: number;
  truncated: boolean;
  total_findings: number;
  ignored_count?: number;
  summary: Record<string, number>;
  override_groups: OverrideImpactGroupDto[];
  findings: ScriptImpactFindingDto[];
}

export interface ValidateIgnoreRequest {
  source: "baseline" | "script_impact";
  finding_ids: string[];
}

export interface ValidateIgnoreResponse {
  playset_slug: string;
  source: "baseline" | "script_impact";
  changed: number;
  ignored_count: number;
}

export type SnapshotReason =
  | "auto_edit"
  | "manual"
  | "pre_restore"
  | "pre_fix_deps"
  | "pre_reorder_conflict"
  | "pre_enforce_links"
  | "pre_set_live";

export type ModLinkSource = "user" | "steam" | "patch";

export interface LinkMoveDto {
  registry_id: string;
  mod_name: string;
  anchor_registry_id: string;
  anchor_mod_name: string;
  from_pos: number;
  to_pos: number;
}

export interface LoadAfterLinkDto {
  target: string;
  target_name: string;
  source: ModLinkSource;
  quote: string;
  mod_updated: number | null;
  target_updated: number | null;
  mod_updated_changed: boolean;
  target_updated_changed: boolean;
  check_again: boolean;
  in_cycle: boolean;
}

export interface LoadBeforeLinkDto {
  dependent: string;
  dependent_name: string;
  source: ModLinkSource;
  check_again: boolean;
  in_cycle: boolean;
}

export interface ModRecordDto {
  registry_id: string;
  notes: string;
  load_after: LoadAfterLinkDto[];
  load_before: LoadBeforeLinkDto[];
  check_again_count: number;
  in_cycle: boolean;
  upstream_workshop_id?: string | null;
  upstream_registry_id?: string | null;
  upstream_updated?: number | null;
  forked_at?: string | null;
  upstream_update_available?: boolean;
  upstream_current_updated?: number | null;
}

export interface ModRecordsResponse {
  records: Record<string, ModRecordDto>;
  warnings: string[];
}

export interface PairOutcomeDto {
  both_enabled: boolean;
  moved: boolean;
  total: number;
  a_wins: number;
  b_wins_needs_patch: number;
  other_wins: number;
  winners_changed: number;
}

export interface CreateModLinkResponse extends ModRecordsResponse {
  link_moves: LinkMoveDto[];
  playset_updated: boolean;
  pair_outcome: PairOutcomeDto;
  warning?: string;
}

export interface DeleteModLinkResponse extends ModRecordsResponse {
  removed: boolean;
}

export interface SteamLinkSuggestionDto {
  mod_registry_id: string;
  mod_name: string;
  target_registry_id: string;
  target_name: string;
  source_mod_id: string;
  source_mod_name: string;
  quote: string;
  kind: "olist" | "sentence";
  conflict_cycle?: string[];
  conflict_cycle_names?: string[];
}

export interface SteamAdviceItemDto {
  source_mod_id: string;
  source_mod_name: string;
  quote: string;
}

export interface ModSuggestionsBundleDto {
  registry_id: string;
  suggestions: SteamLinkSuggestionDto[];
  conflicts: SteamLinkSuggestionDto[];
  advice: SteamAdviceItemDto[];
  suggestion_count: number;
}

export interface ModSuggestionsResponse {
  mods: Record<string, ModSuggestionsBundleDto>;
  total_suggestions: number;
  warnings: string[];
}

export interface PlaysetSnapshotDto {
  snapshot_id: string;
  slug: string;
  name: string;
  created_at: string;
  reason: SnapshotReason | string;
  label: string;
  mod_count: number;
  enabled_count: number;
  items: PlaysetItemDto[];
  finalized?: boolean;
  finalized_at?: string | null;
  finalized_game_version?: string | null;
}

export interface PlaysetSnapshotsResponse {
  slug: string;
  snapshots: PlaysetSnapshotDto[];
}

export interface RestorePlaysetSnapshotResponse {
  restored_snapshot_id: string;
  playset: PlaysetDetail;
}

export interface PlaysetDiffAddedItem {
  registry_id: string;
  mod_name: string;
  right_pos: number;
  enabled: boolean;
}

export interface PlaysetDiffRemovedItem {
  registry_id: string;
  mod_name: string;
  left_pos: number;
  enabled: boolean;
}

export interface PlaysetDiffToggledItem {
  registry_id: string;
  mod_name: string;
  left_enabled: boolean;
  right_enabled: boolean;
  left_pos: number;
  right_pos: number;
}

export interface PlaysetDiffMovedItem {
  registry_id: string;
  mod_name: string;
  left_pos: number;
  right_pos: number;
  delta: number;
}

export interface PlaysetDiffSummary {
  added: number;
  removed: number;
  toggled: number;
  moved: number;
  unchanged: number;
}

export interface PlaysetDiffResponse {
  left_label: string;
  right_label: string;
  added: PlaysetDiffAddedItem[];
  removed: PlaysetDiffRemovedItem[];
  toggled: PlaysetDiffToggledItem[];
  moved: PlaysetDiffMovedItem[];
  unchanged_count: number;
  summary: PlaysetDiffSummary;
}

export type DependencyFixStrategy =
  | "minimal"
  | "move_requirements_up"
  | "move_dependents_down";

export type DependencyMatchKind = "exact" | "normalized" | "jaccard";

export interface DependencyMoveDto {
  registry_id: string;
  mod_name: string;
  from_pos: number;
  to_pos: number;
  direction: "up" | "down";
  anchor_registry_id: string;
  anchor_mod_name: string;
  match_kind: DependencyMatchKind;
  dependencies: string[];
}

export interface DependencyFixPlanDto {
  strategy_requested: DependencyFixStrategy;
  strategy_used: "move_requirements_up" | "move_dependents_down";
  moves: DependencyMoveDto[];
  reordered_items: PlaysetItemDto[];
  baseline_enabled_order: string[];
  plan_enabled_order: string[];
  initial_late_count: number;
  remaining_late_count: number;
  cycles: string[][];
}

export interface DependencyFixPreviewResponse extends DependencyFixPlanDto {
  whatif_summary: {
    new_conflicts_count: number;
    resolved_conflicts_count: number;
    winner_changed_count: number;
    [key: string]: number;
  } | null;
  simulated_enabled_order: string[] | null;
}

export interface DependencyFixApplyResponse {
  applied: boolean;
  plan: DependencyFixPlanDto;
  playset: PlaysetDetail;
}

export interface ToastAction {
  label: string;
  onClick: () => void | Promise<void>;
}

export type DisableModResult =
  | { ok: true; autoDisabledPatches?: AutoDisabledPatchDto[]; linkMoves?: LinkMoveDto[] }
  | { ok: false; error: string; autoDisabledPatches?: AutoDisabledPatchDto[] };

export type ScriptDocCtx = "effect" | "trigger";

export type ScriptDocProblem =
  | "unknown"
  | "wrong_kind"
  | "capitalisation"
  | "unsure"
  | "elsewhere"
  | "bom";

export interface ScriptDocFindingDto {
  file: string;
  line: number;
  name: string;
  kind: ScriptDocProblem;
  ctx: ScriptDocCtx;
  uncertain: boolean;
  mod_name: string;
  registry_id: string;
}

export interface ScriptDocReportDto {
  scanned: boolean;
  docs_available: boolean;
  docs_stale: boolean;
  vanilla_available: boolean;
  docs_source: string | null;
  playset_slug: string | null;
  game_version: string | null;
  installed_game_version: string | null;
  generated_at: string;
  elapsed_ms: number;
  scanned_mod_count: number;
  scanned_file_count: number;
  skipped_file_count: number;
  truncated: boolean;
  total_findings: number;
  summary: {
    total: number;
    certain: number;
    uncertain: number;
    unknown: number;
    wrong_kind: number;
    capitalisation: number;
    unsure: number;
    elsewhere: number;
    bom: number;
  };
  findings: ScriptDocFindingDto[];
}

export type CampaignMatchKind =
  | "recorded_playset"
  | "recorded_order"
  | "exact_playset_match"
  | "sav_fallback";

export interface RenamedModMatchDto {
  save_name: string;
  matched_name: string;
  registry_id: string;
}

export interface DiffVsCurrentDto {
  added_count: number;
  removed_count: number;
  reordered: boolean;
  matches_current: boolean;
}

export interface CampaignSaveSummaryDto {
  campaign_dir: string;
  save_filename: string;
  empire_name: string;
  in_game_date: string;
  game_version: string;
  version_mismatch: boolean;
  ironman: boolean;
  mtime_epoch: number;
  is_continue_target: boolean;
  mod_count: number;
  match_kind: CampaignMatchKind;
  matched_playset_slug: string | null;
  matched_playset_name: string | null;
  target_playset_name: string | null;
  missing_mod_names: string[];
  ambiguous_mod_names: string[];
  probably_renamed: RenamedModMatchDto[];
  diff_vs_current: DiffVsCurrentDto;
}

export interface CampaignSavesListResponse {
  campaigns: CampaignSaveSummaryDto[];
  warnings: string[];
}

export interface RestoreCampaignResponse {
  status: string;
  match_kind: CampaignMatchKind;
  active_slug: string;
  active_playset_name: string;
  enabled_count: number;
  missing_mod_names: string[];
  ambiguous_mod_names: string[];
  probably_renamed: RenamedModMatchDto[];
  link_moves: Record<string, unknown>[];
  link_warnings: string[];
  warnings: string[];
}

export interface ResumeCampaignResponse extends RestoreCampaignResponse {
  launched: boolean;
  skipped_unregistered_mods: string[];
}

export interface BackupDto {
  name: string;
  path: string;
  reason: "first-run" | "manual";
  created_at: string;
  size: number;
  missing: string[];
  warnings: string[];
  complete?: boolean;
}

export interface RecycleBinEntryDto {
  name: string;
  path: string;
  slug: string;
  playset_name: string;
  mod_count: number | null;
  deleted_at: string;
  size: number;
}

export interface VanillaSnapshotSummary {
  snapshot_id: string;
  filename: string;
  game_version: string;
  raw_version: string;
  build_id: string | null;
  mods_compatibility_version: string;
  captured_at: string;
  updated_at: string;
  size: number;
  text_file_count: number;
  binary_file_count: number;
  object_count: number;
  script_docs_included: boolean;
  is_current: boolean;
}

export interface BackupsResponse {
  backup_dir: string;
  default_backup_dir: string;
  chosen_backup_dir: string | null;
  is_default: boolean;
  location_notice: string | null;
  first_run_backup: { created_at: string; path: string } | null;
  first_backup_missing: boolean;
  first_run_outcome: { status: string; path: string | null; error?: string; warnings?: string[] } | null;
  workshop_sync_dir: string;
  read_only: boolean;
  backups: BackupDto[];
  total_size: number;
  recycle_bin: RecycleBinEntryDto[];
  recycle_bin_size: number;
  vanilla_snapshots_dir: string;
  current_vanilla_snapshot_id: string | null;
  vanilla_snapshot_capturing: boolean;
  vanilla_snapshot_status: string | null;
  vanilla_snapshots: VanillaSnapshotSummary[];
  vanilla_snapshots_size: number;
  indexing_in_progress?: boolean;
  previous_backup_dir?: string;
}

export interface CreateBackupResponse extends BackupsResponse {
  backup: BackupDto;
}

export type InstallMode = "windows-installer" | "git" | "package";

export interface UpdateCheckResponse {
  checked_at: string;
  update_available: boolean;
  can_apply_update: boolean;
  latest_version: string | null;
  latest_commit: string | null;
  ahead_count: number | null;
  behind_count: number | null;
  release_url: string | null;
  asset_name: string | null;
  asset_url: string | null;
  blocked_reason: string | null;
}

export interface VersionInfoResponse {
  version: string;
  install_mode: InstallMode;
  repo_url: string;
  commit_sha: string | null;
  branch: string | null;
  tag: string | null;
  commits_since_tag: number | null;
  dirty: boolean | null;
  built_at: string | null;
  git_error: string | null;
  restart_pending?: boolean;
  last_update_check: UpdateCheckResponse | null;
}

export interface UpdateApplyResponse {
  status: "restarting" | "updated" | "already_up_to_date";
  instance_id: string | null;
  old_commit: string;
  new_commit: string;
  restart_required: boolean;
}

export interface FrozenModVersionDto {
  store_key: string;
  kind: "workshop" | "patch";
  digest: string;
  frozen_ref: string;
  mod_name: string;
  mod_version: string;
  supported_version: string;
  captured_at: string;
  is_archive: boolean;
  archive_name: string | null;
  file_count: number;
  total_bytes: number;
  unique_bytes: number;
  snapshot_dir: string;
  exists_on_disk: boolean;
  references: string[];
}

export interface FrozenModsListResponse {
  location: string;
  default_location: string;
  is_custom: boolean;
  notice: string | null;
  total_uncompressed_bytes: number;
  total_unique_bytes: number;
  versions: FrozenModVersionDto[];
  blocked_apply: boolean;
  references_error: string | null;
}

export interface FrozenModsLocationResponse {
  location: string;
  default_location: string;
  is_custom: boolean;
  notice: string | null;
}

export interface FinalizeMissingModDto {
  registry_id: string;
  name: string;
  frozen_ref?: string;
  reason: string;
}

export interface FinalizeDryRunResponse {
  mods_to_freeze: number;
  already_frozen: number;
  estimated_bytes: number;
  missing_mods: FinalizeMissingModDto[];
}

export interface FinalizePlaysetResponse extends PlaysetDetail {
  finalized: boolean;
  finalized_at: string | null;
  finalized_game_version: string | null;
  reused_count: number;
  frozen_count: number;
  hardlinked_files: number;
  copied_files: number;
}

export interface UnfinalizePlaysetResponse extends PlaysetDetail {
  set_live_count: number;
  kept_frozen: { registry_id: string; name: string }[];
}

export interface FinalizeProgressDto {
  active: boolean;
  slug: string | null;
  done_mods: number;
  total_mods: number;
  done_bytes: number;
  total_bytes: number;
  current_mod: string | null;
}

export interface ForkModRequest {
  registry_id: string;
  custom_name?: string | null;
  slug?: string | null;
  swap_in_active_playset?: boolean;
}

export interface ForkModResponse {
  registry_id: string;
  slug: string;
  name: string;
  path: string;
  upstream_workshop_id: string;
  source_kind: "frozen" | "live";
  swapped_in_playset: boolean;
  swap_skipped_reason: string | null;
  failed_step: string | null;
  copied_links_count: number;
  skipped_cycle_copies: number;
  skipped_limit_copies: number;
  warnings: string[];
  active_playset: string | null;
  launcher_notice: string;
}

export interface ModFileItemDto {
  relpath: string;
  size: number;
  is_text: boolean;
}

export interface ModFilesResponse {
  registry_id: string;
  total_count: number;
  truncated: boolean;
  files: ModFileItemDto[];
}

export interface CreatePatchEntryFromModRequest {
  source_registry_id: string;
  source_relpath: string;
  replace?: boolean;
}

export interface CreatePatchEntryFromModResponse {
  entry: PatchEntryDto;
  patch: PatchDetail;
  replaced: boolean;
}

export interface GameUpdateSnapshotSummary {
  snapshot_id: string;
  filename: string;
  game_version: string;
  raw_version: string;
  build_id: string | null;
  mods_compatibility_version: string;
  captured_at: string;
  updated_at: string;
  size: number;
  text_file_count: number;
  binary_file_count: number;
  object_count: number;
  script_docs_included: boolean;
  is_current: boolean;
}

export interface GameUpdateRulePackSummary {
  pack_id: string;
  source: "bundled" | "user";
  rule_count: number;
  confirmed_count: number;
  lead_count: number;
  warnings: string[];
}

export interface GameUpdateOverlapItem {
  registry_id: string;
  mod_name: string;
  vanilla_relpath: string;
  old_vanilla_relpath?: string | null;
  new_vanilla_relpath?: string | null;
  mod_relpath: string;
  display_path: string;
  category: string;
  vanilla_change: "modified" | "removed" | "added";
  overlap_scope: "file" | "object";
  object_id: string | null;
  object_kind: string | null;
  object_change: "modified" | "removed" | "added" | null;
  is_winner: boolean;
  overridden_by: string | null;
}

export interface GameUpdateOverlapReport {
  available: boolean;
  reason: string | null;
  old_snapshot_id: string | null;
  new_snapshot_id: string | null;
  changed_vanilla_file_count: number;
  modified_vanilla_file_count: number;
  removed_vanilla_file_count: number;
  added_vanilla_file_count: number;
  total_overlaps: number;
  active_overlaps: number;
  overridden_overlaps: number;
  warnings: string[];
  truncated: boolean;
  total_items: number;
  per_mod_counts: Record<string, Record<string, number>>;
  items: GameUpdateOverlapItem[];
}

export interface GameUpdateMigrationFinding {
  rule_id: string;
  pack_id: string;
  status: "confirmed" | "lead";
  logged: boolean | null;
  registry_id: string;
  mod_name: string;
  relpath: string;
  display_path: string;
  line: number;
  snippet: string;
  new_recipe: string;
  when: string;
  evidence: string;
  source: string;
  overridden: boolean;
  overridden_by: string | null;
}

export interface GameUpdateMigrationReport {
  pack_ids: string[];
  scanned_mod_count: number;
  scanned_file_count: number;
  skipped_file_count: number;
  total_findings: number;
  active_findings: number;
  overridden_findings: number;
  confirmed_findings: number;
  lead_findings: number;
  silent_findings: number;
  warnings: string[];
  truncated: boolean;
  per_mod_counts: Record<string, Record<string, number>>;
  findings: GameUpdateMigrationFinding[];
}

export interface GameUpdateCachedReport {
  playset_slug: string | null;
  old_snapshot_id: string | null;
  new_snapshot_id: string | null;
  pack_ids: string[];
  generated_at: string;
  overlap: GameUpdateOverlapReport;
  migration: GameUpdateMigrationReport;
}

export interface GameUpdateModRollupRow {
  registry_id: string;
  mod_name: string;
  overlap_active: number;
  overlap_overridden: number;
  migration_active: number;
  migration_overridden: number;
  migration_confirmed: number;
  migration_lead: number;
  migration_silent: number;
  migration_active_confirmed: number;
  migration_active_lead: number;
  migration_active_silent: number;
  script_docs_total: number;
  script_docs_certain: number;
  script_docs_uncertain: number;
  script_docs_bom: number;
  error_log_new_unique: number;
  error_log_total: number;
}

export interface GameUpdateResponse {
  scanned: boolean;
  playset_slug: string | null;
  current_snapshot_id: string | null;
  vanilla_snapshot_capturing: boolean;
  vanilla_snapshot_status: string | null;
  snapshots: GameUpdateSnapshotSummary[];
  default_old_snapshot_id: string | null;
  default_new_snapshot_id: string | null;
  default_new_is_current: boolean;
  snapshot_warnings: string[];
  rule_packs: GameUpdateRulePackSummary[];
  script_docs_scanned: boolean;
  script_docs_truncated: boolean;
  error_log_available: boolean;
  error_log_compare_mode: string;
  report: GameUpdateCachedReport | null;
  mod_rollup: GameUpdateModRollupRow[];
}

export interface GameUpdateScanRequest {
  old_snapshot_id?: string | null;
  new_snapshot_id?: string | null;
  pack_ids?: string[] | null;
}

export interface GameUpdateDiffResponse {
  vanilla_relpath: string;
  mod_relpath: string;
  object_id: string | null;
  mod_registry_id: string;
  mod_name: string;
  old_snapshot_id: string;
  new_snapshot_id: string;
  old_vs_new_diff: string;
  new_vs_mod_diff: string;
  old_vanilla_truncated: boolean;
  new_vanilla_truncated: boolean;
  mod_truncated: boolean;
  diff_truncated: boolean;
  object_slice_fallback: boolean;
}

export type SuggestionConfidence =
  | "exact_match"
  | "link_match"
  | "name_match"
  | "path_match"
  | "ambiguous"
  | "source_not_active"
  | "source_object_missing"
  | "vanilla"
  | "none";

export interface UpstreamDiffResultDto {
  available: boolean;
  reason: string | null;
  message: string;
  is_binary: boolean;
  changed: boolean;
  source_registry_id: string;
  source_relpath: string;
  source_frozen_ref: string;
  current_is_frozen: boolean;
  key: string;
  tier: "file" | "object";
  source_pinned_at: string;
  source_pin_origin: string;
  old_hash: string;
  new_hash: string;
  unified_diff: string;
  diff_truncated: boolean;
}

export interface SourceSuggestionCandidateDto {
  registry_id: string;
  mod_name: string;
  confidence: SuggestionConfidence;
  current_hash: string;
  is_binary: boolean;
  is_frozen: boolean;
  frozen_ref: string;
}

export interface EntrySourceSuggestionDto {
  entry_id: string;
  key: string;
  tier: "file" | "object";
  source_mod: string;
  source_relpath: string;
  best_confidence: SuggestionConfidence;
  candidates: SourceSuggestionCandidateDto[];
}

export interface AvailableSourceDto {
  registry_id: string;
  mod_name: string;
  is_frozen: boolean;
  frozen_ref: string;
}

export interface PinSourcesPreviewResponse {
  slug: string;
  untracked_count: number;
  new_in_patch_count: number;
  untracked: EntrySourceSuggestionDto[];
  new_in_patch: EntrySourceSuggestionDto[];
  grouped_by_source: Record<string, string[]>;
  available_sources: AvailableSourceDto[];
}

export interface PinSourceItemRequest {
  entry_id: string;
  source_registry_id?: string | null;
  mark_new_in_patch?: boolean;
}

export interface PinSourcesRequest {
  pins: PinSourceItemRequest[];
}

export interface PinSourcesResponse {
  pinned_count: number;
  patch: PatchDetail;
}

export interface ExternalPatchEntryDto {
  entry_id: string;
  tier: "file" | "object";
  category: string;
  key: string;
  rule: string;
  source_registry_id: string;
  source_relpath: string;
  source_hash: string;
  source_pinned_at: string;
  source_pin_origin: "" | "creation" | "manual_live" | "caller" | "new_in_patch";
  source_is_binary: boolean;
  source_text_omitted: boolean;
  source_frozen_ref: string;
  staleness?: EntryStalenessDto | null;
}

export interface TrackedExternalPatchDto {
  track_id: string;
  registry_id: string;
  name: string;
  created_at: string;
  updated_at: string;
  installed: boolean;
  entries: ExternalPatchEntryDto[];
}

export interface EligibleExternalModDto {
  registry_id: string;
  name: string;
}

export interface ExternalPatchesListResponse {
  tracked: TrackedExternalPatchDto[];
  eligible_mods: EligibleExternalModDto[];
  store_error?: string;
}

export interface ExternalPatchPinEntryRequest {
  entry_id: string;
  tier?: "file" | "object" | null;
  category?: string | null;
  key?: string | null;
  rule?: string | null;
  source_registry_id?: string | null;
  source_relpath?: string | null;
  mark_new_in_patch?: boolean;
}

export interface CreateExternalPatchRequest {
  registry_id: string;
  name?: string | null;
  track_id?: string | null;
  entries: ExternalPatchPinEntryRequest[];
}

export interface PinExternalPatchRequest {
  entries: ExternalPatchPinEntryRequest[];
}

export interface ResetExternalPatchesResponse {
  quarantined_path: string;
}

export interface SaveContentMatchItem {
  id: string;
  also_defined_by: string[];
  also_in_patches: string[];
}

export interface SaveContentCategoryGroup {
  category: string;
  label: string;
  matches: SaveContentMatchItem[];
}

export interface SaveContentModResult {
  registry_id: string;
  name: string;
  primary_match_count: number;
  shared_match_count: number;
  ship_design_match_count: number;
  primary_categories: SaveContentCategoryGroup[];
  shared_categories: SaveContentCategoryGroup[];
  ship_design_categories: SaveContentCategoryGroup[];
  checked_id_count: number;
  unchecked_id_count: number;
}

export interface SaveContentAvailableSave {
  campaign_dir: string;
  save_filename: string;
  empire_name: string;
  in_game_date: string;
  game_version: string;
  mtime_epoch: number;
  linked_to_playset: boolean;
}

export interface SaveContentUsageResponse {
  available_saves: SaveContentAvailableSave[];
  selected_save: SaveContentAvailableSave | null;
  selection_reason: "linked_campaign" | "most_recent" | "explicit" | "none";
  cache_hit: boolean;
  token_count: number;
  scan_ms: number;
  caveat: string;
  mods: SaveContentModResult[];
  warnings: string[];
}
