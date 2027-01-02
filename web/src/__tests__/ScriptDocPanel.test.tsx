import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { ScriptDocPanel } from "../components/validate/ScriptDocPanel";
import { ValidateView } from "../views/ValidateView";
import type { ScriptDocFindingDto, ScriptDocReportDto } from "../api/types";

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
      fetchScriptDocs: vi.fn(),
      scanScriptDocs: vi.fn(),
      getErrorLogReport: vi.fn().mockResolvedValue({
        log_available: false,
        playset_slug: "room",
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
      }),
      fetchValidateCandidates: vi.fn().mockResolvedValue({
        scanned: false,
        playset_slug: "room",
        total_candidates: 0,
        summary: { Blocked: 0, Conflict: 0, Caution: 0, Clean: 0 },
        items: [],
      }),
    },
  };
});

function makeReport(overrides: Partial<ScriptDocReportDto> = {}): ScriptDocReportDto {
  return {
    scanned: false,
    docs_available: true,
    docs_stale: false,
    vanilla_available: true,
    docs_source: "/user/logs/script_documentation",
    playset_slug: "room",
    game_version: "v4.6.2",
    installed_game_version: "v4.6.2",
    generated_at: "",
    elapsed_ms: 0,
    scanned_mod_count: 0,
    scanned_file_count: 0,
    skipped_file_count: 0,
    truncated: false,
    total_findings: 0,
    summary: {
      total: 0,
      certain: 0,
      uncertain: 0,
      unknown: 0,
      wrong_kind: 0,
      capitalisation: 0,
      unsure: 0,
      elsewhere: 0,
      bom: 0,
    },
    findings: [],
    ...overrides,
  };
}

const sampleFindings: ScriptDocFindingDto[] = [
  {
    file: "events/alpha.txt",
    line: 12,
    name: "removed_effect_foo",
    kind: "unknown",
    ctx: "effect",
    uncertain: false,
    mod_name: "Alpha Mod",
    registry_id: "mod/alpha.mod",
  },
  {
    file: "events/beta.txt",
    line: 30,
    name: "Add_Resource",
    kind: "capitalisation",
    ctx: "effect",
    uncertain: true,
    mod_name: "Beta Mod",
    registry_id: "mod/beta.mod",
  },
  {
    file: "events/gamma.txt",
    line: 42,
    name: "is_fanatical",
    kind: "elsewhere",
    ctx: "trigger",
    uncertain: true,
    mod_name: "Gamma Mod",
    registry_id: "mod/gamma.mod",
  },
];

afterEach(() => {
  vi.clearAllMocks();
});

