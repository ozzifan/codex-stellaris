import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { ErrorLogPanel } from "../components/validate/ErrorLogPanel";
import { BaselineAuditPanel } from "../components/validate/BaselineAuditPanel";
import { ValidateView } from "../views/ValidateView";
import type {
  BaselineReport,
  ErrorLogReportResponse,
  ModSummary,
  PlaysetDetail,
} from "../api/types";

vi.mock("../api/client", () => {
  class ApiError extends Error {
    status: number;
    detail: string;
    code: string | null;
    constructor(status: number, detail: string, code: string | null = null) {
      super(detail);
      this.status = status;
      this.detail = detail;
      this.code = code;
    }
  }
  return {
    ApiError,
    api: {
      getErrorLogReport: vi.fn(),
      pinErrorLogBaseline: vi.fn(),
      clearErrorLogPin: vi.fn(),
      fetchValidateCandidates: vi.fn(),
      scanValidateCandidates: vi.fn(),
      ignoreFindings: vi.fn(),
      unignoreFindings: vi.fn(),
    },
  };
});

import { api, ApiError } from "../api/client";

beforeAll(() => {
  if (!Element.prototype.scrollIntoView) {
    Element.prototype.scrollIntoView = vi.fn();
  }
});

function makeEmptyReport(overrides: Partial<ErrorLogReportResponse> = {}): ErrorLogReportResponse {
  return {
    log_available: true,
    playset_slug: "main",
    error_log_mtime: 1798546200,
    error_log_size: 4096,
    session_game_version: "v4.6.2",
    compare_mode: "last_run",
    baselines: {
      last_run: {
        captured_at: "2026-12-29T12:00:00Z",
        log_mtime_sec: 1798545000,
        game_version: "v4.6.2",
        unique_signatures: 12,
        total_occurrences: 25,
      },
      pinned: null,
    },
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
    noise_counts: {
      duplicate_object: 4,
      descriptor: 2,
      empire_designs: 1,
    },
    mod_groups: [],
    knock_on_entries: [],
    overridden_entries: [],
    ...overrides,
  };
}

function makeSamplePlayset(): PlaysetDetail {
  return {
    slug: "main",
    name: "Main Campaign",
    source: "local",
    updated_at: "2026-12-29T12:00:00Z",
    items: [
      {
        type: "mod",
        registry_id: "mod/a.mod",
        enabled: true,
        note: "",
        id: null,
        title: "",
        collapsed: false,
        color: "",
      },
      {
        type: "mod",
        registry_id: "mod/b.mod",
        enabled: true,
        note: "",
        id: null,
        title: "",
        collapsed: false,
        color: "",
      },
    ],
  };
}

function makeMods(): ModSummary[] {
  return [
    {
      registry_id: "mod/a.mod",
      name: "Alpha Mod",
      version: "1.0",
      supported_version: "v4.6.*",
      workshop_id: "111",
      tags: [],
      is_local: false,
      is_patch: false,
      missing: false,
    } as unknown as ModSummary,
    {
      registry_id: "mod/b.mod",
      name: "Beta Mod",
      version: "1.0",
      supported_version: "v4.6.*",
      workshop_id: "222",
      tags: [],
      is_local: false,
      is_patch: false,
      missing: false,
    } as unknown as ModSummary,
  ];
}

function makeBaselineReport(overrides: Partial<BaselineReport> = {}): BaselineReport {
  return {
    summary: {
      errors: 0,
      warnings: 1,
      infos: 0,
      total_findings: 1,
      health_score: 98,
    },
    counts_by_code: { engine_log_errors: 1 },
    findings: [
      {
        finding_id: "f1",
        code: "engine_log_errors",
        severity: "warning",
        category: "logs",
        title: "New engine log errors in Alpha Mod (1 new, 2 total)",
        detail: "1 new error in common/a.txt",
        registry_ids: ["mod/a.mod"],
        suggested_action: "Open the Error Log tab in Validate.",
      },
    ],
    error_log_mtime: 1798546200,
    error_log_summary: {
      log_available: true,
      compare_mode: "last_run",
      has_baseline: true,
      active_new_unique: 1,
      active_total_unique: 2,
    },
    ...overrides,
  };
}

