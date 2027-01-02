import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../api/client";
import type { ModRecordDto, ModSummary, PatchSummary, StatusResponse } from "../api/types";
import { ForkModModal } from "../components/ForkModModal";
import { ModInspectorDrawer } from "../components/ModInspectorDrawer";
import { TopBar } from "../components/TopBar";
import { WholeFilePatchModal } from "../components/WholeFilePatchModal";
import { PatchBuilderView } from "../views/PatchBuilderView";

vi.mock("../api/client", () => {
  class MockApiError extends Error {
    status: number;
    detail: string;
    code: string | null;
    constructor(
      status = 500,
      detail = "",
      _blockingRelpath: string | null = null,
      _preview: Record<string, unknown> | null = null,
      code: string | null = null,
    ) {
      super(detail);
      this.name = "ApiError";
      this.status = status;
      this.detail = detail;
      this.code = code;
    }
  }
  return {
    ApiError: MockApiError,
    api: {
      getFinalizeProgress: vi.fn(),
      previewFinalizePlayset: vi.fn(),
      getSystemVersion: vi.fn(),
      getModDetail: vi.fn(),
      forkMod: vi.fn(),
      markUpstreamChecked: vi.fn(),
      getModFiles: vi.fn(),
      createPatchEntryFromMod: vi.fn(),
      createPatch: vi.fn(),
      getPatch: vi.fn(),
      getPatchesHistory: vi.fn(),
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

function makeStatus(overrides: Partial<StatusResponse> = {}): StatusResponse {
  return {
    paths: {
      game_dir: "/game",
      user_dir: "/user",
      workshop_dir: "/workshop",
      appworkshop_acf: null,
      errors: [],
    },
    game_version: {
      version: "4.6.2",
      raw_version: "4.6.2",
      mods_compatibility_version: "4.6",
    },
    active_playset_slug: "main",
    active_playset_name: "Main",
    has_unapplied_changes: false,
    active_mods: 2,
    total_mods: 2,
    layer_count: 3,
    file_count: 10,
    object_count: 20,
    mod_conflicts: 0,
    vanilla_overrides: 0,
    vanilla_wins: 0,
    additive_merges: 0,
    duplicate_ok: 0,
    parse_warnings: [],
    ...overrides,
  };
}

function makeMod(overrides: Partial<ModSummary> = {}): ModSummary {
  return {
    registry_id: "mod/ugc_12345.mod",
    name: "Alpha Workshop Mod",
    supported_version: "4.6.*",
    version_status: "compatible",
    remote_file_id: "12345",
    tags: [],
    picture: null,
    version: "1.0.0",
    path: "/workshop/12345",
    archive: null,
    is_archive: false,
    replace_path: [],
    dependencies: [],
    parse_warnings: [],
    steam: null,
    is_outdated: false,
    win_count: 1,
    loss_count: 2,
    ...overrides,
  };
}

const SAMPLE_PATCH: PatchSummary = {
  slug: "my_patch",
  name: "My Patch",
  description: "",
  supported_version: "4.6.*",
  tags: [],
  entry_count: 0,
  latest_sha: null,
  last_deployed_sha: null,
  deployed: false,
  needs_deploy: false,
  registry_id: "mod/codex_patch_my_patch.mod",
};

describe("Q4b Phase 4 UI", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getModDetail).mockResolvedValue(makeMod());
    vi.mocked(api.previewFinalizePlayset).mockResolvedValue({
      mods_to_freeze: 2,
      already_frozen: 0,
      estimated_bytes: 1024 * 1024,
      missing_mods: [],
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  describe("TopBar Launch menu and Finalize progress bar", () => {
    it("puts Direct Executable first, Update Launcher second, and confirms force launch when frozen mods were skipped", async () => {
      const onLaunch = vi.fn().mockResolvedValue(undefined);
      render(
        <TopBar
          status={makeStatus({ last_apply_skipped_frozen: ["mod/codex_frozen_abc.mod"] })}
          playsets={[
            {
              slug: "main",
              name: "Main",
              source: "manual",
              updated_at: "2027-01-01T00:00:00Z",
              mod_count: 2,
              enabled_count: 2,
            },
          ]}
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
          onLaunch={onLaunch}
        />,
      );

      fireEvent.click(screen.getByRole("button", { name: "Launch Stellaris" }));
      const directBtn = await screen.findByRole("button", { name: /Direct Executable/i });
      const launcherBtn = screen.getByRole("button", { name: /Update Launcher/i });
      expect(
        Boolean(directBtn.compareDocumentPosition(launcherBtn) & Node.DOCUMENT_POSITION_FOLLOWING),
      ).toBe(true);

      fireEvent.click(launcherBtn);
      expect(
        await screen.findByText(/Opens Paradox Launcher to register the new frozen mods/i),
      ).toBeInTheDocument();
      expect(onLaunch).not.toHaveBeenCalled();

      fireEvent.click(screen.getByRole("button", { name: "Open Paradox Launcher" }));
      await waitFor(() => expect(onLaunch).toHaveBeenCalledWith("steam", true));
    });

    it("polls finalize progress inside open dialog, clamps determinate %, handles silent errors, shows indeterminate when inactive, and stops polling when done", async () => {
      vi.useFakeTimers();
      vi.mocked(api.getFinalizeProgress)
        .mockResolvedValueOnce({
          active: false,
          slug: null,
          done_mods: 0,
          total_mods: 0,
          done_bytes: 0,
          total_bytes: 0,
          current_mod: null,
        })
        .mockResolvedValueOnce({
          active: true,
          slug: "main",
          done_mods: 1,
          total_mods: 2,
          done_bytes: 1500,
          total_bytes: 1000,
          current_mod: "Gigastructures",
        })
        .mockRejectedValueOnce(new Error("transient poll error"));

      const baseProps = {
        status: makeStatus(),
        playsets: [
          {
            slug: "main",
            name: "Main",
            source: "manual",
            updated_at: "2027-01-01T00:00:00Z",
            mod_count: 2,
            enabled_count: 2,
          },
        ],
        activeSlug: "main",
        activePlayset: {
          slug: "main",
          name: "Main",
          source: "manual",
          updated_at: "2027-01-01T00:00:00Z",
          items: [],
          finalized: false,
        },
        onSelectPlayset: vi.fn(),
        onCreatePlayset: vi.fn(),
        onDeletePlayset: vi.fn(),
        onExportPlayset: vi.fn(),
        onReindex: vi.fn(),
        onApplyToParadox: vi.fn(),
        onLaunch: vi.fn().mockResolvedValue(undefined),
        onFinalizePlayset: vi.fn().mockResolvedValue(undefined),
      };

      const { rerender } = render(<TopBar {...baseProps} busyAction={null} />);

      fireEvent.click(screen.getByRole("button", { name: "Finalize" }));
      await act(async () => {
        await Promise.resolve();
      });

      // Start finalizing -> dialog is open and busyAction === "finalize"
      rerender(<TopBar {...baseProps} busyAction="finalize" />);
      await act(async () => {
        await Promise.resolve();
      });
      expect(screen.getByText("Preparing snapshot…")).toBeInTheDocument();

      // Next poll -> active with bytes > total (clamped to 100%)
      await act(async () => {
        vi.advanceTimersByTime(500);
        await Promise.resolve();
      });
      expect(screen.getByText(/Freezing 1\/2/i)).toBeInTheDocument();
      expect(screen.getByText("100%")).toBeInTheDocument();
      expect(screen.getByText("Gigastructures")).toBeInTheDocument();

      // Next poll -> rejects silently, keeping last displayed value
      await act(async () => {
        vi.advanceTimersByTime(500);
        await Promise.resolve();
      });
      expect(screen.getByText(/Freezing 1\/2/i)).toBeInTheDocument();
      expect(screen.getByText("Gigastructures")).toBeInTheDocument();

      const callsBeforeStop = vi.mocked(api.getFinalizeProgress).mock.calls.length;
      rerender(<TopBar {...baseProps} busyAction={null} />);
      await act(async () => {
        vi.advanceTimersByTime(2000);
        await Promise.resolve();
      });
      expect(vi.mocked(api.getFinalizeProgress).mock.calls.length).toBe(callsBeforeStop);
    });
  });

  describe("ForkModModal and ModInspectorDrawer upstream badge", () => {
    it("defaults name/slug, disables swap when finalized, sends swap_in_active_playset: false, and toasts summary + launcher notice", async () => {
      const onNotify = vi.fn();
      const onForked = vi.fn();
      const onClose = vi.fn();
      vi.mocked(api.forkMod).mockResolvedValueOnce({
        registry_id: "mod/alpha_workshop_mod_fork.mod",
        slug: "alpha_workshop_mod_fork",
        name: "Alpha Workshop Mod (Fork)",
        path: "/user/mod/alpha_workshop_mod_fork",
        upstream_workshop_id: "12345",
        source_kind: "frozen",
        swapped_in_playset: false,
        swap_skipped_reason: "playset_finalized",
        failed_step: null,
        copied_links_count: 3,
        skipped_cycle_copies: 0,
        skipped_limit_copies: 0,
        warnings: [],
        active_playset: "main",
        launcher_notice: "Re-apply this playset to Paradox Launcher before launching.",
      });

      render(
        <ForkModModal
          open
          registryId="mod/ugc_12345.mod"
          modName="Alpha Workshop Mod"
          workshopId="12345"
          finalized
          onClose={onClose}
          onForked={onForked}
          onNotify={onNotify}
        />,
      );

      expect(screen.getByLabelText("Display name")).toHaveValue("Alpha Workshop Mod (Fork)");
      expect(screen.getByText("mod/alpha_workshop_mod_fork.mod")).toBeInTheDocument();
      const swapCheckbox = screen.getByRole("checkbox");
      expect(swapCheckbox).toBeDisabled();
      expect(swapCheckbox).not.toBeChecked();
      expect(
        screen.getByText(/Un-finalize playset to swap in a fork/i),
      ).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "Create Local Fork" }));
      await waitFor(() =>
        expect(api.forkMod).toHaveBeenCalledWith({
          registry_id: "mod/ugc_12345.mod",
          custom_name: "Alpha Workshop Mod (Fork)",
          slug: "alpha_workshop_mod_fork",
          swap_in_active_playset: false,
        }),
      );
      expect(onNotify).toHaveBeenCalledWith(
        "ok",
        expect.stringContaining("Copied 3 load-after link(s)."),
      );
      expect(onNotify).toHaveBeenCalledWith(
        "ok",
        expect.stringContaining("Re-apply this playset to Paradox Launcher"),
      );
      expect(onForked).toHaveBeenCalledTimes(1);
      expect(onClose).toHaveBeenCalledTimes(1);
    });

    it("preserves form state when finalized or modName changes while open and resets on reopen", () => {
      const { rerender } = render(
        <ForkModModal
          open
          registryId="mod/ugc_12345.mod"
          modName="Alpha Workshop Mod"
          workshopId="12345"
          finalized={false}
          onClose={vi.fn()}
          onForked={vi.fn()}
        />,
      );

      fireEvent.change(screen.getByLabelText("Display name"), {
        target: { value: "My Custom Fork Name" },
      });
      fireEvent.change(screen.getByLabelText("Custom slug (optional)"), {
        target: { value: "my_custom_slug" },
      });
      fireEvent.click(screen.getByRole("checkbox"));
      expect(screen.getByRole("checkbox")).not.toBeChecked();

      // Changing modName / finalized while open must not reset form inputs
      rerender(
        <ForkModModal
          open
          registryId="mod/ugc_12345.mod"
          modName="Renamed Workshop Mod"
          workshopId="12345"
          finalized
          onClose={vi.fn()}
          onForked={vi.fn()}
        />,
      );

      expect(screen.getByLabelText("Display name")).toHaveValue("My Custom Fork Name");
      expect(screen.getByLabelText("Custom slug (optional)")).toHaveValue("my_custom_slug");

      // Closing and reopening resets form state
      rerender(
        <ForkModModal
          open={false}
          registryId="mod/ugc_12345.mod"
          modName="Renamed Workshop Mod"
          workshopId="12345"
          finalized={false}
          onClose={vi.fn()}
          onForked={vi.fn()}
        />,
      );
      rerender(
        <ForkModModal
          open
          registryId="mod/ugc_12345.mod"
          modName="Renamed Workshop Mod"
          workshopId="12345"
          finalized={false}
          onClose={vi.fn()}
          onForked={vi.fn()}
        />,
      );

      expect(screen.getByLabelText("Display name")).toHaveValue("Renamed Workshop Mod (Fork)");
      expect(screen.getByLabelText("Custom slug (optional)")).toHaveValue("");
      expect(screen.getByRole("checkbox")).toBeChecked();
    });

    it("trims trailing underscore after 40-char slice so default slug never has double underscore", async () => {
      // 39 chars 'a' + space (becomes '_') + 'extra' => slice(0, 40) ends with '_'
      const modName = `${"a".repeat(39)} extra`;
      vi.mocked(api.forkMod).mockResolvedValueOnce({
        registry_id: `mod/${"a".repeat(39)}_fork.mod`,
        slug: `${"a".repeat(39)}_fork`,
        name: `${modName} (Fork)`,
        path: `/user/mod/${"a".repeat(39)}_fork`,
        upstream_workshop_id: "12345",
        source_kind: "live",
        swapped_in_playset: false,
        swap_skipped_reason: "not_requested",
        failed_step: null,
        copied_links_count: 0,
        skipped_cycle_copies: 0,
        skipped_limit_copies: 0,
        warnings: [],
        active_playset: "main",
        launcher_notice: "",
      });

      render(
        <ForkModModal
          open
          registryId="mod/ugc_12345.mod"
          modName={modName}
          workshopId="12345"
          finalized={false}
          onClose={vi.fn()}
          onForked={vi.fn()}
        />,
      );

      const expectedSlug = `${"a".repeat(39)}_fork`;
      expect(screen.getByText(`mod/${expectedSlug}.mod`)).toBeInTheDocument();
      expect(screen.queryByText(/__fork/)).not.toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "Create Local Fork" }));
      await waitFor(() =>
        expect(api.forkMod).toHaveBeenCalledWith(
          expect.objectContaining({ slug: expectedSlug }),
        ),
      );
    });

    it("closes modal and warns instead of reporting fork failure when onForked throws", async () => {
      const onNotify = vi.fn();
      const onClose = vi.fn();
      const onForked = vi.fn().mockRejectedValueOnce(new Error("refresh boom"));
      vi.mocked(api.forkMod).mockResolvedValueOnce({
        registry_id: "mod/alpha_workshop_mod_fork.mod",
        slug: "alpha_workshop_mod_fork",
        name: "Alpha Workshop Mod (Fork)",
        path: "/user/mod/alpha_workshop_mod_fork",
        upstream_workshop_id: "12345",
        source_kind: "live",
        swapped_in_playset: false,
        swap_skipped_reason: "not_requested",
        failed_step: null,
        copied_links_count: 0,
        skipped_cycle_copies: 0,
        skipped_limit_copies: 0,
        warnings: [],
        active_playset: "main",
        launcher_notice: "",
      });

      render(
        <ForkModModal
          open
          registryId="mod/ugc_12345.mod"
          modName="Alpha Workshop Mod"
          workshopId="12345"
          finalized={false}
          onClose={onClose}
          onForked={onForked}
          onNotify={onNotify}
        />,
      );

      fireEvent.click(screen.getByRole("button", { name: "Create Local Fork" }));
      await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
      await waitFor(() =>
        expect(onNotify).toHaveBeenCalledWith(
          "warn",
          expect.stringContaining("Fork created, but refresh failed: refresh boom"),
        ),
      );
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });

    it("calls onForked instead of onRefreshAll from ModInspectorDrawer after fork succeeds", async () => {
      const onForked = vi.fn();
      const onRefreshAll = vi.fn();
      const forkRes = {
        registry_id: "mod/alpha_workshop_mod_fork.mod",
        slug: "alpha_workshop_mod_fork",
        name: "Alpha Workshop Mod (Fork)",
        path: "/user/mod/alpha_workshop_mod_fork",
        upstream_workshop_id: "12345",
        source_kind: "live" as const,
        swapped_in_playset: true,
        swap_skipped_reason: null,
        failed_step: null,
        copied_links_count: 0,
        skipped_cycle_copies: 0,
        skipped_limit_copies: 0,
        warnings: [],
        active_playset: "main",
        launcher_notice: "",
      };
      vi.mocked(api.forkMod).mockResolvedValueOnce(forkRes);

      render(
        <ModInspectorDrawer
          registryId="mod/ugc_12345.mod"
          fallbackMod={makeMod()}
          allMods={[makeMod()]}
          onRefreshAll={onRefreshAll}
          onForked={onForked}
          onClose={vi.fn()}
          onViewConflicts={vi.fn()}
        />,
      );

      fireEvent.click(screen.getByRole("button", { name: /Fork Locally/i }));
      fireEvent.click(await screen.findByRole("button", { name: "Create Local Fork" }));

      await waitFor(() => expect(onForked).toHaveBeenCalledWith(forkRes));
      expect(onRefreshAll).not.toHaveBeenCalled();
    });

    it("renders Upstream updated badge and Mark checked button in ModInspectorDrawer and calls markUpstreamChecked", async () => {
      const forkMod = makeMod({
        registry_id: "mod/alpha_fork.mod",
        name: "Alpha Fork",
        remote_file_id: null,
      });
      const rec: ModRecordDto = {
        registry_id: "mod/alpha_fork.mod",
        notes: "",
        load_after: [],
        load_before: [],
        check_again_count: 0,
        in_cycle: false,
        upstream_workshop_id: "12345",
        upstream_registry_id: "mod/ugc_12345.mod",
        upstream_updated: 1000,
        upstream_current_updated: 2000,
        upstream_update_available: true,
      };
      const updatedRecords = {
        records: {
          "mod/alpha_fork.mod": {
            ...rec,
            upstream_updated: 2000,
            upstream_update_available: false,
          },
        },
        warnings: [],
      };
      vi.mocked(api.getModDetail).mockResolvedValueOnce(forkMod);
      vi.mocked(api.markUpstreamChecked).mockResolvedValueOnce(updatedRecords);
      const onModRecordsChanged = vi.fn();

      render(
        <ModInspectorDrawer
          registryId="mod/alpha_fork.mod"
          fallbackMod={forkMod}
          allMods={[forkMod]}
          modRecord={rec}
          onModRecordsChanged={onModRecordsChanged}
          onClose={vi.fn()}
          onViewConflicts={vi.fn()}
        />,
      );

      expect(screen.getByText("Upstream updated")).toBeInTheDocument();
      // Fork button is hidden for already-forked mods
      expect(screen.queryByRole("button", { name: /Fork Locally/i })).not.toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "Mark checked" }));
      await waitFor(() =>
        expect(api.markUpstreamChecked).toHaveBeenCalledWith("mod/alpha_fork.mod"),
      );
      expect(onModRecordsChanged).toHaveBeenCalledWith(updatedRecords);
    });
  });

  describe("WholeFilePatchModal and PatchBuilderView", () => {
    it("searches files, selects a file, shows Text/Binary badge, and retries with replace: true on 409 entry_exists", async () => {
      vi.mocked(api.getModFiles).mockResolvedValue({
        registry_id: "mod/ugc_12345.mod",
        total_count: 2,
        truncated: false,
        files: [
          { relpath: "common/buildings/00_b.txt", size: 2048, is_text: true },
          { relpath: "gfx/interface/icon.dds", size: 4096, is_text: false },
        ],
      });
      vi.mocked(api.createPatchEntryFromMod)
        .mockRejectedValueOnce(new ApiError(409, "Already in patch.", null, null, "entry_exists"))
        .mockResolvedValueOnce({
          entry: {
            entry_id: "e1",
            tier: "file",
            category: "common/buildings",
            key: "common/buildings/00_b.txt",
            rule: "LOAD_ORDER",
            conflict_id: null,
            source_mod: "Alpha Workshop Mod",
            source_relpath: "common/buildings/00_b.txt",
            target_filename: "common/buildings/00_b.txt",
            content_kind: "text",
            local_vars: {},
            content: "building = {}",
            blob_path: null,
            updated_at: "t1",
          },
          patch: {
            meta: {
              slug: "my_patch",
              name: "My Patch",
              description: "",
              supported_version: "4.6.*",
              tags: [],
              created_at: "t1",
              updated_at: "t1",
            },
            entries: [],
            files: [],
            latest_sha: null,
            last_deployed_sha: null,
            deployed: false,
            needs_deploy: false,
            registry_id: "mod/codex_patch_my_patch.mod",
          },
          replaced: true,
        });

      const onAdded = vi.fn();
      const onClose = vi.fn();
      render(
        <WholeFilePatchModal
          open
          allMods={[makeMod()]}
          patches={[SAMPLE_PATCH]}
          initialSourceRegistryId="mod/ugc_12345.mod"
          initialPatchSlug="my_patch"
          onClose={onClose}
          onAdded={onAdded}
        />,
      );

      expect(await screen.findByText("common/buildings/00_b.txt")).toBeInTheDocument();
      expect(screen.getByText("Text")).toBeInTheDocument();
      expect(screen.getByText("Binary")).toBeInTheDocument();

      fireEvent.change(screen.getByLabelText("Search mod files"), {
        target: { value: "00_b" },
      });
      await waitFor(() =>
        expect(api.getModFiles).toHaveBeenCalledWith("mod/ugc_12345.mod", "00_b", 500),
      );

      fireEvent.click(screen.getByText("common/buildings/00_b.txt"));
      fireEvent.click(screen.getByRole("button", { name: "Add Whole File to Patch" }));

      expect(await screen.findByText("Already in patch.")).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Replace existing entry" }));

      await waitFor(() =>
        expect(api.createPatchEntryFromMod).toHaveBeenLastCalledWith("my_patch", {
          source_registry_id: "mod/ugc_12345.mod",
          source_relpath: "common/buildings/00_b.txt",
          replace: true,
        }),
      );
      expect(onAdded).toHaveBeenCalledTimes(1);
      expect(onClose).toHaveBeenCalledTimes(1);
    });

    it("opens WholeFilePatchModal from PatchBuilderView toolbar button", async () => {
      vi.mocked(api.getPatch).mockResolvedValue({
        meta: {
          slug: "my_patch",
          name: "My Patch",
          description: "",
          supported_version: "4.6.*",
          tags: [],
          created_at: "t1",
          updated_at: "t1",
        },
        entries: [],
        files: [],
        latest_sha: null,
        last_deployed_sha: null,
        deployed: false,
        needs_deploy: false,
        registry_id: "mod/codex_patch_my_patch.mod",
      });
      vi.mocked(api.getModFiles).mockResolvedValue({
        registry_id: "mod/ugc_12345.mod",
        total_count: 1,
        truncated: false,
        files: [{ relpath: "common/traits/00_t.txt", size: 512, is_text: true }],
      });

      render(
        <PatchBuilderView
          patches={[SAMPLE_PATCH]}
          allMods={[makeMod()]}
          enabledModIds={new Set()}
          activePlaysetSlug="main"
          paradoxStatus={null}
          onRefresh={vi.fn()}
          onToast={vi.fn()}
        />,
      );

      const btn = await screen.findByRole("button", { name: /Add Whole File from Mod/i });
      fireEvent.click(btn);
      expect(await screen.findByText("Override Whole File in Patch")).toBeInTheDocument();
      expect(await screen.findByText("common/traits/00_t.txt")).toBeInTheDocument();
    });

    it("preserves fileSearch and selectedRelpath when parent re-renders with new allMods and patches arrays", async () => {
      vi.mocked(api.getModFiles).mockResolvedValue({
        registry_id: "mod/ugc_12345.mod",
        total_count: 1,
        truncated: false,
        files: [{ relpath: "common/buildings/00_b.txt", size: 1024, is_text: true }],
      });

      const { rerender } = render(
        <WholeFilePatchModal
          open
          allMods={[makeMod()]}
          patches={[SAMPLE_PATCH]}
          initialSourceRegistryId="mod/ugc_12345.mod"
          initialPatchSlug="my_patch"
          onClose={vi.fn()}
          onAdded={vi.fn()}
        />,
      );

      expect(await screen.findByText("common/buildings/00_b.txt")).toBeInTheDocument();
      const searchInput = screen.getByLabelText("Search mod files");
      fireEvent.change(searchInput, { target: { value: "00_b" } });
      fireEvent.click(await screen.findByText("common/buildings/00_b.txt"));
      expect(screen.getByRole("button", { name: "Add Whole File to Patch" })).toBeEnabled();

      // Re-render with fresh array references while modal stays open
      rerender(
        <WholeFilePatchModal
          open
          allMods={[makeMod()]}
          patches={[{ ...SAMPLE_PATCH }]}
          initialSourceRegistryId="mod/ugc_12345.mod"
          initialPatchSlug="my_patch"
          onClose={vi.fn()}
          onAdded={vi.fn()}
        />,
      );

      expect(screen.getByLabelText("Search mod files")).toHaveValue("00_b");
      expect(screen.getByRole("button", { name: "Add Whole File to Patch" })).toBeEnabled();
    });

    it("adds newly created patch option to dropdown when createPatch succeeds and entry creation fails", async () => {
      vi.mocked(api.getModFiles).mockResolvedValue({
        registry_id: "mod/ugc_12345.mod",
        total_count: 1,
        truncated: false,
        files: [{ relpath: "common/buildings/00_b.txt", size: 1024, is_text: true }],
      });
      vi.mocked(api.createPatch).mockResolvedValueOnce({
        meta: {
          slug: "fresh_patch",
          name: "Fresh Patch",
          description: "",
          supported_version: "4.6.*",
          tags: [],
          created_at: "t1",
          updated_at: "t1",
        },
        entries: [],
        files: [],
        latest_sha: null,
        last_deployed_sha: null,
        deployed: false,
        needs_deploy: false,
        registry_id: "mod/codex_patch_fresh_patch.mod",
      });
      vi.mocked(api.createPatchEntryFromMod).mockRejectedValueOnce(
        new ApiError(500, "Failed to copy file."),
      );

      render(
        <WholeFilePatchModal
          open
          allMods={[makeMod()]}
          patches={[SAMPLE_PATCH]}
          initialSourceRegistryId="mod/ugc_12345.mod"
          initialPatchSlug="my_patch"
          onClose={vi.fn()}
          onAdded={vi.fn()}
        />,
      );

      fireEvent.click(await screen.findByText("common/buildings/00_b.txt"));
      fireEvent.change(screen.getByLabelText("Target patch"), {
        target: { value: "__new__" },
      });
      fireEvent.change(screen.getByLabelText("New patch name"), {
        target: { value: "Fresh Patch" },
      });
      fireEvent.click(screen.getByRole("button", { name: "Add Whole File to Patch" }));

      expect(await screen.findByText("Failed to copy file.")).toBeInTheDocument();
      const targetSelect = screen.getByLabelText("Target patch") as HTMLSelectElement;
      expect(targetSelect.value).toBe("fresh_patch");
      expect(
        screen.getByRole("option", { name: "Fresh Patch (fresh_patch)" }),
      ).toBeInTheDocument();
    });

    it("clears selectedRelpath when fileSearch filter omits the previously selected file", async () => {
      vi.mocked(api.getModFiles).mockImplementation(async (_regId, search) => {
        if (search === "zzz") {
          return {
            registry_id: "mod/ugc_12345.mod",
            total_count: 1,
            truncated: false,
            files: [{ relpath: "common/other/zzz.txt", size: 256, is_text: true }],
          };
        }
        return {
          registry_id: "mod/ugc_12345.mod",
          total_count: 2,
          truncated: false,
          files: [
            { relpath: "common/buildings/00_b.txt", size: 1024, is_text: true },
            { relpath: "common/other/zzz.txt", size: 256, is_text: true },
          ],
        };
      });

      render(
        <WholeFilePatchModal
          open
          allMods={[makeMod()]}
          patches={[SAMPLE_PATCH]}
          initialSourceRegistryId="mod/ugc_12345.mod"
          initialPatchSlug="my_patch"
          onClose={vi.fn()}
          onAdded={vi.fn()}
        />,
      );

      fireEvent.click(await screen.findByText("common/buildings/00_b.txt"));
      const submitBtn = screen.getByRole("button", { name: "Add Whole File to Patch" });
      expect(submitBtn).toBeEnabled();

      fireEvent.change(screen.getByLabelText("Search mod files"), {
        target: { value: "zzz" },
      });
      await waitFor(() =>
        expect(screen.queryByText("common/buildings/00_b.txt")).not.toBeInTheDocument(),
      );
      expect(submitBtn).toBeDisabled();
    });

    it("confirms discarding dirty edits before opening WholeFilePatchModal from PatchBuilderView", async () => {
      const confirmSpy = vi.spyOn(window, "confirm");
      vi.mocked(api.getPatch).mockResolvedValue({
        meta: {
          slug: "my_patch",
          name: "My Patch",
          description: "",
          supported_version: "4.6.*",
          tags: [],
          created_at: "t1",
          updated_at: "t1",
        },
        entries: [
          {
            entry_id: "e1",
            tier: "object",
            category: "common/buildings",
            key: "b1",
            rule: "LIOS",
            conflict_id: null,
            source_mod: "Alpha Workshop Mod",
            source_relpath: "common/buildings/00_b.txt",
            target_filename: "zz_b.txt",
            content_kind: "text",
            local_vars: {},
            content: "b1 = {}",
            blob_path: null,
            updated_at: "t1",
          },
        ],
        files: [],
        latest_sha: null,
        last_deployed_sha: null,
        deployed: false,
        needs_deploy: false,
        registry_id: "mod/codex_patch_my_patch.mod",
      });
      vi.mocked(api.getModFiles).mockResolvedValue({
        registry_id: "mod/ugc_12345.mod",
        total_count: 1,
        truncated: false,
        files: [{ relpath: "common/traits/00_t.txt", size: 512, is_text: true }],
      });

      const onDirtyChange = vi.fn();
      render(
        <PatchBuilderView
          patches={[SAMPLE_PATCH]}
          allMods={[makeMod()]}
          enabledModIds={new Set()}
          activePlaysetSlug="main"
          paradoxStatus={null}
          onRefresh={vi.fn()}
          onToast={vi.fn()}
          onDirtyChange={onDirtyChange}
        />,
      );

      const textarea = await screen.findByLabelText("Entry content");
      fireEvent.change(textarea, { target: { value: "b1 = { edited = yes }" } });

      confirmSpy.mockReturnValueOnce(false);
      fireEvent.click(screen.getByRole("button", { name: /Add Whole File from Mod/i }));
      expect(confirmSpy).toHaveBeenCalledTimes(1);
      expect(screen.queryByText("Override Whole File in Patch")).not.toBeInTheDocument();

      confirmSpy.mockReturnValueOnce(true);
      fireEvent.click(screen.getByRole("button", { name: /Add Whole File from Mod/i }));
      expect(confirmSpy).toHaveBeenCalledTimes(2);
      expect(await screen.findByText("Override Whole File in Patch")).toBeInTheDocument();
      await waitFor(() => expect(onDirtyChange).toHaveBeenLastCalledWith(false));

      // Cancel the dialog and verify discarded edits were reverted to selectedEntry.
      fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
      expect(screen.queryByText("Override Whole File in Patch")).not.toBeInTheDocument();
      expect(screen.getByLabelText("Entry content")).toHaveValue("b1 = {}");
      confirmSpy.mockRestore();
    });
  });
});
