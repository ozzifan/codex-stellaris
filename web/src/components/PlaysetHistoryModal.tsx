import { useCallback, useEffect, useState } from "react";
import { ModalShell } from "./ModalShell";
import { AlertCircle, BookmarkPlus, GitCompare, History, RotateCcw, X } from "lucide-react";
import { api, ApiError } from "../api/client";
import type { PlaysetSnapshotDto } from "../api/types";

interface PlaysetHistoryModalProps {
  open: boolean;
  playsetSlug: string | null;
  playsetName: string;
  onClose: () => void;
  onRestored: (message: string) => Promise<void> | void;
  onCompareSnapshot: (snapshotId: string) => void;
}

const REASON_BADGE: Record<string, { label: string; cls: string }> = {
  manual: {
    label: "Manual",
    cls: "border-cyan-500/40 bg-cyan-500/15 text-cyan-300",
  },
  auto_edit: {
    label: "Auto Edit",
    cls: "border-slate-600/60 bg-slate-800 text-slate-300",
  },
  pre_restore: {
    label: "Pre-Restore",
    cls: "border-amber-500/40 bg-amber-500/15 text-amber-300",
  },
  pre_fix_deps: {
    label: "Pre-Fix Deps",
    cls: "border-violet-500/40 bg-violet-500/15 text-violet-300",
  },
  pre_reorder_conflict: {
    label: "Pre-Flip Order",
    cls: "border-amber-500/40 bg-amber-500/15 text-amber-300",
  },
  pre_enforce_links: {
    label: "Pre-Link Enforce",
    cls: "border-amber-500/40 bg-amber-500/15 text-amber-300",
  },
  pre_set_live: {
    label: "Pre-Set Live",
    cls: "border-amber-500/40 bg-amber-500/15 text-amber-300",
  },
};

function formatTimestamp(iso: string): string {
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function PlaysetHistoryModal({
  open,
  playsetSlug,
  playsetName,
  onClose,
  onRestored,
  onCompareSnapshot,
}: PlaysetHistoryModalProps) {
  const [snapshots, setSnapshots] = useState<PlaysetSnapshotDto[]>([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [restoringId, setRestoringId] = useState<string | null>(null);
  const [labelInput, setLabelInput] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadSnapshots = useCallback(async () => {
    if (!playsetSlug) return;
    setLoading(true);
    setErrorMsg(null);
    try {
      const res = await api.listPlaysetSnapshots(playsetSlug);
      setSnapshots(res.snapshots);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.detail : "Failed to load playset history.");
    } finally {
      setLoading(false);
    }
  }, [playsetSlug]);

  useEffect(() => {
    if (!open || !playsetSlug) return;
    setLabelInput("");
    void loadSnapshots();
  }, [open, playsetSlug, loadSnapshots]);

  if (!open) return null;

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!playsetSlug) return;
    setCreating(true);
    setErrorMsg(null);
    try {
      await api.createPlaysetSnapshot(playsetSlug, labelInput.trim());
      setLabelInput("");
      await loadSnapshots();
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.detail : "Failed to create snapshot.");
    } finally {
      setCreating(false);
    }
  };

  const handleRestore = async (snapshotId: string) => {
    if (!playsetSlug) return;
    setRestoringId(snapshotId);
    setErrorMsg(null);
    try {
      await api.restorePlaysetSnapshot(playsetSlug, snapshotId);
      await onRestored(`Restored snapshot "${snapshotId}" for ${playsetName}.`);
      onClose();
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.detail : "Failed to restore snapshot.");
    } finally {
      setRestoringId(null);
    }
  };

  return (
    <ModalShell
      ariaLabel="Playset History"
      onClose={onClose}
      backdropClassName="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-xs"
      panelClassName="flex max-h-[85vh] w-full max-w-2xl flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl"
    >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
          <div className="flex items-center gap-2">
            <History className="h-4 w-4 text-cyan-400" />
            <div>
              <h2 className="text-sm font-semibold text-slate-100">Playset History</h2>
              <p className="text-[11px] text-slate-400">
                Snapshots for <span className="font-medium text-slate-200">{playsetName}</span> (up to 25 retained)
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close history modal"
            className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Create Snapshot Form */}
        <form
          onSubmit={(e) => void handleCreate(e)}
          className="flex flex-wrap items-center gap-2 border-b border-slate-800 bg-slate-950/50 px-5 py-3"
        >
          <input
            aria-label="Snapshot label"
            type="text"
            value={labelInput}
            onChange={(e) => setLabelInput(e.target.value)}
            placeholder="Snapshot label (e.g. Before testing ACOT)"
            className="h-8 min-w-0 flex-1 rounded-md border border-slate-700 bg-slate-950 px-3 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
          />
          <button
            type="submit"
            disabled={!playsetSlug || creating}
            className="inline-flex h-8 items-center gap-1.5 rounded-md bg-cyan-600 px-3 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
          >
            <BookmarkPlus className="h-3.5 w-3.5" />
            {creating ? "Saving..." : "Save Snapshot"}
          </button>
        </form>

        {/* Body */}
        <div className="flex-1 space-y-2 overflow-y-auto px-5 py-4">
          {errorMsg && (
            <div className="flex items-start gap-2 rounded-md border border-rose-500/40 bg-rose-500/10 p-2.5 text-xs text-rose-200">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
              <span>{errorMsg}</span>
            </div>
          )}

          {loading ? (
            <div className="py-10 text-center text-xs text-slate-400">Loading snapshots...</div>
          ) : snapshots.length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-800 py-10 text-center text-xs text-slate-400">
              No snapshots saved yet. Edits automatically capture snapshots, or save a named one above.
            </div>
          ) : (
            snapshots.map((snap) => {
              const badge = REASON_BADGE[snap.reason] ?? {
                label: snap.reason,
                cls: "border-slate-700 bg-slate-800 text-slate-300",
              };
              const isRestoring = restoringId === snap.snapshot_id;
              return (
                <div
                  key={snap.snapshot_id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-950/60 px-3.5 py-2.5"
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${badge.cls}`}
                      >
                        {badge.label}
                      </span>
                      <span className="truncate text-xs font-medium text-slate-100">
                        {snap.label || snap.name}
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-slate-400">
                      <span>{formatTimestamp(snap.created_at)}</span>
                      <span>
                        {snap.enabled_count}/{snap.mod_count} enabled
                      </span>
                      <span className="text-slate-500">{snap.snapshot_id}</span>
                    </div>
                  </div>

                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => onCompareSnapshot(snap.snapshot_id)}
                      className="inline-flex h-7 items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2.5 text-[11px] font-medium text-slate-200 hover:bg-slate-700"
                    >
                      <GitCompare className="h-3 w-3 text-cyan-400" />
                      Compare vs Current
                    </button>
                    <button
                      type="button"
                      disabled={restoringId !== null}
                      onClick={() => void handleRestore(snap.snapshot_id)}
                      className="inline-flex h-7 items-center gap-1 rounded border border-amber-500/40 bg-amber-500/15 px-2.5 text-[11px] font-semibold text-amber-200 hover:bg-amber-500/25 disabled:opacity-50"
                    >
                      <RotateCcw className="h-3 w-3" />
                      {isRestoring ? "Restoring..." : "Restore"}
                    </button>
                  </div>
                </div>
              );
            })
          )}
        </div>
    </ModalShell>
  );
}
