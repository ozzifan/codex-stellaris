import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../api/client";
import type {
  CandidateScore,
  CandidatesReport,
  ConflictRecordDto,
  MergePreviewResponse,
  ModSummary,
  PatchDetail,
  PatchEntryDto,
  PlaysetDetail,
  PlaysetSummary,
  ScriptImpactReportDto,
  TechNodeDto,
} from "../api/types";
import { FixDependenciesModal } from "../components/FixDependenciesModal";
import { ManualMergeModal } from "../components/ManualMergeModal";
import { ModalShell } from "../components/ModalShell";
import { ModInspectorDrawer } from "../components/ModInspectorDrawer";
import { PlaysetCompareModal } from "../components/PlaysetCompareModal";
import { PlaysetHistoryModal } from "../components/PlaysetHistoryModal";
import { ScriptImpactPanel } from "../components/ScriptImpactPanel";
import { TopBar } from "../components/TopBar";
import { CatalogView } from "../views/CatalogView";
import { ConflictsView } from "../views/ConflictsView";
import { LoadOrderView } from "../views/LoadOrderView";
import { TechWhiteboardView } from "../views/TechWhiteboardView";
import { ValidateView } from "../views/ValidateView";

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
      getCatalogCategories: vi.fn(),
      getCatalogEntries: vi.fn(),
      getTechTree: vi.fn(),
      getTechSubgraph: vi.fn(),
      getModDetail: vi.fn(),
      listPatches: vi.fn(),
      listConflicts: vi.fn(),
      fetchScriptImpact: vi.fn(),
      scanScriptImpact: vi.fn(),
      getConflictMergePreview: vi.fn(),
      resolveConflictToPatch: vi.fn(),
      listPlaysetSnapshots: vi.fn(),
      createPlaysetSnapshot: vi.fn(),
      restorePlaysetSnapshot: vi.fn(),
      comparePlaysets: vi.fn(),
      getPlayset: vi.fn(),
      createPlayset: vi.fn(),
      previewFixDependencies: vi.fn(),
      applyFixDependencies: vi.fn(),
      runWhatIfSimulation: vi.fn(),
      fetchValidateCandidates: vi.fn(),
      scanValidateCandidates: vi.fn(),
      getErrorLogReport: vi.fn(),
      pinErrorLogBaseline: vi.fn(),
      clearErrorLogPin: vi.fn(),
      openSteamWorkshop: vi.fn(),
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

const SAMPLE_MODS: ModSummary[] = [
  {
    registry_id: "mod_1",
    name: "Alpha Mod",
    supported_version: "3.14.*",
    version_status: "compatible",
    remote_file_id: "12345",
    tags: [],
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
  },
];

