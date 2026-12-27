import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CampaignResumeModal } from "../components/CampaignResumeModal";
import { api, ApiError } from "../api/client";
import type {
  CampaignSaveSummaryDto,
  ParadoxStatus,
  RestoreCampaignResponse,
  ResumeCampaignResponse,
} from "../api/types";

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
      listCampaignSaves: vi.fn(),
      restoreCampaignSave: vi.fn(),
      resumeCampaignSave: vi.fn(),
    },
  };
});

function makeCampaign(
  overrides: Partial<CampaignSaveSummaryDto> = {},
): CampaignSaveSummaryDto {
  return {
    campaign_dir: "unitednationsofearth_12345",
    save_filename: "autosave_2250.01.01.sav",
    empire_name: "United Nations of Earth",
    in_game_date: "2250.01.01",
    game_version: "4.6.2",
    version_mismatch: false,
    ironman: false,
    mtime_epoch: 1735000000,
    is_continue_target: false,
    mod_count: 5,
    match_kind: "recorded_playset",
    matched_playset_slug: "une-main",
    matched_playset_name: "UNE Main",
    target_playset_name: "UNE Main",
    missing_mod_names: [],
    ambiguous_mod_names: [],
    probably_renamed: [],
    diff_vs_current: {
      added_count: 0,
      removed_count: 0,
      reordered: false,
      matches_current: true,
    },
    ...overrides,
  };
}

function makeRestoreResponse(
  overrides: Partial<RestoreCampaignResponse> = {},
): RestoreCampaignResponse {
  return {
    status: "ok",
    match_kind: "recorded_playset",
    active_slug: "une-main",
    active_playset_name: "UNE Main",
    enabled_count: 5,
    missing_mod_names: [],
    ambiguous_mod_names: [],
    probably_renamed: [],
    link_moves: [],
    link_warnings: [],
    warnings: [],
    ...overrides,
  };
}

function makeResumeResponse(
  overrides: Partial<ResumeCampaignResponse> = {},
): ResumeCampaignResponse {
  return {
    ...makeRestoreResponse(),
    launched: true,
    skipped_unregistered_mods: [],
    ...overrides,
  };
}

const NOT_BLOCKED: ParadoxStatus = {
  stellaris_running: false,
  launcher_running: false,
  blocked_apply: false,
};

const BLOCKED: ParadoxStatus = {
  stellaris_running: true,
  launcher_running: false,
  blocked_apply: true,
};

