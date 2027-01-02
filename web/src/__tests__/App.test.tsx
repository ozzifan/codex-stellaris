import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { api, ApiError } from "../api/client";
import type {
  AutoDisabledPatchDto,
  BaselineReport,
  CandidateScore,
  CandidatesReport,
  ConflictRecordDto,
  ModSummary,
  PatchSummary,
  PlaysetDetail,
  PlaysetItemDto,
  ScriptImpactReportDto,
  StatusResponse,
  TechTreeResponse,
  VersionInfoResponse,
  WhatIfReport,
} from "../api/types";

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
      reindex: vi.fn(),
      shutdownServer: vi.fn(),
      restartServer: vi.fn(),
      getSystemVersion: vi.fn(),
      checkSystemUpdates: vi.fn(),
      applySystemUpdate: vi.fn(),
      getBackups: vi.fn(),
      createBackup: vi.fn(),
      setBackupLocation: vi.fn(),
      openBackupFolder: vi.fn(),
      deleteRecycleBinEntry: vi.fn(),
      emptyRecycleBin: vi.fn(),
      listPlaysets: vi.fn(),
      getPlayset: vi.fn(),
      listMods: vi.fn(),
      getModDetail: vi.fn(),
      listPatches: vi.fn(),
      getPatch: vi.fn(),
      deployPatch: vi.fn(),
      undeployPatch: vi.fn(),
      deletePatch: vi.fn(),
      listExternalPatches: vi.fn().mockResolvedValue({ tracked: [], eligible_mods: [] }),
      getPinSourcesPreview: vi.fn(),
      pinPatchSources: vi.fn(),
      getNativeUpstreamDiff: vi.fn(),
      createExternalPatch: vi.fn(),
      pinExternalPatch: vi.fn(),
      getExternalUpstreamDiff: vi.fn(),
      deleteExternalPatch: vi.fn(),
      resetExternalPatches: vi.fn(),
      listPlaysetSnapshots: vi.fn(),
      restorePlaysetSnapshot: vi.fn(),
      fetchValidateBaseline: vi.fn(),
      fetchValidateCandidates: vi.fn(),
      scanValidateCandidates: vi.fn(),
      getErrorLogReport: vi.fn(),
      pinErrorLogBaseline: vi.fn(),
      clearErrorLogPin: vi.fn(),
      listConflicts: vi.fn(),
      acceptConflicts: vi.fn(),
      unacceptConflicts: vi.fn(),
      getConflictDiff: vi.fn(),
      createPatch: vi.fn(),
      resolveConflictToPatch: vi.fn(),
      fetchScriptImpact: vi.fn(),
      getCatalogCategories: vi.fn(),
      getCatalogEntries: vi.fn(),
      getTechTree: vi.fn(),
      getTechSubgraph: vi.fn(),
      syncWorkshop: vi.fn(),
      createPlayset: vi.fn(),
      activatePlayset: vi.fn(),
      applyPlayset: vi.fn(),
      updatePlayset: vi.fn(),
      runWhatIfSimulation: vi.fn(),
      getModRecords: vi.fn(),
      getModSuggestions: vi.fn(),
      dismissModSuggestion: vi.fn(),
      refreshSteam: vi.fn(),
      createModLink: vi.fn(),
      deleteModLink: vi.fn(),
      markModLinkChecked: vi.fn(),
      updateModNotes: vi.fn(),
      listCampaignSaves: vi.fn(),
      restoreCampaignSave: vi.fn(),
      resumeCampaignSave: vi.fn(),
      launchStellaris: vi.fn(),
      getFrozenMods: vi.fn(),
      getFinalizeProgress: vi.fn(),
      setFrozenModsLocation: vi.fn(),
      openFrozenModsFolder: vi.fn(),
      deleteFrozenMod: vi.fn(),
      previewFinalizePlayset: vi.fn(),
      finalizePlayset: vi.fn(),
      unfinalizePlayset: vi.fn(),
      forkMod: vi.fn(),
      markUpstreamChecked: vi.fn(),
      getModFiles: vi.fn(),
      createPatchEntryFromMod: vi.fn(),
    },
  };
});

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
      version: "3.14.1",
      raw_version: "3.14.1",
      mods_compatibility_version: "3.14.*",
    },
    active_playset_slug: "default",
    active_playset_name: "Default Playset",
    has_unapplied_changes: false,
    active_mods: 1,
    total_mods: 1,
    layer_count: 2,
    file_count: 10,
    object_count: 25,
    mod_conflicts: 1,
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
      elapsed_ms: 500,
      error: null,
    },
    ...overrides,
  };
}

const SAMPLE_MOD: ModSummary = {
  registry_id: "mod_1",
  name: "Alpha Mod",
  supported_version: "3.14.*",
  version_status: "compatible",
  remote_file_id: "12345",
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
  win_count: 2,
  loss_count: 0,
};

const SAMPLE_PLAYSET: PlaysetDetail = {
  slug: "default",
  name: "Default Playset",
  source: "manual",
  updated_at: "2026-12-15T00:00:00Z",
  items: [
    {
      type: "mod",
      registry_id: "mod_1",
      enabled: true,
      note: "",
      id: null,
      title: null,
      collapsed: false,
      color: null,
    },
  ],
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
};

const SAMPLE_TECH_TREE: TechTreeResponse = {
  areas: ["physics"],
  max_tier: 3,
  total: 1,
  nodes: [
    {
      tech_id: "tech_alpha",
      name: "Alpha Tech",
      description: "Test tech",
      area: "physics",
      tier: 1,
      raw_tier: "1",
      cost: 1000,
      raw_cost: "1000",
      category: ["field_manipulation"],
      is_rare: false,
      is_dangerous: false,
      levels: null,
      winner_layer: 0,
      winner_mod: "Vanilla",
      relpath: "common/technology/00_phys_tech.txt",
      prerequisites: [],
      has_complex_prerequisites: false,
      unlocks: [],
    },
  ],
};

function seedAdvancedMode(): void {
  window.localStorage.setItem("codex.uiMode", "advanced");
}

