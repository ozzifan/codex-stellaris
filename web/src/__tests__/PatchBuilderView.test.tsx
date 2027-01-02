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
      createPatchEntryFromMod: vi.fn(),
      updatePatchEntry: vi.fn(),
      deletePatchEntry: vi.fn(),
      createPatch: vi.fn(),
      getPatchCommitDiff: vi.fn(),
      revertPatchCommit: vi.fn(),
      deployPatch: vi.fn(),
      undeployPatch: vi.fn(),
      getModFiles: vi.fn(),
      getPinSourcesPreview: vi.fn(),
      pinPatchSources: vi.fn(),
      getNativeUpstreamDiff: vi.fn(),
      listExternalPatches: vi.fn().mockResolvedValue({ tracked: [], eligible_mods: [] }),
      createExternalPatch: vi.fn(),
      pinExternalPatch: vi.fn(),
      getExternalUpstreamDiff: vi.fn(),
      deleteExternalPatch: vi.fn(),
      resetExternalPatches: vi.fn(),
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

function renderView(
  patches = [summary("p")],
  enabledModIds: ReadonlySet<string> = new Set<string>(),
  activePlaysetSlug: string | null = "default",
) {
  const onRefresh = vi.fn().mockResolvedValue(undefined);
  const onToast = vi.fn();
  const renderResult = render(
    <PatchBuilderView
      patches={patches}
      enabledModIds={enabledModIds}
      activePlaysetSlug={activePlaysetSlug}
      paradoxStatus={null}
      onRefresh={onRefresh}
      onToast={onToast}
    />,
  );
  return { ...renderResult, onRefresh, onToast };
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

  it("asks the browser to confirm leaving only while edits are unsaved (SC-506)", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockResolvedValue(detail("p", [entry("e1", "one")]));
    renderView();
    const editor = await screen.findByDisplayValue("one");
    const leave = () => {
      const e = new Event("beforeunload", { cancelable: true });
      window.dispatchEvent(e);
      return e.defaultPrevented;
    };
    expect(leave()).toBe(false);
    fireEvent.change(editor, { target: { value: "one edited" } });
    expect(leave()).toBe(true);
  });

  it("does not refetch the patch when another entry is selected (SC-510)", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockResolvedValue(detail("p", [entry("e1", "one"), entry("e2", "two")]));
    renderView();
    await screen.findByDisplayValue("one");
    const calls = vi.mocked(api.getPatch).mock.calls.length;
    fireEvent.click(screen.getByText("e2_key"));
    expect(await screen.findByDisplayValue("two")).toBeTruthy();
    expect(vi.mocked(api.getPatch).mock.calls.length).toBe(calls);
  });

  it("offers patch cards and commit rows as buttons (SC-507)", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({
      commits: [
        { sha: "aaaa", short_sha: "aaaa", message: "First commit", author_date: "2026-12-19T10:00:00Z", patch_slugs: ["p"] },
      ],
    } as never);
    vi.mocked(api.getPatchCommitDiff).mockResolvedValue({ diff: "" } as never);
    vi.mocked(api.getPatch).mockResolvedValue(detail("p", [entry("e1", "one")]));
    renderView();
    await screen.findByDisplayValue("one");
    expect(screen.getByRole("button", { name: summary("p").name })).toHaveAttribute("aria-current", "true");
    fireEvent.click(screen.getByRole("button", { name: /history/i }));
    fireEvent.click(await screen.findByRole("button", { name: "First commit" }));
    await waitFor(() => expect(api.getPatchCommitDiff).toHaveBeenCalled());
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

  it("handleResaveWithCurrentRule omits target_filename when unedited or cleared, and forwards trimmed value when edited", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    const makeRuleChangedEntry = () =>
      entry("e1", "body", "t1", {
        tier: "object",
        category: "common/event_chains",
        rule: "FIOS",
        target_filename: "!00_codex_p.txt",
        staleness: { status: "rule_changed", detail: "Folder now uses LIOS.", live_rule: "LIOS" },
      });

    vi.mocked(api.getPatch).mockImplementation(async () => detail("p", [makeRuleChangedEntry()]));
    vi.mocked(api.updatePatchEntry).mockResolvedValue({} as never);

    renderView();
    const filenameInput = await screen.findByDisplayValue("!00_codex_p.txt");

    // 1. Unedited target_filename is omitted
    fireEvent.click(screen.getByRole("button", { name: "Re-save with current rule" }));
    await waitFor(() => expect(api.updatePatchEntry).toHaveBeenCalledTimes(1));
    expect(vi.mocked(api.updatePatchEntry).mock.calls[0][2]).not.toHaveProperty("target_filename");

    // 2. Cleared to "" (or whitespace) is omitted
    fireEvent.change(filenameInput, { target: { value: "   " } });
    fireEvent.click(screen.getByRole("button", { name: "Re-save with current rule" }));
    await waitFor(() => expect(api.updatePatchEntry).toHaveBeenCalledTimes(2));
    expect(vi.mocked(api.updatePatchEntry).mock.calls[1][2]).not.toHaveProperty("target_filename");

    // 3. Explicitly edited to non-empty value forwards trimmed target_filename
    fireEvent.change(filenameInput, { target: { value: "  !05_custom.txt  " } });
    fireEvent.click(screen.getByRole("button", { name: "Re-save with current rule" }));
    await waitFor(() => expect(api.updatePatchEntry).toHaveBeenCalledTimes(3));
    expect(vi.mocked(api.updatePatchEntry).mock.calls[2][2]).toEqual({
      rule: "LIOS",
      content: "body",
      target_filename: "!05_custom.txt",
    });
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

function makePatch(overrides: Partial<PatchSummary> & { slug: string; name: string }): PatchSummary {
  return {
    description: "",
    supported_version: "4.6.*",
    tags: [],
    entry_count: 1,
    latest_sha: "abc",
    last_deployed_sha: null,
    deployed: false,
    needs_deploy: false,
    registry_id: `mod/codex_patch_${overrides.slug}.mod`,
    ...overrides,
  };
}

function getRenderedCardSlugs(container: HTMLElement): string[] {
  const aside = container.querySelector("aside");
  if (!aside) return [];
  return Array.from(aside.querySelectorAll("div.font-mono"))
    .map((el) => el.textContent?.split(" • ")[0].trim() ?? "")
    .filter(Boolean);
}

describe("PatchBuilderView grouping, sorting, and pinned card order", () => {
  it("groups patches in priority order, sorts alphabetically within each group, and hides empty groups", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockImplementation(async (slug) => detail(slug, []));

    const patches = [
      makePatch({ slug: "dep-z", name: "Zeta Deployed", deployed: true, needs_deploy: false }),
      makePatch({ slug: "nip-b", name: "Beta Missing", deployed: true, needs_deploy: false }),
      makePatch({ slug: "unp-b", name: "Bravo Dirty", deployed: true, needs_deploy: true }),
      makePatch({ slug: "nd-b", name: "Beta New", deployed: false, needs_deploy: false }),
      makePatch({ slug: "dep-a", name: "alpha Deployed", deployed: true, needs_deploy: false }),
      makePatch({ slug: "nd-a", name: "Alpha New", deployed: false, needs_deploy: true }),
      makePatch({ slug: "unp-a", name: "Alpha Dirty", deployed: true, needs_deploy: true }),
      makePatch({ slug: "nip-a", name: "Alpha Missing", deployed: true, needs_deploy: false }),
    ];
    const enabledModIds = new Set([
      "mod/codex_patch_dep-z.mod",
      "mod/codex_patch_dep-a.mod",
    ]);

    const { container, rerender } = renderView(patches, enabledModIds, "main");

    const headings = screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
    expect(headings).toEqual([
      "Not Deployed (2)",
      "Unpublished Changes (2)",
      "Deployed, not in playset (2)",
      "Deployed (2)",
    ]);
    expect(getRenderedCardSlugs(container)).toEqual([
      "nd-a",
      "nd-b",
      "unp-a",
      "unp-b",
      "nip-a",
      "nip-b",
      "dep-a",
      "dep-z",
    ]);

    // Empty groups are omitted when only one group has items
    rerender(
      <PatchBuilderView
        patches={[makePatch({ slug: "only-dep", name: "Only Deployed", deployed: true })]}
        enabledModIds={new Set(["mod/codex_patch_only-dep.mod"])}
        activePlaysetSlug="other"
        paradoxStatus={null}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
        onToast={vi.fn()}
      />,
    );
    expect(screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Deployed (1)",
    ]);
  });

  it("auto-selects the first patch in the sorted display list rather than raw patches[0]", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockImplementation(async (slug) => detail(slug, []));

    const patches = [
      makePatch({ slug: "deployed-first", name: "AAA Deployed", deployed: true }),
      makePatch({ slug: "undeployed-top", name: "ZZZ Undeployed", deployed: false }),
    ];
    renderView(patches, new Set(["mod/codex_patch_deployed-first.mod"]), "main");

    await waitFor(() => {
      expect(api.getPatch).toHaveBeenCalledWith("undeployed-top");
    });
  });

  it("keeps card order and heading counts frozen after Deploy while mounted, and re-sorts on remount", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockImplementation(async (slug) => detail(slug, []));

    const p1 = makePatch({ slug: "p1", name: "Alpha", deployed: false, needs_deploy: false });
    const p2 = makePatch({ slug: "p2", name: "Beta", deployed: false, needs_deploy: false });
    const p3 = makePatch({ slug: "p3", name: "Gamma", deployed: true, needs_deploy: false });
    const initialEnabled = new Set(["mod/codex_patch_p3.mod"]);

    const { container, rerender, unmount } = renderView([p1, p2, p3], initialEnabled, "main");
    expect(screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Not Deployed (2)",
      "Deployed (1)",
    ]);
    expect(getRenderedCardSlugs(container)).toEqual(["p1", "p2", "p3"]);

    // Flip p1 to deployed + enabled in playset with same activePlaysetSlug
    const updatedPatches = [
      { ...p1, deployed: true, needs_deploy: false },
      p2,
      p3,
    ];
    const updatedEnabled = new Set(["mod/codex_patch_p3.mod", "mod/codex_patch_p1.mod"]);
    rerender(
      <PatchBuilderView
        patches={updatedPatches}
        enabledModIds={updatedEnabled}
        activePlaysetSlug="main"
        paradoxStatus={null}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
        onToast={vi.fn()}
      />,
    );

    // Order and heading counts remain frozen while mounted
    expect(screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Not Deployed (2)",
      "Deployed (1)",
    ]);
    expect(getRenderedCardSlugs(container)).toEqual(["p1", "p2", "p3"]);

    // Remount re-sorts into the new group
    unmount();
    const remounted = renderView(updatedPatches, updatedEnabled, "main");
    expect(screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Not Deployed (1)",
      "Deployed (2)",
    ]);
    expect(getRenderedCardSlugs(remounted.container)).toEqual(["p2", "p1", "p3"]);
  });

  it("keeps cards frozen after Save & Commit (needs_deploy) and Undeploy (removed from playset) until remount", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockImplementation(async (slug) => detail(slug, []));

    const p1 = makePatch({ slug: "p1", name: "Alpha", deployed: true, needs_deploy: false });
    const p2 = makePatch({ slug: "p2", name: "Beta", deployed: true, needs_deploy: false });
    const initialEnabled = new Set(["mod/codex_patch_p1.mod", "mod/codex_patch_p2.mod"]);

    const { container, rerender, unmount } = renderView([p1, p2], initialEnabled, "main");
    expect(screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Deployed (2)",
    ]);

    // p1 gets unpublished changes; p2 is undeployed and removed from enabledModIds
    const updatedPatches = [
      { ...p1, needs_deploy: true },
      { ...p2, deployed: false, needs_deploy: false },
    ];
    const updatedEnabled = new Set(["mod/codex_patch_p1.mod"]);
    rerender(
      <PatchBuilderView
        patches={updatedPatches}
        enabledModIds={updatedEnabled}
        activePlaysetSlug="main"
        paradoxStatus={null}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
        onToast={vi.fn()}
      />,
    );

    expect(screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Deployed (2)",
    ]);
    expect(getRenderedCardSlugs(container)).toEqual(["p1", "p2"]);
    expect(screen.getByText("Unpublished Changes")).toBeTruthy();
    expect(screen.getByText("Not Deployed")).toBeTruthy();

    unmount();
    const remounted = renderView(updatedPatches, updatedEnabled, "main");
    expect(screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Not Deployed (1)",
      "Unpublished Changes (1)",
    ]);
    expect(getRenderedCardSlugs(remounted.container)).toEqual(["p2", "p1"]);
  });

  it("inserts multiple brand-new patches alphabetically at the top of their live group without scrambling existing cards", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockImplementation(async (slug) => detail(slug, []));

    const existing = makePatch({ slug: "existing", name: "Existing", deployed: false });
    const { container, rerender } = renderView([existing], new Set(), "main");
    expect(getRenderedCardSlugs(container)).toEqual(["existing"]);

    const newZ = makePatch({ slug: "new-z", name: "Zebra New", deployed: false });
    const newA = makePatch({ slug: "new-a", name: "Apple New", deployed: false });
    rerender(
      <PatchBuilderView
        patches={[existing, newZ, newA]}
        enabledModIds={new Set()}
        activePlaysetSlug="main"
        paradoxStatus={null}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
        onToast={vi.fn()}
      />,
    );

    expect(screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Not Deployed (3)",
    ]);
    expect(getRenderedCardSlugs(container)).toEqual(["new-a", "new-z", "existing"]);
  });

  it("prunes a deleted selected card, updates heading counts, and falls back selection to orderedPatches[0]", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockImplementation(async (slug) => detail(slug, []));

    const p1 = makePatch({ slug: "nd-only", name: "Undeployed One", deployed: false });
    const p2 = makePatch({ slug: "dep-1", name: "Alpha Deployed", deployed: true });
    const p3 = makePatch({ slug: "dep-2", name: "Beta Deployed", deployed: true });
    const enabled = new Set(["mod/codex_patch_dep-1.mod", "mod/codex_patch_dep-2.mod"]);

    const { container, rerender } = renderView([p3, p2, p1], enabled, "main");
    await waitFor(() => {
      expect(api.getPatch).toHaveBeenCalledWith("nd-only");
    });
    vi.mocked(api.getPatch).mockClear();

    rerender(
      <PatchBuilderView
        patches={[p3, p2]}
        enabledModIds={enabled}
        activePlaysetSlug="main"
        paradoxStatus={null}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
        onToast={vi.fn()}
      />,
    );

    expect(screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Deployed (2)",
    ]);
    expect(getRenderedCardSlugs(container)).toEqual(["dep-1", "dep-2"]);
    await waitFor(() => {
      expect(api.getPatch).toHaveBeenCalledWith("dep-1");
    });
  });

  it("rebuilds the pin when activePlaysetSlug settles from null to loaded or switches to another playset", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockImplementation(async (slug) => detail(slug, []));

    const pA = makePatch({ slug: "p-a", name: "Alpha", deployed: true, needs_deploy: false });
    const pB = makePatch({ slug: "p-b", name: "Beta", deployed: true, needs_deploy: false });

    // Initial race: patches arrive before activePlaysetSlug settles
    const { container, rerender } = renderView([pA, pB], new Set(), null);
    expect(screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Deployed, not in playset (2)",
    ]);

    // Playset "main" finishes loading with pA enabled
    rerender(
      <PatchBuilderView
        patches={[pA, pB]}
        enabledModIds={new Set(["mod/codex_patch_p-a.mod"])}
        activePlaysetSlug="main"
        paradoxStatus={null}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
        onToast={vi.fn()}
      />,
    );
    expect(screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Deployed, not in playset (1)",
      "Deployed (1)",
    ]);
    expect(getRenderedCardSlugs(container)).toEqual(["p-b", "p-a"]);

    // Switch to playset "alt" where only pB is enabled
    rerender(
      <PatchBuilderView
        patches={[pA, pB]}
        enabledModIds={new Set(["mod/codex_patch_p-b.mod"])}
        activePlaysetSlug="alt"
        paradoxStatus={null}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
        onToast={vi.fn()}
      />,
    );
    expect(screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Deployed, not in playset (1)",
      "Deployed (1)",
    ]);
    expect(getRenderedCardSlugs(container)).toEqual(["p-a", "p-b"]);
  });
});