describe("CampaignResumeModal", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("returns null when open is false and does not call listCampaignSaves", () => {
    const { container } = render(
      <CampaignResumeModal
        open={false}
        paradoxStatus={NOT_BLOCKED}
        onClose={vi.fn()}
        onChanged={vi.fn().mockResolvedValue(undefined)}
        onToast={vi.fn()}
      />,
    );
    expect(container.firstChild).toBeNull();
    expect(api.listCampaignSaves).not.toHaveBeenCalled();
  });

  it("renders loading, empty, error with Retry button, and list warnings", async () => {
    // 1. Loading -> Empty
    let resolveFirst: (val: { campaigns: CampaignSaveSummaryDto[]; warnings: string[] }) => void =
      () => {};
    vi.mocked(api.listCampaignSaves).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveFirst = resolve;
        }),
    );

    const { rerender } = render(
      <CampaignResumeModal
        open={true}
        paradoxStatus={NOT_BLOCKED}
        onClose={vi.fn()}
        onChanged={vi.fn().mockResolvedValue(undefined)}
        onToast={vi.fn()}
      />,
    );

    expect(screen.getByText(/Scanning recent campaign saves/i)).toBeInTheDocument();
    resolveFirst({ campaigns: [], warnings: ["Skipped corrupt save header"] });

    expect(await screen.findByText(/No recent Stellaris campaign saves found/i)).toBeInTheDocument();
    expect(screen.getByText("Save scan warnings")).toBeInTheDocument();
    expect(screen.getByText("Skipped corrupt save header")).toBeInTheDocument();

    // 2. Re-open with error -> Retry succeeds
    rerender(
      <CampaignResumeModal
        open={false}
        paradoxStatus={NOT_BLOCKED}
        onClose={vi.fn()}
        onChanged={vi.fn().mockResolvedValue(undefined)}
        onToast={vi.fn()}
      />,
    );

    vi.mocked(api.listCampaignSaves)
      .mockRejectedValueOnce(new ApiError(500, "Save directory unreadable"))
      .mockResolvedValueOnce({
        campaigns: [makeCampaign()],
        warnings: [],
      });

    rerender(
      <CampaignResumeModal
        open={true}
        paradoxStatus={NOT_BLOCKED}
        onClose={vi.fn()}
        onChanged={vi.fn().mockResolvedValue(undefined)}
        onToast={vi.fn()}
      />,
    );

    expect(await screen.findByText("Save directory unreadable")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("United Nations of Earth")).toBeInTheDocument();
    expect(api.listCampaignSaves).toHaveBeenCalledTimes(3);
  });

  it("renders campaign metadata, match badges, diff pills, and selected-campaign warnings", async () => {
    const c1 = makeCampaign({
      campaign_dir: "camp_1",
      save_filename: "ironman.sav",
      empire_name: "Commonwealth of Man",
      in_game_date: "2310.05.12",
      game_version: "4.5.0",
      version_mismatch: true,
      ironman: true,
      is_continue_target: true,
      match_kind: "recorded_playset",
      matched_playset_name: "CoM Pack",
      diff_vs_current: {
        added_count: 0,
        removed_count: 0,
        reordered: false,
        matches_current: true,
      },
      probably_renamed: [
        { save_name: "Old UI Mod", matched_name: "New UI Mod", registry_id: "mod_ui" },
      ],
      missing_mod_names: ["Gone Mod"],
      ambiguous_mod_names: ["Dup Mod"],
    });
    const c2 = makeCampaign({
      campaign_dir: "camp_2",
      save_filename: "save2.sav",
      empire_name: "Tzynn Empire",
      in_game_date: "2215.02.01",
      match_kind: "recorded_order",
      target_playset_name: "Tzynn Campaign",
      diff_vs_current: {
        added_count: 2,
        removed_count: 1,
        reordered: true,
        matches_current: false,
      },
    });
    const c3 = makeCampaign({
      campaign_dir: "camp_3",
      save_filename: "save3.sav",
      empire_name: "Glebsig Foundation",
      in_game_date: "2205.01.01",
      mod_count: 12,
      match_kind: "sav_fallback",
      target_playset_name: "Glebsig (from save)",
      diff_vs_current: {
        added_count: 0,
        removed_count: 0,
        reordered: false,
        matches_current: false,
      },
    });

    vi.mocked(api.listCampaignSaves).mockResolvedValueOnce({
      campaigns: [c1, c2, c3],
      warnings: [],
    });

    render(
      <CampaignResumeModal
        open={true}
        paradoxStatus={NOT_BLOCKED}
        onClose={vi.fn()}
        onChanged={vi.fn().mockResolvedValue(undefined)}
        onToast={vi.fn()}
      />,
    );

    // c1 is pre-selected
    expect(await screen.findByText("Commonwealth of Man")).toBeInTheDocument();
    expect(screen.getByText("2310.05.12")).toBeInTheDocument();
    expect(screen.getByText("Continue")).toBeInTheDocument();
    expect(screen.getByText("Ironman")).toBeInTheDocument();
    expect(screen.getByText("v4.5.0")).toHaveClass("text-amber-200");
    expect(screen.getByText("Playset: CoM Pack")).toBeInTheDocument();
    expect(screen.getByText("Matches current")).toBeInTheDocument();

    // Selected-campaign warnings for c1
    expect(screen.getByText("Probably renamed (1)")).toBeInTheDocument();
    expect(screen.getByText(/Old UI Mod.*New UI Mod/i)).toBeInTheDocument();
    expect(screen.getByText("Missing / uninstalled (1)")).toBeInTheDocument();
    expect(screen.getByText("Gone Mod")).toBeInTheDocument();
    expect(screen.getByText("Ambiguous matches (1)")).toBeInTheDocument();
    expect(screen.getByText("Dup Mod")).toBeInTheDocument();

    // c2 match badge & diff pill
    expect(screen.getByText("Saved order → Tzynn Campaign")).toBeInTheDocument();
    expect(screen.getByText("+2 · -1 · reordered")).toBeInTheDocument();

    // c3 match badge & fallback Differs pill
    expect(screen.getByText("From save (12 mods) → Glebsig (from save)")).toBeInTheDocument();
    expect(screen.getByText("Differs")).toBeInTheDocument();

    // Clicking c2 selects it and hides c1's warnings
    fireEvent.click(screen.getByRole("option", { name: /Tzynn Empire/i }));
    expect(screen.queryByText("Missing / uninstalled (1)")).not.toBeInTheDocument();
  });

  it("moves focus together with the selection on arrow keys (SC-610)", async () => {
    vi.mocked(api.listCampaignSaves).mockResolvedValueOnce({
      campaigns: [
        makeCampaign({ campaign_dir: "a", empire_name: "Aaa" }),
        makeCampaign({ campaign_dir: "b", empire_name: "Bbb" }),
      ],
      warnings: [],
    });
    render(
      <CampaignResumeModal
        open={true}
        paradoxStatus={NOT_BLOCKED}
        onClose={vi.fn()}
        onChanged={vi.fn().mockResolvedValue(undefined)}
        onToast={vi.fn()}
      />,
    );
    const first = await screen.findByRole("option", { name: /Aaa/ });
    const second = screen.getByRole("option", { name: /Bbb/ });
    first.focus();
    fireEvent.keyDown(first, { key: "ArrowDown" });
    expect(second).toHaveAttribute("aria-selected", "true");
    expect(second).toHaveFocus();
    fireEvent.keyDown(second, { key: "ArrowDown" });
    expect(first).toHaveFocus();
  });

  it("Restore Playset success calls API, onChanged, closes modal, and includes link_moves summary in toast", async () => {
    const campaign = makeCampaign();
    const onClose = vi.fn();
    const onChanged = vi.fn().mockResolvedValue(undefined);
    const onToast = vi.fn();

    vi.mocked(api.listCampaignSaves).mockResolvedValueOnce({
      campaigns: [campaign],
      warnings: [],
    });
    vi.mocked(api.restoreCampaignSave).mockResolvedValueOnce(
      makeRestoreResponse({
        active_playset_name: "UNE Main",
        link_moves: [
          {
            registry_id: "mod_a",
            mod_name: "Patch A",
            anchor_registry_id: "mod_b",
            anchor_mod_name: "Base B",
            from_pos: 1,
            to_pos: 2,
          },
        ],
      }),
    );

    render(
      <CampaignResumeModal
        open={true}
        paradoxStatus={NOT_BLOCKED}
        onClose={onClose}
        onChanged={onChanged}
        onToast={onToast}
      />,
    );

    const restoreBtn = await screen.findByRole("button", { name: "Restore Playset" });
    fireEvent.click(restoreBtn);

    await waitFor(() => {
      expect(api.restoreCampaignSave).toHaveBeenCalledWith(
        campaign.campaign_dir,
        campaign.save_filename,
      );
      expect(onChanged).toHaveBeenCalledTimes(1);
      expect(onClose).toHaveBeenCalledTimes(1);
      expect(onToast).toHaveBeenCalledWith(
        "ok",
        expect.stringContaining('Restored playset "UNE Main".'),
      );
      expect(onToast).toHaveBeenCalledWith(
        "ok",
        expect.stringContaining("Moved Patch A below Base B (linked)"),
      );
    });
  });

  it("Restore Playset stays enabled under blocked_apply and handles failure by calling onChanged, reloading, showing error, and re-enabling", async () => {
    const campaign = makeCampaign();
    const onClose = vi.fn();
    const onChanged = vi.fn().mockResolvedValue(undefined);
    const onToast = vi.fn();

    vi.mocked(api.listCampaignSaves)
      .mockResolvedValueOnce({ campaigns: [campaign], warnings: [] })
      .mockResolvedValueOnce({ campaigns: [campaign], warnings: [] });
    vi.mocked(api.restoreCampaignSave).mockRejectedValueOnce(
      new ApiError(500, "Could not enforce links"),
    );

    render(
      <CampaignResumeModal
        open={true}
        paradoxStatus={BLOCKED}
        onClose={onClose}
        onChanged={onChanged}
        onToast={onToast}
      />,
    );

    const restoreBtn = await screen.findByRole("button", { name: "Restore Playset" });
    const resumeBtn = screen.getByRole("button", { name: /Restore & Launch/i });
    expect(restoreBtn).not.toBeDisabled();
    expect(resumeBtn).toBeDisabled();

    fireEvent.click(restoreBtn);

    expect(await screen.findByText("Could not enforce links")).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledTimes(1);
    expect(api.listCampaignSaves).toHaveBeenCalledTimes(2);
    expect(onClose).not.toHaveBeenCalled();
    expect(restoreBtn).not.toBeDisabled();
  });

  it("Restore & Launch success calls API, onChanged once, onClose, and toast with playset name", async () => {
    const campaign = makeCampaign();
    const onClose = vi.fn();
    const onChanged = vi.fn().mockResolvedValue(undefined);
    const onToast = vi.fn();

    vi.mocked(api.listCampaignSaves).mockResolvedValueOnce({
      campaigns: [campaign],
      warnings: [],
    });
    vi.mocked(api.resumeCampaignSave).mockResolvedValueOnce(
      makeResumeResponse({ active_playset_name: "UNE Main" }),
    );

    render(
      <CampaignResumeModal
        open={true}
        paradoxStatus={NOT_BLOCKED}
        onClose={onClose}
        onChanged={onChanged}
        onToast={onToast}
      />,
    );

    const resumeBtn = await screen.findByRole("button", { name: /Restore & Launch/i });
    fireEvent.click(resumeBtn);

    await waitFor(() => {
      expect(api.resumeCampaignSave).toHaveBeenCalledWith(
        campaign.campaign_dir,
        campaign.save_filename,
      );
      expect(onChanged).toHaveBeenCalledTimes(1);
      expect(onClose).toHaveBeenCalledTimes(1);
      expect(onToast).toHaveBeenCalledWith(
        "ok",
        expect.stringContaining('Launched "United Nations of Earth" with playset "UNE Main".'),
      );
    });
  });

  it.each([
    {
      label: "mod_count === 0",
      overrides: { mod_count: 0 },
      expectedSnippet: /0 mods/i,
    },
    {
      label: "missing_mod_names",
      overrides: { missing_mod_names: ["Missing Mod X"] },
      expectedSnippet: /Missing Mod X/,
    },
    {
      label: "ambiguous_mod_names",
      overrides: { ambiguous_mod_names: ["Ambiguous Mod Y"] },
      expectedSnippet: /Ambiguous Mod Y/,
    },
  ])(
    "Restore & Launch confirm gate aborts on cancel and calls API on accept ($label)",
    async ({ overrides, expectedSnippet }) => {
      const campaign = makeCampaign(overrides);
      const confirmSpy = vi.spyOn(window, "confirm");
      vi.mocked(api.listCampaignSaves).mockResolvedValueOnce({
        campaigns: [campaign],
        warnings: [],
      });
      vi.mocked(api.resumeCampaignSave).mockResolvedValueOnce(makeResumeResponse());

      render(
        <CampaignResumeModal
          open={true}
          paradoxStatus={NOT_BLOCKED}
          onClose={vi.fn()}
          onChanged={vi.fn().mockResolvedValue(undefined)}
          onToast={vi.fn()}
        />,
      );

      const resumeBtn = await screen.findByRole("button", { name: /Restore & Launch/i });

      // Cancel aborts
      confirmSpy.mockReturnValueOnce(false);
      fireEvent.click(resumeBtn);
      expect(confirmSpy).toHaveBeenCalledTimes(1);
      expect(confirmSpy.mock.calls[0][0]).toMatch(expectedSnippet);
      expect(api.resumeCampaignSave).not.toHaveBeenCalled();

      // Accept calls API with exact campaign_dir and save_filename
      confirmSpy.mockReturnValueOnce(true);
      fireEvent.click(resumeBtn);
      await waitFor(() => {
        expect(api.resumeCampaignSave).toHaveBeenCalledWith(
          campaign.campaign_dir,
          campaign.save_filename,
        );
      });
    },
  );

  it("Restore & Launch partial failure calls onChanged and reload, keeping modal open with error banner", async () => {
    const campaign = makeCampaign();
    const onClose = vi.fn();
    const onChanged = vi.fn().mockResolvedValue(undefined);

    vi.mocked(api.listCampaignSaves)
      .mockResolvedValueOnce({ campaigns: [campaign], warnings: [] })
      .mockResolvedValueOnce({ campaigns: [campaign], warnings: [] });
    vi.mocked(api.resumeCampaignSave).mockRejectedValueOnce(
      new ApiError(500, "Launcher apply succeeded, launch failed"),
    );

    render(
      <CampaignResumeModal
        open={true}
        paradoxStatus={NOT_BLOCKED}
        onClose={onClose}
        onChanged={onChanged}
        onToast={vi.fn()}
      />,
    );

    const resumeBtn = await screen.findByRole("button", { name: /Restore & Launch/i });
    fireEvent.click(resumeBtn);

    expect(
      await screen.findByText("Launcher apply succeeded, launch failed"),
    ).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledTimes(1);
    expect(api.listCampaignSaves).toHaveBeenCalledTimes(2);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("locks both footer buttons and ignores Escape while an action is in flight", async () => {
    const campaign = makeCampaign();
    const onClose = vi.fn();
    let resolveRestore: (res: RestoreCampaignResponse) => void = () => {};

    vi.mocked(api.listCampaignSaves).mockResolvedValueOnce({
      campaigns: [campaign],
      warnings: [],
    });
    vi.mocked(api.restoreCampaignSave).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveRestore = resolve;
        }),
    );

    render(
      <CampaignResumeModal
        open={true}
        paradoxStatus={NOT_BLOCKED}
        onClose={onClose}
        onChanged={vi.fn().mockResolvedValue(undefined)}
        onToast={vi.fn()}
      />,
    );

    const restoreBtn = await screen.findByRole("button", { name: "Restore Playset" });
    const resumeBtn = screen.getByRole("button", { name: /Restore & Launch/i });

    fireEvent.click(restoreBtn);

    await waitFor(() => {
      expect(restoreBtn).toBeDisabled();
      expect(resumeBtn).toBeDisabled();
    });

    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();

    resolveRestore(makeRestoreResponse());
    await waitFor(() => {
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });
});
