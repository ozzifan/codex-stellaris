import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../api/client";
import { PatchBuilderView } from "../views/PatchBuilderView";
import type { EntryStalenessDto, PatchDetail, PatchEntryDto, PatchSummary } from "../api/types";

vi.mock("../api/client", () => {
  class ApiError extends Error {
    status: number;
    detail: string;
    constructor(status = 500, detail = "") {
      super(detail);
      this.name = "ApiError";
      this.status = status;
      this.detail = detail;
    }
  }
  return {
    ApiError,
    api: {
      getPatch: vi.fn(),
      getPatchesHistory: vi.fn(),
      createPatchEntry: vi.fn(),
      updatePatchEntry: vi.fn(),
      deletePatchEntry: vi.fn(),
    },
  };
});

function entry(
  id: string,
  content: string,
  updatedAt = "t1",
  overrides: Partial<PatchEntryDto> = {},
): PatchEntryDto {
  return {
    entry_id: id,
    tier: "file",
    category: "common/buildings",
    key: `${id}_key`,
    rule: "LIOS",
    conflict_id: null,
    source_mod: "m",
    source_relpath: `common/buildings/${id}.txt`,
    target_filename: `${id}.txt`,
    content_kind: "text",
    local_vars: {},
    content,
    blob_path: null,
    updated_at: updatedAt,
    ...overrides,
  };
}

function summary(slug: string): PatchSummary {
  return {
    slug,
    name: slug.toUpperCase(),
    description: "",
    supported_version: "",
    tags: [],
    entry_count: 2,
    latest_sha: null,
    last_deployed_sha: null,
    deployed: false,
    needs_deploy: false,
    registry_id: "",
  };
}

function detail(slug: string, entries: PatchEntryDto[], corrupt: string[] = []): PatchDetail {
  return {
    meta: { slug, name: slug, description: "", supported_version: "", tags: [], created_at: "", updated_at: "" },
    entries,
    files: [],
    latest_sha: null,
    last_deployed_sha: null,
    deployed: false,
    needs_deploy: false,
    registry_id: "",
    corrupt_entries: corrupt,
  };
}

function renderView(patches = [summary("p")]) {
  const onRefresh = vi.fn().mockResolvedValue(undefined);
  const onToast = vi.fn();
  render(<PatchBuilderView patches={patches} paradoxStatus={null} onRefresh={onRefresh} onToast={onToast} />);
  return { onRefresh, onToast };
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.mocked(api.getPatch).mockReset();
  vi.mocked(api.updatePatchEntry).mockReset();
});

