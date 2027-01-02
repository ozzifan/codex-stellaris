import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, ChevronDown, ChevronRight, Loader2, Pin, X } from "lucide-react";
import { api, ApiError } from "../../api/client";
import type {
  EntrySourceSuggestionDto,
  PatchDetail,
  PinSourceItemRequest,
  PinSourcesPreviewResponse,
} from "../../api/types";
import { ModalShell } from "../ModalShell";

const NEW_IN_PATCH_VALUE = "__new_in_patch__";

const AUTO_SELECT_CONFIDENCES = new Set([
  "exact_match",
  "link_match",
  "name_match",
  "path_match",
  "vanilla",
]);

function isNonPinnable(s: EntrySourceSuggestionDto): boolean {
  return s.best_confidence === "source_not_active" || s.best_confidence === "source_object_missing";
}

function nonPinnableReason(s: EntrySourceSuggestionDto): string {
  if (s.best_confidence === "source_not_active") return "enable this mod to pin";
  return "file or object not found";
}

function confidenceLabel(confidence: EntrySourceSuggestionDto["best_confidence"]): string {
  switch (confidence) {
    case "exact_match":
      return "Exact ID match";
    case "link_match":
      return "Link match";
    case "name_match":
      return "Name match";
    case "path_match":
      return "Path match";
    case "vanilla":
      return "Vanilla";
    case "ambiguous":
      return "Ambiguous";
    case "none":
      return "No match";
    case "source_not_active":
      return "Source not active";
    case "source_object_missing":
      return "Object missing";
  }
}

export interface PinSourcesModalProps {
  open: boolean;
  slug: string;
  patchDetail: PatchDetail;
  onClose: () => void;
  onRefresh: () => Promise<unknown>;
}

