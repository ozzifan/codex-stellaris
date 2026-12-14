import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import type {
  ConflictRecordDto,
  ModSummary,
  PlaysetDetail,
  ScriptImpactReportDto,
  TechNodeDto,
} from "../api/types";
import { ScriptImpactPanel } from "../components/ScriptImpactPanel";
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
});