function commit(sha: string) {
  return {
    sha,
    short_sha: sha.slice(0, 7),
    message: `commit ${sha}`,
    author_name: "Codex",
    author_date: "2026-12-26T00:00:00Z",
  };
}

async function openHistory() {
  vi.mocked(api.getPatchesHistory).mockReset();
  vi.mocked(api.getPatchesHistory).mockResolvedValue({
    commits: [commit("aaaaaaa1"), commit("bbbbbbb2")],
  } as never);
  vi.mocked(api.getPatchCommitDiff).mockReset();
  vi.mocked(api.getPatchCommitDiff).mockImplementation(
    async (sha: string) => ({ sha, diff: `diff of ${sha}` }) as never,
  );
  vi.mocked(api.revertPatchCommit).mockReset();
  vi.mocked(api.revertPatchCommit).mockResolvedValue({} as never);
  vi.mocked(api.getPatch).mockResolvedValue(detail("p", [entry("e1", "one")]));
  renderView();
  await screen.findByDisplayValue("one");
  fireEvent.click(screen.getByRole("button", { name: /History/i }));
  await screen.findByText("commit aaaaaaa1");
}

describe("PatchBuilderView creating while an entry has unsaved edits (SC-502)", () => {
  async function renderDirty() {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockResolvedValue(detail("p", [entry("e1", "one")]));
    vi.mocked(api.createPatch).mockReset();
    vi.mocked(api.createPatchEntry).mockReset();
    renderView();
    fireEvent.change(await screen.findByDisplayValue("one"), { target: { value: "one edited" } });
    return vi.spyOn(window, "confirm").mockReturnValue(false);
  }

  it("asks before Add Custom Entry replaces the edited entry", async () => {
    const confirmSpy = await renderDirty();
    fireEvent.click(screen.getByRole("button", { name: "Add Custom Entry" }));
    fireEvent.change(screen.getByPlaceholderText("Category (e.g. common/buildings)"), {
      target: { value: "common/buildings" },
    });
    fireEvent.change(screen.getByPlaceholderText("Object key or relpath"), { target: { value: "X" } });
    fireEvent.click(screen.getByRole("button", { name: "Add & Commit" }));
    await waitFor(() => expect(confirmSpy).toHaveBeenCalledTimes(1));
    expect(api.createPatchEntry).not.toHaveBeenCalled();
    expect(screen.getByDisplayValue("one edited")).toBeTruthy();
  });

  it("asks before New Patch switches away from the edited entry", async () => {
    const confirmSpy = await renderDirty();
    fireEvent.click(screen.getByRole("button", { name: "New Patch" }));
    const name = screen.getByPlaceholderText(/name/i);
    fireEvent.change(name, { target: { value: "Q" } });
    fireEvent.submit(name.closest("form")!);
    await waitFor(() => expect(confirmSpy).toHaveBeenCalledTimes(1));
    expect(api.createPatch).not.toHaveBeenCalled();
    expect(screen.getByDisplayValue("one edited")).toBeTruthy();
  });
});

