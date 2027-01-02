import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { api, ApiError } from "../api/client";
import type {
  AuditFinding,
  BaselineReport,
  CampaignSaveSummaryDto,
  ModSummary,
  PlaysetDetail,
  SaveContentAvailableSave,
  SaveContentModResult,
  SaveContentUsageResponse,
  StatusResponse,
  TechTreeResponse,
} from "../api/types";
import { ModInspectorDrawer } from "../components/ModInspectorDrawer";
import { SaveContentCheckModal } from "../components/SaveContentCheckModal";
import { BaselineAuditPanel } from "../components/validate/BaselineAuditPanel";
import { LoadOrderView } from "../views/LoadOrderView";

vi.mock("../api/client", () => {
  class MockApiError extends Error {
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

  return {
    ApiError: MockApiError,
    api: {
      getStatus: vi.fn(),
      getParadoxStatus: vi.fn(),
      getSystemVersion: vi.fn(),
      listPlaysets: vi.fn(),
      getPlayset: vi.fn(),
      updatePlayset: vi.fn(),
      listMods: vi.fn(),
      getModDetail: vi.fn(),
      listPatches: vi.fn(),
      listExternalPatches: vi.fn().mockResolvedValue({ tracked: [], eligible_mods: [] }),
      fetchValidateBaseline: vi.fn(),
      getErrorLogReport: vi.fn(),
      fetchValidateCandidates: vi.fn(),
      listConflicts: vi.fn(),
      getTechTree: vi.fn(),
      getModRecords: vi.fn(),
      getModSuggestions: vi.fn(),
      refreshSteam: vi.fn(),
      listCampaignSaves: vi.fn(),
      getFrozenMods: vi.fn(),
      getFinalizeProgress: vi.fn(),
      listPlaysetSnapshots: vi.fn(),
      ignoreFindings: vi.fn(),
      unignoreFindings: vi.fn(),
      getSaveContentUsage: vi.fn(),
    },
  };
});

function makeMod(overrides: Partial<ModSummary> = {}): ModSummary {
  return {
    registry_id: "mod/ugc_101.mod",
    name: "Alpha Mod",
    supported_version: "4.6.*",
    version_status: "compatible",
    remote_file_id: "101",
    tags: ["Gameplay"],
    picture: null,
    version: "1.0.0",
    path: "/mods/alpha",
    archive: null,
    is_archive: false,
    replace_path: [],
    dependencies: [],
    parse_warnings: [],
    steam: null,
    is_outdated: false,
    win_count: 1,
    loss_count: 0,
    ...overrides,
  };
}

function makePlayset(items: PlaysetDetail["items"]): PlaysetDetail {
  return {
    slug: "main",
    name: "Main Playset",
    source: "manual",
    updated_at: "2027-01-02T00:00:00Z",
    items,
  };
}

function makePlaysetModItem(registryId: string, enabled = true): PlaysetDetail["items"][number] {
  return {
    type: "mod",
    registry_id: registryId,
    enabled,
    note: "",
    id: null,
    title: null,
    collapsed: false,
    color: null,
  };
}

function makeSaveOption(
  overrides: Partial<SaveContentAvailableSave> = {},
): SaveContentAvailableSave {
  return {
    campaign_dir: "une_111",
    save_filename: "autosave_2250.01.01.sav",
    empire_name: "United Nations of Earth",
    in_game_date: "2250.01.01",
    game_version: "4.6.2",
    mtime_epoch: 1735800000,
    linked_to_playset: true,
    ...overrides,
  };
}

function makeSaveUsageMod(
  overrides: Partial<SaveContentModResult> = {},
): SaveContentModResult {
  return {
    registry_id: "mod/ugc_101.mod",
    name: "Alpha Mod",
    primary_match_count: 1,
    shared_match_count: 0,
    ship_design_match_count: 0,
    primary_categories: [
      {
        category: "common/buildings",
        label: "Buildings",
        matches: [
          {
            id: "building_alpha_hub",
            also_defined_by: [],
            also_in_patches: [],
          },
        ],
      },
    ],
    shared_categories: [],
    ship_design_categories: [],
    checked_id_count: 10,
    unchecked_id_count: 0,
    ...overrides,
  };
}

function makeSaveUsageResponse(
  overrides: Partial<SaveContentUsageResponse> = {},
): SaveContentUsageResponse {
  const save1 = makeSaveOption();
  return {
    available_saves: [save1],
    selected_save: save1,
    selection_reason: "linked_campaign",
    cache_hit: false,
    token_count: 42000,
    scan_ms: 85,
    caveat:
      "Warnings only — only the listed object types are checked. Flags, variables, modifiers (including static modifiers), technologies, and other folders are not checked here. Zero matches does not mean a mod can be safely removed mid-campaign.",
    mods: [makeSaveUsageMod()],
    warnings: [],
    ...overrides,
  };
}

function makeStatus(overrides: Partial<StatusResponse> = {}): StatusResponse {
  return {
    paths: {
      game_dir: "/game",
      user_dir: "/user",
      workshop_dir: "/workshop",
      appworkshop_acf: null,
      errors: [],
    },
    game_version: {
      version: "4.6.2",
      raw_version: "4.6.2",
      mods_compatibility_version: "4.6.*",
    },
    active_playset_slug: "main",
    active_playset_name: "Main Playset",
    has_unapplied_changes: false,
    active_mods: 1,
    total_mods: 1,
    layer_count: 2,
    file_count: 10,
    object_count: 20,
    mod_conflicts: 0,
    vanilla_overrides: 0,
    vanilla_wins: 0,
    additive_merges: 0,
    duplicate_ok: 0,
    parse_warnings: [],
    indexing: {
      state: "ready",
      phase: "ready",
      completed_layers: 1,
      total_layers: 1,
      current_layer_name: "",
      elapsed_ms: 250,
      error: null,
    },
    ...overrides,
  };
}

function makeCampaignSummary(
  overrides: Partial<CampaignSaveSummaryDto> = {},
): CampaignSaveSummaryDto {
  return {
    campaign_dir: "une_111",
    save_filename: "autosave_2250.01.01.sav",
    empire_name: "United Nations of Earth",
    in_game_date: "2250.01.01",
    game_version: "4.6.2",
    version_mismatch: false,
    ironman: false,
    mtime_epoch: 1735800000,
    is_continue_target: false,
    mod_count: 3,
    match_kind: "recorded_playset",
    matched_playset_slug: "main",
    matched_playset_name: "Main Playset",
    target_playset_name: "Main Playset",
    missing_mod_names: [],
    ambiguous_mod_names: [],
    probably_renamed: [],
    diff_vs_current: {
      added_count: 0,
      removed_count: 0,
      reordered: false,
      matches_current: true,
    },
    ...overrides,
  };
}

const SAMPLE_TECH_TREE: TechTreeResponse = {
  areas: ["physics"],
  max_tier: 2,
  total: 0,
  nodes: [],
};

const SAMPLE_BASELINE: BaselineReport = {
  summary: {
    errors: 0,
    warnings: 0,
    infos: 0,
    total_findings: 0,
    health_score: 100,
  },
  counts_by_code: {},
  findings: [],
  error_log_mtime: null,
  ignored_count: 0,
};

function setupAppMocks(mod: ModSummary, playset: PlaysetDetail) {
  vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
  vi.mocked(api.getParadoxStatus).mockResolvedValue({
    stellaris_running: false,
    launcher_running: false,
    blocked_apply: false,
  });
  vi.mocked(api.getSystemVersion).mockResolvedValue({
    version: "0.1.0-beta.11",
    install_mode: "git",
    repo_url: "https://github.com/example/codex-stellaris",
    commit_sha: "abc1234",
    branch: "feat/playset-warnings-and-save-content-check",
    tag: null,
    commits_since_tag: 0,
    dirty: false,
    built_at: null,
    git_error: null,
    last_update_check: null,
  });
  vi.mocked(api.listPlaysets).mockResolvedValue({
    active_slug: playset.slug,
    playsets: [
      {
        slug: playset.slug,
        name: playset.name,
        source: playset.source,
        updated_at: playset.updated_at,
        mod_count: playset.items.length,
        enabled_count: playset.items.filter((i) => i.enabled).length,
      },
    ],
  });
  vi.mocked(api.getPlayset).mockResolvedValue(playset);
  vi.mocked(api.updatePlayset).mockResolvedValue(playset);
  vi.mocked(api.listMods).mockResolvedValue({ mods: [mod] });
  vi.mocked(api.getModDetail).mockResolvedValue(mod);
  vi.mocked(api.listPatches).mockResolvedValue({ patches: [] });
  vi.mocked(api.listExternalPatches).mockResolvedValue({ tracked: [], eligible_mods: [] });
  vi.mocked(api.fetchValidateBaseline).mockResolvedValue(SAMPLE_BASELINE);
  vi.mocked(api.getErrorLogReport).mockResolvedValue({
    log_available: false,
    playset_slug: playset.slug,
    error_log_mtime: null,
    error_log_size: 0,
    session_game_version: null,
    compare_mode: "all",
    baselines: { last_run: null, pinned: null },
    staleness_warnings: [],
    summary: {
      active_new_unique: 0,
      active_new_occurrences: 0,
      active_unchanged_unique: 0,
      active_unchanged_occurrences: 0,
      active_fuzzy_matched_unique: 0,
      knock_on_new_unique: 0,
      knock_on_unchanged_unique: 0,
      overridden_new_unique: 0,
      overridden_unchanged_unique: 0,
      affected_mod_count: 0,
      new_error_mod_count: 0,
      truncated_signatures: 0,
    },
    noise_counts: { duplicate_object: 0, descriptor: 0, empire_designs: 0 },
    mod_groups: [],
    knock_on_entries: [],
    overridden_entries: [],
  });
  vi.mocked(api.fetchValidateCandidates).mockResolvedValue({
    scanned: false,
    total_candidates: 0,
    scanned_count: 0,
    tier_counts: { Blocked: 0, Conflict: 0, Caution: 0, Clean: 0 },
    items: [],
  });
  vi.mocked(api.listConflicts).mockResolvedValue({
    total: 0,
    limit: 50,
    offset: 0,
    items: [],
  });
  vi.mocked(api.getTechTree).mockResolvedValue(SAMPLE_TECH_TREE);
  vi.mocked(api.getModRecords).mockResolvedValue({ records: {}, warnings: [] });
  vi.mocked(api.getModSuggestions).mockResolvedValue({
    mods: {},
    total_suggestions: 0,
    warnings: [],
  });
  vi.mocked(api.refreshSteam).mockResolvedValue({ refreshed_count: 1, warnings: [] });
  vi.mocked(api.listCampaignSaves).mockResolvedValue({ campaigns: [], warnings: [] });
  vi.mocked(api.getFrozenMods).mockResolvedValue({
    location: "/data/frozen_mods",
    default_location: "/data/frozen_mods",
    is_custom: false,
    notice: null,
    total_uncompressed_bytes: 0,
    total_unique_bytes: 0,
    versions: [],
    blocked_apply: false,
    references_error: null,
  });
  vi.mocked(api.getFinalizeProgress).mockResolvedValue({
    active: false,
    slug: null,
    done_mods: 0,
    total_mods: 0,
    done_bytes: 0,
    total_bytes: 0,
    current_mod: null,
  });
}

describe("Q7 warnings & Q8 SaveContentCheckModal", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    window.history.replaceState({}, "", "/");
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  describe("Q7 LoadOrderView refinements", () => {
    it("renders prominent Major Outdated vs quiet minor_older, No Workshop details, plain date, author notice, and never green Confirmed", () => {
      const updatedEpoch = 1678752000;
      const majorOldMod = makeMod({
        registry_id: "mod/ugc_1.mod",
        name: "Major Old Mod",
        supported_version: "3.14.*",
        version_status: "older",
        version_detail: "major_older",
        steam_delisted: true,
        steam_updated_at: updatedEpoch,
        author_warning: true,
        warning_snippet: "Do not remove mid-save",
        confirmed_for_game: true,
        confirmed_match: "4.6",
        confirmed_snippet: "Updated for 4.6",
        steam: {
          title: "Major Old Mod",
          time_updated: updatedEpoch,
          preview_url: "",
          tags: [],
        },
      });
      const minorOldMod = makeMod({
        registry_id: "mod/ugc_2.mod",
        name: "Minor Old Mod",
        supported_version: "4.5.*",
        version_status: "older",
        version_detail: "minor_older",
        confirmed_for_game: true,
        confirmed_match: "4.6.2",
        confirmed_snippet: "Works fine in 4.6.2",
      });

      const playset = makePlayset([
        makePlaysetModItem(majorOldMod.registry_id),
        makePlaysetModItem(minorOldMod.registry_id),
      ]);

      render(
        <LoadOrderView
          playset={playset}
          mods={[majorOldMod, minorOldMod]}
          busyAction={null}
          onUpdateItems={vi.fn()}
          onOpenImport={vi.fn()}
          onRefreshSteam={vi.fn()}
          onInspectMod={vi.fn()}
        />,
      );

      const majorRow = screen.getByText("Major Old Mod").closest<HTMLElement>("[data-mod-row-id]")!;
      const minorRow = screen.getByText("Minor Old Mod").closest<HTMLElement>("[data-mod-row-id]")!;

      // major_older prominent pill vs minor_older quiet pill (no "Outdated" text)
      expect(within(majorRow).getByText("Major Outdated (3.14.*)")).toBeInTheDocument();
      const minorBadge = within(minorRow).getByText("4.5.*");
      expect(minorBadge).toHaveAttribute("title", "Targets an older minor game version (4.5.*)");
      expect(within(minorRow).queryByText(/Outdated/i)).not.toBeInTheDocument();

      // Neutral No Workshop details with tooltip
      const noDetails = within(majorRow).getByText("No Workshop details");
      expect(noDetails).toHaveAttribute(
        "title",
        "Steam's public API returns no details for this mod. It may be unlisted, hidden or removed, so Codex can't check it for updates.",
      );
      expect(noDetails.className).toMatch(/slate/);

      // Plain update date without "abandoned"
      const expectedShortDate = new Date(updatedEpoch * 1000).toLocaleDateString(undefined, {
        year: "numeric",
        month: "short",
        day: "numeric",
      });
      expect(within(majorRow).getByText(`Updated ${expectedShortDate}`)).toBeInTheDocument();
      expect(screen.queryByText(/abandoned/i)).not.toBeInTheDocument();

      // Author notice quiet pill with snippet tooltip
      const authorPill = within(majorRow).getByText("Author notice");
      expect(authorPill).toHaveAttribute("title", "Do not remove mid-save");

      // Never renders confirmed_for_game as a green Confirmed badge
      expect(screen.queryByText(/\bConfirmed\b/i)).not.toBeInTheDocument();
      expect(screen.queryByText(/Mentions 4\.6/i)).not.toBeInTheDocument();
    });

    it("Outdated quick filter matches major_older, legacy older without version_detail, and is_outdated while excluding minor_older", () => {
      const mods = [
        makeMod({
          registry_id: "mod/major.mod",
          name: "Major Mod",
          supported_version: "3.12.*",
          version_status: "older",
          version_detail: "major_older",
        }),
        makeMod({
          registry_id: "mod/legacy_older.mod",
          name: "Legacy Older Mod",
          supported_version: "3.14.*",
          version_status: "older",
          version_detail: undefined,
        }),
        makeMod({
          registry_id: "mod/stale_dl.mod",
          name: "Stale Download Mod",
          supported_version: "4.6.*",
          version_status: "compatible",
          version_detail: "compatible",
          is_outdated: true,
        }),
        makeMod({
          registry_id: "mod/minor.mod",
          name: "Minor Older Mod",
          supported_version: "4.5.*",
          version_status: "older",
          version_detail: "minor_older",
        }),
        makeMod({
          registry_id: "mod/current.mod",
          name: "Current Mod",
          supported_version: "4.6.*",
          version_status: "compatible",
          version_detail: "compatible",
        }),
      ];

      const playset = makePlayset(mods.map((m) => makePlaysetModItem(m.registry_id)));

      render(
        <LoadOrderView
          playset={playset}
          mods={mods}
          busyAction={null}
          onUpdateItems={vi.fn()}
          onOpenImport={vi.fn()}
          onRefreshSteam={vi.fn()}
          onInspectMod={vi.fn()}
        />,
      );

      fireEvent.click(screen.getByRole("button", { name: "Outdated" }));

      expect(screen.getByText("Major Mod")).toBeInTheDocument();
      expect(screen.getByText("Legacy Older Mod")).toBeInTheDocument();
      expect(screen.getByText("Stale Download Mod")).toBeInTheDocument();
      expect(screen.queryByText("Minor Older Mod")).not.toBeInTheDocument();
      expect(screen.queryByText("Current Mod")).not.toBeInTheDocument();
    });
  });

  describe("Q7 ModInspectorDrawer refinements", () => {
    it("replaces Updated row (single row), renders No Workshop details, author_warning, neutral Mentions text, and gates Check against save", async () => {
      const updatedEpoch = 1678752000;
      const enabledMod = makeMod({
        registry_id: "mod/ugc_101.mod",
        name: "Enabled Mod",
        supported_version: "3.14.*",
        version_status: "older",
        version_detail: "major_older",
        steam_delisted: true,
        steam_updated_at: updatedEpoch,
        author_warning: true,
        warning_snippet: "Requires new game",
        confirmed_for_game: true,
        confirmed_match: "4.6",
        confirmed_snippet: "Tested on 4.6.2",
        steam: {
          title: "Enabled Mod Workshop",
          time_updated: updatedEpoch,
          preview_url: "",
          tags: [],
          description: "Workshop body",
        },
      });
      const disabledMod = makeMod({
        registry_id: "mod/ugc_202.mod",
        name: "Disabled Mod",
      });
      const patchMod = makeMod({
        registry_id: "mod/codex_patch_sort.mod",
        name: "Sort Patch",
        remote_file_id: null,
      });

      vi.mocked(api.getModDetail).mockImplementation(async (rid) => {
        if (rid === enabledMod.registry_id) return enabledMod;
        if (rid === disabledMod.registry_id) return disabledMod;
        return patchMod;
      });

      const onCheckAgainstSave = vi.fn();
      const enabledModIds = new Set([enabledMod.registry_id, patchMod.registry_id]);

      const { rerender } = render(
        <ModInspectorDrawer
          registryId={enabledMod.registry_id}
          fallbackMod={enabledMod}
          allMods={[enabledMod, disabledMod, patchMod]}
          enabledModIds={enabledModIds}
          onClose={vi.fn()}
          onViewConflicts={vi.fn()}
          onCheckAgainstSave={onCheckAgainstSave}
        />,
      );

      await waitFor(() => {
        expect(api.getModDetail).toHaveBeenCalledWith(enabledMod.registry_id);
      });

      // Only one <dt>Updated</dt> row
      const updatedLabels = screen.getAllByText("Updated");
      expect(updatedLabels).toHaveLength(1);
      const expectedDate = new Date(updatedEpoch * 1000).toLocaleDateString(undefined, {
        year: "numeric",
        month: "short",
        day: "numeric",
      });
      expect(screen.getByText(expectedDate)).toBeInTheDocument();

      // Neutral No Workshop details, author notice + snippet, neutral Mentions + snippet
      expect(screen.getByText("No Workshop details")).toHaveAttribute(
        "title",
        "Steam's public API returns no details for this mod. It may be unlisted, hidden or removed, so Codex can't check it for updates.",
      );
      expect(screen.getByText("Author notice")).toBeInTheDocument();
      expect(screen.getByText("Requires new game")).toBeInTheDocument();
      expect(screen.getByText("Mentions 4.6")).toBeInTheDocument();
      expect(screen.getByText('"Tested on 4.6.2"')).toBeInTheDocument();
      expect(screen.queryByText(/\bConfirmed\b/i)).not.toBeInTheDocument();

      // Enabled non-patch mod shows "Check against save"
      const checkBtn = screen.getByRole("button", { name: "Check against save" });
      fireEvent.click(checkBtn);
      expect(onCheckAgainstSave).toHaveBeenCalledWith(enabledMod.registry_id);

      // Disabled mod hides "Check against save"
      rerender(
        <ModInspectorDrawer
          registryId={disabledMod.registry_id}
          fallbackMod={disabledMod}
          allMods={[enabledMod, disabledMod, patchMod]}
          enabledModIds={enabledModIds}
          onClose={vi.fn()}
          onViewConflicts={vi.fn()}
          onCheckAgainstSave={onCheckAgainstSave}
        />,
      );
      await waitFor(() => {
        expect(api.getModDetail).toHaveBeenCalledWith(disabledMod.registry_id);
      });
      expect(screen.queryByRole("button", { name: "Check against save" })).not.toBeInTheDocument();

      // Enabled Codex patch hides "Check against save"
      rerender(
        <ModInspectorDrawer
          registryId={patchMod.registry_id}
          fallbackMod={patchMod}
          allMods={[enabledMod, disabledMod, patchMod]}
          enabledModIds={enabledModIds}
          onClose={vi.fn()}
          onViewConflicts={vi.fn()}
          onCheckAgainstSave={onCheckAgainstSave}
        />,
      );
      await waitFor(() => {
        expect(api.getModDetail).toHaveBeenCalledWith(patchMod.registry_id);
      });
      expect(screen.queryByRole("button", { name: "Check against save" })).not.toBeInTheDocument();
    });
  });

  describe("Q7 BaselineAuditPanel", () => {
    it("does NOT render a Disable button for author_warning findings", () => {
      const modA = makeMod({ registry_id: "mod/ugc_101.mod", name: "Alpha Mod" });
      const finding: AuditFinding = {
        finding_id: "f_author_warn",
        code: "author_warning",
        severity: "info",
        category: "compatibility",
        title: "Author notice in Steam description",
        detail: "Author advises starting a new save.",
        registry_ids: [modA.registry_id],
        suggested_action: "Review the mod's Steam description.",
        ignored: false,
      };
      const report: BaselineReport = {
        summary: {
          errors: 0,
          warnings: 0,
          infos: 1,
          total_findings: 1,
          health_score: 100,
        },
        counts_by_code: { author_warning: 1 },
        findings: [finding],
        error_log_mtime: null,
        ignored_count: 0,
      };

      render(
        <BaselineAuditPanel
          baselineReport={report}
          baselineLoading={false}
          healthColor="text-emerald-300"
          severityFilter="all"
          onSeverityFilterChange={vi.fn()}
          categoryFilter="all"
          onCategoryFilterChange={vi.fn()}
          baselineSearch=""
          onBaselineSearchChange={vi.fn()}
          filteredFindings={[finding]}
          modNameMap={new Map([[modA.registry_id, modA]])}
          onRefreshBaseline={vi.fn()}
          onInspectMod={vi.fn()}
          onJumpToConflicts={vi.fn()}
          onJumpToPatchBuilder={vi.fn()}
          enabledModIds={new Set([modA.registry_id])}
          onDisableMod={vi.fn().mockResolvedValue({ ok: true })}
        />,
      );

      expect(screen.getByText("Author notice in Steam description")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /^Disable$/i })).not.toBeInTheDocument();
    });
  });

  describe("Q8 SaveContentCheckModal", () => {
    it("shows loading spinner, caveat banner on zero matches and null selected_save, warnings, and Linked badge", async () => {
      let resolveScan: (val: SaveContentUsageResponse) => void = () => {};
      vi.mocked(api.getSaveContentUsage).mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveScan = resolve;
          }),
      );

      const { rerender } = render(
        <SaveContentCheckModal
          open={true}
          registryId={null}
          activePlaysetSlug="main"
          onClose={vi.fn()}
          onClearRegistryFilter={vi.fn()}
        />,
      );

      expect(screen.getByText("Scanning save gamestate…")).toBeInTheDocument();
      // Always-visible guardrail banner even while loading
      expect(screen.getByRole("note")).toHaveTextContent(/not checked/i);

      await act(async () => {
        resolveScan(
          makeSaveUsageResponse({
            mods: [
              makeSaveUsageMod({
                primary_match_count: 0,
                shared_match_count: 0,
                ship_design_match_count: 0,
                primary_categories: [],
              }),
            ],
            warnings: ["Save references disabled mod 'Old Civic Pack'."],
          }),
        );
      });

      expect(await screen.findByText("Save check warnings")).toBeInTheDocument();
      expect(
        screen.getByText("Save references disabled mod 'Old Civic Pack'."),
      ).toBeInTheDocument();
      expect(screen.getByText("Linked")).toBeInTheDocument();
      expect(screen.getByRole("note")).toHaveTextContent(/not checked/i);

      // Re-open with selected_save: null — caveat banner and friendly empty message remain visible
      rerender(
        <SaveContentCheckModal
          open={false}
          registryId={null}
          activePlaysetSlug="main"
          onClose={vi.fn()}
          onClearRegistryFilter={vi.fn()}
        />,
      );

      vi.mocked(api.getSaveContentUsage).mockResolvedValueOnce(
        makeSaveUsageResponse({
          available_saves: [],
          selected_save: null,
          selection_reason: "none",
          mods: [],
          warnings: [],
        }),
      );

      rerender(
        <SaveContentCheckModal
          open={true}
          registryId={null}
          activePlaysetSlug="main"
          onClose={vi.fn()}
          onClearRegistryFilter={vi.fn()}
        />,
      );

      expect(
        await screen.findByText("No Stellaris save files were found to scan."),
      ).toBeInTheDocument();
      expect(screen.getByRole("note")).toHaveTextContent(/not checked/i);
    });

    it("filters by name/ID, keeps shared-only and ship-design-only mods visible when 0-match toggle is off, and collapses Ship designs by default", async () => {
      const primaryMod = makeSaveUsageMod({
        registry_id: "mod/primary.mod",
        name: "Primary Mod",
        primary_match_count: 1,
        primary_categories: [
          {
            category: "common/buildings",
            label: "Buildings",
            matches: [
              {
                id: "building_custom_forge",
                also_defined_by: [],
                also_in_patches: ["Compat Patch"],
              },
            ],
          },
        ],
      });
      const sharedOnlyMod = makeSaveUsageMod({
        registry_id: "mod/shared.mod",
        name: "Shared Only Mod",
        primary_match_count: 0,
        shared_match_count: 1,
        ship_design_match_count: 0,
        primary_categories: [],
        shared_categories: [
          {
            category: "common/traits",
            label: "Traits",
            matches: [
              {
                id: "trait_shared_mind",
                also_defined_by: ["Other Trait Mod"],
                also_in_patches: [],
              },
            ],
          },
        ],
      });
      const shipOnlyMod = makeSaveUsageMod({
        registry_id: "mod/ship.mod",
        name: "Ship Design Only Mod",
        primary_match_count: 0,
        shared_match_count: 0,
        ship_design_match_count: 1,
        primary_categories: [],
        ship_design_categories: [
          {
            category: "common/ship_sizes",
            label: "Ship Sizes",
            matches: [
              {
                id: "dreadnought_hull_x",
                also_defined_by: ["NSC Shipset"],
                also_in_patches: ["Ship Patch"],
              },
            ],
          },
        ],
      });
      const zeroMod = makeSaveUsageMod({
        registry_id: "mod/zero.mod",
        name: "Zero Match Mod",
        primary_match_count: 0,
        shared_match_count: 0,
        ship_design_match_count: 0,
        primary_categories: [],
      });

      vi.mocked(api.getSaveContentUsage).mockResolvedValueOnce(
        makeSaveUsageResponse({
          mods: [primaryMod, sharedOnlyMod, shipOnlyMod, zeroMod],
        }),
      );

      render(
        <SaveContentCheckModal
          open={true}
          registryId={null}
          activePlaysetSlug="main"
          onClose={vi.fn()}
          onClearRegistryFilter={vi.fn()}
        />,
      );

      expect(await screen.findByText("Primary Mod")).toBeInTheDocument();
      expect(screen.getByText("Shared Only Mod")).toBeInTheDocument();
      expect(screen.getByText("Ship Design Only Mod")).toBeInTheDocument();
      expect(screen.queryByText("Zero Match Mod")).not.toBeInTheDocument();

      // Primary and shared IDs + labels
      expect(screen.getByText("building_custom_forge")).toBeInTheDocument();
      expect(screen.getByText("also in patch: Compat Patch")).toBeInTheDocument();
      expect(screen.getByText("trait_shared_mind")).toBeInTheDocument();
      expect(screen.getByText("Also defined by: Other Trait Mod")).toBeInTheDocument();

      // Ship designs starts collapsed
      const shipToggle = screen.getByRole("button", { name: /Ship designs \(1\)/i });
      expect(shipToggle).toHaveAttribute("aria-expanded", "false");
      expect(screen.queryByText("dreadnought_hull_x")).not.toBeInTheDocument();

      // Expanding reveals ship design chip with Also defined by + also in patch
      fireEvent.click(shipToggle);
      expect(shipToggle).toHaveAttribute("aria-expanded", "true");
      expect(screen.getByText("dreadnought_hull_x")).toBeInTheDocument();
      expect(screen.getByText("Also defined by: NSC Shipset")).toBeInTheDocument();
      expect(screen.getByText("also in patch: Ship Patch")).toBeInTheDocument();

      // Toggle "Show mods with 0 matches" shows Zero Match Mod
      const zeroCheckbox = screen.getByRole("checkbox", { name: /Show mods with 0 matches/i });
      fireEvent.click(zeroCheckbox);
      expect(screen.getByText("Zero Match Mod")).toBeInTheDocument();

      // Filter by matched object ID narrows to matching mod
      const filterInput = screen.getByLabelText("Filter by mod name or object ID");
      fireEvent.change(filterInput, { target: { value: "trait_shared_mind" } });
      expect(screen.getByText("Shared Only Mod")).toBeInTheDocument();
      expect(screen.queryByText("Primary Mod")).not.toBeInTheDocument();
      expect(screen.queryByText("Zero Match Mod")).not.toBeInTheDocument();
    });

    it("supports single-mod view at 0 matches, Show all mods in playset, and empty mods + warning", async () => {
      const zeroTarget = makeSaveUsageMod({
        registry_id: "mod/ugc_555.mod",
        name: "Quiet Mod",
        primary_match_count: 0,
        shared_match_count: 0,
        ship_design_match_count: 0,
        primary_categories: [],
      });
      vi.mocked(api.getSaveContentUsage)
        .mockResolvedValueOnce(makeSaveUsageResponse({ mods: [zeroTarget] }))
        .mockResolvedValueOnce(
          makeSaveUsageResponse({
            mods: [],
            warnings: ["Requested mod is not enabled in the active playset."],
          }),
        );

      const onClearRegistryFilter = vi.fn();
      const { rerender } = render(
        <SaveContentCheckModal
          open={true}
          registryId="mod/ugc_555.mod"
          activePlaysetSlug="main"
          onClose={vi.fn()}
          onClearRegistryFilter={onClearRegistryFilter}
        />,
      );

      expect(
        await screen.findByText("0 matches found in checked object categories."),
      ).toBeInTheDocument();
      expect(screen.getAllByText("Quiet Mod")).toHaveLength(2);

      fireEvent.click(screen.getByRole("button", { name: "Show all mods in playset" }));
      expect(onClearRegistryFilter).toHaveBeenCalledTimes(1);

      rerender(
        <SaveContentCheckModal
          open={true}
          registryId={null}
          activePlaysetSlug="main"
          onClose={vi.fn()}
          onClearRegistryFilter={onClearRegistryFilter}
        />,
      );

      await waitFor(() => {
        expect(api.getSaveContentUsage).toHaveBeenLastCalledWith({});
      });
      expect(
        await screen.findByText("Requested mod is not enabled in the active playset."),
      ).toBeInTheDocument();
      expect(
        screen.getByText("No enabled non-patch mods in the active playset to check."),
      ).toBeInTheDocument();
    });

    it("falls back to listCampaignSaves(25) + Try again on initial scan error, and preserves previous save on switch error", async () => {
      const save1 = makeSaveOption({
        campaign_dir: "camp_1",
        save_filename: "s1.sav",
        empire_name: "Empire One",
      });
      const save2 = makeSaveOption({
        campaign_dir: "camp_2",
        save_filename: "s2.sav",
        empire_name: "Empire Two",
        linked_to_playset: false,
      });

      vi.mocked(api.getSaveContentUsage)
        .mockRejectedValueOnce(new ApiError(500, "Corrupt gamestate header"))
        .mockResolvedValueOnce(
          makeSaveUsageResponse({
            available_saves: [save1, save2],
            selected_save: save1,
            mods: [makeSaveUsageMod({ name: "Empire One Mod" })],
          }),
        )
        .mockRejectedValueOnce(new ApiError(500, "Save two unreadable"));

      vi.mocked(api.listCampaignSaves).mockResolvedValueOnce({
        campaigns: [
          makeCampaignSummary({
            campaign_dir: "camp_1",
            save_filename: "s1.sav",
            empire_name: "Empire One",
            matched_playset_slug: "main",
          }),
        ],
        warnings: [],
      });

      render(
        <SaveContentCheckModal
          open={true}
          registryId={null}
          activePlaysetSlug="main"
          onClose={vi.fn()}
          onClearRegistryFilter={vi.fn()}
        />,
      );

      expect(await screen.findByText("Corrupt gamestate header")).toBeInTheDocument();
      await waitFor(() => {
        expect(api.listCampaignSaves).toHaveBeenCalledWith(25);
      });
      expect(screen.getByText("Linked")).toBeInTheDocument();

      // Try again succeeds
      fireEvent.click(screen.getByRole("button", { name: "Try again" }));
      expect(await screen.findByText("Empire One Mod")).toBeInTheDocument();

      // Switching to save2 fails -> reverts dropdown to save1 and keeps Empire One Mod visible
      const select = screen.getByLabelText("Save file") as HTMLSelectElement;
      const save2Value = "camp_2\0s2.sav";
      const save1Value = "camp_1\0s1.sav";
      fireEvent.change(select, { target: { value: save2Value } });

      expect(
        await screen.findByText(/Could not scan selected save \(Save two unreadable\)/i),
      ).toBeInTheDocument();
      expect(select.value).toBe(save1Value);
      expect(screen.getByText("Empire One Mod")).toBeInTheDocument();
    });

    it("discards out-of-order save switch responses and pre-close responses after close-mid-scan -> reopen", async () => {
      const save1 = makeSaveOption({
        campaign_dir: "camp_1",
        save_filename: "s1.sav",
        empire_name: "Empire One",
      });
      const save2 = makeSaveOption({
        campaign_dir: "camp_2",
        save_filename: "s2.sav",
        empire_name: "Empire Two",
      });
      const save3 = makeSaveOption({
        campaign_dir: "camp_3",
        save_filename: "s3.sav",
        empire_name: "Empire Three",
      });

      let resolveSwitch2: (val: SaveContentUsageResponse) => void = () => {};
      let resolveSwitch3: (val: SaveContentUsageResponse) => void = () => {};
      let resolvePreClose: (val: SaveContentUsageResponse) => void = () => {};
      let resolveReopen: (val: SaveContentUsageResponse) => void = () => {};

      vi.mocked(api.getSaveContentUsage)
        .mockResolvedValueOnce(
          makeSaveUsageResponse({
            available_saves: [save1, save2, save3],
            selected_save: save1,
            mods: [makeSaveUsageMod({ name: "Save1 Mod" })],
          }),
        )
        .mockImplementationOnce(
          () =>
            new Promise((resolve) => {
              resolveSwitch2 = resolve;
            }),
        )
        .mockImplementationOnce(
          () =>
            new Promise((resolve) => {
              resolveSwitch3 = resolve;
            }),
        )
        .mockImplementationOnce(
          () =>
            new Promise((resolve) => {
              resolvePreClose = resolve;
            }),
        )
        .mockImplementationOnce(
          () =>
            new Promise((resolve) => {
              resolveReopen = resolve;
            }),
        );

      const { rerender } = render(
        <SaveContentCheckModal
          open={true}
          registryId={null}
          activePlaysetSlug="main"
          onClose={vi.fn()}
          onClearRegistryFilter={vi.fn()}
        />,
      );

      expect(await screen.findByText("Save1 Mod")).toBeInTheDocument();

      const select = screen.getByLabelText("Save file");
      fireEvent.change(select, { target: { value: "camp_2\0s2.sav" } });
      fireEvent.change(select, { target: { value: "camp_3\0s3.sav" } });

      // Newer response (save3) resolves first, stale save2 resolves after and must be ignored
      await act(async () => {
        resolveSwitch3(
          makeSaveUsageResponse({
            available_saves: [save1, save2, save3],
            selected_save: save3,
            mods: [makeSaveUsageMod({ name: "Save3 Mod" })],
          }),
        );
      });
      expect(await screen.findByText("Save3 Mod")).toBeInTheDocument();

      await act(async () => {
        resolveSwitch2(
          makeSaveUsageResponse({
            available_saves: [save1, save2, save3],
            selected_save: save2,
            mods: [makeSaveUsageMod({ name: "Stale Save2 Mod" })],
          }),
        );
      });
      expect(screen.queryByText("Stale Save2 Mod")).not.toBeInTheDocument();
      expect(screen.getByText("Save3 Mod")).toBeInTheDocument();

      // Trigger another scan (pre-close), close mid-scan, reopen, resolve reopen then pre-close
      fireEvent.change(select, { target: { value: "camp_2\0s2.sav" } });
      expect(screen.getByText("Scanning save gamestate…")).toBeInTheDocument();

      rerender(
        <SaveContentCheckModal
          open={false}
          registryId={null}
          activePlaysetSlug="main"
          onClose={vi.fn()}
          onClearRegistryFilter={vi.fn()}
        />,
      );
      rerender(
        <SaveContentCheckModal
          open={true}
          registryId={null}
          activePlaysetSlug="main"
          onClose={vi.fn()}
          onClearRegistryFilter={vi.fn()}
        />,
      );

      await act(async () => {
        resolveReopen(
          makeSaveUsageResponse({
            available_saves: [save1],
            selected_save: save1,
            mods: [makeSaveUsageMod({ name: "Fresh Reopen Mod" })],
          }),
        );
      });
      expect(await screen.findByText("Fresh Reopen Mod")).toBeInTheDocument();

      await act(async () => {
        resolvePreClose(
          makeSaveUsageResponse({
            available_saves: [save2],
            selected_save: save2,
            mods: [makeSaveUsageMod({ name: "Ghost PreClose Mod" })],
          }),
        );
      });
      expect(screen.queryByText("Ghost PreClose Mod")).not.toBeInTheDocument();
      expect(screen.getByText("Fresh Reopen Mod")).toBeInTheDocument();
    });
  });

  describe("Q8 App integration (no auto-prompt & ModalShell stacking)", () => {
    it("toggling a mod off in LoadOrderView does not call getSaveContentUsage or open Save-Game Content Check", async () => {
      const mod = makeMod({ registry_id: "mod/ugc_101.mod", name: "Alpha Mod" });
      const playset = makePlayset([makePlaysetModItem(mod.registry_id, true)]);
      setupAppMocks(mod, playset);

      render(<App />);
      const toggle = await screen.findByRole("checkbox", { name: "Enable Alpha Mod" });
      fireEvent.click(toggle);

      await waitFor(() => {
        expect(api.updatePlayset).toHaveBeenCalled();
      });
      expect(api.getSaveContentUsage).not.toHaveBeenCalled();
      expect(
        screen.queryByRole("dialog", { name: "Save-Game Content Check" }),
      ).not.toBeInTheDocument();
    });

    it("opens SaveContentCheckModal over ModInspectorDrawer and closes only the modal on Escape", async () => {
      const mod = makeMod({ registry_id: "mod/ugc_101.mod", name: "Alpha Mod" });
      const playset = makePlayset([makePlaysetModItem(mod.registry_id, true)]);
      setupAppMocks(mod, playset);
      vi.mocked(api.getSaveContentUsage).mockResolvedValue(
        makeSaveUsageResponse({
          mods: [makeSaveUsageMod({ registry_id: mod.registry_id, name: mod.name })],
        }),
      );

      render(<App />);

      const modNameEl = await screen.findByText("Alpha Mod");
      fireEvent.click(modNameEl);

      const drawer = await screen.findByRole("dialog", { name: "Alpha Mod" });
      const checkBtn = within(drawer).getByRole("button", { name: "Check against save" });
      fireEvent.click(checkBtn);

      const saveModal = await screen.findByRole("dialog", {
        name: "Save-Game Content Check",
      });
      expect(saveModal).toBeInTheDocument();
      expect(api.getSaveContentUsage).toHaveBeenCalledWith({
        registry_id: mod.registry_id,
      });

      // Wait for scan completion so loading state settles before closing
      expect(await within(saveModal).findByText("building_alpha_hub")).toBeInTheDocument();

      // Escape closes SaveContentCheckModal while keeping ModInspectorDrawer open
      fireEvent.keyDown(window, { key: "Escape" });

      await waitFor(() => {
        expect(
          screen.queryByRole("dialog", { name: "Save-Game Content Check" }),
        ).not.toBeInTheDocument();
      });
      expect(screen.getByRole("dialog", { name: "Alpha Mod" })).toBeInTheDocument();
    });
  });
});
