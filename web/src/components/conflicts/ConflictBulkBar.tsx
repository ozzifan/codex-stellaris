import { Check, CheckCheck, Loader2, RotateCcw, X } from "lucide-react";

interface ConflictBulkBarProps {
  selectedCount: number;
  selectedUnacceptedCount: number;
  selectedAcceptedCount: number;
  unacceptedCount: number;
  acceptedCount: number;
  includeAccepted: boolean;
  busy: boolean;
  filterPending?: boolean;
  onAcceptSelected: () => void;
  onUnacceptSelected: () => void;
  onClearSelection: () => void;
  onAcceptAllFiltered: () => void;
  onUnacceptAllFiltered: () => void;
}

export function ConflictBulkBar({
  selectedCount,
  selectedUnacceptedCount,
  selectedAcceptedCount,
  unacceptedCount,
  acceptedCount,
  includeAccepted,
  busy,
  filterPending = false,
  onAcceptSelected,
  onUnacceptSelected,
  onClearSelection,
  onAcceptAllFiltered,
  onUnacceptAllFiltered,
}: ConflictBulkBarProps) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-slate-800 bg-slate-950/80 px-4 py-2 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-[11px] text-slate-300">{selectedCount} selected</span>

        <button
          type="button"
          disabled={busy || selectedUnacceptedCount === 0}
          onClick={onAcceptSelected}
          className="inline-flex items-center gap-1 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 text-[11px] font-semibold text-emerald-200 hover:bg-emerald-500/25 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {busy ? <Loader2 className="h-3 w-3 animate-spin" /> : <Check className="h-3 w-3" />}
          Accept Selected ({selectedUnacceptedCount})
        </button>

        <button
          type="button"
          disabled={busy || selectedAcceptedCount === 0}
          onClick={onUnacceptSelected}
          className="inline-flex items-center gap-1 rounded-md border border-amber-500/40 bg-amber-500/15 px-2.5 py-1 text-[11px] font-semibold text-amber-200 hover:bg-amber-500/25 disabled:cursor-not-allowed disabled:opacity-40"
        >
          <RotateCcw className="h-3 w-3" />
          Unaccept Selected ({selectedAcceptedCount})
        </button>

        <button
          type="button"
          disabled={busy || selectedCount === 0}
          onClick={onClearSelection}
          className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800/80 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
        >
          <X className="h-3 w-3" />
          Clear Selection
        </button>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={busy || filterPending || unacceptedCount === 0}
          onClick={onAcceptAllFiltered}
          className="inline-flex items-center gap-1.5 rounded-md border border-cyan-500/40 bg-cyan-500/15 px-2.5 py-1 text-[11px] font-semibold text-cyan-200 hover:bg-cyan-500/25 disabled:cursor-not-allowed disabled:opacity-40"
        >
          <CheckCheck className="h-3.5 w-3.5" />
          Accept All Matching Filter ({unacceptedCount})
        </button>

        {includeAccepted && acceptedCount > 0 && (
          <button
            type="button"
            disabled={busy || filterPending}
            onClick={onUnacceptAllFiltered}
            className="inline-flex items-center gap-1.5 rounded-md border border-rose-500/40 bg-rose-500/15 px-2.5 py-1 text-[11px] font-semibold text-rose-200 hover:bg-rose-500/25 disabled:cursor-not-allowed disabled:opacity-40"
          >
            <RotateCcw className="h-3 w-3" />
            Unaccept All Matching Filter ({acceptedCount})
          </button>
        )}
      </div>
    </div>
  );
}
