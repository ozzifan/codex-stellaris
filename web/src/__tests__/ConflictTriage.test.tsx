import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../api/client";
import type {
  AuditFinding,
  BaselineReport,
  ConflictDiffResponse,
  ConflictRecordDto,
  DisableModResult,
  ModSummary,
  PatchSummary,
  ScriptImpactReportDto,
} from "../api/types";
import { ConflictDiffDrawer } from "../components/ConflictDiffDrawer";
import { ScriptImpactPanel } from "../components/ScriptImpactPanel";
import { TopBar } from "../components/TopBar";
import { BaselineAuditPanel } from "../components/validate/BaselineAuditPanel";
import { ReorderPreviewModal } from "../components/conflicts/ReorderPreviewModal";
import { ConflictsView } from "../views/ConflictsView";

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
      listConflicts: vi.fn(),
      acceptConflicts: vi.fn(),
      unacceptConflicts: vi.fn(),
      reorderPlaysetRelative: vi.fn(),
      getConflictDiff: vi.fn(),
      getConflictMergePreview: vi.fn(),
      resolveConflictToPatch: vi.fn(),
      createPatch: vi.fn(),
      fetchValidateBaseline: vi.fn(),
      fetchScriptImpact: vi.fn(),
      scanScriptImpact: vi.fn(),
      ignoreFindings: vi.fn(),
      unignoreFindings: vi.fn(),
    },
  };
});

const MOD_ALPHA: ModSummary = {
  registry_id: "mod/ugc_101.mod",
  name: "Alpha Overhaul",
  supported_version: "4.5.*",
  version_status: "compatible",
  remote_file_id: "101",
  tags: [],
  picture: null,
  version: "1.0",
  path: "/mods/alpha",
  archive: null,
  is_archive: false,
  replace_path: [],
  dependencies: [],
  parse_warnings: [],
  steam: null,
  is_outdated: false,
  win_count: 3,
  loss_count: 1,
};

const MOD_BETA: ModSummary = {
  ...MOD_ALPHA,
  registry_id: "mod/ugc_202.mod",
  name: "Beta Balance",
  remote_file_id: "202",
};

const SAMPLE_MODS: ModSummary[] = [MOD_ALPHA, MOD_BETA];

function makeLoadOrderConflict(overrides: Partial<ConflictRecordDto> = {}): ConflictRecordDto {
  return {
    conflict_id: "c_load_1",
    tier: "file",
    scope: "mod_conflict",
    rule: "LOAD_ORDER",
    category: "common/defines",
    key: "common/defines/00_defines.txt",
    resolution_reason: "Later load order layer overrides earlier file",
    identical: false,
    winner_layer: 2,
    losing_layers: [1],
    accepted: false,
    resolution_fingerprint: "fp_load_1",
    timeline: [
      {
        layer_index: 1,
        mod_name: "Alpha Overhaul",
        registry_id: "mod/ugc_101.mod",
        relpath: "common/defines/00_defines.txt",
        start_line: null,
        end_line: null,
        status: "overridden",
        normalized_hash: "h1",
      },
      {
        layer_index: 2,
        mod_name: "Beta Balance",
        registry_id: "mod/ugc_202.mod",
        relpath: "common/defines/00_defines.txt",
        start_line: null,
        end_line: null,
        status: "winner",
        normalized_hash: "h2",
      },
    ],
    ...overrides,
  };
}

function makeObjectConflict(overrides: Partial<ConflictRecordDto> = {}): ConflictRecordDto {
  return {
    conflict_id: "c_lios_1",
    tier: "object",
    scope: "mod_conflict",
    rule: "LIOS",
    category: "common/technology",
    key: "tech_lasers_1",
    resolution_reason: "ASCII filename sorting (LIOS)",
    identical: false,
    winner_layer: 2,
    losing_layers: [1],
    accepted: false,
    resolution_fingerprint: "fp_lios_1",
    timeline: [
      {
        layer_index: 1,
        mod_name: "Alpha Overhaul",
        registry_id: "mod/ugc_101.mod",
        relpath: "common/technology/01_alpha.txt",
        start_line: 1,
        end_line: 12,
        status: "overridden",
        normalized_hash: "ha",
      },
      {
        layer_index: 2,
        mod_name: "Beta Balance",
        registry_id: "mod/ugc_202.mod",
        relpath: "common/technology/99_beta.txt",
        start_line: 1,
        end_line: 12,
        status: "winner",
        normalized_hash: "hb",
      },
    ],
    ...overrides,
  };
}