describe("App smoke tests", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.history.replaceState({}, "", "/");
    seedAdvancedMode();

    vi.mocked(api.getParadoxStatus).mockResolvedValue({
      stellaris_running: false,
      launcher_running: false,
      blocked_apply: false,
    });
    vi.mocked(api.getSystemVersion).mockResolvedValue({
      version: "0.9.0",
      install_mode: "git",
      repo_url: "https://github.com/example/codex-stellaris",
      commit_sha: "abc1234",
      branch: "main",
      tag: "v0.9.0",
      commits_since_tag: 0,
      dirty: false,
      built_at: null,
      git_error: null,
      last_update_check: null,
    });
    vi.mocked(api.listPlaysets).mockResolvedValue({
      active_slug: "default",
      playsets: [
        {
          slug: "default",
          name: "Default Playset",
          source: "manual",
          updated_at: "2026-12-15T00:00:00Z",
          mod_count: 1,
          enabled_count: 1,
        },
      ],
    });
    vi.mocked(api.getPlayset).mockResolvedValue(SAMPLE_PLAYSET);
    vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD] });
    vi.mocked(api.getModDetail).mockResolvedValue(SAMPLE_MOD);
    vi.mocked(api.listPatches).mockResolvedValue({ patches: [] });
    vi.mocked(api.listExternalPatches).mockResolvedValue({ tracked: [], eligible_mods: [] });
    vi.mocked(api.fetchValidateBaseline).mockResolvedValue(SAMPLE_BASELINE);
    vi.mocked(api.getErrorLogReport).mockResolvedValue({
      log_available: false,
      playset_slug: "main",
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
    vi.mocked(api.refreshSteam).mockResolvedValue({
      refreshed_count: 1,
      warnings: [],
    });
    vi.mocked(api.listCampaignSaves).mockResolvedValue({
      campaigns: [],
      warnings: [],
    });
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
  });

  afterEach(() => {
    window.history.replaceState({}, "", "/");
  });

  it("opens the mod inspector with Enter and closes the Launch menu with Escape or an outside click (SC-507, SC-610)", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    render(<App />);
    const row = (await screen.findByText("Alpha Mod")).closest<HTMLElement>("[data-mod-row-id]")!;
    fireEvent.keyDown(within(row).getAllByRole("button")[0], { key: "Enter" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    fireEvent.keyDown(row, { key: "Enter" });
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    const launch = screen.getByRole("button", { name: /Launch Stellaris/i });
    fireEvent.click(launch);
    fireEvent.keyDown(screen.getByText("Direct Executable"), { key: "Escape" });
    expect(screen.queryByText("Direct Executable")).not.toBeInTheDocument();
    fireEvent.click(launch);
    fireEvent.mouseDown(screen.getByText("Direct Executable"));
    expect(screen.getByText("Direct Executable")).toBeInTheDocument();
    fireEvent.mouseDown(document.body);
    expect(screen.queryByText("Direct Executable")).not.toBeInTheDocument();
  });

  it("shows start-up path warnings once and lets them be dismissed", async () => {
    const paths = { ...makeStatus().paths, errors: ["Ignored config.json: bad", "Old data in C:/old"] };
    vi.mocked(api.getStatus).mockImplementation(async () => makeStatus({ paths: { ...paths, errors: [...paths.errors] } }));
    render(<App />);
    expect(await screen.findByText("Ignored config.json: bad")).toBeInTheDocument();
    expect(screen.getByText("Old data in C:/old")).toBeInTheDocument();
    for (const button of screen.getAllByRole("button", { name: "Dismiss notification" })) fireEvent.click(button);

    fireEvent.click(await screen.findByRole("button", { name: /Refresh Steam/i }));
    expect(await screen.findByText(/Refreshed Steam metadata/i)).toBeInTheDocument();
    expect(screen.queryByText("Ignored config.json: bad")).not.toBeInTheDocument();
  });

  it("does not re-show dismissed paths.errors warnings when a new warning appears, but re-shows if cleared and returning", async () => {
    let errors = ["Warning A"];
    vi.mocked(api.getStatus).mockImplementation(async () =>
      makeStatus({ paths: { ...makeStatus().paths, errors: [...errors] } }),
    );
    render(<App />);
    expect(await screen.findByText("Warning A")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Dismiss notification" }));
    expect(screen.queryByText("Warning A")).not.toBeInTheDocument();

    // New warning appears alongside Warning A -> only Warning B is shown
    errors = ["Warning A", "Warning B"];
    fireEvent.click(screen.getByRole("button", { name: /Refresh Steam/i }));
    expect(await screen.findByText("Warning B")).toBeInTheDocument();
    expect(screen.queryByText("Warning A")).not.toBeInTheDocument();

    for (const button of screen.getAllByRole("button", { name: "Dismiss notification" })) {
      fireEvent.click(button);
    }

    // Warning A disappears completely
    errors = [];
    fireEvent.click(screen.getByRole("button", { name: /Refresh Steam/i }));
    expect(await screen.findByText(/Refreshed Steam metadata/i)).toBeInTheDocument();
    expect(screen.queryByText("Warning A")).not.toBeInTheDocument();

    // Warning A returns later -> re-shown
    errors = ["Warning A"];
    fireEvent.click(screen.getByRole("button", { name: /Refresh Steam/i }));
    expect(await screen.findByText("Warning A")).toBeInTheDocument();
  });

  it("hides the unused data folder notice for good, but not one about another folder", async () => {
    window.localStorage.clear();
    const withNotice = (notice: string) =>
      makeStatus({ paths: { ...makeStatus().paths, errors: ["Ignored config.json: bad", notice], unused_data_notice: notice } });
    vi.mocked(api.getStatus).mockImplementation(async () => withNotice("C:/old holds Codex data"));
    const first = render(<App />);
    expect(await screen.findByText("C:/old holds Codex data")).toBeInTheDocument();

    // It stays when another message appears, and closing it with X does not hide it for good.
    fireEvent.click(await screen.findByRole("button", { name: /Refresh Steam/i }));
    expect(await screen.findByText(/Refreshed Steam metadata/i)).toBeInTheDocument();
    expect(screen.getByText("C:/old holds Codex data")).toBeInTheDocument();
    for (const button of screen.getAllByRole("button", { name: "Dismiss notification" })) fireEvent.click(button);
    first.unmount();

    const second = render(<App />);
    expect(await screen.findByText("C:/old holds Codex data")).toBeInTheDocument();
    // Real errors do not get the button.
    fireEvent.click(screen.getByRole("button", { name: "Don't show again" }));
    expect(screen.queryByText("C:/old holds Codex data")).not.toBeInTheDocument();
    second.unmount();

    const third = render(<App />);
    expect(await screen.findByText("Ignored config.json: bad")).toBeInTheDocument();
    expect(screen.queryByText("C:/old holds Codex data")).not.toBeInTheDocument();
    third.unmount();

    vi.mocked(api.getStatus).mockImplementation(async () => withNotice("D:/other holds Codex data"));
    render(<App />);
    expect(await screen.findByText("D:/other holds Codex data")).toBeInTheDocument();
    window.localStorage.clear();
  });

  it("keeps an unread error toast when a later action succeeds (SC-508)", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.refreshSteam).mockRejectedValueOnce(new ApiError(502, "Steam is down"));
    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Refresh Steam/i }));
    expect(await screen.findByText("Steam is down")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Refresh Steam/i }));
    expect(await screen.findByText(/Refreshed Steam metadata/i)).toBeInTheDocument();
    expect(screen.getByText("Steam is down")).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole("button", { name: "Dismiss notification" })[0]);
    expect(screen.queryByText("Steam is down")).not.toBeInTheDocument();
    expect(screen.getByText(/Refreshed Steam metadata/i)).toBeInTheDocument();
  });

  it("reloads the patch list when the tab becomes visible again (SC-512)", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();
    const patchTab = screen.getByRole("tab", { name: /Patch Builder/i });
    expect(patchTab).toHaveTextContent("Patch Builder0");

    vi.mocked(api.listPatches).mockResolvedValue({
      patches: [
        {
          slug: "tech",
          name: "Tech",
          description: "",
          supported_version: "",
          tags: [],
          entry_count: 1,
          latest_sha: null,
          last_deployed_sha: null,
          deployed: true,
          needs_deploy: false,
          registry_id: "mod/codex_patch_tech.mod",
        },
      ],
    });
    fireEvent(document, new Event("visibilitychange"));
    await waitFor(() => expect(patchTab).toHaveTextContent("Patch Builder1"));
  });

  it("keeps the queued What-If mods when leaving Validate and coming back (SC-513)", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
    fireEvent.click(await screen.findByRole("button", { name: /What-If Sandbox/i }));
    fireEvent.click(await screen.findByRole("checkbox", { name: /Alpha Mod/i }));
    expect(screen.getByText(/Simulate Disabling Active Mods \(1\)/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Conflicts/i }));
    fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
    expect(await screen.findByText(/Simulate Disabling Active Mods \(1\)/i)).toBeInTheDocument();
  });

  it("reloads the playset list when a new playset cannot be activated", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.createPlayset).mockResolvedValue({ slug: "fresh", name: "Fresh" } as never);
    vi.mocked(api.activatePlayset).mockRejectedValue(new ApiError(500, "Activation broke"));
    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();
    const before = vi.mocked(api.listPlaysets).mock.calls.length;
    fireEvent.click(screen.getByTitle("New Playset"));
    fireEvent.change(await screen.findByPlaceholderText("Playset name..."), {
      target: { value: "Fresh" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create Playset" }));
    expect(await screen.findByText("Activation broke")).toBeInTheDocument();
    await waitFor(() =>
      expect(vi.mocked(api.listPlaysets).mock.calls.length).toBeGreaterThan(before),
    );
  });

  it("keeps the create dialog and its name when creating a playset fails (SC-609)", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    let reject!: (e: unknown) => void;
    vi.mocked(api.createPlayset).mockReturnValue(new Promise((_, r) => (reject = r)));
    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();
    fireEvent.click(screen.getByTitle("New Playset"));
    const name = await screen.findByPlaceholderText("Playset name...");
    fireEvent.change(name, { target: { value: "Fresh" } });
    const submit = screen.getByRole("button", { name: "Create Playset" });
    fireEvent.click(submit);
    await waitFor(() => expect(submit).toBeDisabled());
    fireEvent.submit(name.closest("form")!);
    expect(api.createPlayset).toHaveBeenCalledTimes(1);

    await act(async () => reject(new ApiError(500, "Disk full")));
    // In the dialog itself: a toast would sit behind its backdrop.
    const dialog = screen.getByRole("dialog");
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Disk full");
    expect(screen.getByPlaceholderText("Playset name...")).toHaveValue("Fresh");
    expect(submit).toBeEnabled();
  });

  it("renders indexing progress screen while indexing, then transitions to Load Order workspace once ready", async () => {
    vi.mocked(api.getStatus)
      .mockResolvedValueOnce(
        makeStatus({
          indexing: {
            state: "indexing",
            phase: "mods",
            completed_layers: 2,
            total_layers: 5,
            current_layer_name: "Alpha Mod",
            elapsed_ms: 1200,
            error: null,
          },
        }),
      )
      .mockResolvedValue(makeStatus());

    render(<App />);

    expect(
      await screen.findByText("Indexing active mod layers..."),
    ).toBeInTheDocument();
    expect(screen.getByText("Alpha Mod")).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByRole("tab", { name: /Load Order/i })).toBeInTheDocument();
    });
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();
  });

  it("renders TechWhiteboardView for ?view=tech-whiteboard once ready without calling getParadoxStatus", async () => {
    window.history.replaceState({}, "", "/?view=tech-whiteboard");
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());

    render(<App />);

    expect(await screen.findByText("Tech Whiteboard")).toBeInTheDocument();
    expect(await screen.findByText("Alpha Tech")).toBeInTheDocument();
    expect(api.getParadoxStatus).not.toHaveBeenCalled();
  });

  it("clears open drawers when switching tabs", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());

    render(<App />);

    const modButton = await screen.findByText("Alpha Mod");
    fireEvent.click(modButton);

    expect(
      await screen.findByRole("heading", { name: "Alpha Mod" }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Conflicts & Overrides/i }));

    await waitFor(() => {
      expect(
        screen.queryByRole("heading", { name: "Alpha Mod" }),
      ).not.toBeInTheDocument();
    });
    expect(await screen.findByText("Conflict Filters")).toBeInTheDocument();
  });

  it("renders a one-time automatic Workshop sync toast when last_workshop_sync reports changes", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(
      makeStatus({
        last_workshop_sync: {
          created: ["mod/ugc_555.mod"],
          updated: [],
          pruned: [],
          unchanged_count: 10,
          metadata_drift: [],
          skipped_non_mods: [],
          warnings: [],
          synced_at: "2026-12-18T12:00:00Z",
        },
      }),
    );

    render(<App />);

    const toast = await screen.findByRole("status");
    expect(toast).toHaveTextContent(/Automatic Workshop sync/i);
    expect(toast).toHaveTextContent(/\+1 new descriptor/i);

    // Dismiss toast and trigger a refresh via Sync Workshop or tab interaction:
    // verify the same synced_at does not re-trigger the startup toast.
    fireEvent.click(toast.querySelector("button") as HTMLButtonElement);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();

    // Triggering Sync Workshop updates the ref so refreshAll doesn't double-fire startup toast
    vi.mocked(api.syncWorkshop).mockResolvedValue({
      created: [],
      updated: [],
      pruned: ["mod/ugc_999.mod"],
      unchanged_count: 10,
      metadata_drift: [],
      skipped_non_mods: [],
      warnings: [],
      synced_at: "2026-12-18T12:05:00Z",
      reindexed: true,
      refreshed_steam_count: 10,
    });
    vi.mocked(api.getStatus).mockResolvedValue(
      makeStatus({
        last_workshop_sync: {
          created: [],
          updated: [],
          pruned: ["mod/ugc_999.mod"],
          unchanged_count: 10,
          metadata_drift: [],
          skipped_non_mods: [],
          warnings: [],
          synced_at: "2026-12-18T12:05:00Z",
        },
      }),
    );

    fireEvent.click(screen.getByRole("button", { name: /Sync Workshop/i }));
    const manualToast = await screen.findByRole("status");
    expect(manualToast).toHaveTextContent(/Synced Workshop:/i);
    expect(manualToast).not.toHaveTextContent(/Automatic Workshop sync/i);
  });

  it("does not repeat the automatic Workshop sync toast after a page reload", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(
      makeStatus({
        last_workshop_sync: {
          created: ["mod/ugc_555.mod"],
          updated: [],
          pruned: [],
          unchanged_count: 10,
          metadata_drift: [],
          skipped_non_mods: [],
          warnings: [],
          synced_at: "2026-12-18T12:00:00Z",
        },
      }),
    );

    const first = render(<App />);
    expect(await screen.findByRole("status")).toHaveTextContent(/Automatic Workshop sync/i);
    first.unmount();

    // Same server, same sync: a fresh App (as after a browser reload) stays quiet.
    const callsBefore = vi.mocked(api.getStatus).mock.calls.length;
    render(<App />);
    await waitFor(() => {
      expect(vi.mocked(api.getStatus).mock.calls.length).toBeGreaterThan(callsBefore);
    });
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();
    // Give the status effect time to run before checking that nothing was announced.
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByText(/Automatic Workshop sync/i)).not.toBeInTheDocument();
  });

  it("surfaces triage_warning in the toast when cloning a playset fails to copy its triage sidecar", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.createPlayset).mockResolvedValue({
      ...SAMPLE_PLAYSET,
      slug: "cloned-pack",
      name: "Cloned Pack",
      triage_warning: "Could not copy triage sidecar from 'default': permission denied",
    });
    vi.mocked(api.activatePlayset).mockResolvedValue({
      active_slug: "cloned-pack",
      name: "Cloned Pack",
    });

    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

    fireEvent.click(screen.getByTitle("Clone Active Playset"));
    const nameInput = await screen.findByPlaceholderText("Playset name...");
    fireEvent.change(nameInput, { target: { value: "Cloned Pack" } });
    fireEvent.click(screen.getByRole("button", { name: "Clone Playset" }));

    const toast = await screen.findByRole("status");
    expect(toast).toHaveTextContent('Created playset "Cloned Pack".');
    expect(toast).toHaveTextContent("Could not copy triage sidecar from 'default': permission denied");
  });

  it("ignores a slower Baseline Show Ignored response when toggled rapidly back off", async () => {
    const activeOnlyReport: BaselineReport = {
      summary: {
        errors: 0,
        warnings: 1,
        infos: 0,
        total_findings: 1,
        health_score: 98,
      },
      ignored_count: 1,
      counts_by_code: { minor_version_older: 1 },
      findings: [
        {
          finding_id: "f_active",
          code: "minor_version_older",
          severity: "warning",
          category: "versions",
          title: "Active version warning",
          detail: "Targets older minor version.",
          registry_ids: ["mod_1"],
          suggested_action: "",
          ignored: false,
        },
      ],
      error_log_mtime: null,
    };
    const withIgnoredReport: BaselineReport = {
      ...activeOnlyReport,
      findings: [
        ...activeOnlyReport.findings,
        {
          finding_id: "f_ignored",
          code: "workshop_delisted",
          severity: "info",
          category: "launcher",
          title: "Stale ignored delisted finding",
          detail: "Delisted item.",
          registry_ids: ["mod_1"],
          suggested_action: "",
          ignored: true,
        },
      ],
    };

    let resolveSlowBaselineOn: (val: BaselineReport) => void = () => {};
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.fetchValidateBaseline).mockImplementation((includeIgnored?: boolean) => {
      if (includeIgnored) {
        return new Promise<BaselineReport>((resolve) => {
          resolveSlowBaselineOn = resolve;
        });
      }
      return Promise.resolve(activeOnlyReport);
    });

    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
    expect(await screen.findByText("Active version warning")).toBeInTheDocument();

    const toggleBtn = screen.getByRole("button", { name: /Show Ignored \(1\)/i });
    // Toggle ON (slow request 1) then immediately OFF (fast request 2)
    fireEvent.click(toggleBtn);
    fireEvent.click(toggleBtn);

    await waitFor(() => {
      expect(toggleBtn).toHaveAttribute("aria-pressed", "false");
    });

    // Late resolution of request 1 must NOT overwrite the newer OFF state
    resolveSlowBaselineOn?.(withIgnoredReport);
    await new Promise((r) => setTimeout(r, 30));

    expect(screen.queryByText("Stale ignored delisted finding")).not.toBeInTheDocument();
  });

  it("shows apply warnings in the toast (SC-008)", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.applyPlayset).mockResolvedValue({
      applied: true,
      enabled_count: 1,
      playset_id: null,
      sqlite_updated: false,
      backups: [],
      skipped_unregistered_mods: [],
      warnings: ["Could not read the disabled DLC list."],
    });
    render(<App />);
    await screen.findByText("Alpha Mod");
    const button = screen.getAllByRole("button", { name: /Apply/i })[0];
    await waitFor(() => expect(button).not.toBeDisabled());
    fireEvent.click(button);
    expect(await screen.findByRole("status")).toHaveTextContent("Could not read the disabled DLC list.");
  });

  describe("asking about a launcher playset with the same name (SC-P01)", () => {
    const applied = {
      applied: true,
      enabled_count: 1,
      playset_id: "ps-1",
      sqlite_updated: true,
      backups: [],
      skipped_unregistered_mods: [],
    };
    const asking = {
      ...applied,
      applied: false,
      enabled_count: 0,
      launcher_matches: [
        { id: "ps-1", mod_count: 285, created_on: 1700000000000 },
        { id: "ps-2", mod_count: 1, created_on: "not a date" },
        { id: "ps-3", mod_count: 0, created_on: null },
      ],
    };

    async function applyAndAsk(
      matches = asking.launcher_matches,
      expectedTitle = "Use an existing launcher playset?",
    ) {
      vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
      vi.mocked(api.applyPlayset).mockReset();
      vi.mocked(api.applyPlayset)
        .mockResolvedValueOnce({ ...asking, launcher_matches: matches })
        .mockResolvedValueOnce(applied);
      render(<App />);
      await screen.findByText("Alpha Mod");
      const button = screen.getAllByRole("button", { name: /Apply/i })[0];
      await waitFor(() => expect(button).not.toBeDisabled());
      fireEvent.click(button);
      return screen.findByRole("dialog", { name: expectedTitle });
    }

    it("offers every match with plural copy, without a success message or an invalid date", async () => {
      const dialog = await applyAndAsk();
      expect(within(dialog).getByRole("heading", { name: "Use an existing launcher playset?" })).toBeInTheDocument();
      expect(dialog).toHaveTextContent(
        `The Paradox Launcher already has 3 playsets named "${SAMPLE_PLAYSET.name}". Codex does not know whether it created them.`,
      );
      expect(dialog).toHaveTextContent(
        "Leaves the existing ones alone. The launcher will list 4 playsets with this name.",
      );
      const date = new Date(1700000000000).toLocaleDateString(undefined, { dateStyle: "medium" });
      const labels = within(dialog)
        .getAllByRole("button", { name: /^Use existing/ })
        .map((b) => b.textContent);
      expect(labels[0]).toContain(`Use existing: 285 mods, created ${date}`);
      expect(labels[1]).toMatch(/^Use existing: 1 modReplaces/);
      expect(labels[2]).toMatch(/^Use existing: 0 modsReplaces/);
      expect(screen.queryByText(/enabled mod\(s\) to Paradox Launcher/)).not.toBeInTheDocument();
    });

    it("uses singular title, body, and button copy when matches.length === 1", async () => {
      const dialog = await applyAndAsk(
        [{ id: "ps-1", mod_count: 12, created_on: null }],
        "Use the existing launcher playset?",
      );
      expect(within(dialog).getByRole("heading", { name: "Use the existing launcher playset?" })).toBeInTheDocument();
      expect(dialog).toHaveTextContent(
        `The Paradox Launcher already has a playset named "${SAMPLE_PLAYSET.name}". Codex does not know whether it created it.`,
      );
      expect(dialog).toHaveTextContent(
        "Leaves the existing one alone. The launcher will list two playsets with this name.",
      );
    });

    it.each([
      [/^Use existing: 285 mods/, "ps-1"],
      [/^Create a separate playset/, "new"],
    ])("sends the choice %s", async (name, choice) => {
      const dialog = await applyAndAsk();
      fireEvent.click(within(dialog).getByRole("button", { name }));
      await waitFor(() =>
        expect(api.applyPlayset).toHaveBeenLastCalledWith(expect.any(String), choice),
      );
      expect(await screen.findByRole("status")).toHaveTextContent("Applied 1 enabled mod(s)");
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    it("stays on top of a drawer that was opened meanwhile", async () => {
      const dialog = await applyAndAsk();
      fireEvent.click(screen.getByText("Alpha Mod"));
      await waitFor(() => expect(screen.getAllByRole("dialog")).toHaveLength(2));
      fireEvent.keyDown(document, { key: "Escape" });
      expect(dialog).not.toBeInTheDocument();
      expect(screen.getAllByRole("dialog")).toHaveLength(1);
    });

    it("sends nothing on Cancel", async () => {
      const dialog = await applyAndAsk();
      fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      expect(api.applyPlayset).toHaveBeenCalledTimes(1);
    });
  });

  it("preserves separators and unrelated items when toggling a mod in Load Order", async () => {
    const betaMod: ModSummary = {
      ...SAMPLE_MOD,
      registry_id: "mod_2",
      name: "Beta Mod",
      remote_file_id: "67890",
    };
    const playsetWithSeparator: PlaysetDetail = {
      ...SAMPLE_PLAYSET,
      items: [
        {
          type: "separator",
          registry_id: null,
          enabled: true,
          note: "",
          id: "sep_core",
          title: "Core",
          collapsed: false,
          color: "cyan",
        },
        {
          type: "mod",
          registry_id: "mod_1",
          enabled: true,
          note: "keep note",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
        {
          type: "mod",
          registry_id: "mod_2",
          enabled: false,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
      ],
    };
    const updatedPlayset: PlaysetDetail = {
      ...playsetWithSeparator,
      items: playsetWithSeparator.items.map((item) =>
        item.registry_id === "mod_1" ? { ...item, enabled: false } : item,
      ),
    };

    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, betaMod] });
    vi.mocked(api.getPlayset)
      .mockResolvedValueOnce(playsetWithSeparator)
      .mockResolvedValue(updatedPlayset);
    vi.mocked(api.updatePlayset).mockResolvedValue(updatedPlayset);

    render(<App />);
    const alphaCheckbox = await screen.findByLabelText("Enable Alpha Mod");
    expect(alphaCheckbox).toBeChecked();

    fireEvent.click(alphaCheckbox);

    await waitFor(() => {
      expect(api.updatePlayset).toHaveBeenCalledWith("default", {
        items: updatedPlayset.items,
      });
    });
    expect(await screen.findByLabelText("Enable Alpha Mod")).not.toBeChecked();
    expect(screen.getByLabelText("Enable Beta Mod")).not.toBeChecked();
    expect(screen.getByText("Core")).toBeInTheDocument();
  });

  it("rolls back activePlayset immediately on failed PUT before follow-up refreshAll resolves", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.updatePlayset).mockRejectedValueOnce(new ApiError(500, "Disk full"));

    render(<App />);
    const checkbox = await screen.findByLabelText("Enable Alpha Mod");
    expect(checkbox).toBeChecked();

    let resolveRefetch: (val: StatusResponse) => void = () => {};
    vi.mocked(api.getStatus).mockImplementationOnce(
      () =>
        new Promise<StatusResponse>((resolve) => {
          resolveRefetch = resolve;
        }),
    );

    fireEvent.click(checkbox);

    const toast = await screen.findByRole("status");
    expect(toast).toHaveTextContent("Disk full");
    expect(screen.getByLabelText("Enable Alpha Mod")).toBeChecked();

    resolveRefetch(makeStatus());
  });

  it("does not roll back state or refetch when an earlier superseded PUT fails", async () => {
    const betaMod: ModSummary = {
      ...SAMPLE_MOD,
      registry_id: "mod_2",
      name: "Beta Mod",
      remote_file_id: "67890",
    };
    const twoModPlayset: PlaysetDetail = {
      ...SAMPLE_PLAYSET,
      items: [
        {
          type: "mod",
          registry_id: "mod_1",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
        {
          type: "mod",
          registry_id: "mod_2",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
      ],
    };
    const bothDisabledPlayset: PlaysetDetail = {
      ...twoModPlayset,
      items: twoModPlayset.items.map((item) => ({ ...item, enabled: false })),
    };

    let rejectFirstPut: (err: Error) => void = () => {};
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, betaMod] });
    vi.mocked(api.getPlayset)
      .mockResolvedValueOnce(twoModPlayset)
      .mockResolvedValue(bothDisabledPlayset);
    vi.mocked(api.updatePlayset)
      .mockImplementationOnce(
        () =>
          new Promise<PlaysetDetail>((_, reject) => {
            rejectFirstPut = reject;
          }),
      )
      .mockResolvedValueOnce(bothDisabledPlayset);

    render(<App />);
    const alphaCheckbox = await screen.findByLabelText("Enable Alpha Mod");
    const betaCheckbox = await screen.findByLabelText("Enable Beta Mod");
    expect(alphaCheckbox).toBeChecked();
    expect(betaCheckbox).toBeChecked();

    // Request 1 (slow, will fail) disables mod_1
    fireEvent.click(alphaCheckbox);
    // Request 2 (fast, succeeds) disables mod_2 on top of optimistic state
    fireEvent.click(betaCheckbox);

    await waitFor(() => {
      expect(api.updatePlayset).toHaveBeenCalledTimes(2);
    });
    await waitFor(() => {
      expect(vi.mocked(api.getPlayset).mock.calls.length).toBeGreaterThanOrEqual(2);
    });
    const getPlaysetCallsBeforeFailure = vi.mocked(api.getPlayset).mock.calls.length;

    rejectFirstPut(new ApiError(500, "Stale failure"));

    const toast = await screen.findByRole("status");
    expect(toast).toHaveTextContent("Stale failure");
    expect(screen.getByLabelText("Enable Alpha Mod")).not.toBeChecked();
    expect(screen.getByLabelText("Enable Beta Mod")).not.toBeChecked();
    expect(vi.mocked(api.getPlayset)).toHaveBeenCalledTimes(getPlaysetCallsBeforeFailure);
  });

  it("reports failure without success toast when follow-up refreshAll fails after PUT resolves", async () => {
    const whatIfReport: WhatIfReport = {
      summary: {
        baseline_mod_conflicts: 1,
        simulated_mod_conflicts: 0,
        delta_mod_conflicts: -1,
        new_conflicts_count: 0,
        resolved_conflicts_count: 1,
        winner_changed_count: 0,
        new_audit_errors: 0,
        resolved_audit_errors: 0,
      },
      new_conflicts: [],
      resolved_conflicts: [],
      winner_changed: [],
      audit_delta: {
        new_findings: [],
        resolved_findings: [],
      },
      simulated_enabled_order: ["mod_1"],
    };

    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.runWhatIfSimulation).mockResolvedValue(whatIfReport);
    vi.mocked(api.updatePlayset).mockResolvedValue(SAMPLE_PLAYSET);

    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
    fireEvent.click(await screen.findByRole("button", { name: /What-If Sandbox/i }));
    fireEvent.click(await screen.findByRole("button", { name: /Run Simulation/i }));
    const applyBtn = await screen.findByRole("button", { name: /Apply Simulation to Playset/i });

    vi.mocked(api.getStatus).mockRejectedValueOnce(
      new ApiError(503, "State refresh unavailable"),
    );

    fireEvent.click(applyBtn);

    const toast = await screen.findByRole("status");
    expect(toast).toHaveTextContent("State refresh unavailable");
    expect(toast).not.toHaveTextContent(/Applied simulated load order/i);
  });

  it("disables a mod from a Validate card preserving separators and supports Undo", async () => {
    const betaMod: ModSummary = {
      ...SAMPLE_MOD,
      registry_id: "mod_2",
      name: "Beta Mod",
      remote_file_id: "67890",
    };
    const initialPlayset: PlaysetDetail = {
      ...SAMPLE_PLAYSET,
      items: [
        {
          type: "separator",
          registry_id: null,
          enabled: true,
          note: "",
          id: "sep_core",
          title: "Core",
          collapsed: false,
          color: "cyan",
        },
        {
          type: "mod",
          registry_id: "mod_1",
          enabled: true,
          note: "keep alpha note",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
        {
          type: "mod",
          registry_id: "mod_2",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
      ],
    };
    const disabledPlayset: PlaysetDetail = {
      ...initialPlayset,
      items: initialPlayset.items.map((item) =>
        item.registry_id === "mod_1" ? { ...item, enabled: false } : item,
      ),
    };
    const baselineWithFinding: BaselineReport = {
      summary: {
        errors: 0,
        warnings: 1,
        infos: 0,
        total_findings: 1,
        health_score: 95,
      },
      counts_by_code: { major_version_older: 1 },
      findings: [
        {
          finding_id: "f_ver_1",
          code: "major_version_older",
          severity: "warning",
          category: "compatibility",
          title: "Alpha Mod outdated",
          detail: "Targets older major version.",
          registry_ids: ["mod_1"],
          suggested_action: "",
          ignored: false,
        },
      ],
      error_log_mtime: null,
    };

    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, betaMod] });
    vi.mocked(api.getPlayset)
      .mockResolvedValueOnce(initialPlayset)
      .mockResolvedValueOnce(disabledPlayset)
      .mockResolvedValue(initialPlayset);
    vi.mocked(api.updatePlayset)
      .mockResolvedValueOnce(disabledPlayset)
      .mockResolvedValueOnce(initialPlayset);
    vi.mocked(api.fetchValidateBaseline).mockResolvedValue(baselineWithFinding);

    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
    const disableBtn = await screen.findByRole("button", { name: /^Disable$/i });
    fireEvent.click(disableBtn);

    await waitFor(() => {
      expect(api.updatePlayset).toHaveBeenCalledWith("default", {
        items: disabledPlayset.items,
      });
    });

    const toast = await screen.findByRole("status");
    expect(toast).toHaveTextContent('Disabled "Alpha Mod" in "Default Playset".');
    const undoBtn = screen.getByRole("button", { name: "Undo" });
    fireEvent.click(undoBtn);

    await waitFor(() => {
      expect(api.updatePlayset).toHaveBeenLastCalledWith("default", {
        items: initialPlayset.items,
      });
    });
  });

  it("Undo after a later toggle preserves the later edit and re-enables only the disabled mod", async () => {
    const betaMod: ModSummary = {
      ...SAMPLE_MOD,
      registry_id: "mod_2",
      name: "Beta Mod",
      remote_file_id: "67890",
    };
    const initialPlayset: PlaysetDetail = {
      ...SAMPLE_PLAYSET,
      items: [
        {
          type: "mod",
          registry_id: "mod_1",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
        {
          type: "mod",
          registry_id: "mod_2",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
      ],
    };
    const alphaDisabled: PlaysetDetail = {
      ...initialPlayset,
      items: initialPlayset.items.map((item) =>
        item.registry_id === "mod_1" ? { ...item, enabled: false } : item,
      ),
    };
    const bothDisabled: PlaysetDetail = {
      ...initialPlayset,
      items: initialPlayset.items.map((item) => ({ ...item, enabled: false })),
    };
    const alphaRestoredBetaStillDisabled: PlaysetDetail = {
      ...initialPlayset,
      items: initialPlayset.items.map((item) =>
        item.registry_id === "mod_2" ? { ...item, enabled: false } : item,
      ),
    };
    const baselineWithFinding: BaselineReport = {
      summary: {
        errors: 0,
        warnings: 1,
        infos: 0,
        total_findings: 1,
        health_score: 95,
      },
      counts_by_code: { major_version_older: 1 },
      findings: [
        {
          finding_id: "f_ver_1",
          code: "major_version_older",
          severity: "warning",
          category: "compatibility",
          title: "Alpha Mod outdated",
          detail: "Targets older major version.",
          registry_ids: ["mod_1"],
          suggested_action: "",
          ignored: false,
        },
      ],
      error_log_mtime: null,
    };

    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, betaMod] });
    vi.mocked(api.getPlayset)
      .mockResolvedValueOnce(initialPlayset)
      .mockResolvedValueOnce(alphaDisabled)
      .mockResolvedValueOnce(bothDisabled)
      .mockResolvedValue(alphaRestoredBetaStillDisabled);
    vi.mocked(api.updatePlayset)
      .mockResolvedValueOnce(alphaDisabled)
      .mockResolvedValueOnce(bothDisabled)
      .mockResolvedValueOnce(alphaRestoredBetaStillDisabled);
    vi.mocked(api.fetchValidateBaseline).mockResolvedValue(baselineWithFinding);

    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
    fireEvent.click(await screen.findByRole("button", { name: /^Disable$/i }));
    expect(await screen.findByRole("button", { name: "Undo" })).toBeInTheDocument();

    // Switch to Load Order and toggle Beta Mod off (toast remains visible)
    fireEvent.click(screen.getByRole("tab", { name: /Load Order/i }));
    const betaCheckbox = await screen.findByLabelText("Enable Beta Mod");
    fireEvent.click(betaCheckbox);

    await waitFor(() => {
      expect(api.updatePlayset).toHaveBeenNthCalledWith(2, "default", {
        items: bothDisabled.items,
      });
    });

    // Click Undo from the earlier Disable toast: mod_1 re-enabled, mod_2 stays disabled
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));

    await waitFor(() => {
      expect(api.updatePlayset).toHaveBeenNthCalledWith(3, "default", {
        items: alphaRestoredBetaStillDisabled.items,
      });
    });
  });

  it("Undo no-ops after switching to a different active playset slug", async () => {
    const secondPlayset: PlaysetDetail = {
      ...SAMPLE_PLAYSET,
      slug: "alt-pack",
      name: "Alt Pack",
    };
    const disabledDefault: PlaysetDetail = {
      ...SAMPLE_PLAYSET,
      items: SAMPLE_PLAYSET.items.map((item) => ({ ...item, enabled: false })),
    };
    const baselineWithFinding: BaselineReport = {
      summary: {
        errors: 0,
        warnings: 1,
        infos: 0,
        total_findings: 1,
        health_score: 95,
      },
      counts_by_code: { major_version_older: 1 },
      findings: [
        {
          finding_id: "f_ver_1",
          code: "major_version_older",
          severity: "warning",
          category: "compatibility",
          title: "Alpha Mod outdated",
          detail: "Targets older major version.",
          registry_ids: ["mod_1"],
          suggested_action: "",
          ignored: false,
        },
      ],
      error_log_mtime: null,
    };

    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.listPlaysets)
      .mockResolvedValueOnce({
        active_slug: "default",
        playsets: [
          {
            slug: "default",
            name: "Default Playset",
            source: "manual",
            updated_at: "2026-12-15T00:00:00Z",
            mod_count: 1,
            enabled_count: 1,
          },
          {
            slug: "alt-pack",
            name: "Alt Pack",
            source: "manual",
            updated_at: "2026-12-15T00:00:00Z",
            mod_count: 1,
            enabled_count: 1,
          },
        ],
      })
      .mockResolvedValueOnce({
        active_slug: "default",
        playsets: [
          {
            slug: "default",
            name: "Default Playset",
            source: "manual",
            updated_at: "2026-12-15T00:00:00Z",
            mod_count: 1,
            enabled_count: 0,
          },
          {
            slug: "alt-pack",
            name: "Alt Pack",
            source: "manual",
            updated_at: "2026-12-15T00:00:00Z",
            mod_count: 1,
            enabled_count: 1,
          },
        ],
      })
      .mockResolvedValue({
        active_slug: "alt-pack",
        playsets: [
          {
            slug: "default",
            name: "Default Playset",
            source: "manual",
            updated_at: "2026-12-15T00:00:00Z",
            mod_count: 1,
            enabled_count: 0,
          },
          {
            slug: "alt-pack",
            name: "Alt Pack",
            source: "manual",
            updated_at: "2026-12-15T00:00:00Z",
            mod_count: 1,
            enabled_count: 1,
          },
        ],
      });
    vi.mocked(api.getPlayset).mockImplementation(async (slug) =>
      slug === "alt-pack" ? secondPlayset : disabledDefault,
    );
    vi.mocked(api.getPlayset).mockResolvedValueOnce(SAMPLE_PLAYSET);
    vi.mocked(api.activatePlayset).mockResolvedValue({
      active_slug: "alt-pack",
      name: "Alt Pack",
    });
    vi.mocked(api.updatePlayset).mockResolvedValue(disabledDefault);
    vi.mocked(api.fetchValidateBaseline).mockResolvedValue(baselineWithFinding);

    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
    fireEvent.click(await screen.findByRole("button", { name: /^Disable$/i }));
    expect(await screen.findByRole("button", { name: "Undo" })).toBeInTheDocument();
    expect(api.updatePlayset).toHaveBeenCalledTimes(1);

    // Switch active playset to alt-pack
    const playsetSelect = screen.getByLabelText("Active Playset");
    fireEvent.change(playsetSelect, { target: { value: "alt-pack" } });
    await waitFor(() => {
      expect(api.activatePlayset).toHaveBeenCalledWith("alt-pack");
    });
    await waitFor(() => {
      expect(screen.getByText("Alt Pack", { selector: "span" })).toBeInTheDocument();
    });

    // Click Undo -> must NOT call updatePlayset
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    const toast = await screen.findByRole("status");
    expect(toast).toHaveTextContent(/Cannot undo: active playset has changed/i);
    expect(api.updatePlayset).toHaveBeenCalledTimes(1);
  });

  it("shows inline error without Undo toast when baselineRes fails during follow-up refreshAll", async () => {
    const baselineWithFinding: BaselineReport = {
      summary: {
        errors: 0,
        warnings: 1,
        infos: 0,
        total_findings: 1,
        health_score: 95,
      },
      counts_by_code: { major_version_older: 1 },
      findings: [
        {
          finding_id: "f_ver_1",
          code: "major_version_older",
          severity: "warning",
          category: "compatibility",
          title: "Alpha Mod outdated",
          detail: "Targets older major version.",
          registry_ids: ["mod_1"],
          suggested_action: "",
          ignored: false,
        },
      ],
      error_log_mtime: null,
    };

    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.updatePlayset).mockResolvedValue({
      ...SAMPLE_PLAYSET,
      items: SAMPLE_PLAYSET.items.map((item) => ({ ...item, enabled: false })),
    });
    vi.mocked(api.fetchValidateBaseline)
      .mockResolvedValueOnce(baselineWithFinding)
      .mockRejectedValueOnce(new ApiError(500, "Baseline service down"));

    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
    fireEvent.click(await screen.findByRole("button", { name: /^Disable$/i }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Failed to refresh baseline health.");
    expect(screen.queryByRole("button", { name: "Undo" })).not.toBeInTheDocument();
  });

  it("suppresses the stale Undo toast when active playset switches mid-disable", async () => {
    const altPlayset: PlaysetDetail = {
      ...SAMPLE_PLAYSET,
      slug: "alt-pack",
      name: "Alt Pack",
    };
    const baselineWithFinding: BaselineReport = {
      summary: {
        errors: 0,
        warnings: 1,
        infos: 0,
        total_findings: 1,
        health_score: 95,
      },
      counts_by_code: { major_version_older: 1 },
      findings: [
        {
          finding_id: "f_ver_1",
          code: "major_version_older",
          severity: "warning",
          category: "compatibility",
          title: "Alpha Mod outdated",
          detail: "Targets older major version.",
          registry_ids: ["mod_1"],
          suggested_action: "",
          ignored: false,
        },
      ],
      error_log_mtime: null,
    };

    let resolveDisablePut: (val: PlaysetDetail) => void = () => {};
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.listPlaysets)
      .mockResolvedValueOnce({
        active_slug: "default",
        playsets: [
          {
            slug: "default",
            name: "Default Playset",
            source: "manual",
            updated_at: "2026-12-15T00:00:00Z",
            mod_count: 1,
            enabled_count: 1,
          },
          {
            slug: "alt-pack",
            name: "Alt Pack",
            source: "manual",
            updated_at: "2026-12-15T00:00:00Z",
            mod_count: 1,
            enabled_count: 1,
          },
        ],
      })
      .mockResolvedValue({
        active_slug: "alt-pack",
        playsets: [
          {
            slug: "default",
            name: "Default Playset",
            source: "manual",
            updated_at: "2026-12-15T00:00:00Z",
            mod_count: 1,
            enabled_count: 0,
          },
          {
            slug: "alt-pack",
            name: "Alt Pack",
            source: "manual",
            updated_at: "2026-12-15T00:00:00Z",
            mod_count: 1,
            enabled_count: 1,
          },
        ],
      });
    vi.mocked(api.getPlayset).mockImplementation(async (slug) =>
      slug === "alt-pack" ? altPlayset : SAMPLE_PLAYSET,
    );
    vi.mocked(api.activatePlayset).mockResolvedValue({
      active_slug: "alt-pack",
      name: "Alt Pack",
    });
    vi.mocked(api.updatePlayset).mockImplementationOnce(
      () =>
        new Promise<PlaysetDetail>((resolve) => {
          resolveDisablePut = resolve;
        }),
    );
    vi.mocked(api.fetchValidateBaseline).mockResolvedValue(baselineWithFinding);

    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
    fireEvent.click(await screen.findByRole("button", { name: /^Disable$/i }));

    // Switch playset while disable PUT is still pending
    fireEvent.change(screen.getByLabelText("Active Playset"), {
      target: { value: "alt-pack" },
    });
    await waitFor(() => {
      expect(screen.getByText("Alt Pack", { selector: "span" })).toBeInTheDocument();
    });

    resolveDisablePut({
      ...SAMPLE_PLAYSET,
      items: SAMPLE_PLAYSET.items.map((item) => ({ ...item, enabled: false })),
    });
    await new Promise((r) => setTimeout(r, 30));

    expect(screen.queryByRole("button", { name: "Undo" })).not.toBeInTheDocument();
    expect(screen.queryByText(/Disabled "Alpha Mod"/i)).not.toBeInTheDocument();
  });

  it("ignores a synchronous double-click Disable on Validate and sends only one PUT", async () => {
    const baselineWithFinding: BaselineReport = {
      summary: {
        errors: 0,
        warnings: 1,
        infos: 0,
        total_findings: 1,
        health_score: 95,
      },
      counts_by_code: { major_version_older: 1 },
      findings: [
        {
          finding_id: "f_ver_1",
          code: "major_version_older",
          severity: "warning",
          category: "compatibility",
          title: "Alpha Mod outdated",
          detail: "Targets older major version.",
          registry_ids: ["mod_1"],
          suggested_action: "",
          ignored: false,
        },
      ],
      error_log_mtime: null,
    };
    const disabledPlayset: PlaysetDetail = {
      ...SAMPLE_PLAYSET,
      items: SAMPLE_PLAYSET.items.map((item) => ({ ...item, enabled: false })),
    };

    let resolvePut: (val: PlaysetDetail) => void = () => {};
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.fetchValidateBaseline).mockResolvedValue(baselineWithFinding);
    vi.mocked(api.updatePlayset).mockImplementationOnce(
      () =>
        new Promise<PlaysetDetail>((resolve) => {
          resolvePut = resolve;
        }),
    );

    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
    const disableBtn = await screen.findByRole("button", { name: /^Disable$/i });

    // Fire twice synchronously before React flushes disabled state
    fireEvent.click(disableBtn);
    fireEvent.click(disableBtn);

    expect(api.updatePlayset).toHaveBeenCalledTimes(1);
    resolvePut(disabledPlayset);
    await waitFor(() => expect(api.updatePlayset).toHaveBeenCalledTimes(1));
  });
});

