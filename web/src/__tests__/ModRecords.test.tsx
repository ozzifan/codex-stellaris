import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { api, ApiError } from "../api/client";
import type {
  ModRecordDto,
  ModSummary,
  PlaysetDetail,
  RelativeReorderResponse,
  WhatIfReport,
} from "../api/types";
import { IndexingProgressCard } from "../components/IndexingProgressCard";
import { ModInspectorDrawer } from "../components/ModInspectorDrawer";
import { PlaysetHistoryModal } from "../components/PlaysetHistoryModal";
import { CompareSourcePane } from "../components/compare/CompareSourcePane";
import { ReorderPreviewModal } from "../components/conflicts/ReorderPreviewModal";
import { formatPairOutcomeToast } from "../utils/modRecords";
import { computeStageComparison } from "../utils/playsetStaging";
import { LoadOrderView } from "../views/LoadOrderView";
import { PatchBuilderView } from "../views/PatchBuilderView";
import { ValidateView } from "../views/ValidateView";

vi.mock("../api/client", () => {
  class MockApiError extends Error {
    status: number;
    detail: string;
    blockingRelpath: string | null;
    preview: Record<string, unknown> | null;

    constructor(
      status: number,
      detail: string,
      blockingRelpath: string | null = null,
      preview: Record<string, unknown> | null = null,
    ) {
      super(detail);
      this.name = "ApiError";
      this.status = status;
      this.detail = detail;
      this.blockingRelpath = blockingRelpath;
      this.preview = preview;
    }
  }

  return {
    ApiError: MockApiError,
    api: {
      getStatus: vi.fn(),
      getParadoxStatus: vi.fn(),
      listPlaysets: vi.fn(),
      getPlayset: vi.fn(),
      listMods: vi.fn(),
      getModDetail: vi.fn(),
      listPatches: vi.fn(),
      getPatch: vi.fn(),
      getPatchesHistory: vi.fn(),
      listExternalPatches: vi.fn().mockResolvedValue({ tracked: [], eligible_mods: [] }),
      getPinSourcesPreview: vi.fn(),
      pinPatchSources: vi.fn(),
      getNativeUpstreamDiff: vi.fn(),
      createExternalPatch: vi.fn(),
      pinExternalPatch: vi.fn(),
      getExternalUpstreamDiff: vi.fn(),
      deleteExternalPatch: vi.fn(),
      resetExternalPatches: vi.fn(),
      deployPatch: vi.fn(),
      fetchValidateBaseline: vi.fn(),
      listConflicts: vi.fn(),
      runWhatIfSimulation: vi.fn(),
      createPlayset: vi.fn(),
      activatePlayset: vi.fn(),
      updatePlayset: vi.fn(),
      reorderPlaysetRelative: vi.fn(),
      listPlaysetSnapshots: vi.fn(),
      getModRecords: vi.fn(),
      getModSuggestions: vi.fn(),
      dismissModSuggestion: vi.fn(),
      refreshSteam: vi.fn(),
      createModLink: vi.fn(),
      deleteModLink: vi.fn(),
      markModLinkChecked: vi.fn(),
      markUpstreamChecked: vi.fn(),
      updateModNotes: vi.fn(),
      forkMod: vi.fn(),
      getModFiles: vi.fn(),
      createPatchEntryFromMod: vi.fn(),
    },
  };
});

function makeMod(registry_id: string, name: string): ModSummary {
  return {
    registry_id,
    name,
    supported_version: "v4.5.*",
    version_status: "compatible",
    remote_file_id: null,
    tags: [],
    picture: null,
    version: "1.0",
    path: `/mods/${name}`,
    archive: null,
    is_archive: false,
    replace_path: [],
    dependencies: [],
    parse_warnings: [],
    steam: null,
    is_outdated: false,
    win_count: 0,
    loss_count: 0,
  };
}

const MOD_A = makeMod("mod/a.mod", "Mod A");
const MOD_B = makeMod("mod/b.mod", "Mod B");

const TWO_MOD_PLAYSET: PlaysetDetail = {
  slug: "main",
  name: "Main",
  source: "manual",
  updated_at: "2026-12-23T00:00:00Z",
  items: [
    {
      type: "mod",
      registry_id: "mod/a.mod",
      enabled: true,
      note: "",
      id: null,
      title: null,
      collapsed: false,
      color: null,
    },
    {
      type: "mod",
      registry_id: "mod/b.mod",
      enabled: true,
      note: "",
      id: null,
      title: null,
      collapsed: false,
      color: null,
    },
  ],
};

function makeRecord(registry_id: string, overrides: Partial<ModRecordDto> = {}): ModRecordDto {
  return {
    registry_id,
    notes: "",
    load_after: [],
    load_before: [],
    check_again_count: 0,
    in_cycle: false,
    ...overrides,
  };
}

