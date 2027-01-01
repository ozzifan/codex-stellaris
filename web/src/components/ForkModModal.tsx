import { useEffect, useMemo, useRef, useState } from "react";
import { GitFork, Loader2, X } from "lucide-react";
import { api, ApiError } from "../api/client";
import type { ForkModResponse } from "../api/types";
import { ModalShell } from "./ModalShell";

interface ForkModModalProps {
  open: boolean;
  registryId: string;
  modName: string;
  workshopId: string;
  finalized: boolean;
  onClose: () => void;
  onForked: (res: ForkModResponse) => Promise<void> | void;
  onNotify?: (kind: "ok" | "err" | "warn", text: string) => void;
}

function defaultForkSlug(modName: string, workshopId: string): string {
  const base = modName
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 40)
    .replace(/[_-]+$/g, "");
  const safeBase = base || `mod_${workshopId || "local"}`;
  return `${safeBase}_fork`;
}

function formatForkSummaryToast(res: ForkModResponse): { kind: "ok" | "warn"; text: string } {
  const parts: string[] = [`Forked "${res.name}" (${res.registry_id}).`];

  if (res.failed_step) {
    parts.push(`Partial failure at step: ${res.failed_step}.`);
  } else if (res.swapped_in_playset) {
    parts.push("Swapped into active playset.");
  } else if (res.swap_skipped_reason && res.swap_skipped_reason !== "not_requested") {
    parts.push(`Not swapped (${res.swap_skipped_reason.replace(/_/g, " ")}).`);
  }

  parts.push(`Copied ${res.copied_links_count} load-after link(s).`);

  if (res.skipped_cycle_copies > 0) {
    parts.push(`Skipped ${res.skipped_cycle_copies} cycle link(s).`);
  }
  if (res.skipped_limit_copies > 0) {
    parts.push(`Skipped ${res.skipped_limit_copies} link(s) due to limit.`);
  }
  if (res.warnings.length > 0) {
    parts.push(res.warnings.join(" "));
  }
  if (res.launcher_notice) {
    parts.push(res.launcher_notice);
  }

  const hasWarn =
    Boolean(res.failed_step) ||
    res.warnings.length > 0 ||
    res.skipped_cycle_copies > 0 ||
    res.skipped_limit_copies > 0;
  return { kind: hasWarn ? "warn" : "ok", text: parts.join(" ") };
}

