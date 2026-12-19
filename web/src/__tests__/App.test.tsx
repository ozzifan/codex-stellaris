import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { api } from "../api/client";
import type {
  BaselineReport,
  ModSummary,
  PlaysetDetail,
  StatusResponse,
  TechTreeResponse,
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
});