describe("Return-to-Origin tab navigation & auto-return", () => {
  const BETA_MOD: ModSummary = {
    ...SAMPLE_MOD,
    registry_id: "mod_2",
    name: "Beta Mod",
    remote_file_id: "67890",
  };
  const TWO_MOD_PLAYSET: PlaysetDetail = {
    ...SAMPLE_PLAYSET,
    items: [
      {
        type: "mod",
        registry_id: "mod_1",
        enabled: true,
        note: "",
        id: null,
        title: null,
        collapsed: false,
        color: null,
      },
      {
        type: "mod",
        registry_id: "mod_2",
        enabled: true,
        note: "",
        id: null,
        title: null,
        collapsed: false,
        color: null,
      },
    ],
  };
  const SAMPLE_PATCH: PatchSummary = {
    slug: "compat-patch",
    name: "Compat Patch",
    description: "",
    supported_version: "3.14.*",
    tags: [],
    entry_count: 0,
    latest_sha: null,
    last_deployed_sha: null,
    deployed: false,
    needs_deploy: false,
    registry_id: "mod/codex_patch_compat-patch.mod",
  };
  const SAMPLE_CONFLICT: ConflictRecordDto = {
    conflict_id: "c_nav_1",
    tier: "object",
    scope: "mod_conflict",
    rule: "LIOS",
    category: "common/technology",
    key: "tech_nav_1",
    resolution_reason: "ASCII filename sorting (LIOS)",
    identical: false,
    winner_layer: 2,
    losing_layers: [1],
    accepted: false,
    patched_by: [],
    resolution_fingerprint: "fp_nav_1",
    timeline: [
      {
        layer_index: 1,
        mod_name: "Alpha Mod",
        registry_id: "mod_1",
        relpath: "common/technology/01_alpha.txt",
        start_line: 1,
        end_line: 10,
        status: "overridden",
        normalized_hash: "ha",
      },
      {
        layer_index: 2,
        mod_name: "Beta Mod",
        registry_id: "mod_2",
        relpath: "common/technology/99_beta.txt",
        start_line: 1,
        end_line: 10,
        status: "winner",
        normalized_hash: "hb",
      },
    ],
  };
  const SAMPLE_CONFLICT_2: ConflictRecordDto = {
    ...SAMPLE_CONFLICT,
    conflict_id: "c_nav_2",
    key: "tech_nav_2",
    resolution_fingerprint: "fp_nav_2",
  };
  const SCRIPT_IMPACT_REPORT: ScriptImpactReportDto = {
    scanned: true,
    playset_slug: "default",
    generated_at: "2026-12-22T00:00:00Z",
    elapsed_ms: 12,
    affected_mod_count: 1,
    scanned_file_count: 5,
    truncated: false,
    total_findings: 1,
    ignored_count: 0,
    summary: { missing_reference: 1 },
    override_groups: [],
    findings: [
      {
        finding_id: "si_nav_1",
        kind: "missing_reference",
        severity: "error",
        tier: "script",
        rule: "REF",
        affected_layer: 1,
        affected_mod: "Alpha Mod",
        affected_registry_id: "mod_1",
        winning_layer: 2,
        winning_mod: "Beta Mod",
        winning_registry_id: "mod_2",
        category: "common/technology",
        symbol: "tech_nav_1",
        conflict_id: "c_nav_1",
        source_relpath: "common/technology/01_alpha.txt",
        title: "Script impact missing tech",
        detail: "Missing technology reference.",
        call_site_count: 1,
        sample_call_sites: [],
        ignored: false,
      },
    ],
  };

  beforeEach(() => {
    vi.clearAllMocks();
    window.history.replaceState({}, "", "/");
    seedAdvancedMode();
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.getParadoxStatus).mockResolvedValue({
      stellaris_running: false,
      launcher_running: false,
      blocked_apply: false,
    });
    vi.mocked(api.getSystemVersion).mockResolvedValue({
      version: "0.9.0",
      install_mode: "git",
      repo_url: "https://github.com/example/codex-stellaris",
      commit_sha: "abc1234",
      branch: "main",
      tag: "v0.9.0",
      commits_since_tag: 0,
      dirty: false,
      built_at: null,
      git_error: null,
      last_update_check: null,
    });
    vi.mocked(api.listPlaysets).mockResolvedValue({
      active_slug: "default",
      playsets: [
        {
          slug: "default",
          name: "Default Playset",
          source: "manual",
          updated_at: "2026-12-15T00:00:00Z",
          mod_count: 2,
          enabled_count: 2,
        },
      ],
    });
    vi.mocked(api.getPlayset).mockResolvedValue(TWO_MOD_PLAYSET);
    vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, BETA_MOD] });
    vi.mocked(api.getModDetail).mockResolvedValue(SAMPLE_MOD);
    vi.mocked(api.listPatches).mockResolvedValue({ patches: [SAMPLE_PATCH] });
    vi.mocked(api.fetchValidateBaseline).mockResolvedValue(SAMPLE_BASELINE);
    vi.mocked(api.getErrorLogReport).mockResolvedValue({
      log_available: false,
      playset_slug: "main",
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
    vi.mocked(api.fetchScriptImpact).mockResolvedValue(SCRIPT_IMPACT_REPORT);
    vi.mocked(api.getCatalogCategories).mockResolvedValue({ categories: [] });
    vi.mocked(api.getCatalogEntries).mockResolvedValue({
      total: 0,
      limit: 50,
      offset: 0,
      items: [],
    });
    vi.mocked(api.listConflicts).mockResolvedValue({
      total: 1,
      limit: 50,
      offset: 0,
      accepted_count: 0,
      unaccepted_count: 1,
      category_counts: [],
      items: [SAMPLE_CONFLICT],
    });
    vi.mocked(api.getConflictDiff).mockResolvedValue({
      conflict_id: SAMPLE_CONFLICT.conflict_id,
      left_layer: 1,
      right_layer: 2,
      left_text: "tech_nav_1 = { cost = 100 }",
      right_text: "tech_nav_1 = { cost = 200 }",
      timeline: SAMPLE_CONFLICT.timeline,
      accepted: false,
      resolution_fingerprint: SAMPLE_CONFLICT.resolution_fingerprint,
    });
  });

  async function jumpFromScriptImpactToConflicts() {
    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
    fireEvent.click(await screen.findByRole("button", { name: /Script Impact/i }));
    expect(await screen.findByText("Script impact missing tech")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /View Conflicts/i }));
    expect(await screen.findByText("tech_nav_1")).toBeInTheDocument();
  }

  it("remembers Validate + Script Impact across View Conflicts, keeps Back button outside hidden sm:block wrapper, preserves on active tab click, and clears on other tab click or Back", async () => {
    await jumpFromScriptImpactToConflicts();

    const backBtn = screen.getByRole("button", { name: /Back to Validate/i });
    expect(backBtn).toBeInTheDocument();
    // Back button must NOT live inside the responsive `hidden sm:block` stats wrapper
    expect(backBtn.closest(".hidden")).toBeNull();
    const indexedLabel = screen.getByText(/Indexed/i);
    expect(indexedLabel.closest(".hidden")).not.toBeNull();
    expect(backBtn.parentElement).toBe(indexedLabel.closest(".hidden")?.parentElement);

    // Clicking the already-active tab preserves Back to Validate
    fireEvent.click(screen.getByRole("tab", { name: /Conflicts & Overrides/i }));
    expect(screen.getByRole("button", { name: /Back to Validate/i })).toBeInTheDocument();

    // Clicking Back restores Validate on Script Impact and clears the Back button
    fireEvent.click(backBtn);
    expect(await screen.findByText("Script impact missing tech")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Back to Validate/i })).not.toBeInTheDocument();

    // Jumping again, then clicking a DIFFERENT top-level tab clears Back to Validate
    fireEvent.click(screen.getByRole("button", { name: /View Conflicts/i }));
    expect(await screen.findByRole("button", { name: /Back to Validate/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /Catalog/i }));
    expect(screen.queryByRole("button", { name: /Back to Validate/i })).not.toBeInTheDocument();
  });

  it("stays on Conflicts & Overrides and keeps Back to Validate when unpatched conflicts remain after an action", async () => {
    let accepted = false;
    vi.mocked(api.listConflicts).mockImplementation(async () => ({
      total: accepted ? 1 : 2,
      limit: 50,
      offset: 0,
      accepted_count: accepted ? 1 : 0,
      unaccepted_count: accepted ? 1 : 2,
      category_counts: [],
      items: accepted ? [SAMPLE_CONFLICT_2] : [SAMPLE_CONFLICT, SAMPLE_CONFLICT_2],
    }));
    vi.mocked(api.acceptConflicts).mockImplementation(async () => {
      accepted = true;
      return {
        playset_slug: "default",
        accepted_added: 1,
        total_accepted: 1,
        added_fingerprints: ["fp_nav_1"],
      };
    });

    await jumpFromScriptImpactToConflicts();
    const callsBefore = vi.mocked(api.listConflicts).mock.calls.length;

    fireEvent.click(screen.getAllByRole("button", { name: /Inspect \/ Patch/i })[0]);
    fireEvent.click(await screen.findByRole("button", { name: /Accept Resolution/i }));

    await waitFor(() => expect(api.acceptConflicts).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(vi.mocked(api.listConflicts).mock.calls.length).toBeGreaterThan(callsBefore),
    );
    expect(await screen.findByText("tech_nav_2")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Back to Validate/i })).toBeInTheDocument();
    expect(screen.queryByText("Script impact missing tech")).not.toBeInTheDocument();
  });

  it("auto-returns to Validate (Script Impact) after drawer Accept Resolution clears filtered conflicts", async () => {
    let accepted = false;
    vi.mocked(api.listConflicts).mockImplementation(async () => ({
      total: accepted ? 0 : 1,
      limit: 50,
      offset: 0,
      accepted_count: accepted ? 1 : 0,
      unaccepted_count: accepted ? 0 : 1,
      category_counts: [],
      items: accepted ? [] : [SAMPLE_CONFLICT],
    }));
    vi.mocked(api.acceptConflicts).mockImplementation(async () => {
      accepted = true;
      return {
        playset_slug: "default",
        accepted_added: 1,
        total_accepted: 1,
        added_fingerprints: ["fp_nav_1"],
      };
    });

    await jumpFromScriptImpactToConflicts();
    fireEvent.click(screen.getByRole("button", { name: /Inspect \/ Patch/i }));
    fireEvent.click(await screen.findByRole("button", { name: /Accept Resolution/i }));

    expect(await screen.findByText("Script impact missing tech")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Back to Validate/i })).not.toBeInTheDocument();
  });

  it("auto-returns to Validate after quick-resolve Take Right patches the last remaining conflict", async () => {
    let patched = false;
    const patchedBadge = {
      slug: "compat-patch",
      name: "Compat Patch",
      entry_id: "entry_1",
      deployed: false,
    };
    vi.mocked(api.listConflicts).mockImplementation(async () => ({
      total: 1,
      limit: 50,
      offset: 0,
      accepted_count: 0,
      unaccepted_count: 1,
      category_counts: [],
      items: [patched ? { ...SAMPLE_CONFLICT, patched_by: [patchedBadge] } : SAMPLE_CONFLICT],
    }));
    vi.mocked(api.resolveConflictToPatch).mockImplementation(async () => {
      patched = true;
      return {
        entry: {
          entry_id: "entry_1",
          tier: "object",
          category: "common/technology",
          key: "tech_nav_1",
          rule: "LIOS",
          conflict_id: "c_nav_1",
          source_mod: "Beta Mod",
          source_relpath: "common/technology/99_beta.txt",
          target_filename: "~zz_codex_compat-patch.txt",
          content_kind: "text",
          local_vars: {},
          content: "tech_nav_1 = { cost = 200 }",
          blob_path: null,
          updated_at: "2026-12-22T00:00:00Z",
        },
        patch: {
          meta: {
            slug: "compat-patch",
            name: "Compat Patch",
            description: "",
            supported_version: "3.14.*",
            tags: [],
            created_at: "2026-12-22T00:00:00Z",
            updated_at: "2026-12-22T00:00:00Z",
          },
          entries: [],
          files: ["common/technology/~zz_codex_compat-patch.txt"],
          corrupt_entries: [],
          latest_sha: "abc123",
          last_deployed_sha: null,
          deployed: false,
          needs_deploy: true,
          registry_id: "mod/codex_patch_compat-patch.mod",
        },
      };
    });

    await jumpFromScriptImpactToConflicts();
    fireEvent.click(screen.getByRole("button", { name: /Inspect \/ Patch/i }));
    const takeRightBtn = await screen.findByRole("button", { name: /Take Right/i });
    await waitFor(() => expect(takeRightBtn).not.toBeDisabled());
    fireEvent.click(takeRightBtn);

    await waitFor(() => expect(api.resolveConflictToPatch).toHaveBeenCalledTimes(1));
    expect(await screen.findByText("Script impact missing tech")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Back to Validate/i })).not.toBeInTheDocument();
    expect(await screen.findByRole("status")).toHaveTextContent(/Resolved "tech_nav_1"/i);
  });

  it("auto-returns to Validate after disabling a mod from ConflictDiffDrawer clears filtered conflicts", async () => {
    let disabled = false;
    const disabledPlayset: PlaysetDetail = {
      ...TWO_MOD_PLAYSET,
      items: TWO_MOD_PLAYSET.items.map((item) =>
        item.registry_id === "mod_1" ? { ...item, enabled: false } : item,
      ),
    };
    vi.mocked(api.getPlayset).mockImplementation(async () =>
      disabled ? disabledPlayset : TWO_MOD_PLAYSET,
    );
    vi.mocked(api.updatePlayset).mockImplementation(async () => {
      disabled = true;
      return disabledPlayset;
    });
    vi.mocked(api.listConflicts).mockImplementation(async () => ({
      total: disabled ? 0 : 1,
      limit: 50,
      offset: 0,
      accepted_count: 0,
      unaccepted_count: disabled ? 0 : 1,
      category_counts: [],
      items: disabled ? [] : [SAMPLE_CONFLICT],
    }));

    await jumpFromScriptImpactToConflicts();
    fireEvent.click(screen.getByRole("button", { name: /Inspect \/ Patch/i }));
    const disableBtns = await screen.findAllByRole("button", { name: /^Disable$/i });
    fireEvent.click(disableBtns[0]);

    expect(await screen.findByText("Script impact missing tech")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Back to Validate/i })).not.toBeInTheDocument();
    expect(await screen.findByRole("status")).toHaveTextContent(/Disabled "Alpha Mod"/i);
  });

  it("does not auto-return when creating an inline patch (patchCreatedOnly) even if all rows on the page are patched", async () => {
    vi.mocked(api.listConflicts).mockResolvedValue({
      total: 1,
      limit: 50,
      offset: 0,
      accepted_count: 0,
      unaccepted_count: 1,
      category_counts: [],
      items: [
        {
          ...SAMPLE_CONFLICT,
          patched_by: [
            {
              slug: "compat-patch",
              name: "Compat Patch",
              entry_id: "entry_1",
              deployed: false,
            },
          ],
        },
      ],
    });
    vi.mocked(api.createPatch).mockResolvedValue({
      meta: {
        slug: "fresh-patch",
        name: "Fresh Patch",
        description: "",
        supported_version: "3.14.*",
        tags: [],
        created_at: "2026-12-22T00:00:00Z",
        updated_at: "2026-12-22T00:00:00Z",
      },
      entries: [],
      files: [],
      corrupt_entries: [],
      latest_sha: "def456",
      last_deployed_sha: null,
      deployed: false,
      needs_deploy: false,
      registry_id: "mod/codex_patch_fresh-patch.mod",
    });

    await jumpFromScriptImpactToConflicts();
    fireEvent.click(screen.getByRole("button", { name: /Inspect \/ Patch/i }));

    fireEvent.change(await screen.findByRole("combobox", { name: "Target Patch" }), {
      target: { value: "__new__" },
    });
    fireEvent.change(screen.getByPlaceholderText("New patch name..."), {
      target: { value: "Fresh Patch" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Create$/i }));

    expect(await screen.findByRole("status")).toHaveTextContent('Created patch "Fresh Patch".');
    expect(screen.getByRole("button", { name: /Back to Validate/i })).toBeInTheDocument();
    expect(screen.queryByText("Script impact missing tech")).not.toBeInTheDocument();
  });

  it("fetches Steam load-order suggestions on startup, Refresh Steam, Sync Workshop, background Reindex, and toast Remove link — but not on reorder", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.listMods).mockResolvedValue({
      mods: [SAMPLE_MOD, { ...SAMPLE_MOD, registry_id: "mod_2", name: "Beta Mod" }],
    });
    vi.mocked(api.getPlayset).mockResolvedValue({
      ...SAMPLE_PLAYSET,
      items: [
        ...SAMPLE_PLAYSET.items,
        {
          type: "mod",
          registry_id: "mod_2",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
      ],
    });
    vi.mocked(api.syncWorkshop).mockResolvedValue({
      created: [],
      updated: [],
      pruned: [],
      unchanged_count: 2,
      metadata_drift: [],
      skipped_non_mods: [],
      warnings: [],
      synced_at: null,
      reindexed: false,
      refreshed_steam_count: 0,
    });
    vi.mocked(api.updatePlayset).mockResolvedValue({
      ...SAMPLE_PLAYSET,
      items: [
        {
          type: "mod",
          registry_id: "mod_2",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
        ...SAMPLE_PLAYSET.items,
      ],
      link_moves: [
        {
          registry_id: "mod_1",
          mod_name: "Alpha Mod",
          anchor_registry_id: "mod_2",
          anchor_mod_name: "Beta Mod",
          from_pos: 0,
          to_pos: 1,
        },
      ],
    });
    vi.mocked(api.getModRecords).mockResolvedValue({
      records: {
        mod_1: {
          registry_id: "mod_1",
          notes: "",
          load_after: [
            {
              target: "mod_2",
              target_name: "Beta Mod",
              source: "user",
              quote: "",
              mod_updated: null,
              target_updated: null,
              mod_updated_changed: false,
              target_updated_changed: false,
              check_again: false,
              in_cycle: false,
            },
          ],
          load_before: [],
          check_again_count: 0,
          in_cycle: false,
        },
      },
      warnings: [],
    });
    vi.mocked(api.deleteModLink).mockResolvedValue({
      records: {},
      warnings: [],
      removed: true,
    });

    render(<App />);
    await screen.findByText("Alpha Mod");
    await waitFor(() => {
      expect(api.getModSuggestions).toHaveBeenCalledTimes(1);
    });

    // Reorder (drag / Move Down) should NOT call getModSuggestions; it triggers link_moves toast
    const moveDownBtns = screen.getAllByTitle("Move Down");
    fireEvent.click(moveDownBtns[0]);
    const removeLinkBtn = await screen.findByRole("button", { name: "Remove link" });
    expect(api.getModSuggestions).toHaveBeenCalledTimes(1);

    // Toast Remove link calls handleModRecordsChanged -> fetches suggestions
    fireEvent.click(removeLinkBtn);
    await waitFor(() => {
      expect(api.deleteModLink).toHaveBeenCalledWith("mod_1", "mod_2");
      expect(api.getModSuggestions).toHaveBeenCalledTimes(2);
    });

    // Refresh Steam -> fetches suggestions
    fireEvent.click(screen.getByRole("button", { name: /Refresh Steam/i }));
    await waitFor(() => {
      expect(api.refreshSteam).toHaveBeenCalledTimes(1);
      expect(api.getModSuggestions).toHaveBeenCalledTimes(3);
    });

    // Sync Workshop -> fetches suggestions
    fireEvent.click(screen.getByRole("button", { name: /Sync Workshop/i }));
    await waitFor(() => {
      expect(api.syncWorkshop).toHaveBeenCalledTimes(1);
      expect(api.getModSuggestions).toHaveBeenCalledTimes(4);
    });

    // Background Reindex transitioning indexing -> ready -> fetches suggestions
    vi.mocked(api.reindex).mockResolvedValueOnce(
      makeStatus({
        indexing: {
          state: "indexing",
          phase: "mods",
          completed_layers: 0,
          total_layers: 2,
          current_layer_name: "Alpha Mod",
          elapsed_ms: 10,
          error: null,
        },
      }),
    );
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    fireEvent.click(screen.getByRole("button", { name: /Re-?index/i }));
    await waitFor(() => {
      expect(api.reindex).toHaveBeenCalledTimes(1);
      expect(api.getModSuggestions).toHaveBeenCalledTimes(5);
    });
  });

  it("uses latest-wins guard for getModSuggestions and preserves previous suggestions on error", async () => {
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});
    try {
      vi.mocked(api.getStatus).mockResolvedValue(makeStatus());

      let resolveFirst!: (val: {
        mods: Record<string, {
          registry_id: string;
          suggestions: never[];
          conflicts: never[];
          advice: never[];
          suggestion_count: number;
        }>;
        total_suggestions: number;
        warnings: string[];
      }) => void;
      const firstPromise = new Promise<{
        mods: Record<string, {
          registry_id: string;
          suggestions: never[];
          conflicts: never[];
          advice: never[];
          suggestion_count: number;
        }>;
        total_suggestions: number;
        warnings: string[];
      }>((resolve) => {
        resolveFirst = resolve;
      });

      vi.mocked(api.getModSuggestions)
        .mockReturnValueOnce(firstPromise)
        .mockResolvedValueOnce({
          mods: {
            mod_1: {
              registry_id: "mod_1",
              suggestions: [],
              conflicts: [],
              advice: [],
              suggestion_count: 2,
            },
          },
          total_suggestions: 2,
          warnings: [],
        })
        .mockRejectedValueOnce(new ApiError(503, "Suggestions unavailable"));

      render(<App />);
      await screen.findByText("Alpha Mod");
      expect(api.getModSuggestions).toHaveBeenCalledTimes(1);

      // Trigger a second (newer) fetch that resolves with "2 tips"
      fireEvent.click(screen.getByRole("button", { name: /Refresh Steam/i }));
      expect(await screen.findByRole("button", { name: "2 tips" })).toBeInTheDocument();

      // Now resolve the older first request with "1 tip" — must be ignored
      resolveFirst({
        mods: {
          mod_1: {
            registry_id: "mod_1",
            suggestions: [],
            conflicts: [],
            advice: [],
            suggestion_count: 1,
          },
        },
        total_suggestions: 1,
        warnings: [],
      });
      await waitFor(() => {
        expect(screen.getByRole("button", { name: "2 tips" })).toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "1 tip" })).not.toBeInTheDocument();
      });

      // Third fetch fails — preserves "2 tips", logs warn, shows no error toast
      fireEvent.click(screen.getByRole("button", { name: /Refresh Steam/i }));
      await waitFor(() => {
        expect(api.getModSuggestions).toHaveBeenCalledTimes(3);
        expect(warnSpy).toHaveBeenCalled();
      });
      expect(screen.getByRole("button", { name: "2 tips" })).toBeInTheDocument();
      expect(screen.queryByText(/Suggestions unavailable/i)).not.toBeInTheDocument();
    } finally {
      warnSpy.mockRestore();
    }
  });
});