export function ForkModModal({
  open,
  registryId,
  modName,
  workshopId,
  finalized,
  onClose,
  onForked,
  onNotify,
}: ForkModModalProps) {
  const [displayName, setDisplayName] = useState("");
  const [customSlug, setCustomSlug] = useState("");
  const [swapInPlayset, setSwapInPlayset] = useState(!finalized);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const wasOpenRef = useRef(false);

  useEffect(() => {
    const justOpened = open && !wasOpenRef.current;
    wasOpenRef.current = open;
    if (!justOpened) return;
    setDisplayName(`${modName} (Fork)`);
    setCustomSlug("");
    setSwapInPlayset(!finalized);
    setSubmitting(false);
    setError(null);
  }, [open, modName, finalized, registryId]);

  const fallbackSlug = useMemo(
    () => defaultForkSlug(modName, workshopId),
    [modName, workshopId],
  );
  const effectiveSlug = customSlug.trim() || fallbackSlug;
  const effectiveSwap = finalized ? false : swapInPlayset;

  if (!open) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    setSubmitting(true);
    setError(null);
    let res: ForkModResponse;
    try {
      const trimmedName = displayName.trim();
      res = await api.forkMod({
        registry_id: registryId,
        custom_name: trimmedName || undefined,
        slug: effectiveSlug,
        swap_in_active_playset: effectiveSwap,
      });
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to fork mod.");
      setSubmitting(false);
      return;
    }

    const toast = formatForkSummaryToast(res);
    onNotify?.(toast.kind, toast.text);
    setSubmitting(false);
    onClose();
    try {
      await onForked(res);
    } catch (err) {
      onNotify?.(
        "warn",
        err instanceof Error
          ? `Fork created, but refresh failed: ${err.message}`
          : "Fork created, but failed to refresh view.",
      );
    }
  };

  return (
    <ModalShell
      ariaLabel={`Fork ${modName} Locally`}
      onClose={onClose}
      closeDisabled={submitting}
      backdropClassName="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm"
      panelClassName="w-full max-w-lg rounded-xl border border-slate-700 bg-slate-900 p-5 shadow-2xl"
    >
      <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4 text-xs">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            <GitFork className="h-4 w-4 text-cyan-400" />
            <div>
              <h2 className="text-sm font-semibold text-slate-100">Fork Mod Locally</h2>
              <p className="text-[11px] text-slate-400">
                Create an editable local copy of <span className="text-slate-200">{modName}</span>
              </p>
            </div>
          </div>
          <button
            type="button"
            aria-label="Close fork dialog"
            disabled={submitting}
            onClick={onClose}
            className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-50"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-3">
          <div>
            <label htmlFor="fork-display-name" className="mb-1 block text-[11px] font-medium text-slate-300">
              Display name
            </label>
            <input
              id="fork-display-name"
              type="text"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder={`${modName} (Fork)`}
              className="w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
            />
          </div>

          <div>
            <div className="mb-1 flex items-center justify-between gap-2">
              <label htmlFor="fork-custom-slug" className="text-[11px] font-medium text-slate-300">
                Custom slug (optional)
              </label>
              <span className="font-mono text-[10px] text-slate-400">
                mod/{effectiveSlug}.mod
              </span>
            </div>
            <input
              id="fork-custom-slug"
              type="text"
              value={customSlug}
              onChange={(e) => setCustomSlug(e.target.value)}
              placeholder={fallbackSlug}
              className="w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
            />
          </div>

          <label
            className={`flex items-start gap-2 rounded-md border border-slate-800 bg-slate-950/60 p-2.5 ${
              finalized ? "cursor-not-allowed opacity-70" : "cursor-pointer"
            }`}
          >
            <input
              type="checkbox"
              checked={effectiveSwap}
              disabled={finalized || submitting}
              onChange={(e) => setSwapInPlayset(e.target.checked)}
              className="mt-0.5 h-3.5 w-3.5 rounded accent-cyan-500 disabled:cursor-not-allowed"
            />
            <span className="space-y-0.5">
              <span className="block font-medium text-slate-200">
                Swap into active playset at current load-order position
              </span>
              {finalized && (
                <span className="block text-[11px] text-amber-300">
                  Un-finalize playset to swap in a fork — fork will still be created.
                </span>
              )}
            </span>
          </label>
        </div>

        <ul className="space-y-1 rounded-md border border-slate-800 bg-slate-950/50 px-3 py-2.5 text-[11px] text-slate-400 list-disc pl-6">
          <li>Creates a true copy (uses the pinned frozen snapshot if active playset pins this mod).</li>
          <li>
            Copies <span className="font-mono text-slate-300">notes</span>,{" "}
            <span className="font-mono text-slate-300">load_after</span>, and dismissed suggestions,
            plus other mods&apos; <span className="font-mono text-slate-300">load_after</span> links
            (originals are kept for other playsets).
          </li>
          <li>Local forks are not frozen by Finalize.</li>
          <li>
            Historical campaigns may fall back to{" "}
            <span className="font-mono text-slate-300">recorded_order</span> after swapping.
          </li>
          <li>The original Steam Workshop mod is left untouched.</li>
        </ul>

        {error && (
          <div
            role="alert"
            className="rounded-md border border-rose-500/40 bg-rose-950/40 px-3 py-2 text-[11px] text-rose-200"
          >
            {error}
          </div>
        )}

        <div className="flex justify-end gap-2 pt-1">
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            className="rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-700 disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={submitting}
            className="inline-flex items-center gap-1.5 rounded-md bg-cyan-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
          >
            {submitting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {submitting ? "Forking…" : "Create Local Fork"}
          </button>
        </div>
      </form>
    </ModalShell>
  );
}
