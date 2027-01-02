import { useEffect, useState } from "react";
import { GitCompare, Loader2, RefreshCw, X } from "lucide-react";
import { ApiError } from "../../api/client";
import type { UpstreamDiffResultDto } from "../../api/types";
import { ModalShell } from "../ModalShell";

export function formatPinOriginLabel(entry: {
  source_pin_origin?: string;
  source_pinned_at?: string;
  source_frozen_ref?: string;
}): string {
  const origin = entry.source_pin_origin ?? "";
  if (!origin) return "";
  if (origin === "new_in_patch") return "new in this patch";
  const datePart = entry.source_pinned_at ? entry.source_pinned_at.slice(0, 10) : "";
  const frozenSuffix = entry.source_frozen_ref ? "from frozen copy " : "";
  switch (origin) {
    case "creation":
      return datePart ? `created ${frozenSuffix}on ${datePart}` : `created ${frozenSuffix}`.trim();
    case "manual_live":
      return datePart ? `pinned ${frozenSuffix}on ${datePart}` : `pinned ${frozenSuffix}`.trim();
    case "caller":
      return datePart
        ? `baseline ${frozenSuffix}from ${datePart}`
        : `baseline ${frozenSuffix}`.trim();
    default:
      return "";
  }
}

const REPINNABLE_REASONS = new Set<string | null>([
  null,
  "binary",
  "whitespace_or_encoding_only",
  "too_large",
  "text_omitted",
  "no_baseline",
]);

function renderColoredDiff(unifiedDiff: string) {
  const lines = unifiedDiff.split("\n");
  return (
    <pre className="overflow-x-auto bg-slate-950 p-3 font-mono text-[11px] leading-5">
      {lines.map((line, idx) => {
        let cls = "text-slate-300";
        if (line.startsWith("+++") || line.startsWith("---")) {
          cls = "text-slate-400 font-semibold";
        } else if (line.startsWith("@@")) {
          cls = "text-cyan-300 bg-cyan-950/30";
        } else if (line.startsWith("+")) {
          cls = "text-emerald-300 bg-emerald-950/30";
        } else if (line.startsWith("-")) {
          cls = "text-rose-300 bg-rose-950/30";
        }
        return (
          <div key={idx} className={`whitespace-pre px-1 ${cls}`}>
            {line || " "}
          </div>
        );
      })}
    </pre>
  );
}

export interface UpstreamDiffModalProps {
  open: boolean;
  title: string;
  loadDiff: () => Promise<UpstreamDiffResultDto>;
  onRepin?: () => Promise<void>;
  onRefresh: () => Promise<unknown>;
  onClose: () => void;
}

