import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../api/client";
import type {
  ModSummary,
  PatchDetail,
  PatchSummary,
  PinSourcesPreviewResponse,
  UpstreamDiffResultDto,
} from "../api/types";
import { PinSourcesModal } from "../components/patches/PinSourcesModal";
import {
  UpstreamDiffModal,
  formatPinOriginLabel,
} from "../components/patches/UpstreamDiffModal";
import { externalFileEntryId } from "../utils/sha256";
import { PatchBuilderView } from "../views/PatchBuilderView";

vi.mock("../api/client", () => {
  class MockApiError extends Error {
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
    ApiError: MockApiError,
    api: {
      getPatch: vi.fn(),
      getPatchesHistory: vi.fn(),
      getPinSourcesPreview: vi.fn(),
      pinPatchSources: vi.fn(),
      getNativeUpstreamDiff: vi.fn(),
      listExternalPatches: vi.fn(),
      createExternalPatch: vi.fn(),
      pinExternalPatch: vi.fn(),
      getExternalUpstreamDiff: vi.fn(),
      deleteExternalPatch: vi.fn(),
      resetExternalPatches: vi.fn(),
      getModFiles: vi.fn(),
    },
  };
});

function makePatchDetail(entries: PatchDetail["entries"]): PatchDetail {
  return {
    meta: {
      slug: "compat-a",
      name: "Compat A",
      description: "",
      supported_version: "4.6.*",
      tags: [],
      created_at: "2027-01-01T00:00:00Z",
      updated_at: "2027-01-01T00:00:00Z",
    },
    entries,
    files: [],
    latest_sha: "abc1234",
    last_deployed_sha: "abc1234",
    deployed: true,
    needs_deploy: false,
    registry_id: "mod/codex_patch_compat-a.mod",
  };
}

function makeDiffResult(overrides: Partial<UpstreamDiffResultDto> = {}): UpstreamDiffResultDto {
  return {
    available: true,
    reason: null,
    message: "",
    is_binary: false,
    changed: true,
    source_registry_id: "mod/ugc_111.mod",
    source_relpath: "common/buildings/00_a.txt",
    source_frozen_ref: "",
    current_is_frozen: false,
    key: "bldg_a",
    tier: "object",
    source_pinned_at: "2027-01-02T00:00:00Z",
    source_pin_origin: "manual_live",
    old_hash: "aaaa111122223333",
    new_hash: "bbbb444455556666",
    unified_diff: "--- old\n+++ new\n@@ -1 +1 @@\n-old_line\n+new_line",
    diff_truncated: false,
    ...overrides,
  };
}

const SAMPLE_MOD: ModSummary = {
  registry_id: "mod/ugc_111.mod",
  name: "Source Mod One",
  supported_version: "4.6.*",
  version_status: "compatible",
  remote_file_id: "111",
  tags: [],
  picture: null,
  version: "1.0",
  path: "/mods/111",
  archive: null,
  is_archive: false,
  replace_path: [],
  dependencies: [],
  parse_warnings: [],
  steam: null,
  is_outdated: false,
  win_count: 1,
  loss_count: 0,
};

afterEach(() => {
  vi.clearAllMocks();
});

describe("formatPinOriginLabel", () => {
  it("formats canonical origin labels including frozen copies", () => {
    expect(
      formatPinOriginLabel({ source_pin_origin: "creation", source_pinned_at: "2027-01-02T12:00:00Z" }),
    ).toBe("created on 2027-01-02");
    expect(
      formatPinOriginLabel({
        source_pin_origin: "creation",
        source_pinned_at: "2027-01-02T12:00:00Z",
        source_frozen_ref: "ugc_1/abc",
      }),
    ).toBe("created from frozen copy on 2027-01-02");
    expect(
      formatPinOriginLabel({ source_pin_origin: "manual_live", source_pinned_at: "2027-01-02T12:00:00Z" }),
    ).toBe("pinned on 2027-01-02");
    expect(
      formatPinOriginLabel({
        source_pin_origin: "manual_live",
        source_pinned_at: "2027-01-02T12:00:00Z",
        source_frozen_ref: "ugc_1/abc",
      }),
    ).toBe("pinned from frozen copy on 2027-01-02");
    expect(
      formatPinOriginLabel({ source_pin_origin: "caller", source_pinned_at: "2027-01-02T12:00:00Z" }),
    ).toBe("baseline from 2027-01-02");
    expect(formatPinOriginLabel({ source_pin_origin: "new_in_patch" })).toBe("new in this patch");
  });
});