describe("Conflict triage, filtering, guarded Flip Order modal, and Validate ignore UI", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    // Individual spies restore themselves before unmount cleanup
  });

  it("leaves Apply enabled after an apply error that is not a link refusal (SC-604)", async () => {
    const conflict = makeLoadOrderConflict();
    const [loserEntry, winnerEntry] = conflict.timeline;
    vi.mocked(api.reorderPlaysetRelative).mockImplementation(async (_slug, req) => {
      if (!req.dry_run) throw new ApiError(500, "Server hiccup");
      return {
        applied: false,
        slug: "default",
        moved: req.registry_id,
        moved_name: "Alpha Overhaul",
        relation: req.relation,
        target: req.target_registry_id,
        target_name: "Beta Balance",
        snapshot_id: null,
        pair_conflicts_flipped: 1,
        collateral_file_winner_changes: 0,
        collateral_file_samples: [],
        collateral_object_winner_changes: 0,
        resurfaced_accepted_conflicts: 0,
        new_late_dependencies: [],
        replace_path_crossings: 0,
        invalidates_caches: true,
      };
    });
    render(
      <ReorderPreviewModal
        conflict={conflict}
        activePlaysetSlug="default"
        winner={winnerEntry}
        eligibleLosers={[loserEntry]}
        onClose={vi.fn()}
        onApplied={vi.fn()}
      />,
    );
    const applyBtn = await screen.findByRole("button", { name: /Apply Load-Order Move/i });
    await waitFor(() => expect(applyBtn).not.toBeDisabled());
    fireEvent.click(applyBtn);
    expect(await screen.findByText("Server hiccup")).toBeInTheDocument();
    await waitFor(() => expect(applyBtn).toBeEnabled());
  });

  describe("ScriptImpactPanel stale reports (SC-605)", () => {
    const finding = (id: string, mod: string) => ({
      finding_id: id,
      kind: "missing_reference",
      severity: "error",
      tier: "script",
      rule: "REF",
      affected_layer: 1,
      affected_mod: mod,
      affected_registry_id: `mod/${mod}.mod`,
      winning_layer: 2,
      winning_mod: "W",
      winning_registry_id: "mod/w.mod",
      category: "common/technology",
      symbol: id,
      conflict_id: null,
      source_relpath: "a.txt",
      title: `Finding ${id}`,
      detail: "",
      call_site_count: 1,
      sample_call_sites: [],
      ignored: false,
    });
    const reportOf = (...findings: ReturnType<typeof finding>[]) =>
      ({
        scanned: true,
        playset_slug: "default",
        generated_at: "2026-12-19T10:00:00Z",
        elapsed_ms: 1,
        affected_mod_count: 1,
        scanned_file_count: 1,
        truncated: false,
        total_findings: findings.length,
        ignored_count: 0,
        summary: {},
        override_groups: [],
        findings,
      }) as unknown as ScriptImpactReportDto;
    const panel = (refreshToken: number) => (
      <ScriptImpactPanel
        activePlaysetSlug="default"
        refreshToken={refreshToken}
        onInspectMod={vi.fn()}
        onJumpToConflicts={vi.fn()}
      />
    );

    it("reloads after a re-index and drops a mod filter the new report does not have", async () => {
      vi.mocked(api.fetchScriptImpact).mockResolvedValue(reportOf(finding("f1", "Aaa")));
      const { rerender } = render(panel(0));
      expect(await screen.findByText("Finding f1")).toBeInTheDocument();
      fireEvent.change(screen.getByRole("combobox", { name: /affected mod/i }), {
        target: { value: "mod/Aaa.mod" },
      });
      vi.mocked(api.fetchScriptImpact).mockResolvedValue(reportOf(finding("f2", "Bbb")));
      rerender(panel(1));
      expect(await screen.findByText("Finding f2")).toBeInTheDocument();
    });

    it("clears the old report when a reload fails", async () => {
      vi.mocked(api.fetchScriptImpact).mockResolvedValue(reportOf(finding("f1", "Aaa")));
      const { rerender } = render(panel(0));
      expect(await screen.findByText("Finding f1")).toBeInTheDocument();
      vi.mocked(api.fetchScriptImpact).mockRejectedValue(new ApiError(500, "Broken"));
      rerender(panel(1));
      expect(await screen.findByText("Broken")).toBeInTheDocument();
      expect(screen.queryByText("Finding f1")).not.toBeInTheDocument();
    });

    it("reloads the report and keeps the message when Ignore answers 409", async () => {
      vi.mocked(api.fetchScriptImpact).mockResolvedValue(reportOf(finding("f1", "Aaa")));
      render(panel(0));
      expect(await screen.findByText("Finding f1")).toBeInTheDocument();
      vi.mocked(api.fetchScriptImpact).mockResolvedValue(reportOf(finding("f2", "Bbb")));
      vi.mocked(api.ignoreFindings).mockRejectedValue(new ApiError(409, "Scan again"));
      fireEvent.click(screen.getByRole("button", { name: "Ignore" }));
      expect(await screen.findByText("Finding f2")).toBeInTheDocument();
      expect(screen.getByText("Scan again")).toBeInTheDocument();
    });
  });

  it("refreshes the Flip Order preview when Apply is refused because the playset changed", async () => {
    const conflict = makeLoadOrderConflict();
    const [loserEntry, winnerEntry] = conflict.timeline;
    let dryRuns = 0;
    vi.mocked(api.reorderPlaysetRelative).mockImplementation(async (_slug, req) => {
      if (!req.dry_run) {
        throw new ApiError(409, "The playset changed while the reorder was being checked. Preview it again.");
      }
      dryRuns += 1;
      return {
        applied: false,
        slug: "default",
        moved: req.registry_id,
        moved_name: "Alpha Overhaul",
        relation: req.relation,
        target: req.target_registry_id,
        target_name: "Beta Balance",
        snapshot_id: null,
        pair_conflicts_flipped: 1,
        collateral_file_winner_changes: 0,
        collateral_file_samples: [],
        collateral_object_winner_changes: 0,
        resurfaced_accepted_conflicts: 0,
        // The second (refreshed) preview now reports a replace_path crossing.
        new_late_dependencies: [],
        replace_path_crossings: dryRuns > 1 ? 1 : 0,
        invalidates_caches: true,
      };
    });
    const onApplied = vi.fn();

    render(
      <ReorderPreviewModal
        conflict={conflict}
        activePlaysetSlug="default"
        winner={winnerEntry}
        eligibleLosers={[loserEntry]}
        onClose={vi.fn()}
        onApplied={onApplied}
      />,
    );

    const applyBtn = await screen.findByRole("button", { name: /Apply Load-Order Move/i });
    await waitFor(() => expect(applyBtn).not.toBeDisabled());
    fireEvent.click(applyBtn);

    expect(await screen.findByText(/has been refreshed\. Check it and apply again/i)).toBeInTheDocument();
    await waitFor(() => expect(dryRuns).toBe(2));
    expect(
      await screen.findByRole("checkbox", { name: /Override dependency \/ replace_path warning/i }),
    ).not.toBeChecked();
    expect(screen.getByRole("button", { name: /Apply Load-Order Move/i })).toBeDisabled();
    expect(onApplied).not.toHaveBeenCalled();
  });

  it("marks expected conflicts and accepts only those when Expected only is on", async () => {
    const plain = makeLoadOrderConflict();
    const expected = { ...plain, conflict_id: "expected-1", key: "interface/expected.gui", expected: true };
    vi.mocked(api.listConflicts).mockImplementation(async (params) => {
      const items = params.expected_only ? [expected] : [plain, expected];
      return {
        total: items.length,
        limit: 50,
        offset: 0,
        accepted_count: 0,
        unaccepted_count: items.length,
        category_counts: [],
        items,
      };
    });
    vi.mocked(api.acceptConflicts).mockResolvedValue({
      playset_slug: "default",
      accepted_added: 1,
      total_accepted: 1,
      added_fingerprints: ["fp"],
    });

    render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        onToast={vi.fn()}
        onTriageChanged={vi.fn()}
      />,
    );

    await screen.findByRole("button", { name: /Accept All Matching Filter \(2\)/i });
    expect(screen.getAllByText("Expected")).toHaveLength(1);

    fireEvent.click(screen.getByLabelText("Expected Only"));
    fireEvent.click(await screen.findByRole("button", { name: /Accept All Matching Filter \(1\)/i }));
    await waitFor(() =>
      expect(api.acceptConflicts).toHaveBeenCalledWith(
        expect.objectContaining({
          accept_filtered: true,
          filters: expect.objectContaining({ expected_only: true }),
        }),
      ),
    );

    fireEvent.click(screen.getByRole("button", { name: /Reset/i }));
    expect(screen.getByLabelText("Expected Only")).not.toBeChecked();
  });

  it("disables Accept All Matching Filter while the list reloads for a changed filter", async () => {
    const c1 = makeLoadOrderConflict();
    let release: (() => void) | null = null;
    let calls = 0;
    vi.mocked(api.listConflicts).mockImplementation(async (params) => {
      calls += 1;
      if (calls > 1) {
        // Hold the reload so the stale count stays on screen.
        await new Promise<void>((resolve) => {
          release = resolve;
        });
      }
      return {
        total: 1,
        limit: params.limit ?? 50,
        offset: params.offset ?? 0,
        accepted_count: 0,
        unaccepted_count: calls > 1 ? 400 : 12,
        category_counts: [],
        items: [c1],
      };
    });

    render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        onToast={vi.fn()}
        onTriageChanged={vi.fn()}
      />,
    );

    const acceptAll = await screen.findByRole("button", { name: /Accept All Matching Filter \(12\)/i });
    expect(acceptAll).not.toBeDisabled();

    fireEvent.change(screen.getByLabelText("Tier"), { target: { value: "file" } });
    await waitFor(() => expect(calls).toBe(2));
    expect(screen.getByRole("button", { name: /Accept All Matching Filter/i })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: /Accept All Matching Filter/i }));
    expect(api.acceptConflicts).not.toHaveBeenCalled();

    (release as (() => void) | null)?.();
    expect(
      await screen.findByRole("button", { name: /Accept All Matching Filter \(400\)/i }),
    ).not.toBeDisabled();
  });

  it("supports row checkboxes, select-all, Accept Selected, Accept All Matching Filter (>25 confirm) + toast Undo, Show Accepted + Unaccept All, and clears selection on filter change", async () => {
    const c1 = makeLoadOrderConflict();
    const c2 = makeObjectConflict();
    const cAccepted = makeObjectConflict({
      conflict_id: "c_acc_1",
      key: "tech_shields_1",
      accepted: true,
      resolution_fingerprint: "fp_acc_1",
    });

    vi.mocked(api.listConflicts).mockImplementation(async (params) => {
      const items = params.include_accepted ? [c1, c2, cAccepted] : [c1, c2];
      return {
        total: items.length,
        limit: params.limit ?? 50,
        offset: params.offset ?? 0,
        accepted_count: 30,
        unaccepted_count: 28,
        category_counts: [
          { category: "common/technology", count: 2 },
          { category: "common/defines", count: 1 },
        ],
        items,
      };
    });

    vi.mocked(api.acceptConflicts).mockResolvedValue({
      playset_slug: "default",
      accepted_added: 1,
      total_accepted: 31,
      added_fingerprints: ["fp_load_1"],
    });
    vi.mocked(api.unacceptConflicts).mockResolvedValue({
      playset_slug: "default",
      unaccepted_removed: 1,
      total_accepted: 30,
    });

    const onToast = vi.fn();
    const onTriageChanged = vi.fn();

    render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        onToast={onToast}
        onTriageChanged={onTriageChanged}
      />,
    );

    expect(await screen.findByText("common/defines/00_defines.txt")).toBeInTheDocument();

    // Select single row checkbox -> Accept Selected (1)
    const row1Checkbox = screen.getByRole("checkbox", {
      name: "Select conflict common/defines/00_defines.txt",
    });
    fireEvent.click(row1Checkbox);
    expect(screen.getByText("1 selected")).toBeInTheDocument();

    const acceptSelectedBtn = screen.getByRole("button", { name: /Accept Selected \(1\)/i });
    expect(acceptSelectedBtn).not.toBeDisabled();
    fireEvent.click(acceptSelectedBtn);

    await waitFor(() => {
      expect(api.acceptConflicts).toHaveBeenCalledWith({
        conflict_ids: ["c_load_1"],
      });
    });

    // Toast includes Undo callback that calls unacceptConflicts with fingerprints + playset_slug
    expect(onToast).toHaveBeenCalledWith(
      "ok",
      "Accepted 1 conflict(s).",
      expect.objectContaining({ label: "Undo", onClick: expect.any(Function) }),
    );
    const toastAction = onToast.mock.calls[0][2] as { label: string; onClick: () => Promise<void> };
    await toastAction.onClick();
    expect(api.unacceptConflicts).toHaveBeenCalledWith({
      fingerprints: ["fp_load_1"],
      playset_slug: "default",
    });

    // Select all on page, then verify changing a filter clears selection
    const selectAllCheckbox = screen.getByRole("checkbox", {
      name: "Select all conflicts on page",
    });
    fireEvent.click(selectAllCheckbox);
    expect(screen.getByText("2 selected")).toBeInTheDocument();

    fireEvent.change(screen.getByRole("combobox", { name: "Rule" }), {
      target: { value: "LIOS" },
    });
    expect(screen.getByText("0 selected")).toBeInTheDocument();

    // Accept All Matching Filter (28) prompts window.confirm because 28 > 25
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    vi.mocked(api.acceptConflicts).mockClear();

    const acceptAllBtn = screen.getByRole("button", {
      name: /Accept All Matching Filter \(28\)/i,
    });
    // The bulk button stays disabled until the list has reloaded for the new Rule filter.
    await waitFor(() => expect(acceptAllBtn).not.toBeDisabled());
    fireEvent.click(acceptAllBtn);
    expect(confirmSpy).toHaveBeenCalledWith("Accept all 28 matching conflicts?");
    expect(api.acceptConflicts).not.toHaveBeenCalled();

    fireEvent.click(acceptAllBtn);
    await waitFor(() => {
      expect(api.acceptConflicts).toHaveBeenCalledWith({
        accept_filtered: true,
        filters: expect.objectContaining({
          scope: "mod_conflict",
          rule: "LIOS",
          hide_identical: true,
        }),
      });
    });

    // Toggle Show Accepted (30) -> renders Accepted row badge and Unaccept All Matching Filter (30)
    const showAcceptedBtn = screen.getByRole("button", { name: /Show Accepted \(30\)/i });
    fireEvent.click(showAcceptedBtn);

    expect(await screen.findByText("tech_shields_1")).toBeInTheDocument();
    expect(screen.getByText("Accepted")).toBeInTheDocument();

    confirmSpy.mockReturnValueOnce(true);
    const unacceptAllBtn = screen.getByRole("button", {
      name: /Unaccept All Matching Filter \(30\)/i,
    });
    fireEvent.click(unacceptAllBtn);
    expect(confirmSpy).toHaveBeenCalled();
    await waitFor(() => {
      expect(api.unacceptConflicts).toHaveBeenCalledWith({
        unaccept_filtered: true,
        filters: expect.objectContaining({
          scope: "mod_conflict",
          rule: "LIOS",
        }),
      });
    });
    await waitFor(() => {
      expect(onToast).toHaveBeenLastCalledWith("ok", "Unaccepted 1 conflict(s).");
    });

    // While search or category input debounce is pending, bulk-filtered buttons are disabled,
    // and once settled currentFilterPayload uses debouncedSearch / debouncedCategory.
    const searchBox = screen.getByPlaceholderText(
      /Search object ID, file path, mod name, or reason/i,
    );
    const catBox = screen.getByPlaceholderText(/Category prefix/i);
    fireEvent.change(searchBox, { target: { value: "shields" } });
    fireEvent.change(catBox, { target: { value: "common/technology" } });
    expect(acceptAllBtn).toBeDisabled();
    expect(unacceptAllBtn).toBeDisabled();

    await waitFor(() => {
      expect(acceptAllBtn).not.toBeDisabled();
      expect(unacceptAllBtn).not.toBeDisabled();
    });
    confirmSpy.mockReturnValueOnce(true);
    fireEvent.click(acceptAllBtn);
    await waitFor(() => {
      expect(api.acceptConflicts).toHaveBeenLastCalledWith({
        accept_filtered: true,
        filters: expect.objectContaining({
          search: "shields",
          category: "common/technology",
        }),
      });
    });
    confirmSpy.mockRestore();
  });

  it("passes Winning Mod, Overridden Mod, Page Size, and Category Chips filters to api.listConflicts", async () => {
    vi.mocked(api.listConflicts).mockResolvedValue({
      total: 1,
      limit: 50,
      offset: 0,
      accepted_count: 0,
      unaccepted_count: 1,
      category_counts: [
        { category: "common/technology", count: 14 },
        { category: "events", count: 5 },
      ],
      items: [makeObjectConflict()],
    });

    const onModFilterChange = vi.fn();

    render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter="mod/ugc_101.mod"
        onModFilterChange={onModFilterChange}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
      />,
    );

    expect(await screen.findByText("tech_lasers_1")).toBeInTheDocument();

    // Selecting Winning Mod clears external modFilter and passes winner_mod
    fireEvent.change(screen.getByRole("combobox", { name: "Winning Mod" }), {
      target: { value: "mod/ugc_202.mod" },
    });
    expect(onModFilterChange).toHaveBeenCalledWith(null);
    await waitFor(() => {
      expect(api.listConflicts).toHaveBeenLastCalledWith(
        expect.objectContaining({
          winner_mod: "mod/ugc_202.mod",
        }),
      );
    });

    // Selecting Overridden Mod passes loser_mod (including "vanilla")
    fireEvent.change(screen.getByRole("combobox", { name: "Overridden Mod" }), {
      target: { value: "vanilla" },
    });
    await waitFor(() => {
      expect(api.listConflicts).toHaveBeenLastCalledWith(
        expect.objectContaining({
          winner_mod: "mod/ugc_202.mod",
          loser_mod: "vanilla",
        }),
      );
    });

    // Changing Page Size passes limit: 100
    fireEvent.change(screen.getByRole("combobox", { name: "Page Size" }), {
      target: { value: "100" },
    });
    await waitFor(() => {
      expect(api.listConflicts).toHaveBeenLastCalledWith(
        expect.objectContaining({
          limit: 100,
        }),
      );
    });

    // Clicking a Category Chip filters by that category; clicking it again clears category
    const techChip = screen.getByRole("button", { name: /common\/technology \(14\)/i });
    fireEvent.click(techChip);
    await waitFor(() => {
      expect(api.listConflicts).toHaveBeenLastCalledWith(
        expect.objectContaining({
          category: "common/technology",
        }),
      );
    });

    fireEvent.click(techChip);
    await waitFor(() => {
      expect(api.listConflicts).toHaveBeenLastCalledWith(
        expect.objectContaining({
          category: undefined,
        }),
      );
    });
  });

  it("shows Flip Order… only on eligible Tier-1 LOAD_ORDER rows and gates Apply behind the dependency / replace_path override when violations exist", async () => {
    const eligibleLoadOrder = makeLoadOrderConflict({
      conflict_id: "c_eligible",
      key: "common/defines/00_eligible.txt",
    });
    const liosObject = makeObjectConflict({
      conflict_id: "c_lios",
      key: "tech_lios_row",
      rule: "LIOS",
    });
    const fiosObject = makeObjectConflict({
      conflict_id: "c_fios",
      key: "event_fios_row",
      rule: "FIOS",
    });
    const replacePathRow = makeLoadOrderConflict({
      conflict_id: "c_rp",
      key: "common/buildings/00_rp.txt",
      rule: "REPLACE_PATH",
    });
    const vanillaLoserOnly = makeLoadOrderConflict({
      conflict_id: "c_vanilla",
      key: "common/defines/00_vanilla_only.txt",
      winner_layer: 1,
      losing_layers: [0],
      timeline: [
        {
          layer_index: 0,
          mod_name: "Vanilla",
          registry_id: "vanilla",
          relpath: "common/defines/00_vanilla_only.txt",
          start_line: null,
          end_line: null,
          status: "overridden",
          normalized_hash: "hv",
        },
        {
          layer_index: 1,
          mod_name: "Alpha Overhaul",
          registry_id: "mod/ugc_101.mod",
          relpath: "common/defines/00_vanilla_only.txt",
          start_line: null,
          end_line: null,
          status: "winner",
          normalized_hash: "ha",
        },
      ],
    });
    const codexPatchWinner = makeLoadOrderConflict({
      conflict_id: "c_patch",
      key: "common/defines/00_patch_win.txt",
      winner_layer: 3,
      losing_layers: [1],
      timeline: [
        {
          layer_index: 1,
          mod_name: "Alpha Overhaul",
          registry_id: "mod/ugc_101.mod",
          relpath: "common/defines/00_patch_win.txt",
          start_line: null,
          end_line: null,
          status: "overridden",
          normalized_hash: "ha",
        },
        {
          layer_index: 3,
          mod_name: "Codex Patch",
          registry_id: "mod/codex_patch_main.mod",
          relpath: "common/defines/00_patch_win.txt",
          start_line: null,
          end_line: null,
          status: "winner",
          normalized_hash: "hp",
        },
      ],
    });

    vi.mocked(api.listConflicts).mockResolvedValue({
      total: 6,
      limit: 50,
      offset: 0,
      accepted_count: 0,
      unaccepted_count: 6,
      category_counts: [],
      items: [
        eligibleLoadOrder,
        liosObject,
        fiosObject,
        replacePathRow,
        vanillaLoserOnly,
        codexPatchWinner,
      ],
    });

    vi.mocked(api.reorderPlaysetRelative).mockImplementation(async (_slug, req) => {
      const isWinnerBeforeLoser = req.relation === "before";
      return {
        applied: !req.dry_run,
        slug: "default",
        moved: req.registry_id,
        moved_name: isWinnerBeforeLoser ? "Beta Balance" : "Alpha Overhaul",
        relation: req.relation,
        target: req.target_registry_id,
        target_name: isWinnerBeforeLoser ? "Alpha Overhaul" : "Beta Balance",
        snapshot_id: req.dry_run ? null : "20261219T100000Z_pre_reorder_conflict",
        pair_conflicts_flipped: 3,
        collateral_file_winner_changes: 1,
        collateral_file_samples: [
          {
            relpath: "common/armies/00_armies.txt",
            before_mod: "Third Mod",
            after_mod: "Alpha Overhaul",
          },
        ],
        collateral_object_winner_changes: 0,
        resurfaced_accepted_conflicts: 2,
        new_late_dependencies: [
          {
            mod: "Beta Balance",
            registry_id: "mod/ugc_202.mod",
            depends_on: "Alpha Overhaul",
            depends_on_registry_id: "mod/ugc_101.mod",
          },
        ],
        replace_path_crossings: 0,
        invalidates_caches: true,
      };
    });

    const onReordered = vi.fn();
    const onToast = vi.fn();

    render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        onReordered={onReordered}
        onToast={onToast}
      />,
    );

    expect(await screen.findByText("common/defines/00_eligible.txt")).toBeInTheDocument();

    // Exactly ONE Flip Order… button across all 6 rows, inside the eligible LOAD_ORDER row
    const flipButtons = screen.getAllByRole("button", { name: /Flip Order…/i });
    expect(flipButtons).toHaveLength(1);
    const eligibleRow = screen.getByText("common/defines/00_eligible.txt").closest("tr")!;
    expect(within(eligibleRow).getByRole("button", { name: /Flip Order…/i })).toBeInTheDocument();

    // File-tier REPLACE_PATH row gets "Inspect / Patch", matching ConflictDiffDrawer; LIOS also gets "Inspect / Patch"
    const rpRow = screen.getByText("common/buildings/00_rp.txt").closest("tr")!;
    expect(within(rpRow).getByRole("button", { name: "Inspect / Patch" })).toBeInTheDocument();
    const liosRow = screen.getByText("tech_lios_row").closest("tr")!;
    expect(within(liosRow).getByRole("button", { name: "Inspect / Patch" })).toBeInTheDocument();

    // Open ReorderPreviewModal
    fireEvent.click(flipButtons[0]);
    const dialog = await screen.findByRole("dialog");

    // Default move: Move "Alpha Overhaul" after "Beta Balance" (dry_run: true)
    await waitFor(() => {
      expect(api.reorderPlaysetRelative).toHaveBeenCalledWith("default", {
        registry_id: "mod/ugc_101.mod",
        relation: "after",
        target_registry_id: "mod/ugc_202.mod",
        dry_run: true,
      });
    });

    // Dependency violation warning is displayed and Apply is disabled until checked
    expect(
      await within(dialog).findByText(/"Beta Balance" declares dependency on "Alpha Overhaul"/i),
    ).toBeInTheDocument();

    const applyBtn = within(dialog).getByRole("button", { name: /Apply Load-Order Move/i });
    expect(applyBtn).toBeDisabled();

    const overrideCheckbox = within(dialog).getByRole("checkbox", {
      name: /Override dependency \/ replace_path warning/i,
    });
    fireEvent.click(overrideCheckbox);
    expect(applyBtn).not.toBeDisabled();

    // Switching move direction resets overrideChecked back to false and fetches new dry_run preview
    fireEvent.click(
      within(dialog).getByRole("button", {
        name: /Move "Beta Balance" before "Alpha Overhaul"/i,
      }),
    );
    await waitFor(() => {
      expect(api.reorderPlaysetRelative).toHaveBeenCalledWith("default", {
        registry_id: "mod/ugc_202.mod",
        relation: "before",
        target_registry_id: "mod/ugc_101.mod",
        dry_run: true,
      });
    });
    expect(
      within(dialog).getByRole("checkbox", { name: /Override dependency \/ replace_path warning/i }),
    ).not.toBeChecked();
    expect(within(dialog).getByRole("button", { name: /Apply Load-Order Move/i })).toBeDisabled();

    // Re-check override and apply
    fireEvent.click(
      within(dialog).getByRole("checkbox", { name: /Override dependency \/ replace_path warning/i }),
    );
    fireEvent.click(within(dialog).getByRole("button", { name: /Apply Load-Order Move/i }));

    await waitFor(() => {
      expect(api.reorderPlaysetRelative).toHaveBeenCalledWith("default", {
        registry_id: "mod/ugc_202.mod",
        relation: "before",
        target_registry_id: "mod/ugc_101.mod",
        dry_run: false,
        allow_dependency_violation: true,
      });
    });
    expect(onReordered).toHaveBeenCalledTimes(1);
    expect(onToast).toHaveBeenCalledWith("ok", expect.stringMatching(/Undo snapshot/i));
  });

  it("ConflictDiffDrawer toggles Accept Resolution and Accepted (Unaccept) in place without closing", async () => {
    const conflict = makeObjectConflict({ accepted: false });
    const diffResp: ConflictDiffResponse = {
      conflict_id: conflict.conflict_id,
      left_layer: 1,
      right_layer: 2,
      left_text: "tech_lasers_1 = { cost = 1000 }",
      right_text: "tech_lasers_1 = { cost = 1200 }",
      timeline: conflict.timeline,
      accepted: false,
      resolution_fingerprint: "fp_lios_1",
    };
    const patches: PatchSummary[] = [];

    vi.mocked(api.getConflictDiff).mockResolvedValue(diffResp);
    vi.mocked(api.acceptConflicts).mockResolvedValue({
      playset_slug: "default",
      accepted_added: 1,
      total_accepted: 1,
      added_fingerprints: ["fp_lios_1"],
    });
    vi.mocked(api.unacceptConflicts).mockResolvedValue({
      playset_slug: "default",
      unaccepted_removed: 1,
      total_accepted: 0,
    });

    const onClose = vi.fn();
    const onAcceptanceChanged = vi.fn();

    render(
      <ConflictDiffDrawer
        conflict={conflict}
        patches={patches}
        onClose={onClose}
        onResolved={vi.fn()}
        onAcceptanceChanged={onAcceptanceChanged}
      />,
    );

    const acceptBtn = await screen.findByRole("button", { name: "Accept Resolution" });
    fireEvent.click(acceptBtn);

    await waitFor(() => {
      expect(api.acceptConflicts).toHaveBeenCalledWith({
        conflict_ids: [conflict.conflict_id],
      });
    });
    expect(onAcceptanceChanged).toHaveBeenCalledTimes(1);
    expect(onClose).not.toHaveBeenCalled();

    const unacceptBtn = await screen.findByRole("button", { name: "Accepted (Unaccept)" });
    fireEvent.click(unacceptBtn);

    await waitFor(() => {
      expect(api.unacceptConflicts).toHaveBeenCalledWith({
        conflict_ids: [conflict.conflict_id],
      });
    });
    expect(await screen.findByRole("button", { name: "Accept Resolution" })).toBeInTheDocument();
    expect(onAcceptanceChanged).toHaveBeenCalledTimes(2);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("BaselineAuditPanel and ScriptImpactPanel support Ignore, Un-ignore, and Show Ignored (N)", async () => {
    // 1. BaselineAuditPanel
    const activeFinding: AuditFinding = {
      finding_id: "bf_1",
      code: "late_dependency",
      severity: "warning",
      category: "dependencies",
      title: "Late dependency order",
      detail: "Beta loads before Alpha.",
      registry_ids: ["mod/ugc_202.mod"],
      suggested_action: "Reorder mods.",
      ignored: false,
    };
    const ignoredFinding: AuditFinding = {
      finding_id: "bf_2",
      code: "engine_log_errors",
      severity: "info",
      category: "logs",
      title: "Known benign log entry",
      detail: "1 line in error.log.",
      registry_ids: [],
      suggested_action: "",
      ignored: true,
    };

    vi.mocked(api.ignoreFindings).mockResolvedValue({
      playset_slug: "default",
      source: "baseline",
      changed: 1,
      ignored_count: 2,
    });
    vi.mocked(api.unignoreFindings).mockResolvedValue({
      playset_slug: "default",
      source: "baseline",
      changed: 1,
      ignored_count: 0,
    });

    const onRefreshBaseline = vi.fn();
    function BaselineHarness() {
      const [showIgnored, setShowIgnored] = useState(false);
      const findings = showIgnored ? [activeFinding, ignoredFinding] : [activeFinding];
      const report: BaselineReport = {
        summary: { errors: 0, warnings: 1, infos: 0, total_findings: 1, health_score: 95 },
        counts_by_code: { late_dependency: 1 },
        findings,
        error_log_mtime: null,
        ignored_count: 1,
      };
      return (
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
          filteredFindings={findings}
          modNameMap={new Map()}
          onRefreshBaseline={onRefreshBaseline}
          onInspectMod={vi.fn()}
          onJumpToConflicts={vi.fn()}
          onJumpToPatchBuilder={vi.fn()}
          showIgnored={showIgnored}
          onToggleShowIgnored={setShowIgnored}
        />
      );
    }

    const { unmount } = render(<BaselineHarness />);

    expect(screen.getByText("Late dependency order")).toBeInTheDocument();
    expect(screen.queryByText("Known benign log entry")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Ignore" }));
    await waitFor(() => {
      expect(api.ignoreFindings).toHaveBeenCalledWith({
        source: "baseline",
        finding_ids: ["bf_1"],
      });
    });
    expect(onRefreshBaseline).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: /Show Ignored \(1\)/i }));
    expect(await screen.findByText("Known benign log entry")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Un-ignore" }));
    await waitFor(() => {
      expect(api.unignoreFindings).toHaveBeenCalledWith({
        source: "baseline",
        finding_ids: ["bf_2"],
      });
    });

    // Surfacing and dismissing an ApiError thrown during handleToggleIgnore
    vi.mocked(api.ignoreFindings).mockRejectedValueOnce(
      new ApiError(403, "PlaysetTriageStore is in read-only mode."),
    );
    fireEvent.click(screen.getByRole("button", { name: "Ignore" }));
    expect(
      await screen.findByText("PlaysetTriageStore is in read-only mode."),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Dismiss error" }));
    expect(
      screen.queryByText("PlaysetTriageStore is in read-only mode."),
    ).not.toBeInTheDocument();

    unmount();

    // 2. ScriptImpactPanel
    const siActive: ScriptImpactReportDto = {
      scanned: true,
      playset_slug: "default",
      generated_at: "2026-12-19T10:00:00Z",
      elapsed_ms: 15,
      affected_mod_count: 1,
      scanned_file_count: 8,
      truncated: false,
      total_findings: 1,
      ignored_count: 1,
      summary: { missing_reference: 1 },
      override_groups: [],
      findings: [
        {
          finding_id: "si_1",
          kind: "missing_reference",
          severity: "error",
          tier: "script",
          rule: "REF",
          affected_layer: 1,
          affected_mod: "Alpha Overhaul",
          affected_registry_id: "mod/ugc_101.mod",
          winning_layer: 2,
          winning_mod: "Beta Balance",
          winning_registry_id: "mod/ugc_202.mod",
          category: "common/technology",
          symbol: "tech_missing_x",
          conflict_id: null,
          source_relpath: "common/technology/01_alpha.txt",
          title: "Missing tech_missing_x",
          detail: "Missing technology.",
          call_site_count: 1,
          sample_call_sites: [],
          ignored: false,
        },
      ],
    };

    const siWithIgnored: ScriptImpactReportDto = {
      ...siActive,
      findings: [
        ...siActive.findings,
        {
          ...siActive.findings[0],
          finding_id: "si_2",
          symbol: "tech_ignored_y",
          title: "Ignored tech_ignored_y",
          ignored: true,
        },
      ],
    };

    vi.mocked(api.fetchScriptImpact).mockImplementation(async (includeIgnored?: boolean) =>
      includeIgnored ? siWithIgnored : siActive,
    );
    vi.mocked(api.ignoreFindings).mockResolvedValue({
      playset_slug: "default",
      source: "script_impact",
      changed: 1,
      ignored_count: 2,
    });
    vi.mocked(api.unignoreFindings).mockResolvedValue({
      playset_slug: "default",
      source: "script_impact",
      changed: 1,
      ignored_count: 0,
    });

    render(
      <ScriptImpactPanel
        activePlaysetSlug="default"
        onInspectMod={vi.fn()}
        onJumpToConflicts={vi.fn()}
      />,
    );

    expect(await screen.findByText("Missing tech_missing_x")).toBeInTheDocument();
    expect(screen.queryByText("Ignored tech_ignored_y")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Ignore" }));
    await waitFor(() => {
      expect(api.ignoreFindings).toHaveBeenCalledWith({
        source: "script_impact",
        finding_ids: ["si_1"],
      });
    });

    fireEvent.click(screen.getByRole("button", { name: /Show Ignored \(1\)/i }));
    await waitFor(() => {
      expect(api.fetchScriptImpact).toHaveBeenCalledWith(true);
    });
    expect(await screen.findByText("Ignored tech_ignored_y")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Un-ignore" }));
    await waitFor(() => {
      expect(api.unignoreFindings).toHaveBeenCalledWith({
        source: "script_impact",
        finding_ids: ["si_2"],
      });
    });
  });

  it("TopBar displays unreviewed_mod_conflicts count with full triage breakdown tooltip", () => {
    const noopAsync = vi.fn().mockResolvedValue(undefined);
    render(
      <TopBar
        status={{
          paths: {
            game_dir: "/game",
            user_dir: "/user",
            workshop_dir: "/workshop",
            appworkshop_acf: null,
            errors: [],
          },
          game_version: null,
          active_playset_slug: "default",
          active_playset_name: "Default",
          has_unapplied_changes: false,
          active_mods: 12,
          total_mods: 15,
          layer_count: 13,
          file_count: 100,
          object_count: 250,
          mod_conflicts: 40,
          non_identical_mod_conflicts: 35,
          accepted_mod_conflicts: 20,
          unreviewed_mod_conflicts: 15,
          accepted_conflicts_total: 22,
          vanilla_overrides: 5,
          vanilla_wins: 0,
          additive_merges: 0,
          duplicate_ok: 0,
          parse_warnings: [],
        }}
        paradoxStatus={{
          stellaris_running: false,
          launcher_running: false,
          blocked_apply: false,
        }}
        playsets={[]}
        activeSlug="default"
        busyAction={null}
        onSelectPlayset={vi.fn()}
        onCreatePlayset={noopAsync}
        onDeletePlayset={noopAsync}
        onExportPlayset={noopAsync}
        onReindex={noopAsync}
        onApplyToParadox={noopAsync}
        onLaunch={noopAsync}
      />,
    );

    const pill = screen.getByTitle(
      "15 unreviewed of 35 non-identical mod conflicts (20 accepted, 40 total incl. identical)",
    );
    expect(pill).toHaveTextContent("Mod Conflicts");
    expect(pill).toHaveTextContent("15");
  });

  it("ConflictDiffDrawer never applies an in-flight accept response or previous conflict's Accepted badge onto a newly opened conflict", async () => {
    const conflictA = makeObjectConflict({
      conflict_id: "c_lios_1",
      key: "tech_lasers_1",
      accepted: false,
      resolution_fingerprint: "fp_lios_1",
    });
    const conflictB = makeObjectConflict({
      conflict_id: "c_lios_2",
      key: "tech_shields_2",
      accepted: false,
      resolution_fingerprint: "fp_lios_2",
    });

    const makeDiff = (c: ConflictRecordDto, accepted: boolean): ConflictDiffResponse => ({
      conflict_id: c.conflict_id,
      left_layer: 1,
      right_layer: 2,
      left_text: "cost = 100",
      right_text: "cost = 200",
      timeline: c.timeline,
      accepted,
      resolution_fingerprint: c.resolution_fingerprint ?? "",
    });

    vi.mocked(api.getConflictDiff).mockImplementation(async (conflictId) =>
      conflictId === "c_lios_1" ? makeDiff(conflictA, false) : makeDiff(conflictB, false),
    );

    let resolveAcceptA: (val: {
      playset_slug: string;
      accepted_added: number;
      total_accepted: number;
      added_fingerprints: string[];
    }) => void = () => {};
    vi.mocked(api.acceptConflicts).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveAcceptA = resolve;
        }),
    );

    const samplePatches: PatchSummary[] = [];
    const { rerender } = render(
      <ConflictDiffDrawer
        conflict={conflictA}
        patches={samplePatches}
        onClose={vi.fn()}
        onResolved={vi.fn()}
        onAcceptanceChanged={vi.fn()}
      />,
    );

    const acceptBtnA = await screen.findByRole("button", { name: /Accept Resolution/i });
    fireEvent.click(acceptBtnA);
    expect(api.acceptConflicts).toHaveBeenCalledWith({ conflict_ids: ["c_lios_1"] });

    // Switch drawer to unaccepted conflict B while conflict A's accept request is still in flight
    rerender(
      <ConflictDiffDrawer
        conflict={conflictB}
        patches={samplePatches}
        onClose={vi.fn()}
        onResolved={vi.fn()}
        onAcceptanceChanged={vi.fn()}
      />,
    );

    expect(await screen.findByText("tech_shields_2")).toBeInTheDocument();
    // Conflict B's Accept button should be enabled immediately, not locked by A's in-flight toggle
    expect(screen.getByRole("button", { name: /Accept Resolution/i })).not.toBeDisabled();

    // Now conflict A's delayed accept request finishes -> must NOT flip conflict B to Accepted!
    resolveAcceptA?.({
      playset_slug: "default",
      accepted_added: 1,
      total_accepted: 1,
      added_fingerprints: ["fp_lios_1"],
    });

    await new Promise((r) => setTimeout(r, 30));
    expect(screen.queryByText("Accepted")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Accept Resolution/i })).toBeInTheDocument();

    // Switching from an accepted conflict C to an unaccepted conflict D (whose diff is still loading)
    // must also immediately clear the Accepted badge with no stale render flash.
    const conflictC = makeObjectConflict({
      conflict_id: "c_lios_3",
      key: "tech_accepted_3",
      accepted: true,
      resolution_fingerprint: "fp_lios_3",
    });
    const conflictD = makeObjectConflict({
      conflict_id: "c_lios_4",
      key: "tech_unaccepted_4",
      accepted: false,
      resolution_fingerprint: "fp_lios_4",
    });
    vi.mocked(api.getConflictDiff).mockImplementation((conflictId) => {
      if (conflictId === "c_lios_3") {
        return Promise.resolve(makeDiff(conflictC, true));
      }
      return new Promise<ConflictDiffResponse>(() => {
        // Keep conflict D's diff pending to inspect immediate post-switch state
      });
    });

    rerender(
      <ConflictDiffDrawer
        conflict={conflictC}
        patches={samplePatches}
        onClose={vi.fn()}
        onResolved={vi.fn()}
        onAcceptanceChanged={vi.fn()}
      />,
    );
    expect(await screen.findByText("Accepted")).toBeInTheDocument();

    rerender(
      <ConflictDiffDrawer
        conflict={conflictD}
        patches={samplePatches}
        onClose={vi.fn()}
        onResolved={vi.fn()}
        onAcceptanceChanged={vi.fn()}
      />,
    );
    expect(screen.getByText("tech_unaccepted_4")).toBeInTheDocument();
    expect(screen.queryByText("Accepted")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Accept Resolution/i })).toBeInTheDocument();
  });

  it("ConflictDiffDrawer clears previous diffData/resolveError and disables Manual Merge while a newly opened conflict is loading", async () => {
    const samplePatch: PatchSummary = {
      slug: "my-patch",
      name: "My Patch",
      description: "",
      supported_version: "4.5.*",
      tags: [],
      entry_count: 0,
      corrupt_entries: [],
      latest_sha: "abc123",
      last_deployed_sha: null,
      deployed: false,
      needs_deploy: false,
      registry_id: "mod/codex_patch_my-patch.mod",
    };
    const conflictA = makeObjectConflict({
      conflict_id: "c_merge_a",
      key: "tech_merge_a",
      resolution_fingerprint: "fp_merge_a",
    });
    const conflictB = makeObjectConflict({
      conflict_id: "c_merge_b",
      key: "tech_merge_b",
      resolution_fingerprint: "fp_merge_b",
    });

    vi.mocked(api.getConflictDiff).mockImplementation((conflictId) => {
      if (conflictId === "c_merge_a") {
        return Promise.resolve({
          conflict_id: "c_merge_a",
          left_layer: 1,
          right_layer: 2,
          left_text: "unique_left_text_from_conflict_a = 1",
          right_text: "unique_right_text_from_conflict_a = 2",
          timeline: conflictA.timeline,
          accepted: false,
          resolution_fingerprint: "fp_merge_a",
        });
      }
      return new Promise<ConflictDiffResponse>(() => {
        // Keep conflict B loading
      });
    });
    vi.mocked(api.resolveConflictToPatch).mockRejectedValueOnce(
      new ApiError(409, "Patch collision on conflict A"),
    );

    const { rerender } = render(
      <ConflictDiffDrawer
        conflict={conflictA}
        patches={[samplePatch]}
        onClose={vi.fn()}
        onResolved={vi.fn()}
      />,
    );

    expect(await screen.findByText(/unique_left_text_from_conflict_a/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Manual Merge \/ Edit/i })).not.toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: /Take Right/i }));
    expect(await screen.findByText("Patch collision on conflict A")).toBeInTheDocument();

    // Switch directly to conflict B (whose diff is still loading)
    rerender(
      <ConflictDiffDrawer
        conflict={conflictB}
        patches={[samplePatch]}
        onClose={vi.fn()}
        onResolved={vi.fn()}
      />,
    );

    expect(screen.getByText("tech_merge_b")).toBeInTheDocument();
    expect(screen.queryByText("Patch collision on conflict A")).not.toBeInTheDocument();
    expect(screen.queryByText(/unique_left_text_from_conflict_a/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Manual Merge \/ Edit/i })).toBeDisabled();
  });

  it("ScriptImpactPanel does not strand Scanning state or drop scan results if Show Ignored is toggled mid-scan", async () => {
    const initialCached: ScriptImpactReportDto = {
      scanned: true,
      playset_slug: "default",
      generated_at: "2026-12-20T00:00:00Z",
      elapsed_ms: 5,
      affected_mod_count: 1,
      scanned_file_count: 2,
      truncated: false,
      total_findings: 0,
      ignored_count: 1,
      summary: { total: 0 },
      override_groups: [],
      findings: [],
    };
    const freshScannedActiveOnly: ScriptImpactReportDto = {
      ...initialCached,
      total_findings: 1,
      summary: { total: 1, missing_reference: 1 },
      findings: [
        {
          finding_id: "si_fresh",
          kind: "missing_reference",
          severity: "error",
          tier: "script",
          rule: "REF",
          affected_layer: 1,
          affected_mod: "Alpha Overhaul",
          affected_registry_id: "mod/ugc_101.mod",
          winning_layer: 2,
          winning_mod: "Beta Balance",
          winning_registry_id: "mod/ugc_202.mod",
          category: "common/technology",
          symbol: "tech_fresh_scan_hit",
          conflict_id: null,
          source_relpath: "common/technology/01_alpha.txt",
          title: "Fresh scan missing tech",
          detail: "Found by scan.",
          call_site_count: 1,
          sample_call_sites: [],
          ignored: false,
        },
      ],
    };
    const freshScannedWithIgnored: ScriptImpactReportDto = {
      ...freshScannedActiveOnly,
      findings: [
        ...freshScannedActiveOnly.findings,
        {
          ...freshScannedActiveOnly.findings[0],
          finding_id: "si_ig_1",
          symbol: "tech_fresh_ignored",
          title: "Fresh scan ignored tech",
          ignored: true,
        },
      ],
    };

    let scanDone = false;
    let resolveScan: (val: ScriptImpactReportDto) => void = () => {};
    vi.mocked(api.fetchScriptImpact).mockImplementation(async (includeIgnored?: boolean) => {
      if (!scanDone) {
        return initialCached;
      }
      return includeIgnored ? freshScannedWithIgnored : freshScannedActiveOnly;
    });
    vi.mocked(api.scanScriptImpact).mockImplementation(
      () =>
        new Promise<ScriptImpactReportDto>((resolve) => {
          resolveScan = (val) => {
            scanDone = true;
            resolve(val);
          };
        }),
    );

    render(
      <ScriptImpactPanel
        activePlaysetSlug="default"
        onInspectMod={vi.fn()}
        onJumpToConflicts={vi.fn()}
      />,
    );

    const rescanBtn = await screen.findByRole("button", { name: /Re-scan Script Impact/i });
    fireEvent.click(rescanBtn);
    expect(screen.getByRole("button", { name: /Scanning/i })).toBeDisabled();

    // User clicks Show Ignored while scan is still running
    fireEvent.click(screen.getByRole("button", { name: /Show Ignored \(1\)/i }));

    // Now the scan completes -> must NOT leave Scanning stuck disabled, and must show fresh scan results (including ignored since Show Ignored is now ON)!
    resolveScan(freshScannedActiveOnly);

    expect(
      await screen.findByRole("button", { name: /Re-scan Script Impact/i }),
    ).not.toBeDisabled();
    expect(await screen.findByText("Fresh scan missing tech")).toBeInTheDocument();
    expect(await screen.findByText("Fresh scan ignored tech")).toBeInTheDocument();
  });

  it("ScriptImpactPanel ignores a slower Show Ignored response when toggled rapidly back off", async () => {
    const siActive: ScriptImpactReportDto = {
      scanned: true,
      playset_slug: "default",
      generated_at: "2026-12-20T00:00:00Z",
      elapsed_ms: 10,
      affected_mod_count: 1,
      scanned_file_count: 4,
      truncated: false,
      total_findings: 1,
      ignored_count: 1,
      summary: { missing_reference: 1 },
      override_groups: [],
      findings: [
        {
          finding_id: "si_active",
          kind: "missing_reference",
          severity: "error",
          tier: "script",
          rule: "REF",
          affected_layer: 1,
          affected_mod: "Alpha Overhaul",
          affected_registry_id: "mod/ugc_101.mod",
          winning_layer: 2,
          winning_mod: "Beta Balance",
          winning_registry_id: "mod/ugc_202.mod",
          category: "common/technology",
          symbol: "tech_active_only",
          conflict_id: null,
          source_relpath: "common/technology/01_alpha.txt",
          title: "Active missing tech",
          detail: "Missing technology.",
          call_site_count: 1,
          sample_call_sites: [],
          ignored: false,
        },
      ],
    };
    const siWithIgnored: ScriptImpactReportDto = {
      ...siActive,
      findings: [
        ...siActive.findings,
        {
          ...siActive.findings[0],
          finding_id: "si_ignored",
          symbol: "tech_stale_ignored",
          title: "Stale ignored tech",
          ignored: true,
        },
      ],
    };

    let resolveSlowShowIgnored: (val: ScriptImpactReportDto) => void = () => {};
    vi.mocked(api.fetchScriptImpact).mockImplementation((includeIgnored?: boolean) => {
      if (includeIgnored) {
        return new Promise<ScriptImpactReportDto>((resolve) => {
          resolveSlowShowIgnored = resolve;
        });
      }
      return Promise.resolve(siActive);
    });

    render(
      <ScriptImpactPanel
        activePlaysetSlug="default"
        onInspectMod={vi.fn()}
        onJumpToConflicts={vi.fn()}
      />,
    );

    expect(await screen.findByText("Active missing tech")).toBeInTheDocument();

    const toggleBtn = screen.getByRole("button", { name: /Show Ignored \(1\)/i });
    // Toggle ON (starts slow fetchScriptImpact(true)), then immediately toggle OFF (fast fetchScriptImpact())
    fireEvent.click(toggleBtn);
    fireEvent.click(toggleBtn);

    await waitFor(() => {
      expect(toggleBtn).toHaveAttribute("aria-pressed", "false");
    });

    // Resolve the slower earlier include_ignored=true request AFTER the OFF request already settled
    resolveSlowShowIgnored?.(siWithIgnored);
    await new Promise((r) => setTimeout(r, 30));

    expect(screen.queryByText("Stale ignored tech")).not.toBeInTheDocument();
  });
});

