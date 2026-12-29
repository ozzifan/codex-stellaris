import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, AlertTriangle, Archive, FolderOpen, Save, Trash2, X } from "lucide-react";
import { api, ApiError } from "../api/client";
import type { BackupsResponse } from "../api/types";
import { ModalShell } from "./ModalShell";

interface BackupsModalProps {
  onClose: () => void;
  indexing?: boolean;
}

function emptyVanillaSnapshotsMessage(status: string | null): string {
  switch (status) {
    case "skipped_game_running":
      return "No vanilla snapshots yet. Capture waits until Stellaris is closed and Codex restarts or re-indexes.";
    case "aborted_recent_modification":
    case "aborted_version_changed":
      return "No vanilla snapshots yet. Stellaris was updated moments ago; press Re-index in a couple of minutes.";
    case "skipped_unparseable_version":
      return "No vanilla snapshots yet. Codex could not read the installed Stellaris version from launcher-settings.json.";
    case "skipped_no_game_dir":
      return "No vanilla snapshots yet. Set your Stellaris game folder and press Re-index.";
    case "failed":
      return "No vanilla snapshots yet. The last snapshot capture failed; press Re-index to try again.";
    default:
      return "No vanilla snapshots captured yet.";
  }
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 1024) return `${Math.max(0, Math.round(bytes || 0))} B`;
  const units = ["KB", "MB", "GB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value >= 10 ? 0 : 1)} ${units[unit]}`;
}

