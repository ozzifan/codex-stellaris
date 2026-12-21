import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { AuditFinding, BaselineReport, DisableModResult, ModSummary } from "../api/types";
import { BaselineAuditPanel } from "../components/validate/BaselineAuditPanel";

vi.mock("../api/client", () => {
  class MockApiError extends Error {
    status: number;
    detail: string;
    constructor(status: number, detail: string) {
      super(detail);
      this.name = "ApiError";
      this.status = status;
      this.detail = detail;
    }
  }
  return {
    ApiError: MockApiError,
    api: {
      ignoreFindings: vi.fn(),
      unignoreFindings: vi.fn(),
    },
  };
});

const MOD_A: ModSummary = {
  registry_id: "mod/ugc_101.mod",
  name: "Alpha Mod",
  supported_version: "4.0.*",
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
  win_count: 0,
  loss_count: 0,
};

const MOD_B: ModSummary = {
  ...MOD_A,
  registry_id: "mod/ugc_202.mod",
  name: "Beta Mod",
  remote_file_id: "202",
};

function makeFinding(overrides: Partial<AuditFinding> = {}): AuditFinding {
  return {
    finding_id: "f_1",
    code: "major_version_older",
    severity: "warning",
    category: "compatibility",
    title: "Outdated mod",
    detail: "Targets an older Stellaris version.",
    registry_ids: [MOD_A.registry_id],
    suggested_action: "Disable or update.",
    ignored: false,
    ...overrides,
  };
}

function makeReport(findings: AuditFinding[]): BaselineReport {
  return {
    summary: {
      errors: findings.filter((f) => f.severity === "error").length,
      warnings: findings.filter((f) => f.severity === "warning").length,
      infos: findings.filter((f) => f.severity === "info").length,
      total_findings: findings.length,
      health_score: 80,
    },
    counts_by_code: {},
    findings,
    error_log_mtime: null,
    ignored_count: 0,
  };
}

function renderPanel(
  findings: AuditFinding[],
  opts: {
    enabledModIds?: Set<string>;
    onDisableMod?: (registryId: string) => Promise<DisableModResult>;
    modMap?: Map<string, ModSummary>;
  } = {},
) {
  const modNameMap =
    opts.modMap ??
    new Map<string, ModSummary>([
      [MOD_A.registry_id, MOD_A],
      [MOD_B.registry_id, MOD_B],
    ]);
  return render(
    <BaselineAuditPanel
      baselineReport={makeReport(findings)}
      baselineLoading={false}
      healthColor="text-amber-300"
      severityFilter="all"
      onSeverityFilterChange={vi.fn()}
      categoryFilter="all"
      onCategoryFilterChange={vi.fn()}
      baselineSearch=""
      onBaselineSearchChange={vi.fn()}
      filteredFindings={findings}
      modNameMap={modNameMap}
      onRefreshBaseline={vi.fn()}
      onInspectMod={vi.fn()}
      onJumpToConflicts={vi.fn()}
      onJumpToPatchBuilder={vi.fn()}
      enabledModIds={opts.enabledModIds}
      onDisableMod={opts.onDisableMod}
    />,
  );
}