describe("ConflictDiffDrawer inline Disable buttons", () => {
  const samplePatch: PatchSummary = {
    slug: "compat-patch",
    name: "Compat Patch",
    description: "",
    supported_version: "4.5.*",
    tags: [],
    entry_count: 0,
    latest_sha: null,
    last_deployed_sha: null,
    deployed: false,
    needs_deploy: false,
    registry_id: "mod/codex_patch_compat-patch.mod",
  };

  function makeVanillaAndTwoModsConflict(
    overrides: Partial<ConflictRecordDto> = {},
  ): ConflictRecordDto {
    return {
      conflict_id: "c_dis_1",
      tier: "object",
      scope: "mod_conflict",
      rule: "LIOS",
      category: "common/technology",
      key: "tech_dis_1",
      resolution_reason: "ASCII filename sorting (LIOS)",
      identical: false,
      winner_layer: 2,
      losing_layers: [0, 1],
      accepted: false,
      resolution_fingerprint: "fp_dis_1",
      timeline: [
        {
          layer_index: 0,
          mod_name: "Vanilla",
          registry_id: "vanilla",
          relpath: "common/technology/00_vanilla.txt",
          start_line: 1,
          end_line: 10,
          status: "overridden",
          normalized_hash: "hv",
        },
        {
          layer_index: 1,
          mod_name: "Alpha Overhaul",
          registry_id: "mod/ugc_101.mod",
          relpath: "common/technology/01_alpha.txt",
          start_line: 1,
          end_line: 10,
          status: "overridden",
          normalized_hash: "ha",
        },
        {
          layer_index: 2,
          mod_name: "Beta Balance",
          registry_id: "mod/ugc_202.mod",
          relpath: "common/technology/99_beta.txt",
          start_line: 1,
          end_line: 10,
          status: "winner",
          normalized_hash: "hb",
        },
      ],
      ...overrides,
    };
  }

  it("never renders Disable on Vanilla (L0), calls onDisableMod for mod layers, and closes on success", async () => {
    const conflict = makeVanillaAndTwoModsConflict();
    vi.mocked(api.getConflictDiff).mockResolvedValue({
      conflict_id: conflict.conflict_id,
      left_layer: 1,
      right_layer: 2,
      left_text: "a = 1",
      right_text: "a = 2",
      timeline: conflict.timeline,
    });
    const onDisableMod = vi.fn().mockResolvedValue({ ok: true });
    const onClose = vi.fn();

    render(
      <ConflictDiffDrawer
        conflict={conflict}
        patches={[samplePatch]}
        onClose={onClose}
        onResolved={vi.fn()}
        enabledModIds={new Set(["vanilla", "mod/ugc_101.mod", "mod/ugc_202.mod"])}
        onDisableMod={onDisableMod}
      />,
    );

    const disableButtons = await screen.findAllByRole("button", { name: /^Disable$/i });
    expect(disableButtons).toHaveLength(2);
    expect(disableButtons[0]).toHaveAttribute(
      "title",
      'Disable "Alpha Overhaul" in active playset',
    );
    expect(disableButtons[1]).toHaveAttribute(
      "title",
      'Disable "Beta Balance" in active playset',
    );

    fireEvent.click(disableButtons[0]);
    await waitFor(() => {
      expect(onDisableMod).toHaveBeenCalledWith("mod/ugc_101.mod");
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });

  it("renders exact error string inline and keeps drawer open on disable failure", async () => {
    const conflict = makeVanillaAndTwoModsConflict();
    vi.mocked(api.getConflictDiff).mockResolvedValue({
      conflict_id: conflict.conflict_id,
      left_layer: 1,
      right_layer: 2,
      left_text: "a = 1",
      right_text: "a = 2",
      timeline: conflict.timeline,
    });
    const onDisableMod = vi
      .fn()
      .mockResolvedValue({ ok: false, error: "Cannot save playset: read-only" });
    const onClose = vi.fn();

    render(
      <ConflictDiffDrawer
        conflict={conflict}
        patches={[samplePatch]}
        onClose={onClose}
        onResolved={vi.fn()}
        enabledModIds={new Set(["mod/ugc_101.mod", "mod/ugc_202.mod"])}
        onDisableMod={onDisableMod}
      />,
    );

    const disableButtons = await screen.findAllByRole("button", { name: /^Disable$/i });
    fireEvent.click(disableButtons[1]);

    expect(await screen.findByText("Cannot save playset: read-only")).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("disables Take Left, Take Right, Manual Merge / Edit, Accept Resolution, Create, and sibling Disable buttons while disabling", async () => {
    const conflict = makeVanillaAndTwoModsConflict();
    vi.mocked(api.getConflictDiff).mockResolvedValue({
      conflict_id: conflict.conflict_id,
      left_layer: 1,
      right_layer: 2,
      left_text: "a = 1",
      right_text: "a = 2",
      timeline: conflict.timeline,
    });
    let resolveDisable: (val: DisableModResult) => void = () => {};
    const onDisableMod = vi.fn(
      () =>
        new Promise<DisableModResult>((resolve) => {
          resolveDisable = resolve;
        }),
    );

    const { rerender } = render(
      <ConflictDiffDrawer
        conflict={conflict}
        patches={[samplePatch]}
        onClose={vi.fn()}
        onResolved={vi.fn()}
        enabledModIds={new Set(["mod/ugc_101.mod", "mod/ugc_202.mod"])}
        onDisableMod={onDisableMod}
      />,
    );

    const manualMergeBtn = await screen.findByRole("button", { name: /Manual Merge \/ Edit/i });
    await waitFor(() => expect(manualMergeBtn).not.toBeDisabled());

    const takeLeftBtn = screen.getByRole("button", { name: /Take Left/i });
    const takeRightBtn = screen.getByRole("button", { name: /Take Right/i });
    const acceptBtn = screen.getByRole("button", { name: /Accept Resolution/i });
    const disableButtons = screen.getAllByRole("button", { name: /^Disable$/i });

    fireEvent.click(disableButtons[0]);

    await waitFor(() => {
      expect(takeLeftBtn).toBeDisabled();
      expect(takeRightBtn).toBeDisabled();
      expect(manualMergeBtn).toBeDisabled();
      expect(acceptBtn).toBeDisabled();
      for (const btn of disableButtons) {
        expect(btn).toBeDisabled();
      }
    });

    // Switch Target Patch dropdown to + New Patch... and verify inline Create button is also disabled
    fireEvent.change(screen.getByRole("combobox", { name: "Target Patch" }), {
      target: { value: "__new__" },
    });
    fireEvent.change(screen.getByPlaceholderText("New patch name..."), {
      target: { value: "Temp Patch" },
    });
    expect(screen.getByRole("button", { name: /^Create$/i })).toBeDisabled();

    resolveDisable({ ok: false, error: "Aborted" });
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /^Create$/i })).not.toBeDisabled();
      expect(acceptBtn).not.toBeDisabled();
    });

    // Also confirm re-rendering cleanly restores
    rerender(
      <ConflictDiffDrawer
        conflict={conflict}
        patches={[samplePatch]}
        onClose={vi.fn()}
        onResolved={vi.fn()}
        enabledModIds={new Set(["mod/ugc_101.mod", "mod/ugc_202.mod"])}
        onDisableMod={onDisableMod}
      />,
    );
  });

  it("ignores a stale disable result after rerendering with a different conflict", async () => {
    const conflictA = makeVanillaAndTwoModsConflict({
      conflict_id: "c_a",
      resolution_fingerprint: "fp_a",
      key: "tech_conflict_a",
    });
    const conflictB = makeVanillaAndTwoModsConflict({
      conflict_id: "c_b",
      resolution_fingerprint: "fp_b",
      key: "tech_conflict_b",
    });
    vi.mocked(api.getConflictDiff).mockImplementation(async (id) => ({
      conflict_id: id,
      left_layer: 1,
      right_layer: 2,
      left_text: "a = 1",
      right_text: "a = 2",
      timeline: conflictA.timeline,
    }));

    let resolveDisable: (val: DisableModResult) => void = () => {};
    const onDisableMod = vi.fn(
      () =>
        new Promise<DisableModResult>((resolve) => {
          resolveDisable = resolve;
        }),
    );
    const onClose = vi.fn();

    const { rerender } = render(
      <ConflictDiffDrawer
        conflict={conflictA}
        patches={[samplePatch]}
        onClose={onClose}
        onResolved={vi.fn()}
        enabledModIds={new Set(["mod/ugc_101.mod", "mod/ugc_202.mod"])}
        onDisableMod={onDisableMod}
      />,
    );

    const disableButtons = await screen.findAllByRole("button", { name: /^Disable$/i });
    fireEvent.click(disableButtons[0]);

    // User switches drawer to conflict B before conflict A's disable finishes
    rerender(
      <ConflictDiffDrawer
        conflict={conflictB}
        patches={[samplePatch]}
        onClose={onClose}
        onResolved={vi.fn()}
        enabledModIds={new Set(["mod/ugc_101.mod", "mod/ugc_202.mod"])}
        onDisableMod={onDisableMod}
      />,
    );

    expect(await screen.findByRole("heading", { name: "tech_conflict_b" })).toBeInTheDocument();

    resolveDisable({ ok: true });
    await waitFor(() => {
      expect(screen.getAllByRole("button", { name: /^Disable$/i })[0]).not.toBeDisabled();
    });
    expect(onClose).not.toHaveBeenCalled();

    // Also verify stale error does not leak onto the newly opened conflict
    let resolveErr: (val: DisableModResult) => void = () => {};
    onDisableMod.mockImplementationOnce(
      () =>
        new Promise<DisableModResult>((resolve) => {
          resolveErr = resolve;
        }),
    );
    fireEvent.click(screen.getAllByRole("button", { name: /^Disable$/i })[0]);
    rerender(
      <ConflictDiffDrawer
        conflict={conflictA}
        patches={[samplePatch]}
        onClose={onClose}
        onResolved={vi.fn()}
        enabledModIds={new Set(["mod/ugc_101.mod", "mod/ugc_202.mod"])}
        onDisableMod={onDisableMod}
      />,
    );
    resolveErr({ ok: false, error: "Stale disable failure" });
    await waitFor(() => {
      expect(screen.getAllByRole("button", { name: /^Disable$/i })[0]).not.toBeDisabled();
    });
    expect(screen.queryByText("Stale disable failure")).not.toBeInTheDocument();
  });
});

