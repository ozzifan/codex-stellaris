import { StrictMode } from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import type { ModSummary, PlaysetDetail, PlaysetItemDto, PlaysetSummary } from "../api/types";
import { PlaysetCompareModal } from "../components/PlaysetCompareModal";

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
      getPlayset: vi.fn(),
      listPlaysetSnapshots: vi.fn(),
      createPlayset: vi.fn(),
      comparePlaysets: vi.fn(),
    },
  };
});

function mkMod(registry_id: string, name: string): ModSummary {
  return {
    registry_id,
    name,
    supported_version: "4.6.*",
    version_status: "compatible",
    remote_file_id: null,
    tags: [],
    picture: null,
    version: "1.0",
    path: `/mods/${registry_id}`,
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
}

function modItem(registry_id: string, enabled = true, note = ""): PlaysetItemDto {
  return {
    type: "mod",
    registry_id,
    enabled,
    note,
    id: null,
    title: null,
    collapsed: false,
    color: null,
  };
}

function sepItem(id: string, title: string, color = "cyan"): PlaysetItemDto {
  return {
    type: "separator",
    registry_id: null,
    enabled: true,
    note: "",
    id,
    title,
    collapsed: false,
    color,
  };
}

const INSTALLED_MODS: ModSummary[] = [
  mkMod("mod_core", "Core Framework"),
  mkMod("mod_ui", "UI Overhaul"),
  mkMod("mod_ships", "Shipset Alpha"),
  mkMod("mod_events", "Extra Events"),
  mkMod("mod_music", "Epic Music"),
  mkMod("codex_patch_main", "Codex Main Patch"),
];

const PLAYSETS: PlaysetSummary[] = [
  {
    slug: "active",
    name: "My Curated",
    source: "manual",
    updated_at: "2026-12-19T12:00:00Z",
    mod_count: 4,
    enabled_count: 4,
  },
  {
    slug: "empty_stub",
    name: "Empty Stub",
    source: "manual",
    updated_at: "2026-12-19T13:00:00Z",
    mod_count: 0,
    enabled_count: 0,
  },
  {
    slug: "older_ref",
    name: "Older Ref",
    source: "manual",
    updated_at: "2026-12-10T00:00:00Z",
    mod_count: 2,
    enabled_count: 2,
  },
  {
    slug: "workshop_ref",
    name: "Workshop Collection",
    source: "collection",
    updated_at: "2026-12-18T10:00:00Z",
    mod_count: 6,
    enabled_count: 5,
  },
];

function getRightModOrder(): string[] {
  const rows = screen.queryAllByTestId(/^right-mod-row-/);
  return rows.map((el) => el.getAttribute("data-testid")!.replace("right-mod-row-", ""));
}

// JSDOM lacks DragEvent (where browsers subclass MouseEvent), so ensure clientY propagates in drag/drop tests.
if (typeof window !== "undefined" && !("DragEvent" in window)) {
  (window as unknown as { DragEvent: typeof MouseEvent }).DragEvent = MouseEvent;
}

describe("PlaysetCompareModal — Side-by-Side Staging Builder", () => {
  const PLAYSET_DETAILS: Record<string, PlaysetDetail> = {
    active: {
      slug: "active",
      name: "My Curated",
      source: "manual",
      updated_at: "2026-12-19T12:00:00Z",
      items: [
        sepItem("sep-core", "Core Section"),
        modItem("mod_ships", true, "keep-note"),
        modItem("mod_core", true),
        sepItem("sep-extra", "Extras Section"),
        modItem("codex_patch_main", true),
      ],
    },
    workshop_ref: {
      slug: "workshop_ref",
      name: "Workshop Collection",
      source: "collection",
      updated_at: "2026-12-18T10:00:00Z",
      items: [
        sepItem("sep-left-1", "Reference Core"),
        modItem("mod_core", true),
        modItem("mod_ui", false, "left-disabled"),
        modItem("mod_ships", true),
        modItem("mod_events", true),
        modItem("ugc_999999.mod", true),
        sepItem("sep-left-2", "Reference Audio"),
        modItem("mod_music", true),
      ],
    },
    older_ref: {
      slug: "older_ref",
      name: "Older Ref",
      source: "manual",
      updated_at: "2026-12-10T00:00:00Z",
      items: [modItem("mod_music", true), modItem("mod_core", true)],
    },
    empty_stub: {
      slug: "empty_stub",
      name: "Empty Stub",
      source: "manual",
      updated_at: "2026-12-19T13:00:00Z",
      items: [],
    },
  };

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.listPlaysetSnapshots).mockImplementation(async (slug: string) => ({
      slug,
      snapshots: [],
    }));
    vi.mocked(api.getPlayset).mockImplementation(async (slug: string) => {
      const found = PLAYSET_DETAILS[slug];
      if (!found) throw new Error(`Unknown slug: ${slug}`);
      return structuredClone(found);
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("picks newest non-empty non-active playset as smart default Left source, skipping 0-mod playsets", async () => {
    render(
      <PlaysetCompareModal
        open={true}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={INSTALLED_MODS}
        onClose={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByLabelText("Right playset")).toHaveValue("active");
      expect(screen.getByLabelText("Left playset")).toHaveValue("workshop_ref");
    });

    expect(await screen.findByTestId("left-mod-row-mod_ui")).toBeInTheDocument();
    expect(await screen.findByTestId("right-mod-row-mod_core")).toBeInTheDocument();
  });

  it("badges Not Installed Left rows, excludes them from Select Visible and Select Section, and warns when manually staged", async () => {
    render(
      <PlaysetCompareModal
        open={true}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={INSTALLED_MODS}
        onClose={vi.fn()}
      />,
    );

    const ghostRow = await screen.findByTestId("left-mod-row-ugc_999999.mod");
    expect(within(ghostRow).getByText("Not Installed")).toBeInTheDocument();

    const ghostCheckbox = within(ghostRow).getByRole("checkbox");
    expect(ghostCheckbox).not.toBeChecked();

    // Select Section on "Reference Core" skips ugc_999999.mod
    fireEvent.click(screen.getByRole("button", { name: /Select section Reference Core/i }));
    expect(ghostCheckbox).not.toBeChecked();
    expect(
      within(screen.getByTestId("left-mod-row-mod_ui")).getByRole("checkbox"),
    ).toBeChecked();

    // Clear and test Select Visible also skips Not Installed
    fireEvent.click(screen.getByRole("button", { name: /^Clear$/i }));
    fireEvent.click(screen.getByLabelText("Select visible left mods"));
    expect(ghostCheckbox).not.toBeChecked();
    expect(
      within(screen.getByTestId("left-mod-row-mod_music")).getByRole("checkbox"),
    ).toBeChecked();

    // Manually stage the Not Installed row -> footer shows "1 not installed" warning
    fireEvent.click(within(ghostRow).getByRole("button", { name: /\+ Stage/i }));
    expect(await screen.findByText(/1 not installed/i)).toBeInTheDocument();
    expect(
      within(screen.getByTestId("right-mod-row-ugc_999999.mod")).getByText("Not Installed"),
    ).toBeInTheDocument();
  });

  it("supports Shift+Click multi-select and cross-pane drag-and-drop preserving Left order without duplicates (even while Right is filtered)", async () => {
    render(
      <PlaysetCompareModal
        open={true}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={INSTALLED_MODS}
        onClose={vi.fn()}
      />,
    );

    // Wait for hydration; initial Right order is: mod_ships, mod_core, codex_patch_main
    await screen.findByTestId("left-mod-row-mod_events");
    expect(getRightModOrder()).toEqual(["mod_ships", "mod_core", "codex_patch_main"]);

    // Click mod_events (#4 on Left) first, then Shift+Click mod_ui (#2 on Left)
    // Range covers mod_ui (#2), mod_ships (#3, already on Right), mod_events (#4)
    const eventsCb = within(screen.getByTestId("left-mod-row-mod_events")).getByRole("checkbox");
    const uiCb = within(screen.getByTestId("left-mod-row-mod_ui")).getByRole("checkbox");
    fireEvent.click(eventsCb);
    fireEvent.click(uiCb, { shiftKey: true });

    expect(uiCb).toBeChecked();
    expect(
      within(screen.getByTestId("left-mod-row-mod_ships")).getByRole("checkbox"),
    ).toBeChecked();
    expect(eventsCb).toBeChecked();

    // Filter Right pane by search text "Core Framework" so only mod_core is visible
    fireEvent.change(screen.getByLabelText("Search staged target playset"), {
      target: { value: "Core Framework" },
    });
    expect(screen.queryByTestId("right-mod-row-mod_ships")).not.toBeInTheDocument();
    const rightCoreRow = screen.getByTestId("right-mod-row-mod_core");

    // Mock bottom-half drop ("after" mod_core)
    vi.spyOn(rightCoreRow, "getBoundingClientRect").mockReturnValue({
      x: 0,
      y: 100,
      top: 100,
      bottom: 140,
      left: 0,
      right: 400,
      width: 400,
      height: 40,
      toJSON: () => ({}),
    });

    const leftEventsRow = screen.getByTestId("left-mod-row-mod_events");
    fireEvent.dragStart(leftEventsRow);
    fireEvent.dragOver(rightCoreRow, { clientY: 135 });
    fireEvent.drop(rightCoreRow, { clientY: 135 });
    fireEvent.dragEnd(leftEventsRow);

    // Clear Right search filter and verify exact staged order:
    // mod_core stays first, followed by [mod_ui (disabled from Left), mod_ships (repositioned, no duplicate), mod_events], then codex_patch_main
    fireEvent.change(screen.getByLabelText("Search staged target playset"), {
      target: { value: "" },
    });

    expect(getRightModOrder()).toEqual([
      "mod_core",
      "mod_ui",
      "mod_ships",
      "mod_events",
      "codex_patch_main",
    ]);

    // mod_ui carried over Left's disabled flag
    expect(
      within(screen.getByTestId("right-mod-row-mod_ui")).getByRole("button", {
        name: /Toggle UI Overhaul enabled/i,
      }),
    ).toHaveTextContent("disabled");

    // Also test dropping mod_music while Right is filtered to Changed
    fireEvent.click(screen.getByRole("button", { name: /^Changed \(/i }));
    const rightUiRow = screen.getByTestId("right-mod-row-mod_ui");
    const leftMusicRow = screen.getByTestId("left-mod-row-mod_music");
    fireEvent.dragStart(leftMusicRow);
    fireEvent.dragOver(rightUiRow, { clientY: 0 });
    fireEvent.drop(rightUiRow, { clientY: 0 });
    fireEvent.dragEnd(leftMusicRow);

    fireEvent.click(
      within(screen.getByTestId("compare-target-pane")).getByRole("button", { name: /^All \(/i }),
    );
    expect(getRightModOrder()).toEqual([
      "mod_core",
      "mod_music",
      "mod_ui",
      "mod_ships",
      "mod_events",
      "codex_patch_main",
    ]);
  });

  it("handles Stage Missing (M) ->, per-row + Stage (neighbor & pinned Target section), and Align -> on Order Differs rows", async () => {
    render(
      <PlaysetCompareModal
        open={true}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={INSTALLED_MODS}
        onClose={vi.fn()}
      />,
    );

    await screen.findByTestId("left-mod-row-mod_ships");
    // Initial Right: [sep-core, mod_ships, mod_core, sep-extra, codex_patch_main]
    // On Left: mod_core is #1, mod_ships is #3 -> one is Order Differs with Align ->
    const alignButtons = screen.getAllByRole("button", { name: /^Align /i });
    expect(alignButtons.length).toBeGreaterThan(0);
    fireEvent.click(alignButtons[0]);

    // After Align ->, mod_core precedes mod_ships!
    expect(getRightModOrder()).toEqual(["mod_core", "mod_ships", "codex_patch_main"]);

    // Click + Stage on mod_ui (whose preceding shared Left neighbor is mod_core) -> inserts right after mod_core!
    fireEvent.click(
      within(screen.getByTestId("left-mod-row-mod_ui")).getByRole("button", { name: /Stage UI Overhaul/i }),
    );
    expect(getRightModOrder()).toEqual(["mod_core", "mod_ui", "mod_ships", "codex_patch_main"]);

    // Pin "Core Section" as Target, then select mod_core (shared) + mod_events (missing) + mod_music (missing)
    // Stage Missing (2) -> ignores shared mod_core and appends mod_events + mod_music at end of Core Section (before sep-extra / codex_patch_main)
    fireEvent.click(screen.getByRole("button", { name: /Pin section Core Section as staging target/i }));
    fireEvent.click(within(screen.getByTestId("left-mod-row-mod_core")).getByRole("checkbox"));
    fireEvent.click(within(screen.getByTestId("left-mod-row-mod_events")).getByRole("checkbox"));
    fireEvent.click(within(screen.getByTestId("left-mod-row-mod_music")).getByRole("checkbox"));

    const stageMissingBtn = screen.getByRole("button", { name: /Stage Missing \(2\)/i });
    fireEvent.click(stageMissingBtn);

    expect(getRightModOrder()).toEqual([
      "mod_core",
      "mod_ui",
      "mod_ships",
      "mod_events",
      "mod_music",
      "codex_patch_main",
    ]);
  });

  it("moves staged mods and sections with the move buttons (SC-610)", async () => {
    render(
      <PlaysetCompareModal
        open={true}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={INSTALLED_MODS}
        onClose={vi.fn()}
      />,
    );
    await screen.findByTestId("right-mod-row-mod_core");
    const move = (name: string) => screen.getByRole("button", { name });
    expect(move("Move section Core Section up")).toBeDisabled();
    expect(getRightModOrder().slice(0, 2)).toEqual(["mod_ships", "mod_core"]);

    fireEvent.click(move("Move Core Framework up"));
    expect(getRightModOrder().slice(0, 2)).toEqual(["mod_core", "mod_ships"]);
    fireEvent.click(move("Move Core Framework down"));
    expect(getRightModOrder().slice(0, 2)).toEqual(["mod_ships", "mod_core"]);

    fireEvent.click(move("Move section Core Section down"));
    expect(move("Move section Core Section up")).toBeEnabled();
    expect(move("Move Shipset Alpha up")).toBeDisabled();
  });

  it("supports inline Right toggle, remove, Undo/Reset, preserves staged Right on Left switch, guards dirty close/swap/Right switch, and ignores stale Left getPlayset", async () => {
    const confirmSpy = vi.spyOn(window, "confirm");
    const onClose = vi.fn();

    render(
      <PlaysetCompareModal
        open={true}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={INSTALLED_MODS}
        onClose={onClose}
      />,
    );

    await screen.findByTestId("right-mod-row-mod_core");

    // 1. Toggle mod_core disabled on Right
    const toggleBtn = within(screen.getByTestId("right-mod-row-mod_core")).getByRole("button", {
      name: /Toggle Core Framework enabled/i,
    });
    fireEvent.click(toggleBtn);
    expect(toggleBtn).toHaveTextContent("disabled");

    // 2. Remove mod_ships from Right
    fireEvent.click(
      within(screen.getByTestId("right-mod-row-mod_ships")).getByRole("button", {
        name: /Remove Shipset Alpha from stage/i,
      }),
    );
    expect(getRightModOrder()).toEqual(["mod_core", "codex_patch_main"]);

    // 3. Undo restores mod_ships
    fireEvent.click(screen.getByRole("button", { name: /Undo staged change/i }));
    expect(getRightModOrder()).toEqual(["mod_ships", "mod_core", "codex_patch_main"]);

    // 4. Stage mod_ui from Left, then switch Left playset rapidly (testing out-of-order promise resolution + preservation of stagedRightItems)
    fireEvent.click(
      within(screen.getByTestId("left-mod-row-mod_ui")).getByRole("button", {
        name: /Stage UI Overhaul/i,
      }),
    );
    expect(getRightModOrder()).toEqual(["mod_ships", "mod_core", "mod_ui", "codex_patch_main"]);

    let resolveSlowEmpty!: (val: PlaysetDetail) => void;
    const slowEmptyPromise = new Promise<PlaysetDetail>((res) => {
      resolveSlowEmpty = res;
    });

    vi.mocked(api.getPlayset).mockImplementation((slug: string) => {
      if (slug === "empty_stub") return slowEmptyPromise;
      return Promise.resolve(structuredClone(PLAYSET_DETAILS[slug]));
    });

    // Rapidly switch Left: empty_stub (slow) -> older_ref (fast)
    fireEvent.change(screen.getByLabelText("Left playset"), { target: { value: "empty_stub" } });
    fireEvent.change(screen.getByLabelText("Left playset"), { target: { value: "older_ref" } });

    expect(await screen.findByTestId("left-mod-row-mod_music")).toBeInTheDocument();

    // Now resolve the stale empty_stub response; Left must STILL render older_ref's mod_music!
    resolveSlowEmpty(structuredClone(PLAYSET_DETAILS.empty_stub));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.getByTestId("left-mod-row-mod_music")).toBeInTheDocument();

    // And stagedRightItems was preserved without any confirm prompt!
    expect(confirmSpy).not.toHaveBeenCalled();
    expect(getRightModOrder()).toEqual(["mod_ships", "mod_core", "mod_ui", "codex_patch_main"]);

    // 5. Dirty guards on Close, Swap Sides, and Right playset change when user cancels confirm
    confirmSpy.mockReturnValue(false);
    fireEvent.click(screen.getByLabelText("Close compare modal"));
    expect(confirmSpy).toHaveBeenCalledWith("Discard unsaved staged playset changes?");
    expect(onClose).not.toHaveBeenCalled();

    confirmSpy.mockClear();
    fireEvent.click(screen.getByRole("button", { name: /Swap Sides/i }));
    expect(confirmSpy).toHaveBeenCalledWith("Discard unsaved staged playset changes?");
    expect(screen.getByLabelText("Right playset")).toHaveValue("active");

    confirmSpy.mockClear();
    fireEvent.change(screen.getByLabelText("Right playset"), { target: { value: "older_ref" } });
    expect(confirmSpy).toHaveBeenCalledWith("Discard unsaved staged playset changes?");
    expect(screen.getByLabelText("Right playset")).toHaveValue("active");

    // 6. Reset restores Right baseline cleanly so close no longer prompts
    confirmSpy.mockClear();
    fireEvent.click(screen.getByRole("button", { name: /Reset staged changes/i }));
    expect(getRightModOrder()).toEqual(["mod_ships", "mod_core", "codex_patch_main"]);

    fireEvent.click(screen.getByLabelText("Close compare modal"));
    expect(confirmSpy).not.toHaveBeenCalled();
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("disables Create & Load Playset when clean or 0 mods remain, and creates + activates staged playset without dirty confirm", async () => {
    const confirmSpy = vi.spyOn(window, "confirm");
    const onClose = vi.fn();
    const onActivatedPlayset = vi.fn();

    render(
      <PlaysetCompareModal
        open={true}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={INSTALLED_MODS}
        onActivatedPlayset={onActivatedPlayset}
        onClose={onClose}
      />,
    );

    await screen.findByTestId("right-mod-row-mod_core");
    const submitBtn = screen.getByRole("button", { name: /Create & Load Playset/i });

    // Disabled initially when clean on Current State
    expect(submitBtn).toBeDisabled();
    expect(screen.getByLabelText("New playset name")).toHaveValue("My Curated (Merged)");

    // Remove all 3 mods on Right -> dirty, 0 mods remain -> still disabled!
    for (const name of ["Shipset Alpha", "Core Framework", "Codex Main Patch"]) {
      fireEvent.click(screen.getByRole("button", { name: new RegExp(`Remove ${name} from stage`, "i") }));
    }
    expect(getRightModOrder()).toEqual([]);
    expect(submitBtn).toBeDisabled();

    // Reset, then stage mod_music (preceded on Left by shared mod_ships -> inserts right after mod_ships!) -> enabled!
    fireEvent.click(screen.getByRole("button", { name: /Reset staged changes/i }));
    fireEvent.click(
      within(screen.getByTestId("left-mod-row-mod_music")).getByRole("button", {
        name: /Stage Epic Music/i,
      }),
    );
    expect(submitBtn).not.toBeDisabled();

    fireEvent.change(screen.getByLabelText("New playset name"), {
      target: { value: "My Curated v2" },
    });

    vi.mocked(api.createPlayset).mockResolvedValue({
      slug: "my-curated-v2",
      name: "My Curated v2",
      source: "merge:active",
      updated_at: "2026-12-19T14:00:00Z",
      items: [],
      activated: true,
    });

    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(api.createPlayset).toHaveBeenCalledTimes(1);
    });

    const callArg = vi.mocked(api.createPlayset).mock.calls[0][0];
    expect(callArg.name).toBe("My Curated v2");
    expect(callArg.clone_from).toBe("active");
    expect(callArg.activate).toBe(true);
    expect(
      callArg.items?.filter((i) => i.type === "mod").map((i) => i.registry_id),
    ).toEqual(["mod_ships", "mod_music", "mod_core", "codex_patch_main"]);

    expect(onActivatedPlayset).toHaveBeenCalledTimes(1);
    expect(confirmSpy).not.toHaveBeenCalled();
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("supports section-separator drop, internal separator drag-reorder, Ctrl+Z undo (outside inputs), and confirmed Swap Sides", async () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);

    render(
      <PlaysetCompareModal
        open={true}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={INSTALLED_MODS}
        onClose={vi.fn()}
      />,
    );

    await screen.findByTestId("right-sep-row-sep-core");

    // 1. Drop mod_events from Left onto Right's "Core Section" separator -> appends at end of Core Section
    const leftEventsRow = screen.getByTestId("left-mod-row-mod_events");
    const coreSepRow = screen.getByTestId("right-sep-row-sep-core");
    fireEvent.dragStart(leftEventsRow);
    fireEvent.dragOver(coreSepRow);
    expect(within(coreSepRow).getByText(/Drop at end of/i)).toBeInTheDocument();
    fireEvent.drop(coreSepRow);
    fireEvent.dragEnd(leftEventsRow);

    expect(getRightModOrder()).toEqual(["mod_ships", "mod_core", "mod_events", "codex_patch_main"]);

    // 2. Ctrl+Z while focused inside New Playset Name <input> does NOT trigger stage undo
    const nameInput = screen.getByLabelText("New playset name");
    nameInput.focus();
    fireEvent.keyDown(window, { key: "z", ctrlKey: true });
    expect(getRightModOrder()).toEqual(["mod_ships", "mod_core", "mod_events", "codex_patch_main"]);

    // 3. Blur input -> Ctrl+Z DOES undo staged mod_events!
    nameInput.blur();
    fireEvent.keyDown(window, { key: "z", ctrlKey: true });
    expect(getRightModOrder()).toEqual(["mod_ships", "mod_core", "codex_patch_main"]);

    // 4. Internal separator drag-reorder on Right ("Extras Section" dragged before "Core Section")
    const extraSepRow = screen.getByTestId("right-sep-row-sep-extra");
    fireEvent.dragStart(extraSepRow);
    fireEvent.dragOver(coreSepRow, { clientY: 0 });
    fireEvent.drop(coreSepRow, { clientY: 0 });
    fireEvent.dragEnd(extraSepRow);

    const sepOrder = screen
      .getAllByTestId(/^right-sep-row-/)
      .map((el) => el.getAttribute("data-testid"));
    expect(sepOrder).toEqual(["right-sep-row-sep-extra", "right-sep-row-sep-core"]);

    // 5. Confirmed Swap Sides swaps Left <-> Right and refreshes default merged name
    fireEvent.click(screen.getByRole("button", { name: /Swap Sides/i }));
    expect(confirmSpy).toHaveBeenCalledWith("Discard unsaved staged playset changes?");
    await waitFor(() => {
      expect(screen.getByLabelText("Right playset")).toHaveValue("workshop_ref");
      expect(screen.getByLabelText("Left playset")).toHaveValue("active");
    });
    expect(screen.getByLabelText("New playset name")).toHaveValue("Workshop Collection (Merged)");
  });

  it("keeps Undo stack pure under React StrictMode, skips no-op drops, and disables Create & Load Playset while a new Right target is loading", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);

    render(
      <StrictMode>
        <PlaysetCompareModal
          open={true}
          currentSlug="active"
          playsets={PLAYSETS}
          mods={INSTALLED_MODS}
          onClose={vi.fn()}
        />
      </StrictMode>,
    );

    await screen.findByTestId("right-mod-row-mod_ships");

    // 1. Single edit inside <StrictMode> must push exactly 1 undo entry ("Undo (1)"), not 2
    fireEvent.click(
      within(screen.getByTestId("left-mod-row-mod_ui")).getByRole("button", {
        name: /Stage UI Overhaul/i,
      }),
    );
    const undoBtn = screen.getByRole("button", { name: /Undo staged change/i });
    expect(undoBtn).toHaveTextContent("Undo (1)");

    // 2. No-op drop on Right (dropping first mod "before" itself) must not push a duplicate undo snapshot
    const firstRightRow = screen.getByTestId("right-mod-row-mod_ships");
    fireEvent.dragStart(firstRightRow);
    fireEvent.dragOver(firstRightRow, { clientY: 0 });
    fireEvent.drop(firstRightRow, { clientY: 0 });
    fireEvent.dragEnd(firstRightRow);
    expect(undoBtn).toHaveTextContent("Undo (1)");

    // Clicking Undo under StrictMode restores baseline in one step and empties undoStack
    fireEvent.click(undoBtn);
    expect(undoBtn).toBeDisabled();
    expect(getRightModOrder()).toEqual(["mod_ships", "mod_core", "codex_patch_main"]);

    // Re-stage mod_ui so Right is dirty again before testing Right target switch
    fireEvent.click(
      within(screen.getByTestId("left-mod-row-mod_ui")).getByRole("button", {
        name: /Stage UI Overhaul/i,
      }),
    );
    expect(undoBtn).toHaveTextContent("Undo (1)");

    // 3. Switching Right target while dirty must immediately disable Create & Load Playset while new Right is loading
    const submitBtn = screen.getByRole("button", { name: /Create & Load Playset/i });
    expect(submitBtn).not.toBeDisabled();

    let resolveOlderRef!: (detail: PlaysetDetail) => void;
    const pendingOlderRef = new Promise<PlaysetDetail>((res) => {
      resolveOlderRef = res;
    });
    vi.mocked(api.getPlayset).mockImplementation((slug: string) => {
      if (slug === "older_ref") return pendingOlderRef;
      return Promise.resolve(structuredClone(PLAYSET_DETAILS[slug]));
    });

    fireEvent.change(screen.getByLabelText("Right playset"), {
      target: { value: "older_ref" },
    });

    // Must be disabled immediately while older_ref is still loading so stale items cannot be submitted
    expect(submitBtn).toBeDisabled();

    resolveOlderRef(structuredClone(PLAYSET_DETAILS.older_ref));
    await waitFor(() => {
      expect(getRightModOrder()).toEqual(["mod_music", "mod_core"]);
    });
    expect(submitBtn).toBeDisabled();

    // 4. Failed Right fetch sets rightError, clears items, and keeps Create & Load Playset disabled
    vi.mocked(api.getPlayset).mockImplementation((slug: string) => {
      if (slug === "active") return Promise.reject(new Error("boom"));
      return Promise.resolve(structuredClone(PLAYSET_DETAILS[slug]));
    });
    fireEvent.change(screen.getByLabelText("Right playset"), {
      target: { value: "active" },
    });
    expect(await screen.findByText(/Failed to load target playset/i)).toBeInTheDocument();
    expect(submitBtn).toBeDisabled();
  });

  it("Select Section under Only in Left or search filter selects only visible installed mods in that section and excludes hidden In Right mods", async () => {
    render(
      <PlaysetCompareModal
        open={true}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={INSTALLED_MODS}
        onClose={vi.fn()}
      />,
    );

    await screen.findByTestId("left-mod-row-mod_ui");

    // In "Reference Core": mod_core & mod_ships are shared with Right; mod_ui & mod_events are Only in Left; ugc_999999.mod is Not Installed
    const leftPane = screen.getByTestId("compare-source-pane");
    fireEvent.click(within(leftPane).getByRole("button", { name: /^Only in Left \(/i }));

    expect(screen.queryByTestId("left-mod-row-mod_core")).not.toBeInTheDocument();
    expect(screen.queryByTestId("left-mod-row-mod_ships")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Select section Reference Core/i }));
    expect(within(leftPane).getByText("2 selected")).toBeInTheDocument();
    expect(within(screen.getByTestId("left-mod-row-mod_ui")).getByRole("checkbox")).toBeChecked();
    expect(
      within(screen.getByTestId("left-mod-row-mod_events")).getByRole("checkbox"),
    ).toBeChecked();

    // Switching back to All must confirm hidden shared mods (mod_core, mod_ships) were NOT selected
    fireEvent.click(within(leftPane).getByRole("button", { name: /^All \(/i }));
    expect(
      within(screen.getByTestId("left-mod-row-mod_core")).getByRole("checkbox"),
    ).not.toBeChecked();
    expect(
      within(screen.getByTestId("left-mod-row-mod_ships")).getByRole("checkbox"),
    ).not.toBeChecked();

    // Search filter narrows Reference Core to "Extra Events" -> Select Section selects only mod_events
    fireEvent.click(within(leftPane).getByRole("button", { name: /^Clear$/i }));
    fireEvent.change(screen.getByLabelText("Search left playset"), {
      target: { value: "Extra Events" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Select section Reference Core/i }));
    expect(within(leftPane).getByText("1 selected")).toBeInTheDocument();
  });

  it("re-runs loadRight cleanly when closed and re-opened with the same currentSlug, and preserves dirty staged edits when props refresh while open", async () => {
    const { rerender } = render(
      <PlaysetCompareModal
        open={true}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={INSTALLED_MODS}
        onClose={vi.fn()}
      />,
    );

    await screen.findByTestId("right-mod-row-mod_core");

    // Stage mod_ui so Right has dirty staged edits
    fireEvent.click(
      within(screen.getByTestId("left-mod-row-mod_ui")).getByRole("button", {
        name: /Stage UI Overhaul/i,
      }),
    );
    expect(getRightModOrder()).toEqual(["mod_ships", "mod_core", "mod_ui", "codex_patch_main"]);

    // (b) Re-render while open=true with refreshed playsets & updated currentSlug -> must NOT wipe dirty staged edits or freeze rightLoading
    const refreshedPlaysets = PLAYSETS.map((p) => ({ ...p, updated_at: "2026-12-19T15:00:00Z" }));
    rerender(
      <PlaysetCompareModal
        open={true}
        currentSlug="older_ref"
        playsets={refreshedPlaysets}
        mods={INSTALLED_MODS}
        onClose={vi.fn()}
      />,
    );
    expect(screen.queryByText("Loading target playset...")).not.toBeInTheDocument();
    expect(getRightModOrder()).toEqual(["mod_ships", "mod_core", "mod_ui", "codex_patch_main"]);

    // (a) Close modal (open=false), update backend active playset items, and re-open with same currentSlug="active"
    rerender(
      <PlaysetCompareModal
        open={false}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={INSTALLED_MODS}
        onClose={vi.fn()}
      />,
    );

    vi.mocked(api.getPlayset).mockImplementation(async (slug: string) => {
      if (slug === "active") {
        return {
          ...structuredClone(PLAYSET_DETAILS.active),
          items: [
            sepItem("sep-core", "Core Section"),
            modItem("mod_ships", true),
            modItem("mod_core", true),
            modItem("mod_music", true),
            modItem("codex_patch_main", true),
          ],
        };
      }
      return structuredClone(PLAYSET_DETAILS[slug]);
    });

    rerender(
      <PlaysetCompareModal
        open={true}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={INSTALLED_MODS}
        onClose={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.queryByText("Loading target playset...")).not.toBeInTheDocument();
      expect(getRightModOrder()).toEqual([
        "mod_ships",
        "mod_core",
        "mod_music",
        "codex_patch_main",
      ]);
    });
  });

  it("prunes rightSelectedIds on Undo and Reset and clears Right selection immediately on Swap Sides or Right target switch", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    vi.mocked(api.listPlaysetSnapshots).mockImplementation(async (slug: string) => ({
      slug,
      snapshots:
        slug === "older_ref"
          ? [
              {
                snapshot_id: "snap-1",
                slug: "older_ref",
                name: "Older Ref",
                created_at: "2026-12-10T01:00:00Z",
                reason: "manual",
                label: "Snap One",
                mod_count: 1,
                enabled_count: 1,
                items: [modItem("mod_core", true)],
              },
            ]
          : [],
    }));

    render(
      <PlaysetCompareModal
        open={true}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={INSTALLED_MODS}
        onClose={vi.fn()}
      />,
    );

    await screen.findByTestId("right-mod-row-mod_core");

    // Stage mod_ui, then select both mod_core (baseline) and mod_ui (newly added) on Right
    fireEvent.click(
      within(screen.getByTestId("left-mod-row-mod_ui")).getByRole("button", {
        name: /Stage UI Overhaul/i,
      }),
    );
    fireEvent.click(within(screen.getByTestId("right-mod-row-mod_core")).getByRole("checkbox"));
    fireEvent.click(within(screen.getByTestId("right-mod-row-mod_ui")).getByRole("checkbox"));
    expect(screen.getByRole("button", { name: "Remove Selected (2)" })).toBeInTheDocument();

    // Undo removes mod_ui -> Remove Selected count prunes to (1) (only mod_core remains)
    fireEvent.click(screen.getByRole("button", { name: /Undo staged change/i }));
    expect(screen.getByRole("button", { name: "Remove Selected (1)" })).toBeInTheDocument();

    // Re-stage mod_ui, select mod_ui again -> (2), then Reset -> prunes back to (1)
    fireEvent.click(
      within(screen.getByTestId("left-mod-row-mod_ui")).getByRole("button", {
        name: /Stage UI Overhaul/i,
      }),
    );
    fireEvent.click(within(screen.getByTestId("right-mod-row-mod_ui")).getByRole("checkbox"));
    expect(screen.getByRole("button", { name: "Remove Selected (2)" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Reset staged changes/i }));
    expect(screen.getByRole("button", { name: "Remove Selected (1)" })).toBeInTheDocument();

    // Pending load on Right switch immediately clears Remove Selected before fetch resolves
    let resolveOlder!: (val: PlaysetDetail) => void;
    vi.mocked(api.getPlayset).mockImplementation((slug: string) => {
      if (slug === "older_ref") {
        return new Promise<PlaysetDetail>((res) => {
          resolveOlder = res;
        });
      }
      return Promise.resolve(structuredClone(PLAYSET_DETAILS[slug]));
    });

    fireEvent.change(screen.getByLabelText("Right playset"), { target: { value: "older_ref" } });
    expect(screen.queryByRole("button", { name: /Remove Selected/i })).not.toBeInTheDocument();

    resolveOlder(structuredClone(PLAYSET_DETAILS.older_ref));
    await screen.findByTestId("right-mod-row-mod_music");

    // Select on Right, then change Right snapshot -> immediately clears Remove Selected
    fireEvent.click(within(screen.getByTestId("right-mod-row-mod_music")).getByRole("checkbox"));
    expect(screen.getByRole("button", { name: "Remove Selected (1)" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Right snapshot"), { target: { value: "snap-1" } });
    expect(screen.queryByRole("button", { name: /Remove Selected/i })).not.toBeInTheDocument();
    await screen.findByTestId("right-mod-row-mod_core");

    // Select on Right, then Swap Sides -> immediately clears Remove Selected
    fireEvent.click(within(screen.getByTestId("right-mod-row-mod_core")).getByRole("checkbox"));
    expect(screen.getByRole("button", { name: "Remove Selected (1)" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Swap Sides/i }));
    expect(screen.queryByRole("button", { name: /Remove Selected/i })).not.toBeInTheDocument();
  });

  it("exposes aria-pressed on Diff Summary tabs, mod-specific aria-label on Stage in Right, multi-drag count pills, and separator-over-separator insertion bars", async () => {
    render(
      <PlaysetCompareModal
        open={true}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={INSTALLED_MODS}
        onClose={vi.fn()}
      />,
    );

    await screen.findByTestId("left-mod-row-mod_ui");

    // 1. Multi-drag pill on Left (> 1 selected mods) appears during drag and clears on drop/dragEnd
    fireEvent.click(within(screen.getByTestId("left-mod-row-mod_ui")).getByRole("checkbox"));
    fireEvent.click(within(screen.getByTestId("left-mod-row-mod_events")).getByRole("checkbox"));
    const leftUiRow = screen.getByTestId("left-mod-row-mod_ui");
    fireEvent.dragStart(leftUiRow);
    expect(screen.getByText("Dragging 2 mods")).toBeInTheDocument();
    fireEvent.dragEnd(leftUiRow);
    expect(screen.queryByText("Dragging 2 mods")).not.toBeInTheDocument();

    // 2. Multi-drag pill on Right (> 1 selected mods) + separator-over-separator insertion bar (no "Drop at end of")
    fireEvent.click(within(screen.getByTestId("right-mod-row-mod_ships")).getByRole("checkbox"));
    fireEvent.click(within(screen.getByTestId("right-mod-row-mod_core")).getByRole("checkbox"));
    const rightShipsRow = screen.getByTestId("right-mod-row-mod_ships");
    fireEvent.dragStart(rightShipsRow);
    expect(screen.getByText("Dragging 2 mods")).toBeInTheDocument();
    fireEvent.dragEnd(rightShipsRow);
    expect(screen.queryByText("Dragging 2 mods")).not.toBeInTheDocument();

    const extraSepRow = screen.getByTestId("right-sep-row-sep-extra");
    const coreSepRow = screen.getByTestId("right-sep-row-sep-core");
    fireEvent.dragStart(extraSepRow);
    fireEvent.dragOver(coreSepRow, { clientY: 0 });
    expect(within(coreSepRow).queryByText(/Drop at end of/i)).not.toBeInTheDocument();
    expect(screen.getByTestId("right-sep-drop-before-sep-core")).toBeInTheDocument();
    fireEvent.dragEnd(extraSepRow);

    // 3. Diff Summary aria-pressed on tabs and mod-specific aria-label on Removed "+ Stage in Right"
    fireEvent.click(screen.getByRole("button", { name: /Diff Summary/i }));
    const summaryPane = await screen.findByTestId("compare-diff-summary");
    const movedTab = within(summaryPane).getByRole("button", { name: /^Moved/i });
    const removedTab = within(summaryPane).getByRole("button", { name: /^Removed/i });
    expect(movedTab).toHaveAttribute("aria-pressed", "true");
    expect(removedTab).toHaveAttribute("aria-pressed", "false");

    fireEvent.click(removedTab);
    expect(removedTab).toHaveAttribute("aria-pressed", "true");
    expect(movedTab).toHaveAttribute("aria-pressed", "false");

    const stageUiBtn = within(summaryPane).getByRole("button", {
      name: "Stage UI Overhaul in Right",
    });
    fireEvent.click(stageUiBtn);
    expect(
      within(summaryPane).queryByRole("button", { name: "Stage UI Overhaul in Right" }),
    ).not.toBeInTheDocument();
  });

  it("deselects placed mods after Left drop, Stage Missing, and Right drop so subsequent drags do not move earlier placements", async () => {
    render(
      <PlaysetCompareModal
        open={true}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={INSTALLED_MODS}
        onClose={vi.fn()}
      />,
    );

    await screen.findByTestId("left-mod-row-mod_ui");

    // 1. Filter Left to Only in Left, tick mod_ui & mod_events, drag before mod_core
    const sourcePane = screen.getByTestId("compare-source-pane");
    fireEvent.click(within(sourcePane).getByRole("button", { name: /^Only in Left/i }));

    fireEvent.click(within(screen.getByTestId("left-mod-row-mod_ui")).getByRole("checkbox"));
    fireEvent.click(within(screen.getByTestId("left-mod-row-mod_events")).getByRole("checkbox"));
    expect(within(sourcePane).getByText("2 selected")).toBeInTheDocument();

    const leftUiRow = screen.getByTestId("left-mod-row-mod_ui");
    const rightCoreRow = screen.getByTestId("right-mod-row-mod_core");
    fireEvent.dragStart(leftUiRow);
    fireEvent.dragOver(rightCoreRow, { clientY: 0 });
    fireEvent.drop(rightCoreRow, { clientY: 0 });
    fireEvent.dragEnd(leftUiRow);

    expect(getRightModOrder()).toEqual([
      "mod_ships",
      "mod_ui",
      "mod_events",
      "mod_core",
      "codex_patch_main",
    ]);
    // Placed mods are cleared from Left selection!
    expect(within(sourcePane).getByText("0 selected")).toBeInTheDocument();

    // 2. Tick mod_music and drag it before codex_patch_main: mod_ui and mod_events stay put!
    fireEvent.click(within(screen.getByTestId("left-mod-row-mod_music")).getByRole("checkbox"));
    expect(within(sourcePane).getByText("1 selected")).toBeInTheDocument();

    const leftMusicRow = screen.getByTestId("left-mod-row-mod_music");
    const rightPatchRow = screen.getByTestId("right-mod-row-codex_patch_main");
    fireEvent.dragStart(leftMusicRow);
    fireEvent.dragOver(rightPatchRow, { clientY: 0 });
    fireEvent.drop(rightPatchRow, { clientY: 0 });
    fireEvent.dragEnd(leftMusicRow);

    expect(getRightModOrder()).toEqual([
      "mod_ships",
      "mod_ui",
      "mod_events",
      "mod_core",
      "mod_music",
      "codex_patch_main",
    ]);
    expect(within(sourcePane).getByText("0 selected")).toBeInTheDocument();

    // 3. Right-pane drop also clears Right selection so a subsequent single drag does not re-move them
    fireEvent.click(within(screen.getByTestId("right-mod-row-mod_ui")).getByRole("checkbox"));
    fireEvent.click(within(screen.getByTestId("right-mod-row-mod_events")).getByRole("checkbox"));
    const rightUiRow = screen.getByTestId("right-mod-row-mod_ui");
    const rightShipsRow = screen.getByTestId("right-mod-row-mod_ships");
    fireEvent.dragStart(rightUiRow);
    fireEvent.dragOver(rightShipsRow, { clientY: 0 });
    fireEvent.drop(rightShipsRow, { clientY: 0 });
    fireEvent.dragEnd(rightUiRow);

    expect(getRightModOrder()).toEqual([
      "mod_ui",
      "mod_events",
      "mod_ships",
      "mod_core",
      "mod_music",
      "codex_patch_main",
    ]);
    expect(screen.queryByRole("button", { name: /Remove Selected/i })).not.toBeInTheDocument();
  });

  it("handles Ctrl+Z while a checkbox or dropdown is focused (skipping text inputs), locks edits while creating, and shows duplicate-name, sections-edited, and conflict badges", async () => {
    const modsWithConflicts = INSTALLED_MODS.map((m) =>
      m.registry_id === "mod_ui" ? { ...m, win_count: 2, loss_count: 1 } : m,
    );
    let resolveCreate!: (val: PlaysetDetail) => void;
    vi.mocked(api.createPlayset).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveCreate = resolve;
        }),
    );

    render(
      <PlaysetCompareModal
        open={true}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={modsWithConflicts}
        onClose={vi.fn()}
      />,
    );

    const leftUiRow = await screen.findByTestId("left-mod-row-mod_ui");
    // 10b: Left row renders conflict micro-badge when win_count + loss_count > 0
    expect(within(leftUiRow).getByText("3 conflicts")).toBeInTheDocument();

    // 10a: Removing only a section separator displays "sections edited" in footer
    fireEvent.click(screen.getByRole("button", { name: "Remove section Extras Section" }));
    expect(screen.getByText(/sections edited/i)).toBeInTheDocument();

    // 4a: Ctrl+Z while a checkbox is focused runs Undo
    const coreCheckbox = within(screen.getByTestId("left-mod-row-mod_core")).getByRole("checkbox");
    coreCheckbox.focus();
    fireEvent.keyDown(coreCheckbox, { key: "z", ctrlKey: true });
    expect(screen.getByTestId("right-sep-row-sep-extra")).toBeInTheDocument();

    // 4b: Stage a mod, focus Left playset <select>, press Ctrl+Z -> Undo runs
    fireEvent.click(screen.getByRole("button", { name: "+ Stage UI Overhaul" }));
    expect(screen.getByTestId("right-mod-row-mod_ui")).toBeInTheDocument();
    const leftSelect = screen.getByLabelText("Left playset");
    leftSelect.focus();
    fireEvent.keyDown(leftSelect, { key: "z", ctrlKey: true });
    expect(screen.queryByTestId("right-mod-row-mod_ui")).not.toBeInTheDocument();

    // 4c: Stage again, focus New Playset Name text input, press Ctrl+Z -> does NOT steal text undo
    fireEvent.click(screen.getByRole("button", { name: "+ Stage UI Overhaul" }));
    const nameInput = screen.getByLabelText("New playset name");
    nameInput.focus();
    fireEvent.keyDown(nameInput, { key: "z", ctrlKey: true });
    expect(screen.getByTestId("right-mod-row-mod_ui")).toBeInTheDocument();

    // 9: Entering an existing playset name shows duplicate-name warning
    fireEvent.change(nameInput, { target: { value: "Workshop Collection" } });
    expect(screen.getByText(/already exists/i)).toBeInTheDocument();
    fireEvent.change(nameInput, { target: { value: "My Curated (Merged)" } });
    expect(screen.queryByText(/already exists/i)).not.toBeInTheDocument();

    // 5 & 10c: Clicking Create & Load Playset locks pane mutations and shows minute-scale indexing notice
    fireEvent.click(screen.getByRole("button", { name: /Create & Load Playset/i }));
    expect(await screen.findByText(/Creating & indexing/i)).toBeInTheDocument();
    expect(screen.getByText(/take up to a minute/i)).toBeInTheDocument();

    // Attempt to remove mod_ui while creating -> ignored!
    fireEvent.click(screen.getByRole("button", { name: "Remove UI Overhaul from stage" }));
    expect(screen.getByTestId("right-mod-row-mod_ui")).toBeInTheDocument();

    resolveCreate({
      slug: "my-curated-merged",
      name: "My Curated (Merged)",
      source: "merge:active",
      updated_at: "2026-12-19T15:00:00Z",
      items: [],
    });
  });

  it("clears selection across all remaining placement paths (+ Stage, Stage Missing incl. shared selection, Align, Diff Summary Stage in Right) and skips Not Installed mods on Shift+Click", async () => {
    render(
      <PlaysetCompareModal
        open={true}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={INSTALLED_MODS}
        onClose={vi.fn()}
      />,
    );

    await screen.findByTestId("left-mod-row-mod_ui");
    const sourcePane = screen.getByTestId("compare-source-pane");

    // 1. Shift+Click from mod_events (#4) to mod_music (#6) skips Not Installed ugc_999999.mod (#5)
    fireEvent.click(within(screen.getByTestId("left-mod-row-mod_events")).getByRole("checkbox"));
    fireEvent.click(within(screen.getByTestId("left-mod-row-mod_music")).getByRole("checkbox"), {
      shiftKey: true,
    });
    expect(
      within(screen.getByTestId("left-mod-row-ugc_999999.mod")).getByRole("checkbox"),
    ).not.toBeChecked();
    expect(within(sourcePane).getByText("2 selected")).toBeInTheDocument();
    fireEvent.click(within(sourcePane).getByRole("button", { name: /^Clear$/i }));

    // 2. "+ Stage" on a checked Left row clears that mod from Left selection
    fireEvent.click(within(screen.getByTestId("left-mod-row-mod_ui")).getByRole("checkbox"));
    expect(within(sourcePane).getByText("1 selected")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "+ Stage UI Overhaul" }));
    expect(within(sourcePane).getByText("0 selected")).toBeInTheDocument();

    // 3. "Align ->" on a checked Order Differs row (mod_ships) clears that mod from Left selection
    fireEvent.click(within(screen.getByTestId("left-mod-row-mod_ships")).getByRole("checkbox"));
    expect(within(sourcePane).getByText("1 selected")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Align Shipset Alpha" }));
    expect(within(sourcePane).getByText("0 selected")).toBeInTheDocument();

    // 4. "Diff Summary -> + Stage in Right" on a checked Left row clears that mod from Left selection
    fireEvent.click(within(screen.getByTestId("left-mod-row-mod_events")).getByRole("checkbox"));
    expect(within(sourcePane).getByText("1 selected")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Diff Summary/i }));
    const summaryPane = await screen.findByTestId("compare-diff-summary");
    fireEvent.click(within(summaryPane).getByRole("button", { name: /^Removed/i }));
    fireEvent.click(
      within(summaryPane).getByRole("button", { name: "Stage Extra Events in Right" }),
    );
    fireEvent.click(screen.getByRole("button", { name: /Side-by-Side Builder/i }));
    expect(
      within(screen.getByTestId("compare-source-pane")).getByText("0 selected"),
    ).toBeInTheDocument();

    // 5. "Select Visible" under All (selects shared + remaining missing mod_music), then "Stage Missing"
    // clears the ENTIRE Left selection so shared mods do not stay invisibly selected for the next drag!
    fireEvent.click(screen.getByLabelText("Select visible left mods"));
    expect(
      within(screen.getByTestId("compare-source-pane")).getByText("5 selected"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Stage Missing \(1\)/i }));
    expect(
      within(screen.getByTestId("compare-source-pane")).getByText("0 selected"),
    ).toBeInTheDocument();
  });

  it("blocks staging while Right is loading or errored, keeps Right error visible across Left reloads, closes after create even if onActivatedPlayset throws, and notes snapshot triage inheritance", async () => {
    let rejectRight!: (err: Error) => void;
    vi.mocked(api.listPlaysetSnapshots).mockImplementation(async (slug) => ({
      slug,
      snapshots:
        slug === "active"
          ? [
              {
                snapshot_id: "snap-1",
                slug: "active",
                name: "My Curated",
                created_at: "2026-12-19T11:00:00Z",
                reason: "manual",
                label: "Checkpoint 1",
                mod_count: 3,
                enabled_count: 3,
                items: PLAYSET_DETAILS.active.items,
              },
            ]
          : [],
    }));

    const onClose = vi.fn();
    render(
      <PlaysetCompareModal
        open={true}
        currentSlug="active"
        playsets={PLAYSETS}
        mods={INSTALLED_MODS}
        onActivatedPlayset={() => {
          throw new Error("post-create refresh hiccup");
        }}
        onClose={onClose}
      />,
    );

    await screen.findByTestId("left-mod-row-mod_ui");

    // 1. Selecting a Right snapshot displays the triage inheritance note (Minor #12)
    const rightSnapSelect = screen.getByLabelText("Right snapshot");
    await waitFor(() => {
      expect(within(rightSnapSelect).getByText(/Checkpoint 1/i)).toBeInTheDocument();
    });
    fireEvent.change(rightSnapSelect, { target: { value: "snap-1" } });
    expect(
      await screen.findByText(/Triage choices inherit from current playset/i),
    ).toBeInTheDocument();

    // 2. Duplicate name warning explicitly explains launcher overwrite (Minor #11)
    const nameInput = screen.getByLabelText("New playset name");
    fireEvent.change(nameInput, { target: { value: "Workshop Collection" } });
    expect(screen.getByText(/overwrite that launcher playset/i)).toBeInTheDocument();
    fireEvent.change(nameInput, { target: { value: "My Curated (Merged)" } });

    // 3. Switch Right playset to a deferred failing promise: while loading AND after error,
    // "+ Stage" button is disabled so staging edits cannot be silently lost (Should Fix #3),
    // and changing Left playset does NOT erase the visible Right error banner (Minor #6)!
    vi.mocked(api.getPlayset).mockImplementation((slug) => {
      if (slug === "older_ref") {
        return new Promise((_res, rej) => {
          rejectRight = rej;
        });
      }
      return Promise.resolve(PLAYSET_DETAILS[slug] ?? PLAYSET_DETAILS.active);
    });

    fireEvent.change(screen.getByLabelText("Right playset"), { target: { value: "older_ref" } });
    expect(screen.getByRole("button", { name: "+ Stage UI Overhaul" })).toBeDisabled();

    const ApiErrCtor = (await import("../api/client")).ApiError;
    rejectRight(new ApiErrCtor(500, "Right target failed to load"));
    expect(await screen.findByText("Right target failed to load")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "+ Stage UI Overhaul" })).toBeDisabled();

    // Reload Left playset -> Right error MUST stay visible!
    fireEvent.change(screen.getByLabelText("Left playset"), { target: { value: "active" } });
    await screen.findByTestId("left-mod-row-mod_ships");
    expect(screen.getByText("Right target failed to load")).toBeInTheDocument();

    // 4. Recover Right playset, stage a mod, and submit when onActivatedPlayset throws (Minor #7):
    // createPlayset already succeeded, so modal closes instead of inviting a duplicate retry!
    vi.mocked(api.createPlayset).mockResolvedValue({
      slug: "my-curated-merged",
      name: "My Curated (Merged)",
      source: "merge:active",
      updated_at: "2026-12-19T16:00:00Z",
      items: PLAYSET_DETAILS.active.items,
      activated: true,
    });
    fireEvent.change(screen.getByLabelText("Left playset"), { target: { value: "workshop_ref" } });
    fireEvent.change(screen.getByLabelText("Right playset"), { target: { value: "active" } });
    const stageUi = await screen.findByRole("button", { name: "+ Stage UI Overhaul" });
    await waitFor(() => expect(stageUi).not.toBeDisabled());
    fireEvent.click(stageUi);

    fireEvent.click(screen.getByRole("button", { name: /Create & Load Playset/i }));
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });
});
