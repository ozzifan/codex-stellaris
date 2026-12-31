import { useEffect, useRef, useState } from "react";
import { ModalShell } from "./ModalShell";
import {
  AlertCircle,
  Ban,
  BookOpen,
  ChevronDown,
  ChevronRight,
  Code2,
  ExternalLink,
  Layers,
  Loader2,
  Plus,
  Send,
  Sparkles,
  Wrench,
  X,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import type { CatalogEntityDetail, DisableModResult, PatchSummary } from "../api/types";
import {
  TRUNCATION_BLOCK_REASON,
  isNonPatchableObjectTarget,
  isTruncationPatchTarget,
} from "../utils/patchRules";

export interface InspectedCatalogTarget {
  category: string;
  object_id: string;
}

interface EntityInspectorDrawerProps {
  target: InspectedCatalogTarget | null;
  patches: PatchSummary[];
  onClose: () => void;
  onSentToPatch: (message: string) => Promise<void> | void;
  /** A patch was created but nothing was sent to it, so the parent list is out of date. */
  onPatchesChanged?: () => Promise<void> | void;
  onOpenPatchBuilder?: () => void;
  enabledModIds?: Set<string>;
  onDisableMod?: (registryId: string) => Promise<DisableModResult>;
}

function renderStatValue(val: unknown): string {
  if (val === null || val === undefined) return "—";
  if (typeof val === "boolean") return val ? "Yes" : "No";
  if (Array.isArray(val)) {
    return val.map((item) => (typeof item === "object" ? JSON.stringify(item) : String(item))).join(", ");
  }
  if (typeof val === "object") {
    return Object.entries(val as Record<string, unknown>)
      .map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`)
      .join(" | ");
  }
  return String(val);
}

export function EntityInspectorDrawer({
  target,
  patches,
  onClose,
  onSentToPatch,
  onPatchesChanged,
  onOpenPatchBuilder,
  enabledModIds,
  onDisableMod,
}: EntityInspectorDrawerProps) {
  const [detail, setDetail] = useState<CatalogEntityDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [showRaw, setShowRaw] = useState(false);
  const [selectedSlug, setSelectedSlug] = useState<string>("");
  const pendingCreatedSlugRef = useRef<string | null>(null);
  const targetKey = target ? `${target.category}:${target.object_id}` : "";
  const activeTargetKeyRef = useRef(targetKey);
  activeTargetKeyRef.current = targetKey;
  const [selectedLayer, setSelectedLayer] = useState<number | null>(null);
  const [creatingPatch, setCreatingPatch] = useState(false);
  const [newPatchName, setNewPatchName] = useState("");
  const [sending, setSending] = useState(false);
  const [disabling, setDisabling] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const [sendSuccess, setSendSuccess] = useState<string | null>(null);

  useEffect(() => {
    if (pendingCreatedSlugRef.current !== null) {
      if (patches.some((p) => p.slug === pendingCreatedSlugRef.current)) {
        pendingCreatedSlugRef.current = null;
        return;
      }
      if (selectedSlug === pendingCreatedSlugRef.current) {
        return;
      }
      pendingCreatedSlugRef.current = null;
    }
    if (!patches.some((p) => p.slug === selectedSlug)) {
      const nextSlug = patches[0]?.slug ?? "";
      if (selectedSlug !== nextSlug) {
        setSelectedSlug(nextSlug);
      }
    }
  }, [patches, selectedSlug]);

  useEffect(() => {
    if (!target) {
      setDetail(null);
      setError(null);
      setSendError(null);
      setSendSuccess(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    setSendError(null);
    setSendSuccess(null);
    setShowRaw(false);
    setSelectedLayer(null);

    api
      .getCatalogEntity(target.category, target.object_id)
      .then((res) => {
        if (!cancelled) {
          setDetail(res);
          setSelectedLayer(res.winner_layer);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.detail : "Failed to load entity details.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [target]);

  if (!target) return null;

  const handleDisableMod = async (registryId: string) => {
    if (!onDisableMod || disabling) return;
    const reqKey = activeTargetKeyRef.current;
    setDisabling(true);
    setSendError(null);
    try {
      const res = await onDisableMod(registryId);
      if (activeTargetKeyRef.current !== reqKey) return;
      if (!res.ok) {
        setSendError(res.error);
        return;
      }
      onClose();
    } catch (err) {
      if (activeTargetKeyRef.current !== reqKey) return;
      setSendError(err instanceof ApiError ? err.detail : "Failed to disable mod.");
    } finally {
      setDisabling(false);
    }
  };

  const handleSendToPatch = async () => {
    if (!detail) return;
    setSending(true);
    setSendError(null);
    setSendSuccess(null);
    let createdUnsent = false;
    try {
      let targetSlug = selectedSlug;
      if (creatingPatch) {
        const trimmed = newPatchName.trim();
        if (!trimmed) {
          setSendError("Enter a name for the new patch mod.");
          setSending(false);
          return;
        }
        const created = await api.createPatch({ name: trimmed });
        targetSlug = created.meta.slug;
        createdUnsent = true;
        pendingCreatedSlugRef.current = targetSlug;
        setSelectedSlug(targetSlug);
        setCreatingPatch(false);
        setNewPatchName("");
      }
      if (!targetSlug) {
        setSendError("Select or create a target patch mod first.");
        setSending(false);
        return;
      }

      const res = await api.sendCatalogEntityToPatch({
        slug: targetSlug,
        category: detail.category,
        object_id: detail.object_id,
        source_layer: selectedLayer,
      });
      createdUnsent = false;
      const msg = res.replaced
        ? `Replaced existing entry "${detail.object_id}" (${res.entry.target_filename}) in patch "${targetSlug}".`
        : `Added "${detail.object_id}" (${res.entry.target_filename}) to patch "${targetSlug}".`;
      setSendSuccess(msg);
      await onSentToPatch(msg);
    } catch (err) {
      setSendError(err instanceof ApiError ? err.detail : "Failed to send entity to patch.");
      if (createdUnsent) await onPatchesChanged?.();
    } finally {
      setSending(false);
    }
  };

  const isTruncationTarget = Boolean(
    detail && isTruncationPatchTarget(detail.rule, detail.category),
  );
  const nonPatchable = Boolean(
    detail && isNonPatchableObjectTarget(detail.rule, detail.category),
  );
  const displayLayerCount =
    detail && detail.timeline.length > 0
      ? new Set(
          detail.timeline.filter((e) => e.status !== "truncated").map((e) => e.layer_index),
        ).size
      : (detail?.layer_count ?? 0);

  const statEntries = detail
    ? Object.entries(detail.stats ?? {}).filter(
        ([k, v]) => k !== "modifiers" && k !== "description" && v !== null && v !== undefined && v !== "",
      )
    : [];

  return (
    <ModalShell
      ariaLabel={detail?.name ?? target.object_id}
      variant="drawer"
      onClose={onClose}
      backdropClassName="fixed inset-0 z-50 flex justify-end bg-slate-950/75 backdrop-blur-sm"
      panelClassName="flex h-full w-full max-w-3xl flex-col border-l border-slate-800 bg-slate-900 shadow-2xl"
    >
        {/* Header */}
        <div className="flex items-start justify-between gap-4 border-b border-slate-800 px-5 py-4">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <BookOpen className="h-4 w-4 text-cyan-400" />
              <h2 className="truncate text-base font-semibold text-slate-100">
                {detail?.name ?? target.object_id}
              </h2>
              {detail && (
                <span className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-cyan-300">
                  {detail.rule}
                </span>
              )}
              {detail && displayLayerCount > 1 && (
                <span className="rounded border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-medium text-amber-300">
                  {displayLayerCount} layers
                </span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
              <span className="font-mono text-slate-300">{target.object_id}</span>
              <span>•</span>
              <span className="font-mono">{target.category}</span>
              {detail && (
                <>
                  <span>•</span>
                  <span>
                    Winner:{" "}
                    <span className="font-medium text-emerald-300">{detail.winner_mod}</span>
                  </span>
                </>
              )}
            </div>
          </div>

          <div className="flex items-center gap-2">
            {detail?.category === "common/technology" && (
              <button
                type="button"
                onClick={() => {
                  window.open(
                    `/?view=tech-whiteboard&tech=${encodeURIComponent(detail.object_id)}`,
                    "_blank",
                    "noopener,noreferrer",
                  );
                }}
                className="inline-flex items-center gap-1.5 rounded-md border border-cyan-500/40 bg-cyan-500/15 px-2.5 py-1.5 text-xs font-medium text-cyan-200 transition hover:bg-cyan-500/25"
              >
                <ExternalLink className="h-3.5 w-3.5" />
                Open in Tech Whiteboard
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              className="rounded-md border border-slate-700 bg-slate-800 p-1.5 text-slate-300 hover:bg-slate-700"
              title="Close inspector"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 space-y-5 overflow-y-auto px-5 py-4">
          {loading ? (
            <div className="flex items-center justify-center gap-2 py-16 text-sm text-slate-400">
              <Loader2 className="h-5 w-5 animate-spin text-cyan-400" />
              Loading entity details...
            </div>
          ) : error ? (
            <div className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-950/40 p-3 text-xs text-rose-200">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
              <span>{error}</span>
            </div>
          ) : detail ? (
            <>
              {/* Description / Tooltip */}
              {detail.description && (
                <section className="rounded-lg border border-slate-800 bg-slate-950/60 p-3.5">
                  <div className="mb-1 text-[10px] font-semibold tracking-wider text-slate-400 uppercase">
                    English Localisation
                  </div>
                  <p className="whitespace-pre-wrap text-xs leading-relaxed text-slate-200">
                    {detail.description}
                  </p>
                </section>
              )}

              {/* Parsed Stats */}
              {statEntries.length > 0 && (
                <section className="space-y-2">
                  <div className="text-[11px] font-semibold tracking-wider text-slate-400 uppercase">
                    Parsed Stats
                  </div>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {statEntries.map(([key, val]) => (
                      <div
                        key={key}
                        className="rounded-md border border-slate-800 bg-slate-950/60 px-3 py-2"
                      >
                        <div className="font-mono text-[10px] text-slate-400">{key}</div>
                        <div className="mt-0.5 break-words text-xs font-medium text-slate-100">
                          {renderStatValue(val)}
                        </div>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {/* Depth-1 Modifiers */}
              {detail.modifiers.length > 0 && (
                <section className="space-y-2">
                  <div className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wider text-slate-400 uppercase">
                    <Sparkles className="h-3.5 w-3.5 text-amber-400" />
                    Modifiers ({detail.modifiers.length})
                  </div>
                  <div className="divide-y divide-slate-800/80 rounded-lg border border-slate-800 bg-slate-950/60">
                    {detail.modifiers.map((mod, idx) => (
                      <div
                        key={`${mod.key}-${idx}`}
                        className="flex items-center justify-between gap-3 px-3 py-2 text-xs"
                      >
                        <div className="min-w-0">
                          <div className="font-medium text-slate-200">{mod.label}</div>
                          <div className="font-mono text-[10px] text-slate-500">{mod.key}</div>
                        </div>
                        <span className="shrink-0 rounded border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-xs font-semibold text-emerald-300">
                          {mod.value}
                        </span>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {/* Layer Provenance */}
              <section className="space-y-2">
                <div className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wider text-slate-400 uppercase">
                  <Layers className="h-3.5 w-3.5 text-cyan-400" />
                  Layer Provenance ({detail.timeline.length})
                </div>
                <div className="space-y-1.5">
                  {detail.timeline.map((entry) => {
                    const entryStatus =
                      entry.status ??
                      (entry.layer_index === detail.winner_layer ? "winner" : "overridden");
                    const isSelected = selectedLayer === entry.layer_index;
                    return (
                      <div
                        key={`${entry.layer_index}-${entry.relpath}`}
                        onClick={() => setSelectedLayer(entry.layer_index)}
                        className={`flex cursor-pointer items-center justify-between gap-3 rounded-md border px-3 py-2 text-xs transition ${
                          isSelected
                            ? "border-cyan-500/60 bg-cyan-950/30"
                            : "border-slate-800 bg-slate-950/60 hover:border-slate-700"
                        }`}
                      >
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <span className="font-mono text-[10px] text-slate-400">
                              L{entry.layer_index}
                            </span>
                            {/* The click bubbles to the row. */}
                            <button
                              type="button"
                              aria-pressed={isSelected}
                              className="truncate font-medium text-slate-100"
                            >
                              {entry.mod_name}
                            </button>
                            {entryStatus === "winner" ? (
                              <span className="rounded border border-emerald-500/40 bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">
                                Winner
                              </span>
                            ) : entryStatus === "truncated" ? (
                              <span className="rounded border border-rose-500/40 bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-rose-300">
                                truncated
                              </span>
                            ) : (
                              <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
                                Overridden
                              </span>
                            )}
                          </div>
                          <div className="mt-0.5 truncate font-mono text-[10px] text-slate-400">
                            {entry.relpath}
                            {entry.start_line != null && entry.end_line != null
                              ? `:${entry.start_line}-${entry.end_line}`
                              : ""}
                          </div>
                        </div>
                        <div className="flex shrink-0 items-center gap-2">
                          {isSelected && (
                            <span className="shrink-0 text-[10px] font-medium text-cyan-300">
                              Selected for Patch
                            </span>
                          )}
                          {onDisableMod &&
                            entry.layer_index > 0 &&
                            entry.registry_id &&
                            enabledModIds?.has(entry.registry_id) && (
                              <button
                                type="button"
                                disabled={disabling}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  void handleDisableMod(entry.registry_id);
                                }}
                                title={`Disable "${entry.mod_name}" in active playset`}
                                className="inline-flex items-center gap-1 rounded border border-rose-500/35 bg-rose-500/10 px-2 py-0.5 text-[11px] font-medium text-rose-200 transition hover:bg-rose-500/20 disabled:cursor-not-allowed disabled:opacity-50"
                              >
                                {disabling ? (
                                  <Loader2 className="h-3 w-3 animate-spin" />
                                ) : (
                                  <Ban className="h-3 w-3" />
                                )}
                                Disable
                              </button>
                            )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </section>

              {/* Send to Patch */}
              <section className="space-y-2.5 rounded-lg border border-slate-800 bg-slate-950/70 p-3.5">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
                    <Wrench className="h-3.5 w-3.5 text-cyan-400" />
                    Send to Patch Mod
                  </div>
                  <button
                    type="button"
                    disabled={disabling || sending}
                    onClick={() => setCreatingPatch((v) => !v)}
                    className="inline-flex items-center gap-1 text-[11px] font-medium text-cyan-300 hover:text-cyan-200 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <Plus className="h-3 w-3" />
                    {creatingPatch ? "Use Existing Patch" : "New Patch..."}
                  </button>
                </div>

                <div className="flex flex-col gap-2 sm:flex-row">
                  {creatingPatch ? (
                    <input
                      aria-label="New patch name"
                      type="text"
                      disabled={disabling || sending}
                      value={newPatchName}
                      onChange={(e) => setNewPatchName(e.target.value)}
                      placeholder="New patch name (e.g. My Balance Patch)"
                      className="flex-1 rounded-md border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-500 focus:outline-none disabled:cursor-not-allowed disabled:opacity-50"
                    />
                  ) : (
                    <select
                      aria-label="Target patch"
                      disabled={disabling || sending}
                      value={selectedSlug}
                      onChange={(e) => setSelectedSlug(e.target.value)}
                      className="flex-1 rounded-md border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      {patches.length === 0 && !selectedSlug && (
                        <option value="">No patches yet — click New Patch</option>
                      )}
                      {selectedSlug && !patches.some((p) => p.slug === selectedSlug) && (
                        <option value={selectedSlug}>{selectedSlug}</option>
                      )}
                      {patches.map((p) => (
                        <option key={p.slug} value={p.slug}>
                          {p.name} ({p.slug})
                        </option>
                      ))}
                    </select>
                  )}

                  <button
                    type="button"
                    disabled={
                      nonPatchable || sending || disabling || (!creatingPatch && !selectedSlug)
                    }
                    onClick={() => void handleSendToPatch()}
                    className="inline-flex items-center justify-center gap-1.5 rounded-md bg-cyan-600 px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-cyan-500 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {sending ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Send className="h-3.5 w-3.5" />
                    )}
                    Send to Patch
                  </button>
                </div>

                {nonPatchable && (
                  <p
                    className={`text-[11px] ${
                      isTruncationTarget ? "text-rose-200" : "text-amber-200"
                    }`}
                  >
                    {isTruncationTarget
                      ? TRUNCATION_BLOCK_REASON
                      : `${detail.rule} content cannot be patched one object at a time.`}
                  </p>
                )}

                {sendError && (
                  <div className="flex items-start gap-2 rounded-md border border-rose-500/40 bg-rose-950/40 p-2.5 text-xs text-rose-200">
                    <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-400" />
                    <span>{sendError}</span>
                  </div>
                )}

                {sendSuccess && (
                  <div className="flex items-center justify-between gap-2 rounded-md border border-emerald-500/40 bg-emerald-950/40 p-2.5 text-xs text-emerald-200">
                    <span>{sendSuccess}</span>
                    {onOpenPatchBuilder && (
                      <button
                        type="button"
                        onClick={() => {
                          onClose();
                          onOpenPatchBuilder();
                        }}
                        className="shrink-0 rounded border border-emerald-500/40 bg-emerald-500/20 px-2 py-0.5 font-medium text-emerald-200 hover:bg-emerald-500/30"
                      >
                        Open Patch Builder
                      </button>
                    )}
                  </div>
                )}
              </section>

              {/* Raw Clausewitz Source */}
              <section className="rounded-lg border border-slate-800 bg-slate-950/60">
                <button
                  type="button"
                  onClick={() => setShowRaw((v) => !v)}
                  className="flex w-full items-center justify-between px-3.5 py-2.5 text-xs font-semibold text-slate-300 hover:bg-slate-800/40"
                >
                  <span className="inline-flex items-center gap-1.5">
                    <Code2 className="h-3.5 w-3.5 text-slate-400" />
                    Raw Clausewitz Source
                  </span>
                  {showRaw ? (
                    <ChevronDown className="h-4 w-4 text-slate-400" />
                  ) : (
                    <ChevronRight className="h-4 w-4 text-slate-400" />
                  )}
                </button>
                {showRaw && (
                  <pre className="max-h-96 overflow-auto border-t border-slate-800 p-3.5 font-mono text-[11px] leading-relaxed text-slate-300">
                    {detail.raw_block}
                  </pre>
                )}
              </section>
            </>
          ) : null}
        </div>
    </ModalShell>
  );
}
