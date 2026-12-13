import { useEffect, useState } from "react";
import { AlertCircle, Check, GitMerge, Loader2, RotateCcw, X } from "lucide-react";
import { api, ApiError } from "../api/client";
import type { ConflictRecordDto, PatchDetail, PatchEntryDto } from "../api/types";

interface ManualMergeModalProps {
  open: boolean;
  conflict: ConflictRecordDto;
  patchSlug: string;
  patchName: string;
  leftLabel: string;
  rightLabel: string;
  leftLayer: number;
  rightLayer: number;
  leftText: string;
  rightText: string;
  initialSeedSide?: "left" | "right";
  onClose: () => void;
  onSaved: (result: { entry: PatchEntryDto; patch: PatchDetail }) => void | Promise<void>;
}

export function ManualMergeModal({
  open,
  conflict,
  patchSlug,
  patchName,
  leftLabel,
  rightLabel,
  leftLayer,
  rightLayer,
  leftText,
  rightText,
  initialSeedSide = "right",
  onClose,
  onSaved,
}: ManualMergeModalProps) {
  const [seedSide, setSeedSide] = useState<"left" | "right">(initialSeedSide);
  const [content, setContent] = useState<string>("");
  const [targetFilename, setTargetFilename] = useState<string>("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [blockingRelpath, setBlockingRelpath] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setSeedSide(initialSeedSide);
    setContent(initialSeedSide === "left" ? leftText : rightText);
    setTargetFilename("");
    setError(null);
    setBlockingRelpath(null);
  }, [open, initialSeedSide, leftText, rightText, conflict.conflict_id]);

  if (!open) return null;

  const referenceLabel = seedSide === "left" ? rightLabel : leftLabel;
  const referenceText = seedSide === "left" ? rightText : leftText;
  const activeSourceLabel = seedSide === "left" ? leftLabel : rightLabel;
  const activeSourceLayer = seedSide === "left" ? leftLayer : rightLayer;

  const handleSeedFrom = (side: "left" | "right") => {
    setSeedSide(side);
    setContent(side === "left" ? leftText : rightText);
  };

  const handleSave = async () => {
    setSaving(true);
    setError(null);
    setBlockingRelpath(null);
    try {
      const res = await api.resolveConflictToPatch(patchSlug, {
        conflict_id: conflict.conflict_id,
        source_layer: activeSourceLayer,
        custom_content: content,
        target_filename: targetFilename.trim() ? targetFilename.trim() : null,
      });
      await onSaved(res);
      onClose();
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.detail);
        setBlockingRelpath(err.blockingRelpath);
      } else {
        setError("Failed to commit manual merge to patch.");
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-xs">
      <div className="flex h-[88vh] w-full max-w-6xl flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl">
        {/* Header */}
        <div className="flex items-start justify-between gap-4 border-b border-slate-800 px-5 py-3.5">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <GitMerge className="h-4 w-4 text-cyan-400" />
              <h2 className="text-sm font-semibold text-slate-100">
                Manual Merge &amp; Edit
              </h2>
              <span className="rounded border border-cyan-500/35 bg-cyan-500/15 px-2 py-0.5 font-mono text-[11px] text-cyan-300">
                {patchName}
              </span>
              <span className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-300">
                {conflict.rule}
              </span>
            </div>
            <p className="truncate font-mono text-xs text-slate-400">
              {conflict.category} • {conflict.key}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={saving}
            className="rounded-md p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-50"
            title="Close manual merge"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Controls Bar */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 bg-slate-950/60 px-5 py-2.5 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-slate-400">Seed editor from:</span>
            <button
              type="button"
              onClick={() => handleSeedFrom("left")}
              className={`inline-flex items-center gap-1 rounded border px-2.5 py-1 text-[11px] font-medium transition ${
                seedSide === "left"
                  ? "border-amber-400/60 bg-amber-500/20 text-amber-200"
                  : "border-slate-700 bg-slate-800 text-slate-300 hover:bg-slate-700"
              }`}
            >
              <RotateCcw className="h-3 w-3" />
              Left ({leftLabel})
            </button>
            <button
              type="button"
              onClick={() => handleSeedFrom("right")}
              className={`inline-flex items-center gap-1 rounded border px-2.5 py-1 text-[11px] font-medium transition ${
                seedSide === "right"
                  ? "border-cyan-400/60 bg-cyan-500/20 text-cyan-200"
                  : "border-slate-700 bg-slate-800 text-slate-300 hover:bg-slate-700"
              }`}
            >
              <RotateCcw className="h-3 w-3" />
              Right ({rightLabel})
            </button>
          </div>

          <label className="flex items-center gap-2">
            <span className="text-slate-400">Target filename override:</span>
            <input
              type="text"
              value={targetFilename}
              onChange={(e) => setTargetFilename(e.target.value)}
              placeholder="Auto (e.g. ~zz_codex_patch.txt)"
              className="w-64 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 font-mono text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
            />
          </label>
        </div>

        {error && (
          <div className="border-b border-rose-500/30 bg-rose-950/40 px-5 py-2.5 text-xs text-rose-200">
            <div className="flex items-start gap-2">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
              <div className="space-y-1">
                <p>{error}</p>
                {blockingRelpath && (
                  <p className="font-mono text-[11px] text-rose-300">
                    Blocking relative path: {blockingRelpath}
                  </p>
                )}
              </div>
            </div>
          </div>
        )}

        {/* Side-by-Side Panes */}
        <div className="grid min-h-0 flex-1 grid-cols-1 divide-y divide-slate-800 lg:grid-cols-2 lg:divide-x lg:divide-y-0">
          {/* Left: Editable Patch Content */}
          <div className="flex min-h-0 flex-col">
            <div className="flex items-center justify-between border-b border-slate-800 bg-slate-900/90 px-4 py-2 text-xs">
              <span className="font-semibold text-cyan-300">
                Editable Patch Content (seeded from {activeSourceLabel})
              </span>
              <span className="font-mono text-[11px] text-slate-500">
                {content.split("\n").length} lines
              </span>
            </div>
            <textarea
              value={content}
              onChange={(e) => setContent(e.target.value)}
              spellCheck={false}
              className="min-h-0 flex-1 resize-none bg-slate-950 p-4 font-mono text-xs leading-5 text-slate-100 focus:outline-none"
            />
          </div>

          {/* Right: Opposing Layer Reference */}
          <div className="flex min-h-0 flex-col">
            <div className="flex items-center justify-between border-b border-slate-800 bg-slate-900/90 px-4 py-2 text-xs">
              <span className="font-semibold text-amber-300">
                Opposing Layer Reference (read-only): {referenceLabel}
              </span>
              <span className="font-mono text-[11px] text-slate-500">
                {referenceText.split("\n").length} lines
              </span>
            </div>
            <pre className="min-h-0 flex-1 overflow-auto bg-slate-950/70 p-4 font-mono text-xs leading-5 whitespace-pre-wrap break-all text-slate-300">
              {referenceText || "(Empty or suppressed content)"}
            </pre>
          </div>
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between gap-3 border-t border-slate-800 bg-slate-950/60 px-5 py-3">
          <span className="text-[11px] text-slate-400">
            Commits this entry to <span className="font-mono text-slate-300">{patchSlug}/</span> and
            re-materializes <span className="font-mono text-slate-300">mod_tree/</span>.
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              disabled={saving}
              className="rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => void handleSave()}
              disabled={saving}
              className="inline-flex items-center gap-1.5 rounded-md bg-cyan-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {saving ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Check className="h-3.5 w-3.5" />
              )}
              Save &amp; Commit to Patch
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
