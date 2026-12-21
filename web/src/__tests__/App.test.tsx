import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { api, ApiError } from "../api/client";
import type {
  BaselineReport,
  ModSummary,
  PlaysetDetail,
  StatusResponse,
  TechTreeResponse,
  WhatIfReport,
} from "../api/types";

vi.mock("../api/client", () => {
  class MockApiError extends Error {
    status: number;
    detail: string;
    blockingRelpath: string | null;

    constructor(status: number, detail: string, blockingRelpath: string | null = null) {
      super(detail);
      this.name = "ApiError";
      this.status = status;
      this.detail = detail;
      this.blockingRelpath = blockingRelpath;
    }
  }

  return {
    ApiError: MockApiError,
    api: {
      getStatus: vi.fn(),
      getParadoxStatus: vi.fn(),
      reindex: vi.fn(),
      listPlaysets: vi.fn(),
      getPlayset: vi.fn(),
      listMods: vi.fn(),
      getModDetail: vi.fn(),
      listPatches: vi.fn(),
      fetchValidateBaseline: vi.fn(),
      listConflicts: vi.fn(),
      getTechTree: vi.fn(),
      getTechSubgraph: vi.fn(),
      syncWorkshop: vi.fn(),
      createPlayset: vi.fn(),
      activatePlayset: vi.fn(),
      updatePlayset: vi.fn(),
      runWhatIfSimulation: vi.fn(),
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

describe("App smoke tests", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.history.replaceState({}, "", "/");

    vi.mocked(api.getParadoxStatus).mockResolvedValue({
      stellaris_running: false,
      launcher_running: false,
      blocked_apply: false,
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
    vi.mocked(api.fetchValidateBaseline).mockResolvedValue(SAMPLE_BASELINE);
    vi.mocked(api.listConflicts).mockResolvedValue({
      total: 0,
      limit: 50,
      offset: 0,
      items: [],
    });
    vi.mocked(api.getTechTree).mockResolvedValue(SAMPLE_TECH_TREE);
  });

  afterEach(() => {
    window.history.replaceState({}, "", "/");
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
});