describe("BaselineAuditPanel inline Disable buttons", () => {
  it("renders a Disable button for a single enabled mod including missing_descriptor absent from modNameMap", async () => {
    const onDisableMod = vi.fn().mockResolvedValue({ ok: true });
    const orphanId = "mod/ugc_999.mod";
    const finding = makeFinding({
      finding_id: "f_missing_desc",
      code: "missing_descriptor",
      severity: "error",
      category: "files",
      title: "Missing descriptor",
      registry_ids: [orphanId],
    });

    renderPanel([finding], {
      enabledModIds: new Set([orphanId]),
      onDisableMod,
      modMap: new Map(),
    });

    const disableBtn = screen.getByRole("button", { name: /^Disable$/i });
    expect(disableBtn).toHaveAttribute(
      "title",
      `Disable "${orphanId}" in active playset`,
    );

    fireEvent.click(disableBtn);
    await waitFor(() => {
      expect(onDisableMod).toHaveBeenCalledWith(orphanId);
    });
  });

  it("renders per-chip Disable buttons for multiple enabled mods", async () => {
    const onDisableMod = vi.fn().mockResolvedValue({ ok: true });
    const finding = makeFinding({
      finding_id: "f_dup",
      code: "duplicate_workshop_id",
      category: "launcher",
      registry_ids: [MOD_A.registry_id, MOD_B.registry_id],
    });

    renderPanel([finding], {
      enabledModIds: new Set([MOD_A.registry_id, MOD_B.registry_id]),
      onDisableMod,
    });

    const buttons = screen.getAllByRole("button", { name: /^Disable$/i });
    expect(buttons).toHaveLength(2);
    expect(buttons[0]).toHaveAttribute("title", 'Disable "Alpha Mod" in active playset');
    expect(buttons[1]).toHaveAttribute("title", 'Disable "Beta Mod" in active playset');

    fireEvent.click(buttons[1]);
    await waitFor(() => {
      expect(onDisableMod).toHaveBeenCalledWith(MOD_B.registry_id);
    });
  });

  it("does not render Disable buttons for patch_needs_deploy, missing_dependency, or unregistered_local_mod", () => {
    const onDisableMod = vi.fn().mockResolvedValue({ ok: true });
    const findings = [
      makeFinding({
        finding_id: "f_patch",
        code: "patch_needs_deploy",
        category: "patches",
      }),
      makeFinding({
        finding_id: "f_dep",
        code: "missing_dependency",
        category: "dependencies",
      }),
      makeFinding({
        finding_id: "f_unreg",
        code: "unregistered_local_mod",
        category: "launcher",
      }),
    ];

    renderPanel(findings, {
      enabledModIds: new Set([MOD_A.registry_id]),
      onDisableMod,
    });

    expect(screen.queryByRole("button", { name: /^Disable$/i })).not.toBeInTheDocument();
  });

  it("does not render Disable buttons for disabled or non-playset mods", () => {
    const onDisableMod = vi.fn().mockResolvedValue({ ok: true });
    const finding = makeFinding({
      registry_ids: [MOD_A.registry_id, MOD_B.registry_id],
    });

    renderPanel([finding], {
      enabledModIds: new Set([MOD_A.registry_id]),
      onDisableMod,
    });

    const buttons = screen.getAllByRole("button", { name: /^Disable$/i });
    expect(buttons).toHaveLength(1);
    expect(buttons[0]).toHaveAttribute("title", 'Disable "Alpha Mod" in active playset');
  });

  it("locks every Disable button and shows a spinner while a disable request is in flight", async () => {
    let resolveDisable: (val: DisableModResult) => void = () => {};
    const onDisableMod = vi.fn(
      () =>
        new Promise<DisableModResult>((resolve) => {
          resolveDisable = resolve;
        }),
    );
    const finding = makeFinding({
      code: "duplicate_mod_name",
      registry_ids: [MOD_A.registry_id, MOD_B.registry_id],
    });

    renderPanel([finding], {
      enabledModIds: new Set([MOD_A.registry_id, MOD_B.registry_id]),
      onDisableMod,
    });

    const buttons = screen.getAllByRole("button", { name: /^Disable$/i });
    fireEvent.click(buttons[0]);

    await waitFor(() => {
      for (const btn of buttons) {
        expect(btn).toBeDisabled();
        expect(btn.querySelector(".animate-spin")).not.toBeNull();
      }
    });

    resolveDisable({ ok: true });

    await waitFor(() => {
      for (const btn of buttons) {
        expect(btn).not.toBeDisabled();
      }
    });
  });

  it("displays the exact error string inline in the alert banner on failure", async () => {
    const onDisableMod = vi
      .fn()
      .mockResolvedValueOnce({ ok: false, error: "Launcher DB locked by Paradox" })
      .mockResolvedValueOnce({ ok: true });
    const finding = makeFinding({
      code: "engine_log_errors",
      category: "logs",
      registry_ids: [MOD_A.registry_id],
    });

    renderPanel([finding], {
      enabledModIds: new Set([MOD_A.registry_id]),
      onDisableMod,
    });

    const disableBtn = screen.getByRole("button", { name: /^Disable$/i });
    fireEvent.click(disableBtn);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Launcher DB locked by Paradox");

    // Clicking again clears the previous error
    fireEvent.click(disableBtn);
    await waitFor(() => {
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });
  });
});