function makeReorderPreview(
  overrides: Partial<RelativeReorderResponse> = {},
): RelativeReorderResponse {
  return {
    applied: false,
    slug: "main",
    moved: "mod/a.mod",
    moved_name: "Mod A",
    relation: "after",
    target: "mod/b.mod",
    target_name: "Mod B",
    snapshot_id: null,
    pair_conflicts_flipped: 1,
    collateral_file_winner_changes: 0,
    collateral_file_samples: [],
    collateral_object_winner_changes: 0,
    resurfaced_accepted_conflicts: 0,
    new_late_dependencies: [],
    replace_path_crossings: 0,
    invalidates_caches: true,
    ...overrides,
  };
}

describe("Mod Records UI (Phase 4)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.history.replaceState({}, "", "/");
    vi.mocked(api.getParadoxStatus).mockResolvedValue({
      stellaris_running: false,
      launcher_running: false,
      blocked_apply: false,
    });
    vi.mocked(api.getStatus).mockResolvedValue({
      paths: {
        game_dir: "/game",
        user_dir: "/user",
        workshop_dir: "/ws",
        appworkshop_acf: null,
        errors: [],
      },
      game_version: {
        version: "4.5.4",
        raw_version: "v4.5.4",
        mods_compatibility_version: "4.5",
      },
      active_playset_slug: "main",
      active_playset_name: "Main",
      has_unapplied_changes: false,
      active_mods: 2,
      total_mods: 2,
      layer_count: 3,
      file_count: 5,
      object_count: 10,
      mod_conflicts: 0,
      vanilla_overrides: 0,
      vanilla_wins: 0,
      additive_merges: 0,
      duplicate_ok: 0,
      parse_warnings: [],
      indexing: {
        state: "ready",
        phase: "ready",
        completed_layers: 2,
        total_layers: 2,
        current_layer_name: "",
        elapsed_ms: 10,
        error: null,
      },
    });
    vi.mocked(api.listPlaysets).mockResolvedValue({
      active_slug: "main",
      playsets: [
        {
          slug: "main",
          name: "Main",
          source: "manual",
          updated_at: "2026-12-23T00:00:00Z",
          mod_count: 2,
          enabled_count: 2,
        },
      ],
    });
    vi.mocked(api.getPlayset).mockResolvedValue(TWO_MOD_PLAYSET);
    vi.mocked(api.listMods).mockResolvedValue({ mods: [MOD_A, MOD_B] });
    vi.mocked(api.getModDetail).mockImplementation((id) =>
      Promise.resolve(id === "mod/a.mod" ? MOD_A : MOD_B),
    );
    vi.mocked(api.listPatches).mockResolvedValue({ patches: [] });
    vi.mocked(api.fetchValidateBaseline).mockResolvedValue({
      summary: { errors: 0, warnings: 0, infos: 0, total_findings: 0, health_score: 100 },
      counts_by_code: {},
      findings: [],
      error_log_mtime: null,
    });
    vi.mocked(api.getModRecords).mockResolvedValue({ records: {}, warnings: [] });
    vi.mocked(api.getModSuggestions).mockResolvedValue({
      mods: {},
      total_suggestions: 0,
      warnings: [],
    });
  });

  it("LoadOrderView supports pick mode, source no-op, Escape with context menu open, and badge click", async () => {
    const onInspectMod = vi.fn();
    const onNotify = vi.fn();
    const onModRecordsChanged = vi.fn();
    const onRefreshAll = vi.fn().mockResolvedValue(undefined);

    vi.mocked(api.createModLink).mockResolvedValue({
      records: {},
      warnings: [],
      link_moves: [],
      playset_updated: true,
      pair_outcome: {
        both_enabled: true,
        moved: true,
        total: 3,
        a_wins: 2,
        b_wins_needs_patch: 1,
        other_wins: 0,
        winners_changed: 1,
      },
    });

    const recordA = makeRecord("mod/a.mod", {
      load_after: [
        {
          target: "mod/b.mod",
          target_name: "Mod B",
          source: "user",
          quote: "",
          mod_updated: null,
          target_updated: null,
          mod_updated_changed: false,
          target_updated_changed: false,
          check_again: true,
          in_cycle: false,
        },
      ],
      check_again_count: 1,
    });

    const { rerender } = render(
      <LoadOrderView
        playset={TWO_MOD_PLAYSET}
        mods={[MOD_A, MOD_B]}
        busyAction={null}
        modRecords={{ "mod/a.mod": recordA }}
        onModRecordsChanged={onModRecordsChanged}
        onRefreshAll={onRefreshAll}
        onUpdateItems={async () => {}}
        onOpenImport={() => {}}
        onRefreshSteam={async () => {}}
        onInspectMod={onInspectMod}
        onNotify={onNotify}
      />,
    );

    // Badge opens inspector without entering pick mode
    fireEvent.click(screen.getByText("After Mod B"));
    expect(onInspectMod).toHaveBeenCalledWith("mod/a.mod");

    // Enter pick mode from row button
    fireEvent.click(screen.getAllByTitle("Always load after...")[0]);
    expect(
      screen.getByText(/Click the mod that Mod A should always load after/i),
    ).toBeInTheDocument();

    // Source row click is a no-op
    fireEvent.click(screen.getByText("Mod A"));
    expect(api.createModLink).not.toHaveBeenCalled();

    // Open context menu while picking; Escape should close menu only, not cancel pick mode
    fireEvent.contextMenu(screen.getByText("Mod B"));
    expect(screen.getByRole("menu")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(
      screen.getByText(/Click the mod that Mod A should always load after/i),
    ).toBeInTheDocument();

    // Clicking target submits createModLink and shows pairwise outcome toast
    fireEvent.click(screen.getByText("Mod B"));
    await waitFor(() => {
      expect(api.createModLink).toHaveBeenCalledWith("mod/a.mod", "mod/b.mod");
    });
    expect(onModRecordsChanged).toHaveBeenCalled();
    expect(onRefreshAll).toHaveBeenCalled();
    expect(onNotify).toHaveBeenCalledWith(
      "ok",
      expect.stringContaining("Mod A now wins 2 of 3 conflict(s) with Mod B."),
    );

    // Playset switch clears pick mode
    fireEvent.click(screen.getAllByTitle("Always load after...")[0]);
    expect(
      screen.getByText(/Click the mod that Mod A should always load after/i),
    ).toBeInTheDocument();
    rerender(
      <LoadOrderView
        playset={{ ...TWO_MOD_PLAYSET, slug: "other" }}
        mods={[MOD_A, MOD_B]}
        busyAction={null}
        modRecords={{ "mod/a.mod": recordA }}
        onUpdateItems={async () => {}}
        onOpenImport={() => {}}
        onRefreshSteam={async () => {}}
        onInspectMod={onInspectMod}
        onNotify={onNotify}
      />,
    );
    expect(
      screen.queryByText(/Click the mod that Mod A should always load after/i),
    ).not.toBeInTheDocument();
  });

  it("App shows Remove link for 1 link and Manage links for 2+ links on direct violation", async () => {
    const recOne = makeRecord("mod/a.mod", {
      load_after: [
        {
          target: "mod/b.mod",
          target_name: "Mod B",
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
    });
    vi.mocked(api.getModRecords).mockResolvedValue({
      records: { "mod/a.mod": recOne },
      warnings: [],
    });
    vi.mocked(api.updatePlayset).mockResolvedValue({
      ...TWO_MOD_PLAYSET,
      link_moves: [
        {
          registry_id: "mod/a.mod",
          mod_name: "Mod A",
          anchor_registry_id: "mod/b.mod",
          anchor_mod_name: "Mod B",
          from_pos: 1,
          to_pos: 2,
        },
      ],
    });
    vi.mocked(api.deleteModLink).mockResolvedValue({
      removed: true,
      records: {},
      warnings: [],
    });

    const { unmount } = render(<App />);
    await screen.findByText("Mod A");
    fireEvent.click(screen.getAllByTitle("Move Down")[0]);
    const removeBtn = await screen.findByRole("button", { name: "Remove link" });
    fireEvent.click(removeBtn);
    await waitFor(() => {
      expect(api.deleteModLink).toHaveBeenCalledWith("mod/a.mod", "mod/b.mod");
    });
    await screen.findByText(/Removed link: Mod A after Mod B/i);
    unmount();

    // 2+ links -> Manage links opens ModInspectorDrawer
    const recTwo = makeRecord("mod/a.mod", {
      load_after: [
        recOne.load_after[0],
        {
          ...recOne.load_after[0],
          target: "mod/c.mod",
          target_name: "Mod C",
        },
      ],
    });
    vi.mocked(api.getModRecords).mockResolvedValue({
      records: { "mod/a.mod": recTwo },
      warnings: [],
    });
    render(<App />);
    await screen.findByText("Mod A");
    fireEvent.click(screen.getAllByTitle("Move Down")[0]);
    const manageBtn = await screen.findByRole("button", { name: "Manage links" });
    fireEvent.click(manageBtn);
    await screen.findByText("Mod Record & Load-After Links");
  });

  it("App keeps working when getModRecords returns 503 and surfaces activate link_moves", async () => {
    vi.mocked(api.getModRecords).mockRejectedValue(new ApiError(503, "locked"));
    render(<App />);
    await screen.findByText("Mod A");
    await screen.findByText(/Mod records unavailable, links not enforced: locked/i);
  });

  it("ModInspectorDrawer keeps editable Mod Record above uninstalled branch and preserves unsaved notes", async () => {
    const rec = makeRecord("mod/missing.mod", {
      notes: "Original note",
      load_after: [
        {
          target: "mod/b.mod",
          target_name: "Mod B",
          source: "patch",
          quote: "",
          mod_updated: null,
          target_updated: 100,
          mod_updated_changed: false,
          target_updated_changed: true,
          check_again: true,
          in_cycle: false,
        },
      ],
    });
    vi.mocked(api.getModDetail).mockRejectedValue(new ApiError(404, "not found"));
    vi.mocked(api.markModLinkChecked).mockResolvedValue({
      records: {
        "mod/missing.mod": makeRecord("mod/missing.mod", {
          notes: "Original note",
          load_after: [{ ...rec.load_after[0], check_again: false }],
        }),
      },
      warnings: [],
    });

    const onModRecordsChanged = vi.fn();
    const { rerender } = render(
      <ModInspectorDrawer
        registryId="mod/missing.mod"
        fallbackMod={null}
        allMods={[MOD_A, MOD_B]}
        modRecord={rec}
        onModRecordsChanged={onModRecordsChanged}
        onClose={() => {}}
        onViewConflicts={() => {}}
      />,
    );

    const textarea = screen.getByLabelText("Notes") as HTMLTextAreaElement;
    fireEvent.change(textarea, { target: { value: "Unsaved edit" } });
    fireEvent.click(screen.getByRole("button", { name: "Mark checked" }));
    await waitFor(() => {
      expect(api.markModLinkChecked).toHaveBeenCalledWith("mod/missing.mod", "mod/b.mod");
    });

    // Server returns same notes string -> unsaved draft stays intact
    rerender(
      <ModInspectorDrawer
        registryId="mod/missing.mod"
        fallbackMod={null}
        allMods={[MOD_A, MOD_B]}
        modRecord={makeRecord("mod/missing.mod", {
          notes: "Original note",
          load_after: [{ ...rec.load_after[0], check_again: false }],
        })}
        onModRecordsChanged={onModRecordsChanged}
        onClose={() => {}}
        onViewConflicts={() => {}}
      />,
    );
    expect((screen.getByLabelText("Notes") as HTMLTextAreaElement).value).toBe("Unsaved edit");
  });

  it("ReorderPreviewModal disables Apply on undone_by_link and distinguishes link-refused 409", async () => {
    vi.mocked(api.reorderPlaysetRelative).mockResolvedValueOnce(
      makeReorderPreview({
        undone_by_link: true,
        undone_by_link_detail: "Mod A is linked after Mod B.",
      }),
    );

    const conflict = {
      conflict_id: "c1",
      tier: "file" as const,
      scope: "mod_conflict" as const,
      rule: "LOAD_ORDER",
      category: "common/buildings",
      key: "common/buildings/00.txt",
      resolution_reason: "",
      identical: false,
      winner_layer: 2,
      losing_layers: [1],
      timeline: [],
    };
    const winner = {
      layer_index: 2,
      mod_name: "Mod B",
      registry_id: "mod/b.mod",
      relpath: "common/buildings/00.txt",
      start_line: null,
      end_line: null,
      status: "winner" as const,
      normalized_hash: null,
    };
    const loser = { ...winner, layer_index: 1, mod_name: "Mod A", registry_id: "mod/a.mod", status: "overridden" as const };

    const { unmount } = render(
      <ReorderPreviewModal
        conflict={conflict}
        activePlaysetSlug="main"
        winner={winner}
        eligibleLosers={[loser]}
        onClose={() => {}}
        onApplied={() => {}}
      />,
    );
    await screen.findByText("Mod A is linked after Mod B.");
    expect(screen.getByRole("button", { name: "Apply Load-Order Move" })).toBeDisabled();
    unmount();

    // 409 with preview.undone_by_link displays err.detail directly and disables Apply
    vi.mocked(api.reorderPlaysetRelative)
      .mockResolvedValueOnce(makeReorderPreview())
      .mockRejectedValueOnce(
        new ApiError(409, "Link blocked at apply", null, { undone_by_link: true }),
      );
    render(
      <ReorderPreviewModal
        conflict={conflict}
        activePlaysetSlug="main"
        winner={winner}
        eligibleLosers={[loser]}
        onClose={() => {}}
        onApplied={() => {}}
      />,
    );
    const applyBtn = await screen.findByRole("button", { name: "Apply Load-Order Move" });
    await waitFor(() => expect(applyBtn).not.toBeDisabled());
    fireEvent.click(applyBtn);
    await screen.findByText("Link blocked at apply");
    expect(applyBtn).toBeDisabled();
  });

  it("ValidateView displays What-If link_moves notice", async () => {
    const report: WhatIfReport = {
      summary: {
        baseline_mod_conflicts: 1,
        simulated_mod_conflicts: 1,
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
      simulated_enabled_order: ["mod/b.mod", "mod/a.mod"],
      link_moves: [
        {
          registry_id: "mod/a.mod",
          mod_name: "Mod A",
          anchor_registry_id: "mod/b.mod",
          anchor_mod_name: "Mod B",
          from_pos: 1,
          to_pos: 2,
        },
      ],
    };
    vi.mocked(api.runWhatIfSimulation).mockResolvedValue(report);

    render(
      <ValidateView
        activePlayset={TWO_MOD_PLAYSET}
        mods={[MOD_A, MOD_B]}
        baselineReport={null}
        baselineLoading={false}
        busyAction={null}
        onRefreshBaseline={() => {}}
        onInspectMod={() => {}}
        onJumpToConflicts={() => {}}
        onJumpToPatchBuilder={() => {}}
        onRefreshSteam={async () => {}}
        onApplySimulatedOrder={async () => true}
        subTab="whatif"
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Run Simulation/i }));
    await screen.findByText(/Linked mod\(s\) moved automatically in this simulation/i);
    expect(screen.getByText(/Mod A below Mod B/)).toBeInTheDocument();
  });

  it.each([
    ["switching the active playset", { slug: "other" }],
    ["changing the playset", { updated_at: "2026-12-24T00:00:00Z" }],
  ])("ValidateView drops a simulation after %s (SC-501)", async (_label, change) => {
    const report: WhatIfReport = {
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
      simulated_enabled_order: ["mod/a.mod"],
    };
    vi.mocked(api.runWhatIfSimulation).mockResolvedValue(report);
    const view = (playset: PlaysetDetail) => (
      <ValidateView
        activePlayset={playset}
        mods={[MOD_A, MOD_B]}
        baselineReport={null}
        baselineLoading={false}
        busyAction={null}
        onRefreshBaseline={() => {}}
        onInspectMod={() => {}}
        onJumpToConflicts={() => {}}
        onJumpToPatchBuilder={() => {}}
        onRefreshSteam={async () => {}}
        onApplySimulatedOrder={async () => true}
        subTab="whatif"
      />
    );
    const { rerender } = render(view(TWO_MOD_PLAYSET));
    fireEvent.click(screen.getByRole("button", { name: /Run Simulation/i }));
    await screen.findByRole("button", { name: /Apply Simulation to Playset/i });

    // A plain refresh of the same playset keeps the result.
    rerender(view({ ...TWO_MOD_PLAYSET }));
    expect(screen.getByRole("button", { name: /Apply Simulation to Playset/i })).toBeInTheDocument();

    rerender(view({ ...TWO_MOD_PLAYSET, ...change }));
    expect(screen.queryByRole("button", { name: /Apply Simulation to Playset/i })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /Run Simulation/i }));
    await screen.findByRole("button", { name: /Apply Simulation to Playset/i });
  });

  it("PatchBuilderView appends link_moves summary to deploy toast", async () => {
    const onToast = vi.fn();
    vi.mocked(api.getPatch).mockResolvedValue({
      meta: {
        slug: "p1",
        name: "Patch 1",
        description: "",
        supported_version: "v4.5.*",
        tags: [],
        created_at: "",
        updated_at: "",
      },
      entries: [],
      files: [],
      latest_sha: "abc",
      last_deployed_sha: null,
      deployed: false,
      needs_deploy: true,
      registry_id: "mod/codex_patch_p1.mod",
    });
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] });
    vi.mocked(api.deployPatch).mockResolvedValue({
      deployed: true,
      slug: "p1",
      registry_id: "mod/codex_patch_p1.mod",
      target_dir: "/user/mod/codex_patch_p1",
      mod_file: "/user/mod/codex_patch_p1.mod",
      last_deployed_sha: "abc",
      last_deployed_at: "2026-12-23T00:00:00Z",
      link_moves: [
        {
          registry_id: "mod/a.mod",
          mod_name: "Mod A",
          anchor_registry_id: "mod/b.mod",
          anchor_mod_name: "Mod B",
          from_pos: 1,
          to_pos: 2,
        },
      ],
    });

    render(
      <PatchBuilderView
        patches={[
          {
            slug: "p1",
            name: "Patch 1",
            description: "",
            supported_version: "v4.5.*",
            tags: [],
            entry_count: 0,
            latest_sha: "abc",
            last_deployed_sha: null,
            deployed: false,
            needs_deploy: true,
            registry_id: "mod/codex_patch_p1.mod",
          },
        ]}
        enabledModIds={new Set()}
        activePlaysetSlug="default"
        paradoxStatus={null}
        onRefresh={async () => {}}
        onToast={onToast}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /^Deploy$/i }));
    await waitFor(() => {
      expect(onToast).toHaveBeenCalledWith(
        "ok",
        expect.stringContaining("Moved Mod A below Mod B (linked)"),
      );
    });
  });

  it("PlaysetHistoryModal renders pre_enforce_links badge label", async () => {
    vi.mocked(api.listPlaysetSnapshots).mockResolvedValue({
      slug: "main",
      snapshots: [
        {
          snapshot_id: "snap-1",
          slug: "main",
          name: "Main",
          created_at: "2026-12-23T00:00:00Z",
          reason: "pre_enforce_links",
          label: "Before link enforcement",
          mod_count: 2,
          enabled_count: 2,
          items: [],
        },
      ],
    });

    render(
      <PlaysetHistoryModal
        open={true}
        playsetSlug="main"
        playsetName="Main"
        onClose={() => {}}
        onRestored={() => {}}
        onCompareSnapshot={() => {}}
      />,
    );
    await screen.findByText("Pre-Link Enforce");
  });

  it("LoadOrderView renders tip chips only when suggestion_count > 0 and clicking opens inspector", () => {
    const onInspectMod = vi.fn();
    render(
      <LoadOrderView
        playset={TWO_MOD_PLAYSET}
        mods={[MOD_A, MOD_B]}
        busyAction={null}
        modRecords={{}}
        modSuggestions={{
          "mod/a.mod": {
            registry_id: "mod/a.mod",
            suggestions: [
              {
                mod_registry_id: "mod/a.mod",
                mod_name: "Mod A",
                target_registry_id: "mod/b.mod",
                target_name: "Mod B",
                source_mod_id: "mod/a.mod",
                source_mod_name: "Mod A",
                quote: "Load Mod A after Mod B.",
                kind: "sentence",
              },
            ],
            conflicts: [],
            advice: [],
            suggestion_count: 1,
          },
          "mod/b.mod": {
            registry_id: "mod/b.mod",
            suggestions: [],
            conflicts: [
              {
                mod_registry_id: "mod/b.mod",
                mod_name: "Mod B",
                target_registry_id: "mod/a.mod",
                target_name: "Mod A",
                source_mod_id: "mod/b.mod",
                source_mod_name: "Mod B",
                quote: "Put Mod B below Mod A.",
                kind: "sentence",
                conflict_cycle: ["mod/b.mod", "mod/a.mod", "mod/b.mod"],
                conflict_cycle_names: ["Mod B", "Mod A", "Mod B"],
              },
            ],
            advice: [
              {
                source_mod_id: "mod/b.mod",
                source_mod_name: "Mod B",
                quote: "Place last in the load order.",
              },
            ],
            suggestion_count: 0,
          },
        }}
        onUpdateItems={async () => {}}
        onOpenImport={() => {}}
        onRefreshSteam={async () => {}}
        onInspectMod={onInspectMod}
      />,
    );

    const chip = screen.getByRole("button", { name: "1 tip" });
    expect(chip).toHaveAttribute(
      "title",
      "Steam description load-order suggestion(s) — click to review",
    );
    expect(screen.queryByRole("button", { name: /0 tips/i })).not.toBeInTheDocument();

    fireEvent.click(chip);
    expect(onInspectMod).toHaveBeenCalledWith("mod/a.mod");
  });

  it("LoadOrderView pluralizes tip chip for multiple suggestions", () => {
    render(
      <LoadOrderView
        playset={TWO_MOD_PLAYSET}
        mods={[MOD_A, MOD_B]}
        busyAction={null}
        modRecords={{}}
        modSuggestions={{
          "mod/a.mod": {
            registry_id: "mod/a.mod",
            suggestions: [],
            conflicts: [],
            advice: [],
            suggestion_count: 2,
          },
        }}
        onUpdateItems={async () => {}}
        onOpenImport={() => {}}
        onRefreshSteam={async () => {}}
        onInspectMod={() => {}}
      />,
    );
    expect(screen.getByRole("button", { name: "2 tips" })).toBeInTheDocument();
  });

  it("ModInspectorDrawer accepts suggestions with source/quote, refreshes, and includes res.warning in toast", async () => {
    const onModRecordsChanged = vi.fn();
    const onRefreshAll = vi.fn().mockResolvedValue(undefined);
    const onNotify = vi.fn();

    vi.mocked(api.getModDetail).mockResolvedValue(MOD_A);
    vi.mocked(api.createModLink).mockResolvedValue({
      records: { "mod/a.mod": makeRecord("mod/a.mod") },
      warnings: [],
      link_moves: [],
      playset_updated: true,
      pair_outcome: {
        both_enabled: true,
        moved: true,
        total: 2,
        a_wins: 2,
        b_wins_needs_patch: 0,
        other_wins: 0,
        winners_changed: 2,
      },
      warning: "Playset reloaded with note",
    });

    render(
      <ModInspectorDrawer
        registryId="mod/a.mod"
        fallbackMod={MOD_A}
        allMods={[MOD_A, MOD_B]}
        modRecord={makeRecord("mod/a.mod")}
        modSuggestions={{
          registry_id: "mod/a.mod",
          suggestions: [
            {
              mod_registry_id: "mod/a.mod",
              mod_name: "Mod A",
              target_registry_id: "mod/b.mod",
              target_name: "Mod B",
              source_mod_id: "mod/a.mod",
              source_mod_name: "Mod A",
              quote: "Load Mod A after Mod B.",
              kind: "sentence",
            },
          ],
          conflicts: [],
          advice: [],
          suggestion_count: 1,
        }}
        onModRecordsChanged={onModRecordsChanged}
        onRefreshAll={onRefreshAll}
        onClose={() => {}}
        onViewConflicts={() => {}}
        onNotify={onNotify}
      />,
    );

    expect(screen.getByText("Always load after Mod B")).toBeInTheDocument();
    expect(screen.getByText("Load Mod A after Mod B.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Accept$/i }));

    await waitFor(() => {
      expect(api.createModLink).toHaveBeenCalledWith("mod/a.mod", "mod/b.mod", {
        source: "steam",
        quote: "Load Mod A after Mod B.",
      });
    });
    expect(onModRecordsChanged).toHaveBeenCalledTimes(1);
    expect(onRefreshAll).toHaveBeenCalledTimes(1);
    expect(onNotify).toHaveBeenCalledWith(
      "ok",
      expect.stringContaining("(Playset reloaded with note)"),
    );
  });

  it("ModInspectorDrawer rejects suggestions, renders conflict cycle with Dismiss only, and escapes advice HTML", async () => {
    const onModRecordsChanged = vi.fn();
    vi.mocked(api.getModDetail).mockResolvedValue(MOD_A);
    vi.mocked(api.dismissModSuggestion).mockResolvedValue({
      records: { "mod/a.mod": makeRecord("mod/a.mod") },
      warnings: [],
    });

    render(
      <ModInspectorDrawer
        registryId="mod/a.mod"
        fallbackMod={MOD_A}
        allMods={[MOD_A, MOD_B]}
        modRecord={makeRecord("mod/a.mod")}
        modSuggestions={{
          registry_id: "mod/a.mod",
          suggestions: [
            {
              mod_registry_id: "mod/a.mod",
              mod_name: "Mod A",
              target_registry_id: "mod/b.mod",
              target_name: "Mod B",
              source_mod_id: "mod/a.mod",
              source_mod_name: "Mod A",
              quote: "Load A after B.",
              kind: "sentence",
            },
          ],
          conflicts: [
            {
              mod_registry_id: "mod/a.mod",
              mod_name: "Mod A",
              target_registry_id: "mod/c.mod",
              target_name: "Mod C",
              source_mod_id: "mod/c.mod",
              source_mod_name: "Mod C",
              quote: "Conflicting quote.",
              kind: "sentence",
              conflict_cycle: ["mod/a.mod", "mod/c.mod", "mod/a.mod"],
              conflict_cycle_names: ["Mod A", "Mod C", "Mod A"],
            },
          ],
          advice: [
            {
              source_mod_id: "mod/a.mod",
              source_mod_name: "Mod A",
              quote: "Place last <script>alert(1)</script> in load order.",
            },
          ],
          suggestion_count: 1,
        }}
        onModRecordsChanged={onModRecordsChanged}
        onClose={() => {}}
        onViewConflicts={() => {}}
      />,
    );

    expect(
      screen.getByText("Conflicts with existing links: Mod A → Mod C → Mod A"),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /^Accept$/i })).toHaveLength(1);
    expect(
      screen.getByText("Place last <script>alert(1)</script> in load order."),
    ).toBeInTheDocument();
    expect(document.querySelector("script")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /^Reject$/i }));
    await waitFor(() => {
      expect(api.dismissModSuggestion).toHaveBeenCalledWith("mod/a.mod", "mod/b.mod");
    });

    fireEvent.click(screen.getByRole("button", { name: /^Dismiss$/i }));
    await waitFor(() => {
      expect(api.dismissModSuggestion).toHaveBeenCalledWith("mod/a.mod", "mod/c.mod");
    });
    expect(onModRecordsChanged).toHaveBeenCalledTimes(2);
  });

  it("ModInspectorDrawer shows inline error on failed Accept or Reject without calling onModRecordsChanged", async () => {
    const onModRecordsChanged = vi.fn();
    vi.mocked(api.getModDetail).mockResolvedValue(MOD_A);
    vi.mocked(api.createModLink).mockRejectedValueOnce(new ApiError(409, "Would create a cycle"));
    vi.mocked(api.dismissModSuggestion).mockRejectedValueOnce(new ApiError(503, "Store unavailable"));

    render(
      <ModInspectorDrawer
        registryId="mod/a.mod"
        fallbackMod={MOD_A}
        allMods={[MOD_A, MOD_B]}
        modRecord={makeRecord("mod/a.mod")}
        modSuggestions={{
          registry_id: "mod/a.mod",
          suggestions: [
            {
              mod_registry_id: "mod/a.mod",
              mod_name: "Mod A",
              target_registry_id: "mod/b.mod",
              target_name: "Mod B",
              source_mod_id: "mod/a.mod",
              source_mod_name: "Mod A",
              quote: "Load A after B.",
              kind: "sentence",
            },
          ],
          conflicts: [],
          advice: [],
          suggestion_count: 1,
        }}
        onModRecordsChanged={onModRecordsChanged}
        onClose={() => {}}
        onViewConflicts={() => {}}
      />,
    );

    const acceptBtn = screen.getByRole("button", { name: /^Accept$/i });
    const rejectBtn = screen.getByRole("button", { name: /^Reject$/i });

    fireEvent.click(acceptBtn);
    expect(await screen.findByText("Would create a cycle")).toBeInTheDocument();
    expect(onModRecordsChanged).not.toHaveBeenCalled();
    expect(acceptBtn).not.toBeDisabled();
    expect(rejectBtn).not.toBeDisabled();

    fireEvent.click(rejectBtn);
    expect(await screen.findByText("Store unavailable")).toBeInTheDocument();
    expect(onModRecordsChanged).not.toHaveBeenCalled();
    expect(acceptBtn).not.toBeDisabled();
    expect(rejectBtn).not.toBeDisabled();
  });
});