describe("PatchBuilderView unsaved edits (N9)", () => {
  it("asks before switching entries with unsaved edits, and keeps them if declined", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockResolvedValue(detail("p", [entry("e1", "one"), entry("e2", "two")]));
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    renderView();
    const editor = await screen.findByDisplayValue("one");
    fireEvent.change(editor, { target: { value: "one edited" } });

    fireEvent.click(screen.getByText("e2_key"));
    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(screen.getByDisplayValue("one edited")).toBeTruthy();

    confirmSpy.mockReturnValue(true);
    fireEvent.click(screen.getByText("e2_key"));
    expect(await screen.findByDisplayValue("two")).toBeTruthy();
  });

  it("switches entries without asking when nothing was edited", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockResolvedValue(detail("p", [entry("e1", "one"), entry("e2", "two")]));
    const confirmSpy = vi.spyOn(window, "confirm");
    renderView();
    await screen.findByDisplayValue("one");
    fireEvent.click(screen.getByText("e2_key"));
    expect(await screen.findByDisplayValue("two")).toBeTruthy();
    expect(confirmSpy).not.toHaveBeenCalled();
  });

  it("asks before switching patches with unsaved edits", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockImplementation(async (slug: string) =>
      slug === "p" ? detail("p", [entry("e1", "one")]) : detail("q", [entry("f1", "other")]),
    );
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    renderView([summary("p"), summary("q")]);
    fireEvent.change(await screen.findByDisplayValue("one"), { target: { value: "mine" } });
    fireEvent.click(screen.getByText("Q"));
    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(screen.getByDisplayValue("mine")).toBeTruthy();
  });

  it("keeps showing the saved text while the patch reloads after Save", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    let saved = false;
    let reloadRequested = false;
    let finishReload: (d: PatchDetail) => void = () => {};
    const reload = new Promise<PatchDetail>((r) => (finishReload = r));
    vi.mocked(api.getPatch).mockImplementation(async () => {
      if (!saved) return detail("p", [entry("e1", "old")]);
      reloadRequested = true;
      return reload;
    });
    vi.mocked(api.updatePatchEntry).mockImplementation(async () => {
      saved = true;
      return {} as never;
    });
    const { onRefresh } = renderView();
    fireEvent.change(await screen.findByDisplayValue("old"), { target: { value: "new" } });
    fireEvent.click(screen.getByText(/Save & Commit/));
    // Wait until the save handler has finished updating state and is waiting on the reload.
    await waitFor(() => expect(onRefresh).toHaveBeenCalled());
    await waitFor(() => expect(reloadRequested).toBe(true));
    // While the reload is in flight the editor must not flash back to "old".
    expect(screen.queryByDisplayValue("old")).toBeNull();
    expect(screen.getByDisplayValue("new")).toBeTruthy();
    await act(async () => finishReload(detail("p", [entry("e1", "new", "t2")])));
    expect(screen.getByDisplayValue("new")).toBeTruthy();
  });
});

describe("PatchBuilderView unreadable entries (R2)", () => {
  it("lists unreadable entry files and deletes one by its file stem", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockResolvedValue(detail("p", [entry("e1", "one")], ["Copy of e2.json"]));
    vi.mocked(api.deletePatchEntry).mockResolvedValue({} as never);
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderView();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("entries/Copy of e2.json");
    fireEvent.click(screen.getByRole("button", { name: "Delete entries/Copy of e2.json" }));
    await waitFor(() => expect(api.deletePatchEntry).toHaveBeenCalledWith("p", "Copy of e2"));
  });
});