describe("ScriptDocPanel", () => {
  it("reloads after a re-index, resets a missing mod filter and clears a report that fails (SC-605)", async () => {
    const scanned = (i: number) =>
      makeReport({ scanned: true, total_findings: 1, findings: [{ ...sampleFindings[0], name: `n${i}`, mod_name: `Mod ${i}` }] });
    const panel = (refreshToken: number) => (
      <ScriptDocPanel activePlaysetSlug="room" refreshToken={refreshToken} onInspectMod={vi.fn()} />
    );
    vi.mocked(api.fetchScriptDocs).mockResolvedValue(scanned(1));
    const { rerender } = render(panel(0));
    expect(await screen.findByText("n1")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: /mod/i }), { target: { value: "Mod 1" } });

    vi.mocked(api.fetchScriptDocs).mockResolvedValue(scanned(2));
    rerender(panel(1));
    expect(await screen.findByText("n2")).toBeInTheDocument();

    vi.mocked(api.fetchScriptDocs).mockRejectedValue(new Error("x"));
    rerender(panel(2));
    expect(await screen.findByText(/Failed to load script documentation/i)).toBeInTheDocument();
    expect(screen.queryByText("n2")).not.toBeInTheDocument();
  });

  it("shows the names-only disclaimer, disables Scan when vanilla is missing, and re-checks missing docs", async () => {
    vi.mocked(api.fetchScriptDocs)
      .mockResolvedValueOnce(
        makeReport({ vanilla_available: false, docs_available: false }),
      )
      .mockResolvedValueOnce(
        makeReport({ vanilla_available: true, docs_available: false }),
      )
      .mockResolvedValueOnce(
        makeReport({ vanilla_available: true, docs_available: true, docs_stale: true }),
      );

    render(<ScriptDocPanel activePlaysetSlug="room" />);

    expect(
      screen.getByText(/checks effect and trigger names only/i),
    ).toBeInTheDocument();

    await screen.findByText(/game directory is not configured/i);
    const scanBtn = screen.getByRole("button", { name: /scan script docs/i });
    expect(scanBtn).toBeDisabled();
    fireEvent.click(scanBtn);
    expect(api.scanScriptDocs).not.toHaveBeenCalled();

    // Re-check -> vanilla available, docs missing
    fireEvent.click(screen.getByRole("button", { name: /re-check/i }));
    await screen.findByText(/launch stellaris once/i);
    expect(scanBtn).not.toBeDisabled();

    // Re-check after launching Stellaris -> docs appear (stale warning shown)
    fireEvent.click(screen.getByRole("button", { name: /re-check/i }));
    await screen.findByText(/older than the installed stellaris executable/i);
    expect(screen.queryByText(/logs were not found/i)).not.toBeInTheDocument();
  });

  it("scans findings, hides uncertain by default, supports filters/onInspectMod, and shows scanned-state alerts & truncation", async () => {
    const scannedReport = makeReport({
      scanned: true,
      docs_stale: true,
      scanned_mod_count: 2,
      scanned_file_count: 5,
      truncated: true,
      total_findings: 510,
      summary: {
        total: 510,
        certain: 508,
        uncertain: 2,
        unknown: 508,
        wrong_kind: 0,
        capitalisation: 1,
        unsure: 0,
        elsewhere: 1,
        bom: 0,
      },
      findings: sampleFindings,
    });
    vi.mocked(api.fetchScriptDocs).mockResolvedValue(makeReport());
    vi.mocked(api.scanScriptDocs).mockResolvedValue(scannedReport);

    const onInspectMod = vi.fn();
    render(<ScriptDocPanel activePlaysetSlug="room" onInspectMod={onInspectMod} />);

    await screen.findByText(/click scan script docs/i);
    fireEvent.click(screen.getByRole("button", { name: /scan script docs/i }));

    await screen.findByText("removed_effect_foo");
    expect(screen.getByText(/older than the installed stellaris executable/i)).toBeInTheDocument();
    expect(screen.getByText(/Unknown: 508/)).toBeInTheDocument();
    expect(screen.getByText(/Not in Playset: 1/)).toBeInTheDocument();
    expect(screen.getByText(/Showing first 3 of 510/)).toBeInTheDocument();

    // Elsewhere ("Not defined in this playset") is shown by default in its own group,
    // separate from certain findings, while capitalisation/unsure remain hidden until toggled.
    expect(screen.getByText(/Not defined in this playset \(1\)/)).toBeInTheDocument();
    expect(screen.getByText("is_fanatical")).toBeInTheDocument();
    expect(screen.queryByText("Add_Resource")).not.toBeInTheDocument();

    // Toggling Show Uncertain reveals capitalisation with Uncertain badge
    fireEvent.click(screen.getByLabelText(/show uncertain/i));
    expect(screen.getByText("Add_Resource")).toBeInTheDocument();
    expect(screen.getByText("Uncertain")).toBeInTheDocument();

    // Clicking mod name calls onInspectMod with registry_id
    fireEvent.click(screen.getByRole("button", { name: "Alpha Mod" }));
    expect(onInspectMod).toHaveBeenCalledWith("mod/alpha.mod");

    // Filters narrow the table
    fireEvent.change(screen.getByLabelText("Filter by mod"), {
      target: { value: "Beta Mod" },
    });
    expect(screen.queryByText("removed_effect_foo")).not.toBeInTheDocument();
    expect(screen.getByText("Add_Resource")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Filter by mod"), {
      target: { value: "all" },
    });
    fireEvent.change(screen.getByLabelText("Filter by kind"), {
      target: { value: "unknown" },
    });
    expect(screen.getByText("removed_effect_foo")).toBeInTheDocument();
    expect(screen.queryByText("Add_Resource")).not.toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText(/filter by name/i), {
      target: { value: "zzz_no_match" },
    });
    expect(screen.getByText(/no findings match the current filters/i)).toBeInTheDocument();
  });

  it("replaces an earlier scanned report when POST returns scanned=false and surfaces errors", async () => {
    vi.mocked(api.fetchScriptDocs).mockResolvedValue(
      makeReport({
        scanned: true,
        total_findings: 1,
        summary: {
          total: 1,
          certain: 1,
          uncertain: 0,
          unknown: 1,
          wrong_kind: 0,
          capitalisation: 0,
          unsure: 0,
          elsewhere: 0,
          bom: 0,
        },
        findings: [sampleFindings[0]],
      }),
    );
    vi.mocked(api.scanScriptDocs)
      .mockResolvedValueOnce(makeReport({ scanned: false, docs_available: false }))
      .mockRejectedValueOnce(new Error("Scan boom"));

    render(<ScriptDocPanel activePlaysetSlug="room" />);
    await screen.findByText("removed_effect_foo");

    // POST returning scanned: false replaces earlier rows
    fireEvent.click(screen.getByRole("button", { name: /scan script docs/i }));
    await screen.findByText(/click scan script docs/i);
    expect(screen.queryByText("removed_effect_foo")).not.toBeInTheDocument();

    // Failed POST shows error and clears scanning state
    fireEvent.click(screen.getByRole("button", { name: /scan script docs/i }));
    await screen.findByText(/failed to scan script documentation/i);
    expect(screen.getByRole("button", { name: /scan script docs/i })).not.toBeDisabled();
  });

  it("invalidates in-flight scan when activePlaysetSlug changes", async () => {
    let resolveSlowScan!: (r: ScriptDocReportDto) => void;
    vi.mocked(api.fetchScriptDocs)
      .mockResolvedValueOnce(makeReport({ playset_slug: "ps1" }))
      .mockResolvedValueOnce(makeReport({ playset_slug: "ps2" }));
    vi.mocked(api.scanScriptDocs).mockImplementation(
      () => new Promise<ScriptDocReportDto>((resolve) => { resolveSlowScan = resolve; }),
    );

    const { rerender } = render(<ScriptDocPanel activePlaysetSlug="ps1" />);
    await screen.findByText(/click scan script docs/i);

    fireEvent.click(screen.getByRole("button", { name: /scan script docs/i }));
    rerender(<ScriptDocPanel activePlaysetSlug="ps2" />);

    await waitFor(() => {
      expect(api.fetchScriptDocs).toHaveBeenCalledTimes(2);
    });

    resolveSlowScan(
      makeReport({
        scanned: true,
        playset_slug: "ps1",
        total_findings: 1,
        findings: [sampleFindings[0]],
      }),
    );

    await waitFor(() => {
      expect(screen.queryByText("removed_effect_foo")).not.toBeInTheDocument();
    });
  });

  it("renders ScriptDocPanel from ValidateView Script Docs sub-tab", async () => {
    vi.mocked(api.fetchScriptDocs).mockResolvedValue(makeReport());
    render(
      <ValidateView
        activePlayset={null}
        mods={[]}
        baselineReport={null}
        baselineLoading={false}
        busyAction={null}
        onRefreshBaseline={vi.fn()}
        onInspectMod={vi.fn()}
        onJumpToConflicts={vi.fn()}
        onJumpToPatchBuilder={vi.fn()}
        onRefreshSteam={vi.fn().mockResolvedValue(undefined)}
        onApplySimulatedOrder={vi.fn().mockResolvedValue(undefined)}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /script docs/i }));
    await screen.findByText(/checks effect and trigger names only/i);
    expect(api.fetchScriptDocs).toHaveBeenCalledTimes(1);
  });

  it("enables Show Uncertain when forceShowUncertainToken increments", async () => {
    vi.mocked(api.fetchScriptDocs).mockResolvedValue(
      makeReport({
        scanned: true,
        total_findings: 1,
        summary: {
          total: 1,
          certain: 0,
          uncertain: 1,
          unknown: 0,
          wrong_kind: 0,
          capitalisation: 1,
          unsure: 0,
          elsewhere: 0,
          bom: 0,
        },
        findings: [sampleFindings[1]],
      }),
    );

    const { rerender } = render(
      <ScriptDocPanel activePlaysetSlug="room" forceShowUncertainToken={0} />,
    );
    await screen.findByText(/no findings match the current filters/i);
    expect(screen.queryByText("Add_Resource")).not.toBeInTheDocument();

    rerender(
      <ScriptDocPanel activePlaysetSlug="room" forceShowUncertainToken={1} />,
    );
    await screen.findByText("Add_Resource");
  });
});