describe("Views smoke tests", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.history.replaceState({}, "", "/");
    vi.mocked(api.getErrorLogReport).mockResolvedValue({
      log_available: false,
      playset_slug: null,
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
  });

  afterEach(() => {
    window.history.replaceState({}, "", "/");
  });

  it("CatalogView renders curated categories with Other Folders collapsed by default and expands on click", async () => {
    vi.mocked(api.getCatalogCategories).mockResolvedValue({
      categories: [
        {
          id: "technology",
          name: "Technology",
          folders: ["common/technology"],
          count: 12,
          curated: true,
        },
        {
          id: "common/defines",
          name: "common/defines",
          folders: ["common/defines"],
          count: 3,
          curated: false,
        },
      ],
    });
    vi.mocked(api.getCatalogEntries).mockResolvedValue({
      total: 1,
      limit: 50,
      offset: 0,
      items: [
        {
          category: "common/technology",
          category_id: "technology",
          object_id: "tech_lasers_1",
          name: "Red Lasers",
          description: "Basic laser weapon.",
          kind: "technology",
          winner_layer: 0,
          winner_mod: "Vanilla",
          winner_registry_id: "vanilla",
          relpath: "common/technology/00_phys_tech.txt",
          conflict_id: null,
          layer_count: 1,
        },
      ],
    });

    render(<CatalogView mods={SAMPLE_MODS} onInspectEntity={vi.fn()} />);

    expect(await screen.findByRole("button", { name: /Technology/i })).toBeInTheDocument();
    expect(await screen.findByText("Red Lasers")).toBeInTheDocument();

    const otherFoldersBtn = screen.getByRole("button", { name: /Other Folders \(1\)/i });
    expect(otherFoldersBtn).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /common\/defines/i })).not.toBeInTheDocument();

    fireEvent.click(otherFoldersBtn);
    expect(await screen.findByRole("button", { name: /common\/defines/i })).toBeInTheDocument();
  });

  it("TechWhiteboardView does not redraw cards on hover or scroll and rewires from the keyboard (SC-506, SC-608, SC-610)", async () => {
    window.history.replaceState({}, "", "/?view=tech-whiteboard");
    let cardReads = 0;
    const tech = (tech_id: string): TechNodeDto =>
      Object.defineProperty(
        {
          tech_id,
          name: `Name ${tech_id}`,
          description: "",
          area: "physics",
          tier: 1,
          raw_tier: "1",
          cost: 1,
          raw_cost: "1",
          category: [],
          is_dangerous: false,
          levels: null,
          winner_layer: 0,
          winner_mod: "Vanilla",
          relpath: "a.txt",
          prerequisites: [],
          has_complex_prerequisites: false,
          unlocks: [],
        } as unknown as TechNodeDto,
        "is_rare",
        { enumerable: true, get: () => { cardReads += 1; return false; } },
      );
    vi.mocked(api.getTechTree).mockResolvedValue({
      areas: ["physics"],
      max_tier: 1,
      total: 2,
      nodes: [tech("tech_a"), tech("tech_b")],
    });
    vi.mocked(api.listPatches).mockResolvedValue({ patches: [] });
    const { container } = render(<TechWhiteboardView />);
    const cardA = await screen.findByRole("button", { name: "Name tech_a" });
    const card = cardA.closest<HTMLElement>("[draggable]")!;

    cardReads = 0;
    fireEvent.mouseEnter(card);
    expect(cardReads).toBe(0);
    const rects = vi.spyOn(Element.prototype, "getBoundingClientRect");
    fireEvent.scroll(container.querySelector(".overflow-auto")!);
    expect(rects).not.toHaveBeenCalled();
    rects.mockRestore();

    fireEvent.click(within(card).getByRole("button", { name: /Rewire Prereqs/i }));
    fireEvent.click(screen.getByRole("button", { name: "Name tech_b: prerequisite of tech_a" }));
    expect(screen.getByTitle("Remove prerequisite tech_b")).toBeInTheDocument();
    const leave = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(leave);
    expect(leave.defaultPrevented).toBe(true);
    window.history.replaceState({}, "", "/");
  });

  it("TechWhiteboardView focus mode hides empty Tier columns", async () => {
    window.history.replaceState({}, "", "/?view=tech-whiteboard&tech=tech_a");

    const techA: TechNodeDto = {
      tech_id: "tech_a",
      name: "Tech A",
      description: "",
      area: "physics",
      tier: 1,
      raw_tier: "1",
      cost: 1000,
      raw_cost: "1000",
      category: [],
      is_rare: false,
      is_dangerous: false,
      levels: null,
      winner_layer: 0,
      winner_mod: "Vanilla",
      relpath: "common/technology/00_phys_tech.txt",
      prerequisites: [],
      has_complex_prerequisites: false,
      unlocks: ["tech_b"],
    };

    const techB: TechNodeDto = {
      ...techA,
      tech_id: "tech_b",
      name: "Tech B",
      tier: 3,
      raw_tier: "3",
      prerequisites: ["tech_a"],
      unlocks: [],
    };

    vi.mocked(api.getTechTree).mockResolvedValue({
      areas: ["physics"],
      max_tier: 5,
      total: 2,
      nodes: [techA, techB],
    });
    vi.mocked(api.getTechSubgraph).mockResolvedValue({
      root: "tech_a",
      nodes: [techA, techB],
      edges: [{ source: "tech_a", target: "tech_b" }],
      missing_prerequisites: [],
    });
    vi.mocked(api.listPatches).mockResolvedValue({ patches: [] });

    render(<TechWhiteboardView />);

    expect(await screen.findByText("Tech A")).toBeInTheDocument();
    expect(screen.getByText("Tech B")).toBeInTheDocument();
    expect(screen.getByText("Tier 1", { selector: "span" })).toBeInTheDocument();
    expect(screen.getByText("Tier 3", { selector: "span" })).toBeInTheDocument();

    expect(screen.queryByText("Tier 0", { selector: "span" })).not.toBeInTheDocument();
    expect(screen.queryByText("Tier 2", { selector: "span" })).not.toBeInTheDocument();
    expect(screen.queryByText("Tier 4", { selector: "span" })).not.toBeInTheDocument();
    expect(screen.queryByText("Tier 5", { selector: "span" })).not.toBeInTheDocument();
    expect(screen.queryByText("Untiered", { selector: "span" })).not.toBeInTheDocument();
  });

  it("LoadOrderView row edits stay with their row when the list is reordered (SC-511)", () => {
    const sep = (id: string) =>
      ({ type: "separator", registry_id: null, enabled: true, note: "", id, title: id,
        collapsed: false, color: null }) as const;
    const mod = (id: string) =>
      ({ type: "mod", registry_id: id, enabled: true, note: "", id: null, title: null,
        collapsed: false, color: null }) as const;
    const onUpdateItems = vi.fn();
    const view = (items: PlaysetDetail["items"]) => (
      <LoadOrderView
        playset={{ slug: "default", name: "Default", items } as unknown as PlaysetDetail}
        mods={SAMPLE_MODS}
        busyAction={null}
        onUpdateItems={onUpdateItems}
        onOpenImport={vi.fn()}
        onRefreshSteam={vi.fn()}
        onInspectMod={vi.fn()}
      />
    );
    const [a, b, m1, m2] = [sep("sep-a"), sep("sep-b"), mod("mod_1"), mod("mod_2")];
    const { rerender } = render(view([a, b, m1, m2]));

    fireEvent.click(screen.getAllByTitle("Rename separator")[0]);
    rerender(view([b, a, m1, m2]));
    fireEvent.change(screen.getByLabelText("Separator name"), { target: { value: "New" } });
    fireEvent.click(screen.getByLabelText("Save separator name"));
    expect(onUpdateItems.mock.lastCall![0]).toEqual([b, { ...a, title: "New" }, m1, m2]);

    fireEvent.click(screen.getAllByTitle("Move to Position")[0]);
    rerender(view([b, a, m2, m1]));
    const row = screen.getByLabelText("Target priority position").closest("[data-mod-row-id]");
    expect(row).toHaveAttribute("data-mod-row-id", "mod_1");

    fireEvent.click(screen.getAllByTitle("Move to Separator...")[0]);
    rerender(view([b, a, m1, m2]));
    const picker = screen.getByLabelText("Choose target separator").closest("[data-mod-row-id]");
    expect(picker).toHaveAttribute("data-mod-row-id", "mod_2");
  });

  it("LoadOrderView renders playset items cleanly", () => {
    const playset: PlaysetDetail = {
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

    render(
      <LoadOrderView
        playset={playset}
        mods={SAMPLE_MODS}
        busyAction={null}
        onUpdateItems={vi.fn()}
        onOpenImport={vi.fn()}
        onRefreshSteam={vi.fn()}
        onInspectMod={vi.fn()}
      />,
    );

    expect(screen.getByText("Alpha Mod")).toBeInTheDocument();
    expect(screen.getByPlaceholderText(/Search mods/i)).toBeInTheDocument();
  });

  it("ConflictsView renders conflict rows cleanly with mocked API payloads", async () => {
    const conflict: ConflictRecordDto = {
      conflict_id: "c1",
      tier: "object",
      scope: "mod_conflict",
      rule: "LIOS",
      category: "common/technology",
      key: "tech_lasers_1",
      resolution_reason: "Last in order wins",
      identical: false,
      winner_layer: 2,
      losing_layers: [1],
      timeline: [
        {
          layer_index: 2,
          mod_name: "Alpha Mod",
          registry_id: "mod_1",
          relpath: "common/technology/00_phys_tech.txt",
          start_line: 1,
          end_line: 10,
          status: "winner",
          normalized_hash: "abc",
        },
      ],
    };

    vi.mocked(api.listConflicts).mockResolvedValue({
      total: 1,
      limit: 50,
      offset: 0,
      items: [conflict],
    });

    render(
      <ConflictsView
        mods={SAMPLE_MODS}
        modFilter={null}
        onModFilterChange={vi.fn()}
        onSelectConflict={vi.fn()}
      />,
    );

    expect(screen.getByText("Conflict Filters")).toBeInTheDocument();
    expect(await screen.findByText("tech_lasers_1")).toBeInTheDocument();
    expect(screen.getAllByText("Alpha Mod").length).toBeGreaterThan(0);
  });

  it("ScriptImpactPanel renders un-scanned prompt and triggers scanScriptImpact on click", async () => {
    const unscanned: ScriptImpactReportDto = {
      scanned: false,
      playset_slug: "default",
      generated_at: "",
      elapsed_ms: 0,
      affected_mod_count: 0,
      scanned_file_count: 0,
      truncated: false,
      total_findings: 0,
      summary: {},
      override_groups: [],
      findings: [],
    };
    const scanned: ScriptImpactReportDto = {
      ...unscanned,
      scanned: true,
      generated_at: "2026-12-15T00:00:00Z",
      elapsed_ms: 12,
      scanned_file_count: 5,
    };

    vi.mocked(api.fetchScriptImpact).mockResolvedValue(unscanned);
    vi.mocked(api.scanScriptImpact).mockResolvedValue(scanned);

    render(
      <ScriptImpactPanel
        activePlaysetSlug="default"
        onInspectMod={vi.fn()}
        onJumpToConflicts={vi.fn()}
      />,
    );

    expect(await screen.findByText("Script Impact has not been scanned yet")).toBeInTheDocument();

    const scanButtons = screen.getAllByRole("button", { name: /Scan Script Impact/i });
    fireEvent.click(scanButtons[0]);

    expect(api.scanScriptImpact).toHaveBeenCalledTimes(1);
    expect(await screen.findByRole("button", { name: /Re-scan Script Impact/i })).toBeInTheDocument();
    expect(screen.getByText("No script impact issues detected in active mods.")).toBeInTheDocument();
  });

  it("ScriptImpactPanel renders override groups, filters by severity, expands call sites, and fires callbacks", async () => {
    const report: ScriptImpactReportDto = {
      scanned: true,
      playset_slug: "default",
      generated_at: "2026-12-15T00:00:00Z",
      elapsed_ms: 42,
      affected_mod_count: 1,
      scanned_file_count: 18,
      truncated: false,
      total_findings: 2,
      summary: {
        missing_reference: 1,
        broken_reference: 0,
        dropped_producer: 1,
        overridden_dependency: 0,
      },
      override_groups: [
        {
          affected_registry_id: "mod_a",
          affected_mod: "Mod A",
          winning_registry_id: "mod_b",
          winning_mod: "Mod B",
          finding_count: 2,
          symbols: ["my_flag", "tech_missing"],
        },
      ],
      findings: [
        {
          finding_id: "f_err",
          kind: "missing_reference",
          severity: "error",
          tier: "script",
          rule: "REF",
          affected_layer: 1,
          affected_mod: "Mod A",
          affected_registry_id: "mod_a",
          winning_layer: 2,
          winning_mod: "Mod B",
          winning_registry_id: "mod_b",
          category: "common/technology",
          symbol: "tech_missing",
          conflict_id: null,
          source_relpath: "common/technology/01_mod_a.txt",
          title: "Missing technology reference tech_missing",
          detail: "Technology tech_missing is referenced in prerequisites but not defined.",
          call_site_count: 1,
          sample_call_sites: [
            {
              relpath: "common/technology/01_mod_a.txt",
              line: 24,
              context: "prerequisites = { tech_missing }",
            },
          ],
        },
        {
          finding_id: "f_warn",
          kind: "dropped_producer",
          severity: "warning",
          tier: "object",
          rule: "LIOS",
          affected_layer: 1,
          affected_mod: "Mod A",
          affected_registry_id: "mod_a",
          winning_layer: 2,
          winning_mod: "Mod B",
          winning_registry_id: "mod_b",
          category: "common/buildings",
          symbol: "my_flag",
          conflict_id: "c_1",
          source_relpath: "common/buildings/01_mod_a.txt",
          title: "Dropped flag my_flag in winning override",
          detail: "Winning block omits set_country_flag = my_flag.",
          call_site_count: 1,
          sample_call_sites: [
            {
              relpath: "events/mod_a_events.txt",
              line: 88,
              context: "has_country_flag = my_flag",
            },
          ],
        },
      ],
    };

    vi.mocked(api.fetchScriptImpact).mockResolvedValue(report);

    const onInspectMod = vi.fn();
    const onJumpToConflicts = vi.fn();

    render(
      <ScriptImpactPanel
        activePlaysetSlug="default"
        onInspectMod={onInspectMod}
        onJumpToConflicts={onJumpToConflicts}
      />,
    );

    expect(await screen.findByText("Override Impact Summary")).toBeInTheDocument();
    expect(screen.getByText("1 pairs")).toBeInTheDocument();

    // Collapse and re-expand Override Impact Summary
    const overrideToggle = screen.getByRole("button", { name: /Override Impact Summary/i });
    fireEvent.click(overrideToggle);
    expect(screen.queryByText("tech_missing", { selector: "span" })).not.toBeInTheDocument();
    fireEvent.click(overrideToggle);
    expect(screen.getByText("tech_missing", { selector: "span" })).toBeInTheDocument();

    // Both findings visible initially
    expect(screen.getByText("Missing technology reference tech_missing")).toBeInTheDocument();
    expect(screen.getByText("Dropped flag my_flag in winning override")).toBeInTheDocument();

    // Filter to Warnings only
    fireEvent.click(screen.getByRole("button", { name: "Warnings" }));
    expect(screen.queryByText("Missing technology reference tech_missing")).not.toBeInTheDocument();
    expect(screen.getByText("Dropped flag my_flag in winning override")).toBeInTheDocument();

    // Expand the warning finding row to view call sites
    const expandBtn = screen.getByRole("button", { expanded: false });
    fireEvent.click(expandBtn);
    expect(screen.getByText("events/mod_a_events.txt:88")).toBeInTheDocument();
    expect(screen.getByText("has_country_flag = my_flag")).toBeInTheDocument();

    // Invoke Inspect Mod & View Conflicts callbacks
    fireEvent.click(screen.getAllByRole("button", { name: /Inspect Mod/i })[0]);
    expect(onInspectMod).toHaveBeenCalledWith("mod_a");

    fireEvent.click(screen.getAllByRole("button", { name: /View Conflicts/i })[0]);
    expect(onJumpToConflicts).toHaveBeenCalledWith("mod_a");
  });

  it("ManualMergeModal renders 3-way Smart Merge, disables Omit on required fields, assembles edits into Raw tab, and saves with extra_source_layers", async () => {
    const leftText = "country_event = {\n    id = my_event.1\n    title = left_title\n}";
    const rightText = "country_event = {\n    id = my_event.1\n    title = right_title\n}";
    const conflict: ConflictRecordDto = {
      conflict_id: "c_merge",
      tier: "object",
      scope: "mod_conflict",
      category: "events",
      key: "my_event.1",
      rule: "FIOS",
      resolution_reason: "ASCII filename sorting (FIOS)",
      identical: false,
      winner_layer: 1,
      losing_layers: [0, 2],
      patched_by: [],
      timeline: [
        {
          layer_index: 0,
          mod_name: "Vanilla",
          registry_id: "vanilla",
          relpath: "events/00_vanilla.txt",
          start_line: 1,
          end_line: 5,
          status: "overridden",
          normalized_hash: "h0",
        },
        {
          layer_index: 1,
          mod_name: "Mod A",
          registry_id: "mod_a",
          relpath: "events/01_mod_a.txt",
          start_line: 1,
          end_line: 6,
          status: "winner",
          normalized_hash: "h1",
        },
        {
          layer_index: 2,
          mod_name: "Mod B",
          registry_id: "mod_b",
          relpath: "events/02_mod_b.txt",
          start_line: 1,
          end_line: 6,
          status: "overridden",
          normalized_hash: "h2",
        },
      ],
    };

    const preview: MergePreviewResponse = {
      conflict_id: "c_merge",
      supported: true,
      reason: null,
      mode: "3way",
      base_layer: 0,
      left_layer: 1,
      right_layer: 2,
      header: "country_event = {",
      footer: "}",
      fields: [
        {
          key: "id",
          repeatable: false,
          required: true,
          status: "agreed",
          default_choice: "right",
          base_raw: "id = my_event.1",
          left_raw: "id = my_event.1",
          right_raw: "id = my_event.1",
          both_raw: null,
          both_warning: null,
        },
        {
          key: "option",
          repeatable: true,
          required: false,
          status: "auto_both",
          default_choice: "both",
          base_raw: "option = { name = base_opt }",
          left_raw: "option = { name = base_opt }\noption = { name = left_opt }",
          right_raw: "option = { name = base_opt }\noption = { name = right_opt }",
          both_raw:
            "option = { name = base_opt }\noption = { name = right_opt }\noption = { name = left_opt }",
          both_warning: null,
        },
        {
          key: "title",
          repeatable: false,
          required: false,
          status: "conflict",
          default_choice: "right",
          base_raw: "title = base_title",
          left_raw: "title = left_title",
          right_raw: "title = right_title",
          both_raw: "title = left_title\ntitle = right_title",
          both_warning: "Key 'title' is normally singular; keeping both may cause duplicate behavior.",
        },
      ],
      summary: { conflicts: 1, auto_merged: 1, agreed: 1 },
      default_merged_text:
        "country_event = {\n    id = my_event.1\n    option = { name = base_opt }\n    option = { name = right_opt }\n    option = { name = left_opt }\n    title = right_title\n}",
      var_warnings: [],
    };

    const mockEntry: PatchEntryDto = {
      entry_id: "e1",
      tier: "object",
      category: "events",
      key: "my_event.1",
      rule: "FIOS",
      conflict_id: "c_merge",
      source_mod: "Mod B",
      source_relpath: "events/02_mod_b.txt",
      target_filename: "!00_codex_my_patch.txt",
      content_kind: "text",
      local_vars: {},
      content: "country_event = {}",
      blob_path: null,
      updated_at: "2026-12-15T00:00:00Z",
    };

    const mockPatch: PatchDetail = {
      meta: {
        slug: "my_patch",
        name: "My Patch",
        description: "",
        supported_version: "3.14.*",
        tags: [],
        created_at: "2026-12-15T00:00:00Z",
        updated_at: "2026-12-15T00:00:00Z",
      },
      entries: [mockEntry],
      files: ["events/!00_codex_my_patch.txt"],
      latest_sha: "abc123",
      last_deployed_sha: null,
      deployed: false,
      needs_deploy: true,
      registry_id: "codex_patch_my_patch",
    };

    vi.mocked(api.getConflictMergePreview).mockResolvedValue(preview);
    vi.mocked(api.resolveConflictToPatch).mockResolvedValue({
      entry: mockEntry,
      patch: mockPatch,
    });

    const onClose = vi.fn();
    const onSaved = vi.fn();

    render(
      <ManualMergeModal
        open={true}
        conflict={conflict}
        patchSlug="my_patch"
        patchName="My Patch"
        leftLabel="Mod A"
        rightLabel="Mod B"
        leftLayer={1}
        rightLayer={2}
        leftText={leftText}
        rightText={rightText}
        initialSeedSide="right"
        onClose={onClose}
        onSaved={onSaved}
      />,
    );

    expect(await screen.findByText("3-Way (Base: Vanilla)")).toBeInTheDocument();
    expect(screen.getByText("Auto-Both")).toBeInTheDocument();

    const omitButtons = screen.getAllByRole("button", { name: "Omit" });
    expect(omitButtons[0]).toBeDisabled();
    expect(omitButtons[1]).not.toBeDisabled();

    // Pick Left for the 'title' conflict field (3rd field card)
    const leftButtons = screen.getAllByRole("button", { name: "Left" });
    fireEvent.click(leftButtons[leftButtons.length - 1]);

    // Switch to Raw Clausewitz Editor tab and verify assembled content
    fireEvent.click(screen.getByRole("tab", { name: /Raw Clausewitz Editor/i }));
    const rawEditor = screen.getByDisplayValue(/title = left_title/) as HTMLTextAreaElement;
    expect(rawEditor.value).toContain("option = { name = left_opt }");
    expect(rawEditor.value).toContain("option = { name = right_opt }");

    // Save and verify extra_source_layers is passed
    fireEvent.click(screen.getByRole("button", { name: /Save & Commit to Patch/i }));
    await waitFor(() => {
      expect(api.resolveConflictToPatch).toHaveBeenCalledWith(
        "my_patch",
        expect.objectContaining({
          conflict_id: "c_merge",
          source_layer: 2,
          extra_source_layers: [1],
          custom_content: expect.stringContaining("title = left_title"),
        }),
      );
    });
    expect(onSaved).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("ManualMergeModal falls back to Raw Clausewitz Editor with reason banner when supported is false", async () => {
    const leftText = "NDefines = { NGameplay = { TECH_COST = 1 } }";
    const rightText = "NDefines = { NGameplay = { TECH_COST = 2 } }";
    const conflict: ConflictRecordDto = {
      conflict_id: "c_unsupported",
      tier: "file",
      scope: "mod_conflict",
      category: "common/defines",
      key: "common/defines/00_defines.txt",
      rule: "LOAD_ORDER",
      resolution_reason: "Load order override",
      identical: false,
      winner_layer: 2,
      losing_layers: [1],
      patched_by: [],
      timeline: [],
    };

    vi.mocked(api.getConflictMergePreview).mockResolvedValue({
      conflict_id: "c_unsupported",
      supported: false,
      reason: "File-level Tier 1 conflicts cannot be field-merged.",
      mode: "2way",
      base_layer: null,
      left_layer: 1,
      right_layer: 2,
      header: "",
      footer: "",
      fields: [],
      summary: {},
      default_merged_text: "",
      var_warnings: [],
    });

    render(
      <ManualMergeModal
        open={true}
        conflict={conflict}
        patchSlug="my_patch"
        patchName="My Patch"
        leftLabel="Mod A"
        rightLabel="Mod B"
        leftLayer={1}
        rightLayer={2}
        leftText={leftText}
        rightText={rightText}
        onClose={vi.fn()}
        onSaved={vi.fn()}
      />,
    );

    expect(
      await screen.findByText("File-level Tier 1 conflicts cannot be field-merged."),
    ).toBeInTheDocument();
    expect(screen.getByText(/Smart Merge \(Experimental\) unavailable:/i)).toBeInTheDocument();

    const smartTab = screen.getByRole("tab", { name: /Smart Merge \(Experimental\)/i });
    const rawTab = screen.getByRole("tab", { name: /Raw Clausewitz Editor/i });
    expect(smartTab).toBeDisabled();
    expect(rawTab).toHaveAttribute("aria-selected", "true");
  });

  it("PlaysetHistoryModal lists snapshots, creates a named snapshot, triggers Compare vs Current, and triggers Restore", async () => {
    const snap1 = {
      snapshot_id: "20261215T000000Z_auto",
      slug: "default",
      name: "Default",
      created_at: "2026-12-15T00:00:00Z",
      reason: "auto_edit",
      label: "Before reorder",
      mod_count: 10,
      enabled_count: 8,
      items: [],
    };
    const snap2 = {
      snapshot_id: "20261215T000100Z_manual",
      slug: "default",
      name: "Default",
      created_at: "2026-12-15T00:01:00Z",
      reason: "manual",
      label: "Before ACOT",
      mod_count: 10,
      enabled_count: 8,
      items: [],
    };
    const snapFlip = {
      snapshot_id: "20261215T000030Z_pre_reorder_conflict",
      slug: "default",
      name: "Default",
      created_at: "2026-12-15T00:00:30Z",
      reason: "pre_reorder_conflict",
      label: "Before moving Alpha after Beta",
      mod_count: 10,
      enabled_count: 8,
      items: [],
    };

    vi.mocked(api.listPlaysetSnapshots)
      .mockResolvedValueOnce({ slug: "default", snapshots: [snap1, snapFlip] })
      .mockResolvedValueOnce({ slug: "default", snapshots: [snap2, snap1, snapFlip] });
    vi.mocked(api.createPlaysetSnapshot).mockResolvedValue(snap2);
    vi.mocked(api.restorePlaysetSnapshot).mockResolvedValue({
      restored_snapshot_id: snap1.snapshot_id,
      playset: {
        slug: "default",
        name: "Default",
        source: "manual",
        updated_at: "2026-12-15T00:00:00Z",
        items: [],
      },
    });

    const onClose = vi.fn();
    const onRestored = vi.fn();
    const onCompareSnapshot = vi.fn();

    render(
      <PlaysetHistoryModal
        open={true}
        playsetSlug="default"
        playsetName="Default"
        onClose={onClose}
        onRestored={onRestored}
        onCompareSnapshot={onCompareSnapshot}
      />,
    );

    expect(await screen.findByText("Before reorder")).toBeInTheDocument();
    expect(screen.getByText("Pre-Flip Order")).toBeInTheDocument();
    expect(screen.queryByText("pre_reorder_conflict")).not.toBeInTheDocument();
    expect(screen.getAllByText("8/10 enabled").length).toBeGreaterThan(0);

    fireEvent.change(screen.getByPlaceholderText(/Snapshot label/i), {
      target: { value: "Before ACOT" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save Snapshot/i }));

    await waitFor(() => {
      expect(api.createPlaysetSnapshot).toHaveBeenCalledWith("default", "Before ACOT");
    });
    expect(await screen.findByText("Before ACOT")).toBeInTheDocument();

    const compareButtons = screen.getAllByRole("button", { name: /Compare vs Current/i });
    fireEvent.click(compareButtons[1]);
    expect(onCompareSnapshot).toHaveBeenCalledWith(snap1.snapshot_id);

    const restoreButtons = screen.getAllByRole("button", { name: /^Restore$/i });
    fireEvent.click(restoreButtons[1]);

    await waitFor(() => {
      expect(api.restorePlaysetSnapshot).toHaveBeenCalledWith("default", snap1.snapshot_id);
    });
    expect(onRestored).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("PlaysetCompareModal opens in Side-by-Side Builder mode and renders Diff Summary counts and tabs", async () => {
    const playsets: PlaysetSummary[] = [
      {
        slug: "default",
        name: "Default",
        source: "manual",
        updated_at: "2026-12-15T00:00:00Z",
        mod_count: 5,
        enabled_count: 5,
      },
      {
        slug: "alt",
        name: "Alt Playset",
        source: "manual",
        updated_at: "2026-12-16T00:00:00Z",
        mod_count: 5,
        enabled_count: 3,
      },
    ];

    const mkItem = (registry_id: string, enabled = true) => ({
      type: "mod" as const,
      registry_id,
      enabled,
      note: "",
      id: null,
      title: null,
      collapsed: false,
      color: null,
    });

    const compareMods: ModSummary[] = [
      { ...SAMPLE_MODS[0], registry_id: "mod_common_1", name: "Common One" },
      { ...SAMPLE_MODS[0], registry_id: "mod_delta", name: "Delta UI" },
      { ...SAMPLE_MODS[0], registry_id: "mod_common_2", name: "Common Two" },
      { ...SAMPLE_MODS[0], registry_id: "mod_alpha", name: "Alpha Overhaul" },
      { ...SAMPLE_MODS[0], registry_id: "mod_beta", name: "Beta Expansion" },
      { ...SAMPLE_MODS[0], registry_id: "mod_gamma", name: "Gamma Patch" },
    ];

    vi.mocked(api.listPlaysetSnapshots).mockImplementation(async (slug: string) => ({
      slug,
      snapshots: [],
    }));
    vi.mocked(api.getPlayset).mockImplementation(async (slug: string) => {
      if (slug === "alt") {
        // Left (Source): mod_common_1 (#1), mod_delta (#2, disabled), mod_common_2 (#3), mod_gamma (#4, disabled, only in Left), mod_alpha (#5)
        return {
          slug: "alt",
          name: "Alt Playset",
          source: "manual",
          updated_at: "2026-12-16T00:00:00Z",
          items: [
            mkItem("mod_common_1", true),
            mkItem("mod_delta", false),
            mkItem("mod_common_2", true),
            mkItem("mod_gamma", false),
            mkItem("mod_alpha", true),
          ],
        };
      }
      // Right (Target "default"): mod_common_1 (#1), mod_delta (#2, enabled -> Toggled), mod_common_2 (#3), mod_alpha (#4 -> Moved from #5), mod_beta (#5 -> Added in Right)
      return {
        slug: "default",
        name: "Default",
        source: "manual",
        updated_at: "2026-12-15T00:00:00Z",
        items: [
          mkItem("mod_common_1", true),
          mkItem("mod_delta", true),
          mkItem("mod_common_2", true),
          mkItem("mod_alpha", true),
          mkItem("mod_beta", true),
        ],
      };
    });

    render(
      <PlaysetCompareModal
        open={true}
        currentSlug="default"
        playsets={playsets}
        mods={compareMods}
        onClose={vi.fn()}
      />,
    );

    const builderBtn = await screen.findByRole("button", { name: /Side-by-Side Builder/i });
    expect(builderBtn).toHaveAttribute("aria-pressed", "true");
    await waitFor(() => {
      expect(screen.getByLabelText("Left playset")).toHaveValue("alt");
      expect(screen.getByLabelText("Right playset")).toHaveValue("default");
    });

    expect(await screen.findByTestId("left-mod-row-mod_gamma")).toBeInTheDocument();
    expect(await screen.findByTestId("right-mod-row-mod_beta")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Diff Summary/i }));

    expect(await screen.findByText("2 unchanged")).toBeInTheDocument();
    expect(screen.getByText("Alpha Overhaul")).toBeInTheDocument();
    expect(screen.getByText("#5")).toBeInTheDocument();
    expect(screen.getByText("#4")).toBeInTheDocument();
    expect(screen.getByText("-1")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Added/i }));
    expect(screen.getByText("Beta Expansion")).toBeInTheDocument();
    expect(screen.getByText("#5")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Removed/i }));
    expect(screen.getByText("Gamma Patch")).toBeInTheDocument();
    expect(screen.getByText("was #4")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Toggled/i }));
    expect(screen.getByText("Delta UI")).toBeInTheDocument();
    expect(screen.getByText("disabled")).toBeInTheDocument();
    expect(screen.getByText("enabled")).toBeInTheDocument();
  });

  it("FixDependenciesModal renders jaccard badge, whatif_summary conflict deltas, strategy switching, and Apply Fix", async () => {
    vi.mocked(api.previewFixDependencies)
      .mockResolvedValueOnce({
        strategy_requested: "minimal",
        strategy_used: "move_requirements_up",
        moves: [
          {
            registry_id: "mod_ui",
            mod_name: "UI Overhaul Dynamic",
            from_pos: 12,
            to_pos: 3,
            direction: "up",
            anchor_registry_id: "mod_patch",
            anchor_mod_name: "UI Patch",
            match_kind: "jaccard",
            dependencies: ["UI Overhaul"],
          },
        ],
        reordered_items: [],
        baseline_enabled_order: ["mod_patch", "mod_ui"],
        plan_enabled_order: ["mod_ui", "mod_patch"],
        initial_late_count: 1,
        remaining_late_count: 0,
        cycles: [],
        whatif_summary: {
          resolved_conflicts_count: 2,
          new_conflicts_count: 0,
          winner_changed_count: 1,
        },
        simulated_enabled_order: ["mod_ui", "mod_patch"],
      })
      .mockResolvedValueOnce({
        strategy_requested: "move_dependents_down",
        strategy_used: "move_dependents_down",
        moves: [
          {
            registry_id: "mod_patch",
            mod_name: "UI Patch",
            from_pos: 3,
            to_pos: 12,
            direction: "down",
            anchor_registry_id: "mod_ui",
            anchor_mod_name: "UI Overhaul Dynamic",
            match_kind: "jaccard",
            dependencies: ["UI Overhaul"],
          },
        ],
        reordered_items: [],
        baseline_enabled_order: ["mod_patch", "mod_ui"],
        plan_enabled_order: ["mod_ui", "mod_patch"],
        initial_late_count: 1,
        remaining_late_count: 0,
        cycles: [],
        whatif_summary: {
          resolved_conflicts_count: 1,
          new_conflicts_count: 0,
          winner_changed_count: 1,
        },
        simulated_enabled_order: ["mod_ui", "mod_patch"],
      });

    vi.mocked(api.applyFixDependencies).mockResolvedValue({
      applied: true,
      plan: {
        strategy_requested: "move_dependents_down",
        strategy_used: "move_dependents_down",
        moves: [
          {
            registry_id: "mod_patch",
            mod_name: "UI Patch",
            from_pos: 3,
            to_pos: 12,
            direction: "down",
            anchor_registry_id: "mod_ui",
            anchor_mod_name: "UI Overhaul Dynamic",
            match_kind: "jaccard",
            dependencies: ["UI Overhaul"],
          },
        ],
        reordered_items: [],
        baseline_enabled_order: ["mod_patch", "mod_ui"],
        plan_enabled_order: ["mod_ui", "mod_patch"],
        initial_late_count: 1,
        remaining_late_count: 0,
        cycles: [],
      },
      playset: {
        slug: "default",
        name: "Default",
        source: "manual",
        updated_at: "2026-12-15T00:00:00Z",
        items: [],
      },
    });

    const onClose = vi.fn();
    const onApplied = vi.fn();

    render(
      <FixDependenciesModal
        open={true}
        playsetSlug="default"
        playsetName="Default"
        onClose={onClose}
        onApplied={onApplied}
      />,
    );

    expect(await screen.findByText("UI Overhaul Dynamic")).toBeInTheDocument();
    expect(screen.getByText("jaccard")).toBeInTheDocument();
    expect(screen.getByText("Resolved: 2")).toBeInTheDocument();
    expect(screen.getByText("New Conflicts: 0")).toBeInTheDocument();
    expect(screen.getByText("Winner Changed: 1")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Move Dependents Down/i }));
    await waitFor(() => {
      expect(api.previewFixDependencies).toHaveBeenCalledWith(
        "default",
        "move_dependents_down",
        true,
      );
    });
    expect(await screen.findByText("Resolved: 1")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Apply Fix/i }));
    await waitFor(() => {
      expect(api.applyFixDependencies).toHaveBeenCalledWith("default", "move_dependents_down");
    });
    expect(onApplied).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("FixDependenciesModal omits what-if conflict delta and passes false in Simple Mode", async () => {
    vi.mocked(api.previewFixDependencies).mockResolvedValueOnce({
      strategy_requested: "minimal",
      strategy_used: "move_requirements_up",
      moves: [
        {
          registry_id: "mod_patch",
          mod_name: "UI Patch",
          from_pos: 3,
          to_pos: 12,
          direction: "down",
          anchor_registry_id: "mod_ui",
          anchor_mod_name: "UI Overhaul Dynamic",
          match_kind: "jaccard",
          dependencies: ["UI Overhaul"],
        },
      ],
      reordered_items: [],
      baseline_enabled_order: ["mod_patch", "mod_ui"],
      plan_enabled_order: ["mod_ui", "mod_patch"],
      initial_late_count: 1,
      remaining_late_count: 0,
      cycles: [],
      whatif_summary: null,
      simulated_enabled_order: ["mod_ui", "mod_patch"],
    });

    render(
      <FixDependenciesModal
        open={true}
        playsetSlug="default"
        playsetName="Default"
        simpleMode={true}
        onClose={vi.fn()}
        onApplied={vi.fn()}
      />,
    );

    expect(await screen.findByText("UI Overhaul Dynamic")).toBeInTheDocument();
    expect(api.previewFixDependencies).toHaveBeenCalledWith("default", "minimal", false);
    expect(screen.queryByText(/What-If Conflict Delta/i)).not.toBeInTheDocument();
  });

  it("TopBar lets the user select a target game version or reset to Auto", async () => {
    const onSetTargetVersion = vi.fn().mockResolvedValue(undefined);
    const noopAsync = vi.fn().mockResolvedValue(undefined);
    render(
      <TopBar
        status={{
          paths: {
            game_dir: null,
            user_dir: null,
            workshop_dir: null,
            appworkshop_acf: null,
            errors: [],
          },
          game_version: {
            version: "Cygnus v4.5.4 (1b4f)",
            raw_version: "4.5.4",
            mods_compatibility_version: "4.5",
          },
          installed_game_version: {
            version: "Cygnus v4.5.4 (1b4f)",
            raw_version: "4.5.4",
            mods_compatibility_version: "4.5",
          },
          target_game_version: null,
          available_target_versions: ["4.6", "4.5", "4.4"],
          active_playset_slug: "default",
          active_playset_name: "Default",
          has_unapplied_changes: false,
          active_mods: 10,
          total_mods: 12,
          layer_count: 11,
          file_count: 100,
          object_count: 200,
          mod_conflicts: 0,
          vanilla_overrides: 0,
          vanilla_wins: 0,
          additive_merges: 0,
          duplicate_ok: 0,
          parse_warnings: [],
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
        onSetTargetVersion={onSetTargetVersion}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /vCygnus v4\.5\.4/i }));
    expect(screen.getByText("Target Game Version")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "4.6" }));
    await waitFor(() => {
      expect(onSetTargetVersion).toHaveBeenCalledWith("4.6");
    });

    fireEvent.click(screen.getByRole("button", { name: /vCygnus v4\.5\.4/i }));
    fireEvent.click(screen.getByRole("button", { name: /Auto \(Installed\)/i }));
    await waitFor(() => {
      expect(onSetTargetVersion).toHaveBeenCalledWith(null);
    });
  });

  it("CatalogView goes back to the last page when the results shrink below the offset (SC-606)", async () => {
    const row = (object_id: string) => ({
      category: "common/technology",
      category_id: "technology",
      object_id,
      name: object_id,
      description: "",
      kind: "entry",
      winner_layer: 0,
      winner_mod: "Vanilla",
      winner_registry_id: "vanilla",
      relpath: "a.txt",
      conflict_id: null,
      layer_count: 1,
    });
    vi.mocked(api.getCatalogCategories).mockResolvedValue({ categories: [] });
    let total = 120;
    vi.mocked(api.getCatalogEntries).mockImplementation(async (q) => {
      const offset = q?.offset ?? 0;
      return { total, limit: 50, offset, items: offset < total ? [row(`row_${offset}`)] : [] };
    });
    const view = (token: number) => (
      <CatalogView mods={SAMPLE_MODS} refreshToken={token} onInspectEntity={vi.fn()} />
    );
    const { rerender } = render(view(0));
    expect((await screen.findAllByText("row_0")).length).toBeGreaterThan(0);
    // The search box resets the page once, 220 ms after mounting.
    await new Promise((r) => setTimeout(r, 260));
    fireEvent.click(screen.getByRole("button", { name: /Next/i }));
    expect((await screen.findAllByText("row_50")).length).toBeGreaterThan(0);
    total = 20;
    rerender(view(1));
    expect((await screen.findAllByText("row_0")).length).toBeGreaterThan(0);
  });

  it("ModInspectorDrawer asks before dropping a notes draft and does not refetch for the same mod (SC-506, SC-510)", async () => {
    vi.mocked(api.getModDetail).mockResolvedValue(SAMPLE_MODS[0]);
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    const onClose = vi.fn();
    const drawer = (fallback: ModSummary) => (
      <ModInspectorDrawer
        registryId="mod_1"
        fallbackMod={fallback}
        onClose={onClose}
        onViewConflicts={vi.fn()}
      />
    );
    const { rerender } = render(drawer(SAMPLE_MODS[0]));
    await waitFor(() => expect(api.getModDetail).toHaveBeenCalledTimes(1));
    rerender(drawer({ ...SAMPLE_MODS[0] }));
    expect(api.getModDetail).toHaveBeenCalledTimes(1);

    fireEvent.change(screen.getByLabelText("Notes"), { target: { value: "draft" } });
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(onClose).not.toHaveBeenCalled();
    confirmSpy.mockReturnValue(true);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
    confirmSpy.mockRestore();
  });

  it("CatalogView ignores stale out-of-order getCatalogEntries responses (M8)", async () => {
    vi.mocked(api.getCatalogCategories).mockResolvedValue({
      categories: [
        { id: "technology", name: "Technology", folders: ["common/technology"], count: 1, curated: true },
        { id: "buildings", name: "Buildings", folders: ["common/buildings"], count: 1, curated: true },
      ],
    });

    type CatResp = Awaited<ReturnType<typeof api.getCatalogEntries>>;
    let resolveFirst!: (val: CatResp) => void;
    const firstPromise = new Promise<CatResp>((resolve) => {
      resolveFirst = resolve;
    });
    const secondResult: CatResp = {
      total: 1,
      limit: 50,
      offset: 0,
      items: [
        {
          category: "common/buildings",
          category_id: "buildings",
          object_id: "building_fresh",
          name: "Fresh Building",
          description: "",
          kind: "entry",
          winner_layer: 1,
          winner_mod: "Alpha Mod",
          winner_registry_id: "mod_1",
          relpath: "common/buildings/00_b.txt",
          conflict_id: null,
          layer_count: 1,
        },
      ],
    };

    vi.mocked(api.getCatalogEntries)
      .mockReturnValueOnce(firstPromise)
      .mockResolvedValueOnce(secondResult);

    render(<CatalogView mods={SAMPLE_MODS} refreshToken={0} onInspectEntity={vi.fn()} />);

    // Click second category before first request resolves
    fireEvent.click(await screen.findByRole("button", { name: /Buildings/i }));
    expect(await screen.findByText("Fresh Building")).toBeInTheDocument();

    // Now resolve stale first request; it must NOT overwrite Fresh Building
    resolveFirst({
      total: 1,
      limit: 50,
      offset: 0,
      items: [
        {
          category: "common/technology",
          category_id: "technology",
          object_id: "tech_stale",
          name: "Stale Tech",
          description: "",
          kind: "entry",
          winner_layer: 1,
          winner_mod: "Alpha Mod",
          winner_registry_id: "mod_1",
          relpath: "common/technology/00_t.txt",
          conflict_id: null,
          layer_count: 1,
        },
      ],
    });

    await waitFor(() => {
      expect(screen.getByText("Fresh Building")).toBeInTheDocument();
      expect(screen.queryByText("Stale Tech")).not.toBeInTheDocument();
    });
  });

  it("ModalShell guards drag-release on backdrop, traps Tab focus, restores focus, and ManualMergeModal confirms dirty close (N5)", async () => {
    const trigger = document.createElement("button");
    trigger.textContent = "Open Dialog";
    document.body.appendChild(trigger);
    trigger.focus();

    const onCloseShell = vi.fn();
    const { unmount } = render(
      <ModalShell ariaLabel="Focus Test" onClose={onCloseShell} panelClassName="p-4">
        <button type="button">First Action</button>
        <button type="button">Last Action</button>
      </ModalShell>,
    );

    const dialog = screen.getByRole("dialog", { name: "Focus Test" });
    const backdrop = dialog.parentElement as HTMLElement;
    const firstBtn = screen.getByRole("button", { name: "First Action" });
    const lastBtn = screen.getByRole("button", { name: "Last Action" });

    // Initial focus moved inside dialog; Tab wraps last -> first and Shift+Tab wraps first -> last
    expect(document.activeElement).toBe(firstBtn);
    lastBtn.focus();
    fireEvent.keyDown(window, { key: "Tab" });
    expect(document.activeElement).toBe(firstBtn);
    fireEvent.keyDown(window, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(lastBtn);

    // Drag starting inside dialog and ending as click on backdrop must NOT close
    fireEvent.mouseDown(firstBtn);
    fireEvent.click(backdrop);
    expect(onCloseShell).not.toHaveBeenCalled();

    // True backdrop press + click closes
    fireEvent.mouseDown(backdrop);
    fireEvent.click(backdrop);
    expect(onCloseShell).toHaveBeenCalledTimes(1);

    // Unmount restores focus to trigger
    unmount();
    expect(document.activeElement).toBe(trigger);
    trigger.remove();

    // Dirty ManualMergeModal prompts before discarding edits on Escape
    const conflict: ConflictRecordDto = {
      conflict_id: "c_dirty",
      tier: "file",
      scope: "mod_conflict",
      category: "common/defines",
      key: "common/defines/00_d.txt",
      rule: "LOAD_ORDER",
      resolution_reason: "Load order",
      identical: false,
      winner_layer: 2,
      losing_layers: [1],
      timeline: [],
    };
    vi.mocked(api.getConflictMergePreview).mockResolvedValue({
      conflict_id: "c_dirty",
      supported: false,
      reason: "Unsupported",
      mode: "2way",
      base_layer: null,
      left_layer: 1,
      right_layer: 2,
      header: "",
      footer: "",
      fields: [],
      summary: {},
      default_merged_text: "",
      var_warnings: [],
    });

    const onCloseMerge = vi.fn();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);

    render(
      <ManualMergeModal
        open={true}
        conflict={conflict}
        patchSlug="p1"
        patchName="Patch 1"
        leftLabel="Mod A"
        rightLabel="Mod B"
        leftLayer={1}
        rightLayer={2}
        leftText="a = 1"
        rightText="a = 2"
        onClose={onCloseMerge}
        onSaved={vi.fn()}
      />,
    );

    const editor = (await screen.findByDisplayValue("a = 2")) as HTMLTextAreaElement;
    fireEvent.change(editor, { target: { value: "a = 999" } });

    fireEvent.keyDown(window, { key: "Escape" });
    expect(confirmSpy).toHaveBeenCalledWith("Discard unsaved merge edits?");
    expect(onCloseMerge).not.toHaveBeenCalled();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onCloseMerge).toHaveBeenCalledTimes(1);
    confirmSpy.mockRestore();
  });

  it("LoadOrderView opens ModContextMenu on right-click for installed Workshop mod and closes on Escape", async () => {
    const workshopMod: ModSummary = {
      ...SAMPLE_MODS[0],
      registry_id: "mod/ugc_1121692237.mod",
      name: "UI Overhaul Dynamic",
      remote_file_id: "1121692237",
    };
    const otherMod: ModSummary = {
      ...SAMPLE_MODS[0],
      registry_id: "mod/local_helper.mod",
      name: "Local Helper",
      remote_file_id: null,
    };
    const playset: PlaysetDetail = {
      slug: "default",
      name: "Default",
      source: "manual",
      updated_at: "2026-12-18T00:00:00Z",
      items: [
        {
          type: "mod",
          registry_id: "mod/local_helper.mod",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
        {
          type: "mod",
          registry_id: "mod/ugc_1121692237.mod",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
        {
          type: "mod",
          registry_id: "mod/codex_patch_main.mod",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
      ],
    };

    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    const onSyncWorkshop = vi.fn().mockResolvedValue(undefined);
    const onInspectMod = vi.fn();
    const onViewConflicts = vi.fn();

    render(
      <LoadOrderView
        playset={playset}
        mods={[otherMod, workshopMod]}
        busyAction={null}
        onUpdateItems={vi.fn().mockResolvedValue(undefined)}
        onOpenImport={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onSyncWorkshop={onSyncWorkshop}
        onInspectMod={onInspectMod}
        onViewConflicts={onViewConflicts}
      />,
    );

    const row = screen.getByText("UI Overhaul Dynamic").closest("[tabindex='0']") as HTMLElement;
    expect(row).toBeTruthy();
    fireEvent.contextMenu(row, { clientX: 120, clientY: 160 });

    const menu = await screen.findByRole("menu");
    expect(menu).toBeInTheDocument();

    const steamLink = screen.getByRole("menuitem", { name: /Open in Steam/i });
    expect(steamLink).toHaveAttribute("href", "steam://url/CommunityFilePage/1121692237");

    const browserLink = screen.getByRole("menuitem", { name: /Open in Browser/i });
    expect(browserLink).toHaveAttribute(
      "href",
      "https://steamcommunity.com/sharedfiles/filedetails/?id=1121692237",
    );
    expect(browserLink).toHaveAttribute("target", "_blank");

    expect(screen.getByRole("menuitem", { name: /Copy Workshop ID/i })).not.toBeDisabled();
    expect(screen.getByRole("menuitem", { name: /Sync All Workshop Mods/i })).not.toBeDisabled();
    expect(screen.getByRole("menuitem", { name: /Disable Mod/i })).not.toBeDisabled();
    expect(screen.getByRole("menuitem", { name: /Inspect Mod Details/i })).not.toBeDisabled();
    expect(screen.getByRole("menuitem", { name: /View Mod Conflicts/i })).not.toBeDisabled();
    expect(screen.getByRole("menuitem", { name: /Move to Top/i })).not.toBeDisabled();
    expect(screen.getByRole("menuitem", { name: /Move to Bottom/i })).not.toBeDisabled();
    expect(screen.getByRole("menuitem", { name: /Remove from Playset/i })).not.toBeDisabled();

    fireEvent.click(screen.getByRole("menuitem", { name: /Copy Workshop ID/i }));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith("1121692237");
    });

    // Reopen and verify Escape closes menu
    fireEvent.contextMenu(row, { clientX: 120, clientY: 160 });
    expect(await screen.findByRole("menu")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("LoadOrderView enables Steam links on Not Installed Workshop row via actions button while disabling View Mod Conflicts", async () => {
    const playset: PlaysetDetail = {
      slug: "default",
      name: "Default",
      source: "manual",
      updated_at: "2026-12-18T00:00:00Z",
      items: [
        {
          type: "mod",
          registry_id: "mod/ugc_777888999.mod",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
      ],
    };

    render(
      <LoadOrderView
        playset={playset}
        mods={[]}
        busyAction={null}
        onUpdateItems={vi.fn().mockResolvedValue(undefined)}
        onOpenImport={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onInspectMod={vi.fn()}
        onViewConflicts={vi.fn()}
      />,
    );

    const actionsBtn = screen.getByRole("button", { name: /Mod actions/i });
    fireEvent.click(actionsBtn);

    expect(await screen.findByRole("menu")).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /Open in Steam/i })).toHaveAttribute(
      "href",
      "steam://url/CommunityFilePage/777888999",
    );
    expect(screen.getByRole("menuitem", { name: /Open in Browser/i })).toHaveAttribute(
      "href",
      "https://steamcommunity.com/sharedfiles/filedetails/?id=777888999",
    );
    expect(screen.getByRole("menuitem", { name: /Copy Workshop ID/i })).not.toBeDisabled();
    expect(screen.getByRole("menuitem", { name: /View Mod Conflicts/i })).toBeDisabled();
  });

  it("LoadOrderView disables Steam context menu items on local mod rows", async () => {
    const localMod: ModSummary = {
      ...SAMPLE_MODS[0],
      registry_id: "mod/local_custom.mod",
      name: "Local Custom Mod",
      remote_file_id: null,
      steam: null,
    };
    const playset: PlaysetDetail = {
      slug: "default",
      name: "Default",
      source: "manual",
      updated_at: "2026-12-18T00:00:00Z",
      items: [
        {
          type: "mod",
          registry_id: "mod/local_custom.mod",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
      ],
    };

    render(
      <LoadOrderView
        playset={playset}
        mods={[localMod]}
        busyAction={null}
        onUpdateItems={vi.fn().mockResolvedValue(undefined)}
        onOpenImport={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onInspectMod={vi.fn()}
        onViewConflicts={vi.fn()}
      />,
    );

    const row = screen.getByText("Local Custom Mod").closest("[tabindex='0']") as HTMLElement;
    fireEvent.contextMenu(row, { clientX: 100, clientY: 100 });

    expect(await screen.findByRole("menu")).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /Open in Steam/i })).toBeDisabled();
    expect(screen.getByRole("menuitem", { name: /Open in Browser/i })).toBeDisabled();
    expect(screen.getByRole("menuitem", { name: /Copy Workshop ID/i })).toBeDisabled();
  });

  it("LoadOrderView Remove from Playset uses true playset.items index when search filter hides row #0", async () => {
    const mod0: ModSummary = {
      ...SAMPLE_MODS[0],
      registry_id: "mod/alpha.mod",
      name: "Alpha Hidden",
      remote_file_id: null,
    };
    const mod1: ModSummary = {
      ...SAMPLE_MODS[0],
      registry_id: "mod/beta.mod",
      name: "Beta Target",
      remote_file_id: null,
    };
    const playset: PlaysetDetail = {
      slug: "default",
      name: "Default",
      source: "manual",
      updated_at: "2026-12-18T00:00:00Z",
      items: [
        {
          type: "mod",
          registry_id: "mod/alpha.mod",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
        {
          type: "mod",
          registry_id: "mod/beta.mod",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
      ],
    };

    const onUpdateItems = vi.fn().mockResolvedValue(undefined);

    render(
      <LoadOrderView
        playset={playset}
        mods={[mod0, mod1]}
        busyAction={null}
        onUpdateItems={onUpdateItems}
        onOpenImport={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onInspectMod={vi.fn()}
      />,
    );

    fireEvent.change(screen.getByPlaceholderText(/Search mods/i), {
      target: { value: "Beta" },
    });
    expect(screen.queryByText("Alpha Hidden")).not.toBeInTheDocument();

    const betaRow = screen.getByText("Beta Target").closest("[tabindex='0']") as HTMLElement;
    fireEvent.contextMenu(betaRow, { clientX: 80, clientY: 120 });
    fireEvent.click(await screen.findByRole("menuitem", { name: /Remove from Playset/i }));

    expect(onUpdateItems).toHaveBeenCalledTimes(1);
    expect(onUpdateItems).toHaveBeenCalledWith([playset.items[0]]);
  });

  it("ModContextMenu keeps keyboard focus on the moved mod's row after Move to Top", async () => {
    const makeItem = (registryId: string): PlaysetDetail["items"][number] => ({
      type: "mod",
      registry_id: registryId,
      enabled: true,
      note: "",
      id: null,
      title: null,
      collapsed: false,
      color: null,
    });
    const mods: ModSummary[] = [
      { ...SAMPLE_MODS[0], registry_id: "mod/alpha.mod", name: "Alpha Mod", remote_file_id: null },
      { ...SAMPLE_MODS[0], registry_id: "mod/beta.mod", name: "Beta Mod", remote_file_id: null },
    ];

    function Harness() {
      const [playset, setPlayset] = useState<PlaysetDetail>({
        slug: "default",
        name: "Default",
        source: "manual",
        updated_at: "2026-12-18T00:00:00Z",
        items: [makeItem("mod/alpha.mod"), makeItem("mod/beta.mod")],
      });
      return (
        <LoadOrderView
          playset={playset}
          mods={mods}
          busyAction={null}
          onUpdateItems={async (items) => {
            setPlayset((prev) => ({ ...prev, items }));
          }}
          onOpenImport={vi.fn()}
          onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
          onInspectMod={vi.fn()}
        />
      );
    }

    render(<Harness />);
    const betaRow = screen.getByText("Beta Mod").closest("[data-mod-row-id]") as HTMLElement;
    betaRow.focus();
    fireEvent.keyDown(betaRow, { key: "F10", shiftKey: true });
    fireEvent.click(await screen.findByRole("menuitem", { name: /Move to Top/i }));

    await waitFor(() => {
      const rows = Array.from(document.querySelectorAll<HTMLElement>("[data-mod-row-id]"));
      expect(rows[0].dataset.modRowId).toBe("mod/beta.mod");
      expect(document.activeElement).toBe(rows[0]);
    });
  });

  it("ModContextMenu closes when Tab is pressed", async () => {
    render(
      <LoadOrderView
        playset={{
          slug: "default",
          name: "Default",
          source: "manual",
          updated_at: "2026-12-18T00:00:00Z",
          items: [
            {
              type: "mod",
              registry_id: SAMPLE_MODS[0].registry_id,
              enabled: true,
              note: "",
              id: null,
              title: null,
              collapsed: false,
              color: null,
            },
          ],
        }}
        mods={[SAMPLE_MODS[0]]}
        busyAction={null}
        onUpdateItems={vi.fn().mockResolvedValue(undefined)}
        onOpenImport={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onInspectMod={vi.fn()}
      />,
    );
    const row = document.querySelector<HTMLElement>("[data-mod-row-id]") as HTMLElement;
    fireEvent.contextMenu(row, { clientX: 40, clientY: 40 });
    const item = await screen.findByRole("menuitem", { name: /Move to Top/i });
    fireEvent.keyDown(item, { key: "Tab" });
    await waitFor(() => {
      expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    });
  });

  it("LoadOrderView Add Mod picker inserts installed un-added mod immediately before trailing codex_patch_* items", () => {
    const modInPlayset: ModSummary = {
      ...SAMPLE_MODS[0],
      registry_id: "mod/ugc_100.mod",
      name: "Existing Mod",
      remote_file_id: "100",
    };
    const newMod: ModSummary = {
      ...SAMPLE_MODS[0],
      registry_id: "mod/ugc_200.mod",
      name: "Newly Synced Mod",
      remote_file_id: "200",
    };
    const patchMod: ModSummary = {
      ...SAMPLE_MODS[0],
      registry_id: "mod/codex_patch_alpha.mod",
      name: "Codex Patch Alpha",
      remote_file_id: null,
    };
    const playset: PlaysetDetail = {
      slug: "default",
      name: "Default",
      source: "manual",
      updated_at: "2026-12-18T00:00:00Z",
      items: [
        {
          type: "mod",
          registry_id: "mod/ugc_100.mod",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
        {
          type: "mod",
          registry_id: "mod/codex_patch_alpha.mod",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
      ],
    };

    const onUpdateItems = vi.fn().mockResolvedValue(undefined);

    render(
      <LoadOrderView
        playset={playset}
        mods={[modInPlayset, newMod, patchMod]}
        busyAction={null}
        onUpdateItems={onUpdateItems}
        onOpenImport={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onInspectMod={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /Add Mod/i }));
    const select = screen.getByRole("combobox", { name: /Select mod to add/i });
    expect(select).toHaveValue("mod/ugc_200.mod");

    fireEvent.click(screen.getByRole("button", { name: /Add to Playset/i }));

    expect(onUpdateItems).toHaveBeenCalledTimes(1);
    const updated = onUpdateItems.mock.calls[0][0] as PlaysetDetail["items"];
    expect(updated.map((i) => i.registry_id)).toEqual([
      "mod/ugc_100.mod",
      "mod/ugc_200.mod",
      "mod/codex_patch_alpha.mod",
    ]);
  });

  it("LoadOrderView Sync Workshop button calls onSyncWorkshop and disables when blocked_apply is true", () => {
    const playset: PlaysetDetail = {
      slug: "default",
      name: "Default",
      source: "manual",
      updated_at: "2026-12-18T00:00:00Z",
      items: [],
    };
    const onSyncWorkshop = vi.fn().mockResolvedValue(undefined);

    const { rerender } = render(
      <LoadOrderView
        playset={playset}
        mods={[]}
        busyAction={null}
        paradoxStatus={{ stellaris_running: false, launcher_running: false, blocked_apply: false }}
        onUpdateItems={vi.fn().mockResolvedValue(undefined)}
        onOpenImport={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onSyncWorkshop={onSyncWorkshop}
        onInspectMod={vi.fn()}
      />,
    );

    const syncBtn = screen.getByRole("button", { name: /Sync Workshop/i });
    expect(syncBtn).not.toBeDisabled();
    fireEvent.click(syncBtn);
    expect(onSyncWorkshop).toHaveBeenCalledTimes(1);

    rerender(
      <LoadOrderView
        playset={playset}
        mods={[]}
        busyAction={null}
        paradoxStatus={{ stellaris_running: true, launcher_running: false, blocked_apply: true }}
        onUpdateItems={vi.fn().mockResolvedValue(undefined)}
        onOpenImport={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onSyncWorkshop={onSyncWorkshop}
        onInspectMod={vi.fn()}
      />,
    );

    expect(screen.getByRole("button", { name: /Sync Workshop/i })).toBeDisabled();
  });

  it("ModInspectorDrawer renders Steam Workshop links for Not Installed ugc_<id>.mod rows", async () => {
    vi.mocked(api.getModDetail).mockRejectedValue(new Error("404"));

    render(
      <ModInspectorDrawer
        registryId="mod/ugc_777888999.mod"
        fallbackMod={null}
        onClose={vi.fn()}
        onViewConflicts={vi.fn()}
      />,
    );

    expect(await screen.findByText("Mod descriptor not found on disk.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open in Steam Workshop/i })).toHaveAttribute(
      "href",
      "steam://url/CommunityFilePage/777888999",
    );
    expect(screen.getByRole("link", { name: /Open in Browser/i })).toHaveAttribute(
      "href",
      "https://steamcommunity.com/sharedfiles/filedetails/?id=777888999",
    );
  });

  it("ModContextMenu supports Shift+F10, Arrow/Home/End navigation, outside pointerdown dismissal, targetSep actions, and clipboard fallback", async () => {
    const modA: ModSummary = {
      ...SAMPLE_MODS[0],
      registry_id: "mod/ugc_111.mod",
      name: "Mod A",
      remote_file_id: "111",
    };
    const modB: ModSummary = {
      ...SAMPLE_MODS[0],
      registry_id: "mod/ugc_222.mod",
      name: "Mod B",
      remote_file_id: "222",
    };
    const modC: ModSummary = {
      ...SAMPLE_MODS[0],
      registry_id: "mod/ugc_333.mod",
      name: "Mod C",
      remote_file_id: "333",
    };

    const playset: PlaysetDetail = {
      slug: "default",
      name: "Default",
      source: "manual",
      updated_at: "2026-12-18T00:00:00Z",
      items: [
        {
          type: "separator",
          registry_id: null,
          enabled: true,
          note: "",
          id: "sep-1",
          title: "Core",
          collapsed: false,
          color: "cyan",
        },
        {
          type: "mod",
          registry_id: "mod/ugc_111.mod",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
        {
          type: "separator",
          registry_id: null,
          enabled: true,
          note: "",
          id: "sep-2",
          title: "Patches",
          collapsed: false,
          color: "amber",
        },
        {
          type: "mod",
          registry_id: "mod/ugc_222.mod",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
      ],
    };

    const origClipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");
    Object.defineProperty(navigator, "clipboard", {
      value: undefined,
      configurable: true,
    });

    const onUpdateItems = vi.fn().mockResolvedValue(undefined);
    const onViewConflicts = vi.fn();

    try {
      render(
        <LoadOrderView
          playset={playset}
          mods={[modA, modB, modC]}
          busyAction={null}
          onUpdateItems={onUpdateItems}
          onOpenImport={vi.fn()}
          onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
          onInspectMod={vi.fn()}
          onViewConflicts={onViewConflicts}
        />,
      );

      // Flag "Core" separator as Target
      const flagButtons = screen.getAllByTitle(/Flag as Target Separator/i);
      fireEvent.click(flagButtons[0]);
      expect(screen.getByText(/Target: Core/i)).toBeInTheDocument();

      // Add Mod inserts at bottom of Target section ("Core", right before "Patches")
      fireEvent.click(screen.getByRole("button", { name: /Add Mod/i }));
      fireEvent.click(screen.getByRole("button", { name: /Add to Playset/i }));
      expect(onUpdateItems).toHaveBeenCalledWith([
        playset.items[0],
        playset.items[1],
        {
          type: "mod",
          registry_id: "mod/ugc_333.mod",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
        playset.items[2],
        playset.items[3],
      ]);

      // Focus Mod B row and open context menu via Shift+F10
      const modBRow = screen.getByText("Mod B").closest("[tabindex='0']") as HTMLElement;
      modBRow.focus();
      fireEvent.keyDown(modBRow, { key: "F10", shiftKey: true });

      expect(await screen.findByRole("menu")).toBeInTheDocument();
      const openSteamItem = screen.getByRole("menuitem", { name: /Open in Steam/i });
      const openBrowserItem = screen.getByRole("menuitem", { name: /Open in Browser/i });
      const removeItem = screen.getByRole("menuitem", { name: /Remove from Playset/i });

      expect(document.activeElement).toBe(openSteamItem);
      fireEvent.keyDown(window, { key: "ArrowDown" });
      expect(document.activeElement).toBe(openBrowserItem);
      fireEvent.keyDown(window, { key: "End" });
      expect(document.activeElement).toBe(removeItem);
      fireEvent.keyDown(window, { key: "Home" });
      expect(document.activeElement).toBe(openSteamItem);

      // Escape closes and returns focus to row
      fireEvent.keyDown(window, { key: "Escape" });
      expect(screen.queryByRole("menu")).not.toBeInTheDocument();
      expect(document.activeElement).toBe(modBRow);

      // Open again and verify Send to "Core", Move to Section…, and outside pointerdown dismissal
      fireEvent.contextMenu(modBRow, { clientX: 50, clientY: 50 });
      expect(screen.getByRole("menuitem", { name: 'Send to "Core"' })).toBeInTheDocument();
      expect(screen.getByRole("menuitem", { name: /Move to Section/i })).toBeInTheDocument();

      fireEvent.pointerDown(document.body);
      expect(screen.queryByRole("menu")).not.toBeInTheDocument();

      // Clicking ⋯ button toggles ModContextMenu open on first click and closed on second click (with pointerdown)
      const modBActionsBtn = screen.getByRole("button", { name: /Mod actions for Mod B/i });
      fireEvent.pointerDown(modBActionsBtn);
      fireEvent.click(modBActionsBtn);
      expect(await screen.findByRole("menu")).toBeInTheDocument();
      expect(modBActionsBtn).toHaveAttribute("aria-expanded", "true");

      fireEvent.pointerDown(modBActionsBtn);
      fireEvent.click(modBActionsBtn);
      expect(screen.queryByRole("menu")).not.toBeInTheDocument();
      expect(modBActionsBtn).toHaveAttribute("aria-expanded", "false");

      // Copy Workshop ID handles missing navigator.clipboard gracefully without crashing
      fireEvent.contextMenu(modBRow, { clientX: 50, clientY: 50 });
      fireEvent.click(screen.getByRole("menuitem", { name: /Copy Workshop ID/i }));
      expect(
        await screen.findByText(/Clipboard unavailable; Workshop ID is 222\./i),
      ).toBeInTheDocument();

      // Move to Section… opens inline section picker even while Target section is active
      fireEvent.contextMenu(modBRow, { clientX: 50, clientY: 50 });
      fireEvent.click(screen.getByRole("menuitem", { name: /Move to Section/i }));
      expect(screen.getByRole("combobox", { name: /Choose target separator/i })).toBeInTheDocument();
    } finally {
      if (origClipboard) {
        Object.defineProperty(navigator, "clipboard", origClipboard);
      } else {
        delete (navigator as { clipboard?: unknown }).clipboard;
      }
    }
  });

  it("Open in Steam links prevent default tab navigation and launch via api.openSteamWorkshop across context menu, row icon, and ModInspectorDrawer", async () => {
    const steamMod: ModSummary = {
      ...SAMPLE_MODS[0],
      registry_id: "mod/ugc_1121692237.mod",
      name: "UI Overhaul Dynamic",
      remote_file_id: "1121692237",
    };
    const playset: PlaysetDetail = {
      slug: "default",
      name: "Default",
      source: "manual",
      updated_at: "2026-12-20T00:00:00Z",
      items: [
        {
          type: "mod",
          registry_id: steamMod.registry_id,
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
      ],
    };
    const onNotify = vi.fn();
    (
      api as unknown as {
        openSteamWorkshop: ReturnType<typeof vi.fn>;
      }
    ).openSteamWorkshop.mockResolvedValue({
      status: "opened",
      workshop_id: "1121692237",
      uri: "steam://url/CommunityFilePage/1121692237",
    });

    const { unmount } = render(
      <LoadOrderView
        playset={playset}
        mods={[steamMod]}
        busyAction={null}
        onUpdateItems={vi.fn().mockResolvedValue(undefined)}
        onOpenImport={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onInspectMod={vi.fn()}
        onViewConflicts={vi.fn()}
        onNotify={onNotify}
      />,
    );

    // 1. Inline row "Open in Steam Workshop" icon link prevents browser navigation on click and middle-click
    const rowIconLink = screen.getByTitle("Open in Steam Workshop");
    const rowClick = new MouseEvent("click", { bubbles: true, cancelable: true, button: 0 });
    fireEvent(rowIconLink, rowClick);
    expect(rowClick.defaultPrevented).toBe(true);
    await waitFor(() => {
      expect(
        (api as unknown as { openSteamWorkshop: ReturnType<typeof vi.fn> }).openSteamWorkshop,
      ).toHaveBeenCalledWith("1121692237");
    });

    const rowAuxClick = new MouseEvent("auxclick", { bubbles: true, cancelable: true, button: 1 });
    fireEvent(rowIconLink, rowAuxClick);
    expect(rowAuxClick.defaultPrevented).toBe(true);
    await waitFor(() => {
      expect(
        (api as unknown as { openSteamWorkshop: ReturnType<typeof vi.fn> }).openSteamWorkshop,
      ).toHaveBeenCalledTimes(2);
    });

    // 2. Context menu "Open in Steam" item prevents browser navigation (both click and middle-click) and closes menu
    const row = screen.getByText("UI Overhaul Dynamic").closest("[tabindex='0']") as HTMLElement;
    fireEvent.contextMenu(row, { clientX: 100, clientY: 100 });
    const menuSteamLink = await screen.findByRole("menuitem", { name: /Open in Steam/i });
    const menuClick = new MouseEvent("click", { bubbles: true, cancelable: true, button: 0 });
    fireEvent(menuSteamLink, menuClick);
    expect(menuClick.defaultPrevented).toBe(true);
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();

    fireEvent.contextMenu(row, { clientX: 100, clientY: 100 });
    const menuSteamAux = await screen.findByRole("menuitem", { name: /Open in Steam/i });
    const auxClick = new MouseEvent("auxclick", { bubbles: true, cancelable: true, button: 1 });
    fireEvent(menuSteamAux, auxClick);
    expect(auxClick.defaultPrevented).toBe(true);
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    unmount();

    // 3. ModInspectorDrawer (installed mod + missing descriptor) prevents browser navigation and surfaces API errors via onNotify
    vi.mocked(api.getModDetail).mockResolvedValueOnce(steamMod);
    (
      api as unknown as {
        openSteamWorkshop: ReturnType<typeof vi.fn>;
      }
    ).openSteamWorkshop.mockRejectedValueOnce(new ApiError(500, "Steam client not found"));

    const drawerNotify = vi.fn();
    const { rerender } = render(
      <ModInspectorDrawer
        registryId={steamMod.registry_id}
        fallbackMod={steamMod}
        onClose={vi.fn()}
        onViewConflicts={vi.fn()}
        onNotify={drawerNotify}
      />,
    );

    const drawerLink = await screen.findByRole("link", { name: /Open in Steam Workshop/i });
    const drawerClick = new MouseEvent("click", { bubbles: true, cancelable: true, button: 0 });
    fireEvent(drawerLink, drawerClick);
    expect(drawerClick.defaultPrevented).toBe(true);
    await waitFor(() => {
      expect(drawerNotify).toHaveBeenCalledWith("err", "Steam client not found");
    });

    vi.mocked(api.getModDetail).mockRejectedValueOnce(new Error("404"));
    rerender(
      <ModInspectorDrawer
        registryId="mod/ugc_777888999.mod"
        fallbackMod={null}
        onClose={vi.fn()}
        onViewConflicts={vi.fn()}
        onNotify={drawerNotify}
      />,
    );
    expect(await screen.findByText("Mod descriptor not found on disk.")).toBeInTheDocument();
    const missingDrawerLink = screen.getByRole("link", { name: /Open in Steam Workshop/i });
    const missingClick = new MouseEvent("click", { bubbles: true, cancelable: true, button: 0 });
    fireEvent(missingDrawerLink, missingClick);
    expect(missingClick.defaultPrevented).toBe(true);

    // 4. LoadOrderView without onNotify falls back to inline toolError banner when openSteamWorkshop rejects
    (
      api as unknown as {
        openSteamWorkshop: ReturnType<typeof vi.fn>;
      }
    ).openSteamWorkshop.mockRejectedValueOnce(new ApiError(500, "No Steam URI handler registered"));
    render(
      <LoadOrderView
        playset={playset}
        mods={[steamMod]}
        busyAction={null}
        onUpdateItems={vi.fn().mockResolvedValue(undefined)}
        onOpenImport={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onInspectMod={vi.fn()}
        onViewConflicts={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByTitle("Open in Steam Workshop"));
    expect(await screen.findByText("No Steam URI handler registered")).toBeInTheDocument();
  });

  it("ValidateView keeps What-If state when apply fails and invalidates report on queue edits", async () => {
    const playset: PlaysetDetail = {
      slug: "default",
      name: "Default",
      source: "manual",
      updated_at: "2026-12-26T00:00:00Z",
      items: [
        { type: "mod", registry_id: "mod/a.mod", enabled: true, note: "", id: null, title: null, collapsed: false, color: null },
        { type: "mod", registry_id: "mod/b.mod", enabled: false, note: "", id: null, title: null, collapsed: false, color: null },
      ],
    };
    const mods: ModSummary[] = [
      { ...SAMPLE_MODS[0], registry_id: "mod/a.mod", name: "Mod A" },
      { ...SAMPLE_MODS[0], registry_id: "mod/b.mod", name: "Mod B" },
    ];
    const report = {
      summary: {
        baseline_conflicts: 0,
        simulated_conflicts: 0,
        new_conflicts: 0,
        resolved_conflicts: 0,
        winner_changes: 0,
        audit_delta: 0,
      },
      new_conflicts: [],
      resolved_conflicts: [],
      winner_changed: [],
      audit_delta: { new_findings: [], resolved_findings: [] },
      simulated_enabled_order: ["mod/a.mod", "mod/b.mod"],
    } as never;
    vi.mocked(api.runWhatIfSimulation).mockResolvedValue(report);

    const onApplySimulatedOrder = vi.fn().mockResolvedValue(false);
    render(
      <ValidateView
        activePlayset={playset}
        mods={mods}
        baselineReport={null}
        baselineLoading={false}
        busyAction={null}
        onRefreshBaseline={vi.fn()}
        onInspectMod={vi.fn()}
        onJumpToConflicts={vi.fn()}
        onJumpToPatchBuilder={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onApplySimulatedOrder={onApplySimulatedOrder}
        subTab="whatif"
      />,
    );

    // Queue Mod A for disable, run simulation
    fireEvent.click(screen.getByRole("checkbox", { name: /Mod A/i }));
    fireEvent.click(screen.getByRole("button", { name: /Run Simulation/i }));
    const applyBtn = await screen.findByRole("button", { name: /Apply Simulation to Playset/i });

    // Failed apply must keep the simulation report and queued selection
    fireEvent.click(applyBtn);
    await waitFor(() => expect(onApplySimulatedOrder).toHaveBeenCalledTimes(1));
    expect(screen.getByRole("button", { name: /Apply Simulation to Playset/i })).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /Mod A/i })).toBeChecked();

    // Editing the queue must invalidate the stale simulation report
    fireEvent.click(screen.getByRole("checkbox", { name: /Mod A/i }));
    expect(screen.queryByRole("button", { name: /Apply Simulation to Playset/i })).not.toBeInTheDocument();

    // An edit made while a simulation runs must discard its result
    let finish: (value: never) => void = () => {};
    vi.mocked(api.runWhatIfSimulation).mockReturnValue(new Promise<never>((resolve) => { finish = resolve; }));
    fireEvent.click(screen.getByRole("checkbox", { name: /Mod A/i }));
    fireEvent.click(screen.getByRole("button", { name: /Run Simulation/i }));
    fireEvent.click(screen.getByRole("checkbox", { name: /Mod A/i }));
    finish(report);
    expect(await screen.findByRole("button", { name: /Run Simulation/i })).toBeEnabled();
    expect(screen.queryByRole("button", { name: /Apply Simulation to Playset/i })).not.toBeInTheDocument();
  });

  describe("ValidateView Disabled-Mod Triage UX", () => {
    const basePlayset: PlaysetDetail = {
      slug: "default",
      name: "Default",
      source: "manual",
      updated_at: "2026-12-28T00:00:00Z",
      items: [
        { type: "mod", registry_id: "mod/enabled.mod", enabled: true, note: "", id: null, title: null, collapsed: false, color: null },
        { type: "mod", registry_id: "mod/disabled_a.mod", enabled: false, note: "", id: null, title: null, collapsed: false, color: null },
      ],
    };

    function makeCandidate(overrides: Partial<CandidateScore> = {}): CandidateScore {
      return {
        registry_id: "mod/disabled_a.mod",
        name: "Disabled Mod A",
        risk_tier: "Caution",
        reasons: ["Minor overlap"],
        mod_file_conflicts: 0,
        mod_object_conflicts: 1,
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
        in_playset: true,
        ...overrides,
      };
    }

    function makeReport(
      items: CandidateScore[],
      overrides: Partial<CandidatesReport> = {},
    ): CandidatesReport {
      const tier_counts = { Blocked: 0, Conflict: 0, Caution: 0, Clean: 0 };
      for (const item of items) {
        tier_counts[item.risk_tier] += 1;
      }
      return {
        scanned: true,
        total_candidates: items.length,
        scanned_count: items.length,
        tier_counts,
        items,
        ...overrides,
      };
    }

    function renderTriage(props: Partial<React.ComponentProps<typeof ValidateView>> = {}) {
      return render(
        <ValidateView
          activePlayset={basePlayset}
          mods={SAMPLE_MODS}
          baselineReport={null}
          baselineLoading={false}
          busyAction={null}
          onRefreshBaseline={vi.fn()}
          onInspectMod={vi.fn()}
          onJumpToConflicts={vi.fn()}
          onJumpToPatchBuilder={vi.fn()}
          onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
          onApplySimulatedOrder={vi.fn().mockResolvedValue(true)}
          onEnableMods={vi.fn().mockResolvedValue(true)}
          subTab="triage"
          {...props}
        />,
      );
    }

    it("inspects mod on card click or Enter, calls once on title click, and ignores checkbox toggle", async () => {
      const onInspectMod = vi.fn();
      vi.mocked(api.fetchValidateCandidates).mockResolvedValue(makeReport([makeCandidate()]));

      renderTriage({ onInspectMod });
      const titleBtn = await screen.findByRole("button", { name: "Disabled Mod A" });
      const card = titleBtn.closest<HTMLElement>("[tabindex='0']")!;

      // Clicking body of card inspects
      fireEvent.click(screen.getByText("Minor overlap"));
      expect(onInspectMod).toHaveBeenCalledTimes(1);
      expect(onInspectMod).toHaveBeenLastCalledWith("mod/disabled_a.mod");

      // Pressing Enter on the card itself inspects, while Enter on a child button does not trigger card handler
      fireEvent.keyDown(titleBtn, { key: "Enter" });
      expect(onInspectMod).toHaveBeenCalledTimes(1);
      fireEvent.keyDown(card, { key: "Enter" });
      expect(onInspectMod).toHaveBeenCalledTimes(2);

      // Clicking the title calls onInspectMod exactly once (stopPropagation prevents double call)
      fireEvent.click(titleBtn);
      expect(onInspectMod).toHaveBeenCalledTimes(3);

      // Toggling the What-If checkbox must not inspect the mod
      const checkbox = screen.getByRole("checkbox", {
        name: "Select Disabled Mod A for What-If simulation",
      });
      fireEvent.click(checkbox);
      expect(checkbox).toBeChecked();
      expect(onInspectMod).toHaveBeenCalledTimes(3);
    });

    it("labels steam_delisted candidates with a neutral No Workshop details badge, not Delisted", async () => {
      vi.mocked(api.fetchValidateCandidates).mockResolvedValue(
        makeReport([makeCandidate({ steam_delisted: true })]),
      );

      renderTriage();
      await screen.findByRole("button", { name: "Disabled Mod A" });

      const badge = screen.getByText("No Workshop details");
      expect(badge).toHaveAttribute(
        "title",
        "Steam's public API returns no details for this mod. It may be unlisted, hidden or removed, so Codex can't check it for updates.",
      );
      expect(badge.className).toMatch(/slate/);
      expect(badge.className).not.toMatch(/rose/);
      expect(screen.queryByText("Delisted")).not.toBeInTheDocument();
    });

    it("per-card Enable calls onEnableMods([id]) without inspecting and disables with tooltips when missing on disk or without activePlayset", async () => {
      const onInspectMod = vi.fn();
      const onEnableMods = vi.fn().mockResolvedValue(true);
      const valid = makeCandidate({ registry_id: "mod/disabled_a.mod", name: "Valid Mod" });
      const missing = makeCandidate({
        registry_id: "mod/missing.mod",
        name: "Missing Mod",
        reasons: ["Mod files missing on disk"],
      });
      vi.mocked(api.fetchValidateCandidates).mockResolvedValue(makeReport([valid, missing]));

      const { rerender } = renderTriage({ onInspectMod, onEnableMods });
      await screen.findByRole("button", { name: "Valid Mod" });

      const enableButtons = screen.getAllByRole("button", { name: /^Enable$/i });
      expect(enableButtons).toHaveLength(2);
      expect(enableButtons[0]).toBeEnabled();
      expect(enableButtons[0]).toHaveAttribute("title", "Enable Valid Mod in Default");
      expect(enableButtons[1]).toBeDisabled();
      expect(enableButtons[1]).toHaveAttribute("title", "Mod files are missing on disk");

      fireEvent.click(enableButtons[0]);
      await waitFor(() => expect(onEnableMods).toHaveBeenCalledTimes(1));
      expect(onEnableMods).toHaveBeenCalledWith(["mod/disabled_a.mod"]);
      expect(onInspectMod).not.toHaveBeenCalled();

      // Without an active playset, Enable is disabled with the "No active playset" tooltip
      rerender(
        <ValidateView
          activePlayset={null}
          mods={SAMPLE_MODS}
          baselineReport={null}
          baselineLoading={false}
          busyAction={null}
          onRefreshBaseline={vi.fn()}
          onInspectMod={onInspectMod}
          onJumpToConflicts={vi.fn()}
          onJumpToPatchBuilder={vi.fn()}
          onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
          onApplySimulatedOrder={vi.fn().mockResolvedValue(true)}
          onEnableMods={onEnableMods}
          subTab="triage"
        />,
      );
      const disabledNoPlayset = await screen.findAllByRole("button", { name: /^Enable$/i });
      expect(disabledNoPlayset[0]).toBeDisabled();
      expect(disabledNoPlayset[0]).toHaveAttribute("title", "No active playset");
    });

    it("Enable Selected (N) calls onEnableMods once, shows Enabling…, clears enabled IDs on success, and starts background refresh", async () => {
      const modA = makeCandidate({ registry_id: "mod/a.mod", name: "Mod A" });
      const modB = makeCandidate({ registry_id: "mod/b.mod", name: "Mod B" });
      const missing = makeCandidate({
        registry_id: "mod/missing.mod",
        name: "Missing Mod",
        reasons: ["Mod files missing on disk"],
      });
      vi.mocked(api.fetchValidateCandidates).mockResolvedValue(makeReport([modA, modB, missing]));

      let resolveRefresh!: (val: CandidatesReport) => void;
      vi.mocked(api.scanValidateCandidates).mockImplementation(
        () => new Promise<CandidatesReport>((resolve) => { resolveRefresh = resolve; }),
      );

      let resolveEnable!: (ok: boolean) => void;
      const onEnableMods = vi.fn(
        () => new Promise<boolean>((resolve) => { resolveEnable = resolve; }),
      );

      renderTriage({ onEnableMods });
      const cbA = await screen.findByRole("checkbox", { name: "Select Mod A for What-If simulation" });
      const cbB = screen.getByRole("checkbox", { name: "Select Mod B for What-If simulation" });
      const cbMissing = screen.getByRole("checkbox", { name: "Select Missing Mod for What-If simulation" });

      fireEvent.click(cbA);
      fireEvent.click(cbB);
      fireEvent.click(cbMissing);

      const bulkBtn = screen.getByRole("button", { name: "Enable Selected (2)" });
      fireEvent.click(bulkBtn);

      expect(onEnableMods).toHaveBeenCalledTimes(1);
      expect(onEnableMods).toHaveBeenCalledWith(["mod/a.mod", "mod/b.mod"]);
      expect(screen.getByRole("button", { name: "Enabling…" })).toBeDisabled();
      for (const btn of screen.getAllByRole("button", { name: /^Enable$/i })) {
        expect(btn).toBeDisabled();
      }

      resolveEnable(true);

      // Enabled IDs are cleared from What-If selection and Enable buttons re-enable BEFORE background refresh finishes
      await waitFor(() => {
        expect(cbA).not.toBeChecked();
        expect(cbB).not.toBeChecked();
        expect(cbMissing).toBeChecked();
      });
      expect(screen.queryByRole("button", { name: /Enable Selected/i })).not.toBeInTheDocument();
      expect(screen.getAllByRole("button", { name: /^Enable$/i })[0]).toBeEnabled();
      expect(api.scanValidateCandidates).toHaveBeenCalledTimes(1);

      resolveRefresh(makeReport([missing]));
      await waitFor(() => expect(screen.queryByRole("button", { name: "Mod A" })).not.toBeInTheDocument());
    });

    it("keeps What-If selection and re-enables buttons when onEnableMods resolves false", async () => {
      const modA = makeCandidate({ registry_id: "mod/a.mod", name: "Mod A" });
      const modB = makeCandidate({ registry_id: "mod/b.mod", name: "Mod B" });
      vi.mocked(api.fetchValidateCandidates).mockResolvedValue(makeReport([modA, modB]));

      let resolveEnable!: (ok: boolean) => void;
      const onEnableMods = vi.fn(
        () => new Promise<boolean>((resolve) => { resolveEnable = resolve; }),
      );

      renderTriage({ onEnableMods });
      const cbA = await screen.findByRole("checkbox", { name: "Select Mod A for What-If simulation" });
      const cbB = screen.getByRole("checkbox", { name: "Select Mod B for What-If simulation" });
      fireEvent.click(cbA);
      fireEvent.click(cbB);

      fireEvent.click(screen.getByRole("button", { name: "Enable Selected (2)" }));
      expect(screen.getByRole("button", { name: "Enabling…" })).toBeDisabled();

      resolveEnable(false);

      const restoredBulkBtn = await screen.findByRole("button", { name: "Enable Selected (2)" });
      expect(restoredBulkBtn).toBeEnabled();
      expect(cbA).toBeChecked();
      expect(cbB).toBeChecked();
      expect(screen.getAllByRole("button", { name: /^Enable$/i })[0]).toBeEnabled();
      expect(api.scanValidateCandidates).not.toHaveBeenCalled();
    });

    it("handles indexEpoch changes (cached vs scanned) with exact request counts and ignores superseded scans", async () => {
      const unscanned: CandidatesReport = {
        scanned: false,
        total_candidates: 1,
        scanned_count: 0,
        tier_counts: { Blocked: 0, Conflict: 0, Caution: 0, Clean: 0 },
        items: [],
      };
      const initialScanned = makeReport([makeCandidate({ registry_id: "mod/init.mod", name: "Initial Mod" })]);
      const staleScanned = makeReport([makeCandidate({ registry_id: "mod/stale.mod", name: "Stale Mod" })]);
      const freshScanned = makeReport([makeCandidate({ registry_id: "mod/fresh.mod", name: "Fresh Mod" })]);

      // 1. Unscanned mount + indexEpoch change reloads cached (no scan)
      vi.mocked(api.fetchValidateCandidates).mockResolvedValue(unscanned);
      const { rerender } = renderTriage({ indexEpoch: 1 });
      await screen.findByText(/1 disabled or unlisted mod\(s\) ready to scan/i);
      expect(api.fetchValidateCandidates).toHaveBeenCalledTimes(1);
      expect(api.scanValidateCandidates).toHaveBeenCalledTimes(0);

      rerender(
        <ValidateView
          activePlayset={basePlayset}
          mods={SAMPLE_MODS}
          baselineReport={null}
          baselineLoading={false}
          busyAction={null}
          onRefreshBaseline={vi.fn()}
          onInspectMod={vi.fn()}
          onJumpToConflicts={vi.fn()}
          onJumpToPatchBuilder={vi.fn()}
          onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
          onApplySimulatedOrder={vi.fn().mockResolvedValue(true)}
          onEnableMods={vi.fn().mockResolvedValue(true)}
          subTab="triage"
          indexEpoch={2}
        />,
      );
      await waitFor(() => expect(api.fetchValidateCandidates).toHaveBeenCalledTimes(2));
      expect(api.scanValidateCandidates).toHaveBeenCalledTimes(0);

      // 2. Scan once so candidatesScannedRef becomes true, then test superseded late success & late rejection
      let resolveScan1!: (r: CandidatesReport) => void;
      let resolveScan2!: (r: CandidatesReport) => void;
      let rejectScan3!: (err: unknown) => void;
      let resolveScan4!: (r: CandidatesReport) => void;

      vi.mocked(api.scanValidateCandidates)
        .mockResolvedValueOnce(initialScanned)
        .mockImplementationOnce(() => new Promise<CandidatesReport>((r) => { resolveScan1 = r; }))
        .mockImplementationOnce(() => new Promise<CandidatesReport>((r) => { resolveScan2 = r; }))
        .mockImplementationOnce(() => new Promise<CandidatesReport>((_, rej) => { rejectScan3 = rej; }))
        .mockImplementationOnce(() => new Promise<CandidatesReport>((r) => { resolveScan4 = r; }));

      fireEvent.click(screen.getByRole("button", { name: "Scan Disabled Mods" }));
      await screen.findByRole("button", { name: "Initial Mod" });
      expect(api.scanValidateCandidates).toHaveBeenCalledTimes(1);

      // Start scan #2 (will be superseded by indexEpoch=3 -> scan #3)
      fireEvent.click(screen.getByRole("button", { name: "Scan Disabled Mods" }));
      expect(screen.getByRole("button", { name: "Scanning Disabled Mods..." })).toBeDisabled();
      expect(api.scanValidateCandidates).toHaveBeenCalledTimes(2);

      rerender(
        <ValidateView
          activePlayset={basePlayset}
          mods={SAMPLE_MODS}
          baselineReport={null}
          baselineLoading={false}
          busyAction={null}
          onRefreshBaseline={vi.fn()}
          onInspectMod={vi.fn()}
          onJumpToConflicts={vi.fn()}
          onJumpToPatchBuilder={vi.fn()}
          onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
          onApplySimulatedOrder={vi.fn().mockResolvedValue(true)}
          onEnableMods={vi.fn().mockResolvedValue(true)}
          subTab="triage"
          indexEpoch={3}
        />,
      );
      await waitFor(() => expect(api.scanValidateCandidates).toHaveBeenCalledTimes(3));
      expect(api.fetchValidateCandidates).toHaveBeenCalledTimes(2);

      // Late success of superseded scan #2 must be ignored without clearing triageScanning
      resolveScan1(staleScanned);
      await new Promise((r) => setTimeout(r, 20));
      expect(screen.getByRole("button", { name: "Scanning Disabled Mods..." })).toBeDisabled();
      expect(screen.queryByRole("button", { name: "Stale Mod" })).not.toBeInTheDocument();

      resolveScan2(freshScanned);
      await screen.findByRole("button", { name: "Fresh Mod" });
      expect(screen.getByRole("button", { name: "Scan Disabled Mods" })).toBeEnabled();

      // Start scan #4 (will be superseded by indexEpoch=4 -> scan #5), then reject scan #4
      fireEvent.click(screen.getByRole("button", { name: "Scan Disabled Mods" }));
      expect(screen.getByRole("button", { name: "Scanning Disabled Mods..." })).toBeDisabled();
      expect(api.scanValidateCandidates).toHaveBeenCalledTimes(4);

      rerender(
        <ValidateView
          activePlayset={basePlayset}
          mods={SAMPLE_MODS}
          baselineReport={null}
          baselineLoading={false}
          busyAction={null}
          onRefreshBaseline={vi.fn()}
          onInspectMod={vi.fn()}
          onJumpToConflicts={vi.fn()}
          onJumpToPatchBuilder={vi.fn()}
          onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
          onApplySimulatedOrder={vi.fn().mockResolvedValue(true)}
          onEnableMods={vi.fn().mockResolvedValue(true)}
          subTab="triage"
          indexEpoch={4}
        />,
      );
      await waitFor(() => expect(api.scanValidateCandidates).toHaveBeenCalledTimes(5));

      // Late rejection of superseded scan #4 must be ignored without clearing triageScanning or setting triageError
      rejectScan3(new ApiError(500, "Stale scan failed"));
      await new Promise((r) => setTimeout(r, 20));
      expect(screen.getByRole("button", { name: "Scanning Disabled Mods..." })).toBeDisabled();
      expect(screen.queryByText("Stale scan failed")).not.toBeInTheDocument();

      resolveScan4(freshScanned);
      await waitFor(() =>
        expect(screen.getByRole("button", { name: "Scan Disabled Mods" })).toBeEnabled(),
      );
      expect(screen.queryByText("Stale scan failed")).not.toBeInTheDocument();
    });
  });

  describe("Q4a Finalize playset & frozen version picker", () => {
    it("TopBar Finalize dialog shows dry_run preview, disables confirm on missing mods or error, and Un-finalize works", async () => {
      const onFinalize = vi.fn().mockResolvedValue(undefined);
      const onUnfinalize = vi.fn().mockResolvedValue(undefined);
      const playsets: PlaysetSummary[] = [
        {
          slug: "main",
          name: "Main",
          source: "manual",
          updated_at: "2027-01-01T00:00:00Z",
          mod_count: 1,
          enabled_count: 1,
        },
      ];
      const baseStatus = {
        paths: { game_dir: "/g", user_dir: "/u", workshop_dir: "/w", appworkshop_acf: null, errors: [] },
        game_version: { version: "4.6.2", raw_version: "Corona v4.6.2", mods_compatibility_version: "4.6" },
        active_playset_slug: "main",
        active_playset_name: "Main",
        has_unapplied_changes: false,
        active_mods: 1,
        total_mods: 1,
        layer_count: 1,
        file_count: 1,
        object_count: 1,
        mod_conflicts: 0,
        vanilla_overrides: 0,
        vanilla_wins: 0,
        additive_merges: 0,
        duplicate_ok: 0,
        parse_warnings: [],
        game_version_drift_warning: "Playset finalized on 4.5.0 but installed game is 4.6.2.",
      };

      vi.mocked(api.previewFinalizePlayset).mockResolvedValueOnce({
        mods_to_freeze: 2,
        already_frozen: 1,
        estimated_bytes: 5 * 1024 * 1024,
        missing_mods: [],
      });

      const { rerender } = render(
        <TopBar
          status={baseStatus}
          playsets={playsets}
          activeSlug="main"
          activePlayset={{
            slug: "main",
            name: "Main",
            source: "manual",
            updated_at: "2027-01-01T00:00:00Z",
            items: [],
            finalized: false,
          }}
          busyAction={null}
          onSelectPlayset={vi.fn()}
          onCreatePlayset={vi.fn()}
          onDeletePlayset={vi.fn()}
          onExportPlayset={vi.fn()}
          onReindex={vi.fn()}
          onApplyToParadox={vi.fn()}
          onLaunch={vi.fn()}
          onFinalizePlayset={onFinalize}
          onUnfinalizePlayset={onUnfinalize}
        />,
      );

      expect(screen.getByText(/Playset finalized on 4\.5\.0/i)).toBeInTheDocument();
      expect(screen.getByText(/Steam → Library → Right-click Stellaris/i)).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "Finalize" }));
      expect(await screen.findByText("2 mods and patches to freeze")).toBeInTheDocument();
      expect(screen.getByText("1 already pinned")).toBeInTheDocument();
      expect(screen.getByText("~5.0 MB")).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Finalize Playset" }));
      await waitFor(() => expect(onFinalize).toHaveBeenCalledWith("main"));

      // Missing mods disable confirm
      vi.mocked(api.previewFinalizePlayset).mockResolvedValueOnce({
        mods_to_freeze: 1,
        already_frozen: 0,
        estimated_bytes: 1024,
        missing_mods: [{ registry_id: "mod/ugc_9.mod", name: "Gone Mod", reason: "Not found" }],
      });
      fireEvent.click(screen.getByRole("button", { name: "Finalize" }));
      expect(await screen.findByText(/Gone Mod/i)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Finalize Playset" })).toBeDisabled();
      fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

      // Preview error disables confirm
      vi.mocked(api.previewFinalizePlayset).mockRejectedValueOnce(
        new ApiError(503, "Indexing in progress"),
      );
      fireEvent.click(screen.getByRole("button", { name: "Finalize" }));
      expect(await screen.findByText("Indexing in progress")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Finalize Playset" })).toBeDisabled();
      fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

      // Finalized state opens Un-finalize dialog
      rerender(
        <TopBar
          status={baseStatus}
          playsets={playsets}
          activeSlug="main"
          activePlayset={{
            slug: "main",
            name: "Main",
            source: "manual",
            updated_at: "2027-01-01T00:00:00Z",
            items: [],
            finalized: true,
            finalized_at: "2027-01-01T00:00:00Z",
            finalized_game_version: "4.6.2",
          }}
          busyAction={null}
          onSelectPlayset={vi.fn()}
          onCreatePlayset={vi.fn()}
          onDeletePlayset={vi.fn()}
          onExportPlayset={vi.fn()}
          onReindex={vi.fn()}
          onApplyToParadox={vi.fn()}
          onLaunch={vi.fn()}
          onFinalizePlayset={onFinalize}
          onUnfinalizePlayset={onUnfinalize}
        />,
      );
      fireEvent.click(screen.getByRole("button", { name: "Finalized" }));
      fireEvent.click(await screen.findByRole("button", { name: "Un-finalize" }));
      await waitFor(() => expect(onUnfinalize).toHaveBeenCalledWith("main", false));
    });

    it("LoadOrderView renders frozen picker, hides Not Installed when pinned snapshot exists, shows Snapshot missing only when loaded, and locks mutating controls when finalized", async () => {
      const onChangeFrozenRef = vi.fn();
      const onUpdateItems = vi.fn().mockResolvedValue(undefined);
      const snap = {
        store_key: "12345",
        kind: "workshop" as const,
        digest: "abcdef012345",
        frozen_ref: "12345/abcdef012345",
        mod_name: "Archived Workshop Mod",
        mod_version: "2.1.0",
        supported_version: "3.14.*",
        captured_at: "2027-01-01T00:00:00Z",
        is_archive: false,
        archive_name: null,
        file_count: 3,
        total_bytes: 2048,
        unique_bytes: 2048,
        snapshot_dir: "/frozen/12345/abcdef012345",
        exists_on_disk: true,
        references: ["playset:main"],
      };
      const frozenByKey = new Map([["12345", [snap]]]);
      const playset: PlaysetDetail = {
        slug: "main",
        name: "Main",
        source: "manual",
        updated_at: "2027-01-01T00:00:00Z",
        finalized: false,
        items: [
          {
            type: "separator",
            registry_id: null,
            enabled: true,
            note: "",
            id: "sep-1",
            title: "Core",
            collapsed: false,
            color: "cyan",
          },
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
          {
            type: "mod",
            registry_id: "mod/ugc_99999.mod",
            enabled: true,
            note: "",
            id: null,
            title: null,
            collapsed: false,
            color: null,
            frozen_ref: "99999/deadbeef0123",
          },
        ],
      };

      const { rerender } = render(
        <LoadOrderView
          playset={playset}
          mods={[]}
          busyAction={null}
          onUpdateItems={onUpdateItems}
          onOpenImport={vi.fn()}
          onRefreshSteam={vi.fn()}
          onInspectMod={vi.fn()}
          finalized={false}
          frozenVersionsByKey={frozenByKey}
          frozenModsLoaded={false}
          onChangeFrozenRef={onChangeFrozenRef}
        />,
      );

      // Snapshot metadata shown & "Not Installed" suppressed for pinned live-deleted mod
      expect(screen.getByText("Archived Workshop Mod")).toBeInTheDocument();
      expect(screen.getByText("v2.1.0")).toBeInTheDocument();
      // While frozenModsLoaded is false, "Snapshot missing" must NOT flash
      expect(screen.queryByText("Snapshot missing")).not.toBeInTheDocument();

      // Switch to Live passes explicit null
      const picker = screen.getByLabelText("Frozen version for Archived Workshop Mod");
      fireEvent.change(picker, { target: { value: "" } });
      expect(onChangeFrozenRef).toHaveBeenCalledWith("mod/ugc_12345.mod", null);

      // Once frozenModsLoaded is true and finalized is true, missing pill renders and controls are locked
      rerender(
        <LoadOrderView
          playset={{ ...playset, finalized: true }}
          mods={[]}
          busyAction={null}
          onUpdateItems={onUpdateItems}
          onOpenImport={vi.fn()}
          onRefreshSteam={vi.fn()}
          onInspectMod={vi.fn()}
          finalized={true}
          frozenVersionsByKey={frozenByKey}
          frozenModsLoaded={true}
          onChangeFrozenRef={onChangeFrozenRef}
        />,
      );

      expect(screen.getByText("Snapshot missing")).toBeInTheDocument();
      expect(screen.getByLabelText("Enable Archived Workshop Mod")).toBeDisabled();
      expect(screen.getByLabelText("Frozen version for Archived Workshop Mod")).toBeDisabled();
      expect(screen.getByRole("button", { name: /Add Mod/i })).toBeDisabled();
      // Separators stay editable
      expect(screen.getByRole("button", { name: /Add Separator/i })).toBeEnabled();

      // Context menu items are locked too
      fireEvent.click(screen.getByRole("button", { name: "Mod actions for Archived Workshop Mod" }));
      expect(screen.getByRole("menuitem", { name: "Disable Mod" })).toBeDisabled();
      expect(screen.getByRole("menuitem", { name: "Remove from Playset" })).toBeDisabled();
    });

    describe("switching all frozen mods to Live", () => {
      const mod = (registry_id: string, frozen_ref: string | null) => ({
        type: "mod" as const,
        registry_id,
        enabled: true,
        note: "",
        id: null,
        title: null,
        collapsed: false,
        color: null,
        frozen_ref,
      });
      const pinnedPlayset = (finalized: boolean): PlaysetDetail => ({
        slug: "main",
        name: "Main",
        source: "manual",
        updated_at: "2027-01-01T00:00:00Z",
        finalized,
        items: [
          mod("mod/ugc_1.mod", "1/abcdef012345"),
          mod("mod/ugc_2.mod", "2/abcdef012345"),
          mod("mod/ugc_3.mod", null),
        ],
      });

      const openUnfinalizeDialog = async (onUnfinalize: (slug: string, setLive: boolean) => Promise<void>) => {
        render(
          <TopBar
            status={null}
            playsets={[]}
            activeSlug="main"
            activePlayset={pinnedPlayset(true)}
            busyAction={null}
            onSelectPlayset={vi.fn()}
            onCreatePlayset={vi.fn()}
            onDeletePlayset={vi.fn()}
            onExportPlayset={vi.fn()}
            onReindex={vi.fn()}
            onApplyToParadox={vi.fn()}
            onLaunch={vi.fn()}
            onFinalizePlayset={vi.fn()}
            onUnfinalizePlayset={onUnfinalize}
          />,
        );
        fireEvent.click(screen.getByRole("button", { name: "Finalized" }));
        return screen.findByRole("checkbox", { name: /Also switch 2 frozen mods and patches to Live/i });
      };

      it("un-finalizes to Live by default", async () => {
        const onUnfinalize = vi.fn().mockResolvedValue(undefined);
        expect(await openUnfinalizeDialog(onUnfinalize)).toBeChecked();
        fireEvent.click(screen.getByRole("button", { name: "Un-finalize" }));
        await waitFor(() => expect(onUnfinalize).toHaveBeenCalledWith("main", true));
      });

      it("keeps the pins when the checkbox is cleared", async () => {
        const onUnfinalize = vi.fn().mockResolvedValue(undefined);
        fireEvent.click(await openUnfinalizeDialog(onUnfinalize));
        fireEvent.click(screen.getByRole("button", { name: "Un-finalize" }));
        await waitFor(() => expect(onUnfinalize).toHaveBeenCalledWith("main", false));
      });

      const renderLoadOrder = (playset: PlaysetDetail, onSetAllLive: () => void) =>
        render(
          <LoadOrderView
            playset={playset}
            mods={[]}
            busyAction={null}
            onUpdateItems={vi.fn()}
            onOpenImport={vi.fn()}
            onRefreshSteam={vi.fn()}
            onInspectMod={vi.fn()}
            finalized={playset.finalized}
            onSetAllLive={onSetAllLive}
          />,
        );

      it("Load Order switches all pinned mods to Live only after confirmation", () => {
        const onSetAllLive = vi.fn();
        const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
        renderLoadOrder(pinnedPlayset(false), onSetAllLive);
        const button = screen.getByRole("button", { name: /Set All to Live/i });
        fireEvent.click(button);
        expect(onSetAllLive).not.toHaveBeenCalled();
        fireEvent.click(button);
        expect(onSetAllLive).toHaveBeenCalledTimes(1);
        confirm.mockRestore();
      });

      it("Load Order disables the button while finalized and hides it without pins", () => {
        const { unmount } = renderLoadOrder(pinnedPlayset(true), vi.fn());
        expect(screen.getByRole("button", { name: /Set All to Live/i })).toBeDisabled();
        unmount();
        renderLoadOrder({ ...pinnedPlayset(false), items: [mod("mod/ugc_3.mod", null)] }, vi.fn());
        expect(screen.queryByRole("button", { name: /Set All to Live/i })).not.toBeInTheDocument();
      });
    });
  });
});