describe("ErrorLogPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.fetchValidateCandidates).mockResolvedValue({
      scanned: false,
      total_candidates: 0,
      scanned_count: 0,
      tier_counts: { Blocked: 0, Conflict: 0, Caution: 0, Clean: 0 },
      items: [],
    });
  });

  it("renders three buckets with Overridden collapsed by default, warnings, fuzzy badge, and 200-entry cap", () => {
    const manyEntries = Array.from({ length: 205 }, (_, i) => ({
      signature_hash: `sig_${i}`,
      relpath: "common/a.txt",
      first_line: i + 1,
      message: `[effect.cpp:1]: Error line ${i + 1}`,
      occurrences: 2,
      is_new: true,
      matched_via_fuzzy: i === 0,
      baseline_occurrences: null,
    }));

    const report = makeEmptyReport({
      staleness_warnings: [
        { code: "dlc_load_newer", message: "Load order was applied after error.log." },
      ],
      summary: {
        active_new_unique: 205,
        active_new_occurrences: 410,
        active_unchanged_unique: 1,
        active_unchanged_occurrences: 3,
        active_fuzzy_matched_unique: 2,
        knock_on_new_unique: 1,
        knock_on_unchanged_unique: 0,
        overridden_new_unique: 1,
        overridden_unchanged_unique: 0,
        affected_mod_count: 1,
        new_error_mod_count: 1,
        truncated_signatures: 7,
      },
      mod_groups: [
        {
          registry_id: "mod/a.mod",
          mod_name: "Alpha Mod",
          load_order: 1,
          new_unique: 205,
          new_occurrences: 410,
          unchanged_unique: 1,
          unchanged_occurrences: 3,
          entries: manyEntries,
        },
      ],
      knock_on_entries: [
        {
          signature_hash: "ko_1",
          relpath: "common/vanilla.txt",
          first_line: 9,
          message: "Vanilla knock-on err",
          occurrences: 1,
          is_new: true,
          matched_via_fuzzy: false,
          baseline_occurrences: null,
          is_vanilla_file: true,
        },
      ],
      overridden_entries: [
        {
          signature_hash: "ov_1",
          relpath: "common/old.txt",
          first_line: 4,
          message: "Overridden parse error",
          occurrences: 2,
          is_new: true,
          matched_via_fuzzy: false,
          baseline_occurrences: null,
          source_registry_id: "mod/a.mod",
          source_mod_name: "Alpha Mod",
          overridden_by_registry_id: "mod/b.mod",
          overridden_by_mod_name: "Beta Mod",
          overridden_object_id: "b_overridden",
          override_reason: "tier2_object",
        },
      ],
    });

    const modMap = new Map(makeMods().map((m) => [m.registry_id, m]));
    render(
      <ErrorLogPanel
        report={report}
        loading={false}
        error={null}
        compareMode="last_run"
        onCompareModeChange={vi.fn()}
        pinning={false}
        onPinCurrentLog={vi.fn()}
        onClearPin={vi.fn()}
        onRefresh={vi.fn()}
        modNameMap={modMap}
        enabledModIds={new Set(["mod/a.mod", "mod/b.mod"])}
        onInspectMod={vi.fn()}
        onDisableMod={vi.fn().mockResolvedValue({ ok: true })}
        showUnchanged={false}
        onToggleShowUnchanged={vi.fn()}
        focusedModId={null}
        onClearFocusedMod={vi.fn()}
        cameFromBaseline={false}
        onBackToBaseline={vi.fn()}
      />,
    );

    // Staleness warning, fuzzy badge, truncation note, and footer noise bar.
    expect(screen.getByText("Load order was applied after error.log.")).toBeInTheDocument();
    expect(screen.getByText(/2 matched by digits-collapsed fallback/)).toBeInTheDocument();
    expect(screen.getByText(/7 more unique entries omitted \(30,000 cap\)/)).toBeInTheDocument();
    expect(screen.getByText(/Filtered noise: 4 duplicate-object notices/)).toBeInTheDocument();

    // Knock-on auto-expanded because knock_on_new_unique > 0.
    expect(screen.getByText("Vanilla knock-on err")).toBeInTheDocument();

    // Overridden section collapsed by default.
    expect(screen.queryByText("Overridden parse error")).not.toBeInTheDocument();
    fireEvent.click(screen.getByText(/Already Overridden by Winning Mod/i));
    expect(screen.getByText("Overridden parse error")).toBeInTheDocument();
    expect(screen.getByText(/Overridden by Beta Mod/)).toBeInTheDocument();
    expect(screen.getByText("b_overridden")).toBeInTheDocument();

    // Expand Alpha Mod card and verify Deduped collapses 205 similar entries with inner 200-cap.
    fireEvent.click(screen.getByRole("button", { name: /Alpha Mod/i }));
    const groupToggle = screen.getByRole("button", { name: "205 similar, 205 new" });
    expect(groupToggle).toBeInTheDocument();
    expect(screen.getByText("×410")).toBeInTheDocument();
    fireEvent.click(groupToggle);
    expect(screen.getByText("[effect.cpp:1]: Error line 200")).toBeInTheDocument();
    expect(screen.queryByText("[effect.cpp:1]: Error line 201")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show all 205 entries" }));
    expect(screen.getByText("[effect.cpp:1]: Error line 205")).toBeInTheDocument();

    // Switch to Raw mode and verify outer 200-cap applies to individual entries.
    fireEvent.click(screen.getByRole("button", { name: "Raw" }));
    expect(screen.getByRole("button", { name: "Raw" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("[effect.cpp:1]: Error line 200")).toBeInTheDocument();
    expect(screen.queryByText("[effect.cpp:1]: Error line 201")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show all 205 entries" }));
    expect(screen.getByText("[effect.cpp:1]: Error line 205")).toBeInTheDocument();
  });

  it("groups entries by mod, relpath, and leading [file:line] tag (including .inl) in Deduped mode", () => {
    const report = makeEmptyReport({
      compare_mode: "all",
      baselines: { last_run: null, pinned: null },
      summary: {
        ...makeEmptyReport().summary,
        active_new_unique: 6,
      },
      mod_groups: [
        {
          registry_id: "mod/a.mod",
          mod_name: "Alpha Mod",
          load_order: 1,
          new_unique: 5,
          new_occurrences: 5,
          unchanged_unique: 0,
          unchanged_occurrences: 0,
          entries: [
            {
              signature_hash: "a1",
              relpath: "common/ships.txt",
              first_line: 1,
              message: "[ship_design_templates.inl:122]: Missing part A",
              occurrences: 1,
              is_new: true,
              matched_via_fuzzy: false,
              baseline_occurrences: null,
            },
            {
              signature_hash: "a2",
              relpath: "common/ships.txt",
              first_line: 2,
              message: "[ship_design_templates.inl:122]: Missing part B",
              occurrences: 1,
              is_new: true,
              matched_via_fuzzy: false,
              baseline_occurrences: null,
            },
            {
              signature_hash: "a3",
              relpath: "common/other.txt",
              first_line: 1,
              message: "[ship_design_templates.inl:122]: Different file",
              occurrences: 1,
              is_new: true,
              matched_via_fuzzy: false,
              baseline_occurrences: null,
            },
            {
              signature_hash: "a4",
              relpath: "common/ships.txt",
              first_line: 3,
              message: "[ship_design_templates.cpp:99]: Different tag",
              occurrences: 1,
              is_new: true,
              matched_via_fuzzy: false,
              baseline_occurrences: null,
            },
            {
              signature_hash: "a5",
              relpath: "common/ships.txt",
              first_line: 4,
              message: "Untagged error one",
              occurrences: 1,
              is_new: true,
              matched_via_fuzzy: false,
              baseline_occurrences: null,
            },
            {
              signature_hash: "a6",
              relpath: "common/ships.txt",
              first_line: 5,
              message: "Untagged error two",
              occurrences: 1,
              is_new: true,
              matched_via_fuzzy: false,
              baseline_occurrences: null,
            },
          ],
        },
        {
          registry_id: "mod/b.mod",
          mod_name: "Beta Mod",
          load_order: 2,
          new_unique: 1,
          new_occurrences: 1,
          unchanged_unique: 0,
          unchanged_occurrences: 0,
          entries: [
            {
              signature_hash: "b1",
              relpath: "common/ships.txt",
              first_line: 1,
              message: "[ship_design_templates.inl:122]: Beta missing part",
              occurrences: 1,
              is_new: true,
              matched_via_fuzzy: false,
              baseline_occurrences: null,
            },
          ],
        },
      ],
    });

    render(
      <ErrorLogPanel
        report={report}
        loading={false}
        error={null}
        compareMode="all"
        onCompareModeChange={vi.fn()}
        pinning={false}
        onPinCurrentLog={vi.fn()}
        onClearPin={vi.fn()}
        onRefresh={vi.fn()}
        modNameMap={new Map(makeMods().map((m) => [m.registry_id, m]))}
        onInspectMod={vi.fn()}
        showUnchanged={false}
        onToggleShowUnchanged={vi.fn()}
        focusedModId={null}
        onClearFocusedMod={vi.fn()}
        cameFromBaseline={false}
        onBackToBaseline={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /Alpha Mod/i }));
    fireEvent.click(screen.getByRole("button", { name: /Beta Mod/i }));

    // Show All mode omits ", N new" suffix on similar pill.
    expect(screen.getByRole("button", { name: "2 similar" })).toBeInTheDocument();
    expect(screen.getByText("[ship_design_templates.inl:122]: Missing part A")).toBeInTheDocument();
    expect(screen.queryByText("[ship_design_templates.inl:122]: Missing part B")).not.toBeInTheDocument();
    expect(screen.getByText("[ship_design_templates.inl:122]: Different file")).toBeInTheDocument();
    expect(screen.getByText("[ship_design_templates.cpp:99]: Different tag")).toBeInTheDocument();
    expect(screen.getByText("Untagged error one")).toBeInTheDocument();
    expect(screen.getByText("Untagged error two")).toBeInTheDocument();
    expect(screen.getByText("[ship_design_templates.inl:122]: Beta missing part")).toBeInTheDocument();
  });

  it("shows New badge and first new entry message for mixed group when Show Unchanged is on, and sums occurrences", () => {
    const report = makeEmptyReport({
      summary: {
        ...makeEmptyReport().summary,
        active_new_unique: 1,
        active_unchanged_unique: 1,
      },
      mod_groups: [
        {
          registry_id: "mod/a.mod",
          mod_name: "Alpha Mod",
          load_order: 1,
          new_unique: 1,
          new_occurrences: 5,
          unchanged_unique: 1,
          unchanged_occurrences: 3,
          entries: [
            {
              signature_hash: "u1",
              relpath: "common/a.txt",
              first_line: 1,
              message: "[effect.cpp:10]: Old unchanged message",
              occurrences: 3,
              is_new: false,
              matched_via_fuzzy: false,
              baseline_occurrences: 3,
            },
            {
              signature_hash: "n1",
              relpath: "common/a.txt",
              first_line: 2,
              message: "[effect.cpp:10]: Fresh new message",
              occurrences: 5,
              is_new: true,
              matched_via_fuzzy: false,
              baseline_occurrences: null,
            },
          ],
        },
      ],
    });

    render(
      <ErrorLogPanel
        report={report}
        loading={false}
        error={null}
        compareMode="last_run"
        onCompareModeChange={vi.fn()}
        pinning={false}
        onPinCurrentLog={vi.fn()}
        onClearPin={vi.fn()}
        onRefresh={vi.fn()}
        modNameMap={new Map(makeMods().map((m) => [m.registry_id, m]))}
        onInspectMod={vi.fn()}
        showUnchanged={true}
        onToggleShowUnchanged={vi.fn()}
        focusedModId={null}
        onClearFocusedMod={vi.fn()}
        cameFromBaseline={false}
        onBackToBaseline={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /Alpha Mod/i }));
    expect(screen.getByText("[effect.cpp:10]: Fresh new message")).toBeInTheDocument();
    expect(screen.queryByText("[effect.cpp:10]: Old unchanged message")).not.toBeInTheDocument();
    expect(screen.getByText("New")).toBeInTheDocument();
    expect(screen.getByText("×8")).toBeInTheDocument();

    // Expand grouped row -> individual entries keep their own occurrence counts.
    fireEvent.click(screen.getByRole("button", { name: "2 similar, 1 new" }));
    expect(screen.getByText("[effect.cpp:10]: Old unchanged message")).toBeInTheDocument();
    expect(screen.getByText("×3")).toBeInTheDocument();
    expect(screen.getByText("×5")).toBeInTheDocument();
  });

  it("splits Overridden rows by overridden_by_registry_id even when source, file, and tag match", () => {
    const mods: ModSummary[] = [
      ...makeMods(),
      {
        registry_id: "mod/c.mod",
        name: "Gamma Mod",
        version: "1.0",
        supported_version: "v4.6.*",
        workshop_id: "333",
        tags: [],
        is_local: false,
        is_patch: false,
        missing: false,
      } as unknown as ModSummary,
    ];
    const report = makeEmptyReport({
      summary: {
        ...makeEmptyReport().summary,
        overridden_new_unique: 3,
      },
      overridden_entries: [
        {
          signature_hash: "ov1",
          relpath: "common/shared.txt",
          first_line: 10,
          message: "[parser.cpp:10]: Bad line in obj 1",
          occurrences: 2,
          is_new: true,
          matched_via_fuzzy: false,
          baseline_occurrences: null,
          source_registry_id: "mod/a.mod",
          source_mod_name: "Alpha Mod",
          overridden_by_registry_id: "mod/b.mod",
          overridden_by_mod_name: "Beta Mod",
          overridden_object_id: "obj_1",
          override_reason: "tier2_object",
        },
        {
          signature_hash: "ov2",
          relpath: "common/shared.txt",
          first_line: 11,
          message: "[parser.cpp:10]: Bad line in obj 2",
          occurrences: 4,
          is_new: true,
          matched_via_fuzzy: false,
          baseline_occurrences: null,
          source_registry_id: "mod/a.mod",
          source_mod_name: "Alpha Mod",
          overridden_by_registry_id: "mod/b.mod",
          overridden_by_mod_name: "Beta Mod",
          overridden_object_id: "obj_2",
          override_reason: "tier2_object",
        },
        {
          signature_hash: "ov3",
          relpath: "common/shared.txt",
          first_line: 12,
          message: "[parser.cpp:10]: Bad line in obj 3",
          occurrences: 1,
          is_new: true,
          matched_via_fuzzy: false,
          baseline_occurrences: null,
          source_registry_id: "mod/a.mod",
          source_mod_name: "Alpha Mod",
          overridden_by_registry_id: "mod/c.mod",
          overridden_by_mod_name: "Gamma Mod",
          overridden_object_id: "obj_3",
          override_reason: "tier2_object",
        },
      ],
    });

    render(
      <ErrorLogPanel
        report={report}
        loading={false}
        error={null}
        compareMode="last_run"
        onCompareModeChange={vi.fn()}
        pinning={false}
        onPinCurrentLog={vi.fn()}
        onClearPin={vi.fn()}
        onRefresh={vi.fn()}
        modNameMap={new Map(mods.map((m) => [m.registry_id, m]))}
        onInspectMod={vi.fn()}
        showUnchanged={true}
        onToggleShowUnchanged={vi.fn()}
        focusedModId={null}
        onClearFocusedMod={vi.fn()}
        cameFromBaseline={false}
        onBackToBaseline={vi.fn()}
      />,
    );

    const overriddenHeader = screen.getByRole("button", {
      name: /Already Overridden by Winning Mod/i,
    });
    expect(within(overriddenHeader).getByText("3")).toBeInTheDocument();
    fireEvent.click(overriddenHeader);

    expect(screen.getByText(/Overridden by Beta Mod/)).toBeInTheDocument();
    expect(screen.getByText(/Overridden by Gamma Mod/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "2 similar, 2 new" })).toBeInTheDocument();
    expect(screen.getByText("×6")).toBeInTheDocument();
    expect(screen.getByText("[parser.cpp:10]: Bad line in obj 3")).toBeInTheDocument();
  });

  it("uses 'Show all N rows' in Deduped mode and 'Show all N entries' in Raw mode", () => {
    const distinctRows = Array.from({ length: 205 }, (_, i) => ({
      signature_hash: `row_${i}`,
      relpath: "common/a.txt",
      first_line: i + 1,
      message: `[effect.cpp:${i + 1}]: Distinct error ${i + 1}`,
      occurrences: 1,
      is_new: true,
      matched_via_fuzzy: false,
      baseline_occurrences: null,
    }));

    const report = makeEmptyReport({
      summary: {
        ...makeEmptyReport().summary,
        active_new_unique: 205,
        active_new_occurrences: 205,
      },
      mod_groups: [
        {
          registry_id: "mod/a.mod",
          mod_name: "Alpha Mod",
          load_order: 1,
          new_unique: 205,
          new_occurrences: 205,
          unchanged_unique: 0,
          unchanged_occurrences: 0,
          entries: distinctRows,
        },
      ],
    });

    render(
      <ErrorLogPanel
        report={report}
        loading={false}
        error={null}
        compareMode="last_run"
        onCompareModeChange={vi.fn()}
        pinning={false}
        onPinCurrentLog={vi.fn()}
        onClearPin={vi.fn()}
        onRefresh={vi.fn()}
        modNameMap={new Map(makeMods().map((m) => [m.registry_id, m]))}
        onInspectMod={vi.fn()}
        showUnchanged={false}
        onToggleShowUnchanged={vi.fn()}
        focusedModId={null}
        onClearFocusedMod={vi.fn()}
        cameFromBaseline={false}
        onBackToBaseline={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /Alpha Mod/i }));
    expect(screen.getByRole("button", { name: "Show all 205 rows" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Raw" }));
    expect(screen.getByRole("button", { name: "Show all 205 entries" })).toBeInTheDocument();
  });

  it("shows missing log card when log_available is false", () => {
    render(
      <ErrorLogPanel
        report={makeEmptyReport({ log_available: false })}
        loading={false}
        error={null}
        compareMode="auto"
        onCompareModeChange={vi.fn()}
        pinning={false}
        onPinCurrentLog={vi.fn()}
        onClearPin={vi.fn()}
        onRefresh={vi.fn()}
        modNameMap={new Map()}
        onInspectMod={vi.fn()}
        showUnchanged={false}
        onToggleShowUnchanged={vi.fn()}
        focusedModId={null}
        onClearFocusedMod={vi.fn()}
        cameFromBaseline={false}
        onBackToBaseline={vi.fn()}
      />,
    );
    expect(screen.getByText("No error.log found")).toBeInTheDocument();
  });

  it("shows emerald clean state when 0 new errors and showUnchanged is off, and yields when on", () => {
    const onToggleShowUnchanged = vi.fn();
    const report = makeEmptyReport({
      summary: {
        active_new_unique: 0,
        active_new_occurrences: 0,
        active_unchanged_unique: 2,
        active_unchanged_occurrences: 4,
        active_fuzzy_matched_unique: 0,
        knock_on_new_unique: 0,
        knock_on_unchanged_unique: 0,
        overridden_new_unique: 0,
        overridden_unchanged_unique: 0,
        affected_mod_count: 1,
        new_error_mod_count: 0,
        truncated_signatures: 0,
      },
      mod_groups: [
        {
          registry_id: "mod/a.mod",
          mod_name: "Alpha Mod",
          load_order: 1,
          new_unique: 0,
          new_occurrences: 0,
          unchanged_unique: 2,
          unchanged_occurrences: 4,
          entries: [
            {
              signature_hash: "u1",
              relpath: "common/a.txt",
              first_line: 1,
              message: "Old unchanged err",
              occurrences: 4,
              is_new: false,
              matched_via_fuzzy: false,
              baseline_occurrences: 4,
            },
          ],
        },
      ],
    });

    const { rerender } = render(
      <ErrorLogPanel
        report={report}
        loading={false}
        error={null}
        compareMode="last_run"
        onCompareModeChange={vi.fn()}
        pinning={false}
        onPinCurrentLog={vi.fn()}
        onClearPin={vi.fn()}
        onRefresh={vi.fn()}
        modNameMap={new Map(makeMods().map((m) => [m.registry_id, m]))}
        onInspectMod={vi.fn()}
        showUnchanged={false}
        onToggleShowUnchanged={onToggleShowUnchanged}
        focusedModId={null}
        onClearFocusedMod={vi.fn()}
        cameFromBaseline={false}
        onBackToBaseline={vi.fn()}
      />,
    );

    expect(screen.getByText("No new errors since Last Run")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show Unchanged" }));
    expect(onToggleShowUnchanged).toHaveBeenCalledWith(true);

    rerender(
      <ErrorLogPanel
        report={report}
        loading={false}
        error={null}
        compareMode="last_run"
        onCompareModeChange={vi.fn()}
        pinning={false}
        onPinCurrentLog={vi.fn()}
        onClearPin={vi.fn()}
        onRefresh={vi.fn()}
        modNameMap={new Map(makeMods().map((m) => [m.registry_id, m]))}
        onInspectMod={vi.fn()}
        showUnchanged={true}
        onToggleShowUnchanged={onToggleShowUnchanged}
        focusedModId={null}
        onClearFocusedMod={vi.fn()}
        cameFromBaseline={false}
        onBackToBaseline={vi.fn()}
      />,
    );
    expect(screen.queryByText("No new errors since Last Run")).not.toBeInTheDocument();
    expect(screen.getByText("Alpha Mod")).toBeInTheDocument();
  });

  it("disables missing baseline slot buttons and supports pin/update/clear", () => {
    const onPin = vi.fn();
    const onClear = vi.fn();
    const onMode = vi.fn();
    const reportNoSlots = makeEmptyReport({
      compare_mode: "all",
      baselines: { last_run: null, pinned: null },
    });
    const { rerender } = render(
      <ErrorLogPanel
        report={reportNoSlots}
        loading={false}
        error={null}
        compareMode="all"
        onCompareModeChange={onMode}
        pinning={false}
        onPinCurrentLog={onPin}
        onClearPin={onClear}
        onRefresh={vi.fn()}
        modNameMap={new Map()}
        onInspectMod={vi.fn()}
        showUnchanged={false}
        onToggleShowUnchanged={vi.fn()}
        focusedModId={null}
        onClearFocusedMod={vi.fn()}
        cameFromBaseline={false}
        onBackToBaseline={vi.fn()}
      />,
    );
    expect(screen.getByRole("button", { name: /^Last Run/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /^Pinned Baseline/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Pin Current Log" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Clear Pin" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Pin Current Log" }));
    expect(onPin).toHaveBeenCalledTimes(1);

    const reportPinned = makeEmptyReport({
      compare_mode: "pinned",
      baselines: {
        last_run: null,
        pinned: {
          captured_at: "2026-12-29T12:00:00Z",
          log_mtime_sec: 1798545000,
          game_version: "v4.6.2",
          unique_signatures: 5,
          total_occurrences: 9,
        },
      },
    });
    rerender(
      <ErrorLogPanel
        report={reportPinned}
        loading={false}
        error={null}
        compareMode="pinned"
        onCompareModeChange={onMode}
        pinning={false}
        onPinCurrentLog={onPin}
        onClearPin={onClear}
        onRefresh={vi.fn()}
        modNameMap={new Map()}
        onInspectMod={vi.fn()}
        showUnchanged={false}
        onToggleShowUnchanged={vi.fn()}
        focusedModId={null}
        onClearFocusedMod={vi.fn()}
        cameFromBaseline={false}
        onBackToBaseline={vi.fn()}
      />,
    );
    expect(screen.getByRole("button", { name: "Update Pin" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Clear Pin" }));
    expect(onClear).toHaveBeenCalledTimes(1);
  });

  it("wires BaselineAuditPanel View in Error Log button", () => {
    const onJumpToErrorLog = vi.fn();
    render(
      <BaselineAuditPanel
        baselineReport={makeBaselineReport()}
        baselineLoading={false}
        healthColor="text-emerald-300"
        severityFilter="all"
        onSeverityFilterChange={vi.fn()}
        categoryFilter="all"
        onCategoryFilterChange={vi.fn()}
        baselineSearch=""
        onBaselineSearchChange={vi.fn()}
        filteredFindings={makeBaselineReport().findings}
        modNameMap={new Map(makeMods().map((m) => [m.registry_id, m]))}
        onRefreshBaseline={vi.fn()}
        onInspectMod={vi.fn()}
        onJumpToConflicts={vi.fn()}
        onJumpToPatchBuilder={vi.fn()}
        onJumpToErrorLog={onJumpToErrorLog}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "View in Error Log" }));
    expect(onJumpToErrorLog).toHaveBeenCalledWith("mod/a.mod");
  });

  it("ValidateView handles tab badge states, Show All isolation, pin/clear, 404 fallback, disable refetch, stale responses, and jump-from-baseline", async () => {
    const onRefreshBaseline = vi.fn();
    const onDisableMod = vi.fn().mockResolvedValue({ ok: true });

    const allZeroReport = makeEmptyReport({
      compare_mode: "last_run",
      summary: {
        active_new_unique: 0,
        active_new_occurrences: 0,
        active_unchanged_unique: 1,
        active_unchanged_occurrences: 2,
        active_fuzzy_matched_unique: 0,
        knock_on_new_unique: 0,
        knock_on_unchanged_unique: 0,
        overridden_new_unique: 0,
        overridden_unchanged_unique: 0,
        affected_mod_count: 1,
        new_error_mod_count: 0,
        truncated_signatures: 0,
      },
      mod_groups: [
        {
          registry_id: "mod/a.mod",
          mod_name: "Alpha Mod",
          load_order: 1,
          new_unique: 0,
          new_occurrences: 0,
          unchanged_unique: 1,
          unchanged_occurrences: 2,
          entries: [
            {
              signature_hash: "u1",
              relpath: "common/a.txt",
              first_line: 1,
              message: "Unchanged alpha error",
              occurrences: 2,
              is_new: false,
              matched_via_fuzzy: false,
              baseline_occurrences: 2,
            },
          ],
        },
      ],
    });
    const pinnedReport = makeEmptyReport({
      compare_mode: "pinned",
      baselines: {
        last_run: allZeroReport.baselines.last_run,
        pinned: {
          captured_at: "2026-12-29T13:00:00Z",
          log_mtime_sec: 1798546200,
          game_version: "v4.6.2",
          unique_signatures: 1,
          total_occurrences: 2,
        },
      },
      mod_groups: allZeroReport.mod_groups,
      summary: allZeroReport.summary,
    });
    const allModeReport = makeEmptyReport({
      compare_mode: "all",
      summary: {
        ...allZeroReport.summary,
        active_new_unique: 5,
        active_unchanged_unique: 0,
      },
    });

    vi.mocked(api.getErrorLogReport).mockResolvedValue(allZeroReport);
    vi.mocked(api.pinErrorLogBaseline).mockResolvedValue(pinnedReport);
    vi.mocked(api.clearErrorLogPin).mockResolvedValue(allZeroReport);

    const { rerender } = render(
      <ValidateView
        activePlayset={makeSamplePlayset()}
        mods={makeMods()}
        baselineReport={makeBaselineReport({
          error_log_summary: {
            log_available: true,
            compare_mode: "last_run",
            has_baseline: true,
            active_new_unique: 0,
            active_total_unique: 1,
          },
        })}
        baselineLoading={false}
        busyAction={null}
        onRefreshBaseline={onRefreshBaseline}
        onInspectMod={vi.fn()}
        onJumpToConflicts={vi.fn()}
        onJumpToPatchBuilder={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onApplySimulatedOrder={vi.fn().mockResolvedValue(true)}
        enabledModIds={new Set(["mod/a.mod", "mod/b.mod"])}
        onDisableMod={onDisableMod}
      />,
    );

    // Emerald 0 new badge
    const errorLogTab = screen.getByRole("button", { name: /^Error Log/i });
    expect(within(errorLogTab).getByText("0 new")).toBeInTheDocument();

    // Jump from Baseline Health on an all-0-new report -> auto-enables Show Unchanged, yields clean card, expands focused mod.
    await waitFor(() => expect(api.getErrorLogReport).toHaveBeenCalledWith("auto"));
    fireEvent.click(screen.getByRole("button", { name: "View in Error Log" }));
    expect(await screen.findByText("Unchanged alpha error")).toBeInTheDocument();
    expect(screen.queryByText("No new errors since Last Run")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Back to Baseline Health/i })).toBeInTheDocument();

    // Inline Disable triggers refetch of getErrorLogReport
    const callsBeforeDisable = vi.mocked(api.getErrorLogReport).mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Disable" }));
    await waitFor(() => expect(onDisableMod).toHaveBeenCalledWith("mod/a.mod"));
    await waitFor(() =>
      expect(vi.mocked(api.getErrorLogReport).mock.calls.length).toBeGreaterThan(callsBeforeDisable),
    );

    // Pin & Clear Pin call onRefreshBaseline
    fireEvent.click(screen.getByRole("button", { name: "Pin Current Log" }));
    await waitFor(() => expect(api.pinErrorLogBaseline).toHaveBeenCalledTimes(1));
    expect(onRefreshBaseline).toHaveBeenCalledTimes(1);
    expect(await screen.findByRole("button", { name: "Update Pin" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Clear Pin" }));
    await waitFor(() => expect(api.clearErrorLogPin).toHaveBeenCalledTimes(1));
    expect(onRefreshBaseline).toHaveBeenCalledTimes(2);

    // Show All does NOT turn badge amber "5 new"
    vi.mocked(api.getErrorLogReport).mockResolvedValueOnce(allModeReport);
    fireEvent.click(screen.getByRole("button", { name: "Show All" }));
    await waitFor(() => expect(api.getErrorLogReport).toHaveBeenCalledWith("all"));
    expect(within(screen.getByRole("button", { name: /^Error Log/i })).getByText("0 new")).toBeInTheDocument();

    // 404 on explicit last_run falls back to auto and refetches
    vi.mocked(api.getErrorLogReport)
      .mockRejectedValueOnce(new ApiError(404, "No last_run baseline"))
      .mockResolvedValueOnce(allZeroReport);
    fireEvent.click(screen.getByRole("button", { name: /^Last Run/i }));
    await waitFor(() => expect(api.getErrorLogReport).toHaveBeenLastCalledWith("auto"));

    // Back to Baseline Health clears state
    fireEvent.click(screen.getByRole("button", { name: /Back to Baseline Health/i }));
    expect(screen.getByRole("button", { name: "View in Error Log" })).toBeInTheDocument();

    // Deduped/Raw preference persists in ValidateView across sub-tab switches
    fireEvent.click(screen.getByRole("button", { name: "View in Error Log" }));
    expect(screen.getByRole("button", { name: "Deduped" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Raw" }));
    expect(screen.getByRole("button", { name: "Raw" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: /Back to Baseline Health/i }));
    fireEvent.click(screen.getByRole("button", { name: "View in Error Log" }));
    expect(screen.getByRole("button", { name: "Raw" })).toHaveAttribute("aria-pressed", "true");

    // Amber N new badge and slate no-baseline badge
    rerender(
      <ValidateView
        activePlayset={makeSamplePlayset()}
        mods={makeMods()}
        baselineReport={makeBaselineReport({
          error_log_summary: {
            log_available: true,
            compare_mode: "last_run",
            has_baseline: true,
            active_new_unique: 3,
            active_total_unique: 5,
          },
        })}
        baselineLoading={false}
        busyAction={null}
        onRefreshBaseline={onRefreshBaseline}
        onInspectMod={vi.fn()}
        onJumpToConflicts={vi.fn()}
        onJumpToPatchBuilder={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onApplySimulatedOrder={vi.fn().mockResolvedValue(true)}
      />,
    );
    expect(within(screen.getByRole("button", { name: /^Error Log/i })).getByText("3 new")).toBeInTheDocument();

    rerender(
      <ValidateView
        activePlayset={makeSamplePlayset()}
        mods={makeMods()}
        baselineReport={makeBaselineReport({
          error_log_summary: {
            log_available: true,
            compare_mode: "all",
            has_baseline: false,
            active_new_unique: 9,
            active_total_unique: 9,
          },
        })}
        baselineLoading={false}
        busyAction={null}
        onRefreshBaseline={onRefreshBaseline}
        onInspectMod={vi.fn()}
        onJumpToConflicts={vi.fn()}
        onJumpToPatchBuilder={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onApplySimulatedOrder={vi.fn().mockResolvedValue(true)}
      />,
    );
    expect(within(screen.getByRole("button", { name: /^Error Log/i })).getByText("9")).toBeInTheDocument();
  });

  it("ignores stale out-of-order getErrorLogReport responses", async () => {
    let resolveFirst!: (val: ErrorLogReportResponse) => void;
    let resolveSecond!: (val: ErrorLogReportResponse) => void;
    vi.mocked(api.getErrorLogReport)
      .mockImplementationOnce(() => new Promise((r) => { resolveFirst = r; }))
      .mockImplementationOnce(() => new Promise((r) => { resolveSecond = r; }));

    const { rerender } = render(
      <ValidateView
        activePlayset={makeSamplePlayset()}
        mods={[]}
        baselineReport={null}
        baselineLoading={false}
        busyAction={null}
        onRefreshBaseline={vi.fn()}
        onInspectMod={vi.fn()}
        onJumpToConflicts={vi.fn()}
        onJumpToPatchBuilder={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onApplySimulatedOrder={vi.fn().mockResolvedValue(true)}
        subTab="error-log"
      />,
    );

    rerender(
      <ValidateView
        activePlayset={{ ...makeSamplePlayset(), slug: "second" }}
        mods={[]}
        baselineReport={null}
        baselineLoading={false}
        busyAction={null}
        onRefreshBaseline={vi.fn()}
        onInspectMod={vi.fn()}
        onJumpToConflicts={vi.fn()}
        onJumpToPatchBuilder={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onApplySimulatedOrder={vi.fn().mockResolvedValue(true)}
        subTab="error-log"
      />,
    );

    resolveSecond(
      makeEmptyReport({
        playset_slug: "second",
        compare_mode: "all",
        baselines: { last_run: null, pinned: null },
        mod_groups: [
          {
            registry_id: "mod/b.mod",
            mod_name: "Fresh Second Mod",
            load_order: 1,
            new_unique: 1,
            new_occurrences: 1,
            unchanged_unique: 0,
            unchanged_occurrences: 0,
            entries: [
              {
                signature_hash: "s2",
                relpath: "common/b.txt",
                first_line: 1,
                message: "fresh err",
                occurrences: 1,
                is_new: true,
                matched_via_fuzzy: false,
                baseline_occurrences: null,
              },
            ],
          },
        ],
      }),
    );
    expect(await screen.findByText("Fresh Second Mod")).toBeInTheDocument();

    resolveFirst(
      makeEmptyReport({
        playset_slug: "main",
        compare_mode: "all",
        baselines: { last_run: null, pinned: null },
        mod_groups: [
          {
            registry_id: "mod/a.mod",
            mod_name: "Stale First Mod",
            load_order: 1,
            new_unique: 1,
            new_occurrences: 1,
            unchanged_unique: 0,
            unchanged_occurrences: 0,
            entries: [
              {
                signature_hash: "s1",
                relpath: "common/a.txt",
                first_line: 1,
                message: "stale err",
                occurrences: 1,
                is_new: true,
                matched_via_fuzzy: false,
                baseline_occurrences: null,
              },
            ],
          },
        ],
      }),
    );
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.getByText("Fresh Second Mod")).toBeInTheDocument();
    expect(screen.queryByText("Stale First Mod")).not.toBeInTheDocument();
  });

  it("confirms and retries with force=true on 409 stale_error_log", async () => {
    const onRefreshBaseline = vi.fn();
    vi.mocked(api.getErrorLogReport).mockResolvedValue(makeEmptyReport());
    vi.mocked(api.pinErrorLogBaseline)
      .mockRejectedValueOnce(new ApiError(409, "Log is older than active load order.", "stale_error_log"))
      .mockResolvedValueOnce(makeEmptyReport({ compare_mode: "pinned" }));
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);

    render(
      <ValidateView
        activePlayset={makeSamplePlayset()}
        mods={makeMods()}
        baselineReport={makeBaselineReport()}
        baselineLoading={false}
        busyAction={null}
        onRefreshBaseline={onRefreshBaseline}
        onInspectMod={vi.fn()}
        onJumpToConflicts={vi.fn()}
        onJumpToPatchBuilder={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onApplySimulatedOrder={vi.fn().mockResolvedValue(true)}
        subTab="error-log"
      />,
    );

    fireEvent.click(await screen.findByRole("button", { name: "Pin Current Log" }));
    await waitFor(() => expect(confirmSpy).toHaveBeenCalledTimes(1));
    expect(confirmSpy).toHaveBeenCalledWith(
      "Log is older than active load order.\n\nPin this log anyway?",
    );
    await waitFor(() => expect(api.pinErrorLogBaseline).toHaveBeenNthCalledWith(1, false));
    await waitFor(() => expect(api.pinErrorLogBaseline).toHaveBeenNthCalledWith(2, true));
    expect(onRefreshBaseline).toHaveBeenCalledTimes(1);
    confirmSpy.mockRestore();
  });

  it("cancels cleanly without error when user declines stale_error_log confirm", async () => {
    vi.mocked(api.getErrorLogReport).mockResolvedValue(makeEmptyReport());
    vi.mocked(api.pinErrorLogBaseline).mockRejectedValueOnce(
      new ApiError(409, "Log is older than active load order.", "stale_error_log"),
    );
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);

    render(
      <ValidateView
        activePlayset={makeSamplePlayset()}
        mods={makeMods()}
        baselineReport={makeBaselineReport()}
        baselineLoading={false}
        busyAction={null}
        onRefreshBaseline={vi.fn()}
        onInspectMod={vi.fn()}
        onJumpToConflicts={vi.fn()}
        onJumpToPatchBuilder={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onApplySimulatedOrder={vi.fn().mockResolvedValue(true)}
        subTab="error-log"
      />,
    );

    fireEvent.click(await screen.findByRole("button", { name: "Pin Current Log" }));
    await waitFor(() => expect(confirmSpy).toHaveBeenCalledTimes(1));
    expect(api.pinErrorLogBaseline).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("Log is older than active load order.")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pin Current Log" })).not.toBeDisabled();
    confirmSpy.mockRestore();
  });

  it("shows inline error and clears spinner when forced retry rejects", async () => {
    vi.mocked(api.getErrorLogReport).mockResolvedValue(makeEmptyReport());
    vi.mocked(api.pinErrorLogBaseline)
      .mockRejectedValueOnce(new ApiError(409, "Log is older than active load order.", "stale_error_log"))
      .mockRejectedValueOnce(new ApiError(409, "Stellaris is now running."));
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);

    render(
      <ValidateView
        activePlayset={makeSamplePlayset()}
        mods={makeMods()}
        baselineReport={makeBaselineReport()}
        baselineLoading={false}
        busyAction={null}
        onRefreshBaseline={vi.fn()}
        onInspectMod={vi.fn()}
        onJumpToConflicts={vi.fn()}
        onJumpToPatchBuilder={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onApplySimulatedOrder={vi.fn().mockResolvedValue(true)}
        subTab="error-log"
      />,
    );

    fireEvent.click(await screen.findByRole("button", { name: "Pin Current Log" }));
    expect(await screen.findByText("Stellaris is now running.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pin Current Log" })).not.toBeDisabled();
    confirmSpy.mockRestore();
  });

  it("shows inline error without confirming or retrying on running-game 409", async () => {
    vi.mocked(api.getErrorLogReport).mockResolvedValue(makeEmptyReport());
    vi.mocked(api.pinErrorLogBaseline).mockRejectedValueOnce(
      new ApiError(409, "Close Stellaris before pinning error.log."),
    );
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);

    render(
      <ValidateView
        activePlayset={makeSamplePlayset()}
        mods={makeMods()}
        baselineReport={makeBaselineReport()}
        baselineLoading={false}
        busyAction={null}
        onRefreshBaseline={vi.fn()}
        onInspectMod={vi.fn()}
        onJumpToConflicts={vi.fn()}
        onJumpToPatchBuilder={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onApplySimulatedOrder={vi.fn().mockResolvedValue(true)}
        subTab="error-log"
      />,
    );

    fireEvent.click(await screen.findByRole("button", { name: "Pin Current Log" }));
    expect(await screen.findByText("Close Stellaris before pinning error.log.")).toBeInTheDocument();
    expect(confirmSpy).not.toHaveBeenCalled();
    expect(api.pinErrorLogBaseline).toHaveBeenCalledTimes(1);
    confirmSpy.mockRestore();
  });
});
