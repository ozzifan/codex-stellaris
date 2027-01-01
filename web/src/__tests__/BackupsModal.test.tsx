import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../api/client";
import type { BackupsResponse, FrozenModsListResponse } from "../api/types";
import { BackupsModal, formatBytes } from "../components/BackupsModal";

vi.mock("../api/client", () => {
  class ApiError extends Error {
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
    ApiError,
    api: {
      getBackups: vi.fn(),
      createBackup: vi.fn(),
      setBackupLocation: vi.fn(),
      openBackupFolder: vi.fn(),
      deleteRecycleBinEntry: vi.fn(),
      emptyRecycleBin: vi.fn(),
      deleteVanillaSnapshot: vi.fn(),
      getFrozenMods: vi.fn(),
      setFrozenModsLocation: vi.fn(),
      openFrozenModsFolder: vi.fn(),
      deleteFrozenMod: vi.fn(),
    },
  };
});

const mocked = vi.mocked(api);

function payload(overrides: Partial<BackupsResponse> = {}): BackupsResponse {
  return {
    backup_dir: "C:\\Data\\backups",
    default_backup_dir: "C:\\Data\\backups",
    chosen_backup_dir: null,
    is_default: true,
    location_notice: null,
    first_run_backup: { created_at: "2026-12-29T01:00:00.000000Z", path: "C:\\Data\\backups\\x_first-run" },
    first_backup_missing: false,
    first_run_outcome: null,
    workshop_sync_dir: "C:\\Data\\backups\\workshop_sync",
    read_only: false,
    backups: [
      {
        name: "20261229T010000000000Z_first-run",
        path: "C:\\Data\\backups\\20261229T010000000000Z_first-run",
        reason: "first-run",
        created_at: "2026-12-29T01:00:00.000000Z",
        size: 9 * 1024 * 1024,
        missing: [],
        warnings: [],
      },
    ],
    total_size: 9 * 1024 * 1024,
    recycle_bin: [
      {
        name: "20261229T020000000000Z_old-pack",
        path: "C:\\Data\\backups\\recycle-bin\\20261229T020000000000Z_old-pack",
        slug: "old-pack",
        playset_name: "Old Pack",
        mod_count: 12,
        deleted_at: "2026-12-29T02:00:00.000000Z",
        size: 22 * 1024,
      },
    ],
    recycle_bin_size: 22 * 1024,
    vanilla_snapshots_dir: "C:\\Data\\vanilla_snapshots",
    current_vanilla_snapshot_id: "4.6.2-9281",
    vanilla_snapshot_capturing: false,
    vanilla_snapshot_status: "up_to_date",
    vanilla_snapshots: [],
    vanilla_snapshots_size: 0,
    ...overrides,
  };
}

function frozenPayload(overrides: Partial<FrozenModsListResponse> = {}): FrozenModsListResponse {
  return {
    location: "C:\\Data\\frozen_mods",
    default_location: "C:\\Data\\frozen_mods",
    is_custom: false,
    notice: null,
    total_uncompressed_bytes: 20 * 1024 * 1024,
    total_unique_bytes: 12 * 1024 * 1024,
    blocked_apply: false,
    references_error: null,
    versions: [
      {
        store_key: "12345",
        kind: "workshop",
        digest: "abcdef012345",
        frozen_ref: "12345/abcdef012345",
        mod_name: "Alpha Workshop Mod",
        mod_version: "1.2.3",
        supported_version: "3.14.*",
        captured_at: "2027-01-01T00:00:00Z",
        is_archive: false,
        archive_name: null,
        file_count: 10,
        total_bytes: 10 * 1024 * 1024,
        unique_bytes: 6 * 1024 * 1024,
        snapshot_dir: "C:\\Data\\frozen_mods\\12345\\abcdef012345",
        exists_on_disk: true,
        references: ["playset:main"],
      },
      {
        store_key: "patch_fix",
        kind: "patch",
        digest: "112233445566",
        frozen_ref: "patch_fix/112233445566",
        mod_name: "My Fix Patch",
        mod_version: "1.0.0",
        supported_version: "3.14.*",
        captured_at: "2027-01-01T01:00:00Z",
        is_archive: false,
        archive_name: null,
        file_count: 2,
        total_bytes: 10 * 1024 * 1024,
        unique_bytes: 6 * 1024 * 1024,
        snapshot_dir: "C:\\Data\\frozen_mods\\patch_fix\\112233445566",
        exists_on_disk: true,
        references: [],
      },
    ],
    ...overrides,
  };
}

