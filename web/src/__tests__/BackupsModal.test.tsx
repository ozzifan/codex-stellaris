import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import type { BackupsResponse } from "../api/types";
import { BackupsModal, formatBytes } from "../components/BackupsModal";

vi.mock("../api/client", () => {
  class ApiError extends Error {
    detail: string;
    constructor(detail: string) {
      super(detail);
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
    ...overrides,
  };
}

beforeEach(() => {
  mocked.getBackups.mockResolvedValue(payload());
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
});

describe("formatBytes", () => {
  it("formats sizes", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(22 * 1024)).toBe("22 KB");
    expect(formatBytes(1.5 * 1024 * 1024)).toBe("1.5 MB");
  });
});
