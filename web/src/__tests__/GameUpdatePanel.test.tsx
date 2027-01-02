import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { GameUpdatePanel } from "../components/validate/GameUpdatePanel";
import type {
  GameUpdateDiffResponse,
  GameUpdateResponse,
  GameUpdateSnapshotSummary,
} from "../api/types";

vi.mock("../api/client", () => {
  class ApiError extends Error {
    detail: string;
    constructor(detail = "API error") {
      super(detail);
      this.detail = detail;
    }
  }
  return {
    ApiError,
    api: {
      getGameUpdate: vi.fn(),
      scanGameUpdate: vi.fn(),
      getGameUpdateDiff: vi.fn(),
    },
  };
});

function makeSnapshot(
  snapshotId: string,
  isCurrent = false,
): GameUpdateSnapshotSummary {
  return {
    snapshot_id: snapshotId,
    filename: `${snapshotId}.zip`,
    game_version: snapshotId.split("-")[0],
    raw_version: `v${snapshotId.split("-")[0]}`,
    build_id: snapshotId.split("-")[1] ?? null,
    mods_compatibility_version: "4.6",
    captured_at: "2027-01-01T00:00:00Z",
    updated_at: "2027-01-01T00:00:00Z",
    size: 1024,
    text_file_count: 10,
    binary_file_count: 2,
    object_count: 50,
    script_docs_included: true,
    is_current: isCurrent,
  };
}

function makeResponse(
  overrides: Partial<GameUpdateResponse> = {},
): GameUpdateResponse {
  return {
    scanned: false,
    playset_slug: "main",
    current_snapshot_id: "4.6.2-200",
    vanilla_snapshot_capturing: false,
    vanilla_snapshot_status: null,
    snapshots: [makeSnapshot("4.6.2-200", true), makeSnapshot("4.5.0-100", false)],
    default_old_snapshot_id: "4.5.0-100",
    default_new_snapshot_id: "4.6.2-200",
    default_new_is_current: true,
    snapshot_warnings: [],
    rule_packs: [
      {
        pack_id: "4.6",
        source: "bundled",
        rule_count: 83,
        confirmed_count: 69,
        lead_count: 14,
        warnings: [],
      },
    ],
    script_docs_scanned: true,
    script_docs_truncated: false,
    error_log_available: true,
    error_log_compare_mode: "last_run",
    report: null,
    mod_rollup: [],
    ...overrides,
  };
}