describe("PatchBuilderView Git history", () => {
  it("fetches only the diff when a commit is selected (SC-503)", async () => {
    await openHistory();
    await screen.findByText(/diff of aaaaaaa1/);
    const calls = vi.mocked(api.getPatchesHistory).mock.calls.length;
    fireEvent.click(screen.getByText("commit bbbbbbb2"));
    expect(screen.getByText("commit aaaaaaa1")).toBeTruthy();
    await screen.findByText(/diff of bbbbbbb2/);
    expect(api.getPatchesHistory).toHaveBeenCalledTimes(calls);
  });

  it("asks before reverting a commit (COORD-SC-1)", async () => {
    await openHistory();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    fireEvent.click(screen.getAllByRole("button", { name: "Revert Commit" })[0]);
    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(api.revertPatchCommit).not.toHaveBeenCalled();

    confirmSpy.mockReturnValue(true);
    fireEvent.click(screen.getAllByRole("button", { name: "Revert Commit" })[0]);
    await waitFor(() =>
      expect(api.revertPatchCommit).toHaveBeenCalledWith("aaaaaaa1", { mode: "revert", slug: "p" }),
    );
  });

  it("names the patches a revert changes when all patches are shown", async () => {
    await openHistory();
    fireEvent.click(screen.getByRole("button", { name: "All Patches" }));
    await waitFor(() => expect(api.getPatchesHistory).toHaveBeenCalledTimes(2));
    vi.mocked(api.getPatchesHistory).mockClear();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    fireEvent.click(screen.getAllByRole("button", { name: "Revert Commit" })[0]);
    await waitFor(() =>
      expect(api.revertPatchCommit).toHaveBeenCalledWith("aaaaaaa1", { mode: "revert", slug: null }),
    );
    expect(confirmSpy.mock.calls[0][0]).toContain("every patch");
  });

  it("ignores stale history responses when scope changes mid-flight", async () => {
    await openHistory();
    let resolveSlow!: (v: unknown) => void;
    let resolveFast!: (v: unknown) => void;
    vi.mocked(api.getPatchesHistory)
      .mockImplementationOnce(() => new Promise((r) => { resolveSlow = r; }) as never)
      .mockImplementationOnce(() => new Promise((r) => { resolveFast = r; }) as never);

    fireEvent.click(screen.getByRole("button", { name: "All Patches" }));
    fireEvent.click(screen.getByRole("button", { name: "Patch: p" }));

    resolveFast({
      commits: [
        { sha: "cccccccc", short_sha: "cccccccc", timestamp: "2026-12-26T00:00:00Z", message: "fresh commit", files_changed: 1 },
      ],
    });
    expect(await screen.findByText("fresh commit")).toBeTruthy();

    resolveSlow({
      commits: [
        { sha: "dddddddd", short_sha: "dddddddd", timestamp: "2026-12-26T00:00:00Z", message: "stale commit", files_changed: 1 },
      ],
    });
    await waitFor(() => expect(screen.queryByText("stale commit")).toBeNull());
    expect(screen.getByText("fresh commit")).toBeTruthy();
  });
});

