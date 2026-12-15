import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import type {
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
import { PlaysetCompareModal } from "../components/PlaysetCompareModal";
import { PlaysetHistoryModal } from "../components/PlaysetHistoryModal";
import { ScriptImpactPanel } from "../components/ScriptImpactPanel";
import { TopBar } from "../components/TopBar";
import { CatalogView } from "../views/CatalogView";
import { ConflictsView } from "../views/ConflictsView";
import { LoadOrderView } from "../views/LoadOrderView";
import { TechWhiteboardView } from "../views/TechWhiteboardView";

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
      previewFixDependencies: vi.fn(),
      applyFixDependencies: vi.fn(),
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

  it("ManualMergeModal renders 3-way Smart Field Merge, disables Omit on required fields, assembles edits into Raw tab, and saves with extra_source_layers", async () => {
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

    vi.mocked(api.listPlaysetSnapshots)
      .mockResolvedValueOnce({ slug: "default", snapshots: [snap1] })
      .mockResolvedValueOnce({ slug: "default", snapshots: [snap2, snap1] });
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
    expect(screen.getByText("8/10 enabled")).toBeInTheDocument();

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

  it("PlaysetCompareModal renders summary counts and Moved, Added, Removed, Toggled tabs", async () => {
    const playsets: PlaysetSummary[] = [
      {
        slug: "default",
        name: "Default",
        source: "manual",
        updated_at: "2026-12-15T00:00:00Z",
        mod_count: 104,
        enabled_count: 100,
      },
      {
        slug: "alt",
        name: "Alt Playset",
        source: "manual",
        updated_at: "2026-12-15T00:00:00Z",
        mod_count: 104,
        enabled_count: 101,
      },
    ];

    vi.mocked(api.listPlaysetSnapshots).mockResolvedValue({ slug: "default", snapshots: [] });
    vi.mocked(api.comparePlaysets).mockResolvedValue({
      left_label: "Default",
      right_label: "Alt Playset",
      moved: [
        {
          registry_id: "mod_alpha",
          mod_name: "Alpha Overhaul",
          left_pos: 111,
          right_pos: 9,
          delta: -102,
        },
      ],
      added: [
        {
          registry_id: "mod_beta",
          mod_name: "Beta Expansion",
          right_pos: 10,
          enabled: true,
        },
      ],
      removed: [
        {
          registry_id: "mod_gamma",
          mod_name: "Gamma Patch",
          left_pos: 5,
          enabled: false,
        },
      ],
      toggled: [
        {
          registry_id: "mod_delta",
          mod_name: "Delta UI",
          left_enabled: false,
          right_enabled: true,
          left_pos: 2,
          right_pos: 2,
        },
      ],
      unchanged_count: 100,
      summary: {
        added: 1,
        removed: 1,
        toggled: 1,
        moved: 1,
        unchanged: 100,
      },
    });

    render(
      <PlaysetCompareModal
        open={true}
        currentSlug="default"
        playsets={playsets}
        onClose={vi.fn()}
      />,
    );

    expect(await screen.findByText("100 unchanged")).toBeInTheDocument();
    expect(screen.getByText("Alpha Overhaul")).toBeInTheDocument();
    expect(screen.getByText("#111")).toBeInTheDocument();
    expect(screen.getByText("#9")).toBeInTheDocument();
    expect(screen.getByText("-102")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Added/i }));
    expect(screen.getByText("Beta Expansion")).toBeInTheDocument();
    expect(screen.getByText("#10")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Removed/i }));
    expect(screen.getByText("Gamma Patch")).toBeInTheDocument();
    expect(screen.getByText("was #5")).toBeInTheDocument();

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
      expect(api.previewFixDependencies).toHaveBeenCalledWith("default", "move_dependents_down");
    });
    expect(await screen.findByText("Resolved: 1")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Apply Fix/i }));
    await waitFor(() => {
      expect(api.applyFixDependencies).toHaveBeenCalledWith("default", "move_dependents_down");
    });
    expect(onApplied).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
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
});
