import { useEffect, useMemo, useRef, useState } from "react";
import { ModalShell } from "./ModalShell";
import {
  AlertCircle,
  AlertTriangle,
  Check,
  Code2,
  GitMerge,
  Info,
  Loader2,
  RotateCcw,
  Sparkles,
  X,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  ConflictRecordDto,
  MergeChoice,
  MergeFieldDto,
  MergeFieldStatus,
  MergePreviewResponse,
  PatchDetail,
  PatchEntryDto,
} from "../api/types";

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
  onSaved: (result: { entry: PatchEntryDto; patch: PatchDetail; replaced?: boolean }) => void | Promise<void>;
}

type ModalTab = "smart" | "raw";
type FieldFilter = "conflicts" | "changed" | "all";

const STATUS_META: Record<
  MergeFieldStatus,
  { label: string; badgeClass: string }
> = {
  conflict: {
    label: "Conflict",
    badgeClass: "border-rose-500/40 bg-rose-500/15 text-rose-300",
  },
  auto_both: {
    label: "Auto-Both",
    badgeClass: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
  },
  auto_left: {
    label: "Auto-Left",
    badgeClass: "border-amber-500/40 bg-amber-500/15 text-amber-300",
  },
  auto_right: {
    label: "Auto-Right",
    badgeClass: "border-cyan-500/40 bg-cyan-500/15 text-cyan-300",
  },
  only_left: {
    label: "Only Left",
    badgeClass: "border-amber-500/40 bg-amber-500/15 text-amber-200",
  },
  only_right: {
    label: "Only Right",
    badgeClass: "border-cyan-500/40 bg-cyan-500/15 text-cyan-200",
  },
  removed_left: {
    label: "Removed in Left",
    badgeClass: "border-orange-500/40 bg-orange-500/15 text-orange-300",
  },
  removed_right: {
    label: "Removed in Right",
    badgeClass: "border-orange-500/40 bg-orange-500/15 text-orange-300",
  },
  agreed: {
    label: "Agreed",
    badgeClass: "border-slate-700 bg-slate-800 text-slate-400",
  },
};

function assembleMergedBlock(
  preview: MergePreviewResponse,
  choices: Record<string, MergeChoice>,
): string {
  const bodyLines: string[] = [];
  for (const field of preview.fields) {
    const choice = choices[field.key] ?? field.default_choice;
    if (choice === "omit") continue;

    let selectedRaw: string | null = null;
    if (choice === "left") selectedRaw = field.left_raw;
    else if (choice === "right") selectedRaw = field.right_raw;
    else if (choice === "base") selectedRaw = field.base_raw;
    else if (choice === "both") selectedRaw = field.both_raw;

    if (!selectedRaw) continue;

    let inString = false;
    for (const line of selectedRaw.split(/\r?\n/)) {
      if (inString) {
        bodyLines.push(line);
      } else if (line.trim()) {
        bodyLines.push(`    ${line}`);
      } else {
        bodyLines.push("");
      }
      for (let idx = 0; idx < line.length; idx += 1) {
        const ch = line[idx];
        if (inString) {
          if (ch === "\\" && idx + 1 < line.length) {
            idx += 1;
            continue;
          }
          if (ch === '"') inString = false;
        } else if (ch === '"') {
          inString = true;
        } else if (ch === "#") {
          break;
        }
      }
    }
  }

  if (bodyLines.length > 0) {
    return `${preview.header}\n${bodyLines.join("\n")}\n${preview.footer}`;
  }
  return `${preview.header}\n${preview.footer}`;
}

