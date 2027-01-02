import type {
  AcceptConflictsRequest,
  AcceptConflictsResponse,
  ApplyPlaysetResponse,
  BackupsResponse,
  BaselineReport,
  CampaignSavesListResponse,
  CandidatesReport,
  CatalogCategory,
  CatalogEntriesResponse,
  CatalogEntityDetail,
  ConflictDiffResponse,
  ConflictListResponse,
  CreateBackupResponse,
  CreateExternalPatchRequest,
  CreateModLinkResponse,
  CreatePatchEntryFromModRequest,
  CreatePatchEntryFromModResponse,
  CreatePatchEntryRequest,
  CreatePlaysetResponse,
  DeleteModLinkResponse,
  DependencyFixApplyResponse,
  DependencyFixPreviewResponse,
  DependencyFixStrategy,
  DeployPatchResponse,
  ErrorLogCompareMode,
  ErrorLogReportResponse,
  ExportPlaysetResponse,
  ExternalPatchesListResponse,
  FinalizeDryRunResponse,
  FinalizePlaysetResponse,
  UnfinalizePlaysetResponse,
  FinalizeProgressDto,
  ForkModRequest,
  ForkModResponse,
  FrozenModsListResponse,
  FrozenModsLocationResponse,
  GameUpdateDiffResponse,
  GameUpdateResponse,
  GameUpdateScanRequest,
  ImportCollectionResponse,
  LinkMoveDto,
  MergePreviewResponse,
  ModDetail,
  ModFilesResponse,
  ModRecordsResponse,
  ModSuggestionsResponse,
  ModSummary,
  ParadoxPlaysetsResponse,
  ParadoxStatus,
  PatchCommitDto,
  PatchDetail,
  PatchEntryDto,
  PatchSummary,
  PinExternalPatchRequest,
  PinSourcesPreviewResponse,
  PinSourcesRequest,
  PinSourcesResponse,
  PlaysetDetail,
  PlaysetDiffResponse,
  PlaysetItemDto,
  PlaysetListResponse,
  PlaysetSnapshotDto,
  PlaysetSnapshotsResponse,
  RelativeReorderRequest,
  RelativeReorderResponse,
  ResetExternalPatchesResponse,
  ResolveConflictRequest,
  RestoreCampaignResponse,
  RestorePlaysetSnapshotResponse,
  ResumeCampaignResponse,
  RevertPatchResponse,
  SaveContentUsageResponse,
  ScriptDocReportDto,
  ScriptImpactReportDto,
  SendCatalogToPatchRequest,
  StatusResponse,
  SteamRefreshResponse,
  SyncWorkshopResponse,
  TechLayoutRequest,
  TechLayoutResponse,
  TechSubgraphResponse,
  TechTreeResponse,
  UnacceptConflictsRequest,
  UnacceptConflictsResponse,
  UndeployPatchResponse,
  UpdateApplyResponse,
  UpdateCheckResponse,
  UpdatePatchEntryRequest,
  UpstreamDiffResultDto,
  ValidateIgnoreRequest,
  ValidateIgnoreResponse,
  VersionInfoResponse,
  WhatIfReport,
  WhatIfRequest,
} from "./types";

export class ApiError extends Error {
  status: number;
  detail: string;
  blockingRelpath: string | null;
  preview: Record<string, unknown> | null;
  code: string | null;
  oldCommit: string | null;

  constructor(
    status: number,
    detail: string,
    blockingRelpath: string | null = null,
    preview: Record<string, unknown> | null = null,
    code: string | null = null,
    oldCommit: string | null = null,
  ) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.blockingRelpath = blockingRelpath;
    this.preview = preview;
    this.code = code;
    this.oldCommit = oldCommit;
  }
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const { headers: initHeaders, ...restInit } = init ?? {};
  const res = await fetch(url, {
    ...restInit,
    headers: {
      "Content-Type": "application/json",
      "X-Codex-Request": "1",
      ...(initHeaders ?? {}),
    },
  });

  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    let blockingRelpath: string | null = null;
    let preview: Record<string, unknown> | null = null;
    let code: string | null = null;
    let oldCommit: string | null = null;
    const rawText = await res.text().catch(() => "");
    if (rawText) {
      try {
        const data = JSON.parse(rawText) as {
          code?: string | null;
          detail?:
            | string
            | {
                reason?: string;
                blocking_relpath?: string | null;
                preview?: Record<string, unknown> | null;
                code?: string | null;
                old_commit?: string | null;
              }
            | Array<{ loc?: unknown[]; msg?: string }>;
        };
        if (typeof data?.code === "string") {
          code = data.code;
        }
        if (typeof data?.detail === "string" && data.detail) {
          detail = data.detail;
        } else if (Array.isArray(data?.detail)) {
          const msgs = data.detail
            .map((item) => {
              const loc = Array.isArray(item?.loc) ? item.loc.join(".") : "";
              const msg = typeof item?.msg === "string" ? item.msg : "";
              return loc && msg ? `${loc}: ${msg}` : msg || loc;
            })
            .filter(Boolean);
          if (msgs.length > 0) detail = msgs.join("; ");
        } else if (data?.detail && typeof data.detail === "object") {
          if (typeof data.detail.reason === "string" && data.detail.reason) {
            detail = data.detail.reason;
          }
          if (typeof data.detail.blocking_relpath === "string") {
            blockingRelpath = data.detail.blocking_relpath;
          }
          if (
            data.detail.preview &&
            typeof data.detail.preview === "object" &&
            !Array.isArray(data.detail.preview)
          ) {
            preview = data.detail.preview;
          }
          if (typeof data.detail.code === "string") {
            code = data.detail.code;
          }
          if (typeof data.detail.old_commit === "string") {
            oldCommit = data.detail.old_commit;
          }
        }
      } catch {
        detail = rawText;
      }
    }
    throw new ApiError(res.status, detail, blockingRelpath, preview, code, oldCommit);
  }

  return (await res.json()) as T;
}