describe("PatchBuilderView FIOS_TRUNCATE guards", () => {
  it("shows blocked staleness badge and hides Re-save for live_rule=FIOS_TRUNCATE", async () => {
    const stale: EntryStalenessDto = {
      status: "rule_changed",
      detail: "Folder rule changed from FIOS to FIOS_TRUNCATE",
      live_rule: "FIOS_TRUNCATE",
    };
    const legacy = entry("legacy", "sys_old = { }\n", "t1", {
      tier: "object",
      category: "common/solar_system_initializers",
      key: "sys_old",
      rule: "FIOS",
      target_filename: "!00_codex_legacy.txt",
      staleness: stale,
    });
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockResolvedValue(detail("p", [legacy]));

    renderView();
    const matches = await screen.findAllByText("Folder no longer accepts object patches");
    expect(matches.length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByRole("button", { name: /Re-save with current rule/i })).toBeNull();
  });

  it("shows inline truncation guidance for custom object and file entries", async () => {
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockResolvedValue(detail("p", []));
    renderView();

    fireEvent.click(await screen.findByRole("button", { name: "Add Custom Entry" }));
    const categoryInput = screen.getByLabelText("Category");
    const targetInput = screen.getByLabelText("Target filename");
    fireEvent.change(categoryInput, { target: { value: "common" } });
    fireEvent.change(targetInput, { target: { value: "solar_system_initializers/!00_new.txt" } });
    expect(screen.getByText(/stops reading a file at the first system/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Entry type"), { target: { value: "file" } });
    fireEvent.change(categoryInput, { target: { value: "common/solar_system_initializers" } });
    expect(screen.getByText(/Use a full relative path in/i)).toBeInTheDocument();
  });

  it("shows toast notice when deploy or undeploy leaves finalized playsets keeping a frozen version", async () => {
    const onToast = vi.fn();
    vi.mocked(api.getPatchesHistory).mockResolvedValue({ commits: [] } as never);
    vi.mocked(api.getPatch).mockResolvedValue(detail("p", []));
    vi.mocked(api.deployPatch).mockResolvedValue({
      deployed: true,
      slug: "p",
      registry_id: "mod/codex_patch_p.mod",
      target_dir: "/mods/p",
      mod_file: "/mods/codex_patch_p.mod",
      last_deployed_sha: "abc123",
      last_deployed_at: "2027-01-01T00:00:00Z",
      finalized_playsets_keeping_frozen: ["locked-run"],
    });
    vi.mocked(api.undeployPatch).mockResolvedValue({
      undeployed: true,
      slug: "p",
      registry_id: "mod/codex_patch_p.mod",
      finalized_playsets_keeping_frozen: ["locked-run"],
    });

    render(
      <PatchBuilderView
        patches={[{ ...summary("p"), deployed: true, needs_deploy: true }]}
        enabledModIds={new Set()}
        activePlaysetSlug="p"
        playsets={[
          {
            slug: "locked-run",
            name: "Locked Campaign",
            source: "manual",
            updated_at: "2027-01-01T00:00:00Z",
            mod_count: 1,
            enabled_count: 1,
          },
        ]}
        paradoxStatus={{ stellaris_running: false, launcher_running: false, blocked_apply: false }}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
        onToast={onToast}
      />,
    );

    const deployBtn = await screen.findByRole("button", { name: /^Redeploy$/i });
    fireEvent.click(deployBtn);
    await waitFor(() =>
      expect(onToast).toHaveBeenCalledWith(
        "warn",
        expect.stringContaining("Finalized playset keeping frozen version: Locked Campaign"),
      ),
    );

    const undeployBtn = await screen.findByRole("button", { name: /Undeploy/i });
    fireEvent.click(undeployBtn);
    await waitFor(() =>
      expect(onToast).toHaveBeenCalledWith(
        "warn",
        expect.stringContaining("Undeployed \"p\"."),
      ),
    );
  });
});
