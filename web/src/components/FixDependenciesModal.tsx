import { useEffect, useState } from "react";
import { ModalShell } from "./ModalShell";
import { AlertCircle, AlertTriangle, ArrowRight, CheckCircle2, Sparkles, X } from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  DependencyFixPreviewResponse,
  DependencyFixStrategy,
} from "../api/types";

interface FixDependenciesModalProps {
  open: boolean;
  playsetSlug: string | null;
  playsetName: string;
  simpleMode?: boolean;
  onClose: () => void;
  onApplied: (message: string) => Promise<void> | void;
}

const STRATEGIES: Array<{ id: DependencyFixStrategy; label: string; hint: string }> = [
  {
    id: "minimal",
    label: "Minimal (Auto)",
    hint: "Picks whichever strategy moves fewer mods",
  },
  {
    id: "move_requirements_up",
    label: "Move Requirements Up",
    hint: "Moves base mods above their dependents",
  },
  {
    id: "move_dependents_down",
    label: "Move Dependents Down",
    hint: "Moves late dependents below their requirements",
  },
];

export function FixDependenciesModal({
  open,
  playsetSlug,
  playsetName,
  simpleMode = false,
  onClose,
  onApplied,
}: FixDependenciesModalProps) {
  const [strategy, setStrategy] = useState<DependencyFixStrategy>("minimal");
  const [preview, setPreview] = useState<DependencyFixPreviewResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [applying, setApplying] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !playsetSlug) return;
    let cancelled = false;
    setLoading(true);
    setErrorMsg(null);
    api
      .previewFixDependencies(playsetSlug, strategy, !simpleMode)
      .then((res) => {
        if (!cancelled) setPreview(res);
      })
      .catch((err) => {
        if (!cancelled) {
          setPreview(null);
          setErrorMsg(
            err instanceof ApiError ? err.detail : "Failed to preview dependency fix.",
          );
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, playsetSlug, strategy, simpleMode]);

  if (!open) return null;

  const handleApply = async () => {
    if (!playsetSlug) return;
    setApplying(true);
    setErrorMsg(null);
    try {
      const res = await api.applyFixDependencies(playsetSlug, strategy);
      await onApplied(
        res.applied
          ? `Applied ${res.plan.moves.length} dependency move(s) to ${playsetName}.`
          : `No dependency moves needed for ${playsetName}.`,
      );
      onClose();
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.detail : "Failed to apply dependency fix.");
    } finally {
      setApplying(false);
    }
  };

  return (
    <ModalShell
      ariaLabel="Fix Late Dependencies"
      onClose={onClose}
      closeDisabled={applying}
      backdropClassName="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-xs"
      panelClassName="flex max-h-[88vh] w-full max-w-2xl flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl"
    >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-cyan-400" />
            <div>
              <h2 className="text-sm font-semibold text-slate-100">Fix Late Dependencies</h2>
              <p className="text-[11px] text-slate-400">
                Minimal-movement topological sort for{" "}
                <span className="font-medium text-slate-200">{playsetName}</span>
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close fix dependencies modal"
            className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Strategy Selector */}
        <div className="border-b border-slate-800 bg-slate-950/50 px-5 py-3">
          <div className="flex flex-wrap items-center gap-1.5">
            {STRATEGIES.map((s) => (
              <button
                key={s.id}
                type="button"
                onClick={() => setStrategy(s.id)}
                title={s.hint}
                className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                  strategy === s.id
                    ? "bg-cyan-600/25 text-cyan-300 ring-1 ring-cyan-500/40"
                    : "border border-slate-800 bg-slate-900 text-slate-400 hover:text-slate-200"
                }`}
              >
                {s.label}
              </button>
            ))}
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 space-y-3 overflow-y-auto px-5 py-4">
          {errorMsg && (
            <div className="flex items-start gap-2 rounded-md border border-rose-500/40 bg-rose-500/10 p-2.5 text-xs text-rose-200">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
              <span>{errorMsg}</span>
            </div>
          )}

          {loading ? (
            <div className="py-10 text-center text-xs text-slate-400">
              Computing minimal dependency moves...
            </div>
          ) : preview ? (
            <>
              {/* Summary Strip */}
              <div className="grid grid-cols-3 gap-2 rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs">
                <div>
                  <div className="text-[11px] text-slate-400">Late Dependencies</div>
                  <div className="font-mono text-sm font-semibold text-slate-100">
                    {preview.initial_late_count}{" "}
                    <span className="text-slate-500">→</span>{" "}
                    <span
                      className={
                        preview.remaining_late_count === 0
                          ? "text-emerald-300"
                          : "text-amber-300"
                      }
                    >
                      {preview.remaining_late_count}
                    </span>
                  </div>
                </div>
                <div>
                  <div className="text-[11px] text-slate-400">Proposed Moves</div>
                  <div className="font-mono text-sm font-semibold text-cyan-300">
                    {preview.moves.length}
                  </div>
                </div>
                <div>
                  <div className="text-[11px] text-slate-400">Strategy Used</div>
                  <div className="truncate font-mono text-xs font-medium text-slate-200">
                    {preview.strategy_used}
                  </div>
                </div>
              </div>

              {/* What-If Conflict Delta */}
              {preview.whatif_summary && (
                <div className="flex flex-wrap items-center gap-3 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-xs">
                  <span className="font-semibold text-slate-300">What-If Conflict Delta:</span>
                  <span className="font-mono text-emerald-300">
                    Resolved: {preview.whatif_summary.resolved_conflicts_count ?? 0}
                  </span>
                  <span className="font-mono text-rose-300">
                    New Conflicts: {preview.whatif_summary.new_conflicts_count ?? 0}
                  </span>
                  <span className="font-mono text-amber-300">
                    Winner Changed: {preview.whatif_summary.winner_changed_count ?? 0}
                  </span>
                </div>
              )}

              {/* Cycle Warnings */}
              {preview.cycles.length > 0 && (
                <div className="space-y-1 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-200">
                  <div className="flex items-center gap-1.5 font-semibold text-amber-300">
                    <AlertTriangle className="h-3.5 w-3.5" />
                    Dependency cycle(s) detected (excluded from automatic moves)
                  </div>
                  {preview.cycles.map((cycle, idx) => (
                    <div key={idx} className="font-mono text-[11px] text-amber-100/90">
                      {cycle.join(" → ")}
                    </div>
                  ))}
                </div>
              )}

              {/* Proposed Moves */}
              {preview.moves.length === 0 ? (
                <div className="flex items-center justify-center gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 py-8 text-xs text-emerald-200">
                  <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                  <span>All resolvable dependencies are already in valid load order.</span>
                </div>
              ) : (
                <div className="space-y-1.5">
                  {preview.moves.map((m) => (
                    <div
                      key={`${m.registry_id}-${m.from_pos}-${m.to_pos}`}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-xs"
                    >
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="truncate font-medium text-slate-100">
                            {m.mod_name}
                          </span>
                          {m.match_kind !== "exact" && (
                            <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 font-mono text-[10px] text-amber-300">
                              {m.match_kind}
                            </span>
                          )}
                        </div>
                        <div className="truncate text-[11px] text-slate-400">
                          {m.direction === "up" ? "before" : "after"}{" "}
                          <span className="text-slate-300">{m.anchor_mod_name}</span>
                          {m.dependencies.length > 0 && (
                            <span className="text-slate-500">
                              {" "}
                              ({m.dependencies.join(", ")})
                            </span>
                          )}
                        </div>
                      </div>

                      <div className="flex shrink-0 items-center gap-1.5 font-mono text-[11px]">
                        <span className="text-slate-400">#{m.from_pos}</span>
                        <ArrowRight className="h-3 w-3 text-slate-500" />
                        <span className="font-semibold text-cyan-300">#{m.to_pos}</span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </>
          ) : null}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-end gap-2 border-t border-slate-800 px-5 py-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={loading || applying || !preview || preview.moves.length === 0}
            onClick={() => void handleApply()}
            className="inline-flex items-center gap-1.5 rounded-md bg-cyan-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
          >
            <Sparkles className="h-3.5 w-3.5" />
            {applying ? "Applying..." : "Apply Fix"}
          </button>
        </div>
    </ModalShell>
  );
}