export const api = {
  getStatus(): Promise<StatusResponse> {
    return requestJson<StatusResponse>("/api/status");
  },

  getParadoxStatus(): Promise<ParadoxStatus> {
    return requestJson<ParadoxStatus>("/api/system/paradox-status");
  },

  reindex(full = false, background = false): Promise<StatusResponse> {
    return requestJson<StatusResponse>(
      `/api/reindex?full=${full ? "true" : "false"}&background=${background ? "true" : "false"}`,
      {
        method: "POST",
      },
    );
  },

  setTargetGameVersion(targetVersion: string | null): Promise<StatusResponse> {
    return requestJson<StatusResponse>("/api/system/target-version", {
      method: "PUT",
      body: JSON.stringify({ target_version: targetVersion }),
    });
  },

  launchStellaris(mode: "steam" | "direct", force?: boolean): Promise<{ status: string; mode: string }> {
    return requestJson<{ status: string; mode: string }>("/api/launch", {
      method: "POST",
      body: JSON.stringify({ mode, ...(force ? { force: true } : {}) }),
    });
  },

  shutdownServer(): Promise<{ status: string }> {
    return requestJson<{ status: string }>("/api/system/shutdown", {
      method: "POST",
    });
  },

  restartServer(): Promise<{ status: string; instance_id: string }> {
    return requestJson<{ status: string; instance_id: string }>("/api/system/restart", {
      method: "POST",
    });
  },

  getSystemVersion(): Promise<VersionInfoResponse> {
    return requestJson<VersionInfoResponse>("/api/system/version");
  },

  checkSystemUpdates(): Promise<UpdateCheckResponse> {
    return requestJson<UpdateCheckResponse>("/api/system/update/check", {
      method: "POST",
    });
  },

  applySystemUpdate(): Promise<UpdateApplyResponse> {
    return requestJson<UpdateApplyResponse>("/api/system/update/apply", {
      method: "POST",
    });
  },

  getBackups(): Promise<BackupsResponse> {
    return requestJson<BackupsResponse>("/api/backups");
  },

  createBackup(): Promise<CreateBackupResponse> {
    return requestJson<CreateBackupResponse>("/api/backups", { method: "POST" });
  },

  setBackupLocation(path: string | null): Promise<BackupsResponse> {
    return requestJson<BackupsResponse>("/api/backups/location", {
      method: "PUT",
      body: JSON.stringify({ path }),
    });
  },

  openBackupFolder(): Promise<{ opened: string }> {
    return requestJson<{ opened: string }>("/api/backups/open", { method: "POST" });
  },

  deleteRecycleBinEntry(entry: string): Promise<BackupsResponse> {
    return requestJson<BackupsResponse>(`/api/backups/recycle-bin/${encodeURIComponent(entry)}`, {
      method: "DELETE",
    });
  },

  emptyRecycleBin(): Promise<BackupsResponse & { deleted_count: number }> {
    return requestJson<BackupsResponse & { deleted_count: number }>("/api/backups/recycle-bin", {
      method: "DELETE",
    });
  },

  deleteVanillaSnapshot(snapshotId: string): Promise<BackupsResponse> {
    return requestJson<BackupsResponse>(
      `/api/backups/vanilla-snapshots/${encodeURIComponent(snapshotId)}`,
      { method: "DELETE" },
    );
  },

  openSteamWorkshop(
    workshopId: string,
  ): Promise<{ status: string; workshop_id: string; uri: string }> {
    return requestJson<{ status: string; workshop_id: string; uri: string }>(
      "/api/steam/open-workshop",
      {
        method: "POST",
        body: JSON.stringify({ workshop_id: workshopId }),
      },
    );
  },

  listPlaysets(): Promise<PlaysetListResponse> {
    return requestJson<PlaysetListResponse>("/api/playsets");
  },

  getPlayset(slug: string): Promise<PlaysetDetail> {
    return requestJson<PlaysetDetail>(`/api/playsets/${encodeURIComponent(slug)}`);
  },

  createPlayset(payload: {
    name: string;
    slug?: string;
    clone_from?: string;
    items?: PlaysetItemDto[];
    activate?: boolean;
  }): Promise<CreatePlaysetResponse> {
    return requestJson<CreatePlaysetResponse>("/api/playsets", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  updatePlayset(
    slug: string,
    payload: {
      name?: string;
      items?: PlaysetItemDto[];
      explicitly_enabled_patch_ids?: string[];
    },
  ): Promise<PlaysetDetail> {
    return requestJson<PlaysetDetail>(`/api/playsets/${encodeURIComponent(slug)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },

  deletePlayset(slug: string): Promise<{ deleted: string; active_slug: string | null }> {
    return requestJson<{ deleted: string; active_slug: string | null }>(
      `/api/playsets/${encodeURIComponent(slug)}`,
      { method: "DELETE" },
    );
  },

  activatePlayset(
    slug: string,
  ): Promise<{
    active_slug: string;
    name: string;
    link_moves?: LinkMoveDto[];
    link_warnings?: string[];
  }> {
    return requestJson<{
      active_slug: string;
      name: string;
      link_moves?: LinkMoveDto[];
      link_warnings?: string[];
    }>(`/api/playsets/${encodeURIComponent(slug)}/activate`, { method: "POST" });
  },

  exportPlaysetJson(slug: string, includeTriage = false): Promise<ExportPlaysetResponse> {
    const qs = includeTriage ? "?include_triage=true" : "";
    return requestJson<ExportPlaysetResponse>(
      `/api/playsets/${encodeURIComponent(slug)}/export/json${qs}`,
    );
  },

  reorderPlaysetRelative(
    slug: string,
    payload: RelativeReorderRequest,
  ): Promise<RelativeReorderResponse> {
    return requestJson<RelativeReorderResponse>(
      `/api/playsets/${encodeURIComponent(slug)}/reorder-relative`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  applyPlayset(slug: string, launcherChoice?: string): Promise<ApplyPlaysetResponse> {
    return requestJson<ApplyPlaysetResponse>(
      `/api/playsets/${encodeURIComponent(slug)}/apply`,
      { method: "POST", body: JSON.stringify({ launcher_choice: launcherChoice }) },
    );
  },

  getParadoxPlaysets(): Promise<ParadoxPlaysetsResponse> {
    return requestJson<ParadoxPlaysetsResponse>("/api/playsets/paradox");
  },

  importParadoxPlayset(payload: {
    source: "sqlite" | "dlc_load";
    playset_id?: string;
    name?: string;
    slug?: string;
    activate?: boolean;
  }): Promise<PlaysetDetail> {
    return requestJson<PlaysetDetail>("/api/playsets/import/paradox", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  importCollection(payload: {
    collection: string;
    name?: string;
    slug?: string;
    activate?: boolean;
  }): Promise<ImportCollectionResponse> {
    return requestJson<ImportCollectionResponse>("/api/playsets/import/collection", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  importJsonPlayset(payload: {
    data: Record<string, unknown>;
    slug?: string;
    activate?: boolean;
  }): Promise<PlaysetDetail> {
    return requestJson<PlaysetDetail>("/api/playsets/import/json", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  listMods(): Promise<{ mods: ModSummary[] }> {
    return requestJson<{ mods: ModSummary[] }>("/api/mods");
  },

  getModDetail(registryId: string): Promise<ModDetail> {
    const qs = new URLSearchParams({ registry_id: registryId });
    return requestJson<ModDetail>(`/api/mods/detail?${qs.toString()}`);
  },

  getModFiles(registryId: string, search?: string, limit?: number): Promise<ModFilesResponse> {
    const qs = new URLSearchParams({ registry_id: registryId });
    if (search) qs.set("search", search);
    if (limit !== undefined) qs.set("limit", String(limit));
    return requestJson<ModFilesResponse>(`/api/mods/files?${qs.toString()}`);
  },

  forkMod(req: ForkModRequest): Promise<ForkModResponse> {
    return requestJson<ForkModResponse>("/api/mods/fork", {
      method: "POST",
      body: JSON.stringify(req),
    });
  },

  refreshSteam(): Promise<SteamRefreshResponse> {
    return requestJson<SteamRefreshResponse>("/api/steam/refresh", {
      method: "POST",
    });
  },

  syncWorkshop(): Promise<SyncWorkshopResponse> {
    return requestJson<SyncWorkshopResponse>("/api/steam/sync-workshop", {
      method: "POST",
    });
  },

  listConflicts(params: {
    scope?: string;
    tier?: string;
    rule?: string;
    category?: string;
    mod?: string;
    winner_mod?: string;
    loser_mod?: string;
    search?: string;
    hide_identical?: boolean;
    hide_patched?: boolean;
    expected_only?: boolean;
    include_accepted?: boolean;
    limit?: number;
    offset?: number;
  }): Promise<ConflictListResponse> {
    const qs = new URLSearchParams();
    if (params.scope) qs.set("scope", params.scope);
    if (params.tier) qs.set("tier", params.tier);
    if (params.rule) qs.set("rule", params.rule);
    if (params.category) qs.set("category", params.category);
    if (params.mod) qs.set("mod", params.mod);
    if (params.winner_mod) qs.set("winner_mod", params.winner_mod);
    if (params.loser_mod) qs.set("loser_mod", params.loser_mod);
    if (params.search) qs.set("search", params.search);
    if (params.hide_identical !== undefined) {
      qs.set("hide_identical", params.hide_identical ? "true" : "false");
    }
    if (params.hide_patched !== undefined) {
      qs.set("hide_patched", params.hide_patched ? "true" : "false");
    }
    if (params.expected_only) qs.set("expected_only", "true");
    if (params.include_accepted !== undefined) {
      qs.set("include_accepted", params.include_accepted ? "true" : "false");
    }
    if (params.limit !== undefined) qs.set("limit", String(params.limit));
    if (params.offset !== undefined) qs.set("offset", String(params.offset));
    return requestJson<ConflictListResponse>(`/api/conflicts?${qs.toString()}`);
  },

  acceptConflicts(payload: AcceptConflictsRequest): Promise<AcceptConflictsResponse> {
    return requestJson<AcceptConflictsResponse>("/api/conflicts/accept", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  unacceptConflicts(payload: UnacceptConflictsRequest): Promise<UnacceptConflictsResponse> {
    return requestJson<UnacceptConflictsResponse>("/api/conflicts/unaccept", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  getConflictDiff(
    conflictId: string,
    leftLayer: number,
    rightLayer: number,
  ): Promise<ConflictDiffResponse> {
    const qs = new URLSearchParams({
      left_layer: String(leftLayer),
      right_layer: String(rightLayer),
    });
    return requestJson<ConflictDiffResponse>(
      `/api/conflicts/${encodeURIComponent(conflictId)}/diff?${qs.toString()}`,
    );
  },

  getConflictMergePreview(
    conflictId: string,
    leftLayer: number,
    rightLayer: number,
  ): Promise<MergePreviewResponse> {
    const qs = new URLSearchParams({
      left_layer: String(leftLayer),
      right_layer: String(rightLayer),
    });
    return requestJson<MergePreviewResponse>(
      `/api/conflicts/${encodeURIComponent(conflictId)}/merge-preview?${qs.toString()}`,
    );
  },

  listPatches(): Promise<{ patches: PatchSummary[] }> {
    return requestJson<{ patches: PatchSummary[] }>("/api/patches");
  },

  createPatch(payload: {
    name: string;
    slug?: string;
    description?: string;
    supported_version?: string;
    tags?: string[];
  }): Promise<PatchDetail> {
    return requestJson<PatchDetail>("/api/patches", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  getPatchesHistory(params?: {
    slug?: string;
    limit?: number;
  }): Promise<{ commits: PatchCommitDto[] }> {
    const qs = new URLSearchParams();
    if (params?.slug) qs.set("slug", params.slug);
    if (params?.limit !== undefined) qs.set("limit", String(params.limit));
    const query = qs.toString();
    return requestJson<{ commits: PatchCommitDto[] }>(
      `/api/patches/history${query ? `?${query}` : ""}`,
    );
  },

  getPatchCommitDiff(sha: string): Promise<{ sha: string; diff: string }> {
    return requestJson<{ sha: string; diff: string }>(
      `/api/patches/history/${encodeURIComponent(sha)}/diff`,
    );
  },

  revertPatchCommit(
    sha: string,
    payload: { mode: "revert" | "restore"; slug?: string | null },
  ): Promise<RevertPatchResponse> {
    return requestJson<RevertPatchResponse>(
      `/api/patches/history/${encodeURIComponent(sha)}/revert`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  getPatch(slug: string): Promise<PatchDetail> {
    return requestJson<PatchDetail>(`/api/patches/${encodeURIComponent(slug)}`);
  },

  updatePatch(
    slug: string,
    payload: {
      name?: string;
      description?: string;
      supported_version?: string;
      tags?: string[];
    },
  ): Promise<PatchDetail> {
    return requestJson<PatchDetail>(`/api/patches/${encodeURIComponent(slug)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },

  deletePatch(
    slug: string,
    undeploy = false,
  ): Promise<{
    deleted: string;
    undeployed?: boolean;
    other_playsets_referencing?: string[];
  }> {
    return requestJson<{
      deleted: string;
      undeployed?: boolean;
      other_playsets_referencing?: string[];
    }>(
      `/api/patches/${encodeURIComponent(slug)}?undeploy=${undeploy ? "true" : "false"}`,
      { method: "DELETE" },
    );
  },

  resolveConflictToPatch(
    slug: string,
    payload: ResolveConflictRequest,
  ): Promise<{ entry: PatchEntryDto; patch: PatchDetail; replaced?: boolean }> {
    return requestJson<{ entry: PatchEntryDto; patch: PatchDetail; replaced?: boolean }>(
      `/api/patches/${encodeURIComponent(slug)}/resolve-conflict`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  createPatchEntry(
    slug: string,
    payload: CreatePatchEntryRequest,
  ): Promise<{ entry: PatchEntryDto; patch: PatchDetail }> {
    return requestJson<{ entry: PatchEntryDto; patch: PatchDetail }>(
      `/api/patches/${encodeURIComponent(slug)}/entries`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  createPatchEntryFromMod(
    slug: string,
    req: CreatePatchEntryFromModRequest,
  ): Promise<CreatePatchEntryFromModResponse> {
    return requestJson<CreatePatchEntryFromModResponse>(
      `/api/patches/${encodeURIComponent(slug)}/entries/from-mod`,
      {
        method: "POST",
        body: JSON.stringify(req),
      },
    );
  },

  updatePatchEntry(
    slug: string,
    entryId: string,
    payload: UpdatePatchEntryRequest,
  ): Promise<{ entry: PatchEntryDto; patch: PatchDetail }> {
    return requestJson<{ entry: PatchEntryDto; patch: PatchDetail }>(
      `/api/patches/${encodeURIComponent(slug)}/entries/${encodeURIComponent(entryId)}`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      },
    );
  },

  deletePatchEntry(
    slug: string,
    entryId: string,
  ): Promise<{ deleted: string; slug: string; patch: PatchDetail }> {
    return requestJson<{ deleted: string; slug: string; patch: PatchDetail }>(
      `/api/patches/${encodeURIComponent(slug)}/entries/${encodeURIComponent(entryId)}`,
      { method: "DELETE" },
    );
  },

  deployPatch(slug: string): Promise<DeployPatchResponse> {
    return requestJson<DeployPatchResponse>(
      `/api/patches/${encodeURIComponent(slug)}/deploy`,
      { method: "POST" },
    );
  },

  undeployPatch(slug: string): Promise<UndeployPatchResponse> {
    return requestJson<UndeployPatchResponse>(
      `/api/patches/${encodeURIComponent(slug)}/undeploy`,
      { method: "POST" },
    );
  },

  fetchValidateBaseline(includeIgnored = false): Promise<BaselineReport> {
    const qs = includeIgnored ? "?include_ignored=true" : "";
    return requestJson<BaselineReport>(`/api/validate/baseline${qs}`);
  },

  getErrorLogReport(compare: ErrorLogCompareMode = "auto"): Promise<ErrorLogReportResponse> {
    const qs = new URLSearchParams({ compare });
    return requestJson<ErrorLogReportResponse>(`/api/validate/error-log?${qs.toString()}`);
  },

  pinErrorLogBaseline(force?: boolean): Promise<ErrorLogReportResponse> {
    return requestJson<ErrorLogReportResponse>("/api/validate/error-log/pin", {
      method: "POST",
      ...(force ? { body: JSON.stringify({ force: true }) } : {}),
    });
  },

  clearErrorLogPin(): Promise<ErrorLogReportResponse> {
    return requestJson<ErrorLogReportResponse>("/api/validate/error-log/pin", {
      method: "DELETE",
    });
  },

  fetchValidateCandidates(): Promise<CandidatesReport> {
    return requestJson<CandidatesReport>("/api/validate/candidates");
  },

  scanValidateCandidates(): Promise<CandidatesReport> {
    return requestJson<CandidatesReport>("/api/validate/candidates/scan", {
      method: "POST",
    });
  },

  runWhatIfSimulation(req: WhatIfRequest): Promise<WhatIfReport> {
    return requestJson<WhatIfReport>("/api/validate/whatif", {
      method: "POST",
      body: JSON.stringify(req),
    });
  },

  fetchScriptImpact(includeIgnored = false): Promise<ScriptImpactReportDto> {
    const qs = includeIgnored ? "?include_ignored=true" : "";
    return requestJson<ScriptImpactReportDto>(`/api/validate/script-impact${qs}`);
  },

  scanScriptImpact(includeIgnored = false): Promise<ScriptImpactReportDto> {
    const qs = includeIgnored ? "?include_ignored=true" : "";
    return requestJson<ScriptImpactReportDto>(`/api/validate/script-impact/scan${qs}`, {
      method: "POST",
    });
  },

  fetchScriptDocs(): Promise<ScriptDocReportDto> {
    return requestJson<ScriptDocReportDto>("/api/validate/script-docs");
  },

  scanScriptDocs(): Promise<ScriptDocReportDto> {
    return requestJson<ScriptDocReportDto>("/api/validate/script-docs/scan", {
      method: "POST",
    });
  },

  getGameUpdate(): Promise<GameUpdateResponse> {
    return requestJson<GameUpdateResponse>("/api/validate/game-update");
  },

  scanGameUpdate(req: GameUpdateScanRequest): Promise<GameUpdateResponse> {
    return requestJson<GameUpdateResponse>("/api/validate/game-update/scan", {
      method: "POST",
      body: JSON.stringify(req),
    });
  },

  getGameUpdateDiff(params: {
    old_snapshot_id: string;
    new_snapshot_id: string;
    vanilla_relpath: string;
    old_vanilla_relpath?: string | null;
    new_vanilla_relpath?: string | null;
    mod_relpath: string;
    mod_registry_id: string;
    object_id?: string | null;
  }): Promise<GameUpdateDiffResponse> {
    const qs = new URLSearchParams({
      old_snapshot_id: params.old_snapshot_id,
      new_snapshot_id: params.new_snapshot_id,
      vanilla_relpath: params.vanilla_relpath,
      mod_relpath: params.mod_relpath,
      mod_registry_id: params.mod_registry_id,
    });
    if (params.old_vanilla_relpath) {
      qs.set("old_vanilla_relpath", params.old_vanilla_relpath);
    }
    if (params.new_vanilla_relpath) {
      qs.set("new_vanilla_relpath", params.new_vanilla_relpath);
    }
    if (params.object_id) {
      qs.set("object_id", params.object_id);
    }
    return requestJson<GameUpdateDiffResponse>(
      `/api/validate/game-update/diff?${qs.toString()}`,
    );
  },

  ignoreFindings(payload: ValidateIgnoreRequest): Promise<ValidateIgnoreResponse> {
    return requestJson<ValidateIgnoreResponse>("/api/validate/ignore", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  unignoreFindings(payload: ValidateIgnoreRequest): Promise<ValidateIgnoreResponse> {
    return requestJson<ValidateIgnoreResponse>("/api/validate/unignore", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  getCatalogCategories(): Promise<{ categories: CatalogCategory[] }> {
    return requestJson<{ categories: CatalogCategory[] }>("/api/catalog/categories");
  },

  getCatalogEntries(params: {
    category?: string;
    folder?: string;
    mod?: string;
    search?: string;
    overridden_only?: boolean;
    limit?: number;
    offset?: number;
  }): Promise<CatalogEntriesResponse> {
    const qs = new URLSearchParams();
    if (params.category) qs.set("category", params.category);
    if (params.folder) qs.set("folder", params.folder);
    if (params.mod) qs.set("mod", params.mod);
    if (params.search) qs.set("search", params.search);
    if (params.overridden_only !== undefined) {
      qs.set("overridden_only", params.overridden_only ? "true" : "false");
    }
    if (params.limit !== undefined) qs.set("limit", String(params.limit));
    if (params.offset !== undefined) qs.set("offset", String(params.offset));
    const query = qs.toString();
    return requestJson<CatalogEntriesResponse>(`/api/catalog/entries${query ? `?${query}` : ""}`);
  },

  getCatalogEntity(category: string, objectId: string): Promise<CatalogEntityDetail> {
    const qs = new URLSearchParams({
      category,
      object_id: objectId,
    });
    return requestJson<CatalogEntityDetail>(`/api/catalog/entity?${qs.toString()}`);
  },

  sendCatalogEntityToPatch(
    payload: SendCatalogToPatchRequest,
  ): Promise<{ entry: PatchEntryDto; patch: PatchDetail; replaced?: boolean }> {
    return requestJson<{ entry: PatchEntryDto; patch: PatchDetail; replaced?: boolean }>("/api/catalog/send-to-patch", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  getTechTree(params?: {
    area?: string;
    tier?: number;
    mod?: string;
    search?: string;
  }): Promise<TechTreeResponse> {
    const qs = new URLSearchParams();
    if (params?.area) qs.set("area", params.area);
    if (params?.tier !== undefined) qs.set("tier", String(params.tier));
    if (params?.mod) qs.set("mod", params.mod);
    if (params?.search) qs.set("search", params.search);
    const query = qs.toString();
    return requestJson<TechTreeResponse>(`/api/catalog/tech-tree${query ? `?${query}` : ""}`);
  },

  getTechSubgraph(techId: string, maxDepth = 4): Promise<TechSubgraphResponse> {
    const qs = new URLSearchParams({ max_depth: String(maxDepth) });
    return requestJson<TechSubgraphResponse>(
      `/api/catalog/tech-tree/${encodeURIComponent(techId)}?${qs.toString()}`,
    );
  },

  saveTechLayoutToPatch(slug: string, payload: TechLayoutRequest): Promise<TechLayoutResponse> {
    return requestJson<TechLayoutResponse>(
      `/api/patches/${encodeURIComponent(slug)}/tech-layout`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  listPlaysetSnapshots(slug: string): Promise<PlaysetSnapshotsResponse> {
    return requestJson<PlaysetSnapshotsResponse>(
      `/api/playsets/${encodeURIComponent(slug)}/snapshots`,
    );
  },

  createPlaysetSnapshot(slug: string, label = ""): Promise<PlaysetSnapshotDto> {
    return requestJson<PlaysetSnapshotDto>(
      `/api/playsets/${encodeURIComponent(slug)}/snapshots`,
      {
        method: "POST",
        body: JSON.stringify({ label }),
      },
    );
  },

  restorePlaysetSnapshot(
    slug: string,
    snapshotId: string,
  ): Promise<RestorePlaysetSnapshotResponse> {
    return requestJson<RestorePlaysetSnapshotResponse>(
      `/api/playsets/${encodeURIComponent(slug)}/snapshots/${encodeURIComponent(snapshotId)}/restore`,
      {
        method: "POST",
      },
    );
  },

  /** Not used by this app; kept, like its route, for external callers. */
  comparePlaysets(
    left: string,
    right: string,
    leftSnapshot?: string,
    rightSnapshot?: string,
  ): Promise<PlaysetDiffResponse> {
    const qs = new URLSearchParams({ left, right });
    if (leftSnapshot) qs.set("left_snapshot", leftSnapshot);
    if (rightSnapshot) qs.set("right_snapshot", rightSnapshot);
    return requestJson<PlaysetDiffResponse>(`/api/playsets/compare?${qs.toString()}`);
  },

  previewFixDependencies(
    slug: string,
    strategy: DependencyFixStrategy = "minimal",
    includeWhatIf = true,
  ): Promise<DependencyFixPreviewResponse> {
    return requestJson<DependencyFixPreviewResponse>(
      `/api/playsets/${encodeURIComponent(slug)}/fix-dependencies/preview`,
      {
        method: "POST",
        body: JSON.stringify({ strategy, include_whatif: includeWhatIf }),
      },
    );
  },

  applyFixDependencies(
    slug: string,
    strategy: DependencyFixStrategy = "minimal",
  ): Promise<DependencyFixApplyResponse> {
    return requestJson<DependencyFixApplyResponse>(
      `/api/playsets/${encodeURIComponent(slug)}/fix-dependencies/apply`,
      {
        method: "POST",
        body: JSON.stringify({ strategy }),
      },
    );
  },

  getModRecords(): Promise<ModRecordsResponse> {
    return requestJson<ModRecordsResponse>("/api/mod-records");
  },

  createModLink(
    registryId: string,
    targetRegistryId: string,
    options?: { source?: "user" | "steam"; quote?: string },
  ): Promise<CreateModLinkResponse> {
    const body: Record<string, unknown> = {
      registry_id: registryId,
      target_registry_id: targetRegistryId,
    };
    if (options?.source !== undefined) body.source = options.source;
    if (options?.quote !== undefined) body.quote = options.quote;
    return requestJson<CreateModLinkResponse>("/api/mod-records/links", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  getModSuggestions(): Promise<ModSuggestionsResponse> {
    return requestJson<ModSuggestionsResponse>("/api/mod-records/suggestions");
  },

  dismissModSuggestion(
    registryId: string,
    targetRegistryId: string,
  ): Promise<ModRecordsResponse> {
    return requestJson<ModRecordsResponse>("/api/mod-records/suggestions/dismiss", {
      method: "POST",
      body: JSON.stringify({
        registry_id: registryId,
        target_registry_id: targetRegistryId,
      }),
    });
  },

  deleteModLink(registryId: string, targetRegistryId: string): Promise<DeleteModLinkResponse> {
    const qs = new URLSearchParams({
      registry_id: registryId,
      target_registry_id: targetRegistryId,
    });
    return requestJson<DeleteModLinkResponse>(`/api/mod-records/links?${qs.toString()}`, {
      method: "DELETE",
    });
  },

  markModLinkChecked(registryId: string, targetRegistryId: string): Promise<ModRecordsResponse> {
    return requestJson<ModRecordsResponse>("/api/mod-records/links/mark-checked", {
      method: "POST",
      body: JSON.stringify({
        registry_id: registryId,
        target_registry_id: targetRegistryId,
      }),
    });
  },

  updateModNotes(registryId: string, notes: string): Promise<ModRecordsResponse> {
    return requestJson<ModRecordsResponse>("/api/mod-records/notes", {
      method: "PUT",
      body: JSON.stringify({
        registry_id: registryId,
        notes,
      }),
    });
  },

  markUpstreamChecked(registryId: string): Promise<ModRecordsResponse> {
    return requestJson<ModRecordsResponse>(
      `/api/mod-records/${encodeURIComponent(registryId)}/upstream-checked`,
      { method: "POST" },
    );
  },

  listCampaignSaves(limit = 8): Promise<CampaignSavesListResponse> {
    return requestJson<CampaignSavesListResponse>(
      `/api/saves/campaigns?limit=${encodeURIComponent(String(limit))}`,
    );
  },

  restoreCampaignSave(
    campaignDir: string,
    saveFilename: string,
  ): Promise<RestoreCampaignResponse> {
    return requestJson<RestoreCampaignResponse>("/api/saves/restore", {
      method: "POST",
      body: JSON.stringify({
        campaign_dir: campaignDir,
        save_filename: saveFilename,
      }),
    });
  },

  resumeCampaignSave(
    campaignDir: string,
    saveFilename: string,
  ): Promise<ResumeCampaignResponse> {
    return requestJson<ResumeCampaignResponse>("/api/saves/resume", {
      method: "POST",
      body: JSON.stringify({
        campaign_dir: campaignDir,
        save_filename: saveFilename,
      }),
    });
  },

  getSaveContentUsage(params?: {
    campaign_dir?: string;
    save_filename?: string;
    registry_id?: string;
  }): Promise<SaveContentUsageResponse> {
    const qs = new URLSearchParams();
    if (params?.campaign_dir) qs.set("campaign_dir", params.campaign_dir);
    if (params?.save_filename) qs.set("save_filename", params.save_filename);
    if (params?.registry_id) qs.set("registry_id", params.registry_id);
    const query = qs.toString();
    return requestJson<SaveContentUsageResponse>(
      `/api/saves/content-usage${query ? `?${query}` : ""}`,
    );
  },

  getFrozenMods(): Promise<FrozenModsListResponse> {
    return requestJson<FrozenModsListResponse>("/api/frozen-mods");
  },

  getFinalizeProgress(): Promise<FinalizeProgressDto> {
    return requestJson<FinalizeProgressDto>("/api/frozen-mods/progress");
  },

  setFrozenModsLocation(path: string | null): Promise<FrozenModsLocationResponse> {
    return requestJson<FrozenModsLocationResponse>("/api/frozen-mods/location", {
      method: "PUT",
      body: JSON.stringify({ path }),
    });
  },

  openFrozenModsFolder(): Promise<{ opened: string }> {
    return requestJson<{ opened: string }>("/api/frozen-mods/open", {
      method: "POST",
    });
  },

  deleteFrozenMod(storeKey: string, digest: string): Promise<{ deleted: string }> {
    return requestJson<{ deleted: string }>(
      `/api/frozen-mods/${encodeURIComponent(storeKey)}/${encodeURIComponent(digest)}`,
      { method: "DELETE" },
    );
  },

  previewFinalizePlayset(slug: string): Promise<FinalizeDryRunResponse> {
    return requestJson<FinalizeDryRunResponse>(
      `/api/playsets/${encodeURIComponent(slug)}/finalize?dry_run=true`,
      { method: "POST" },
    );
  },

  finalizePlayset(slug: string): Promise<FinalizePlaysetResponse> {
    return requestJson<FinalizePlaysetResponse>(
      `/api/playsets/${encodeURIComponent(slug)}/finalize`,
      { method: "POST" },
    );
  },

  unfinalizePlayset(slug: string, setLive = false): Promise<UnfinalizePlaysetResponse> {
    return requestJson<UnfinalizePlaysetResponse>(
      `/api/playsets/${encodeURIComponent(slug)}/unfinalize${setLive ? "?set_live=true" : ""}`,
      { method: "POST" },
    );
  },

  getPinSourcesPreview(slug: string): Promise<PinSourcesPreviewResponse> {
    return requestJson<PinSourcesPreviewResponse>(
      `/api/patches/${encodeURIComponent(slug)}/pin-sources/preview`,
    );
  },

  pinPatchSources(slug: string, req: PinSourcesRequest): Promise<PinSourcesResponse> {
    return requestJson<PinSourcesResponse>(
      `/api/patches/${encodeURIComponent(slug)}/pin-sources`,
      {
        method: "POST",
        body: JSON.stringify(req),
      },
    );
  },

  getNativeUpstreamDiff(slug: string, entryId: string): Promise<UpstreamDiffResultDto> {
    return requestJson<UpstreamDiffResultDto>(
      `/api/patches/${encodeURIComponent(slug)}/entries/${encodeURIComponent(entryId)}/upstream-diff`,
    );
  },

  listExternalPatches(): Promise<ExternalPatchesListResponse> {
    return requestJson<ExternalPatchesListResponse>("/api/external-patches");
  },

  createExternalPatch(
    req: CreateExternalPatchRequest,
  ): Promise<{ patch: import("./types").TrackedExternalPatchDto }> {
    return requestJson<{ patch: import("./types").TrackedExternalPatchDto }>(
      "/api/external-patches",
      {
        method: "POST",
        body: JSON.stringify(req),
      },
    );
  },

  pinExternalPatch(
    trackId: string,
    req: PinExternalPatchRequest,
  ): Promise<{ pinned_count: number; patch: import("./types").TrackedExternalPatchDto }> {
    return requestJson<{ pinned_count: number; patch: import("./types").TrackedExternalPatchDto }>(
      `/api/external-patches/${encodeURIComponent(trackId)}/pin`,
      {
        method: "POST",
        body: JSON.stringify(req),
      },
    );
  },

  getExternalUpstreamDiff(trackId: string, entryId: string): Promise<UpstreamDiffResultDto> {
    return requestJson<UpstreamDiffResultDto>(
      `/api/external-patches/${encodeURIComponent(trackId)}/entries/${encodeURIComponent(entryId)}/upstream-diff`,
    );
  },

  deleteExternalPatch(trackId: string): Promise<{ deleted: string }> {
    return requestJson<{ deleted: string }>(
      `/api/external-patches/${encodeURIComponent(trackId)}`,
      { method: "DELETE" },
    );
  },

  resetExternalPatches(): Promise<ResetExternalPatchesResponse> {
    return requestJson<ResetExternalPatchesResponse>("/api/external-patches/reset", {
      method: "POST",
    });
  },
};