describe("ConflictsView auto-return", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  function makePageResponse(
    items: ConflictRecordDto[],
    overrides: Partial<{
      total: number;
      limit: number;
      offset: number;
      accepted_count: number;
      unaccepted_count: number;
    }> = {},
  ) {
    return {
      total: overrides.total ?? items.length,
      limit: overrides.limit ?? 50,
      offset: overrides.offset ?? 0,
      accepted_count: overrides.accepted_count ?? 0,
      unaccepted_count:
        overrides.unaccepted_count ?? items.filter((i) => !i.accepted).length,
      category_counts: [],
      items,
    };
  }

  it("does not auto-return on initial empty load (total === 0)", async () => {
    vi.mocked(api.listConflicts).mockResolvedValue(makePageResponse([]));
    const onFilterCleared = vi.fn();

    render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        onFilterCleared={onFilterCleared}
      />,
    );

    expect(await screen.findByText("No matching conflicts found")).toBeInTheDocument();
    expect(onFilterCleared).not.toHaveBeenCalled();
  });

  it("does not auto-return when mounting with a non-zero actionCompletedToken and total === 0", async () => {
    vi.mocked(api.listConflicts).mockResolvedValue(makePageResponse([]));
    const onFilterCleared = vi.fn();

    render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        actionCompletedToken={4}
        onFilterCleared={onFilterCleared}
      />,
    );

    expect(await screen.findByText("No matching conflicts found")).toBeInTheDocument();
    expect(onFilterCleared).not.toHaveBeenCalled();
  });

  it("does not auto-return when a manual filter edit yields total === 0 (even if a post-action check was pending)", async () => {
    const c1 = makeObjectConflict();
    let releaseActionFetch: (() => void) | null = null;
    let callCount = 0;

    vi.mocked(api.listConflicts).mockImplementation(async (params) => {
      callCount += 1;
      if (params.tier === "file") {
        return makePageResponse([]);
      }
      if (callCount === 2) {
        await new Promise<void>((resolve) => {
          releaseActionFetch = resolve;
        });
        return makePageResponse([]);
      }
      return makePageResponse([c1]);
    });
    const onFilterCleared = vi.fn();

    const { rerender } = render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        actionCompletedToken={0}
        onFilterCleared={onFilterCleared}
      />,
    );

    expect(await screen.findByText("tech_lasers_1")).toBeInTheDocument();

    // Start a post-action fetch, then manually edit the Tier filter before it settles.
    rerender(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        actionCompletedToken={1}
        onFilterCleared={onFilterCleared}
      />,
    );
    await waitFor(() => expect(callCount).toBe(2));

    fireEvent.change(screen.getByLabelText("Tier"), { target: { value: "file" } });
    expect(await screen.findByText("No matching conflicts found")).toBeInTheDocument();

    (releaseActionFetch as (() => void) | null)?.();
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(onFilterCleared).not.toHaveBeenCalled();
  });

  it("clears the pending flag when the post-action fetch fails so a later empty refresh does not auto-return", async () => {
    const c1 = makeObjectConflict();
    vi.mocked(api.listConflicts)
      .mockResolvedValueOnce(makePageResponse([c1]))
      .mockRejectedValueOnce(new ApiError(500, "Server exploded"))
      .mockResolvedValueOnce(makePageResponse([]));
    const onFilterCleared = vi.fn();

    const { rerender } = render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        refreshToken={0}
        actionCompletedToken={0}
        onFilterCleared={onFilterCleared}
      />,
    );

    expect(await screen.findByText("tech_lasers_1")).toBeInTheDocument();

    // Action completes, but refreshed fetch fails
    rerender(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        refreshToken={0}
        actionCompletedToken={1}
        onFilterCleared={onFilterCleared}
      />,
    );
    expect(await screen.findByText("Server exploded")).toBeInTheDocument();
    expect(onFilterCleared).not.toHaveBeenCalled();

    // Later unrelated refresh returns total === 0
    rerender(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        refreshToken={1}
        actionCompletedToken={1}
        onFilterCleared={onFilterCleared}
      />,
    );
    expect(await screen.findByText("No matching conflicts found")).toBeInTheDocument();
    expect(onFilterCleared).not.toHaveBeenCalled();
  });

  it("waits for redirected page fetch when post-action res.total > 0 && offset >= res.total and evaluates once", async () => {
    const c1 = makeObjectConflict({ conflict_id: "c_p1", key: "tech_page1" });
    const c2 = makeObjectConflict({ conflict_id: "c_p2", key: "tech_page2" });
    const c1Patched = makeObjectConflict({
      conflict_id: "c_p1",
      key: "tech_page1",
      patched_by: [
        {
          slug: "compat-patch",
          name: "Compat Patch",
          entry_id: "entry_1",
          deployed: false,
        },
      ],
    });
    let releaseRedirectedFetch: (() => void) | null = null;
    let actionIssued = false;

    vi.mocked(api.listConflicts).mockImplementation(async (params) => {
      if (!actionIssued) {
        if ((params.offset ?? 0) >= 50) {
          return makePageResponse([c2], { total: 51, offset: 50 });
        }
        return makePageResponse([c1], { total: 51, offset: 0 });
      }
      if ((params.offset ?? 0) >= 50) {
        // Now total shrank to 1 while user is still at offset 50 -> triggers redirect to 0
        return makePageResponse([], { total: 1, offset: 50 });
      }
      await new Promise<void>((resolve) => {
        releaseRedirectedFetch = resolve;
      });
      return makePageResponse([c1Patched], { total: 1, offset: 0 });
    });

    const onFilterCleared = vi.fn();
    const { rerender } = render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        actionCompletedToken={0}
        onFilterCleared={onFilterCleared}
      />,
    );

    expect(await screen.findByText("tech_page1")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Next/i }));
    expect(await screen.findByText("tech_page2")).toBeInTheDocument();

    actionIssued = true;
    rerender(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        actionCompletedToken={1}
        onFilterCleared={onFilterCleared}
      />,
    );

    // Wait for the redirected offset=0 fetch to start, and verify callback has NOT fired yet
    await waitFor(() => expect(releaseRedirectedFetch).not.toBeNull());
    expect(onFilterCleared).not.toHaveBeenCalled();

    (releaseRedirectedFetch as (() => void) | null)?.();
    await waitFor(() => expect(onFilterCleared).toHaveBeenCalledTimes(1));
  });

  it("triggers onFilterCleared on row accept when total becomes 0, stays put when unaccepted/unpatched rows remain, and ignores unaccept", async () => {
    const c1 = makeObjectConflict({ conflict_id: "c_1", key: "tech_one" });
    const c2 = makeObjectConflict({ conflict_id: "c_2", key: "tech_two" });
    const cAccepted = makeObjectConflict({
      conflict_id: "c_acc",
      key: "tech_acc",
      accepted: true,
    });
    const onFilterCleared = vi.fn();

    vi.mocked(api.acceptConflicts).mockResolvedValue({
      playset_slug: "default",
      accepted_added: 1,
      total_accepted: 1,
      added_fingerprints: ["fp_1"],
    });
    vi.mocked(api.unacceptConflicts).mockResolvedValue({
      playset_slug: "default",
      unaccepted_removed: 1,
      total_accepted: 0,
    });

    // Case 1: two rows -> accept one -> one unaccepted/unpatched row remains -> stay put
    vi.mocked(api.listConflicts)
      .mockResolvedValueOnce(makePageResponse([c1, c2]))
      .mockResolvedValueOnce(makePageResponse([c2]))
      .mockResolvedValueOnce(makePageResponse([]));

    const { unmount } = render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        onFilterCleared={onFilterCleared}
      />,
    );

    expect(await screen.findByText("tech_one")).toBeInTheDocument();
    const row1 = screen.getByText("tech_one").closest("tr")!;
    fireEvent.click(within(row1).getByRole("button", { name: /^Accept$/i }));

    await waitFor(() => expect(screen.queryByText("tech_one")).not.toBeInTheDocument());
    expect(screen.getByText("tech_two")).toBeInTheDocument();
    expect(onFilterCleared).not.toHaveBeenCalled();

    // Case 2: accept last remaining row -> refreshed total === 0 -> auto-return
    const row2 = screen.getByText("tech_two").closest("tr")!;
    fireEvent.click(within(row2).getByRole("button", { name: /^Accept$/i }));

    await waitFor(() => expect(onFilterCleared).toHaveBeenCalledTimes(1));
    unmount();

    // Case 3: unaccepting a row does NOT trigger onFilterCleared even if refreshed total === 0
    onFilterCleared.mockClear();
    vi.mocked(api.listConflicts)
      .mockResolvedValueOnce(makePageResponse([cAccepted]))
      .mockResolvedValueOnce(makePageResponse([]));

    render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        onFilterCleared={onFilterCleared}
      />,
    );

    expect(await screen.findByText("tech_acc")).toBeInTheDocument();
    const accRow = screen.getByText("tech_acc").closest("tr")!;
    fireEvent.click(within(accRow).getByRole("button", { name: /^Unaccept$/i }));

    expect(await screen.findByText("No matching conflicts found")).toBeInTheDocument();
    expect(onFilterCleared).not.toHaveBeenCalled();
  });

  it("triggers onFilterCleared on Accept Selected and Accept All Matching Filter when total becomes 0, and stays put when rows remain", async () => {
    const c1 = makeObjectConflict({ conflict_id: "c_1", key: "tech_one" });
    const c2 = makeObjectConflict({ conflict_id: "c_2", key: "tech_two" });
    const onFilterCleared = vi.fn();

    vi.mocked(api.acceptConflicts).mockResolvedValue({
      playset_slug: "default",
      accepted_added: 1,
      total_accepted: 1,
      added_fingerprints: ["fp_1"],
    });

    // Accept Selected leaving one row -> stays put; then Accept Selected clearing list -> returns
    vi.mocked(api.listConflicts)
      .mockResolvedValueOnce(makePageResponse([c1, c2]))
      .mockResolvedValueOnce(makePageResponse([c2]))
      .mockResolvedValueOnce(makePageResponse([]));

    const { unmount } = render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        onFilterCleared={onFilterCleared}
      />,
    );

    expect(await screen.findByText("tech_one")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: "Select conflict tech_one" }));
    fireEvent.click(screen.getByRole("button", { name: /Accept Selected \(1\)/i }));

    await waitFor(() => expect(screen.queryByText("tech_one")).not.toBeInTheDocument());
    expect(onFilterCleared).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("checkbox", { name: "Select conflict tech_two" }));
    fireEvent.click(screen.getByRole("button", { name: /Accept Selected \(1\)/i }));

    await waitFor(() => expect(onFilterCleared).toHaveBeenCalledTimes(1));
    unmount();

    // Accept All Matching Filter leaving one row -> stays put
    onFilterCleared.mockClear();
    vi.mocked(api.listConflicts)
      .mockResolvedValueOnce(makePageResponse([c1, c2], { unaccepted_count: 2 }))
      .mockResolvedValueOnce(makePageResponse([c2], { unaccepted_count: 1 }));

    const second = render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        onFilterCleared={onFilterCleared}
      />,
    );

    const acceptAll = await screen.findByRole("button", { name: /Accept All Matching Filter \(2\)/i });
    await waitFor(() => expect(acceptAll).not.toBeDisabled());
    fireEvent.click(acceptAll);

    await waitFor(() => expect(screen.queryByText("tech_one")).not.toBeInTheDocument());
    expect(screen.getByText("tech_two")).toBeInTheDocument();
    expect(onFilterCleared).not.toHaveBeenCalled();
    second.unmount();

    // Accept All Matching Filter clearing list -> returns
    onFilterCleared.mockClear();
    vi.mocked(api.listConflicts)
      .mockResolvedValueOnce(makePageResponse([c1], { unaccepted_count: 1 }))
      .mockResolvedValueOnce(makePageResponse([], { unaccepted_count: 0 }));

    render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        onFilterCleared={onFilterCleared}
      />,
    );

    const acceptAllLast = await screen.findByRole("button", {
      name: /Accept All Matching Filter \(1\)/i,
    });
    await waitFor(() => expect(acceptAllLast).not.toBeDisabled());
    fireEvent.click(acceptAllLast);

    await waitFor(() => expect(onFilterCleared).toHaveBeenCalledTimes(1));
  });

  it("evaluates actionCompletedToken allDealtWith across patched_by, accepted, partial, and multi-page results", async () => {
    const patched = makeObjectConflict({
      conflict_id: "c_patched",
      key: "tech_patched",
      accepted: false,
      patched_by: [
        {
          slug: "compat-patch",
          name: "Compat Patch",
          entry_id: "entry_1",
          deployed: false,
        },
      ],
    });
    const accepted = makeObjectConflict({
      conflict_id: "c_accepted",
      key: "tech_accepted",
      accepted: true,
      patched_by: [],
    });
    const raw = makeObjectConflict({
      conflict_id: "c_raw",
      key: "tech_raw",
      accepted: false,
      patched_by: [],
    });
    const onFilterCleared = vi.fn();

    // 1) All items on single full page are patched or accepted -> auto-return
    vi.mocked(api.listConflicts)
      .mockResolvedValueOnce(makePageResponse([raw, accepted]))
      .mockResolvedValueOnce(makePageResponse([patched, accepted]));

    const { rerender, unmount } = render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        actionCompletedToken={0}
        onFilterCleared={onFilterCleared}
      />,
    );
    expect(await screen.findByText("tech_raw")).toBeInTheDocument();

    rerender(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        actionCompletedToken={1}
        onFilterCleared={onFilterCleared}
      />,
    );
    await waitFor(() => expect(onFilterCleared).toHaveBeenCalledTimes(1));
    unmount();

    // 2) One row lacks both accepted and patched_by -> stay put
    onFilterCleared.mockClear();
    vi.mocked(api.listConflicts)
      .mockResolvedValueOnce(makePageResponse([raw, patched]))
      .mockResolvedValueOnce(makePageResponse([raw, patched]));

    const second = render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        actionCompletedToken={0}
        onFilterCleared={onFilterCleared}
      />,
    );
    expect(await screen.findByText("tech_raw")).toBeInTheDocument();
    second.rerender(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        actionCompletedToken={1}
        onFilterCleared={onFilterCleared}
      />,
    );
    await waitFor(() => expect(api.listConflicts).toHaveBeenCalledTimes(4));
    expect(onFilterCleared).not.toHaveBeenCalled();
    second.unmount();

    // 3) Multi-page (items.length < total) even when every visible item is patched/accepted -> stay put
    onFilterCleared.mockClear();
    vi.mocked(api.listConflicts)
      .mockResolvedValueOnce(makePageResponse([patched, accepted], { total: 60 }))
      .mockResolvedValueOnce(makePageResponse([patched, accepted], { total: 60 }));

    const third = render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        actionCompletedToken={0}
        onFilterCleared={onFilterCleared}
      />,
    );
    expect(await screen.findByText("tech_patched")).toBeInTheDocument();
    third.rerender(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
        actionCompletedToken={1}
        onFilterCleared={onFilterCleared}
      />,
    );
    await waitFor(() => expect(api.listConflicts).toHaveBeenCalledTimes(6));
    expect(onFilterCleared).not.toHaveBeenCalled();
  });
});