beforeEach(() => {
  mocked.getBackups.mockResolvedValue(payload());
  mocked.getFrozenMods.mockResolvedValue(frozenPayload());
});

afterEach(() => {
  vi.clearAllMocks();
  vi.restoreAllMocks();
});

describe("BackupsModal", () => {
  it("lists backups and the recycle bin", async () => {
    render(<BackupsModal onClose={() => {}} />);
    expect(await screen.findByText("First run")).toBeInTheDocument();
    expect(screen.getByText("Old Pack")).toBeInTheDocument();
    expect(screen.getByText(/Backups \(1, 9\.0 MB\)/)).toBeInTheDocument();
    expect(screen.getByLabelText("Backup folder")).toHaveValue("C:\\Data\\backups");
  });

  it("Back up now shows progress and the result", async () => {
    let resolve!: (v: Awaited<ReturnType<typeof api.createBackup>>) => void;
    mocked.createBackup.mockReturnValue(new Promise((r) => (resolve = r)));
    render(<BackupsModal onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Back up now" }));
    expect(screen.getByRole("button", { name: "Backing up..." })).toBeDisabled();
    resolve({
      ...payload(),
      backup: {
        name: "20261229T030000000000Z_manual",
        path: "C:\\Data\\backups\\20261229T030000000000Z_manual",
        reason: "manual",
        created_at: "2026-12-29T03:00:00.000000Z",
        size: 100,
        missing: [],
        warnings: [],
      },
    });
    expect(await screen.findByRole("status")).toHaveTextContent("Backup made in C:\\Data\\backups\\20261229T030000000000Z_manual");
  });

  it("saving a folder sends the typed path", async () => {
    mocked.setBackupLocation.mockResolvedValue(
      payload({ backup_dir: "D:\\Backups", chosen_backup_dir: "D:\\Backups", is_default: false, previous_backup_dir: "C:\\Data\\backups" }),
    );
    render(<BackupsModal onClose={() => {}} />);
    const input = await screen.findByLabelText("Backup folder");
    fireEvent.change(input, { target: { value: '"D:\\Backups"' } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(mocked.setBackupLocation).toHaveBeenCalledWith('"D:\\Backups"'));
    expect(await screen.findByRole("status")).toHaveTextContent("Earlier backups stay in C:\\Data\\backups");
  });

  it("recycle-bin deletes ask for confirmation", async () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    render(<BackupsModal onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Delete Old Pack forever" }));
    fireEvent.click(screen.getByRole("button", { name: "Empty recycle bin" }));
    expect(confirmSpy).toHaveBeenCalledTimes(2);
    expect(mocked.deleteRecycleBinEntry).not.toHaveBeenCalled();
    expect(mocked.emptyRecycleBin).not.toHaveBeenCalled();

    confirmSpy.mockReturnValue(true);
    mocked.deleteRecycleBinEntry.mockResolvedValue(payload({ recycle_bin: [], recycle_bin_size: 0 }));
    fireEvent.click(screen.getByRole("button", { name: "Delete Old Pack forever" }));
    await waitFor(() => expect(mocked.deleteRecycleBinEntry).toHaveBeenCalledWith("20261229T020000000000Z_old-pack"));
  });

  it("shows a failed first backup and missing files", async () => {
    mocked.getBackups.mockResolvedValue(
      payload({
        first_run_backup: null,
        first_run_outcome: { status: "failed", path: null, error: "Could not copy launcher-v2.sqlite: file is not a database" },
        backups: [{ ...payload().backups[0], reason: "manual", missing: ["stellaris-user/dlc_load.json"] }],
      }),
    );
    render(<BackupsModal onClose={() => {}} />);
    expect(await screen.findByText(/automatic first backup failed/)).toHaveTextContent("file is not a database");
    expect(screen.getByText(/Not found, so not copied: stellaris-user\/dlc_load.json/)).toBeInTheDocument();
  });

  it("shows the missing first backup notice", async () => {
    mocked.getBackups.mockResolvedValue(payload({ first_backup_missing: true, backups: [], total_size: 0 }));
    render(<BackupsModal onClose={() => {}} />);
    expect(await screen.findByText(/Your first backup is missing/)).toBeInTheDocument();
  });

  it("renders vanilla snapshots with badges and protects current version", async () => {
    mocked.getBackups.mockResolvedValue(
      payload({
        vanilla_snapshots_size: 38 * 1024 * 1024,
        vanilla_snapshots: [
          {
            snapshot_id: "4.6.2-9281",
            filename: "4.6.2-9281.zip",
            game_version: "Corona Borealis v4.6.2 (9281)",
            raw_version: "v4.6.2",
            build_id: "9281",
            mods_compatibility_version: "4.6",
            captured_at: "2026-12-30T03:00:00Z",
            updated_at: "2026-12-30T03:00:00Z",
            size: 20 * 1024 * 1024,
            text_file_count: 5000,
            binary_file_count: 30000,
            object_count: 40000,
            script_docs_included: false,
            is_current: true,
          },
          {
            snapshot_id: "4.6.1-1000",
            filename: "4.6.1-1000.zip",
            game_version: "Corona Borealis v4.6.1 (1000)",
            raw_version: "v4.6.1",
            build_id: "1000",
            mods_compatibility_version: "4.6",
            captured_at: "2026-12-20T03:00:00Z",
            updated_at: "2026-12-20T03:00:00Z",
            size: 18 * 1024 * 1024,
            text_file_count: 4900,
            binary_file_count: 29000,
            object_count: 39000,
            script_docs_included: true,
            is_current: false,
          },
          {
            snapshot_id: "4.6.0-0001",
            filename: "4.6.0-0001.zip",
            game_version: "Corona Borealis v4.6.0 (0001)",
            raw_version: "v4.6.0",
            build_id: "0001",
            mods_compatibility_version: "4.6",
            captured_at: "2026-12-10T03:00:00Z",
            updated_at: "2026-12-10T03:00:00Z",
            size: 17 * 1024 * 1024,
            text_file_count: 4800,
            binary_file_count: 28000,
            object_count: 38000,
            script_docs_included: false,
            is_current: false,
          },
        ],
      }),
    );
    render(<BackupsModal onClose={() => {}} />);
    expect(await screen.findByText(/Vanilla game snapshots \(3, 38 MB\)/)).toBeInTheDocument();
    expect(screen.getByText("Current version")).toBeInTheDocument();
    expect(screen.getByText("Script docs pending")).toHaveAttribute(
      "title",
      "Launch Stellaris once after an update so it writes fresh logs/script_documentation/; Codex adds them automatically on its next start or Re-index.",
    );
    expect(screen.getByText("Script docs")).toBeInTheDocument();
    expect(screen.getByText("No script docs")).toBeInTheDocument();

    const currentDelete = screen.getByRole("button", {
      name: "Delete vanilla snapshot Corona Borealis v4.6.2 (9281)",
    });
    expect(currentDelete).toBeDisabled();
    expect(currentDelete).toHaveAttribute(
      "title",
      "The currently installed game version is kept automatically",
    );

    const oldDelete = screen.getByRole("button", {
      name: "Delete vanilla snapshot Corona Borealis v4.6.1 (1000)",
    });
    expect(oldDelete).toBeEnabled();

    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    fireEvent.click(oldDelete);
    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(mocked.deleteVanillaSnapshot).not.toHaveBeenCalled();

    confirmSpy.mockReturnValue(true);
    mocked.deleteVanillaSnapshot.mockResolvedValue(payload({ vanilla_snapshots: [], vanilla_snapshots_size: 0 }));
    fireEvent.click(oldDelete);
    await waitFor(() => expect(mocked.deleteVanillaSnapshot).toHaveBeenCalledWith("4.6.1-1000"));
    expect(await screen.findByRole("status")).toHaveTextContent(
      'Deleted vanilla snapshot "Corona Borealis v4.6.1 (1000)".',
    );
  });

  it("shows skipped_game_running empty state note", async () => {
    mocked.getBackups.mockResolvedValue(
      payload({
        vanilla_snapshot_status: "skipped_game_running",
        vanilla_snapshots: [],
        vanilla_snapshots_size: 0,
      }),
    );
    render(<BackupsModal onClose={() => {}} />);
    expect(
      await screen.findByText(/Capture waits until Stellaris is closed and Codex restarts or re-indexes/),
    ).toBeInTheDocument();
  });

  it("explains aborted_recent_modification, skipped_unparseable_version, and failed empty states", async () => {
    mocked.getBackups
      .mockResolvedValueOnce(
        payload({
          vanilla_snapshot_status: "aborted_recent_modification",
          vanilla_snapshots: [],
          vanilla_snapshots_size: 0,
        }),
      )
      .mockResolvedValueOnce(
        payload({
          vanilla_snapshot_status: "skipped_unparseable_version",
          vanilla_snapshots: [],
          vanilla_snapshots_size: 0,
        }),
      )
      .mockResolvedValueOnce(
        payload({
          vanilla_snapshot_status: "failed",
          vanilla_snapshots: [],
          vanilla_snapshots_size: 0,
        }),
      );

    const { unmount: u1 } = render(<BackupsModal onClose={() => {}} />);
    expect(
      await screen.findByText(/Stellaris was updated moments ago; press Re-index in a couple of minutes/),
    ).toBeInTheDocument();
    u1();

    const { unmount: u2 } = render(<BackupsModal onClose={() => {}} />);
    expect(
      await screen.findByText(/could not read the installed Stellaris version from launcher-settings\.json/),
    ).toBeInTheDocument();
    u2();

    render(<BackupsModal onClose={() => {}} />);
    expect(
      await screen.findByText(/last snapshot capture failed; press Re-index to try again/),
    ).toBeInTheDocument();
  });

  it("polls from indexing through capture completion and stops once complete", async () => {
    vi.useFakeTimers();
    try {
      const indexingPayload = payload({
        indexing_in_progress: true,
        vanilla_snapshot_capturing: false,
        vanilla_snapshots: [],
        vanilla_snapshots_size: 0,
      });
      const capturingPayload = payload({
        indexing_in_progress: false,
        vanilla_snapshot_capturing: true,
        vanilla_snapshots: [],
        vanilla_snapshots_size: 0,
      });
      const donePayload = payload({
        indexing_in_progress: false,
        vanilla_snapshot_capturing: false,
        vanilla_snapshot_status: "created",
        vanilla_snapshots_size: 20 * 1024 * 1024,
        vanilla_snapshots: [
          {
            snapshot_id: "4.6.2-9281",
            filename: "4.6.2-9281.zip",
            game_version: "Corona Borealis v4.6.2 (9281)",
            raw_version: "v4.6.2",
            build_id: "9281",
            mods_compatibility_version: "4.6",
            captured_at: "2026-12-30T03:00:00Z",
            updated_at: "2026-12-30T03:00:00Z",
            size: 20 * 1024 * 1024,
            text_file_count: 5000,
            binary_file_count: 30000,
            object_count: 40000,
            script_docs_included: true,
            is_current: true,
          },
        ],
      });

      mocked.getBackups
        .mockResolvedValueOnce(indexingPayload)
        .mockResolvedValueOnce(capturingPayload)
        .mockResolvedValueOnce(donePayload);

      render(<BackupsModal onClose={() => {}} />);
      await act(async () => {
        await Promise.resolve();
      });
      expect(mocked.getBackups).toHaveBeenCalledTimes(1);

      await act(async () => {
        vi.advanceTimersByTime(2000);
        await Promise.resolve();
      });
      expect(mocked.getBackups).toHaveBeenCalledTimes(2);
      expect(screen.getByText("Capturing current game version…")).toBeInTheDocument();

      await act(async () => {
        vi.advanceTimersByTime(2000);
        await Promise.resolve();
      });
      expect(mocked.getBackups).toHaveBeenCalledTimes(3);
      expect(screen.queryByText("Capturing current game version…")).not.toBeInTheDocument();
      expect(screen.getByText("Corona Borealis v4.6.2 (9281)")).toBeInTheDocument();

      await act(async () => {
        vi.advanceTimersByTime(6000);
        await Promise.resolve();
      });
      expect(mocked.getBackups).toHaveBeenCalledTimes(3);
    } finally {
      vi.useRealTimers();
    }
  });

  it("polls every 2 seconds while capturing and stops once complete", async () => {
    vi.useFakeTimers();
    try {
      const capturingPayload = payload({
        vanilla_snapshot_capturing: true,
        vanilla_snapshots: [],
        vanilla_snapshots_size: 0,
      });
      const donePayload = payload({
        vanilla_snapshot_capturing: false,
        vanilla_snapshot_status: "created",
        vanilla_snapshots_size: 20 * 1024 * 1024,
        vanilla_snapshots: [
          {
            snapshot_id: "4.6.2-9281",
            filename: "4.6.2-9281.zip",
            game_version: "Corona Borealis v4.6.2 (9281)",
            raw_version: "v4.6.2",
            build_id: "9281",
            mods_compatibility_version: "4.6",
            captured_at: "2026-12-30T03:00:00Z",
            updated_at: "2026-12-30T03:00:00Z",
            size: 20 * 1024 * 1024,
            text_file_count: 5000,
            binary_file_count: 30000,
            object_count: 40000,
            script_docs_included: true,
            is_current: true,
          },
        ],
      });

      mocked.getBackups.mockResolvedValueOnce(capturingPayload).mockResolvedValueOnce(donePayload);

      render(<BackupsModal onClose={() => {}} />);
      await act(async () => {
        await Promise.resolve();
      });
      expect(screen.getByText("Capturing current game version…")).toBeInTheDocument();
      expect(mocked.getBackups).toHaveBeenCalledTimes(1);

      await act(async () => {
        vi.advanceTimersByTime(2000);
        await Promise.resolve();
      });
      expect(mocked.getBackups).toHaveBeenCalledTimes(2);
      expect(screen.queryByText("Capturing current game version…")).not.toBeInTheDocument();
      expect(screen.getByText("Corona Borealis v4.6.2 (9281)")).toBeInTheDocument();

      // Polling must stop after vanilla_snapshot_capturing becomes false.
      await act(async () => {
        vi.advanceTimersByTime(6000);
        await Promise.resolve();
      });
      expect(mocked.getBackups).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("formatBytes", () => {
  it("formats sizes", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(22 * 1024)).toBe("22 KB");
    expect(formatBytes(1.5 * 1024 * 1024)).toBe("1.5 MB");
  });
});

describe("BackupsModal Frozen Mods tab", () => {
  it("renders disk usage, hard-link warning, notice banner, and reference-gated delete buttons", async () => {
    const onFrozenModsChanged = vi.fn();
    mocked.getFrozenMods.mockResolvedValue(
      frozenPayload({ notice: "Custom frozen folder unavailable; using default." }),
    );
    mocked.deleteFrozenMod.mockResolvedValue({ deleted: "patch_fix/112233445566" });
    vi.spyOn(window, "confirm").mockReturnValue(true);

    render(<BackupsModal onClose={() => {}} onFrozenModsChanged={onFrozenModsChanged} />);
    await screen.findByText("First run");
    fireEvent.click(screen.getByRole("tab", { name: "Frozen Mods" }));

    expect(await screen.findByText("Alpha Workshop Mod")).toBeInTheDocument();
    expect(screen.getByText(/Unique disk usage:/i)).toHaveTextContent("12 MB");
    expect(screen.getByText(/Uncompressed total:/i)).toHaveTextContent("20 MB");
    expect(
      screen.getByText(/Editing a frozen file in place affects all hard-linked snapshots/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Custom frozen folder unavailable; using default."),
    ).toBeInTheDocument();

    const refDelete = screen.getByRole("button", {
      name: "Delete frozen snapshot Alpha Workshop Mod abcdef012345",
    });
    const freeDelete = screen.getByRole("button", {
      name: "Delete frozen snapshot My Fix Patch 112233445566",
    });
    expect(refDelete).toBeDisabled();
    expect(freeDelete).not.toBeDisabled();

    // Location input and Save disabled while snapshots exist
    expect(screen.getByLabelText("Frozen mods folder")).toBeDisabled();
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();

    fireEvent.click(freeDelete);
    await waitFor(() =>
      expect(mocked.deleteFrozenMod).toHaveBeenCalledWith("patch_fix", "112233445566"),
    );
    expect(onFrozenModsChanged).toHaveBeenCalledTimes(1);
  });

  it("disables Delete when blocked_apply, readOnly, or references_error is set", async () => {
    mocked.getBackups.mockResolvedValue(payload({ read_only: true }));
    mocked.getFrozenMods.mockResolvedValue(
      frozenPayload({ blocked_apply: true, references_error: "SQLite locked" }),
    );
    render(<BackupsModal onClose={() => {}} />);
    await screen.findByText("First run");
    fireEvent.click(screen.getByRole("tab", { name: "Frozen Mods" }));

    expect(await screen.findByText(/Could not verify snapshot references/i)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Delete frozen snapshot My Fix Patch 112233445566" }),
    ).toBeDisabled();
    expect(screen.getByLabelText("Frozen mods folder")).toBeDisabled();
  });

  it("handles 409 error when changing non-empty frozen mods location", async () => {
    mocked.getFrozenMods.mockResolvedValue(frozenPayload({ versions: [] }));
    mocked.setFrozenModsLocation.mockRejectedValue(
      new ApiError(409, "Cannot change the frozen mods folder while it contains snapshots."),
    );
    render(<BackupsModal onClose={() => {}} />);
    await screen.findByText("First run");
    fireEvent.click(screen.getByRole("tab", { name: "Frozen Mods" }));

    const input = await screen.findByLabelText("Frozen mods folder");
    fireEvent.change(input, { target: { value: "D:\\NewFrozen" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Cannot change the frozen mods folder while it contains snapshots.",
    );
  });

  it("does not loop infinitely when getFrozenMods fails and supports manual Retry", async () => {
    mocked.getFrozenMods
      .mockRejectedValueOnce(new ApiError(500, "Frozen store unavailable"))
      .mockResolvedValueOnce(frozenPayload());

    render(<BackupsModal onClose={() => {}} />);
    await screen.findByText("First run");
    fireEvent.click(screen.getByRole("tab", { name: "Frozen Mods" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Frozen store unavailable");
    await new Promise((r) => setTimeout(r, 30));
    expect(mocked.getFrozenMods).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Alpha Workshop Mod")).toBeInTheDocument();
    expect(mocked.getFrozenMods).toHaveBeenCalledTimes(2);
  });

  it("shows Retry button when refreshing frozen mods fails after a delete", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    mocked.getFrozenMods
      .mockResolvedValueOnce(frozenPayload())
      .mockRejectedValueOnce(new ApiError(500, "Refresh failed"));
    mocked.deleteFrozenMod.mockResolvedValue({ deleted: "patch_fix/112233445566" });

    render(<BackupsModal onClose={() => {}} />);
    await screen.findByText("First run");
    fireEvent.click(screen.getByRole("tab", { name: "Frozen Mods" }));

    const freeDelete = await screen.findByRole("button", {
      name: "Delete frozen snapshot My Fix Patch 112233445566",
    });
    fireEvent.click(freeDelete);
    expect(await screen.findByRole("alert")).toHaveTextContent("Refresh failed");
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });
});
