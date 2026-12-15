import { useEffect, useState } from "react";
import { ModalShell } from "./ModalShell";
import { AlertCircle, ArrowRight, GitCompare, X } from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  PlaysetDiffResponse,
  PlaysetSnapshotDto,
  PlaysetSummary,
} from "../api/types";

type DiffTab = "moved" | "added" | "removed" | "toggled";

interface PlaysetCompareModalProps {
  open: boolean;
  currentSlug: string | null;
  playsets: PlaysetSummary[];
  initialLeftSlug?: string;
  initialRightSlug?: string;
  initialLeftSnapshot?: string;
  initialRightSnapshot?: string;
  onClose: () => void;
}

export function PlaysetCompareModal({
  open,
  currentSlug,
  playsets,
  initialLeftSlug,
  initialRightSlug,
  initialLeftSnapshot,
  initialRightSnapshot,
  onClose,
}: PlaysetCompareModalProps) {
  const [leftSlug, setLeftSlug] = useState("");
  const [rightSlug, setRightSlug] = useState("");
  const [leftSnapshot, setLeftSnapshot] = useState("");
  const [rightSnapshot, setRightSnapshot] = useState("");

  const [leftSnapshots, setLeftSnapshots] = useState<PlaysetSnapshotDto[]>([]);
  const [rightSnapshots, setRightSnapshots] = useState<PlaysetSnapshotDto[]>([]);

  const [activeTab, setActiveTab] = useState<DiffTab>("moved");
  const [diff, setDiff] = useState<PlaysetDiffResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    const fallbackSlug = currentSlug ?? playsets[0]?.slug ?? "";
    const otherSlug = playsets.find((p) => p.slug !== fallbackSlug)?.slug ?? fallbackSlug;
    setLeftSlug(initialLeftSlug ?? fallbackSlug);
    setRightSlug(initialRightSlug ?? (initialLeftSnapshot ? fallbackSlug : otherSlug));
    setLeftSnapshot(initialLeftSnapshot ?? "");
    setRightSnapshot(initialRightSnapshot ?? "");
    setErrorMsg(null);
  }, [
    open,
    currentSlug,
    playsets,
    initialLeftSlug,
    initialRightSlug,
    initialLeftSnapshot,
    initialRightSnapshot,
  ]);

  useEffect(() => {
    if (!open || !leftSlug) {
      setLeftSnapshots([]);
      return;
    }
    let cancelled = false;
    api
      .listPlaysetSnapshots(leftSlug)
      .then((res) => {
        if (!cancelled) setLeftSnapshots(res.snapshots);
      })
      .catch(() => {
        if (!cancelled) setLeftSnapshots([]);
      });
    return () => {
      cancelled = true;
    };
  }, [open, leftSlug]);

  useEffect(() => {
    if (!open || !rightSlug) {
      setRightSnapshots([]);
      return;
    }
    let cancelled = false;
    api
      .listPlaysetSnapshots(rightSlug)
      .then((res) => {
        if (!cancelled) setRightSnapshots(res.snapshots);
      })
      .catch(() => {
        if (!cancelled) setRightSnapshots([]);
      });
    return () => {
      cancelled = true;
    };
  }, [open, rightSlug]);

  useEffect(() => {
    if (!open || !leftSlug || !rightSlug) return;
    let cancelled = false;
    setLoading(true);
    setErrorMsg(null);
    api
      .comparePlaysets(
        leftSlug,
        rightSlug,
        leftSnapshot || undefined,
        rightSnapshot || undefined,
      )
      .then((res) => {
        if (cancelled) return;
        setDiff(res);
        if (res.moved.length > 0) setActiveTab("moved");
        else if (res.added.length > 0) setActiveTab("added");
        else if (res.removed.length > 0) setActiveTab("removed");
        else if (res.toggled.length > 0) setActiveTab("toggled");
      })
      .catch((err) => {
        if (!cancelled) {
          setDiff(null);
          setErrorMsg(err instanceof ApiError ? err.detail : "Failed to compare playsets.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, leftSlug, rightSlug, leftSnapshot, rightSnapshot]);

  if (!open) return null;

  const tabs: Array<{ id: DiffTab; label: string; count: number }> = [
    { id: "moved", label: "Moved", count: diff?.summary.moved ?? 0 },
    { id: "added", label: "Added", count: diff?.summary.added ?? 0 },
    { id: "removed", label: "Removed", count: diff?.summary.removed ?? 0 },
    { id: "toggled", label: "Toggled", count: diff?.summary.toggled ?? 0 },
  ];

  return (
    <ModalShell
      ariaLabel="Compare Playsets and Snapshots"
      onClose={onClose}
      backdropClassName="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-xs"
      panelClassName="flex max-h-[88vh] w-full max-w-3xl flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl"
    >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
          <div className="flex items-center gap-2">
            <GitCompare className="h-4 w-4 text-cyan-400" />
            <h2 className="text-sm font-semibold text-slate-100">Compare Playsets &amp; Snapshots</h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close compare modal"
            className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Selectors */}
        <div className="grid grid-cols-1 gap-3 border-b border-slate-800 bg-slate-950/50 px-5 py-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">
              Left (Baseline)
            </span>
            <select
              aria-label="Left playset"
              value={leftSlug}
              onChange={(e) => {
                setLeftSlug(e.target.value);
                setLeftSnapshot("");
              }}
              className="h-8 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
            >
              {playsets.map((p) => (
                <option key={p.slug} value={p.slug}>
                  {p.name}
                </option>
              ))}
            </select>
            <select
              aria-label="Left snapshot"
              value={leftSnapshot}
              onChange={(e) => setLeftSnapshot(e.target.value)}
              className="h-8 w-full rounded-md border border-slate-800 bg-slate-950 px-2.5 text-xs text-slate-300 focus:border-cyan-500 focus:outline-none"
            >
              <option value="">Current State</option>
              {leftSnapshots.map((s) => (
                <option key={s.snapshot_id} value={s.snapshot_id}>
                  [{s.reason}] {s.label || s.snapshot_id}
                </option>
              ))}
            </select>
          </div>

          <div className="space-y-1.5">
            <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">
              Right (Target)
            </span>
            <select
              aria-label="Right playset"
              value={rightSlug}
              onChange={(e) => {
                setRightSlug(e.target.value);
                setRightSnapshot("");
              }}
              className="h-8 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
            >
              {playsets.map((p) => (
                <option key={p.slug} value={p.slug}>
                  {p.name}
                </option>
              ))}
            </select>
            <select
              aria-label="Right snapshot"
              value={rightSnapshot}
              onChange={(e) => setRightSnapshot(e.target.value)}
              className="h-8 w-full rounded-md border border-slate-800 bg-slate-950 px-2.5 text-xs text-slate-300 focus:border-cyan-500 focus:outline-none"
            >
              <option value="">Current State</option>
              {rightSnapshots.map((s) => (
                <option key={s.snapshot_id} value={s.snapshot_id}>
                  [{s.reason}] {s.label || s.snapshot_id}
                </option>
              ))}
            </select>
          </div>
        </div>

        {/* Summary & Tabs */}
        {diff && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-5 py-2.5">
            <div className="flex flex-wrap items-center gap-1">
              {tabs.map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveTab(tab.id)}
                  className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition ${
                    activeTab === tab.id
                      ? "bg-cyan-600/25 text-cyan-300 ring-1 ring-cyan-500/40"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {tab.label}
                  <span className="rounded-full bg-slate-800 px-1.5 py-0.5 font-mono text-[10px]">
                    {tab.count}
                  </span>
                </button>
              ))}
            </div>
            <span className="font-mono text-[11px] text-slate-400">
              {diff.summary.unchanged} unchanged
            </span>
          </div>
        )}

        {/* Diff Content */}
        <div className="flex-1 space-y-1.5 overflow-y-auto px-5 py-4">
          {errorMsg && (
            <div className="flex items-start gap-2 rounded-md border border-rose-500/40 bg-rose-500/10 p-2.5 text-xs text-rose-200">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
              <span>{errorMsg}</span>
            </div>
          )}

          {loading ? (
            <div className="py-10 text-center text-xs text-slate-400">Comparing playsets...</div>
          ) : !diff ? null : activeTab === "moved" ? (
            diff.moved.length === 0 ? (
              <div className="py-8 text-center text-xs text-slate-400">No position changes.</div>
            ) : (
              diff.moved.map((m) => (
                <div
                  key={m.registry_id}
                  className="flex items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-xs"
                >
                  <div className="min-w-0">
                    <div className="truncate font-medium text-slate-100">{m.mod_name}</div>
                    <div className="truncate font-mono text-[11px] text-slate-500">
                      {m.registry_id}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-2 font-mono text-[11px]">
                    <span className="text-slate-300">#{m.left_pos}</span>
                    <ArrowRight className="h-3 w-3 text-slate-500" />
                    <span className="text-cyan-300">#{m.right_pos}</span>
                    <span
                      className={`rounded px-1.5 py-0.5 ${
                        m.delta < 0
                          ? "bg-emerald-500/15 text-emerald-300"
                          : "bg-amber-500/15 text-amber-300"
                      }`}
                    >
                      {m.delta > 0 ? `+${m.delta}` : m.delta}
                    </span>
                  </div>
                </div>
              ))
            )
          ) : activeTab === "added" ? (
            diff.added.length === 0 ? (
              <div className="py-8 text-center text-xs text-slate-400">No mods added.</div>
            ) : (
              diff.added.map((a) => (
                <div
                  key={a.registry_id}
                  className="flex items-center justify-between gap-3 rounded-lg border border-emerald-500/25 bg-emerald-950/20 px-3 py-2 text-xs"
                >
                  <div className="min-w-0">
                    <div className="truncate font-medium text-emerald-200">{a.mod_name}</div>
                    <div className="truncate font-mono text-[11px] text-slate-400">
                      {a.registry_id}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-2 font-mono text-[11px]">
                    <span className="text-emerald-300">#{a.right_pos}</span>
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">
                      {a.enabled ? "enabled" : "disabled"}
                    </span>
                  </div>
                </div>
              ))
            )
          ) : activeTab === "removed" ? (
            diff.removed.length === 0 ? (
              <div className="py-8 text-center text-xs text-slate-400">No mods removed.</div>
            ) : (
              diff.removed.map((r) => (
                <div
                  key={r.registry_id}
                  className="flex items-center justify-between gap-3 rounded-lg border border-rose-500/25 bg-rose-950/20 px-3 py-2 text-xs"
                >
                  <div className="min-w-0">
                    <div className="truncate font-medium text-rose-200">{r.mod_name}</div>
                    <div className="truncate font-mono text-[11px] text-slate-400">
                      {r.registry_id}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-2 font-mono text-[11px]">
                    <span className="text-rose-300">was #{r.left_pos}</span>
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">
                      {r.enabled ? "enabled" : "disabled"}
                    </span>
                  </div>
                </div>
              ))
            )
          ) : diff.toggled.length === 0 ? (
            <div className="py-8 text-center text-xs text-slate-400">No enabled/disabled changes.</div>
          ) : (
            diff.toggled.map((t) => (
              <div
                key={t.registry_id}
                className="flex items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-xs"
              >
                <div className="min-w-0">
                  <div className="truncate font-medium text-slate-100">{t.mod_name}</div>
                  <div className="truncate font-mono text-[11px] text-slate-500">
                    {t.registry_id}
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-2 font-mono text-[11px]">
                  <span className={t.left_enabled ? "text-emerald-300" : "text-slate-400"}>
                    {t.left_enabled ? "enabled" : "disabled"}
                  </span>
                  <ArrowRight className="h-3 w-3 text-slate-500" />
                  <span className={t.right_enabled ? "text-emerald-300" : "text-rose-300"}>
                    {t.right_enabled ? "enabled" : "disabled"}
                  </span>
                </div>
              </div>
            ))
          )}
        </div>
    </ModalShell>
  );
}