export function UpstreamDiffModal({
  open,
  title,
  loadDiff,
  onRepin,
  onRefresh,
  onClose,
}: UpstreamDiffModalProps) {
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [diff, setDiff] = useState<UpstreamDiffResultDto | null>(null);
  const [repinning, setRepinning] = useState(false);
  const [repinError, setRepinError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    setRepinError(null);
    setDiff(null);
    loadDiff()
      .then((res) => {
        if (!cancelled) setDiff(res);
      })
      .catch((err) => {
        if (!cancelled) {
          setLoadError(err instanceof ApiError ? err.detail : "Failed to load upstream diff.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, loadDiff]);

  if (!open) return null;

  const canRepin =
    Boolean(onRepin) && diff !== null && REPINNABLE_REASONS.has(diff.reason ?? null);

  const handleRepin = async () => {
    if (!onRepin || repinning) return;
    setRepinning(true);
    setRepinError(null);
    try {
      await onRepin();
      await onRefresh();
      onClose();
    } catch (err) {
      setRepinError(err instanceof ApiError ? err.detail : "Failed to re-pin upstream baseline.");
    } finally {
      setRepinning(false);
    }
  };

  return (
    <ModalShell
      ariaLabel={`Upstream diff: ${title}`}
      onClose={onClose}
      closeDisabled={repinning}
      panelClassName="flex max-h-[88vh] w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-slate-700 bg-slate-900 shadow-2xl"
    >
      <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
        <div className="flex min-w-0 items-center gap-2">
          <GitCompare className="h-4 w-4 shrink-0 text-cyan-400" />
          <h2 className="truncate text-sm font-semibold text-slate-100">
            Upstream Diff — <span className="font-mono text-cyan-300">{title}</span>
          </h2>
        </div>
        <button
          type="button"
          aria-label="Close"
          disabled={repinning}
          onClick={onClose}
          className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-200 disabled:opacity-40"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto p-4 text-xs">
        {loading && (
          <div className="flex items-center justify-center gap-2 py-10 text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
            Loading upstream diff...
          </div>
        )}

        {loadError && (
          <div
            role="alert"
            className="rounded-lg border border-rose-500/40 bg-rose-950/30 px-3 py-2 text-rose-200"
          >
            {loadError}
          </div>
        )}

        {repinError && (
          <div
            role="alert"
            className="rounded-lg border border-rose-500/40 bg-rose-950/30 px-3 py-2 text-rose-200"
          >
            {repinError}
          </div>
        )}

        {!loading && diff && (
          <>
            <div className="space-y-1.5 rounded-lg border border-slate-800 bg-slate-950/70 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-mono text-[11px] text-slate-200">
                  {diff.source_registry_id || "(untracked)"} · {diff.source_relpath}
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {diff.source_pin_origin && (
                    <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                      {formatPinOriginLabel(diff)}
                    </span>
                  )}
                  {(diff.source_frozen_ref || diff.current_is_frozen) && (
                    <span className="rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 text-[10px] text-sky-200">
                      frozen copy
                    </span>
                  )}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-3 font-mono text-[10px] text-slate-400">
                <span>
                  Old: {diff.old_hash ? diff.old_hash.slice(0, 12) : "none"}
                </span>
                <span>→</span>
                <span>
                  New: {diff.new_hash ? diff.new_hash.slice(0, 12) : "none"}
                </span>
                {diff.changed ? (
                  <span className="text-amber-300">changed</span>
                ) : (
                  <span className="text-emerald-300">unchanged</span>
                )}
              </div>
            </div>

            {diff.diff_truncated && (
              <div className="rounded border border-amber-500/40 bg-amber-950/30 px-3 py-2 text-[11px] text-amber-200">
                Diff output was truncated at the size limit.
              </div>
            )}

            {diff.available && diff.unified_diff ? (
              <div className="overflow-hidden rounded-lg border border-slate-800">
                <div className="border-b border-slate-800 bg-slate-900/90 px-3 py-1.5 text-[10px] font-semibold text-slate-400">
                  Old Upstream → New Upstream
                </div>
                {renderColoredDiff(diff.unified_diff)}
              </div>
            ) : (
              <div className="rounded-lg border border-slate-800 bg-slate-950/70 px-4 py-6 text-center text-slate-300">
                {diff.message || "No diff available."}
              </div>
            )}
          </>
        )}
      </div>

      <div className="flex items-center justify-end gap-2 border-t border-slate-800 px-4 py-3 text-xs">
        <button
          type="button"
          disabled={repinning}
          onClick={onClose}
          className="rounded border border-slate-700 bg-slate-800 px-3 py-1.5 font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-40"
        >
          Close
        </button>
        {canRepin && (
          <button
            type="button"
            disabled={repinning}
            onClick={() => void handleRepin()}
            className="inline-flex items-center gap-1.5 rounded bg-cyan-600 px-3 py-1.5 font-semibold text-white hover:bg-cyan-500 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {repinning ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <RefreshCw className="h-3.5 w-3.5" />
            )}
            Re-pin to Current Upstream
          </button>
        )}
      </div>
    </ModalShell>
  );
}