describe("PatchBuilderView staleness badges and Re-save", () => {
  const cases: Array<{ name: string; staleness: EntryStalenessDto; label: string }> = [
    {
      name: "rule_changed (non-blocked)",
      staleness: { status: "rule_changed", detail: "Folder now uses LIOS.", live_rule: "LIOS" },
      label: "Rule changed",
    },
    {
      name: "rule_changed (blocked)",
      staleness: { status: "rule_changed", detail: "Folder now uses DUPL.", live_rule: "DUPL" },
      label: "Folder no longer accepts object patches",
    },
    {
      name: "source_changed",
      staleness: { status: "source_changed", detail: "Source hash differs.", current_hash: "abc" },
      label: "Source changed",
    },
    {
      name: "source_object_missing",
      staleness: { status: "source_object_missing", detail: "Object was removed." },
      label: "Source no longer defines this object",
    },
    {
      name: "source_not_in_playset",
      staleness: { status: "source_not_in_playset", detail: "Mod is disabled." },
      label: "Source mod not in playset",
    },
    {
      name: "source_not_installed",
      staleness: { status: "source_not_installed", detail: "Mod not found on disk." },
      label: "Source mod not installed",
    },
    {
      name: "unknown",
      staleness: { status: "unknown", detail: "Source not tracked." },
      label: "Source not tracked",
    },
  ];

  for (const tc of cases) {
    it(`renders ${tc.name} badge`, async () => {
      vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
      vi.mocked(api.getPatch).mockResolvedValue(
        detail("p", [entry("e1", "body", "t1", { tier: "object", rule: "FIOS", staleness: tc.staleness })]),
      );
      renderView();
      const matches = await screen.findAllByText(tc.label);
      expect(matches.length).toBeGreaterThanOrEqual(1);
      if (tc.staleness.status === "rule_changed" && tc.staleness.live_rule === "LIOS") {
        expect(screen.getByRole("button", { name: "Re-save with current rule" })).toBeTruthy();
      } else if (tc.staleness.status === "rule_changed" && tc.staleness.live_rule === "DUPL") {
        expect(screen.getByText("replace this entry with a full-file override")).toBeTruthy();
        expect(screen.queryByRole("button", { name: "Re-save with current rule" })).toBeNull();
      } else {
        expect(screen.queryByRole("button", { name: "Re-save with current rule" })).toBeNull();
      }
    });
  }

  it("renders no staleness badge when staleness is null", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockResolvedValue(
      detail("p", [entry("e1", "body", "t1", { staleness: null })]),
    );
    renderView();
    await screen.findByDisplayValue("body");
    for (const tc of cases) {
      expect(screen.queryByText(tc.label)).toBeNull();
    }
    expect(screen.queryByRole("button", { name: "Re-save with current rule" })).toBeNull();
  });

  it("re-saves dirty editor with current rule (no target_filename) and refreshes detail", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    const initial = entry("e1", "old text", "t1", {
      tier: "object",
      category: "common/event_chains",
      rule: "FIOS",
      target_filename: "!00_codex_p.txt",
      staleness: { status: "rule_changed", detail: "Folder now uses LIOS.", live_rule: "LIOS" },
    });
    const updated = entry("e1", "edited text", "t2", {
      tier: "object",
      category: "common/event_chains",
      rule: "LIOS",
      target_filename: "~zz_codex_p.txt",
      staleness: null,
    });
    let resaved = false;
    vi.mocked(api.getPatch).mockImplementation(async () => detail("p", [resaved ? updated : initial]));
    vi.mocked(api.updatePatchEntry).mockImplementation(async () => {
      resaved = true;
      return {} as never;
    });

    const { onRefresh, onToast } = renderView();
    const editor = await screen.findByDisplayValue("old text");
    const callsBeforeClick = vi.mocked(api.getPatch).mock.calls.length;
    fireEvent.change(editor, { target: { value: "edited text" } });
    fireEvent.click(screen.getByRole("button", { name: "Re-save with current rule" }));

    await waitFor(() =>
      expect(api.updatePatchEntry).toHaveBeenCalledWith("p", "e1", {
        rule: "LIOS",
        content: "edited text",
      }),
    );
    expect(vi.mocked(api.updatePatchEntry).mock.calls[0][2]).not.toHaveProperty("target_filename");

    await waitFor(() => expect(onRefresh).toHaveBeenCalled());
    await waitFor(() =>
      expect(vi.mocked(api.getPatch).mock.calls.length).toBeGreaterThan(callsBeforeClick),
    );
    await waitFor(() => expect(screen.queryByText("Rule changed")).toBeNull());
    expect(screen.queryByRole("button", { name: "Re-save with current rule" })).toBeNull();
    expect(screen.getByDisplayValue("~zz_codex_p.txt")).toBeTruthy();
    expect(onToast).toHaveBeenCalledWith("ok", expect.stringContaining("LIOS"));
  });

  it("transitions legacy entry from Rule changed to Source not tracked on re-save", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    const initial = entry("e1", "legacy text", "t1", {
      tier: "object",
      rule: "FIOS",
      staleness: { status: "rule_changed", detail: "Folder now uses LIOS.", live_rule: "LIOS" },
    });
    const updated = entry("e1", "legacy text", "t2", {
      tier: "object",
      rule: "LIOS",
      source_registry_id: "",
      source_hash: "",
      staleness: { status: "unknown", detail: "Source not tracked." },
    });
    let resaved = false;
    vi.mocked(api.getPatch).mockImplementation(async () => detail("p", [resaved ? updated : initial]));
    vi.mocked(api.updatePatchEntry).mockImplementation(async () => {
      resaved = true;
      return {} as never;
    });

    renderView();
    fireEvent.click(await screen.findByRole("button", { name: "Re-save with current rule" }));

    await waitFor(() => expect(screen.queryByText("Rule changed")).toBeNull());
    expect(screen.queryByRole("button", { name: "Re-save with current rule" })).toBeNull();
    expect(screen.getAllByText("Source not tracked").length).toBeGreaterThanOrEqual(1);
  });

  it("leaves badge and editor untouched on ApiError(409) during re-save", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockResolvedValue(
      detail("p", [
        entry("e1", "orig text", "t1", {
          tier: "object",
          rule: "FIOS",
          staleness: { status: "rule_changed", detail: "Folder now uses LIOS.", live_rule: "LIOS" },
        }),
      ]),
    );
    vi.mocked(api.updatePatchEntry).mockRejectedValue(new ApiError(409, "Cannot choose filename"));

    const { onToast } = renderView();
    const editor = await screen.findByDisplayValue("orig text");
    fireEvent.change(editor, { target: { value: "unsaved text" } });
    fireEvent.click(screen.getByRole("button", { name: "Re-save with current rule" }));

    await waitFor(() => expect(onToast).toHaveBeenCalledWith("err", "Cannot choose filename"));
    expect(screen.getAllByText("Rule changed").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByDisplayValue("unsaved text")).toBeTruthy();
  });

  it("omits rule when Add Custom Entry stays on Auto (folder rule)", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockResolvedValue(detail("p", []));
    vi.mocked(api.createPatchEntry).mockResolvedValue({
      entry: entry("e2", "x = { }\n", "t2", {
        tier: "object",
        category: "common/component_templates",
        key: "X",
        rule: "FIOS",
        target_filename: "!00_codex_p.txt",
      }),
      patch: detail("p", []),
    } as never);

    renderView();
    fireEvent.click(await screen.findByRole("button", { name: "Add Custom Entry" }));
    fireEvent.change(screen.getByPlaceholderText("Category (e.g. common/buildings)"), {
      target: { value: "common/component_templates" },
    });
    fireEvent.change(screen.getByPlaceholderText("Object key or relpath"), {
      target: { value: "X" },
    });
    const ruleSelect = screen.getByLabelText("Load rule") as HTMLSelectElement;
    expect(ruleSelect.value).toBe("");
    fireEvent.click(screen.getByRole("button", { name: "Add & Commit" }));

    await waitFor(() => expect(api.createPatchEntry).toHaveBeenCalled());
    const payload = vi.mocked(api.createPatchEntry).mock.calls[0][1];
    expect(payload).not.toHaveProperty("rule");
    expect(payload.category).toBe("common/component_templates");
    expect(payload.key).toBe("X");
  });

  it("sends explicit rule when overriding Auto (folder rule) in Add Custom Entry", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockResolvedValue(detail("p", []));
    vi.mocked(api.createPatchEntry).mockResolvedValue({
      entry: entry("e3", "x = { }\n", "t3", {
        tier: "object",
        category: "common/buildings",
        key: "Y",
        rule: "FIOS",
        target_filename: "!00_codex_p.txt",
      }),
      patch: detail("p", []),
    } as never);

    renderView();
    fireEvent.click(await screen.findByRole("button", { name: "Add Custom Entry" }));
    fireEvent.change(screen.getByPlaceholderText("Category (e.g. common/buildings)"), {
      target: { value: "common/buildings" },
    });
    fireEvent.change(screen.getByPlaceholderText("Object key or relpath"), {
      target: { value: "Y" },
    });
    fireEvent.change(screen.getByLabelText("Load rule"), { target: { value: "FIOS" } });
    fireEvent.click(screen.getByRole("button", { name: "Add & Commit" }));

    await waitFor(() => expect(api.createPatchEntry).toHaveBeenCalled());
    expect(vi.mocked(api.createPatchEntry).mock.calls[0][1]).toMatchObject({
      category: "common/buildings",
      key: "Y",
      rule: "FIOS",
    });
  });
});