function makeScannedResponse(
  overrides: Partial<GameUpdateResponse> = {},
): GameUpdateResponse {
  return makeResponse({
    scanned: true,
    report: {
      playset_slug: "main",
      old_snapshot_id: "4.5.0-100",
      new_snapshot_id: "4.6.2-200",
      pack_ids: ["4.6"],
      generated_at: "2027-01-01T12:00:00Z",
      overlap: {
        available: true,
        reason: null,
        old_snapshot_id: "4.5.0-100",
        new_snapshot_id: "4.6.2-200",
        changed_vanilla_file_count: 12,
        modified_vanilla_file_count: 10,
        removed_vanilla_file_count: 1,
        added_vanilla_file_count: 1,
        total_overlaps: 2,
        active_overlaps: 1,
        overridden_overlaps: 1,
        warnings: [],
        truncated: false,
        total_items: 2,
        per_mod_counts: {
          "mod/alpha.mod": { active: 1, overridden: 1 },
        },
        items: [
          {
            registry_id: "mod/alpha.mod",
            mod_name: "Alpha Mod",
            vanilla_relpath: "common/buildings/00_buildings.txt",
            mod_relpath: "common/buildings/zz_alpha.txt",
            display_path: "common/buildings/zz_alpha.txt",
            category: "common/buildings",
            vanilla_change: "modified",
            overlap_scope: "object",
            object_id: "building_lab_1",
            object_kind: "building",
            object_change: "modified",
            is_winner: true,
            overridden_by: null,
          },
          {
            registry_id: "mod/alpha.mod",
            mod_name: "Alpha Mod",
            vanilla_relpath: "common/traits/00_traits.txt",
            mod_relpath: "common/traits/00_traits.txt",
            display_path: "common/traits/00_traits.txt",
            category: "common/traits",
            vanilla_change: "modified",
            overlap_scope: "file",
            object_id: null,
            object_kind: null,
            object_change: null,
            is_winner: false,
            overridden_by: "Winner Patch",
          },
        ],
      },
      migration: {
        pack_ids: ["4.6"],
        scanned_mod_count: 1,
        scanned_file_count: 5,
        skipped_file_count: 0,
        total_findings: 4,
        active_findings: 3,
        overridden_findings: 1,
        confirmed_findings: 2,
        lead_findings: 2,
        silent_findings: 1,
        warnings: [],
        truncated: false,
        per_mod_counts: {
          "mod/alpha.mod": {
            active: 3,
            overridden: 1,
            confirmed: 2,
            lead: 2,
            silent: 1,
            active_confirmed: 1,
            active_lead: 2,
            active_silent: 1,
          },
        },
        findings: [
          {
            rule_id: "rule-silent",
            pack_id: "4.6",
            status: "confirmed",
            logged: false,
            registry_id: "mod/alpha.mod",
            mod_name: "Alpha Mod",
            relpath: "common/inline_scripts/foo.txt",
            display_path: "common/inline_scripts/foo.txt",
            line: 10,
            snippet: "@x = @[ 1 + 1 ]",
            new_recipe: '@x = "@[ 1 + 1 ]"',
            when: "Formula variable in inline_scripts",
            evidence: "Reproduced in 4.6",
            source: "4.6",
            overridden: false,
            overridden_by: null,
          },
          {
            rule_id: "rule-logged",
            pack_id: "4.6",
            status: "lead",
            logged: true,
            registry_id: "mod/alpha.mod",
            mod_name: "Alpha Mod",
            relpath: "events/alpha.txt",
            display_path: "events/alpha.txt",
            line: 22,
            snippet: "old_trigger = yes",
            new_recipe: "new_trigger = yes",
            when: "",
            evidence: "",
            source: "4.6",
            overridden: false,
            overridden_by: null,
          },
          {
            rule_id: "rule-unknown",
            pack_id: "4.6",
            status: "lead",
            logged: null,
            registry_id: "mod/alpha.mod",
            mod_name: "Alpha Mod",
            relpath: "events/alpha.txt",
            display_path: "events/alpha.txt",
            line: 33,
            snippet: "mystery_key = 1",
            new_recipe: "check manually",
            when: "",
            evidence: "",
            source: "4.6",
            overridden: false,
            overridden_by: null,
          },
          {
            rule_id: "rule-overridden",
            pack_id: "4.6",
            status: "confirmed",
            logged: false,
            registry_id: "mod/alpha.mod",
            mod_name: "Alpha Mod",
            relpath: "common/buildings/00_old.txt",
            display_path: "common/buildings/00_old.txt",
            line: 4,
            snippet: "legacy = yes",
            new_recipe: "modern = yes",
            when: "",
            evidence: "",
            source: "4.6",
            overridden: true,
            overridden_by: "Winner Patch",
          },
        ],
      },
    },
    mod_rollup: [
      {
        registry_id: "mod/alpha.mod",
        mod_name: "Alpha Mod",
        overlap_active: 1,
        overlap_overridden: 1,
        migration_active: 3,
        migration_overridden: 1,
        migration_confirmed: 2,
        migration_lead: 2,
        migration_silent: 2,
        migration_active_confirmed: 1,
        migration_active_lead: 2,
        migration_active_silent: 1,
        script_docs_total: 4,
        script_docs_certain: 3,
        script_docs_uncertain: 1,
        script_docs_bom: 0,
        error_log_new_unique: 2,
        error_log_total: 5,
      },
    ],
    ...overrides,
  });
}