describe("Simple Mode helpers and surfaces", () => {
  it("formatPairOutcomeToast uses neutral copy in Simple Mode", () => {
    const msg = formatPairOutcomeToast(
      "A",
      "B",
      {
        both_enabled: true,
        moved: true,
        total: 3,
        a_wins: 2,
        b_wins_needs_patch: 1,
        other_wins: 0,
        winners_changed: 1,
      },
      { simpleMode: true },
    );
    expect(msg).toBe("A now always loads after B.");
    expect(msg).not.toMatch(/conflict|patch|winner|file name|first-wins/i);
  });

  it("IndexingProgressCard renders neutral copy and masks resolving conflict detail", () => {
    render(
      <IndexingProgressCard
        progress={{
          state: "indexing",
          phase: "resolving",
          completed_layers: 5,
          total_layers: 5,
          current_layer_name: "Resolving VFS & object conflicts",
          elapsed_ms: 1200,
          error: null,
        }}
        onRetry={() => {}}
      />,
    );

    expect(screen.getByText("Building mod index")).toBeInTheDocument();
    expect(screen.getByText("Finalizing mod index...")).toBeInTheDocument();
    expect(screen.queryByText(/Resolving VFS & object conflicts/i)).not.toBeInTheDocument();
  });

  it("CompareSourcePane hides conflict count badge in Simple Mode and shows it in Advanced Mode", () => {
    const conflictMod: ModSummary = {
      ...makeMod("mod/conflict.mod", "Conflict Mod"),
      win_count: 2,
      loss_count: 1,
    };
    const leftItems = [
      {
        type: "mod" as const,
        registry_id: "mod/conflict.mod",
        enabled: true,
        note: "",
        id: null,
        title: null,
        collapsed: false,
        color: null,
      },
    ];
    const modsById = new Map<string, ModSummary>([["mod/conflict.mod", conflictMod]]);
    const comparison = computeStageComparison({
      leftItems,
      baseRightItems: [],
      stagedRightItems: [],
      modsById,
    });
    const dragPayloadRef = { current: null };

    const { rerender } = render(
      <CompareSourcePane
        leftItems={leftItems}
        modsById={modsById}
        comparison={comparison}
        selectedIds={new Set()}
        onSelectedIdsChange={() => {}}
        pinnedSectionTitle={null}
        loading={false}
        simpleMode={true}
        dragPayloadRef={dragPayloadRef}
        onStageSingleMod={() => {}}
        onAlignMod={() => {}}
        onStageMissing={() => {}}
      />,
    );

    expect(screen.getByText("Conflict Mod")).toBeInTheDocument();
    expect(screen.queryByText("3 conflicts")).not.toBeInTheDocument();

    rerender(
      <CompareSourcePane
        leftItems={leftItems}
        modsById={modsById}
        comparison={comparison}
        selectedIds={new Set()}
        onSelectedIdsChange={() => {}}
        pinnedSectionTitle={null}
        loading={false}
        simpleMode={false}
        dragPayloadRef={dragPayloadRef}
        onStageSingleMod={() => {}}
        onAlignMod={() => {}}
        onStageMissing={() => {}}
      />,
    );

    expect(screen.getByText("3 conflicts")).toBeInTheDocument();
  });
});