export function PinSourcesModal({
  open,
  slug,
  patchDetail,
  onClose,
  onRefresh,
}: PinSourcesModalProps) {
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [preview, setPreview] = useState<PinSourcesPreviewResponse | null>(null);
  // Maps entry_id -> source_registry_id | NEW_IN_PATCH_VALUE | "" (unselected)
  const [selections, setSelections] = useState<Record<string, string>>({});
  const [newInPatchExpanded, setNewInPatchExpanded] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const today = useMemo(() => new Date().toISOString().slice(0, 10), []);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    setSubmitError(null);
    setPreview(null);
    setSelections({});
    setNewInPatchExpanded(false);

    api
      .getPinSourcesPreview(slug)
      .then((res) => {
        if (cancelled) return;
        setPreview(res);
        const initial: Record<string, string> = {};
        for (const item of res.untracked) {
          if (isNonPinnable(item)) {
            initial[item.entry_id] = "";
            continue;
          }
          if (
            AUTO_SELECT_CONFIDENCES.has(item.best_confidence) &&
            item.candidates.length > 0 &&
            item.candidates[0].registry_id
          ) {
            initial[item.entry_id] = item.candidates[0].registry_id;
          } else {
            initial[item.entry_id] = "";
          }
        }
        setSelections(initial);
      })
      .catch((err) => {
        if (cancelled) return;
        setLoadError(err instanceof ApiError ? err.detail : "Failed to load pin preview.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [open, slug]);

  const { pinnableEntries, nonPinnableEntries, newInPatchEntries } = useMemo(() => {
    if (!preview) {
      return {
        pinnableEntries: [] as EntrySourceSuggestionDto[],
        nonPinnableEntries: [] as EntrySourceSuggestionDto[],
        newInPatchEntries: [] as EntrySourceSuggestionDto[],
      };
    }
    const pinnable: EntrySourceSuggestionDto[] = [];
    const nonPinnable: EntrySourceSuggestionDto[] = [];
    for (const item of preview.untracked) {
      if (isNonPinnable(item)) {
        nonPinnable.push(item);
      } else {
        pinnable.push(item);
      }
    }
    return {
      pinnableEntries: pinnable,
      nonPinnableEntries: nonPinnable,
      newInPatchEntries: preview.new_in_patch,
    };
  }, [preview]);

  const groupedPinnable = useMemo(() => {
    const groups = new Map<string, { label: string; items: EntrySourceSuggestionDto[] }>();
    for (const item of pinnableEntries) {
      let groupKey: string;
      let label: string;
      if (item.best_confidence === "ambiguous") {
        groupKey = "__ambiguous__";
        label = "Ambiguous matches (choose source)";
      } else if (item.best_confidence === "none") {
        groupKey = "__none__";
        label = "No matching source found";
      } else if (item.candidates.length > 0) {
        groupKey = item.candidates[0].registry_id;
        label = `${item.candidates[0].mod_name} (${item.candidates[0].registry_id})`;
      } else {
        groupKey = "__none__";
        label = "No matching source found";
      }
      const existing = groups.get(groupKey);
      if (existing) {
        existing.items.push(item);
      } else {
        groups.set(groupKey, { label, items: [item] });
      }
    }
    return Array.from(groups.entries());
  }, [pinnableEntries]);

  const selectedPins = useMemo<PinSourceItemRequest[]>(() => {
    const pins: PinSourceItemRequest[] = [];
    const allIds = [
      ...pinnableEntries.map((e) => e.entry_id),
      ...nonPinnableEntries.map((e) => e.entry_id),
      ...newInPatchEntries.map((e) => e.entry_id),
    ];
    const allowedNonPinnable = new Set(nonPinnableEntries.map((e) => e.entry_id));
    for (const entryId of allIds) {
      const value = selections[entryId];
      if (!value) continue;
      if (value === NEW_IN_PATCH_VALUE) {
        // Omit source_registry_id completely when marking new in patch.
        pins.push({ entry_id: entryId, mark_new_in_patch: true });
      } else if (!allowedNonPinnable.has(entryId)) {
        pins.push({ entry_id: entryId, source_registry_id: value, mark_new_in_patch: false });
      }
    }
    return pins;
  }, [selections, pinnableEntries, nonPinnableEntries, newInPatchEntries]);

  const dependencyCount = useMemo(() => {
    const deps = new Set<string>();
    for (const entry of patchDetail.entries) {
      if (entry.source_hash && entry.source_registry_id && entry.source_registry_id !== "vanilla") {
        deps.add(entry.source_registry_id);
      }
    }
    for (const pin of selectedPins) {
      if (!pin.mark_new_in_patch && pin.source_registry_id && pin.source_registry_id !== "vanilla") {
        deps.add(pin.source_registry_id);
      }
    }
    return deps.size;
  }, [patchDetail.entries, selectedPins]);

  if (!open) return null;

  const setSelection = (entryId: string, value: string) => {
    setSelections((prev) => ({ ...prev, [entryId]: value }));
  };

  const applyToGroup = (items: EntrySourceSuggestionDto[], sourceId: string) => {
    setSelections((prev) => {
      const next = { ...prev };
      for (const item of items) {
        next[item.entry_id] = sourceId;
      }
      return next;
    });
  };

  const handleConfirm = async () => {
    if (selectedPins.length === 0 || submitting) return;
    setSubmitting(true);
    setSubmitError(null);
    try {
      await api.pinPatchSources(slug, { pins: selectedPins });
      await onRefresh();
      onClose();
    } catch (err) {
      setSubmitError(err instanceof ApiError ? err.detail : "Failed to pin patch sources.");
    } finally {
      setSubmitting(false);
    }
  };

  const availableSources = preview?.available_sources ?? [];

  return (
    <ModalShell
      ariaLabel="Pin patch sources"
      onClose={onClose}
      closeDisabled={submitting}
      panelClassName="flex max-h-[88vh] w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-slate-700 bg-slate-900 shadow-2xl"
    >
      <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
        <div className="flex items-center gap-2">
          <Pin className="h-4 w-4 text-cyan-400" />
          <h2 className="text-sm font-semibold text-slate-100">
            Pin Sources — <span className="font-mono text-cyan-300">{slug}</span>
          </h2>
        </div>
        <button
          type="button"
          aria-label="Close"
          disabled={submitting}
          onClick={onClose}
          className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-200 disabled:opacity-40"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="flex-1 space-y-4 overflow-y-auto p-4 text-xs">
        <div className="flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-950/30 p-3 text-amber-100">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
          <p className="leading-relaxed">
            Pins today&apos;s installed upstream text as your baseline (labeled &apos;pinned on{" "}
            {today}&apos; — or &apos;pinned from frozen copy on {today}&apos; when a frozen copy is
            active). This does not verify the patch was written against today&apos;s version.
            Pinning enables missing-source auto-disable protection: this patch will depend on{" "}
            <strong>{dependencyCount}</strong> source mod(s) and will be disabled automatically if
            any is missing from the active playset.
          </p>
        </div>

        {loading && (
          <div className="flex items-center justify-center gap-2 py-10 text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
            Loading source suggestions...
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

        {submitError && (
          <div
            role="alert"
            className="rounded-lg border border-rose-500/40 bg-rose-950/30 px-3 py-2 text-rose-200"
          >
            {submitError}
          </div>
        )}

        {!loading && preview && (
          <>
            {pinnableEntries.length === 0 &&
              nonPinnableEntries.length === 0 &&
              newInPatchEntries.length === 0 && (
                <div className="py-8 text-center text-slate-400">
                  All entries in this patch are already pinned.
                </div>
              )}

            {groupedPinnable.map(([groupKey, group]) => {
              const showGroupSelect =
                groupKey !== "__ambiguous__" &&
                groupKey !== "__none__" &&
                group.items.length > 1;
              return (
                <div
                  key={groupKey}
                  className="overflow-hidden rounded-lg border border-slate-800 bg-slate-950/60"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-slate-900/80 px-3 py-2">
                    <span className="font-semibold text-slate-200">
                      {group.label} ({group.items.length})
                    </span>
                    {showGroupSelect && (
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => applyToGroup(group.items, groupKey)}
                          className="rounded border border-cyan-500/40 bg-cyan-500/15 px-2 py-0.5 text-[10px] font-medium text-cyan-200 hover:bg-cyan-500/25"
                        >
                          Select all
                        </button>
                        <button
                          type="button"
                          onClick={() => applyToGroup(group.items, "")}
                          className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[10px] font-medium text-slate-300 hover:bg-slate-700"
                        >
                          Clear
                        </button>
                      </div>
                    )}
                  </div>
                  <div className="divide-y divide-slate-800/70">
                    {group.items.map((item) => {
                      const val = selections[item.entry_id] ?? "";
                      const isNone = item.best_confidence === "none";
                      const candidateIds = new Set(item.candidates.map((c) => c.registry_id));
                      return (
                        <div
                          key={item.entry_id}
                          className="flex flex-wrap items-center justify-between gap-2 px-3 py-2"
                        >
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="truncate font-mono font-semibold text-slate-100">
                                {item.key}
                              </span>
                              <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                                {confidenceLabel(item.best_confidence)}
                              </span>
                            </div>
                            <div className="mt-0.5 truncate font-mono text-[10px] text-slate-400">
                              {item.source_relpath}
                              {item.source_mod ? ` · ${item.source_mod}` : ""}
                            </div>
                          </div>

                          <div className="flex flex-wrap items-center gap-2">
                            <select
                              aria-label={`Source for ${item.key}`}
                              value={val === NEW_IN_PATCH_VALUE ? "" : val}
                              disabled={val === NEW_IN_PATCH_VALUE}
                              onChange={(e) => setSelection(item.entry_id, e.target.value)}
                              className="max-w-[230px] rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-100 disabled:opacity-40"
                            >
                              <option value="">(skip)</option>
                              {!isNone &&
                                item.candidates.map((c) => (
                                  <option key={c.registry_id} value={c.registry_id}>
                                    {c.mod_name}
                                    {c.is_frozen ? " (frozen copy)" : ""}
                                  </option>
                                ))}
                              {availableSources
                                .filter((s) => isNone || !candidateIds.has(s.registry_id))
                                .map((s) => (
                                  <option key={s.registry_id} value={s.registry_id}>
                                    {s.mod_name}
                                    {s.is_frozen ? " (frozen copy)" : ""}
                                  </option>
                                ))}
                            </select>

                            <label className="inline-flex cursor-pointer items-center gap-1 text-[11px] text-slate-300">
                              <input
                                type="checkbox"
                                aria-label={`Mark ${item.key} as new in this patch`}
                                checked={val === NEW_IN_PATCH_VALUE}
                                onChange={(e) =>
                                  setSelection(
                                    item.entry_id,
                                    e.target.checked ? NEW_IN_PATCH_VALUE : "",
                                  )
                                }
                              />
                              new in patch
                            </label>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              );
            })}

            {nonPinnableEntries.length > 0 && (
              <div className="overflow-hidden rounded-lg border border-slate-700/80 bg-slate-950/60">
                <div className="border-b border-slate-800 bg-slate-900/80 px-3 py-2 font-semibold text-slate-300">
                  Cannot pin ({nonPinnableEntries.length}) — excluded from batch pin
                </div>
                <div className="divide-y divide-slate-800/70">
                  {nonPinnableEntries.map((item) => {
                    const markedNew = selections[item.entry_id] === NEW_IN_PATCH_VALUE;
                    return (
                      <div
                        key={item.entry_id}
                        className="flex flex-wrap items-center justify-between gap-2 px-3 py-2"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="truncate font-mono text-slate-200">{item.key}</span>
                            <span className="rounded border border-rose-500/40 bg-rose-500/15 px-1.5 py-0.5 text-[10px] text-rose-200">
                              {nonPinnableReason(item)}
                            </span>
                          </div>
                          <div className="mt-0.5 truncate font-mono text-[10px] text-slate-500">
                            {item.source_relpath}
                            {item.source_mod ? ` · ${item.source_mod}` : ""}
                          </div>
                        </div>
                        <label className="inline-flex cursor-pointer items-center gap-1 text-[11px] text-slate-300">
                          <input
                            type="checkbox"
                            aria-label={`Mark ${item.key} as new in this patch`}
                            checked={markedNew}
                            onChange={(e) =>
                              setSelection(
                                item.entry_id,
                                e.target.checked ? NEW_IN_PATCH_VALUE : "",
                              )
                            }
                          />
                          new in patch
                        </label>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {newInPatchEntries.length > 0 && (
              <div className="overflow-hidden rounded-lg border border-slate-800 bg-slate-950/60">
                <button
                  type="button"
                  onClick={() => setNewInPatchExpanded((v) => !v)}
                  className="flex w-full items-center gap-2 bg-slate-900/80 px-3 py-2 text-left font-semibold text-slate-200 hover:bg-slate-900"
                >
                  {newInPatchExpanded ? (
                    <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
                  ) : (
                    <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
                  )}
                  Marked new in this patch ({newInPatchEntries.length})
                </button>
                {newInPatchExpanded && (
                  <div className="divide-y divide-slate-800/70 border-t border-slate-800">
                    {newInPatchEntries.map((item) => {
                      const val = selections[item.entry_id] ?? "";
                      return (
                        <div
                          key={item.entry_id}
                          className="flex flex-wrap items-center justify-between gap-2 px-3 py-2"
                        >
                          <div className="min-w-0 flex-1">
                            <div className="truncate font-mono text-slate-100">{item.key}</div>
                            <div className="mt-0.5 truncate font-mono text-[10px] text-slate-400">
                              {item.source_relpath}
                            </div>
                          </div>
                          <select
                            aria-label={`Re-pin source for ${item.key}`}
                            value={val === NEW_IN_PATCH_VALUE ? "" : val}
                            onChange={(e) => setSelection(item.entry_id, e.target.value)}
                            className="max-w-[230px] rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-100"
                          >
                            <option value="">Keep as new in patch</option>
                            {availableSources.map((s) => (
                              <option key={s.registry_id} value={s.registry_id}>
                                {s.mod_name}
                                {s.is_frozen ? " (frozen copy)" : ""}
                              </option>
                            ))}
                          </select>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </div>

      <div className="flex items-center justify-between gap-2 border-t border-slate-800 px-4 py-3 text-xs">
        <span className="text-slate-400">
          {selectedPins.length} entr{selectedPins.length === 1 ? "y" : "ies"} selected
        </span>
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            className="rounded border border-slate-700 bg-slate-800 px-3 py-1.5 font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-40"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={selectedPins.length === 0 || submitting || loading}
            onClick={() => void handleConfirm()}
            className="inline-flex items-center gap-1.5 rounded bg-cyan-600 px-3 py-1.5 font-semibold text-white hover:bg-cyan-500 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {submitting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Pin className="h-3.5 w-3.5" />
            )}
            Pin Selected ({selectedPins.length})
          </button>
        </div>
      </div>
    </ModalShell>
  );
}