describe("GameUpdatePanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("renders <2 snapshots info state and factual disclaimer without forbidden compatibility labels", async () => {
    vi.mocked(api.getGameUpdate).mockResolvedValue(
      makeResponse({
        snapshots: [makeSnapshot("4.6.2-200", true)],
        default_old_snapshot_id: null,
        default_new_snapshot_id: "4.6.2-200",
      }),
    );

    const { container } = render(
      <GameUpdatePanel
        activePlaysetSlug="main"
        onInspectMod={vi.fn()}
        onJumpToScriptDocs={vi.fn()}
        onJumpToErrorLog={vi.fn()}
      />,
    );

    await screen.findByText(/Zero matches here does not guarantee a mod is compatible/i);
    expect(
      screen.getByText(/Codex automatically captures vanilla snapshots on startup or re-index/i),
    ).toBeInTheDocument();

    const text = container.textContent ?? "";
    expect(text).not.toContain("Probably fine");
    expect(text).not.toContain("Safe");
  });

  it("renders distinct uncaptured current-version warning when current_snapshot_id is absent", async () => {
    vi.mocked(api.getGameUpdate).mockResolvedValue(
      makeResponse({
        current_snapshot_id: "4.6.3-300",
        snapshots: [makeSnapshot("4.6.2-200", false), makeSnapshot("4.5.0-100", false)],
        default_new_is_current: false,
      }),
    );

    render(
      <GameUpdatePanel
        activePlaysetSlug="main"
        onInspectMod={vi.fn()}
        onJumpToScriptDocs={vi.fn()}
        onJumpToErrorLog={vi.fn()}
      />,
    );

    const uncapturedWarning = await screen.findByText(/No snapshot of installed version/i);
    expect(uncapturedWarning).toHaveTextContent("4.6.3-300");
  });

  it("runs scan on button click and disables scan button when zero rule packs are checked", async () => {
    vi.mocked(api.getGameUpdate).mockResolvedValue(makeResponse());
    vi.mocked(api.scanGameUpdate).mockResolvedValue(makeScannedResponse());

    render(
      <GameUpdatePanel
        activePlaysetSlug="main"
        onInspectMod={vi.fn()}
        onJumpToScriptDocs={vi.fn()}
        onJumpToErrorLog={vi.fn()}
      />,
    );

    const scanBtn = await screen.findByRole("button", { name: /Run Game Update Scan/i });
    const packCheckbox = screen.getByRole("checkbox", { name: /4\.6/i });

    expect(scanBtn).not.toBeDisabled();
    fireEvent.click(packCheckbox);
    expect(scanBtn).toBeDisabled();

    fireEvent.click(packCheckbox);
    expect(scanBtn).not.toBeDisabled();
    fireEvent.click(scanBtn);

    await waitFor(() => {
      expect(api.scanGameUpdate).toHaveBeenCalledWith({
        old_snapshot_id: "4.5.0-100",
        new_snapshot_id: "4.6.2-200",
        pack_ids: ["4.6"],
      });
    });

    await screen.findByText("Alpha Mod");
  });

  it("displays truncation banners and N+ suffix when script_docs_truncated is true", async () => {
    const scanned = makeScannedResponse({ script_docs_truncated: true });
    if (scanned.report) {
      scanned.report.overlap.truncated = true;
      scanned.report.overlap.total_items = 1500;
      scanned.report.migration.truncated = true;
      scanned.report.migration.total_findings = 2200;
    }
    vi.mocked(api.getGameUpdate).mockResolvedValue(scanned);

    render(
      <GameUpdatePanel
        activePlaysetSlug="main"
        onInspectMod={vi.fn()}
        onJumpToScriptDocs={vi.fn()}
        onJumpToErrorLog={vi.fn()}
      />,
    );

    await screen.findByText("Showing 2 of 1500 overlaps");
    expect(screen.getByText("Showing 4 of 2200 migration findings")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "4+" })).toBeInTheDocument();
  });

  it("hides overridden hits by default, shows them when toggled, and renders strict 3-state logged badges", async () => {
    vi.mocked(api.getGameUpdate).mockResolvedValue(makeScannedResponse());

    render(
      <GameUpdatePanel
        activePlaysetSlug="main"
        onInspectMod={vi.fn()}
        onJumpToScriptDocs={vi.fn()}
        onJumpToErrorLog={vi.fn()}
      />,
    );

    const expandBtn = await screen.findByRole("button", { name: /Expand Alpha Mod/i });
    fireEvent.click(expandBtn);

    // Overridden entries hidden by default
    expect(screen.queryByText("rule-overridden")).not.toBeInTheDocument();
    expect(screen.queryByText("common/traits/00_traits.txt")).not.toBeInTheDocument();

    // Strict 3-state logged badges for active findings
    expect(screen.getByText("Silent (unlogged)")).toBeInTheDocument();
    expect(screen.getByText("Logged")).toBeInTheDocument();
    expect(screen.getByText("Unknown")).toBeInTheDocument();

    // Toggle overridden hits on
    const overriddenCheckbox = screen.getByRole("checkbox", {
      name: /Show overridden hits/i,
    });
    fireEvent.click(overriddenCheckbox);

    expect(screen.getByText("rule-overridden")).toBeInTheDocument();
    expect(screen.getByText("common/traits/00_traits.txt")).toBeInTheDocument();
  });

  it("opens Overlap Diff Modal with both paths, object_slice_fallback, and truncation notices", async () => {
    const diffPayload: GameUpdateDiffResponse = {
      vanilla_relpath: "common/buildings/00_buildings.txt",
      mod_relpath: "common/buildings/zz_alpha.txt",
      object_id: "building_lab_1",
      mod_registry_id: "mod/alpha.mod",
      mod_name: "Alpha Mod",
      old_snapshot_id: "4.5.0-100",
      new_snapshot_id: "4.6.2-200",
      old_vs_new_diff: "--- old\n+++ new\n@@ -1 +1 @@\n-old_val\n+new_val",
      new_vs_mod_diff: "--- new\n+++ mod\n@@ -1 +1 @@\n+mod_val",
      old_vanilla_truncated: true,
      new_vanilla_truncated: false,
      mod_truncated: true,
      diff_truncated: true,
      object_slice_fallback: true,
    };

    vi.mocked(api.getGameUpdate).mockResolvedValue(makeScannedResponse());
    vi.mocked(api.getGameUpdateDiff).mockResolvedValue(diffPayload);

    render(
      <GameUpdatePanel
        activePlaysetSlug="main"
        onInspectMod={vi.fn()}
        onJumpToScriptDocs={vi.fn()}
        onJumpToErrorLog={vi.fn()}
      />,
    );

    const expandBtn = await screen.findByRole("button", { name: /Expand Alpha Mod/i });
    fireEvent.click(expandBtn);

    const inspectDiffBtn = screen.getByRole("button", { name: /Inspect Diff/i });
    fireEvent.click(inspectDiffBtn);

    await screen.findByRole("dialog", { name: /Overlap Diff/i });
    expect(
      screen.getByText("Vanilla: common/buildings/00_buildings.txt"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Mod: common/buildings/zz_alpha.txt"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Could not isolate object/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Truncated for display: old vanilla file, mod file, unified diff output/i),
    ).toBeInTheDocument();
  });

  it("invokes deep-link callbacks for Script Docs and Error Log", async () => {
    const onJumpToScriptDocs = vi.fn();
    const onJumpToErrorLog = vi.fn();
    vi.mocked(api.getGameUpdate).mockResolvedValue(makeScannedResponse());

    render(
      <GameUpdatePanel
        activePlaysetSlug="main"
        onInspectMod={vi.fn()}
        onJumpToScriptDocs={onJumpToScriptDocs}
        onJumpToErrorLog={onJumpToErrorLog}
      />,
    );

    const scriptDocBtn = await screen.findByRole("button", { name: "4" });
    fireEvent.click(scriptDocBtn);
    expect(onJumpToScriptDocs).toHaveBeenCalledWith("mod/alpha.mod");

    const errorLogBtn = screen.getByRole("button", { name: "2 / 5" });
    fireEvent.click(errorLogBtn);
    expect(onJumpToErrorLog).toHaveBeenCalledWith("mod/alpha.mod");
  });

  it("polls while vanilla_snapshot_capturing is true and stops when false", async () => {
    vi.useFakeTimers();
    vi.mocked(api.getGameUpdate)
      .mockResolvedValueOnce(
        makeResponse({ vanilla_snapshot_capturing: true }),
      )
      .mockResolvedValueOnce(
        makeResponse({ vanilla_snapshot_capturing: false }),
      );

    render(
      <GameUpdatePanel
        activePlaysetSlug="main"
        onInspectMod={vi.fn()}
        onJumpToScriptDocs={vi.fn()}
        onJumpToErrorLog={vi.fn()}
      />,
    );

    await act(async () => {
      await Promise.resolve();
    });
    expect(api.getGameUpdate).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(api.getGameUpdate).toHaveBeenCalledTimes(2);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000);
    });
    expect(api.getGameUpdate).toHaveBeenCalledTimes(2);
  });

  it("warns and disables scan when From and To snapshots are identical, and warns when reversed", async () => {
    vi.mocked(api.getGameUpdate).mockResolvedValue(makeResponse());

    render(
      <GameUpdatePanel
        activePlaysetSlug="main"
        onInspectMod={vi.fn()}
        onJumpToScriptDocs={vi.fn()}
        onJumpToErrorLog={vi.fn()}
      />,
    );

    const fromSelect = await screen.findByLabelText("From (Old Vanilla)");
    const toSelect = screen.getByLabelText("To (New Vanilla)");
    const scanBtn = screen.getByRole("button", { name: /Run Game Update Scan/i });
    // The selects render before the snapshot list loads; wait for it so the change events stick.
    await waitFor(() => expect(fromSelect).not.toBeDisabled());

    // Identical snapshots -> warning + disabled scan
    fireEvent.change(fromSelect, { target: { value: "4.6.2-200" } });
    expect(
      screen.getByText(/must be different to compare game versions/i),
    ).toBeInTheDocument();
    expect(scanBtn).toBeDisabled();

    // Reversed snapshots (old > new) -> warning, scan enabled
    fireEvent.change(toSelect, { target: { value: "4.5.0-100" } });
    expect(
      screen.getByText(/added\/removed labels will be inverted/i),
    ).toBeInTheDocument();
    expect(scanBtn).not.toBeDisabled();
  });

  it("updates From and To to new defaults when a second snapshot arrives before user selection", async () => {
    vi.useFakeTimers();
    vi.mocked(api.getGameUpdate)
      .mockResolvedValueOnce(
        makeResponse({
          vanilla_snapshot_capturing: true,
          snapshots: [makeSnapshot("4.5.0-100", false)],
          default_old_snapshot_id: null,
          default_new_snapshot_id: "4.5.0-100",
        }),
      )
      .mockResolvedValueOnce(
        makeResponse({
          vanilla_snapshot_capturing: false,
          snapshots: [makeSnapshot("4.6.2-200", true), makeSnapshot("4.5.0-100", false)],
          default_old_snapshot_id: "4.5.0-100",
          default_new_snapshot_id: "4.6.2-200",
        }),
      );

    render(
      <GameUpdatePanel
        activePlaysetSlug="main"
        onInspectMod={vi.fn()}
        onJumpToScriptDocs={vi.fn()}
        onJumpToErrorLog={vi.fn()}
      />,
    );

    await act(async () => {
      await Promise.resolve();
    });
    expect(screen.getByLabelText("To (New Vanilla)")).toHaveValue("4.5.0-100");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(screen.getByLabelText("From (Old Vanilla)")).toHaveValue("4.5.0-100");
    expect(screen.getByLabelText("To (New Vanilla)")).toHaveValue("4.6.2-200");
  });

  it("renders object_change badge instead of vanilla_change for removed object in modified file", async () => {
    const scanned = makeScannedResponse();
    if (scanned.report) {
      scanned.report.overlap.items[0] = {
        ...scanned.report.overlap.items[0],
        vanilla_change: "modified",
        object_change: "removed",
      };
    }
    vi.mocked(api.getGameUpdate).mockResolvedValue(scanned);

    render(
      <GameUpdatePanel
        activePlaysetSlug="main"
        onInspectMod={vi.fn()}
        onJumpToScriptDocs={vi.fn()}
        onJumpToErrorLog={vi.fn()}
      />,
    );

    const expandBtn = await screen.findByRole("button", { name: /Expand Alpha Mod/i });
    fireEvent.click(expandBtn);

    expect(screen.getByText("removed")).toBeInTheDocument();
    expect(screen.queryByText("modified")).not.toBeInTheDocument();
  });
});
