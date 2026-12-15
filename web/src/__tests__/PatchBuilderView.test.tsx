import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { PatchBuilderView } from "../views/PatchBuilderView";
import type { PatchDetail, PatchEntryDto, PatchSummary } from "../api/types";

vi.mock("../api/client", () => {
  class ApiError extends Error {
    detail = "";
  }
  return {
    ApiError,
    api: {
      getPatch: vi.fn(),
      getPatchesHistory: vi.fn(),
      updatePatchEntry: vi.fn(),
      deletePatchEntry: vi.fn(),
    },
  };
});

function entry(id: string, content: string, updatedAt = "t1"): PatchEntryDto {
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
