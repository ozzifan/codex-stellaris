import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  ArrowUpDown,
  ChevronDown,
  ChevronRight,
  Info,
  Loader2,
  X,
} from "lucide-react";
import { api, ApiError } from "../../api/client";
import type {
  ConflictRecordDto,
  ProvenanceEntryDto,
  RelativeReorderResponse,
} from "../../api/types";
import { ModalShell } from "../ModalShell";

type MoveDirection = "loser_after_winner" | "winner_before_loser";

interface ReorderPreviewModalProps {
  conflict: ConflictRecordDto;
  activePlaysetSlug: string;
  winner: ProvenanceEntryDto;
  eligibleLosers: ProvenanceEntryDto[];
  onClose: () => void;
  onApplied: (res: RelativeReorderResponse) => Promise<void> | void;
}

export function ReorderPreviewModal({
  conflict,
  activePlaysetSlug,
  winner,
  eligibleLosers,
  onClose,
  onApplied,
}: ReorderPreviewModalProps) {
  const [selectedLoserReg, setSelectedLoserReg] = useState<string>(
    eligibleLosers[0]?.registry_id ?? "",
  );
  const [direction, setDirection] = useState<MoveDirection>("loser_after_winner");
  const [overrideChecked, setOverrideChecked] = useState(false);
  const [samplesExpanded, setSamplesExpanded] = useState(false);

  const [preview, setPreview] = useState<RelativeReorderResponse | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [applying, setApplying] = useState(false);
  const [applyError, setApplyError] = useState<string | null>(null);
  const [applyRefusedByLink, setApplyRefusedByLink] = useState(false);
  // Bumped when Apply is refused (409) so the preview is recomputed against the current playset.
  const [previewNonce, setPreviewNonce] = useState(0);
  const [refreshNotice, setRefreshNotice] = useState<string | null>(null);

  const reqSeqRef = useRef(0);

  const selectedLoser =
    eligibleLosers.find((l) => l.registry_id === selectedLoserReg) ?? eligibleLosers[0];

  const movePayload =
    direction === "loser_after_winner"
      ? {
          registry_id: selectedLoser?.registry_id ?? "",
          relation: "after" as const,
          target_registry_id: winner.registry_id,
        }
      : {
          registry_id: winner.registry_id,
          relation: "before" as const,
          target_registry_id: selectedLoser?.registry_id ?? "",
        };

  useEffect(() => {
    if (!movePayload.registry_id || !movePayload.target_registry_id) return;
    let cancelled = false;
    const seq = ++reqSeqRef.current;
    setPreviewLoading(true);
    setPreviewError(null);
    setApplyError(null);
    setApplyRefusedByLink(false);

    api
      .reorderPlaysetRelative(activePlaysetSlug, {
        registry_id: movePayload.registry_id,
        relation: movePayload.relation,
        target_registry_id: movePayload.target_registry_id,
        dry_run: true,
      })
      .then((res) => {
        if (!cancelled && seq === reqSeqRef.current) {
          setPreview(res);
        }
      })
      .catch((err) => {
        if (!cancelled && seq === reqSeqRef.current) {
          setPreviewError(
            err instanceof ApiError ? err.detail : "Failed to compute load-order impact preview.",
          );
          setPreview(null);
        }
      })
      .finally(() => {
        if (!cancelled && seq === reqSeqRef.current) {
          setPreviewLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [
    activePlaysetSlug,
    movePayload.registry_id,
    movePayload.relation,
    movePayload.target_registry_id,
    previewNonce,
  ]);

  const hasViolations = Boolean(
    preview &&
      (preview.new_late_dependencies.length > 0 || preview.replace_path_crossings > 0),
  );
  const undoneByLink = Boolean(preview?.undone_by_link);
  const linkRefused = undoneByLink || applyRefusedByLink;

  const handleSelectLoser = (nextReg: string) => {
    setSelectedLoserReg(nextReg);
    setOverrideChecked(false);
    setRefreshNotice(null);
  };

  const handleSelectDirection = (nextDir: MoveDirection) => {
    if (nextDir === direction) return;
    setDirection(nextDir);
    setOverrideChecked(false);
    setRefreshNotice(null);
  };

  const handleApply = async () => {
    if (!preview) return;
    setApplying(true);
    setApplyError(null);
    setApplyRefusedByLink(false);
    setRefreshNotice(null);
    try {
      const res = await api.reorderPlaysetRelative(activePlaysetSlug, {
        registry_id: movePayload.registry_id,
        relation: movePayload.relation,
        target_registry_id: movePayload.target_registry_id,
        dry_run: false,
        allow_dependency_violation: overrideChecked,
      });
      await onApplied(res);
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        if (err.preview?.undone_by_link === true) {
          setApplyError(err.detail);
          setApplyRefusedByLink(true);
        } else {
          // The playset or its warnings changed since the preview: refresh it so the user sees
          // the current impact (and the override checkbox if it is now needed) before retrying.
          setOverrideChecked(false);
          setRefreshNotice(
            "The load order changed since this preview, so it has been refreshed. Check it and apply again.",
          );
          setPreviewNonce((n) => n + 1);
        }
      } else {
        setApplyError(err instanceof ApiError ? err.detail : "Failed to apply load-order move.");
      }
    } finally {
      setApplying(false);
    }
  };

  return (
    <ModalShell
      ariaLabel={`Preview load-order flip for ${conflict.key}`}
      onClose={onClose}
      closeDisabled={applying}
      backdropClassName="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-xs"
      panelClassName="w-full max-w-2xl rounded-xl border border-slate-700 bg-slate-900 shadow-2xl"
    >
      {/* Header */}
      <div className="flex items-start justify-between gap-3 border-b border-slate-800 px-5 py-4">
        <div className="min-w-0 space-y-1">
          <div className="flex items-center gap-2 text-sm font-semibold text-slate-100">
            <ArrowUpDown className="h-4 w-4 text-amber-400" />
            <span>Preview Load-Order Flip</span>
          </div>
          <p className="truncate font-mono text-xs text-slate-400" title={conflict.key}>
            {conflict.key}
          </p>
        </div>
        <button
          type="button"
          disabled={applying}
          onClick={onClose}
          className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-40"
          title="Close preview"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Body */}
      <div className="max-h-[75vh] space-y-4 overflow-y-auto p-5 text-xs">
        {eligibleLosers.length > 1 && (
          <div className="space-y-1.5">
            <label
              htmlFor="reorder-loser-select"
              className="block font-semibold text-slate-300"
            >
              Overridden Mod to Flip Against &quot;{winner.mod_name}&quot;
            </label>
            <select
              id="reorder-loser-select"
              aria-label="Overridden Mod to Flip"
              value={selectedLoser?.registry_id ?? ""}
              onChange={(e) => handleSelectLoser(e.target.value)}
              disabled={applying}
              className="w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
            >
              {eligibleLosers.map((l) => (
                <option key={l.registry_id} value={l.registry_id}>
                  {l.mod_name} (L{l.layer_index})
                </option>
              ))}
            </select>
          </div>
        )}

        {/* Candidate Move Selector */}
        {selectedLoser && (
          <div className="space-y-2">
            <div className="font-semibold text-slate-300">Choose Load-Order Move</div>
            <div className="grid grid-cols-1 gap-2">
              <button
                type="button"
                disabled={applying}
                aria-pressed={direction === "loser_after_winner"}
                onClick={() => handleSelectDirection("loser_after_winner")}
                className={`flex items-center justify-between rounded-lg border px-3.5 py-2.5 text-left transition ${
                  direction === "loser_after_winner"
                    ? "border-cyan-400/60 bg-cyan-500/15 text-cyan-100"
                    : "border-slate-800 bg-slate-950/60 text-slate-300 hover:border-slate-700"
                }`}
              >
                <span className="font-medium">
                  Move &quot;{selectedLoser.mod_name}&quot; after &quot;{winner.mod_name}&quot;
                </span>
                <span className="ml-2 shrink-0 rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                  Later Wins
                </span>
              </button>

              <button
                type="button"
                disabled={applying}
                aria-pressed={direction === "winner_before_loser"}
                onClick={() => handleSelectDirection("winner_before_loser")}
                className={`flex items-center justify-between rounded-lg border px-3.5 py-2.5 text-left transition ${
                  direction === "winner_before_loser"
                    ? "border-cyan-400/60 bg-cyan-500/15 text-cyan-100"
                    : "border-slate-800 bg-slate-950/60 text-slate-300 hover:border-slate-700"
                }`}
              >
                <span className="font-medium">
                  Move &quot;{winner.mod_name}&quot; before &quot;{selectedLoser.mod_name}&quot;
                </span>
                <span className="ml-2 shrink-0 rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                  Earlier Loses
                </span>
              </button>
            </div>
          </div>
        )}

        {/* Dry-run Impact Metrics */}
        {previewLoading ? (
          <div className="flex items-center justify-center gap-2 rounded-lg border border-slate-800 bg-slate-950/60 py-8 text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
            Simulating full playset VFS &amp; dependency impact...
          </div>
        ) : previewError ? (
          <div className="flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-950/40 px-3.5 py-2.5 text-rose-200">
            <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
            <span>{previewError}</span>
          </div>
        ) : preview ? (
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
              <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                <div className="text-[10px] uppercase tracking-wider text-slate-400">
                  Pair Conflicts Flipped
                </div>
                <div className="mt-1 font-mono text-lg font-bold text-cyan-300">
                  {preview.pair_conflicts_flipped}
                </div>
              </div>

              <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                <div className="text-[10px] uppercase tracking-wider text-slate-400">
                  3rd-Mod File Changes
                </div>
                <div
                  className={`mt-1 font-mono text-lg font-bold ${
                    preview.collateral_file_winner_changes > 0
                      ? "text-amber-300"
                      : "text-slate-200"
                  }`}
                >
                  {preview.collateral_file_winner_changes}
                </div>
              </div>

              <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                <div className="text-[10px] uppercase tracking-wider text-slate-400">
                  3rd-Mod Object Changes
                </div>
                <div
                  className={`mt-1 font-mono text-lg font-bold ${
                    preview.collateral_object_winner_changes > 0
                      ? "text-amber-300"
                      : "text-slate-200"
                  }`}
                >
                  {preview.collateral_object_winner_changes}
                </div>
              </div>

              <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                <div className="text-[10px] uppercase tracking-wider text-slate-400">
                  Resurfaced Accepted
                </div>
                <div
                  className={`mt-1 font-mono text-lg font-bold ${
                    preview.resurfaced_accepted_conflicts > 0
                      ? "text-amber-300"
                      : "text-slate-200"
                  }`}
                >
                  {preview.resurfaced_accepted_conflicts}
                </div>
              </div>
            </div>

            {preview.collateral_file_samples.length > 0 && (
              <div className="rounded-lg border border-slate-800 bg-slate-950/60">
                <button
                  type="button"
                  onClick={() => setSamplesExpanded((prev) => !prev)}
                  className="flex w-full items-center justify-between px-3 py-2 text-left text-[11px] font-semibold text-slate-300 hover:bg-slate-800/50"
                >
                  <span className="inline-flex items-center gap-1.5">
                    {samplesExpanded ? (
                      <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
                    )}
                    Collateral File Winner Samples ({preview.collateral_file_samples.length})
                  </span>
                  <span className="text-[10px] font-normal text-slate-400">
                    {samplesExpanded ? "Hide" : "Expand"}
                  </span>
                </button>
                {samplesExpanded && (
                  <div className="divide-y divide-slate-800/70 border-t border-slate-800 px-3 py-2 font-mono text-[11px]">
                    {preview.collateral_file_samples.map((s) => (
                      <div
                        key={s.relpath}
                        className="flex flex-wrap items-center justify-between gap-2 py-1"
                      >
                        <span className="truncate text-slate-200">{s.relpath}</span>
                        <span className="inline-flex items-center gap-1 text-[10px] text-slate-400">
                          <span>{s.before_mod}</span>
                          <ArrowRight className="h-3 w-3 text-slate-500" />
                          <span className="text-amber-300">{s.after_mod}</span>
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {preview.undone_by_link && (
              <div className="flex items-start gap-2 rounded-lg border border-amber-500/50 bg-amber-950/40 p-3.5 text-amber-100">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                <div className="space-y-1">
                  <div className="font-semibold text-amber-200">
                    Blocked by Always Load After Link
                  </div>
                  <p className="text-[11px] text-amber-200/90">
                    {preview.undone_by_link_detail ||
                      "This reorder would be undone by an active Always Load After link."}
                  </p>
                </div>
              </div>
            )}

            {!preview.undone_by_link && (preview.link_moves?.length ?? 0) > 0 && (
              <div className="flex items-start gap-2 rounded-lg border border-cyan-500/35 bg-cyan-950/30 px-3 py-2 text-[11px] text-cyan-100">
                <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-cyan-400" />
                <div className="space-y-1">
                  <div className="font-semibold text-cyan-200">
                    Linked mod(s) that will move along
                  </div>
                  <ul className="list-inside list-disc space-y-0.5 text-cyan-100/90">
                    {(preview.link_moves ?? []).map((m) => (
                      <li key={`${m.registry_id}->${m.anchor_registry_id}`}>
                        {m.mod_name} below {m.anchor_mod_name}
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            )}

            {hasViolations && (
              <div className="space-y-2.5 rounded-lg border border-rose-500/50 bg-rose-950/40 p-3.5 text-rose-100">
                <div className="flex items-start gap-2">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
                  <div className="space-y-1">
                    <div className="font-semibold text-rose-200">
                      Declared Dependency / replace_path Warning
                    </div>
                    <ul className="list-inside list-disc space-y-0.5 text-[11px] text-rose-200/90">
                      {preview.new_late_dependencies.map((d) => (
                        <li key={`${d.registry_id}->${d.depends_on_registry_id}`}>
                          &quot;{d.mod}&quot; declares dependency on &quot;{d.depends_on}&quot;
                        </li>
                      ))}
                      {preview.replace_path_crossings > 0 && (
                        <li>
                          Crosses {preview.replace_path_crossings} declared{" "}
                          <code className="font-mono">replace_path</code> folder boundary
                          {preview.replace_path_crossings === 1 ? "" : "s"}
                        </li>
                      )}
                    </ul>
                  </div>
                </div>

                <label className="flex cursor-pointer items-center gap-2 border-t border-rose-500/30 pt-2.5 text-xs font-medium text-rose-100 select-none">
                  <input
                    type="checkbox"
                    checked={overrideChecked}
                    onChange={(e) => setOverrideChecked(e.target.checked)}
                    disabled={applying}
                    className="h-3.5 w-3.5 rounded border-rose-400/60 bg-slate-950 text-rose-500 focus:ring-rose-500"
                  />
                  <span>Override dependency / replace_path warning</span>
                </label>
              </div>
            )}

            {preview.invalidates_caches && (
              <div className="flex items-start gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-[11px] text-slate-400">
                <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-cyan-400" />
                <span>
                  Applying saves an Undo snapshot automatically and resets cached Script Impact and
                  Disabled-Mod Triage scans.
                </span>
              </div>
            )}
          </div>
        ) : null}

        {refreshNotice && !applyError && (
          <div className="flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-950/40 px-3.5 py-2 text-amber-200">
            <AlertCircle className="h-4 w-4 shrink-0 text-amber-400" />
            <span>{refreshNotice}</span>
          </div>
        )}

        {applyError && (
          <div className="flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-950/40 px-3.5 py-2 text-rose-200">
            <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
            <span>{applyError}</span>
          </div>
        )}
      </div>

      {/* Footer */}
      <div className="flex items-center justify-end gap-2 border-t border-slate-800 px-5 py-3.5">
        <button
          type="button"
          disabled={applying}
          onClick={onClose}
          className="rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-700 disabled:opacity-40"
        >
          Cancel
        </button>
        <button
          type="button"
          disabled={
            applying ||
            previewLoading ||
            !preview ||
            linkRefused ||
            (hasViolations && !overrideChecked)
          }
          onClick={() => void handleApply()}
          className="inline-flex items-center gap-1.5 rounded-md bg-cyan-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {applying && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          Apply Load-Order Move
        </button>
      </div>
    </ModalShell>
  );
}