describe("FIOS_TRUNCATE row and diff drawer UI", () => {
  it("renders FIOS_TRUNCATE pill, Inspect Diff, and deduplicates truncated entry sharing a losing layer", async () => {
    const truncConflict: ConflictRecordDto = {
      conflict_id: "c_trunc_row",
      tier: "object",
      scope: "mod_conflict",
      rule: "FIOS_TRUNCATE",
      category: "common/solar_system_initializers",
      key: "sys_trunc_row",
      winner_layer: 1,
      losing_layers: [2],
      identical: false,
      resolution_reason: "FIOS_TRUNCATE first wins",
      timeline: [
        {
          layer_index: 1,
          mod_name: "Alpha Overhaul",
          registry_id: "mod/ugc_101.mod",
          relpath: "common/solar_system_initializers/00_a.txt",
          start_line: 1,
          end_line: 4,
          status: "winner",
          normalized_hash: "h1",
        },
        {
          layer_index: 2,
          mod_name: "Beta Balance",
          registry_id: "mod/ugc_202.mod",
          relpath: "common/solar_system_initializers/01_loaded.txt",
          start_line: 1,
          end_line: 4,
          status: "overridden",
          normalized_hash: "h2",
        },
        {
          layer_index: 2,
          mod_name: "Beta Balance",
          registry_id: "mod/ugc_202.mod",
          relpath: "common/solar_system_initializers/02_truncated.txt",
          start_line: 10,
          end_line: 14,
          status: "truncated",
          normalized_hash: "h3",
        },
      ],
    };

    vi.mocked(api.listConflicts).mockResolvedValue({
      items: [truncConflict],
      total: 1,
      offset: 0,
      limit: 25,
      accepted_count: 0,
      unaccepted_count: 1,
      category_counts: [],
    });
    render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
        activePlaysetSlug="default"
      />,
    );

    const row = (await screen.findByText("sys_trunc_row")).closest("tr")!;
    expect(within(row).getByText("FIOS_TRUNCATE")).toBeInTheDocument();
    expect(within(row).getByRole("button", { name: "Inspect Diff" })).toBeInTheDocument();
    expect(within(row).getByText("1 layer")).toBeInTheDocument();
  });

  it("shows truncated badge, advice banner, disables patch buttons, and hides Set Left/Right on shared-layer truncated rows", async () => {
    const truncConflict: ConflictRecordDto = {
      conflict_id: "c_trunc_drawer",
      tier: "object",
      scope: "mod_conflict",
      rule: "FIOS_TRUNCATE",
      category: "common/solar_system_initializers",
      key: "sys_trunc_drawer",
      winner_layer: 2,
      losing_layers: [3],
      identical: false,
      resolution_reason: "FIOS_TRUNCATE first wins",
      timeline: [
        {
          layer_index: 1,
          mod_name: "Early Truncated",
          registry_id: "mod/ugc_101.mod",
          relpath: "common/solar_system_initializers/00_t.txt",
          start_line: 5,
          end_line: 9,
          status: "truncated",
          normalized_hash: "h1",
        },
        {
          layer_index: 2,
          mod_name: "Winner Mod",
          registry_id: "mod/ugc_202.mod",
          relpath: "common/solar_system_initializers/01_w.txt",
          start_line: 1,
          end_line: 4,
          status: "winner",
          normalized_hash: "h2",
        },
        {
          layer_index: 3,
          mod_name: "Shared Layer Mod",
          registry_id: "mod/ugc_303.mod",
          relpath: "common/solar_system_initializers/02_loaded.txt",
          start_line: 1,
          end_line: 4,
          status: "overridden",
          normalized_hash: "h3",
        },
        {
          layer_index: 3,
          mod_name: "Shared Layer Mod",
          registry_id: "mod/ugc_303.mod",
          relpath: "common/solar_system_initializers/03_truncated.txt",
          start_line: 10,
          end_line: 14,
          status: "truncated",
          normalized_hash: "h4",
        },
      ],
    };

    const diffResp: ConflictDiffResponse = {
      conflict_id: "c_trunc_drawer",
      left_layer: 3,
      right_layer: 2,
      left_text: "sys_trunc_drawer = { a = 1 }",
      right_text: "sys_trunc_drawer = { a = 2 }",
      timeline: truncConflict.timeline,
    };
    vi.mocked(api.getConflictDiff).mockResolvedValue(diffResp);

    const patches: PatchSummary[] = [
      {
        slug: "p1",
        name: "Patch 1",
        description: "",
        supported_version: "",
        tags: [],
        entry_count: 0,
        latest_sha: null,
        last_deployed_sha: null,
        deployed: false,
        needs_deploy: false,
        registry_id: "mod/codex_patch_p1.mod",
      },
    ];

    render(
      <ConflictDiffDrawer
        conflict={truncConflict}
        patches={patches}
        onClose={vi.fn()}
        onResolved={vi.fn()}
      />,
    );

    expect(await screen.findByText(/~zz_restore\.txt/)).toBeInTheDocument();
    expect(screen.getAllByText("truncated").length).toBeGreaterThanOrEqual(2);

    const takeLeft = screen.getByRole("button", { name: /Take Left/i });
    const takeRight = screen.getByRole("button", { name: /Take Right/i });
    const manualMerge = screen.getByRole("button", { name: /Manual Merge \/ Edit/i });
    expect(takeLeft).toBeDisabled();
    expect(takeRight).toBeDisabled();
    expect(manualMerge).toBeDisabled();

    fireEvent.click(takeLeft);
    fireEvent.click(takeRight);
    expect(api.resolveConflictToPatch).not.toHaveBeenCalled();

    // Shared-layer truncated row hides Set Left / Set Right buttons
    const sharedTruncRow = screen
      .getByText("common/solar_system_initializers/03_truncated.txt")
      .closest("div.flex.flex-wrap") as HTMLElement;
    expect(within(sharedTruncRow).queryByRole("button", { name: /Set Left|Left/i })).toBeNull();
    expect(within(sharedTruncRow).queryByRole("button", { name: /Set Right|Right/i })).toBeNull();
  });

  it("opens with truncated layer as default Left when losing_layers is empty", async () => {
    const truncOnlyShare: ConflictRecordDto = {
      conflict_id: "c_trunc_only",
      tier: "object",
      scope: "duplicate_ok",
      rule: "FIOS_TRUNCATE",
      category: "common/solar_system_initializers",
      key: "sys_only_trunc",
      winner_layer: 2,
      losing_layers: [],
      identical: false,
      resolution_reason: "Earlier file truncated before reaching key",
      timeline: [
        {
          layer_index: 1,
          mod_name: "Truncated Mod",
          registry_id: "mod/ugc_101.mod",
          relpath: "common/solar_system_initializers/00_t.txt",
          start_line: 5,
          end_line: 9,
          status: "truncated",
          normalized_hash: "h1",
        },
        {
          layer_index: 2,
          mod_name: "Winner Mod",
          registry_id: "mod/ugc_202.mod",
          relpath: "common/solar_system_initializers/01_w.txt",
          start_line: 1,
          end_line: 4,
          status: "winner",
          normalized_hash: "h2",
        },
      ],
    };

    vi.mocked(api.getConflictDiff).mockResolvedValue({
      conflict_id: "c_trunc_only",
      left_layer: 1,
      right_layer: 2,
      left_text: "a",
      right_text: "b",
      timeline: truncOnlyShare.timeline,
    });

    render(
      <ConflictDiffDrawer
        conflict={truncOnlyShare}
        patches={[]}
        onClose={vi.fn()}
        onResolved={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(api.getConflictDiff).toHaveBeenCalledWith("c_trunc_only", 1, 2);
    });
  });
});