describe("Simple/Advanced UI mode", () => {
  const SIMPLE_PATCH: PatchSummary = {
    slug: "test-patch",
    name: "Test Patch",
    registry_id: "mod/test-patch.mod",
    description: "Test patch description",
    supported_version: "3.14.*",
    tags: [],
    entry_count: 1,
    latest_sha: "abc1234",
    last_deployed_sha: "abc1234",
    deployed: true,
    needs_deploy: false,
  };

  const SIMPLE_PATCH_DETAIL = {
    meta: {
      slug: "test-patch",
      name: "Test Patch",
      description: "Test patch description",
      created_at: "2026-12-23T00:00:00Z",
      updated_at: "2026-12-23T00:00:00Z",
      supported_version: "3.14.*",
      tags: [],
    },
    entries: [
      {
        entry_id: "entry_1",
        tier: "object" as const,
        category: "common/technology",
        key: "tech_alpha",
        rule: "LIOS",
        conflict_id: null,
        source_mod: "Alpha Mod",
        source_relpath: "common/technology/00_alpha.txt",
        target_filename: "zz_codex_tech.txt",
        content_kind: "text" as const,
        local_vars: {},
        content: "tech_alpha = { cost = 100 }",
        blob_path: null,
        updated_at: "2026-12-23T00:00:00Z",
      },
    ],
    files: ["common/technology/zz_codex_tech.txt"],
    latest_sha: "abc1234",
    last_deployed_sha: "abc1234",
    deployed: true,
    needs_deploy: false,
    registry_id: "mod/test-patch.mod",
  };

  const CONFLICT_MOD: ModSummary = {
    ...SAMPLE_MOD,
    registry_id: "mod_1",
    name: "Alpha Mod",
    win_count: 3,
    loss_count: 1,
    replace_path: ["common/technology"],
  };

  const SECOND_MOD: ModSummary = {
    ...SAMPLE_MOD,
    registry_id: "mod_2",
    name: "Beta Mod",
    win_count: 1,
    loss_count: 2,
    replace_path: [],
  };

  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    window.history.replaceState({}, "", "/");
    vi.mocked(api.getStatus).mockResolvedValue(
      makeStatus({ mod_conflicts: 3, vanilla_overrides: 2, active_mods: 2, total_mods: 2 }),
    );
    vi.mocked(api.getParadoxStatus).mockResolvedValue({
      stellaris_running: false,
      launcher_running: false,
      blocked_apply: false,
    });
    vi.mocked(api.getSystemVersion).mockResolvedValue({
      version: "0.9.0",
      install_mode: "git",
      repo_url: "https://github.com/example/codex-stellaris",
      commit_sha: "abc1234",
      branch: "main",
      tag: "v0.9.0",
      commits_since_tag: 0,
      dirty: false,
      built_at: null,
      git_error: null,
      last_update_check: null,
    });
    vi.mocked(api.listPlaysets).mockResolvedValue({
      active_slug: "default",
      playsets: [
        {
          slug: "default",
          name: "Default Playset",
          source: "manual",
          updated_at: "2026-12-15T00:00:00Z",
          mod_count: 2,
          enabled_count: 2,
        },
      ],
    });
    vi.mocked(api.getPlayset).mockResolvedValue({
      ...SAMPLE_PLAYSET,
      items: [
        ...SAMPLE_PLAYSET.items,
        {
          type: "mod",
          registry_id: "mod_2",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
      ],
    });
    vi.mocked(api.listMods).mockResolvedValue({ mods: [CONFLICT_MOD, SECOND_MOD] });
    vi.mocked(api.getModDetail).mockResolvedValue(CONFLICT_MOD);
    vi.mocked(api.listPatches).mockResolvedValue({ patches: [] });
    vi.mocked(api.listExternalPatches).mockResolvedValue({ tracked: [], eligible_mods: [] });
    vi.mocked(api.getPatch).mockResolvedValue(SIMPLE_PATCH_DETAIL);
    vi.mocked(api.fetchValidateBaseline).mockResolvedValue(SAMPLE_BASELINE);
    vi.mocked(api.getErrorLogReport).mockResolvedValue({
      log_available: false,
      playset_slug: "main",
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
    vi.mocked(api.refreshSteam).mockResolvedValue({
      refreshed_count: 1,
      warnings: [],
    });
    vi.mocked(api.listCampaignSaves).mockResolvedValue({
      campaigns: [],
      warnings: [],
    });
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
  });

  afterEach(() => {
    window.localStorage.clear();
    window.history.replaceState({}, "", "/");
    vi.restoreAllMocks();
  });

  it("hides tabs, mode toggle, and mode subtitle while listPatches is pending, then reveals them on resolve", async () => {
    let resolvePatches!: (val: { patches: PatchSummary[] }) => void;
    vi.mocked(api.listPatches).mockReturnValueOnce(
      new Promise((resolve) => {
        resolvePatches = resolve;
      }),
    );

    render(<App />);

    // ReadinessGate resolves immediately; MainApp waits on listPatches
    await waitFor(() => {
      expect(api.listPatches).toHaveBeenCalledTimes(1);
    });
    expect(screen.queryByRole("tablist", { name: "Workspace sections" })).not.toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Interface mode" })).not.toBeInTheDocument();
    expect(screen.queryByText("Load Order Manager")).not.toBeInTheDocument();
    expect(screen.queryByText("VFS Load Order & Conflict Analyzer")).not.toBeInTheDocument();

    resolvePatches({ patches: [] });

    expect(await screen.findByRole("tablist", { name: "Workspace sections" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Interface mode" })).toBeInTheDocument();
    expect(screen.getByText("Load Order Manager")).toBeInTheDocument();
  });

  it("resolves empty localStorage + [] patches to simple and persists simple", async () => {
    vi.mocked(api.listPatches).mockResolvedValueOnce({ patches: [] });

    render(<App />);

    expect(await screen.findByText("Load Order Manager")).toBeInTheDocument();
    expect(window.localStorage.getItem("codex.uiMode")).toBe("simple");
    expect(screen.getByRole("button", { name: "Simple" })).toHaveAttribute("aria-pressed", "true");
  });

  it("resolves empty localStorage + non-empty patches to advanced and persists advanced", async () => {
    vi.mocked(api.listPatches).mockResolvedValueOnce({ patches: [SIMPLE_PATCH] });

    render(<App />);

    expect(await screen.findByText("VFS Load Order & Conflict Analyzer")).toBeInTheDocument();
    expect(window.localStorage.getItem("codex.uiMode")).toBe("advanced");
    expect(screen.getByRole("button", { name: "Advanced" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("does not persist simple when listPatches fails initially, then resolves and persists after retry", async () => {
    vi.mocked(api.listPatches)
      .mockRejectedValueOnce(new ApiError(500, "Patches failed to load"))
      .mockResolvedValueOnce({ patches: [] });

    render(<App />);

    expect(await screen.findByText("Patches failed to load")).toBeInTheDocument();
    expect(screen.getByText("VFS Load Order & Conflict Analyzer")).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Interface mode" })).toBeInTheDocument();
    expect(window.localStorage.getItem("codex.uiMode")).toBeNull();

    // Trigger refreshAll via Refresh Steam button
    fireEvent.click(screen.getByRole("button", { name: /Refresh Steam/i }));

    expect(await screen.findByText("Load Order Manager")).toBeInTheDocument();
    expect(window.localStorage.getItem("codex.uiMode")).toBe("simple");
  });

  it("keeps all 5 tabs and mode toggle usable on persistent listPatches rejection without persisting uiMode", async () => {
    vi.mocked(api.listPatches).mockRejectedValue(new ApiError(500, "Persistent patch error"));

    render(<App />);

    expect(await screen.findByText("Persistent patch error")).toBeInTheDocument();
    expect(screen.getAllByRole("tab")).toHaveLength(5);
    expect(screen.getByRole("group", { name: "Interface mode" })).toBeInTheDocument();
    expect(window.localStorage.getItem("codex.uiMode")).toBeNull();
  });

  it("survives Storage.prototype.setItem throwing during startup and mode toggling", async () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("QuotaExceededError");
    });
    vi.mocked(api.listPatches).mockResolvedValueOnce({ patches: [] });

    render(<App />);

    expect(await screen.findByText("Load Order Manager")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Advanced" }));
    expect(await screen.findByText("VFS Load Order & Conflict Analyzer")).toBeInTheDocument();
    expect(screen.getAllByRole("tab")).toHaveLength(5);
  });

  it("never overrides stored uiMode when patches.length changes later", async () => {
    window.localStorage.setItem("codex.uiMode", "simple");
    vi.mocked(api.listPatches)
      .mockResolvedValueOnce({ patches: [] })
      .mockResolvedValueOnce({ patches: [SIMPLE_PATCH] });

    render(<App />);

    expect(await screen.findByText("Load Order Manager")).toBeInTheDocument();
    expect(window.localStorage.getItem("codex.uiMode")).toBe("simple");

    fireEvent.click(screen.getByRole("button", { name: /Refresh Steam/i }));
    await waitFor(() => {
      expect(api.listPatches).toHaveBeenCalledTimes(2);
    });
    expect(screen.getByText("Load Order Manager")).toBeInTheDocument();
    expect(window.localStorage.getItem("codex.uiMode")).toBe("simple");
  });

  it("hides Advanced tabs, conflict pills, Has Conflicts filter, badges, and View Mod Conflicts menu item in Simple Mode", async () => {
    window.localStorage.setItem("codex.uiMode", "advanced");
    vi.mocked(api.listPatches).mockResolvedValue({ patches: [SIMPLE_PATCH] });

    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

    // Activate Has Conflicts filter in Advanced Mode first
    const hasConflictsBtn = screen.getByRole("button", { name: "Has Conflicts" });
    fireEvent.click(hasConflictsBtn);
    expect(screen.getByRole("button", { name: "Re-index" })).toBeInTheDocument();
    expect(screen.getByText("Mod Conflicts")).toBeInTheDocument();
    expect(screen.getByText("Vanilla Overrides")).toBeInTheDocument();

    // Switch to Simple Mode
    fireEvent.click(screen.getByRole("button", { name: "Simple" }));

    expect(screen.getAllByRole("tab")).toHaveLength(1);
    expect(screen.getByRole("tab", { name: /Load Order/i })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: /Conflicts/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: /Patch Builder/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: /Validate/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: /Catalog/i })).not.toBeInTheDocument();
    expect(screen.queryByText("Mod Conflicts")).not.toBeInTheDocument();
    expect(screen.queryByText("Vanilla Overrides")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Has Conflicts" })).not.toBeInTheDocument();
    expect(screen.queryByText("+3")).not.toBeInTheDocument();
    expect(screen.queryByText("-1")).not.toBeInTheDocument();
    expect(screen.queryByText(/replace_path/i)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Refresh mods" })).toBeInTheDocument();

    // Both mods are visible again because Has Conflicts filter reset to All
    expect(screen.getByText("Alpha Mod")).toBeInTheDocument();
    expect(screen.getByText("Beta Mod")).toBeInTheDocument();

    // Right-click mod row -> View Mod Conflicts menu item is completely absent
    fireEvent.contextMenu(screen.getByText("Alpha Mod"));
    expect(await screen.findByRole("menu")).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: /View Mod Conflicts/i })).not.toBeInTheDocument();
  });

  it("prompts before discarding dirty PatchBuilderView entry editor on tab switch, Simple switch, jumpToTab, and returnToOriginTab", async () => {
    window.localStorage.setItem("codex.uiMode", "advanced");
    vi.mocked(api.listPatches).mockResolvedValue({ patches: [SIMPLE_PATCH] });
    const confirmSpy = vi.spyOn(window, "confirm");

    // Set up a direct link violation so we can open ModInspectorDrawer via "Manage links"
    vi.mocked(api.getModRecords).mockResolvedValue({
      records: {
        mod_1: {
          registry_id: "mod_1",
          notes: "",
          load_after: [
            {
              target: "mod_2",
              target_name: "Beta Mod",
              source: "user",
              quote: "",
              mod_updated: null,
              target_updated: null,
              mod_updated_changed: false,
              target_updated_changed: false,
              check_again: false,
              in_cycle: false,
            },
            {
              target: "mod_3",
              target_name: "Gamma Mod",
              source: "user",
              quote: "",
              mod_updated: null,
              target_updated: null,
              mod_updated_changed: false,
              target_updated_changed: false,
              check_again: false,
              in_cycle: false,
            },
          ],
          load_before: [],
          check_again_count: 0,
          in_cycle: false,
        },
      },
      warnings: [],
    });
    vi.mocked(api.updatePlayset).mockResolvedValue({
      ...SAMPLE_PLAYSET,
      items: [
        ...SAMPLE_PLAYSET.items,
        {
          type: "mod",
          registry_id: "mod_2",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
      ],
      link_moves: [
        {
          registry_id: "mod_1",
          mod_name: "Alpha Mod",
          anchor_registry_id: "mod_2",
          anchor_mod_name: "Beta Mod",
          from_pos: 1,
          to_pos: 2,
        },
      ],
    });

    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

    // Move Down triggers link_moves toast -> keep toast alive while we dirty Patch Builder
    fireEvent.click(screen.getAllByTitle("Move Down")[0]);
    const manageLinksBtn = await screen.findByRole("button", { name: "Manage links" });

    // Open Patch Builder and dirty the entry editor
    fireEvent.click(screen.getByRole("tab", { name: /Patch Builder/i }));
    const editor = await screen.findByDisplayValue("tech_alpha = { cost = 100 }");
    fireEvent.change(editor, { target: { value: "tech_alpha = { cost = 999 }" } });

    // 1. Normal tab change: cancel keeps edits, tab stays on Patch Builder
    confirmSpy.mockReturnValueOnce(false);
    fireEvent.click(screen.getByRole("tab", { name: /Catalog/i }));
    expect(confirmSpy).toHaveBeenCalledWith(
      "You have unsaved changes to this entry. Discard them?",
    );
    expect(screen.getByDisplayValue("tech_alpha = { cost = 999 }")).toBeInTheDocument();

    // 2. Advanced -> Simple: cancel keeps edits and stays Advanced
    confirmSpy.mockReturnValueOnce(false);
    fireEvent.click(screen.getByRole("button", { name: "Simple" }));
    expect(confirmSpy).toHaveBeenCalledWith(
      "You have unsaved changes to this entry. Discard them?",
    );
    expect(screen.getByDisplayValue("tech_alpha = { cost = 999 }")).toBeInTheDocument();

    // 3. jumpToTab via Manage links -> View Mod Conflicts: cancel preserves edits AND keeps drawer open
    fireEvent.click(manageLinksBtn);
    const viewConflictsBtn = await screen.findByRole("button", { name: /View Mod Conflicts/i });
    confirmSpy.mockReturnValueOnce(false);
    fireEvent.click(viewConflictsBtn);
    expect(confirmSpy).toHaveBeenCalledWith(
      "You have unsaved changes to this entry. Discard them?",
    );
    expect(screen.getByDisplayValue("tech_alpha = { cost = 999 }")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /View Mod Conflicts/i })).toBeInTheDocument();

    // 4. Confirm switch to Load Order, trigger a fresh Manage links toast, then confirm jumpToTab from Patch Builder -> Back to Patch Builder
    confirmSpy.mockReturnValueOnce(true);
    fireEvent.click(screen.getByRole("tab", { name: /Load Order/i }));
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();
    fireEvent.click(screen.getAllByTitle("Move Down")[0]);
    const manageLinksBtn2 = await screen.findByRole("button", { name: "Manage links" });
    fireEvent.click(screen.getByRole("tab", { name: /Patch Builder/i }));
    expect(await screen.findByDisplayValue("tech_alpha = { cost = 100 }")).toBeInTheDocument();
    fireEvent.click(manageLinksBtn2);
    const viewConflictsBtn2 = await screen.findByRole("button", { name: /View Mod Conflicts/i });
    fireEvent.click(viewConflictsBtn2);
    expect(await screen.findByRole("button", { name: /Back to Patch Builder/i })).toBeInTheDocument();

    // Return to Patch Builder via returnToOriginTab
    fireEvent.click(screen.getByRole("button", { name: /Back to Patch Builder/i }));
    const editorAgain = await screen.findByDisplayValue("tech_alpha = { cost = 100 }");
    fireEvent.change(editorAgain, { target: { value: "tech_alpha = { cost = 500 }" } });

    confirmSpy.mockReturnValueOnce(true);
    fireEvent.click(screen.getByRole("tab", { name: /Load Order/i }));
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();
  });

  it("prompts before discarding dirty Add Custom Entry and New Patch forms", async () => {
    window.localStorage.setItem("codex.uiMode", "advanced");
    vi.mocked(api.listPatches).mockResolvedValue({ patches: [SIMPLE_PATCH] });
    const confirmSpy = vi.spyOn(window, "confirm");

    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Patch Builder/i }));
    expect(await screen.findByDisplayValue("tech_alpha = { cost = 100 }")).toBeInTheDocument();

    // Dirty Add Custom Entry via customRule
    fireEvent.click(screen.getByRole("button", { name: /Add Custom Entry/i }));
    fireEvent.change(screen.getByLabelText("Load rule"), { target: { value: "FIOS" } });
    confirmSpy.mockReturnValueOnce(false);
    fireEvent.click(screen.getByRole("tab", { name: /Load Order/i }));
    expect(confirmSpy).toHaveBeenCalledWith(
      "You have unsaved changes to this entry. Discard them?",
    );

    // Dirty Add Custom Entry via customTargetFilename
    fireEvent.change(screen.getByLabelText("Load rule"), { target: { value: "" } });
    fireEvent.change(
      screen.getByPlaceholderText(/Target filename override/i),
      { target: { value: "zz_custom.txt" } },
    );
    confirmSpy.mockReturnValueOnce(false);
    fireEvent.click(screen.getByRole("tab", { name: /Load Order/i }));
    expect(confirmSpy).toHaveBeenCalledTimes(2);

    // Reset Add Custom Entry, then dirty New Patch via newPatchSlug
    fireEvent.change(
      screen.getByPlaceholderText(/Target filename override/i),
      { target: { value: "" } },
    );
    fireEvent.click(screen.getByRole("button", { name: /New Patch/i }));
    fireEvent.change(
      screen.getByPlaceholderText(/Slug \(optional/i),
      { target: { value: "my-slug" } },
    );
    confirmSpy.mockReturnValueOnce(false);
    fireEvent.click(screen.getByRole("tab", { name: /Load Order/i }));
    expect(confirmSpy).toHaveBeenCalledTimes(3);

    // Confirm discard completes the tab switch
    confirmSpy.mockReturnValueOnce(true);
    fireEvent.click(screen.getByRole("tab", { name: /Load Order/i }));
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();
  });

  it("shows Resume button and opens CampaignResumeModal in both Simple and Advanced modes", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    window.localStorage.setItem("codex.uiMode", "simple");

    render(<App />);
    expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

    // Simple mode
    const simpleResumeBtn = screen.getByRole("button", { name: "Resume" });
    fireEvent.click(simpleResumeBtn);
    expect(await screen.findByRole("dialog", { name: "Resume Campaign" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "Resume Campaign" })).not.toBeInTheDocument();
    });

    // Switch to Advanced mode
    fireEvent.click(screen.getByRole("button", { name: "Advanced" }));
    const advResumeBtn = await screen.findByRole("button", { name: "Resume" });
    fireEvent.click(advResumeBtn);
    expect(await screen.findByRole("dialog", { name: "Resume Campaign" })).toBeInTheDocument();
  });

  it("counts both undeployed and needs_deploy patches in the Patch Builder pending badge", async () => {
    vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
    vi.mocked(api.listPatches).mockResolvedValue({
      patches: [
        {
          slug: "undeployed-p",
          name: "Undeployed Patch",
          description: "",
          supported_version: "4.6.*",
          tags: [],
          entry_count: 1,
          latest_sha: "aaa",
          last_deployed_sha: null,
          deployed: false,
          needs_deploy: false,
          registry_id: "mod/codex_patch_undeployed-p.mod",
        },
        {
          slug: "dirty-p",
          name: "Dirty Patch",
          description: "",
          supported_version: "4.6.*",
          tags: [],
          entry_count: 1,
          latest_sha: "bbb",
          last_deployed_sha: "aaa",
          deployed: true,
          needs_deploy: true,
          registry_id: "mod/codex_patch_dirty-p.mod",
        },
        {
          slug: "clean-p",
          name: "Clean Patch",
          description: "",
          supported_version: "4.6.*",
          tags: [],
          entry_count: 1,
          latest_sha: "ccc",
          last_deployed_sha: "ccc",
          deployed: true,
          needs_deploy: false,
          registry_id: "mod/codex_patch_clean-p.mod",
        },
      ],
    });
    window.localStorage.setItem("codex.uiMode", "advanced");

    render(<App />);
    const patchTab = await screen.findByRole("tab", { name: /Patch Builder/i });
    await waitFor(() => {
      expect(patchTab).toHaveTextContent("2 pending");
    });
    expect(
      screen.getByTitle("2 patch(es) not deployed or with unpublished changes"),
    ).toBeInTheDocument();
  });

  describe("auto-disable patches when tracked source mods are missing", () => {
    beforeEach(() => {
      window.localStorage.setItem("codex.uiMode", "advanced");
    });

    const PATCH_REG = "mod/codex_patch_my-patch.mod";
    const PATCH_MOD: ModSummary = {
      ...SAMPLE_MOD,
      registry_id: PATCH_REG,
      name: "My Patch",
      remote_file_id: null,
    };

    const BETA_MOD: ModSummary = {
      ...SAMPLE_MOD,
      registry_id: "mod_2",
      name: "Beta Mod",
      remote_file_id: "67890",
    };

    function makeBaselineWithMod1Finding(): BaselineReport {
      return {
        summary: {
          errors: 0,
          warnings: 1,
          infos: 0,
          total_findings: 1,
          health_score: 95,
        },
        counts_by_code: { major_version_older: 1 },
        findings: [
          {
            finding_id: "f_ver_1",
            code: "major_version_older",
            severity: "warning",
            category: "compatibility",
            title: "Alpha Mod outdated",
            detail: "Targets older major version.",
            registry_ids: ["mod_1"],
            suggested_action: "",
            ignored: false,
          },
        ],
        error_log_mtime: null,
      };
    }

    function makePlayset(items: PlaysetDetail["items"]): PlaysetDetail {
      return { ...SAMPLE_PLAYSET, items };
    }

    function modItem(registry_id: string, enabled: boolean): PlaysetDetail["items"][number] {
      return {
        type: "mod",
        registry_id,
        enabled,
        note: "",
        id: null,
        title: null,
        collapsed: false,
        color: null,
      };
    }

    it("1. simple auto-disable on inline Disable shows a single amber warn toast with Undo", async () => {
      const adp: AutoDisabledPatchDto = {
        slug: "my-patch",
        name: "My Patch",
        registry_id: PATCH_REG,
        missing_source_ids: ["mod_1"],
        missing_source_names: ["Alpha Mod"],
        active_source_ids: [],
        active_source_names: [],
      };
      const initial = makePlayset([modItem("mod_1", true), modItem(PATCH_REG, true)]);
      const afterDisable = makePlayset([modItem("mod_1", false), modItem(PATCH_REG, false)]);

      vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
      vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, PATCH_MOD] });
      vi.mocked(api.getPlayset)
        .mockResolvedValueOnce(initial)
        .mockResolvedValue(afterDisable);
      vi.mocked(api.updatePlayset).mockResolvedValueOnce({
        ...afterDisable,
        auto_disabled_patches: [adp],
      });
      vi.mocked(api.fetchValidateBaseline).mockResolvedValue(makeBaselineWithMod1Finding());

      render(<App />);
      expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

      fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
      fireEvent.click(await screen.findByRole("button", { name: /^Disable$/i }));

      const toast = await screen.findByRole("status");
      expect(toast.className).toContain("amber");
      expect(toast).toHaveTextContent(
        'Disabled "Alpha Mod" in "Default Playset". Disabled patch "My Patch" (missing source mod: Alpha Mod).',
      );
      expect(screen.getByRole("button", { name: "Undo" })).toBeInTheDocument();
    });

    it("2. combo-patch auto-disable includes active dependency warning", async () => {
      const adp: AutoDisabledPatchDto = {
        slug: "combo-patch",
        name: "Combo Patch",
        registry_id: "mod/codex_patch_combo-patch.mod",
        missing_source_ids: ["mod_1"],
        missing_source_names: ["Alpha Mod"],
        active_source_ids: ["mod_2"],
        active_source_names: ["Beta Mod"],
      };
      const initial = makePlayset([
        modItem("mod_1", true),
        modItem("mod_2", true),
        modItem(adp.registry_id, true),
      ]);
      const afterDisable = makePlayset([
        modItem("mod_1", false),
        modItem("mod_2", true),
        modItem(adp.registry_id, false),
      ]);

      vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
      vi.mocked(api.listMods).mockResolvedValue({
        mods: [SAMPLE_MOD, BETA_MOD, { ...PATCH_MOD, registry_id: adp.registry_id, name: adp.name }],
      });
      vi.mocked(api.getPlayset)
        .mockResolvedValueOnce(initial)
        .mockResolvedValue(afterDisable);
      vi.mocked(api.updatePlayset).mockResolvedValueOnce({
        ...afterDisable,
        auto_disabled_patches: [adp],
      });
      vi.mocked(api.fetchValidateBaseline).mockResolvedValue(makeBaselineWithMod1Finding());

      render(<App />);
      expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

      fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
      fireEvent.click(await screen.findByRole("button", { name: /^Disable$/i }));

      const toast = await screen.findByRole("status");
      expect(toast.className).toContain("amber");
      expect(toast).toHaveTextContent(
        'Disabled patch "Combo Patch" (missing: Alpha Mod). Warning: it still has active dependencies (Beta Mod).',
      );
    });

    it("3. truncates 3 auto-disabled patches to first 2 + 'and 1 more' and notes active dependencies", async () => {
      const adps: AutoDisabledPatchDto[] = [
        {
          slug: "p1",
          name: "Patch One",
          registry_id: "mod/codex_patch_p1.mod",
          missing_source_ids: ["mod_1"],
          missing_source_names: ["Alpha Mod"],
          active_source_ids: [],
          active_source_names: [],
        },
        {
          slug: "p2",
          name: "Patch Two",
          registry_id: "mod/codex_patch_p2.mod",
          missing_source_ids: ["mod_1"],
          missing_source_names: ["Alpha Mod"],
          active_source_ids: ["mod_2"],
          active_source_names: ["Beta Mod"],
        },
        {
          slug: "p3",
          name: "Patch Three",
          registry_id: "mod/codex_patch_p3.mod",
          missing_source_ids: ["mod_1"],
          missing_source_names: ["Alpha Mod"],
          active_source_ids: [],
          active_source_names: [],
        },
      ];
      const initial = makePlayset([
        modItem("mod_1", true),
        modItem("mod_2", true),
        modItem(adps[0].registry_id, true),
        modItem(adps[1].registry_id, true),
        modItem(adps[2].registry_id, true),
      ]);
      const afterDisable = makePlayset([
        modItem("mod_1", false),
        modItem("mod_2", true),
        modItem(adps[0].registry_id, false),
        modItem(adps[1].registry_id, false),
        modItem(adps[2].registry_id, false),
      ]);

      vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
      vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, BETA_MOD] });
      vi.mocked(api.getPlayset)
        .mockResolvedValueOnce(initial)
        .mockResolvedValue(afterDisable);
      vi.mocked(api.updatePlayset).mockResolvedValueOnce({
        ...afterDisable,
        auto_disabled_patches: adps,
      });
      vi.mocked(api.fetchValidateBaseline).mockResolvedValue(makeBaselineWithMod1Finding());

      render(<App />);
      expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

      fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
      fireEvent.click(await screen.findByRole("button", { name: /^Disable$/i }));

      const toast = await screen.findByRole("status");
      expect(toast.className).toContain("amber");
      expect(toast).toHaveTextContent(
        'Disabled 3 patches ("Patch One", "Patch Two", and 1 more) due to missing source mods. Warning: some still have active dependencies.',
      );
    });

    it("4. inline Disable toast Undo re-enables both mod and auto-disabled patch with explicitly_enabled_patch_ids", async () => {
      const adp: AutoDisabledPatchDto = {
        slug: "my-patch",
        name: "My Patch",
        registry_id: PATCH_REG,
        missing_source_ids: ["mod_1"],
        missing_source_names: ["Alpha Mod"],
        active_source_ids: [],
        active_source_names: [],
      };
      const initial = makePlayset([modItem("mod_1", true), modItem(PATCH_REG, true)]);
      const afterDisable = makePlayset([modItem("mod_1", false), modItem(PATCH_REG, false)]);

      vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
      vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, PATCH_MOD] });
      vi.mocked(api.getPlayset)
        .mockResolvedValueOnce(initial)
        .mockResolvedValueOnce(afterDisable)
        .mockResolvedValue(initial);
      vi.mocked(api.updatePlayset)
        .mockResolvedValueOnce({ ...afterDisable, auto_disabled_patches: [adp] })
        .mockResolvedValueOnce(initial);
      vi.mocked(api.fetchValidateBaseline).mockResolvedValue(makeBaselineWithMod1Finding());

      render(<App />);
      expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

      fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
      fireEvent.click(await screen.findByRole("button", { name: /^Disable$/i }));

      const undoBtn = await screen.findByRole("button", { name: "Undo" });
      fireEvent.click(undoBtn);

      await waitFor(() => {
        expect(api.updatePlayset).toHaveBeenLastCalledWith("default", {
          items: initial.items,
          explicitly_enabled_patch_ids: [PATCH_REG],
        });
      });
    });

    it("5. snapshot Undo ('Undo / Toggle Last') restores both mod and auto-disabled patch in Load Order", async () => {
      const afterDisable = makePlayset([modItem("mod_1", false), modItem(PATCH_REG, false)]);
      const restored = makePlayset([modItem("mod_1", true), modItem(PATCH_REG, true)]);

      vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
      vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, PATCH_MOD] });
      vi.mocked(api.getPlayset)
        .mockResolvedValueOnce(afterDisable)
        .mockResolvedValue(restored);
      vi.mocked(api.listPlaysetSnapshots).mockResolvedValue({
        slug: "default",
        snapshots: [
          {
            snapshot_id: "snap_1",
            slug: "default",
            name: "Default Playset",
            reason: "auto_edit",
            label: "Before edit",
            created_at: "2026-12-25T00:00:00Z",
            mod_count: 2,
            enabled_count: 2,
            items: restored.items,
          },
        ],
      });
      vi.mocked(api.restorePlaysetSnapshot).mockResolvedValue({
        restored_snapshot_id: "snap_1",
        playset: restored,
      });

      render(<App />);
      expect(await screen.findByText("My Patch")).toBeInTheDocument();

      const undoLastBtn = screen.getByRole("button", { name: "Undo / Toggle Last" });
      fireEvent.click(undoLastBtn);

      await waitFor(() => {
        expect(api.restorePlaysetSnapshot).toHaveBeenCalledWith("default", "snap_1");
      });

      await waitFor(() => {
        const modRow = screen.getByText("Alpha Mod").closest("tr") ?? screen.getByText("Alpha Mod").closest("div");
        const patchRow = screen.getByText("My Patch").closest("tr") ?? screen.getByText("My Patch").closest("div");
        expect(modRow).toBeTruthy();
        expect(patchRow).toBeTruthy();
        const checkboxes = screen.getAllByRole("checkbox");
        expect(checkboxes.filter((cb) => (cb as HTMLInputElement).checked).length).toBeGreaterThanOrEqual(2);
      });
    });

    it("6. guards stale echo and tracks explicit re-enable intent accurately", async () => {
      const adp: AutoDisabledPatchDto = {
        slug: "my-patch",
        name: "My Patch",
        registry_id: PATCH_REG,
        missing_source_ids: ["mod_1"],
        missing_source_names: ["Alpha Mod"],
        active_source_ids: [],
        active_source_names: [],
      };
      const initial = makePlayset([
        modItem("mod_1", true),
        modItem("mod_2", true),
        modItem(PATCH_REG, true),
      ]);
      const patchDisabled = makePlayset([
        modItem("mod_1", false),
        modItem("mod_2", false),
        modItem(PATCH_REG, false),
      ]);
      const patchReenabled = makePlayset([
        modItem("mod_1", false),
        modItem("mod_2", false),
        modItem(PATCH_REG, true),
      ]);

      let resolveFirst: (val: PlaysetDetail) => void = () => {};
      let resolveSecond: (val: PlaysetDetail) => void = () => {};
      let callCount = 0;

      vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
      vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, BETA_MOD, PATCH_MOD] });
      vi.mocked(api.getPlayset).mockResolvedValue(initial);
      vi.mocked(api.updatePlayset).mockImplementation(() => {
        callCount += 1;
        if (callCount === 1) {
          return new Promise<PlaysetDetail>((resolve) => {
            resolveFirst = resolve;
          });
        }
        if (callCount === 2) {
          return new Promise<PlaysetDetail>((resolve) => {
            resolveSecond = resolve;
          });
        }
        return Promise.resolve(patchDisabled);
      });

      render(<App />);
      expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

      // (a) & (b): Toggle mod_1 off (save 1 in flight), then mod_2 off (save 2 in flight)
      const mod1Toggle = screen.getByLabelText("Enable Alpha Mod");
      const mod2Toggle = screen.getByLabelText("Enable Beta Mod");
      fireEvent.click(mod1Toggle);
      fireEvent.click(mod2Toggle);

      await waitFor(() => {
        expect(api.updatePlayset).toHaveBeenCalledTimes(2);
      });
      // (b) Save 2 payload has no explicitly_enabled_patch_ids
      const secondPayload = vi.mocked(api.updatePlayset).mock.calls[1][1];
      expect(secondPayload.explicitly_enabled_patch_ids).toBeUndefined();

      // Save 1 lands stale with auto_disabled_patches: [PATCH_REG]
      resolveFirst({ ...patchDisabled, auto_disabled_patches: [adp] });
      // Wait for save 1's promise continuation to record PATCH_REG in pendingAutoDisabledPatchIdsRef
      await Promise.resolve();
      await Promise.resolve();
      // Save 3 before refreshAll clears pendingAutoDisabledPatchIdsRef:
      // Toggle mod_1 again while patch is still enabled in UI optimistic state
      vi.mocked(api.getPlayset).mockResolvedValue(patchDisabled);
      fireEvent.click(mod1Toggle);
      await waitFor(() => {
        expect(api.updatePlayset).toHaveBeenCalledTimes(3);
      });
      // (a) Save 3 forces patch to enabled: false and has NO explicitly_enabled_patch_ids
      const thirdPayload = vi.mocked(api.updatePlayset).mock.calls[2][1];
      const thirdPatch = thirdPayload.items?.find((i) => i.registry_id === PATCH_REG);
      expect(thirdPatch?.enabled).toBe(false);
      expect(thirdPayload.explicitly_enabled_patch_ids).toBeUndefined();

      // Now let save 2 resolve (stale)
      resolveSecond(patchDisabled);

      // (c) Explicit checkbox re-enable sends explicitly_enabled_patch_ids: [PATCH_REG]
      const patchToggle = await screen.findByLabelText("Enable My Patch");
      await waitFor(() => {
        expect(patchToggle).not.toBeChecked();
      });
      vi.mocked(api.getPlayset).mockResolvedValue(patchReenabled);
      vi.mocked(api.updatePlayset).mockResolvedValueOnce(patchReenabled);
      fireEvent.click(patchToggle);
      await waitFor(() => {
        expect(api.updatePlayset).toHaveBeenCalledTimes(4);
      });
      const fourthPayload = vi.mocked(api.updatePlayset).mock.calls[3][1];
      expect(fourthPayload.explicitly_enabled_patch_ids).toEqual([PATCH_REG]);

      // Unrelated save afterward has NO explicitly_enabled_patch_ids
      vi.mocked(api.updatePlayset).mockResolvedValueOnce(patchReenabled);
      fireEvent.click(screen.getByLabelText("Enable Alpha Mod"));
      await waitFor(() => {
        expect(api.updatePlayset).toHaveBeenCalledTimes(5);
      });
      const fifthPayload = vi.mocked(api.updatePlayset).mock.calls[4][1];
      expect(fifthPayload.explicitly_enabled_patch_ids).toBeUndefined();
    });

    it("7. background re-index completion toasts once per auto_disable_at, refreshes checkbox, and dedupes across reload", async () => {
      const adp: AutoDisabledPatchDto = {
        slug: "my-patch",
        name: "My Patch",
        registry_id: PATCH_REG,
        missing_source_ids: ["mod_1"],
        missing_source_names: ["Alpha Mod"],
        active_source_ids: [],
        active_source_names: [],
      };
      const ts = "2026-12-25T01:02:03Z";
      const enabledPlayset = makePlayset([modItem(PATCH_REG, true)]);
      const disabledPlayset = makePlayset([modItem(PATCH_REG, false)]);

      vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, PATCH_MOD] });
      vi.mocked(api.getStatus).mockResolvedValue(
        makeStatus({
          auto_disable_at: ts,
          auto_disabled_patches: [adp],
        }),
      );
      vi.mocked(api.getPlayset)
        .mockResolvedValueOnce(enabledPlayset)
        .mockResolvedValue(disabledPlayset);

      const { unmount } = render(<App />);
      const toast = await screen.findByRole("status");
      expect(toast.className).toContain("amber");
      expect(toast).toHaveTextContent('Disabled patch "My Patch" (missing source mod: Alpha Mod).');
      expect(window.localStorage.getItem("codex.announcedAutoDisableAt")).toBe(ts);

      await waitFor(() => {
        expect(screen.getByLabelText("Enable My Patch")).not.toBeChecked();
      });

      // Reload with localStorage already populated stays quiet
      unmount();
      vi.mocked(api.getPlayset).mockResolvedValue(disabledPlayset);
      render(<App />);
      expect(await screen.findByText("My Patch")).toBeInTheDocument();
      expect(screen.queryByRole("status")).not.toBeInTheDocument();
    });

    it("starts one refresh per auto_disable_at and keeps the newest refresh (SC-505)", async () => {
      const adp: AutoDisabledPatchDto = {
        slug: "my-patch",
        name: "My Patch",
        registry_id: PATCH_REG,
        missing_source_ids: ["mod_1"],
        missing_source_names: ["Alpha Mod"],
        active_source_ids: [],
        active_source_names: [],
      };
      const status = () =>
        makeStatus({
          auto_disable_at: "2026-12-25T01:02:03Z",
          auto_disabled_patches: [{ ...adp }],
        });
      vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, PATCH_MOD] });
      vi.mocked(api.getStatus).mockImplementation(async () => status());
      // Slow enough that a refreshed status arrives before the refresh is done.
      vi.mocked(api.getPlayset).mockImplementation(async () => {
        await new Promise((resolve) => setTimeout(resolve, 30));
        return makePlayset([modItem(PATCH_REG, false)]);
      });

      render(<App />);
      await screen.findByRole("status");
      await screen.findByText("My Patch");
      // One startup refresh, one started by the auto-disable notice.
      expect(api.listPlaysets).toHaveBeenCalledTimes(2);
    });

    it("ignores an older refresh that finishes after a newer one (SC-505)", async () => {
      vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
      vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD] });
      const on = makePlayset([modItem("mod_1", true)]);
      const off = makePlayset([modItem("mod_1", false)]);
      vi.mocked(api.getPlayset).mockResolvedValue(on);
      vi.mocked(api.updatePlayset).mockResolvedValueOnce(off).mockResolvedValueOnce(on);
      render(<App />);
      const box = await screen.findByLabelText("Enable Alpha Mod");
      const before = vi.mocked(api.getPlayset).mock.calls.length;
      let finishOld!: (value: PlaysetDetail) => void;
      vi.mocked(api.getPlayset).mockReturnValueOnce(
        new Promise<PlaysetDetail>((resolve) => (finishOld = resolve)),
      );

      fireEvent.click(box);
      await waitFor(() => expect(api.getPlayset).toHaveBeenCalledTimes(before + 1));
      fireEvent.click(screen.getByLabelText("Enable Alpha Mod"));
      await waitFor(() => expect(api.getPlayset).toHaveBeenCalledTimes(before + 2));

      await act(async () => finishOld(off));
      expect(screen.getByLabelText("Enable Alpha Mod")).toBeChecked();
    });

    it("finishes a Disable whose refresh was overtaken by a newer one", async () => {
      const both = makePlayset([modItem("mod_1", true), modItem("mod_2", true)]);
      const alphaOff = makePlayset([modItem("mod_1", false), modItem("mod_2", true)]);
      let server = both;
      vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
      vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, BETA_MOD] });
      vi.mocked(api.getPlayset).mockImplementation(async () => server);
      vi.mocked(api.updatePlayset).mockImplementation(async () => (server = alphaOff));
      vi.mocked(api.fetchValidateBaseline).mockResolvedValue(makeBaselineWithMod1Finding());
      vi.mocked(api.applyPlayset).mockResolvedValue({
        applied: true,
        enabled_count: 1,
        playset_id: null,
        sqlite_updated: false,
        backups: [],
        skipped_unregistered_mods: [],
        warnings: [],
      });
      render(<App />);
      await screen.findByText("Alpha Mod");
      fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
      const disable = await screen.findByRole("button", { name: /^Disable$/i });

      // The Disable refresh and then the Apply refresh each wait on their baseline.
      const finish: Array<() => void> = [];
      vi.mocked(api.fetchValidateBaseline).mockImplementation(
        () =>
          new Promise((resolve) =>
            finish.push(() => resolve(makeBaselineWithMod1Finding())),
          ),
      );
      fireEvent.click(disable);
      await waitFor(() => expect(finish).toHaveLength(1));
      const apply = screen.getAllByRole("button", { name: /Apply/i })[0];
      await waitFor(() => expect(apply).not.toBeDisabled());
      fireEvent.click(apply);
      await waitFor(() => expect(finish).toHaveLength(2));

      await act(async () => finish[0]());
      expect(screen.queryByText(/remained enabled/)).not.toBeInTheDocument();
      await act(async () => finish[1]());
      expect(await screen.findByRole("button", { name: "Undo" })).toBeInTheDocument();
      expect(screen.queryByText(/remained enabled/)).not.toBeInTheDocument();

      fireEvent.click(screen.getByRole("tab", { name: /Load Order/i }));
      fireEvent.click(await screen.findByLabelText("Enable Beta Mod"));
      await waitFor(() => expect(api.updatePlayset).toHaveBeenCalledTimes(2));
      expect(JSON.stringify(vi.mocked(api.updatePlayset).mock.calls[1])).toMatch(
        /"registry_id":"mod_1","enabled":false/,
      );
    });

    it("shows the auto-disable warning when the refresh after it fails", async () => {
      const adp: AutoDisabledPatchDto = {
        slug: "my-patch",
        name: "My Patch",
        registry_id: PATCH_REG,
        missing_source_ids: ["mod_1"],
        missing_source_names: ["Alpha Mod"],
        active_source_ids: [],
        active_source_names: [],
      };
      vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, PATCH_MOD] });
      vi.mocked(api.getPlayset).mockResolvedValue(makePlayset([modItem(PATCH_REG, false)]));
      const status = makeStatus({
        auto_disable_at: "2026-12-25T05:06:07Z",
        auto_disabled_patches: [adp],
      });
      // The readiness check, the startup refresh, then the refresh that fails.
      vi.mocked(api.getStatus)
        .mockResolvedValueOnce(status)
        .mockResolvedValueOnce(status)
        .mockRejectedValue(new ApiError(500, "Status failed"));
      render(<App />);
      expect(await screen.findByText(/Disabled patch "My Patch"/)).toBeInTheDocument();
    });

    it("8. Sync Workshop shows a single warn toast and does not duplicate on status poll", async () => {
      const adp: AutoDisabledPatchDto = {
        slug: "my-patch",
        name: "My Patch",
        registry_id: PATCH_REG,
        missing_source_ids: ["mod/ugc_111.mod"],
        missing_source_names: ["Steam Mod Title"],
        active_source_ids: [],
        active_source_names: [],
      };
      const ts = "2026-12-25T02:03:04Z";
      const disabledPlayset = makePlayset([modItem(PATCH_REG, false)]);

      vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, PATCH_MOD] });
      vi.mocked(api.getPlayset).mockResolvedValue(disabledPlayset);
      vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
      vi.mocked(api.syncWorkshop).mockResolvedValue({
        created: [],
        updated: [],
        pruned: ["mod/ugc_111.mod"],
        unchanged_count: 1,
        metadata_drift: [],
        skipped_non_mods: [],
        warnings: [],
        synced_at: ts,
        reindexed: true,
        refreshed_steam_count: 0,
        auto_disabled_patches: [adp],
        auto_disable_at: ts,
      });

      render(<App />);
      expect(await screen.findByText("My Patch")).toBeInTheDocument();

      vi.mocked(api.getStatus).mockResolvedValue(
        makeStatus({
          auto_disable_at: ts,
          auto_disabled_patches: [adp],
        }),
      );
      fireEvent.click(screen.getByRole("button", { name: /Sync Workshop/i }));
      const toast = await screen.findByRole("status");
      expect(toast.className).toContain("amber");
      expect(toast).toHaveTextContent("Synced Workshop: 1 pruned");
      expect(toast).toHaveTextContent(
        'Disabled patch "My Patch" (missing source mod: Steam Mod Title).',
      );
      expect(window.localStorage.getItem("codex.announcedAutoDisableAt")).toBe(ts);
    });

    it("9. Patch Builder deploy shows a single warn toast when post-deploy reindex auto-disables the patch", async () => {
      const adp: AutoDisabledPatchDto = {
        slug: "my-patch",
        name: "My Patch",
        registry_id: PATCH_REG,
        missing_source_ids: ["mod_1"],
        missing_source_names: ["Alpha Mod"],
        active_source_ids: [],
        active_source_names: [],
      };
      const ts = "2026-12-25T03:04:05Z";
      const patchSummary: PatchSummary = {
        slug: "my-patch",
        name: "My Patch",
        description: "",
        supported_version: "4.6.*",
        tags: [],
        entry_count: 1,
        latest_sha: "aaa",
        last_deployed_sha: null,
        deployed: false,
        needs_deploy: false,
        registry_id: PATCH_REG,
      };

      window.localStorage.setItem("codex.uiMode", "advanced");
      vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD] });
      vi.mocked(api.listPatches).mockResolvedValue({ patches: [patchSummary] });
      vi.mocked(api.getPatch).mockResolvedValue({
        meta: {
          slug: "my-patch",
          name: "My Patch",
          description: "",
          supported_version: "4.6.*",
          tags: [],
          created_at: "2026-12-25T00:00:00Z",
          updated_at: "2026-12-25T00:00:00Z",
        },
        entries: [],
        files: [],
        latest_sha: "aaa",
        last_deployed_sha: null,
        deployed: false,
        needs_deploy: false,
        registry_id: PATCH_REG,
      });
      vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
      vi.mocked(api.deployPatch).mockResolvedValue({
        deployed: true,
        slug: "my-patch",
        registry_id: PATCH_REG,
        target_dir: "/user/mod/codex_patch_my-patch",
        mod_file: "/user/mod/codex_patch_my-patch.mod",
        last_deployed_sha: "aaa",
        last_deployed_at: "2026-12-25T03:04:05Z",
        link_moves: [],
        link_warnings: [],
      });

      render(<App />);
      const patchTab = await screen.findByRole("tab", { name: /Patch Builder/i });
      fireEvent.click(patchTab);

      const deployBtn = await screen.findByRole("button", { name: /^Deploy$/i });
      vi.mocked(api.getStatus).mockResolvedValue(
        makeStatus({
          auto_disable_at: ts,
          auto_disabled_patches: [adp],
        }),
      );
      fireEvent.click(deployBtn);

      const toast = await screen.findByRole("status");
      expect(toast.className).toContain("amber");
      expect(toast).toHaveTextContent('Deployed "my-patch"');
      expect(toast).toHaveTextContent(
        'Disabled patch "My Patch" (missing source mod: Alpha Mod).',
      );
    });
  });

  describe("Disabled-Mod Triage Enable with Undo", () => {
    beforeEach(() => {
      seedAdvancedMode();
    });

    const BETA_MOD: ModSummary = {
      ...SAMPLE_MOD,
      registry_id: "mod_2",
      name: "Beta Mod",
      remote_file_id: "22222",
    };
    const GAMMA_MOD: ModSummary = {
      ...SAMPLE_MOD,
      registry_id: "mod_3",
      name: "Gamma Mod",
      remote_file_id: "33333",
    };
    const PATCH_ID = "mod/codex_patch_auto.mod";
    const AUTO_PATCH_MOD: ModSummary = {
      ...SAMPLE_MOD,
      registry_id: PATCH_ID,
      name: "Auto Patch",
      remote_file_id: null,
    };

    function makeCandidate(registryId: string, name: string, inPlayset: boolean): CandidateScore {
      return {
        registry_id: registryId,
        name,
        risk_tier: "Clean",
        reasons: [],
        mod_file_conflicts: 0,
        mod_object_conflicts: 0,
        asset_conflicts: 0,
        vanilla_overrides: 0,
        missing_dependencies: [],
        disabled_dependencies: [],
        supported_version: "3.14.*",
        version_detail: "compatible",
        confirmed_for_game: false,
        confirmed_snippet: "",
        author_warning: false,
        warning_snippet: "",
        steam_delisted: false,
        steam_updated_at: null,
        is_outdated: false,
        in_playset: inPlayset,
      };
    }

    function makeCandidates(items: CandidateScore[]): CandidatesReport {
      return {
        scanned: true,
        total_candidates: items.length,
        scanned_count: items.length,
        tier_counts: { Blocked: 0, Conflict: 0, Caution: 0, Clean: items.length },
        items,
      };
    }

    it("enables disabled in-playset mods in place, appends unlisted mods with color: null, and saves via PUT", async () => {
      const sepItem = {
        type: "separator" as const,
        registry_id: null,
        enabled: true,
        note: "",
        id: "sep_1",
        title: "Core",
        collapsed: false,
        color: null,
      };
      const initialPlayset: PlaysetDetail = {
        ...SAMPLE_PLAYSET,
        items: [
          { type: "mod", registry_id: "mod_1", enabled: true, note: "", id: null, title: null, collapsed: false, color: null },
          { type: "mod", registry_id: "mod_2", enabled: false, note: "keep-note", id: null, title: null, collapsed: false, color: "#123456" },
          sepItem,
        ],
      };
      const expectedItems: PlaysetItemDto[] = [
        initialPlayset.items[0],
        { ...initialPlayset.items[1], enabled: true },
        sepItem,
        { type: "mod", registry_id: "mod_3", enabled: true, note: "", id: null, title: null, collapsed: false, color: null },
      ];
      const savedPlayset: PlaysetDetail = { ...initialPlayset, items: expectedItems };

      vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
      vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, BETA_MOD, GAMMA_MOD] });
      vi.mocked(api.getPlayset).mockResolvedValueOnce(initialPlayset).mockResolvedValue(savedPlayset);
      vi.mocked(api.fetchValidateCandidates).mockResolvedValue(
        makeCandidates([
          makeCandidate("mod_2", "Beta Mod", true),
          makeCandidate("mod_3", "Gamma Mod", false),
        ]),
      );
      vi.mocked(api.scanValidateCandidates).mockResolvedValue(makeCandidates([]));
      vi.mocked(api.updatePlayset).mockResolvedValue(savedPlayset);

      render(<App />);
      expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

      fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
      fireEvent.click(await screen.findByRole("button", { name: /Disabled-Mod Triage/i }));
      fireEvent.click(await screen.findByRole("checkbox", { name: "Select Beta Mod for What-If simulation" }));
      fireEvent.click(screen.getByRole("checkbox", { name: "Select Gamma Mod for What-If simulation" }));

      fireEvent.click(screen.getByRole("button", { name: "Enable Selected (2)" }));

      await waitFor(() =>
        expect(api.updatePlayset).toHaveBeenCalledWith("default", { items: expectedItems }),
      );
    });

    it("shows an error toast on concurrent/superseded !res.ok and ignores synchronous double-click", async () => {
      const initialPlayset: PlaysetDetail = {
        ...SAMPLE_PLAYSET,
        items: [
          { type: "mod", registry_id: "mod_1", enabled: true, note: "", id: null, title: null, collapsed: false, color: null },
          { type: "mod", registry_id: "mod_2", enabled: false, note: "", id: null, title: null, collapsed: false, color: null },
        ],
      };
      const afterAlphaToggle: PlaysetDetail = {
        ...initialPlayset,
        items: [
          { ...initialPlayset.items[0], enabled: false },
          initialPlayset.items[1],
        ],
      };

      let resolveEnablePut!: (val: PlaysetDetail) => void;
      vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
      vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, BETA_MOD] });
      vi.mocked(api.getPlayset).mockResolvedValueOnce(initialPlayset).mockResolvedValue(afterAlphaToggle);
      vi.mocked(api.fetchValidateCandidates).mockResolvedValue(
        makeCandidates([makeCandidate("mod_2", "Beta Mod", true)]),
      );
      vi.mocked(api.updatePlayset)
        .mockImplementationOnce(
          () => new Promise<PlaysetDetail>((resolve) => { resolveEnablePut = resolve; }),
        )
        .mockResolvedValue(afterAlphaToggle);

      render(<App />);
      expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

      fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
      fireEvent.click(await screen.findByRole("button", { name: /Disabled-Mod Triage/i }));
      const enableBtn = await screen.findByRole("button", { name: /^Enable$/i });

      // Synchronous double-click sends only one PUT
      fireEvent.click(enableBtn);
      fireEvent.click(enableBtn);
      expect(api.updatePlayset).toHaveBeenCalledTimes(1);

      // Supersede with a newer Load Order update while first PUT is pending
      fireEvent.click(screen.getByRole("tab", { name: /Load Order/i }));
      fireEvent.click(await screen.findByLabelText("Enable Alpha Mod"));
      await waitFor(() => expect(api.updatePlayset).toHaveBeenCalledTimes(2));

      resolveEnablePut({
        ...initialPlayset,
        items: [initialPlayset.items[0], { ...initialPlayset.items[1], enabled: true }],
      });

      const toast = await screen.findByRole("status");
      expect(toast).toHaveTextContent("Update was superseded by a newer change.");
      expect(toast.className).toContain("rose");
    });

    it("shows exactly one role=status toast combining link-move summary, auto-disable warning, and Undo; rejects Undo after playset switch", async () => {
      const initialPlayset: PlaysetDetail = {
        ...SAMPLE_PLAYSET,
        items: [
          { type: "mod", registry_id: "mod_1", enabled: true, note: "", id: null, title: null, collapsed: false, color: null },
          { type: "mod", registry_id: "mod_2", enabled: false, note: "", id: null, title: null, collapsed: false, color: null },
          { type: "mod", registry_id: PATCH_ID, enabled: true, note: "", id: null, title: null, collapsed: false, color: null },
        ],
      };
      const afterEnablePlayset: PlaysetDetail = {
        ...initialPlayset,
        items: [
          initialPlayset.items[0],
          { ...initialPlayset.items[1], enabled: true },
          { ...initialPlayset.items[2], enabled: false },
          { type: "mod", registry_id: "mod_3", enabled: true, note: "", id: null, title: null, collapsed: false, color: null },
        ],
      };
      const autoDisabledPatch: AutoDisabledPatchDto = {
        slug: "auto",
        name: "Auto Patch",
        registry_id: PATCH_ID,
        missing_source_ids: ["mod_x"],
        missing_source_names: ["Missing X"],
        active_source_ids: [],
        active_source_names: [],
      };
      const altPlayset: PlaysetDetail = {
        slug: "alt-pack",
        name: "Alt Pack",
        source: "manual",
        updated_at: "2026-12-28T00:00:00Z",
        items: [{ type: "mod", registry_id: "mod_1", enabled: true, note: "", id: null, title: null, collapsed: false, color: null }],
      };

      vi.mocked(api.getStatus).mockResolvedValue(makeStatus());
      vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, BETA_MOD, GAMMA_MOD, AUTO_PATCH_MOD] });
      vi.mocked(api.listPlaysets).mockResolvedValue({
        active_slug: "default",
        playsets: [
          { slug: "default", name: "Default Playset", source: "manual", updated_at: "2026-12-15T00:00:00Z", mod_count: 3, enabled_count: 2 },
          { slug: "alt-pack", name: "Alt Pack", source: "manual", updated_at: "2026-12-28T00:00:00Z", mod_count: 1, enabled_count: 1 },
        ],
      });
      vi.mocked(api.getPlayset)
        .mockResolvedValueOnce(initialPlayset)
        .mockResolvedValueOnce(afterEnablePlayset)
        .mockResolvedValueOnce(initialPlayset)
        .mockResolvedValue(altPlayset);
      vi.mocked(api.activatePlayset).mockResolvedValue({ active_slug: "alt-pack", name: "Alt Pack" });
      vi.mocked(api.fetchValidateCandidates).mockResolvedValue(
        makeCandidates([
          makeCandidate("mod_2", "Beta Mod", true),
          makeCandidate("mod_3", "Gamma Mod", false),
        ]),
      );
      vi.mocked(api.scanValidateCandidates).mockResolvedValue(makeCandidates([]));
      vi.mocked(api.updatePlayset)
        .mockResolvedValueOnce({
          ...afterEnablePlayset,
          link_moves: [
            {
              registry_id: "mod_3",
              mod_name: "Gamma Mod",
              anchor_registry_id: "mod_1",
              anchor_mod_name: "Alpha Mod",
              from_pos: 2,
              to_pos: 1,
            },
          ],
          auto_disabled_patches: [autoDisabledPatch],
        })
        .mockResolvedValueOnce(initialPlayset);

      render(<App />);
      expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

      fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
      fireEvent.click(await screen.findByRole("button", { name: /Disabled-Mod Triage/i }));
      fireEvent.click(await screen.findByRole("checkbox", { name: "Select Beta Mod for What-If simulation" }));
      fireEvent.click(screen.getByRole("checkbox", { name: "Select Gamma Mod for What-If simulation" }));
      fireEvent.click(screen.getByRole("button", { name: "Enable Selected (2)" }));

      const undoBtn = await screen.findByRole("button", { name: "Undo" });
      const toasts = screen.getAllByRole("status");
      expect(toasts).toHaveLength(1);
      expect(toasts[0]).toHaveTextContent('Enabled 2 mods in "Default Playset".');
      expect(toasts[0]).toHaveTextContent("Moved Gamma Mod below Alpha Mod (linked)");
      expect(toasts[0]).toHaveTextContent('Disabled patch "Auto Patch" (missing source mod: Missing X).');
      expect(within(toasts[0]).getByRole("button", { name: "Undo" })).toBeInTheDocument();

      // Clicking Undo disables flipped mod_2, removes appended mod_3, and re-enables auto-disabled patch
      fireEvent.click(undoBtn);
      await waitFor(() => expect(api.updatePlayset).toHaveBeenCalledTimes(2));
      expect(api.updatePlayset).toHaveBeenNthCalledWith(2, "default", {
        items: initialPlayset.items,
        explicitly_enabled_patch_ids: [PATCH_ID],
      });
    });

    it("rejects Undo with an error toast after the active playset slug changes", async () => {
      const initialPlayset: PlaysetDetail = {
        ...SAMPLE_PLAYSET,
        items: [
          { type: "mod", registry_id: "mod_1", enabled: true, note: "", id: null, title: null, collapsed: false, color: null },
          { type: "mod", registry_id: "mod_2", enabled: false, note: "", id: null, title: null, collapsed: false, color: null },
        ],
      };
      const enabledPlayset: PlaysetDetail = {
        ...initialPlayset,
        items: [
          initialPlayset.items[0],
          { ...initialPlayset.items[1], enabled: true },
        ],
      };
      const altPlayset: PlaysetDetail = {
        slug: "alt-pack",
        name: "Alt Pack",
        source: "manual",
        updated_at: "2026-12-28T00:00:00Z",
        items: [
          { type: "mod", registry_id: "mod_1", enabled: true, note: "", id: null, title: null, collapsed: false, color: null },
        ],
      };

      let currentSlug = "default";
      vi.mocked(api.getStatus).mockImplementation(async () =>
        makeStatus({
          active_playset_slug: currentSlug,
          active_playset_name: currentSlug === "alt-pack" ? "Alt Pack" : "Default Playset",
        }),
      );
      vi.mocked(api.listMods).mockResolvedValue({ mods: [SAMPLE_MOD, BETA_MOD] });
      vi.mocked(api.listPlaysets).mockImplementation(async () => ({
        active_slug: currentSlug,
        playsets: [
          { slug: "default", name: "Default Playset", source: "manual", updated_at: "2026-12-15T00:00:00Z", mod_count: 2, enabled_count: 1 },
          { slug: "alt-pack", name: "Alt Pack", source: "manual", updated_at: "2026-12-28T00:00:00Z", mod_count: 1, enabled_count: 1 },
        ],
      }));
      vi.mocked(api.getPlayset).mockImplementation(async (slug) =>
        slug === "alt-pack" ? altPlayset : enabledPlayset,
      );
      vi.mocked(api.getPlayset).mockResolvedValueOnce(initialPlayset);
      vi.mocked(api.activatePlayset).mockImplementation(async (slug) => {
        currentSlug = slug;
        return { active_slug: slug, name: "Alt Pack" };
      });
      vi.mocked(api.fetchValidateCandidates).mockResolvedValue(
        makeCandidates([makeCandidate("mod_2", "Beta Mod", true)]),
      );
      vi.mocked(api.scanValidateCandidates).mockResolvedValue(makeCandidates([]));
      vi.mocked(api.updatePlayset).mockResolvedValueOnce(enabledPlayset);

      render(<App />);
      expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();

      fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
      fireEvent.click(await screen.findByRole("button", { name: /Disabled-Mod Triage/i }));
      fireEvent.click(await screen.findByRole("button", { name: /^Enable$/i }));

      const undoBtn = await screen.findByRole("button", { name: "Undo" });
      expect(api.updatePlayset).toHaveBeenCalledTimes(1);

      fireEvent.change(screen.getByLabelText("Active Playset"), { target: { value: "alt-pack" } });
      await waitFor(() => expect(api.activatePlayset).toHaveBeenCalledWith("alt-pack"));
      await waitFor(() => expect(api.getPlayset).toHaveBeenCalledWith("alt-pack"));
      await waitFor(() => expect(screen.getByLabelText("Active Playset")).toHaveValue("alt-pack"));

      fireEvent.click(undoBtn);
      const errToast = await screen.findByRole("status");
      expect(errToast).toHaveTextContent("Cannot undo: active playset has changed.");
      expect(api.updatePlayset).toHaveBeenCalledTimes(1);
    });
  });

  describe("Server power menu", () => {
    it("opens the Backups window from the power menu", async () => {
      vi.mocked(api.getBackups).mockResolvedValue({
        backup_dir: "/data/backups",
        default_backup_dir: "/data/backups",
        chosen_backup_dir: null,
        is_default: true,
        location_notice: null,
        first_run_backup: null,
        first_backup_missing: false,
        first_run_outcome: null,
        workshop_sync_dir: "/data/backups/workshop_sync",
        read_only: false,
        backups: [],
        total_size: 0,
        recycle_bin: [],
        recycle_bin_size: 0,
        vanilla_snapshots_dir: "/data/vanilla_snapshots",
        current_vanilla_snapshot_id: null,
        vanilla_snapshot_capturing: false,
        vanilla_snapshot_status: null,
        vanilla_snapshots: [],
        vanilla_snapshots_size: 0,
      });
      render(<App />);
      fireEvent.click(await screen.findByRole("button", { name: "Server power menu" }));
      fireEvent.click(screen.getByRole("menuitem", { name: "Backups…" }));
      expect(await screen.findByRole("dialog", { name: "Backups" })).toBeInTheDocument();
      expect(await screen.findByText("No backups in this folder yet.")).toBeInTheDocument();
      expect(api.getBackups).toHaveBeenCalledTimes(1);
      fireEvent.click(screen.getByRole("button", { name: "Close backups" }));
      expect(screen.queryByRole("dialog", { name: "Backups" })).not.toBeInTheDocument();
    });

    it("opens the TopBar power dropdown, closes on Escape, and triggers Restart and Shut Down overlays", async () => {
      vi.mocked(api.restartServer).mockResolvedValue({ status: "restarting", instance_id: "inst-old" });
      vi.mocked(api.shutdownServer).mockResolvedValue({ status: "shutting_down" });
      vi.spyOn(window, "confirm").mockReturnValue(true);

      const { unmount } = render(<App />);
      const powerBtn = await screen.findByRole("button", { name: "Server power menu" });

      // Open and dismiss with Escape
      fireEvent.click(powerBtn);
      expect(screen.getByRole("menu", { name: "Server power menu" })).toBeInTheDocument();
      fireEvent.keyDown(document, { key: "Escape" });
      expect(screen.queryByRole("menu", { name: "Server power menu" })).not.toBeInTheDocument();

      // Trigger Restart
      fireEvent.click(powerBtn);
      fireEvent.click(screen.getByRole("menuitem", { name: "Restart Codex" }));
      await waitFor(() => expect(api.restartServer).toHaveBeenCalledTimes(1));
      expect(await screen.findByText("Restarting Codex: Stellaris…")).toBeInTheDocument();
      unmount();

      // Trigger Shut Down
      render(<App />);
      const powerBtn2 = await screen.findByRole("button", { name: "Server power menu" });
      fireEvent.click(powerBtn2);
      fireEvent.click(screen.getByRole("menuitem", { name: "Shut Down Codex" }));
      await waitFor(() => expect(api.shutdownServer).toHaveBeenCalledTimes(1));
      expect(await screen.findByText("Codex: Stellaris is shutting down")).toBeInTheDocument();
    });

    it("never reloads when /api/status keeps returning the same instance_id and hits timeout after 30s", async () => {
      vi.mocked(api.restartServer).mockResolvedValue({ status: "restarting", instance_id: "inst-old" });
      const reloadSpy = vi.fn();
      const origLocation = window.location;
      Object.defineProperty(window, "location", {
        configurable: true,
        value: { ...origLocation, reload: reloadSpy },
      });

      try {
        vi.mocked(api.getStatus).mockResolvedValue({ ...makeStatus(), instance_id: "inst-old" });
        render(<App />);
        const powerBtn = await screen.findByRole("button", { name: "Server power menu" });

        vi.useFakeTimers();
        fireEvent.click(powerBtn);
        fireEvent.click(screen.getByRole("menuitem", { name: "Restart Codex" }));
        await act(async () => {
          await Promise.resolve();
        });
        expect(screen.getByText("Restarting Codex: Stellaris…")).toBeInTheDocument();

        // Several polls returning the same instance_id must NOT reload
        await act(async () => {
          await vi.advanceTimersByTimeAsync(2_000);
        });
        expect(reloadSpy).not.toHaveBeenCalled();

        // After 30s total, transitions to timeout without reloading
        await act(async () => {
          await vi.advanceTimersByTimeAsync(29_000);
        });
        expect(reloadSpy).not.toHaveBeenCalled();
        expect(screen.getByText("Restart is taking longer than expected")).toBeInTheDocument();
      } finally {
        vi.useRealTimers();
        Object.defineProperty(window, "location", {
          configurable: true,
          value: origLocation,
        });
      }
    });

    it("reloads as soon as /api/status returns a new instance_id even when no poll failed", async () => {
      vi.mocked(api.restartServer).mockResolvedValue({ status: "restarting", instance_id: "inst-old" });
      const reloadSpy = vi.fn();
      const origLocation = window.location;
      Object.defineProperty(window, "location", {
        configurable: true,
        value: { ...origLocation, reload: reloadSpy },
      });

      try {
        render(<App />);
        const powerBtn = await screen.findByRole("button", { name: "Server power menu" });

        // First poll immediately returns a new instance_id without any failed poll
        vi.mocked(api.getStatus).mockResolvedValueOnce({ ...makeStatus(), instance_id: "inst-new" });

        vi.useFakeTimers();
        fireEvent.click(powerBtn);
        fireEvent.click(screen.getByRole("menuitem", { name: "Restart Codex" }));
        await act(async () => {
          await Promise.resolve();
        });
        expect(screen.getByText("Restarting Codex: Stellaris…")).toBeInTheDocument();

        await act(async () => {
          await vi.advanceTimersByTimeAsync(600);
        });
        expect(reloadSpy).toHaveBeenCalledTimes(1);
      } finally {
        vi.useRealTimers();
        Object.defineProperty(window, "location", {
          configurable: true,
          value: origLocation,
        });
      }
    });

    it("fetches getSystemVersion on every menu open without calling checkSystemUpdates automatically", async () => {
      const versionPayload: VersionInfoResponse = {
        version: "0.9.0",
        install_mode: "git",
        repo_url: "https://github.com/example/codex-stellaris",
        commit_sha: "deadbeef",
        branch: "main",
        tag: "v0.9.0",
        commits_since_tag: 3,
        dirty: true,
        built_at: null,
        git_error: null,
        last_update_check: null,
      };
      vi.mocked(api.getSystemVersion).mockResolvedValue(versionPayload);

      render(<App />);
      const powerBtn = await screen.findByRole("button", { name: "Server power menu" });
      expect(api.getSystemVersion).not.toHaveBeenCalled();

      fireEvent.click(powerBtn);
      expect(await screen.findByText("v0.9.0")).toBeInTheDocument();
      expect(screen.getByText(/deadbeef/)).toBeInTheDocument();
      expect(screen.getByText(/\+3 commits/)).toBeInTheDocument();
      expect(screen.getByText(/\(dirty\)/)).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "GitHub Repository ↗" })).toHaveAttribute(
        "href",
        "https://github.com/example/codex-stellaris",
      );
      expect(api.getSystemVersion).toHaveBeenCalledTimes(1);
      expect(api.checkSystemUpdates).not.toHaveBeenCalled();

      // Close and re-open -> fetches getSystemVersion again
      fireEvent.keyDown(document, { key: "Escape" });
      fireEvent.click(powerBtn);
      await waitFor(() => expect(api.getSystemVersion).toHaveBeenCalledTimes(2));
      expect(api.checkSystemUpdates).not.toHaveBeenCalled();
    });

    it("handles Check for updates outcomes: up to date, installer link, git update now, blocked_reason, and error retry", async () => {
      // 1. Up to date
      vi.mocked(api.checkSystemUpdates).mockResolvedValueOnce({
        checked_at: "2027-01-01T00:00:00Z",
        update_available: false,
        can_apply_update: false,
        latest_version: "0.9.0",
        latest_commit: "abc1234",
        ahead_count: 0,
        behind_count: 0,
        release_url: null,
        asset_name: null,
        asset_url: null,
        blocked_reason: null,
      });

      const { unmount } = render(<App />);
      fireEvent.click(await screen.findByRole("button", { name: "Server power menu" }));
      fireEvent.click(await screen.findByRole("button", { name: "Check for updates" }));
      expect(await screen.findByText("Up to date")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Re-check" })).toBeInTheDocument();
      unmount();

      // 2. Windows installer link
      vi.mocked(api.getSystemVersion).mockResolvedValueOnce({
        version: "0.9.0",
        install_mode: "windows-installer",
        repo_url: "https://github.com/example/codex-stellaris",
        commit_sha: "abc1234",
        branch: null,
        tag: null,
        commits_since_tag: null,
        dirty: null,
        built_at: "2026-12-31T00:00:00Z",
        git_error: null,
        last_update_check: null,
      });
      vi.mocked(api.checkSystemUpdates).mockResolvedValueOnce({
        checked_at: "2027-01-01T00:00:00Z",
        update_available: true,
        can_apply_update: false,
        latest_version: "1.0.0",
        latest_commit: null,
        ahead_count: null,
        behind_count: null,
        release_url: "https://github.com/example/codex-stellaris/releases/tag/v1.0.0",
        asset_name: null,
        asset_url: null,
        blocked_reason: null,
      });
      const r2 = render(<App />);
      fireEvent.click(await screen.findByRole("button", { name: "Server power menu" }));
      fireEvent.click(await screen.findByRole("button", { name: "Check for updates" }));
      const releaseLink = await screen.findByRole("link", { name: "Update available: v1.0.0 ↗" });
      expect(releaseLink).toHaveAttribute(
        "href",
        "https://github.com/example/codex-stellaris/releases/tag/v1.0.0",
      );
      r2.unmount();

      // 3. Git blocked_reason
      vi.mocked(api.getSystemVersion).mockResolvedValueOnce({
        version: "0.9.0",
        install_mode: "git",
        repo_url: "https://github.com/example/codex-stellaris",
        commit_sha: "abc1234",
        branch: "main",
        tag: "v0.9.0",
        commits_since_tag: 0,
        dirty: true,
        built_at: null,
        git_error: null,
        last_update_check: null,
      });
      vi.mocked(api.checkSystemUpdates).mockResolvedValueOnce({
        checked_at: "2027-01-01T00:00:00Z",
        update_available: true,
        can_apply_update: false,
        latest_version: null,
        latest_commit: "def5678",
        ahead_count: 0,
        behind_count: 4,
        release_url: null,
        asset_name: null,
        asset_url: null,
        blocked_reason: "Working tree has uncommitted changes.",
      });
      const r3 = render(<App />);
      fireEvent.click(await screen.findByRole("button", { name: "Server power menu" }));
      fireEvent.click(await screen.findByRole("button", { name: "Check for updates" }));
      expect(
        await screen.findByText(/4 behind — Working tree has uncommitted changes\./),
      ).toBeInTheDocument();
      r3.unmount();

      // 4. Check error + Retry -> succeeds with Update now
      vi.mocked(api.checkSystemUpdates)
        .mockRejectedValueOnce(new ApiError(502, "Network unreachable."))
        .mockResolvedValueOnce({
          checked_at: "2027-01-01T00:00:00Z",
          update_available: true,
          can_apply_update: true,
          latest_version: null,
          latest_commit: "def5678",
          ahead_count: 0,
          behind_count: 2,
          release_url: null,
          asset_name: null,
          asset_url: null,
          blocked_reason: null,
        });
      const r4 = render(<App />);
      fireEvent.click(await screen.findByRole("button", { name: "Server power menu" }));
      fireEvent.click(await screen.findByRole("button", { name: "Check for updates" }));
      expect(await screen.findByText("Network unreachable.")).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Retry" }));
      expect(await screen.findByRole("button", { name: "Update now (2 behind)" })).toBeInTheDocument();
      r4.unmount();
    });

    it("shows updating overlay while pending, handles restarting/already_up_to_date/updated/409/timeout recovery", async () => {
      const updateAvailableInfo: VersionInfoResponse = {
        version: "0.9.0",
        install_mode: "git",
        repo_url: "https://github.com/example/codex-stellaris",
        commit_sha: "abc1234",
        branch: "main",
        tag: "v0.9.0",
        commits_since_tag: 0,
        dirty: false,
        built_at: null,
        git_error: null,
        last_update_check: {
          checked_at: "2027-01-01T00:00:00Z",
          update_available: true,
          can_apply_update: true,
          latest_version: null,
          latest_commit: "def5678",
          ahead_count: 0,
          behind_count: 2,
          release_url: null,
          asset_name: null,
          asset_url: null,
          blocked_reason: null,
        },
      };
      vi.mocked(api.getSystemVersion).mockResolvedValue(updateAvailableInfo);

      // 1. Pending overlay -> restarting -> restart_timeout shows old_commit recovery hint
      let resolveApply!: (val: {
        status: "restarting";
        instance_id: string;
        old_commit: string;
        new_commit: string;
        restart_required: boolean;
      }) => void;
      vi.mocked(api.applySystemUpdate).mockImplementationOnce(
        () =>
          new Promise((r) => {
            resolveApply = r;
          }),
      );
      vi.mocked(api.getStatus).mockResolvedValue({ ...makeStatus(), instance_id: "inst-old" });

      const r1 = render(<App />);
      const powerBtn1 = await screen.findByRole("button", { name: "Server power menu" });
      vi.useFakeTimers();
      try {
        fireEvent.click(powerBtn1);
        await act(async () => {
          await Promise.resolve();
        });
        fireEvent.click(screen.getByRole("button", { name: "Update now (2 behind)" }));
        expect(screen.getByText("Updating Codex: Stellaris…")).toBeInTheDocument();

        await act(async () => {
          resolveApply({
            status: "restarting",
            instance_id: "inst-old",
            old_commit: "old9999",
            new_commit: "new1111",
            restart_required: true,
          });
          await Promise.resolve();
        });
        expect(screen.getByText("Restarting Codex: Stellaris…")).toBeInTheDocument();

        await act(async () => {
          await vi.advanceTimersByTimeAsync(31_000);
        });
        expect(screen.getByText("Restart is taking longer than expected")).toBeInTheDocument();
        expect(
          screen.getByText(/Previous commit: old9999 — to roll back, run git reset --hard old9999\./),
        ).toBeInTheDocument();
      } finally {
        vi.useRealTimers();
      }
      r1.unmount();

      // 2. already_up_to_date toast
      vi.mocked(api.applySystemUpdate).mockResolvedValueOnce({
        status: "already_up_to_date",
        instance_id: null,
        old_commit: "abc1234",
        new_commit: "abc1234",
        restart_required: false,
      });
      const r2 = render(<App />);
      fireEvent.click(await screen.findByRole("button", { name: "Server power menu" }));
      fireEvent.click(await screen.findByRole("button", { name: "Update now (2 behind)" }));
      expect(await screen.findByText("Codex: Stellaris is already up to date.")).toBeInTheDocument();
      r2.unmount();

      // 3. updated (manual restart) toast
      vi.mocked(api.applySystemUpdate).mockResolvedValueOnce({
        status: "updated",
        instance_id: null,
        old_commit: "abc1234",
        new_commit: "def5678",
        restart_required: true,
      });
      const r3 = render(<App />);
      fireEvent.click(await screen.findByRole("button", { name: "Server power menu" }));
      fireEvent.click(await screen.findByRole("button", { name: "Update now (2 behind)" }));
      expect(
        await screen.findByText(/Updated Codex: Stellaris from abc1234 to def5678/),
      ).toBeInTheDocument();
      r3.unmount();

      // 4. 409 error with oldCommit shows toast and re-enables Power button
      vi.mocked(api.applySystemUpdate).mockRejectedValueOnce(
        new ApiError(409, "pyproject.toml changed.", null, null, null, "abc1234"),
      );
      const r4 = render(<App />);
      const powerBtn4 = await screen.findByRole("button", { name: "Server power menu" });
      fireEvent.click(powerBtn4);
      fireEvent.click(await screen.findByRole("button", { name: "Update now (2 behind)" }));
      expect(
        await screen.findByText("pyproject.toml changed. (previous commit: abc1234)"),
      ).toBeInTheDocument();
      expect(powerBtn4).not.toBeDisabled();
      r4.unmount();
    });

    it("shows restart notice and hides 'Up to date' when restart_pending is true", async () => {
      vi.mocked(api.getSystemVersion).mockResolvedValueOnce({
        version: "0.9.0",
        install_mode: "git",
        repo_url: "https://github.com/example/codex-stellaris",
        commit_sha: "def5678",
        branch: "main",
        tag: "v0.9.0",
        commits_since_tag: 1,
        dirty: false,
        built_at: null,
        git_error: null,
        restart_pending: true,
        last_update_check: {
          checked_at: "2027-01-01T00:00:00Z",
          update_available: false,
          can_apply_update: false,
          latest_version: null,
          latest_commit: "def5678",
          ahead_count: 0,
          behind_count: 0,
          release_url: null,
          asset_name: null,
          asset_url: null,
          blocked_reason: null,
        },
      });
      render(<App />);
      fireEvent.click(await screen.findByRole("button", { name: "Server power menu" }));
      expect(
        await screen.findByText("Codex files changed since it started. Restart to use them."),
      ).toBeInTheDocument();
      expect(screen.queryByText("Up to date")).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Re-check" })).toBeInTheDocument();
    });
  });

  describe("Q4a finalize, launch guard, and frozen_ref preservation", () => {
    it("surfaces Steam launch 409 error toast verbatim", async () => {
      vi.mocked(api.launchStellaris).mockRejectedValueOnce(
        new ApiError(409, "Open the Paradox launcher once, close it, then Apply again."),
      );
      render(<App />);
      await screen.findByText("Alpha Mod");
      fireEvent.click(screen.getByRole("button", { name: "Launch Stellaris" }));
      fireEvent.click(await screen.findByRole("button", { name: /Update Launcher/i }));
      expect(
        await screen.findByText("Open the Paradox launcher once, close it, then Apply again."),
      ).toBeInTheDocument();
    });

    it("finalizes active playset and skips listPlaysets refresh while indexing", async () => {
      vi.mocked(api.previewFinalizePlayset).mockResolvedValueOnce({
        mods_to_freeze: 1,
        already_frozen: 0,
        estimated_bytes: 4096,
        missing_mods: [],
      });
      vi.mocked(api.finalizePlayset).mockResolvedValueOnce({
        ...SAMPLE_PLAYSET,
        finalized: true,
        finalized_at: "2027-01-01T00:00:00Z",
        finalized_game_version: "4.6.2",
        reused_count: 0,
        frozen_count: 1,
        hardlinked_files: 0,
        copied_files: 2,
      });
      vi.mocked(api.getStatus).mockResolvedValue(
        makeStatus({
          indexing: {
            state: "indexing",
            phase: "mods",
            completed_layers: 0,
            total_layers: 1,
            current_layer_name: "mod",
            elapsed_ms: 10,
            error: null,
          },
        }),
      );
      // Initial mount needs ready status so MainApp mounts
      vi.mocked(api.getStatus).mockResolvedValueOnce(makeStatus());

      render(<App />);
      await screen.findByText("Alpha Mod");
      const listCallsBefore = vi.mocked(api.listPlaysets).mock.calls.length;

      fireEvent.click(screen.getByRole("button", { name: "Finalize" }));
      await screen.findByText("1 mods and patches to freeze");
      fireEvent.click(screen.getByRole("button", { name: "Finalize Playset" }));

      expect(await screen.findByRole("button", { name: "Finalized" })).toBeInTheDocument();
      expect(api.listPlaysets).toHaveBeenCalledTimes(listCallsBefore);
    });

    it("surfaces finalizePlayset error toast (409/500) and still refreshes frozen mods", async () => {
      vi.mocked(api.previewFinalizePlayset).mockResolvedValueOnce({
        mods_to_freeze: 1,
        already_frozen: 0,
        estimated_bytes: 1024,
        missing_mods: [],
      });
      vi.mocked(api.finalizePlayset).mockRejectedValueOnce(
        new ApiError(409, "Playset changed while finalizing. Please retry."),
      );

      render(<App />);
      await screen.findByText("Alpha Mod");
      const frozenCallsBefore = vi.mocked(api.getFrozenMods).mock.calls.length;

      fireEvent.click(screen.getByRole("button", { name: "Finalize" }));
      await screen.findByText("1 mods and patches to freeze");
      fireEvent.click(screen.getByRole("button", { name: "Finalize Playset" }));

      expect(
        await screen.findByText("Playset changed while finalizing. Please retry."),
      ).toBeInTheDocument();
      await waitFor(() =>
        expect(vi.mocked(api.getFrozenMods).mock.calls.length).toBeGreaterThan(frozenCallsBefore),
      );
    });

    it("reverts frozen-version picker cleanly when updatePlayset fails", async () => {
      const pinnedPlayset: PlaysetDetail = {
        ...SAMPLE_PLAYSET,
        items: [
          {
            type: "mod",
            registry_id: "mod/ugc_12345.mod",
            enabled: true,
            note: "",
            id: null,
            title: null,
            collapsed: false,
            color: null,
            frozen_ref: "12345/abcdef012345",
          },
        ],
      };
      vi.mocked(api.listMods).mockResolvedValue({
        mods: [{ ...SAMPLE_MOD, registry_id: "mod/ugc_12345.mod" }],
      });
      vi.mocked(api.getPlayset).mockResolvedValue(pinnedPlayset);
      vi.mocked(api.getFrozenMods).mockResolvedValue({
        location: "/data/frozen_mods",
        default_location: "/data/frozen_mods",
        is_custom: false,
        notice: null,
        total_uncompressed_bytes: 1024,
        total_unique_bytes: 1024,
        blocked_apply: false,
        references_error: null,
        versions: [
          {
            store_key: "12345",
            kind: "workshop",
            digest: "abcdef012345",
            frozen_ref: "12345/abcdef012345",
            mod_name: "Alpha Mod",
            mod_version: "1.0.0",
            supported_version: "3.14.*",
            captured_at: "2027-01-01T00:00:00Z",
            is_archive: false,
            archive_name: null,
            file_count: 1,
            total_bytes: 1024,
            unique_bytes: 1024,
            snapshot_dir: "/data/frozen_mods/12345/abcdef012345",
            exists_on_disk: true,
            references: ["playset:default"],
          },
        ],
      });
      vi.mocked(api.updatePlayset).mockRejectedValueOnce(
        new ApiError(500, "Failed to update frozen pin"),
      );

      render(<App />);
      const picker = (await screen.findByLabelText(
        "Frozen version for Alpha Mod",
      )) as HTMLSelectElement;
      expect(picker.value).toBe("12345/abcdef012345");

      fireEvent.change(picker, { target: { value: "" } });
      expect(await screen.findByText("Failed to update frozen pin")).toBeInTheDocument();
      await waitFor(() => expect(picker.value).toBe("12345/abcdef012345"));
    });

    it("preserves frozen_ref when applying simulated load order (toEnabledItem)", async () => {
      window.localStorage.setItem("codex.uiMode", "advanced");
      const pinnedPlayset: PlaysetDetail = {
        ...SAMPLE_PLAYSET,
        items: [
          {
            type: "mod",
            registry_id: "mod_1",
            enabled: true,
            note: "keep note",
            id: null,
            title: null,
            collapsed: false,
            color: null,
            frozen_ref: "12345/abcdef012345",
          },
        ],
      };
      vi.mocked(api.getPlayset).mockResolvedValue(pinnedPlayset);
      vi.mocked(api.runWhatIfSimulation).mockResolvedValue({
        summary: {
          baseline_mod_conflicts: 0,
          simulated_mod_conflicts: 0,
          delta_mod_conflicts: 0,
          new_conflicts_count: 0,
          resolved_conflicts_count: 0,
          winner_changed_count: 0,
          new_audit_errors: 0,
          resolved_audit_errors: 0,
        },
        new_conflicts: [],
        resolved_conflicts: [],
        winner_changed: [],
        audit_delta: { new_findings: [], resolved_findings: [] },
        simulated_enabled_order: ["mod_1"],
      });
      vi.mocked(api.updatePlayset).mockResolvedValue(pinnedPlayset);

      render(<App />);
      await screen.findByText("Alpha Mod");
      fireEvent.click(screen.getByRole("tab", { name: /Validate/i }));
      fireEvent.click(await screen.findByRole("button", { name: /What-If Sandbox/i }));
      fireEvent.click(await screen.findByRole("button", { name: /Run Simulation/i }));
      fireEvent.click(await screen.findByRole("button", { name: /Apply Simulation to Playset/i }));

      await waitFor(() => expect(api.updatePlayset).toHaveBeenCalled());
      expect(api.updatePlayset).toHaveBeenCalledWith(
        "default",
        expect.objectContaining({
          items: [
            expect.objectContaining({
              registry_id: "mod_1",
              note: "keep note",
              frozen_ref: "12345/abcdef012345",
            }),
          ],
        }),
      );
    });
  });

  describe("Q6 tracked external patch override gates", () => {
    it("sends explicitly_enabled_patch_ids when re-enabling a tracked external mod via checkbox", async () => {
      const extMod: ModSummary = {
        ...SAMPLE_MOD,
        registry_id: "mod/my_ext_patch.mod",
        name: "My External Patch",
      };
      const playset: PlaysetDetail = {
        ...SAMPLE_PLAYSET,
        items: [
          {
            type: "mod",
            registry_id: "mod/my_ext_patch.mod",
            enabled: false,
            note: "",
            id: null,
            title: null,
            collapsed: false,
            color: null,
          },
        ],
      };
      vi.mocked(api.listMods).mockResolvedValue({ mods: [extMod] });
      vi.mocked(api.getPlayset).mockResolvedValue(playset);
      vi.mocked(api.listExternalPatches).mockResolvedValue({
        tracked: [
          {
            track_id: "my-ext-patch",
            registry_id: "mod/my_ext_patch.mod",
            name: "My External Patch",
            created_at: "2027-01-01T00:00:00Z",
            updated_at: "2027-01-01T00:00:00Z",
            installed: true,
            entries: [],
          },
        ],
        eligible_mods: [],
      });
      vi.mocked(api.updatePlayset).mockResolvedValue({
        ...playset,
        items: [{ ...playset.items[0], enabled: true }],
      });

      render(<App />);
      await screen.findByText("My External Patch");
      const checkbox = screen.getByRole("checkbox", { name: /Enable My External Patch/i });
      fireEvent.click(checkbox);

      await waitFor(() =>
        expect(api.updatePlayset).toHaveBeenCalledWith(
          playset.slug,
          expect.objectContaining({
            explicitly_enabled_patch_ids: ["mod/my_ext_patch.mod"],
          }),
        ),
      );
    });

    it("does NOT re-send an already-enabled tracked external mod in explicitly_enabled_patch_ids", async () => {
      const extMod: ModSummary = {
        ...SAMPLE_MOD,
        registry_id: "mod/my_ext_patch.mod",
        name: "My External Patch",
      };
      const otherMod: ModSummary = {
        ...SAMPLE_MOD,
        registry_id: "mod/other.mod",
        name: "Other Mod",
      };
      const playset: PlaysetDetail = {
        ...SAMPLE_PLAYSET,
        items: [
          {
            type: "mod",
            registry_id: "mod/my_ext_patch.mod",
            enabled: true,
            note: "",
            id: null,
            title: null,
            collapsed: false,
            color: null,
          },
          {
            type: "mod",
            registry_id: "mod/other.mod",
            enabled: false,
            note: "",
            id: null,
            title: null,
            collapsed: false,
            color: null,
          },
        ],
      };
      vi.mocked(api.listMods).mockResolvedValue({ mods: [extMod, otherMod] });
      vi.mocked(api.getPlayset).mockResolvedValue(playset);
      vi.mocked(api.listExternalPatches).mockResolvedValue({
        tracked: [
          {
            track_id: "my-ext-patch",
            registry_id: "mod/my_ext_patch.mod",
            name: "My External Patch",
            created_at: "2027-01-01T00:00:00Z",
            updated_at: "2027-01-01T00:00:00Z",
            installed: true,
            entries: [],
          },
        ],
        eligible_mods: [],
      });
      vi.mocked(api.updatePlayset).mockResolvedValue({
        ...playset,
        items: [playset.items[0], { ...playset.items[1], enabled: true }],
      });

      render(<App />);
      await screen.findByText("Other Mod");
      fireEvent.click(screen.getByRole("checkbox", { name: /Enable Other Mod/i }));

      await waitFor(() => expect(api.updatePlayset).toHaveBeenCalled());
      const payload = vi.mocked(api.updatePlayset).mock.calls[0]?.[1];
      expect(payload?.explicitly_enabled_patch_ids).toBeUndefined();
    });

    it("leaves refresh intact when listExternalPatches rejects", async () => {
      vi.mocked(api.listExternalPatches).mockRejectedValueOnce(new Error("boom"));

      render(<App />);
      expect(await screen.findByText("Alpha Mod")).toBeInTheDocument();
    });
  });
});