function buildDefaultChoices(fields: MergeFieldDto[]): Record<string, MergeChoice> {
  const next: Record<string, MergeChoice> = {};
  for (const field of fields) {
    next[field.key] = field.default_choice;
  }
  return next;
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
  const [activeTab, setActiveTab] = useState<ModalTab>("raw");
  const [seedSide, setSeedSide] = useState<"left" | "right">(initialSeedSide);
  const [content, setContent] = useState<string>("");
  const [targetFilename, setTargetFilename] = useState<string>("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [blockingRelpath, setBlockingRelpath] = useState<string | null>(null);

  const [preview, setPreview] = useState<MergePreviewResponse | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [choices, setChoices] = useState<Record<string, MergeChoice>>({});
  const [fieldFilter, setFieldFilter] = useState<FieldFilter>("all");
  // The text the app last placed in the editor (seed side or Smart Merge output). The raw editor
  // counts as "edited" only when its content differs from this, so reproducible text never
  // triggers an unsaved-changes prompt.
  const [rawBaseline, setRawBaseline] = useState<string>("");
  // Set when the user types while the preview is still loading, so the preview won't overwrite it.
  const typedBeforePreviewRef = useRef(false);
  const [showRawSwitchPrompt, setShowRawSwitchPrompt] = useState(false);

  useEffect(() => {
    if (!open) return;

    let cancelled = false;
    const fallbackText = initialSeedSide === "left" ? leftText : rightText;

    setSeedSide(initialSeedSide);
    setContent(fallbackText);
    setTargetFilename("");
    setError(null);
    setBlockingRelpath(null);
    setPreview(null);
    setPreviewError(null);
    setChoices({});
    setFieldFilter("all");
    setRawBaseline(fallbackText);
    typedBeforePreviewRef.current = false;
    setShowRawSwitchPrompt(false);
    setActiveTab("raw");
    setPreviewLoading(true);

    api
      .getConflictMergePreview(conflict.conflict_id, leftLayer, rightLayer)
      .then((data) => {
        if (cancelled) return;
        setPreview(data);
        if (data.supported) {
          const defaults = buildDefaultChoices(data.fields);
          const mergedText = data.default_merged_text || assembleMergedBlock(data, defaults);
          setChoices(defaults);
          setRawBaseline(mergedText);
          if (typedBeforePreviewRef.current) {
            // Keep what the user typed; it now counts as a raw edit against the merged text.
            setActiveTab("raw");
          } else {
            setContent(mergedText);
            setActiveTab("smart");
          }
        } else {
          setActiveTab("raw");
        }
      })
      .catch((err) => {
        if (cancelled) return;
        setPreviewError(
          err instanceof ApiError ? err.detail : "Failed to load Smart Merge (Experimental) preview.",
        );
        setActiveTab("raw");
      })
      .finally(() => {
        if (!cancelled) {
          setPreviewLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [open, initialSeedSide, leftText, rightText, conflict.conflict_id, leftLayer, rightLayer]);

  const nonVanillaLayerCount = useMemo(
    () =>
      conflict.timeline.filter((entry) => entry.layer_index !== 0 && entry.status !== "truncated")
        .length,
    [conflict.timeline],
  );

  const filterCounts = useMemo(() => {
    const fields = preview?.fields ?? [];
    let conflicts = 0;
    let changed = 0;
    for (const f of fields) {
      if (f.status === "conflict") conflicts += 1;
      if (f.status !== "agreed") changed += 1;
    }
    return {
      conflicts,
      changed,
      all: fields.length,
    };
  }, [preview]);

  const filteredFields = useMemo(() => {
    const fields = preview?.fields ?? [];
    if (fieldFilter === "conflicts") {
      return fields.filter((f) => f.status === "conflict");
    }
    if (fieldFilter === "changed") {
      return fields.filter((f) => f.status !== "agreed");
    }
    return fields;
  }, [preview, fieldFilter]);

  if (!open) return null;

  const rawDirty = content !== rawBaseline;

  const referenceLabel = seedSide === "left" ? rightLabel : leftLabel;
  const referenceText = seedSide === "left" ? rightText : leftText;
  const activeSourceLabel = seedSide === "left" ? leftLabel : rightLabel;
  const activeSourceLayer = seedSide === "left" ? leftLayer : rightLayer;
  const otherLayer = activeSourceLayer === rightLayer ? leftLayer : rightLayer;

  const updateChoicesAndContent = (nextChoices: Record<string, MergeChoice>) => {
    setChoices(nextChoices);
    if (preview?.supported) {
      const mergedText = assembleMergedBlock(preview, nextChoices);
      setContent(mergedText);
      setRawBaseline(mergedText);
    }
  };

  const handleFieldChoice = (key: string, choice: MergeChoice) => {
    updateChoicesAndContent({ ...choices, [key]: choice });
  };

  const handleAutoMergeDefaults = () => {
    if (!preview) return;
    updateChoicesAndContent(buildDefaultChoices(preview.fields));
  };

  const handlePickAll = (side: "left" | "right") => {
    if (!preview) return;
    const next: Record<string, MergeChoice> = {};
    for (const field of preview.fields) {
      const hasSide = side === "left" ? field.left_raw !== null : field.right_raw !== null;
      if (hasSide) {
        next[field.key] = side;
      } else if (!field.required) {
        next[field.key] = "omit";
      } else {
        next[field.key] = choices[field.key] ?? field.default_choice;
      }
    }
    updateChoicesAndContent(next);
  };

  const handleTabChange = (tab: ModalTab) => {
    if (tab === activeTab) return;
    if (tab === "smart") {
      if (!preview?.supported) return;
      if (rawDirty) {
        setShowRawSwitchPrompt(true);
        return;
      }
      // The raw text is reproducible (e.g. a seed side), so rebuild the merged text silently.
      const mergedText = assembleMergedBlock(preview, choices);
      setContent(mergedText);
      setRawBaseline(mergedText);
      setActiveTab("smart");
      return;
    }
    setShowRawSwitchPrompt(false);
    setActiveTab("raw");
  };

  const handleDiscardRawAndSwitchToSmart = () => {
    if (!preview?.supported) return;
    const mergedText = assembleMergedBlock(preview, choices);
    setContent(mergedText);
    setRawBaseline(mergedText);
    setShowRawSwitchPrompt(false);
    setActiveTab("smart");
  };

  const handleSeedFrom = (side: "left" | "right") => {
    const nextText = side === "left" ? leftText : rightText;
    if (
      rawDirty &&
      content !== nextText &&
      !window.confirm("Replace your edits in the raw editor with the original file text?")
    ) {
      return;
    }
    setSeedSide(side);
    setContent(nextText);
    setRawBaseline(nextText);
  };

  const handleSave = async () => {
    setSaving(true);
    setError(null);
    setBlockingRelpath(null);
    try {
      const hasMergedChoices =
        Boolean(preview?.supported) &&
        (activeTab === "smart" ||
          Object.values(choices).some((c) => c === "both" || c === "left" || c === "right"));

      const res = await api.resolveConflictToPatch(patchSlug, {
        conflict_id: conflict.conflict_id,
        source_layer: activeSourceLayer,
        ...(hasMergedChoices ? { extra_source_layers: [otherLayer] } : {}),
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

  const hasRawEdits = rawDirty;
  const hasChoiceEdits =
    Boolean(preview?.supported) &&
    (preview?.fields.some((f) => (choices[f.key] ?? f.default_choice) !== f.default_choice) ?? false);
  const hasUnsavedChanges = hasRawEdits || hasChoiceEdits || targetFilename.trim() !== "";

  const handleRequestClose = () => {
    if (saving) return;
    if (hasUnsavedChanges && !window.confirm("Discard unsaved merge edits?")) {
      return;
    }
    onClose();
  };

  const summaryConflicts = preview?.summary?.conflicts ?? filterCounts.conflicts;
  const summaryAutoMerged =
    preview?.summary?.auto_merged ??
    (preview?.fields.filter((f) =>
      ["auto_left", "auto_right", "auto_both", "only_left", "only_right", "removed_left", "removed_right"].includes(
        f.status,
      ),
    ).length ??
      0);
  const summaryAgreed =
    preview?.summary?.agreed ??
    (preview?.fields.filter((f) => f.status === "agreed").length ?? 0);

  return (
    <ModalShell
      ariaLabel="Manual Merge and Edit"
      onClose={handleRequestClose}
      closeDisabled={saving}
      backdropClassName="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-xs"
      panelClassName="flex h-[88vh] w-full max-w-6xl flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl"
    >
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
            onClick={handleRequestClose}
            disabled={saving}
            className="rounded-md p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-50"
            title="Close manual merge"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Tab Bar & Target Filename */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 bg-slate-950/60 px-5 py-2.5 text-xs">
          <div className="flex items-center gap-1.5" role="tablist" aria-label="Merge editor mode">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "smart"}
              disabled={previewLoading || !preview?.supported}
              onClick={() => handleTabChange("smart")}
              className={`inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium transition ${
                activeTab === "smart"
                  ? "border-cyan-500/50 bg-cyan-500/20 text-cyan-200"
                  : "border-slate-700 bg-slate-800 text-slate-300 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-45"
              }`}
            >
              {previewLoading ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Sparkles className="h-3.5 w-3.5" />
              )}
              Smart Merge (Experimental)
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "raw"}
              onClick={() => handleTabChange("raw")}
              className={`inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium transition ${
                activeTab === "raw"
                  ? "border-cyan-500/50 bg-cyan-500/20 text-cyan-200"
                  : "border-slate-700 bg-slate-800 text-slate-300 hover:bg-slate-700"
              }`}
            >
              <Code2 className="h-3.5 w-3.5" />
              Raw Clausewitz Editor
              {rawDirty && (
                <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] text-amber-300">
                  Edited
                </span>
              )}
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

        {/* Error / Notices */}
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

        {preview && !preview.supported && (
          <div className="border-b border-amber-500/30 bg-amber-950/30 px-5 py-2 text-xs text-amber-200">
            <div className="flex items-center gap-2">
              <Info className="h-4 w-4 shrink-0 text-amber-400" />
              <span>
                Smart Merge (Experimental) unavailable:{" "}
                <span className="font-medium">{preview.reason || "Unsupported conflict type."}</span>
              </span>
            </div>
          </div>
        )}

        {previewError && (
          <div className="border-b border-amber-500/30 bg-amber-950/30 px-5 py-2 text-xs text-amber-200">
            <div className="flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" />
              <span>{previewError} Showing Raw Clausewitz Editor.</span>
            </div>
          </div>
        )}

        {showRawSwitchPrompt && (
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-amber-500/40 bg-amber-950/40 px-5 py-2.5 text-xs text-amber-100">
            <div className="flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" />
              <span>
                You edited the raw Clausewitz block. Switching to Smart Merge (Experimental) will
                replace raw edits with your field choices.
              </span>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setShowRawSwitchPrompt(false)}
                className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700"
              >
                Keep Raw Edits
              </button>
              <button
                type="button"
                onClick={handleDiscardRawAndSwitchToSmart}
                className="rounded border border-amber-500/50 bg-amber-500/20 px-2.5 py-1 text-[11px] font-medium text-amber-200 hover:bg-amber-500/30"
              >
                Reset to Field Choices
              </button>
            </div>
          </div>
        )}

        {/* Main Content */}
        {activeTab === "smart" && preview?.supported ? (
          <div className="flex min-h-0 flex-1 flex-col">
            {/* Smart Summary Strip */}
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 bg-slate-900/90 px-5 py-2.5 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded border border-cyan-500/40 bg-cyan-500/15 px-2 py-0.5 font-semibold text-cyan-300">
                  {preview.mode === "3way" ? "3-Way (Base: Vanilla)" : "2-Way"}
                </span>
                <span className="rounded border border-rose-500/30 bg-rose-500/10 px-2 py-0.5 text-rose-300">
                  Conflicts: {summaryConflicts}
                </span>
                <span className="rounded border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-emerald-300">
                  Auto-Merged: {summaryAutoMerged}
                </span>
                <span className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-slate-300">
                  Agreed: {summaryAgreed}
                </span>
                <span className="text-[11px] text-amber-300/90">
                  Experimental — review merged text before saving
                </span>
                {nonVanillaLayerCount > 2 && (
                  <span className="inline-flex items-center gap-1 text-[11px] text-slate-400">
                    <Info className="h-3.5 w-3.5 text-slate-500" />
                    This conflict spans {nonVanillaLayerCount} mods; Smart Merge combines the two
                    selected layers
                  </span>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {/* Filter Pills */}
                <div className="flex items-center gap-1 rounded-md border border-slate-800 bg-slate-950 p-0.5">
                  <button
                    type="button"
                    onClick={() => setFieldFilter("conflicts")}
                    className={`rounded px-2 py-1 text-[11px] font-medium transition ${
                      fieldFilter === "conflicts"
                        ? "bg-slate-800 text-rose-300"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    Conflicts ({filterCounts.conflicts})
                  </button>
                  <button
                    type="button"
                    onClick={() => setFieldFilter("changed")}
                    className={`rounded px-2 py-1 text-[11px] font-medium transition ${
                      fieldFilter === "changed"
                        ? "bg-slate-800 text-cyan-300"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    Changed ({filterCounts.changed})
                  </button>
                  <button
                    type="button"
                    onClick={() => setFieldFilter("all")}
                    className={`rounded px-2 py-1 text-[11px] font-medium transition ${
                      fieldFilter === "all"
                        ? "bg-slate-800 text-slate-100"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    All ({filterCounts.all})
                  </button>
                </div>

                {/* Bulk Actions */}
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={handleAutoMergeDefaults}
                    className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700"
                  >
                    Auto-Merge Defaults
                  </button>
                  <button
                    type="button"
                    onClick={() => handlePickAll("left")}
                    className="rounded border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-[11px] font-medium text-amber-200 hover:bg-amber-500/20"
                  >
                    Pick All Left
                  </button>
                  <button
                    type="button"
                    onClick={() => handlePickAll("right")}
                    className="rounded border border-cyan-500/40 bg-cyan-500/10 px-2.5 py-1 text-[11px] font-medium text-cyan-200 hover:bg-cyan-500/20"
                  >
                    Pick All Right
                  </button>
                </div>
              </div>
            </div>

            {/* @var Collision Warnings */}
            {preview.var_warnings.length > 0 && (
              <div className="border-b border-amber-500/30 bg-amber-950/35 px-5 py-2.5 text-xs text-amber-200">
                <div className="flex items-start gap-2">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                  <div className="space-y-0.5">
                    <p className="font-semibold text-amber-200">
                      Local @var definition collision between Left and Right:
                    </p>
                    <ul className="list-disc pl-4 font-mono text-[11px] text-amber-300">
                      {preview.var_warnings.map((w) => (
                        <li key={w}>{w}</li>
                      ))}
                    </ul>
                  </div>
                </div>
              </div>
            )}

            {/* Field Cards List */}
            <div className="min-h-0 flex-1 space-y-3 overflow-y-auto bg-slate-950/60 p-4">
              {filteredFields.length === 0 ? (
                <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-6 text-center text-xs text-slate-400">
                  No fields match the current filter.
                </div>
              ) : (
                filteredFields.map((field) => {
                  const currentChoice = choices[field.key] ?? field.default_choice;
                  const meta = STATUS_META[field.status];
                  return (
                    <div
                      key={field.key}
                      className="rounded-lg border border-slate-800 bg-slate-900/90 p-3.5"
                    >
                      {/* Field Header & Choice Buttons */}
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-xs font-semibold text-slate-100">
                            {field.key}
                          </span>
                          <span
                            className={`rounded border px-2 py-0.5 text-[10px] font-medium ${meta.badgeClass}`}
                          >
                            {meta.label}
                          </span>
                          {field.repeatable && (
                            <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
                              Repeatable
                            </span>
                          )}
                          {field.required && (
                            <span className="rounded border border-indigo-500/40 bg-indigo-500/15 px-1.5 py-0.5 text-[10px] text-indigo-300">
                              Required
                            </span>
                          )}
                        </div>

                        <div className="flex flex-wrap items-center gap-1.5">
                          {field.left_raw !== null && (
                            <button
                              type="button"
                              onClick={() => handleFieldChoice(field.key, "left")}
                              className={`rounded border px-2.5 py-1 text-[11px] font-medium transition ${
                                currentChoice === "left"
                                  ? "border-amber-400/70 bg-amber-500/25 text-amber-200"
                                  : "border-slate-700 bg-slate-800 text-slate-300 hover:bg-slate-700"
                              }`}
                            >
                              Left
                            </button>
                          )}
                          {field.right_raw !== null && (
                            <button
                              type="button"
                              onClick={() => handleFieldChoice(field.key, "right")}
                              className={`rounded border px-2.5 py-1 text-[11px] font-medium transition ${
                                currentChoice === "right"
                                  ? "border-cyan-400/70 bg-cyan-500/25 text-cyan-200"
                                  : "border-slate-700 bg-slate-800 text-slate-300 hover:bg-slate-700"
                              }`}
                            >
                              Right
                            </button>
                          )}
                          {field.both_raw !== null && (
                            <button
                              type="button"
                              onClick={() => handleFieldChoice(field.key, "both")}
                              title={field.both_warning ?? "Combine both Left and Right"}
                              className={`inline-flex items-center gap-1 rounded border px-2.5 py-1 text-[11px] font-medium transition ${
                                currentChoice === "both"
                                  ? "border-emerald-400/70 bg-emerald-500/25 text-emerald-200"
                                  : "border-slate-700 bg-slate-800 text-slate-300 hover:bg-slate-700"
                              }`}
                            >
                              Both
                              {field.both_warning && (
                                <AlertTriangle className="h-3 w-3 text-amber-400" />
                              )}
                            </button>
                          )}
                          {field.base_raw !== null && (
                            <button
                              type="button"
                              onClick={() => handleFieldChoice(field.key, "base")}
                              className={`rounded border px-2.5 py-1 text-[11px] font-medium transition ${
                                currentChoice === "base"
                                  ? "border-indigo-400/70 bg-indigo-500/25 text-indigo-200"
                                  : "border-slate-700 bg-slate-800 text-slate-300 hover:bg-slate-700"
                              }`}
                            >
                              Base
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={field.required}
                            onClick={() => handleFieldChoice(field.key, "omit")}
                            title={
                              field.required
                                ? "Required field cannot be omitted"
                                : "Omit this field from the merged block"
                            }
                            className={`rounded border px-2.5 py-1 text-[11px] font-medium transition ${
                              currentChoice === "omit"
                                ? "border-rose-400/70 bg-rose-500/25 text-rose-200"
                                : "border-slate-700 bg-slate-800 text-slate-300 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
                            }`}
                          >
                            Omit
                          </button>
                        </div>
                      </div>

                      {field.both_warning && currentChoice === "both" && (
                        <div className="mt-2 flex items-center gap-1.5 rounded border border-amber-500/30 bg-amber-950/30 px-2.5 py-1 text-[11px] text-amber-200">
                          <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                          <span>{field.both_warning}</span>
                        </div>
                      )}

                      {/* Compact Raw Previews */}
                      <div className="mt-2.5 grid grid-cols-1 gap-2 md:grid-cols-2 lg:grid-cols-3">
                        <div className="rounded border border-slate-800 bg-slate-950/80 p-2">
                          <div className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-amber-300/90">
                            Left ({leftLabel})
                          </div>
                          <pre className="max-h-28 overflow-auto font-mono text-[11px] leading-4 whitespace-pre-wrap break-all text-slate-300">
                            {field.left_raw ?? "(absent)"}
                          </pre>
                        </div>

                        <div className="rounded border border-slate-800 bg-slate-950/80 p-2">
                          <div className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-cyan-300/90">
                            Right ({rightLabel})
                          </div>
                          <pre className="max-h-28 overflow-auto font-mono text-[11px] leading-4 whitespace-pre-wrap break-all text-slate-300">
                            {field.right_raw ?? "(absent)"}
                          </pre>
                        </div>

                        {field.base_raw !== null && (
                          <div className="rounded border border-slate-800 bg-slate-950/80 p-2">
                            <div className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-indigo-300/90">
                              Base (Vanilla)
                            </div>
                            <pre className="max-h-28 overflow-auto font-mono text-[11px] leading-4 whitespace-pre-wrap break-all text-slate-400">
                              {field.base_raw}
                            </pre>
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        ) : (
          <div className="flex min-h-0 flex-1 flex-col">
            {/* Raw Seed Controls */}
            <div className="flex flex-wrap items-center gap-2 border-b border-slate-800 bg-slate-900/70 px-5 py-2 text-xs">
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
                  aria-label="Patch content"
                  value={content}
                  onChange={(e) => {
                    setContent(e.target.value);
                    if (previewLoading) {
                      typedBeforePreviewRef.current = true;
                    }
                  }}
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
          </div>
        )}

        {/* Footer */}
        <div className="flex items-center justify-between gap-3 border-t border-slate-800 bg-slate-950/60 px-5 py-3">
          <span className="text-[11px] text-slate-400">
            Commits this entry to <span className="font-mono text-slate-300">{patchSlug}/</span> and
            re-materializes <span className="font-mono text-slate-300">mod_tree/</span>.
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleRequestClose}
              disabled={saving}
              className="rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => void handleSave()}
              disabled={saving || previewLoading}
              className="inline-flex items-center gap-1.5 rounded-md bg-cyan-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {saving ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Check className="h-3.5 w-3.5" />
              )}
              {activeTab === "smart" ? "Save Merged Block to Patch" : "Save & Commit to Patch"}
            </button>
          </div>
        </div>
    </ModalShell>
  );
}