describe("PinSourcesModal", () => {
  it("computes dependency count N including already-pinned entries, excludes non-pinnable, leaves ambiguous/none unselected, and omits source_registry_id for mark_new_in_patch", async () => {
    const preview: PinSourcesPreviewResponse = {
      slug: "compat-a",
      untracked_count: 5,
      new_in_patch_count: 1,
      untracked: [
        {
          entry_id: "e_exact",
          key: "obj_exact",
          tier: "object",
          source_mod: "Mod 1",
          source_relpath: "common/a.txt",
          best_confidence: "exact_match",
          candidates: [
            {
              registry_id: "mod/ugc_111.mod",
              mod_name: "Mod One",
              confidence: "exact_match",
              current_hash: "h1",
              is_binary: false,
              is_frozen: false,
              frozen_ref: "",
            },
          ],
        },
        {
          entry_id: "e_ambig",
          key: "obj_ambig",
          tier: "object",
          source_mod: "",
          source_relpath: "common/b.txt",
          best_confidence: "ambiguous",
          candidates: [
            {
              registry_id: "mod/ugc_222.mod",
              mod_name: "Mod Two",
              confidence: "ambiguous",
              current_hash: "h2",
              is_binary: false,
              is_frozen: false,
              frozen_ref: "",
            },
          ],
        },
        {
          entry_id: "e_none",
          key: "obj_none",
          tier: "object",
          source_mod: "",
          source_relpath: "common/c.txt",
          best_confidence: "none",
          candidates: [],
        },
        {
          entry_id: "e_inactive",
          key: "obj_inactive",
          tier: "object",
          source_mod: "Missing [999]",
          source_relpath: "common/d.txt",
          best_confidence: "source_not_active",
          candidates: [],
        },
        {
          entry_id: "e_missing",
          key: "obj_missing",
          tier: "object",
          source_mod: "Mod 1",
          source_relpath: "common/e.txt",
          best_confidence: "source_object_missing",
          candidates: [],
        },
      ],
      new_in_patch: [
        {
          entry_id: "e_new",
          key: "obj_new",
          tier: "object",
          source_mod: "",
          source_relpath: "common/f.txt",
          best_confidence: "none",
          candidates: [],
        },
      ],
      grouped_by_source: {},
      available_sources: [
        { registry_id: "mod/ugc_111.mod", mod_name: "Mod One", is_frozen: false, frozen_ref: "" },
        { registry_id: "mod/ugc_222.mod", mod_name: "Mod Two", is_frozen: false, frozen_ref: "" },
      ],
    };

    vi.mocked(api.getPinSourcesPreview).mockResolvedValueOnce(preview);
    vi.mocked(api.pinPatchSources).mockResolvedValueOnce({
      pinned_count: 2,
      patch: makePatchDetail([]),
    });

    const onRefresh = vi.fn().mockResolvedValue(undefined);
    const onClose = vi.fn();

    render(
      <PinSourcesModal
        open={true}
        slug="compat-a"
        patchDetail={makePatchDetail([
          {
            entry_id: "already_pinned",
            tier: "object",
            category: "common/buildings",
            key: "already",
            rule: "LIOS",
            conflict_id: null,
            source_mod: "Existing",
            source_relpath: "common/x.txt",
            target_filename: "x.txt",
            content_kind: "text",
            local_vars: {},
            content: "",
            blob_path: null,
            updated_at: "",
            source_registry_id: "mod/ugc_existing.mod",
            source_hash: "deadbeef",
          },
        ])}
        onClose={onClose}
        onRefresh={onRefresh}
      />,
    );

    await screen.findByText("obj_exact");
    // Banner shows 2 source mods: existing pinned mod/ugc_existing.mod + selected e_exact (mod/ugc_111.mod).
    expect(screen.getByText(/depend on/i).textContent).toContain("2 source mod(s)");
    expect(screen.getByText("enable this mod to pin")).toBeInTheDocument();
    expect(screen.getByText("file or object not found")).toBeInTheDocument();

    // Ambiguous and none are unselected by default.
    expect((screen.getByLabelText("Source for obj_ambig") as HTMLSelectElement).value).toBe("");
    expect((screen.getByLabelText("Source for obj_none") as HTMLSelectElement).value).toBe("");

    // Mark obj_none as new in patch.
    fireEvent.click(screen.getByLabelText("Mark obj_none as new in this patch"));

    // Expand new in patch undo group.
    fireEvent.click(screen.getByRole("button", { name: /Marked new in this patch/i }));
    expect(screen.getByText("obj_new")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Pin Selected \(2\)/i }));

    await waitFor(() => expect(api.pinPatchSources).toHaveBeenCalledTimes(1));
    const req = vi.mocked(api.pinPatchSources).mock.calls[0]?.[1];
    expect(req?.pins).toEqual([
      { entry_id: "e_exact", source_registry_id: "mod/ugc_111.mod", mark_new_in_patch: false },
      { entry_id: "e_none", mark_new_in_patch: true },
    ]);
    expect("source_registry_id" in (req?.pins[1] ?? {})).toBe(false);
    await waitFor(() => expect(onRefresh).toHaveBeenCalledTimes(1));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("shows inline ApiError detail on pin failure", async () => {
    vi.mocked(api.getPinSourcesPreview).mockResolvedValueOnce({
      slug: "compat-a",
      untracked_count: 1,
      new_in_patch_count: 0,
      untracked: [
        {
          entry_id: "e1",
          key: "obj_1",
          tier: "object",
          source_mod: "Mod 1",
          source_relpath: "common/a.txt",
          best_confidence: "exact_match",
          candidates: [
            {
              registry_id: "mod/ugc_111.mod",
              mod_name: "Mod One",
              confidence: "exact_match",
              current_hash: "h1",
              is_binary: false,
              is_frozen: false,
              frozen_ref: "",
            },
          ],
        },
      ],
      new_in_patch: [],
      grouped_by_source: {},
      available_sources: [],
    });
    vi.mocked(api.pinPatchSources).mockRejectedValueOnce(
      new ApiError(400, "Cannot pin sources; failing entry_id(s): e1."),
    );

    render(
      <PinSourcesModal
        open={true}
        slug="compat-a"
        patchDetail={makePatchDetail([])}
        onClose={vi.fn()}
        onRefresh={vi.fn()}
      />,
    );

    await screen.findByText("obj_1");
    fireEvent.click(screen.getByRole("button", { name: /Pin Selected \(1\)/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent("failing entry_id(s): e1");
  });
});

describe("UpstreamDiffModal", () => {
  it("renders unified diff with truncation notice and re-pin button", async () => {
    const onRepin = vi.fn().mockResolvedValue(undefined);
    const onRefresh = vi.fn().mockResolvedValue(undefined);
    const onClose = vi.fn();

    render(
      <UpstreamDiffModal
        open={true}
        title="bldg_a"
        loadDiff={() =>
          Promise.resolve(makeDiffResult({ diff_truncated: true }))
        }
        onRepin={onRepin}
        onRefresh={onRefresh}
        onClose={onClose}
      />,
    );

    expect(await screen.findByText("-old_line")).toBeInTheDocument();
    expect(screen.getByText("+new_line")).toBeInTheDocument();
    expect(screen.getByText(/Diff output was truncated/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Re-pin to Current Upstream/i }));
    await waitFor(() => expect(onRepin).toHaveBeenCalledTimes(1));
    expect(onRefresh).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("hides re-pin button for non-repinnable reasons and shows it for repinnable non-diff reasons", async () => {
    const { rerender } = render(
      <UpstreamDiffModal
        open={true}
        title="bldg_a"
        loadDiff={() =>
          Promise.resolve(
            makeDiffResult({
              available: false,
              reason: "source_not_in_playset",
              message: "Source mod not active.",
              unified_diff: "",
            }),
          )
        }
        onRepin={vi.fn()}
        onRefresh={vi.fn()}
        onClose={vi.fn()}
      />,
    );

    expect(await screen.findByText("Source mod not active.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Re-pin to Current Upstream/i })).toBeNull();

    rerender(
      <UpstreamDiffModal
        open={false}
        title="bldg_a"
        loadDiff={() => Promise.resolve(makeDiffResult())}
        onRepin={vi.fn()}
        onRefresh={vi.fn()}
        onClose={vi.fn()}
      />,
    );
    rerender(
      <UpstreamDiffModal
        open={true}
        title="bldg_b"
        loadDiff={() =>
          Promise.resolve(
            makeDiffResult({
              available: false,
              reason: "binary",
              is_binary: true,
              message: "Binary file changed (no text diff available).",
              unified_diff: "",
            }),
          )
        }
        onRepin={vi.fn()}
        onRefresh={vi.fn()}
        onClose={vi.fn()}
      />,
    );

    expect(await screen.findByText("Binary file changed (no text diff available).")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Re-pin to Current Upstream/i })).toBeInTheDocument();
  });

  it("shows inline ApiError detail when re-pin fails", async () => {
    render(
      <UpstreamDiffModal
        open={true}
        title="bldg_a"
        loadDiff={() => Promise.resolve(makeDiffResult())}
        onRepin={() => Promise.reject(new ApiError(403, "Read-only mode."))}
        onRefresh={vi.fn()}
        onClose={vi.fn()}
      />,
    );

    await screen.findByText("-old_line");
    fireEvent.click(screen.getByRole("button", { name: /Re-pin to Current Upstream/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Read-only mode.");
  });
});

describe("PatchBuilderView Tracked External Mods", () => {
  const patches: PatchSummary[] = [];

  it("lists tracked + uninstalled mods, resets corrupt sidecar after confirm, tracks a local mod with deterministic entry_id, re-pins, and untracks", async () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    const onRefresh = vi.fn().mockResolvedValue(undefined);
    const onToast = vi.fn();

    vi.mocked(api.listExternalPatches).mockResolvedValue({
      tracked: [
        {
          track_id: "ext-one",
          registry_id: "mod/ext_one.mod",
          name: "Ext One",
          created_at: "2027-01-01T00:00:00Z",
          updated_at: "2027-01-01T00:00:00Z",
          installed: false,
          entries: [
            {
              entry_id: "0123456789abcdef",
              tier: "file",
              category: "common/buildings",
              key: "common/buildings/00_a.txt",
              rule: "LOAD_ORDER",
              source_registry_id: "mod/ugc_111.mod",
              source_relpath: "common/buildings/00_a.txt",
              source_hash: "aaaa",
              source_pinned_at: "2027-01-02T00:00:00Z",
              source_pin_origin: "manual_live",
              source_is_binary: false,
              source_text_omitted: false,
              source_frozen_ref: "",
              staleness: {
                status: "source_changed",
                detail: "Changed since pinned on 2027-01-02",
              },
            },
          ],
        },
      ],
      eligible_mods: [{ registry_id: "mod/ext_two.mod", name: "Ext Two" }],
      store_error: "tracked_patches.json is corrupt",
    });
    vi.mocked(api.resetExternalPatches).mockResolvedValueOnce({
      quarantined_path: "/data/tracked_patches.json.bak",
    });
    vi.mocked(api.pinExternalPatch).mockResolvedValueOnce({
      pinned_count: 1,
      patch: {
        track_id: "ext-one",
        registry_id: "mod/ext_one.mod",
        name: "Ext One",
        created_at: "",
        updated_at: "",
        installed: false,
        entries: [],
      },
    });
    vi.mocked(api.deleteExternalPatch).mockResolvedValueOnce({ deleted: "ext-one" });
    vi.mocked(api.getModFiles).mockResolvedValueOnce({
      registry_id: "vanilla",
      files: [{ relpath: "common/buildings/00_v.txt", size: 120, is_text: true }],
      total_count: 1,
      truncated: false,
    });
    vi.mocked(api.createExternalPatch).mockResolvedValueOnce({
      patch: {
        track_id: "ext-two",
        registry_id: "mod/ext_two.mod",
        name: "Ext Two",
        created_at: "",
        updated_at: "",
        installed: true,
        entries: [],
      },
    });

    render(
      <PatchBuilderView
        patches={patches}
        allMods={[SAMPLE_MOD]}
        enabledModIds={new Set(["mod/ugc_111.mod"])}
        activePlaysetSlug="main"
        paradoxStatus={null}
        onRefresh={onRefresh}
        onToast={onToast}
      />,
    );

    fireEvent.click(await screen.findByRole("button", { name: /Tracked External Mods/i }));
    expect(await screen.findByText("Ext One")).toBeInTheDocument();
    expect(screen.getByText("Uninstalled")).toBeInTheDocument();
    expect(screen.getByText("tracked_patches.json is corrupt")).toBeInTheDocument();

    // Reset Sidecar
    fireEvent.click(screen.getByRole("button", { name: "Reset Sidecar" }));
    await waitFor(() => expect(api.resetExternalPatches).toHaveBeenCalledTimes(1));
    expect(confirmSpy).toHaveBeenCalledWith(expect.stringContaining("tracked_patches.json"));

    // Re-pin sends only { entries: [{ entry_id, source_registry_id }] }
    fireEvent.click(screen.getByRole("button", { name: "Re-pin" }));
    await waitFor(() =>
      expect(api.pinExternalPatch).toHaveBeenCalledWith("ext-one", {
        entries: [{ entry_id: "0123456789abcdef", source_registry_id: "mod/ugc_111.mod" }],
      }),
    );

    // Untrack
    fireEvent.click(screen.getByRole("button", { name: "Untrack" }));
    await waitFor(() => expect(api.deleteExternalPatch).toHaveBeenCalledWith("ext-one"));

    // Track Local Mod
    fireEvent.click(screen.getByRole("button", { name: /Track Local Mod/i }));
    const fileCheckbox = await screen.findByRole("checkbox");
    fireEvent.click(fileCheckbox);
    fireEvent.click(screen.getByRole("button", { name: "Track Mod" }));

    const expectedEntryId = await externalFileEntryId("vanilla", "common/buildings/00_v.txt");
    await waitFor(() =>
      expect(api.createExternalPatch).toHaveBeenCalledWith({
        registry_id: "mod/ext_two.mod",
        name: "Ext Two",
        entries: [
          {
            entry_id: expectedEntryId,
            tier: "file",
            category: "common/buildings",
            key: "common/buildings/00_v.txt",
            rule: "LOAD_ORDER",
            source_registry_id: "vanilla",
            source_relpath: "common/buildings/00_v.txt",
          },
        ],
      }),
    );
  });
});