function formatWhen(iso: string): string {
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function errorText(err: unknown, fallback: string): string {
  return err instanceof ApiError ? err.detail : fallback;
}

export function BackupsModal({ onClose, indexing = false }: BackupsModalProps) {
  const [data, setData] = useState<BackupsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [pathInput, setPathInput] = useState("");

  const reqSeqRef = useRef(0);
  const appliedSeqRef = useRef(0);

  const load = useCallback(async () => {
    const seq = ++reqSeqRef.current;
    setLoading(true);
    setError(null);
    try {
      const res = await api.getBackups();
      if (seq >= appliedSeqRef.current) {
        appliedSeqRef.current = seq;
        setData(res);
        setPathInput(res.chosen_backup_dir ?? res.backup_dir);
      }
    } catch (err) {
      if (seq >= appliedSeqRef.current) {
        setError(errorText(err, "Could not load the backups."));
      }
    } finally {
      if (seq >= appliedSeqRef.current) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const isCapturing = data?.vanilla_snapshot_capturing ?? false;
  const isIndexing = Boolean(indexing || data?.indexing_in_progress);
  const [postIndexGrace, setPostIndexGrace] = useState(false);
  const wasIndexingRef = useRef(false);
  const indexingRef = useRef(Boolean(indexing));
  indexingRef.current = Boolean(indexing);

  useEffect(() => {
    if (isIndexing) {
      wasIndexingRef.current = true;
      setPostIndexGrace(true);
    }
  }, [isIndexing]);

  const shouldPoll = isCapturing || isIndexing || postIndexGrace;

  useEffect(() => {
    if (!shouldPoll) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      const seq = ++reqSeqRef.current;
      api
        .getBackups()
        .then((res) => {
          if (cancelled || seq < appliedSeqRef.current) return;
          appliedSeqRef.current = seq;
          setData(res);
          const stillIndexing = Boolean(indexingRef.current || res.indexing_in_progress);
          if (stillIndexing) {
            wasIndexingRef.current = true;
            setPostIndexGrace(true);
          } else if (res.vanilla_snapshot_capturing) {
            // Capture has taken over polling; no post-index grace needed after capture ends.
            wasIndexingRef.current = false;
            setPostIndexGrace(false);
          } else if (wasIndexingRef.current) {
            // Indexing just finished on this poll; allow one final 2s check in case capture starts right after reindex.
            wasIndexingRef.current = false;
          } else {
            setPostIndexGrace(false);
          }
        })
        .catch(() => {
          // Ignore transient poll errors silently while capturing.
        });
    }, 2000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [shouldPoll]);

  const run = async <T extends BackupsResponse>(action: string, fn: () => Promise<T>, done: (res: T) => string) => {
    const seq = ++reqSeqRef.current;
    setBusy(action);
    setError(null);
    setMessage(null);
    try {
      const res = await fn();
      if (seq >= appliedSeqRef.current) {
        appliedSeqRef.current = seq;
        setData(res);
        setPathInput(res.chosen_backup_dir ?? res.backup_dir);
      }
      setMessage(done(res));
    } catch (err) {
      setError(errorText(err, "Something went wrong."));
    } finally {
      setBusy(null);
    }
  };

  const backUpNow = () =>
    run("backup", () => api.createBackup(), (res) => {
      const warn = res.backup.warnings.length ? ` Warnings: ${res.backup.warnings.join(" ")}` : "";
      return `Backup made in ${res.backup.path}.${warn}`;
    });

  const saveLocation = (path: string | null) =>
    run("location", () => api.setBackupLocation(path), (res) => {
      const moved =
        res.previous_backup_dir && res.previous_backup_dir !== res.backup_dir
          ? ` Earlier backups stay in ${res.previous_backup_dir}.`
          : "";
      return `Backups now go to ${res.backup_dir}.${moved}`;
    });

  const openFolder = async () => {
    setError(null);
    try {
      await api.openBackupFolder();
    } catch (err) {
      setError(errorText(err, "Could not open the backup folder."));
    }
  };

  const deleteEntry = (entry: string, label: string) => {
    if (!window.confirm(`Delete "${label}" from the recycle bin forever? This can't be undone.`)) return;
    void run("recycle", () => api.deleteRecycleBinEntry(entry), () => `Deleted "${label}" forever.`);
  };

  const emptyBin = () => {
    if (!window.confirm("Empty the recycle bin? Every playset in it is deleted forever. This can't be undone.")) {
      return;
    }
    void run("recycle", () => api.emptyRecycleBin(), () => "Recycle bin emptied.");
  };

  const deleteVanillaSnapshot = (snapshotId: string, label: string) => {
    if (!window.confirm(`Delete the vanilla snapshot "${label}"? This can't be undone.`)) return;
    void run(
      "snapshot",
      () => api.deleteVanillaSnapshot(snapshotId),
      () => `Deleted vanilla snapshot "${label}".`,
    );
  };

  const readOnly = data?.read_only ?? false;
  const firstRun = data?.backups.find((b) => b.reason === "first-run");

  return (
    <ModalShell
      ariaLabel="Backups"
      onClose={onClose}
      closeDisabled={busy === "backup"}
      panelClassName="flex max-h-[85vh] w-full max-w-2xl flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl"
    >
      <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
        <div className="flex items-center gap-2">
          <Archive className="h-4 w-4 text-cyan-400" />
          <div>
            <h2 className="text-sm font-semibold text-slate-100">Backups</h2>
            <p className="text-[11px] text-slate-400">
              Copies of your launcher files, mod descriptors and Codex playsets
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          disabled={busy === "backup"}
          aria-label="Close backups"
          className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-50"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4 text-xs text-slate-300">
        {error && (
          <div role="alert" className="flex items-start gap-2 rounded-md border border-rose-500/40 bg-rose-500/10 p-2.5 text-rose-200">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
            <span>{error}</span>
          </div>
        )}
        {message && (
          <div role="status" className="rounded-md border border-emerald-500/40 bg-emerald-500/10 p-2.5 text-emerald-200">
            {message}
          </div>
        )}

        {loading && !data ? (
          <div className="py-10 text-center text-slate-400">Loading backups...</div>
        ) : data ? (
          <>
            {data.location_notice && (
              <div className="flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 p-2.5 text-amber-200">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                <span>{data.location_notice}</span>
              </div>
            )}
            {data.first_run_outcome?.status === "failed" ? (
              <div role="alert" className="flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 p-2.5 text-amber-200">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                <span>
                  The automatic first backup failed when Codex started
                  {data.first_run_outcome.error ? `: ${data.first_run_outcome.error}` : ""}. Codex tries again at the
                  next start, or press Back up now.
                </span>
              </div>
            ) : data.first_backup_missing ? (
              <div className="flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 p-2.5 text-amber-200">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                <span>Your first backup is missing. Press Back up now to make a new one.</span>
              </div>
            ) : (
              !data.first_run_backup &&
              !firstRun && (
                <div className="rounded-md border border-slate-700 bg-slate-950/60 p-2.5 text-slate-300">
                  Codex hasn&apos;t made its automatic first backup yet. It makes one the next time it starts with
                  your Stellaris user folder found, or you can press Back up now.
                </div>
              )
            )}

            <section className="space-y-2">
              <h3 className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">Backup folder</h3>
              <form
                className="flex flex-wrap items-center gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  void saveLocation(pathInput.trim() || null);
                }}
              >
                <input
                  aria-label="Backup folder"
                  type="text"
                  value={pathInput}
                  onChange={(e) => setPathInput(e.target.value)}
                  disabled={readOnly || busy !== null}
                  placeholder={data.default_backup_dir}
                  className="h-8 min-w-0 flex-1 rounded-md border border-slate-700 bg-slate-950 px-3 font-mono text-[11px] text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
                />
                <button
                  type="submit"
                  disabled={readOnly || busy !== null}
                  className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
                >
                  <Save className="h-3.5 w-3.5" />
                  Save
                </button>
                <button
                  type="button"
                  disabled={readOnly || busy !== null || data.is_default}
                  onClick={() => void saveLocation(null)}
                  className="inline-flex h-8 items-center rounded-md border border-slate-700 bg-slate-800 px-3 font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
                >
                  Use default
                </button>
              </form>
              <p className="text-[11px] text-slate-400">
                Type or paste the full path of a folder outside your Stellaris user folder. Earlier backups are not
                moved. Default: <span className="font-mono">{data.default_backup_dir}</span>
              </p>
              <div className="flex flex-wrap gap-2 pt-1">
                <button
                  type="button"
                  onClick={() => void backUpNow()}
                  disabled={readOnly || busy !== null}
                  className="inline-flex h-8 items-center gap-1.5 rounded-md bg-cyan-600 px-3 font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
                >
                  <Archive className="h-3.5 w-3.5" />
                  {busy === "backup" ? "Backing up..." : "Back up now"}
                </button>
                <button
                  type="button"
                  onClick={() => void openFolder()}
                  className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 font-medium text-slate-200 hover:bg-slate-700"
                >
                  <FolderOpen className="h-3.5 w-3.5" />
                  Open Backup Folder
                </button>
              </div>
            </section>

            <section className="space-y-2">
              <h3 className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                Backups ({data.backups.length}, {formatBytes(data.total_size)})
              </h3>
              {data.backups.length === 0 ? (
                <div className="rounded-lg border border-dashed border-slate-800 py-6 text-center text-slate-400">
                  No backups in this folder yet.
                </div>
              ) : (
                <ul className="space-y-1.5">
                  {data.backups.map((b) => (
                    <li
                      key={b.name}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2"
                    >
                      <div className="min-w-0 space-y-0.5">
                        <div className="flex items-center gap-2">
                          <span
                            className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${
                              b.reason === "first-run"
                                ? "border-violet-500/40 bg-violet-500/15 text-violet-300"
                                : "border-cyan-500/40 bg-cyan-500/15 text-cyan-300"
                            }`}
                          >
                            {b.reason === "first-run" ? "First run" : "Manual"}
                          </span>
                          <span className="text-slate-100">{formatWhen(b.created_at)}</span>
                        </div>
                        {b.warnings.length > 0 && (
                          <p className="text-[11px] text-amber-300">{b.warnings.join(" ")}</p>
                        )}
                        {b.missing.length > 0 && (
                          <p className="text-[11px] text-slate-400">Not found, so not copied: {b.missing.join(", ")}</p>
                        )}
                      </div>
                      <span className="font-mono text-[11px] text-slate-400">{formatBytes(b.size)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                  Vanilla game snapshots ({data.vanilla_snapshots.length}, {formatBytes(data.vanilla_snapshots_size)})
                </h3>
                {data.vanilla_snapshot_capturing && (
                  <span className="rounded border border-cyan-500/40 bg-cyan-500/15 px-2 py-0.5 text-[10px] font-semibold text-cyan-200">
                    Capturing current game version…
                  </span>
                )}
              </div>
              <p className="text-[11px] text-slate-400">
                Captured automatically in <span className="font-mono">{data.vanilla_snapshots_dir}</span> (~20 MB per
                game update) for future update comparisons.
              </p>
              {data.vanilla_snapshots.length === 0 ? (
                <div className="rounded-lg border border-dashed border-slate-800 px-3 py-6 text-center text-slate-400">
                  {emptyVanillaSnapshotsMessage(data.vanilla_snapshot_status)}
                </div>
              ) : (
                <ul className="space-y-1.5">
                  {data.vanilla_snapshots.map((s) => {
                    const label = s.game_version || s.snapshot_id;
                    return (
                      <li
                        key={s.snapshot_id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2"
                      >
                        <div className="min-w-0 space-y-0.5">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="truncate text-slate-100">{label}</span>
                            {s.is_current && (
                              <span className="rounded border border-cyan-500/40 bg-cyan-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-cyan-300">
                                Current version
                              </span>
                            )}
                            {s.script_docs_included ? (
                              <span className="rounded border border-emerald-500/40 bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-emerald-300">
                                Script docs
                              </span>
                            ) : s.is_current ? (
                              <span
                                title="Launch Stellaris once after an update so it writes fresh logs/script_documentation/; Codex adds them automatically on its next start or Re-index."
                                className="rounded border border-slate-600/60 bg-slate-800/80 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-300"
                              >
                                Script docs pending
                              </span>
                            ) : (
                              <span className="rounded border border-slate-600/60 bg-slate-800/80 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-300">
                                No script docs
                              </span>
                            )}
                          </div>
                          <div className="text-[11px] text-slate-400">
                            Captured {formatWhen(s.captured_at)} · {formatBytes(s.size)}
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={() => deleteVanillaSnapshot(s.snapshot_id, label)}
                          disabled={readOnly || busy !== null || s.is_current || data.vanilla_snapshot_capturing}
                          title={
                            s.is_current
                              ? "The currently installed game version is kept automatically"
                              : undefined
                          }
                          aria-label={`Delete vanilla snapshot ${label}`}
                          className="inline-flex h-7 items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2.5 text-[11px] font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
                        >
                          <Trash2 className="h-3 w-3 text-rose-400" />
                          Delete
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </section>

            <section className="space-y-2">
              <div className="flex items-center justify-between">
                <h3 className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                  Recycle bin ({data.recycle_bin.length}, {formatBytes(data.recycle_bin_size)})
                </h3>
                {data.recycle_bin.length > 0 && (
                  <button
                    type="button"
                    onClick={emptyBin}
                    disabled={readOnly || busy !== null}
                    className="inline-flex h-7 items-center gap-1 rounded border border-rose-500/40 bg-rose-500/10 px-2.5 text-[11px] font-semibold text-rose-200 hover:bg-rose-500/20 disabled:opacity-50"
                  >
                    <Trash2 className="h-3 w-3" />
                    Empty recycle bin
                  </button>
                )}
              </div>
              {data.recycle_bin.length === 0 ? (
                <div className="rounded-lg border border-dashed border-slate-800 py-6 text-center text-slate-400">
                  Deleted playsets are kept here until you delete them forever.
                </div>
              ) : (
                <ul className="space-y-1.5">
                  {data.recycle_bin.map((e) => (
                    <li
                      key={e.name}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2"
                    >
                      <div className="min-w-0">
                        <div className="truncate text-slate-100">{e.playset_name}</div>
                        <div className="text-[11px] text-slate-400">
                          Deleted {formatWhen(e.deleted_at)}
                          {e.mod_count !== null ? ` · ${e.mod_count} mods` : ""} · {formatBytes(e.size)}
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => deleteEntry(e.name, e.playset_name)}
                        disabled={readOnly || busy !== null}
                        aria-label={`Delete ${e.playset_name} forever`}
                        className="inline-flex h-7 items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2.5 text-[11px] font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
                      >
                        <Trash2 className="h-3 w-3 text-rose-400" />
                        Delete forever
                      </button>
                    </li>
                  ))}
                </ul>
              )}
              <p className="text-[11px] text-slate-400">
                To restore a playset or a backup, close Codex and copy its files back by hand. Each backup folder has a
                README.txt with the steps.
              </p>
            </section>
          </>
        ) : null}
      </div>
    </ModalShell>
  );
}
