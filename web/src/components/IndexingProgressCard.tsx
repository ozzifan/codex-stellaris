import { AlertCircle, Loader2, RefreshCw } from "lucide-react";
import type { IndexingProgressDto } from "../api/types";

interface IndexingProgressCardProps {
  progress: IndexingProgressDto | null;
  errorMessage?: string | null;
  retrying?: boolean;
  onRetry: () => void;
}

const PHASE_LABELS: Record<IndexingProgressDto["phase"], string> = {
  idle: "Preparing Codex: Stellaris...",
  descriptors: "Scanning mod descriptors...",
  vanilla: "Indexing vanilla game files...",
  mods: "Indexing active mod layers...",
  resolving: "Finalizing mod index...",
  ready: "Index ready",
  error: "Indexing failed",
};

function formatElapsed(elapsedMs: number): string {
  const seconds = Math.max(0, elapsedMs) / 1000;
  if (seconds >= 60) {
    const mins = Math.floor(seconds / 60);
    const rem = (seconds % 60).toFixed(1);
    return `${mins}m ${rem}s`;
  }
  return `${seconds.toFixed(1)}s`;
}

export function IndexingProgressCard({
  progress,
  errorMessage = null,
  retrying = false,
  onRetry,
}: IndexingProgressCardProps) {
  const effectiveError =
    progress?.state === "error" ? (progress.error ?? "Unknown indexing error.") : errorMessage;
  const isError = Boolean(effectiveError);
  const phase = progress?.phase ?? "idle";
  const phaseLabel = isError ? "Indexing failed" : PHASE_LABELS[phase];

  const isDeterminate =
    !isError && phase === "mods" && (progress?.total_layers ?? 0) > 0;
  const completed = progress?.completed_layers ?? 0;
  const total = progress?.total_layers ?? 0;
  const percent = isDeterminate
    ? Math.min(100, Math.max(0, Math.round((completed / total) * 100)))
    : 0;

  const rawLayerName = progress?.current_layer_name;
  const displayLayerName =
    phase === "resolving" && rawLayerName && /conflict/i.test(rawLayerName)
      ? "Finalizing mod index"
      : rawLayerName || "Waiting for worker...";

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-950 p-4 text-slate-100">
      <div className="w-full max-w-lg rounded-xl border border-slate-800 bg-slate-900/95 p-6 shadow-2xl">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-cyan-500/15 ring-1 ring-cyan-400/30">
            <span className="text-sm font-bold tracking-wider text-cyan-300">SC</span>
          </div>
          <div className="min-w-0 flex-1">
            <h1 className="text-base font-semibold tracking-wide text-slate-100">
              Codex: Stellaris
            </h1>
            <p className="text-xs text-slate-400">
              {isError ? "Unable to build mod index" : "Building mod index"}
            </p>
          </div>
          {!isError && (
            <Loader2 className="h-5 w-5 shrink-0 animate-spin text-cyan-400" />
          )}
        </div>

        {isError ? (
          <div className="mt-5 space-y-4">
            <div
              role="alert"
              className="flex items-start gap-2.5 rounded-lg border border-rose-500/40 bg-rose-950/50 p-3.5 text-xs text-rose-200"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
              <div className="min-w-0 flex-1 break-words">{effectiveError}</div>
            </div>
            <div className="flex items-center justify-between">
              <span className="font-mono text-xs text-slate-400">
                Elapsed: {formatElapsed(progress?.elapsed_ms ?? 0)}
              </span>
              <button
                type="button"
                onClick={onRetry}
                disabled={retrying}
                className="inline-flex items-center gap-1.5 rounded-md border border-cyan-400/40 bg-cyan-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-cyan-500 disabled:opacity-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${retrying ? "animate-spin" : ""}`} />
                Retry Index
              </button>
            </div>
          </div>
        ) : (
          <div className="mt-5 space-y-3">
            <div className="flex items-center justify-between gap-2 text-xs">
              <span className="font-medium text-slate-200">{phaseLabel}</span>
              <span className="font-mono text-slate-400">
                {formatElapsed(progress?.elapsed_ms ?? 0)}
              </span>
            </div>

            <div
              role="progressbar"
              aria-label="Indexing progress"
              aria-valuemin={0}
              aria-valuemax={isDeterminate ? total : undefined}
              aria-valuenow={isDeterminate ? completed : undefined}
              className="h-2.5 w-full overflow-hidden rounded-full bg-slate-800 ring-1 ring-slate-700/80"
            >
              {isDeterminate ? (
                <div
                  className="h-full rounded-full bg-cyan-500 transition-all duration-200"
                  style={{ width: `${percent}%` }}
                />
              ) : (
                <div className="h-full w-full animate-pulse rounded-full bg-gradient-to-r from-cyan-600/40 via-cyan-400 to-cyan-600/40" />
              )}
            </div>

            <div className="flex items-center justify-between gap-2 text-[11px] text-slate-400">
              <span className="truncate font-mono text-slate-300">
                {displayLayerName}
              </span>
              {isDeterminate && (
                <span className="shrink-0 font-mono text-cyan-300">
                  {completed} / {total} ({percent}%)
                </span>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
