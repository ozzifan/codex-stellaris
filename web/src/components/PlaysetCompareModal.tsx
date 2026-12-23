import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeftRight,
  GitCompare,
  Loader2,
  X,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  CreatePlaysetResponse,
  ModSummary,
  PlaysetItemDto,
  PlaysetSnapshotDto,
  PlaysetSummary,
} from "../api/types";
import {
  alignSharedModToLeftNeighbor,
  computeStageComparison,
  findDefaultTailInsertIndex,
  insertOrMoveModsIntoStage,
  pickSmartDefaultLeftSlug,
  sanitizeStageItems,
  stageMissingMods,
  stageSingleLeftMod,
  suggestMergedPlaysetName,
  type StageDropTarget,
  type StageModEntry,
} from "../utils/playsetStaging";
import { CompareDiffSummary } from "./compare/CompareDiffSummary";
import { CompareSourcePane, type CompareDragPayload } from "./compare/CompareSourcePane";
import { CompareTargetPane } from "./compare/CompareTargetPane";
import { ModalShell } from "./ModalShell";

type CompareViewMode = "builder" | "summary";

const MAX_UNDO_ENTRIES = 30;
const DISCARD_CONFIRM_MSG = "Discard unsaved staged playset changes?";

interface StagedRightState {
  items: PlaysetItemDto[];
  undoStack: PlaysetItemDto[][];
}

function cloneItems(items: PlaysetItemDto[]): PlaysetItemDto[] {
  return items.map((item) => ({ ...item }));
}

function pruneSelectedModIds(prev: Set<string>, items: PlaysetItemDto[]): Set<string> {
  if (prev.size === 0) return prev;
  const validModIds = new Set<string>();
  for (const item of items) {
    if (item.type === "mod" && typeof item.registry_id === "string") {
      const regId = item.registry_id.trim();
      if (regId) validModIds.add(regId);
    }
  }
  const next = new Set<string>();
  for (const id of prev) {
    if (validModIds.has(id)) next.add(id);
  }
  return next.size === prev.size ? prev : next;
}

function removeIdsFromSet(prev: Set<string>, ids: Iterable<string>): Set<string> {
  if (prev.size === 0) return prev;
  let changed = false;
  const next = new Set(prev);
  for (const rawId of ids) {
    const id = rawId.trim();
    if (id && next.delete(id)) {
      changed = true;
    }
  }
  return changed ? next : prev;
}

const NON_TEXT_INPUT_TYPES = new Set(["checkbox", "radio", "button", "submit", "reset"]);

function isTextEntryElement(el: Element | null): boolean {
  if (!(el instanceof HTMLElement)) return false;
  if (el.isContentEditable || el instanceof HTMLTextAreaElement) return true;
  if (el instanceof HTMLInputElement) {
    return !NON_TEXT_INPUT_TYPES.has((el.type || "text").toLowerCase());
  }
  return false;
}

function areStageItemsEqual(a: PlaysetItemDto[], b: PlaysetItemDto[]): boolean {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) {
    const x = a[i];
    const y = b[i];
    if (
      x.type !== y.type ||
      x.registry_id !== y.registry_id ||
      x.enabled !== y.enabled ||
      x.note !== y.note ||
      x.id !== y.id ||
      x.title !== y.title ||
      x.collapsed !== y.collapsed ||
      x.color !== y.color
    ) {
      return false;
    }
  }
  return true;
}

interface PlaysetCompareModalProps {
  open: boolean;
  currentSlug: string | null;
  playsets: PlaysetSummary[];
  mods?: ModSummary[];
  initialLeftSlug?: string;
  initialRightSlug?: string;
  initialLeftSnapshot?: string;
  initialRightSnapshot?: string;
  simpleMode?: boolean;
  onActivatedPlayset?: (created: CreatePlaysetResponse) => Promise<void> | void;
  onClose: () => void;
}

export function PlaysetCompareModal({
  open,
  currentSlug,
  playsets,
  mods = [],
  initialLeftSlug,
  initialRightSlug,
  initialLeftSnapshot,
  initialRightSnapshot,
  simpleMode = false,
  onActivatedPlayset,
  onClose,
}: PlaysetCompareModalProps) {
  const [viewMode, setViewMode] = useState<CompareViewMode>("builder");
  const [leftSlug, setLeftSlug] = useState("");
  const [rightSlug, setRightSlug] = useState("");
  const [leftSnapshot, setLeftSnapshot] = useState("");
  const [rightSnapshot, setRightSnapshot] = useState("");
  const [rightSeedEpoch, setRightSeedEpoch] = useState(0);

  const [leftSnapshots, setLeftSnapshots] = useState<PlaysetSnapshotDto[]>([]);
  const [rightSnapshots, setRightSnapshots] = useState<PlaysetSnapshotDto[]>([]);

  const [leftItems, setLeftItems] = useState<PlaysetItemDto[]>([]);
  const [baseRightItems, setBaseRightItems] = useState<PlaysetItemDto[]>([]);
  const [stagedState, setStagedState] = useState<StagedRightState>(() => ({
    items: [],
    undoStack: [],
  }));
  const stagedRightItems = stagedState.items;
  const undoStack = stagedState.undoStack;

  const [leftSelectedIds, setLeftSelectedIds] = useState<Set<string>>(() => new Set());
  const [rightSelectedIds, setRightSelectedIds] = useState<Set<string>>(() => new Set());
  const [pinnedSeparatorId, setPinnedSeparatorId] = useState<string | null>(null);

  const [newPlaysetName, setNewPlaysetName] = useState("");
  const [nameManuallyEdited, setNameManuallyEdited] = useState(false);

  const [leftLoading, setLeftLoading] = useState(false);
  const [leftError, setLeftError] = useState<string | null>(null);
  const [rightLoading, setRightLoading] = useState(false);
  const [rightError, setRightError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const stageLocked = creating || rightLoading || rightError !== null;

  const dragPayloadRef = useRef<CompareDragPayload | null>(null);
  const wasOpenRef = useRef(false);
  const playsetsRef = useRef(playsets);
  playsetsRef.current = playsets;

  const modsById = useMemo(() => {
    const map = new Map<string, ModSummary>();
    for (const mod of mods) {
      map.set(mod.registry_id, mod);
    }
    return map;
  }, [mods]);

  const resolvePlaysetName = useCallback((slug: string) => {
    return playsetsRef.current.find((p) => p.slug === slug)?.name ?? (slug || "Playset");
  }, []);

  useEffect(() => {
    if (!open) {
      wasOpenRef.current = false;
      return;
    }
    if (wasOpenRef.current) return;
    wasOpenRef.current = true;

    const currentPlaysets = playsetsRef.current;
    const fallbackSlug = currentSlug ?? currentPlaysets[0]?.slug ?? "";
    const resolvedRight = initialRightSlug ?? fallbackSlug;
    const resolvedLeft =
      initialLeftSlug ??
      (initialLeftSnapshot
        ? fallbackSlug
        : pickSmartDefaultLeftSlug(currentPlaysets, resolvedRight));

    setViewMode("builder");
    setRightSlug(resolvedRight);
    setLeftSlug(resolvedLeft);
    setRightSnapshot(initialRightSnapshot ?? "");
    setLeftSnapshot(initialLeftSnapshot ?? "");
    setRightSeedEpoch((n) => n + 1);
    setLeftSelectedIds(new Set());
    setRightSelectedIds(new Set());
    setPinnedSeparatorId(null);
    setBaseRightItems([]);
    setStagedState({ items: [], undoStack: [] });
    setRightLoading(Boolean(resolvedRight));
    setLeftError(null);
    setRightError(null);
    setSubmitError(null);
    setNameManuallyEdited(false);
    const rightName =
      currentPlaysets.find((p) => p.slug === resolvedRight)?.name ?? (resolvedRight || "Playset");
    setNewPlaysetName(suggestMergedPlaysetName(rightName, currentPlaysets));
  }, [
    open,
    currentSlug,
    initialLeftSlug,
    initialRightSlug,
    initialLeftSnapshot,
    initialRightSnapshot,
  ]);

  // Snapshot dropdown options for Left
  useEffect(() => {
    if (!open || !leftSlug) {
      setLeftSnapshots([]);
      return;
    }
    let cancelled = false;
    api
      .listPlaysetSnapshots(leftSlug)
      .then((res) => {
        if (!cancelled) setLeftSnapshots(res.snapshots);
      })
      .catch(() => {
        if (!cancelled) setLeftSnapshots([]);
      });
    return () => {
      cancelled = true;
    };
  }, [open, leftSlug]);

  // Snapshot dropdown options for Right
  useEffect(() => {
    if (!open || !rightSlug) {
      setRightSnapshots([]);
      return;
    }
    let cancelled = false;
    api
      .listPlaysetSnapshots(rightSlug)
      .then((res) => {
        if (!cancelled) setRightSnapshots(res.snapshots);
      })
      .catch(() => {
        if (!cancelled) setRightSnapshots([]);
      });
    return () => {
      cancelled = true;
    };
  }, [open, rightSlug]);

  // Hydrate Left source items without touching stagedRightItems
  useEffect(() => {
    if (!open || !leftSlug) {
      setLeftItems([]);
      setLeftError(null);
      return;
    }
    let cancelled = false;
    setLeftLoading(true);
    setLeftError(null);

    const loadLeft = async () => {
      if (!leftSnapshot) {
        const res = await api.getPlayset(leftSlug);
        if (!cancelled) setLeftItems(sanitizeStageItems(res.items));
      } else {
        const res = await api.listPlaysetSnapshots(leftSlug);
        if (!cancelled) {
          setLeftSnapshots(res.snapshots);
          const snap = res.snapshots.find((s) => s.snapshot_id === leftSnapshot);
          setLeftItems(sanitizeStageItems(snap?.items ?? []));
        }
      }
    };

    loadLeft()
      .catch((err) => {
        if (!cancelled) {
          setLeftItems([]);
          setLeftError(err instanceof ApiError ? err.detail : "Failed to load source playset.");
        }
      })
      .finally(() => {
        if (!cancelled) setLeftLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [open, leftSlug, leftSnapshot]);

  // Hydrate Right baseline + staged items
  useEffect(() => {
    if (!open || !rightSlug) {
      setBaseRightItems([]);
      setStagedState({ items: [], undoStack: [] });
      setRightLoading(false);
      setRightError(null);
      return;
    }
    let cancelled = false;
    setRightLoading(true);
    setRightError(null);

    const loadRight = async () => {
      let rawItems: PlaysetItemDto[];
      if (!rightSnapshot) {
        const res = await api.getPlayset(rightSlug);
        rawItems = res.items;
      } else {
        const res = await api.listPlaysetSnapshots(rightSlug);
        if (!cancelled) setRightSnapshots(res.snapshots);
        const snap = res.snapshots.find((s) => s.snapshot_id === rightSnapshot);
        rawItems = snap?.items ?? [];
      }
      if (!cancelled) {
        const clean = sanitizeStageItems(rawItems);
        setBaseRightItems(clean);
        setStagedState({ items: cloneItems(clean), undoStack: [] });
        setRightSelectedIds(new Set());
        setPinnedSeparatorId(null);
      }
    };

    loadRight()
      .catch((err) => {
        if (!cancelled) {
          const detail = err instanceof ApiError ? err.detail : "Failed to load target playset.";
          setBaseRightItems([]);
          setStagedState({ items: [], undoStack: [] });
          setRightError(detail);
        }
      })
      .finally(() => {
        if (!cancelled) setRightLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [open, rightSlug, rightSnapshot, rightSeedEpoch]);

  const leftLabel = useMemo(() => {
    const base = playsets.find((p) => p.slug === leftSlug)?.name ?? leftSlug;
    if (!leftSnapshot) return base;
    const snap = leftSnapshots.find((s) => s.snapshot_id === leftSnapshot);
    return `${base} @ ${snap?.label || leftSnapshot}`;
  }, [playsets, leftSlug, leftSnapshot, leftSnapshots]);

  const rightLabel = useMemo(() => {
    const base = playsets.find((p) => p.slug === rightSlug)?.name ?? rightSlug;
    if (!rightSnapshot) return base;
    const snap = rightSnapshots.find((s) => s.snapshot_id === rightSnapshot);
    return `${base} @ ${snap?.label || rightSnapshot}`;
  }, [playsets, rightSlug, rightSnapshot, rightSnapshots]);

  const comparison = useMemo(
    () =>
      computeStageComparison({
        leftItems,
        baseRightItems,
        stagedRightItems,
        modsById,
        leftLabel,
        rightLabel,
      }),
    [leftItems, baseRightItems, stagedRightItems, modsById, leftLabel, rightLabel],
  );

  const pinnedSectionTitle = useMemo(() => {
    if (!pinnedSeparatorId) return null;
    const found = stagedRightItems.find(
      (i) => i.type === "separator" && i.id === pinnedSeparatorId,
    );
    return found ? found.title || "Untitled Section" : null;
  }, [stagedRightItems, pinnedSeparatorId]);

  const applyStageMutation = useCallback(
    (computeNext: (prev: PlaysetItemDto[]) => PlaysetItemDto[]) => {
      if (stageLocked) return;
      setStagedState((prev) => {
        const next = computeNext(prev.items);
        if (areStageItemsEqual(prev.items, next)) {
          return prev;
        }
        const snapshot = cloneItems(prev.items);
        const nextStack =
          prev.undoStack.length >= MAX_UNDO_ENTRIES
            ? [...prev.undoStack.slice(prev.undoStack.length - (MAX_UNDO_ENTRIES - 1)), snapshot]
            : [...prev.undoStack, snapshot];
        return { items: next, undoStack: nextStack };
      });
    },
    [stageLocked],
  );

  const handleUndo = useCallback(() => {
    if (stageLocked || undoStack.length === 0) return;
    const restored = undoStack[undoStack.length - 1];
    setStagedState((prev) => {
      if (prev.undoStack.length === 0) return prev;
      const previous = prev.undoStack[prev.undoStack.length - 1];
      return {
        items: cloneItems(previous),
        undoStack: prev.undoStack.slice(0, -1),
      };
    });
    setRightSelectedIds((prev) => pruneSelectedModIds(prev, restored));
  }, [stageLocked, undoStack]);

  const handleReset = useCallback(() => {
    if (stageLocked || !comparison.stageDelta.isDirty) return;
    applyStageMutation(() => cloneItems(baseRightItems));
    setRightSelectedIds((prev) => pruneSelectedModIds(prev, baseRightItems));
  }, [stageLocked, comparison.stageDelta.isDirty, applyStageMutation, baseRightItems]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (creating) return;
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "z") {
        if (isTextEntryElement(document.activeElement)) {
          return;
        }
        if (undoStack.length > 0) {
          e.preventDefault();
          handleUndo();
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, creating, undoStack.length, handleUndo]);

  if (!open) return null;

  const confirmDiscardIfDirty = (): boolean => {
    if (!comparison.stageDelta.isDirty) return true;
    return window.confirm(DISCARD_CONFIRM_MSG);
  };

  const handleRequestClose = () => {
    if (creating) return;
    if (!confirmDiscardIfDirty()) return;
    onClose();
  };

  const handleSwapSides = () => {
    if (creating) return;
    if (!confirmDiscardIfDirty()) return;
    const prevLeftSlug = leftSlug;
    const prevLeftSnap = leftSnapshot;
    const nextRightSlug = prevLeftSlug;
    setBaseRightItems([]);
    setStagedState({ items: [], undoStack: [] });
    setRightLoading(Boolean(nextRightSlug));
    setRightError(null);
    setLeftSlug(rightSlug);
    setLeftSnapshot(rightSnapshot);
    setRightSlug(nextRightSlug);
    setRightSnapshot(prevLeftSnap);
    setRightSeedEpoch((n) => n + 1);
    setLeftSelectedIds(new Set());
    setRightSelectedIds(new Set());
    if (!nameManuallyEdited) {
      setNewPlaysetName(suggestMergedPlaysetName(resolvePlaysetName(nextRightSlug), playsets));
    }
  };

  const handleChangeRightSlug = (nextSlug: string) => {
    if (nextSlug === rightSlug) return;
    if (!confirmDiscardIfDirty()) return;
    setBaseRightItems([]);
    setStagedState({ items: [], undoStack: [] });
    setRightSelectedIds(new Set());
    setRightLoading(Boolean(nextSlug));
    setRightError(null);
    setRightSlug(nextSlug);
    setRightSnapshot("");
    if (!nameManuallyEdited) {
      setNewPlaysetName(suggestMergedPlaysetName(resolvePlaysetName(nextSlug), playsets));
    }
  };

  const handleChangeRightSnapshot = (nextSnap: string) => {
    if (nextSnap === rightSnapshot) return;
    if (!confirmDiscardIfDirty()) return;
    setBaseRightItems([]);
    setStagedState({ items: [], undoStack: [] });
    setRightSelectedIds(new Set());
    setRightLoading(Boolean(rightSlug));
    setRightError(null);
    setRightSnapshot(nextSnap);
  };

  const handleMoveSeparator = (fromIndex: number, target: StageDropTarget) => {
    applyStageMutation((prev) => {
      const sep = prev[fromIndex];
      if (!sep || sep.type !== "separator") return cloneItems(prev);
      const rawBoundary =
        target.kind === "before"
          ? target.itemIndex
          : target.kind === "after"
            ? target.itemIndex + 1
            : target.kind === "section"
              ? target.separatorIndex + 1
              : -1;
      const remaining = prev.filter((_, idx) => idx !== fromIndex).map((i) => ({ ...i }));
      const insertIdx =
        rawBoundary === -1
          ? findDefaultTailInsertIndex(remaining)
          : Math.max(0, Math.min(fromIndex < rawBoundary ? rawBoundary - 1 : rawBoundary, remaining.length));
      remaining.splice(insertIdx, 0, { ...sep });
      return remaining;
    });
  };

  const handleCreateAndActivate = async () => {
    const trimmedName = newPlaysetName.trim();
    if (!trimmedName || stageLocked || comparison.stageDelta.totalMods === 0) {
      return;
    }
    setCreating(true);
    setSubmitError(null);
    let created: CreatePlaysetResponse;
    try {
      created = await api.createPlayset({
        name: trimmedName,
        clone_from: rightSlug || undefined,
        items: stagedRightItems,
        activate: true,
      });
    } catch (err) {
      setSubmitError(
        err instanceof ApiError ? err.detail : "Failed to create and activate staged playset.",
      );
      setCreating(false);
      return;
    }
    try {
      await onActivatedPlayset?.(created);
    } catch {
      // Playset was already created and activated on the server; close rather than inviting a duplicate retry.
    } finally {
      setCreating(false);
    }
    onClose();
  };

  const activeErrors = [leftError, rightError, submitError].filter(
    (msg): msg is string => Boolean(msg),
  );

  const { stageDelta } = comparison;
  const trimmedNewNameLower = newPlaysetName.trim().toLowerCase();
  const duplicatePlaysetName =
    trimmedNewNameLower.length > 0 &&
    playsets.some((p) => p.name.trim().toLowerCase() === trimmedNewNameLower);
  const createDisabled =
    creating ||
    rightLoading ||
    rightError !== null ||
    !newPlaysetName.trim() ||
    stageDelta.totalMods === 0 ||
    (!stageDelta.isDirty && !rightSnapshot);

  return (
    <ModalShell
      ariaLabel="Compare Playsets and Snapshots"
      onClose={handleRequestClose}
      closeDisabled={creating}
      backdropClassName="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-3 backdrop-blur-xs"
      panelClassName="flex h-[90vh] w-[95vw] max-w-[1760px] flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl"
    >
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 px-5 py-3">
        <div className="flex items-center gap-2">
          <GitCompare className="h-4 w-4 text-cyan-400" />
          <h2 className="text-sm font-semibold text-slate-100">
            Compare Playsets &amp; Snapshots
          </h2>
        </div>

        <div className="flex items-center gap-2">
          <div className="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5 text-xs">
            <button
              type="button"
              disabled={creating}
              aria-pressed={viewMode === "builder"}
              onClick={() => setViewMode("builder")}
              className={`rounded-md px-2.5 py-1 font-medium transition disabled:opacity-50 ${
                viewMode === "builder"
                  ? "bg-cyan-600/25 text-cyan-200 ring-1 ring-cyan-500/40"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Side-by-Side Builder
            </button>
            <button
              type="button"
              disabled={creating}
              aria-pressed={viewMode === "summary"}
              onClick={() => setViewMode("summary")}
              className={`rounded-md px-2.5 py-1 font-medium transition disabled:opacity-50 ${
                viewMode === "summary"
                  ? "bg-cyan-600/25 text-cyan-200 ring-1 ring-cyan-500/40"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Diff Summary
            </button>
          </div>

          <button
            type="button"
            disabled={creating}
            onClick={handleRequestClose}
            aria-label="Close compare modal"
            className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-40"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Selector Strip */}
      <div className="grid grid-cols-1 items-end gap-3 border-b border-slate-800 bg-slate-950/60 px-5 py-2.5 lg:grid-cols-[1fr_auto_1fr]">
        <div className="space-y-1">
          <span className="text-[11px] font-semibold tracking-wide text-slate-400 uppercase">
            Left (Read-Only Source)
          </span>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <select
              aria-label="Left playset"
              disabled={creating}
              value={leftSlug}
              onChange={(e) => {
                setLeftSlug(e.target.value);
                setLeftSnapshot("");
                setLeftSelectedIds(new Set());
              }}
              className="h-8 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
            >
              {playsets.map((p) => (
                <option key={p.slug} value={p.slug}>
                  {p.name}
                </option>
              ))}
            </select>
            <select
              aria-label="Left snapshot"
              disabled={creating}
              value={leftSnapshot}
              onChange={(e) => {
                setLeftSnapshot(e.target.value);
                setLeftSelectedIds(new Set());
              }}
              className="h-8 w-full rounded-md border border-slate-800 bg-slate-950 px-2.5 text-xs text-slate-300 focus:border-cyan-500 focus:outline-none"
            >
              <option value="">Current State</option>
              {leftSnapshots.map((s) => (
                <option key={s.snapshot_id} value={s.snapshot_id}>
                  [{s.reason}] {s.label || s.snapshot_id}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="flex justify-center">
          <button
            type="button"
            disabled={creating}
            onClick={handleSwapSides}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-40"
          >
            <ArrowLeftRight className="h-3.5 w-3.5 text-cyan-400" />
            Swap Sides
          </button>
        </div>

        <div className="space-y-1">
          <span className="text-[11px] font-semibold tracking-wide text-cyan-300 uppercase">
            Right (Staged Target)
          </span>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <select
              aria-label="Right playset"
              disabled={creating}
              value={rightSlug}
              onChange={(e) => handleChangeRightSlug(e.target.value)}
              className="h-8 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
            >
              {playsets.map((p) => (
                <option key={p.slug} value={p.slug}>
                  {p.name}
                </option>
              ))}
            </select>
            <select
              aria-label="Right snapshot"
              disabled={creating}
              value={rightSnapshot}
              onChange={(e) => handleChangeRightSnapshot(e.target.value)}
              className="h-8 w-full rounded-md border border-slate-800 bg-slate-950 px-2.5 text-xs text-slate-300 focus:border-cyan-500 focus:outline-none"
            >
              <option value="">Current State</option>
              {rightSnapshots.map((s) => (
                <option key={s.snapshot_id} value={s.snapshot_id}>
                  [{s.reason}] {s.label || s.snapshot_id}
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {activeErrors.length > 0 && (
        <div className="mx-5 mt-2.5 space-y-1 rounded-md border border-rose-500/40 bg-rose-500/10 p-2.5 text-xs text-rose-200">
          {activeErrors.map((msg, idx) => (
            <div key={`${idx}-${msg}`} className="flex items-start gap-2">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
              <span>{msg}</span>
            </div>
          ))}
        </div>
      )}

      {/* Main Workspace */}
      {viewMode === "builder" ? (
        <div
          inert={creating || undefined}
          className={`grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-2 ${creating ? "pointer-events-none opacity-60" : ""}`}
        >
          <CompareSourcePane
            leftItems={leftItems}
            modsById={modsById}
            comparison={comparison}
            selectedIds={leftSelectedIds}
            onSelectedIdsChange={setLeftSelectedIds}
            pinnedSectionTitle={pinnedSectionTitle}
            loading={leftLoading}
            disabled={creating}
            stageDisabled={stageLocked}
            simpleMode={simpleMode}
            dragPayloadRef={dragPayloadRef}
            onStageSingleMod={(regId) => {
              if (stageLocked) return;
              applyStageMutation((prev) =>
                stageSingleLeftMod({
                  leftItems,
                  stagedItems: prev,
                  registryId: regId,
                  targetSeparatorId: pinnedSeparatorId,
                }),
              );
              setLeftSelectedIds((prev) => removeIdsFromSet(prev, [regId]));
            }}
            onAlignMod={(regId) => {
              if (stageLocked) return;
              applyStageMutation((prev) =>
                alignSharedModToLeftNeighbor({
                  leftItems,
                  stagedItems: prev,
                  registryId: regId,
                  baseRightItems,
                }),
              );
              setLeftSelectedIds((prev) => removeIdsFromSet(prev, [regId]));
            }}
            onStageMissing={() => {
              if (stageLocked) return;
              applyStageMutation((prev) =>
                stageMissingMods({
                  leftItems,
                  stagedItems: prev,
                  selectedRegistryIds: leftSelectedIds,
                  targetSeparatorId: pinnedSeparatorId,
                }),
              );
              setLeftSelectedIds(new Set());
            }}
          />

          <CompareTargetPane
            stagedItems={stagedRightItems}
            modsById={modsById}
            comparison={comparison}
            selectedIds={rightSelectedIds}
            onSelectedIdsChange={setRightSelectedIds}
            pinnedSeparatorId={pinnedSeparatorId}
            onTogglePinSeparator={(sepId) => {
              if (stageLocked) return;
              setPinnedSeparatorId((prev) => (prev === sepId ? null : sepId));
            }}
            undoCount={undoStack.length}
            loading={rightLoading}
            disabled={stageLocked}
            dragPayloadRef={dragPayloadRef}
            onDropMods={(entries: StageModEntry[], target: StageDropTarget) => {
              if (stageLocked) return;
              const placedIds = entries.map((e) => e.registry_id);
              applyStageMutation((prev) => insertOrMoveModsIntoStage(prev, entries, target));
              setLeftSelectedIds((prev) => removeIdsFromSet(prev, placedIds));
              setRightSelectedIds((prev) => removeIdsFromSet(prev, placedIds));
            }}
            onMoveSeparator={handleMoveSeparator}
            onToggleModEnabled={(idx) =>
              applyStageMutation((prev) =>
                prev.map((it, i) => (i === idx ? { ...it, enabled: !it.enabled } : { ...it })),
              )
            }
            onRemoveItem={(idx) => {
              if (stageLocked) return;
              const removed = stagedRightItems[idx];
              if (removed?.type === "separator" && removed.id === pinnedSeparatorId) {
                setPinnedSeparatorId(null);
              }
              if (removed?.type === "mod" && removed.registry_id) {
                const rId = removed.registry_id.trim();
                setRightSelectedIds((prev) => removeIdsFromSet(prev, [rId]));
              }
              applyStageMutation((prev) =>
                prev.filter((_, i) => i !== idx).map((it) => ({ ...it })),
              );
            }}
            onRemoveSelectedMods={() => {
              if (stageLocked || rightSelectedIds.size === 0) return;
              const toDrop = new Set(rightSelectedIds);
              setRightSelectedIds(new Set());
              applyStageMutation((prev) =>
                prev
                  .filter((it) => it.type !== "mod" || !toDrop.has((it.registry_id ?? "").trim()))
                  .map((it) => ({ ...it })),
              );
            }}
            onUndo={handleUndo}
            onReset={handleReset}
          />
        </div>
      ) : (
        <div
          inert={creating || undefined}
          className={`flex min-h-0 flex-1 flex-col ${creating ? "pointer-events-none opacity-60" : ""}`}
        >
          <CompareDiffSummary
            diff={comparison.diffSummary}
            loading={leftLoading || rightLoading}
            disabled={stageLocked}
            onStageMod={(regId) => {
              if (stageLocked) return;
              applyStageMutation((prev) =>
                stageSingleLeftMod({
                  leftItems,
                  stagedItems: prev,
                  registryId: regId,
                  targetSeparatorId: pinnedSeparatorId,
                }),
              );
              setLeftSelectedIds((prev) => removeIdsFromSet(prev, [regId]));
            }}
          />
        </div>
      )}

      {/* Footer Create & Activate Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-800 bg-slate-950/80 px-5 py-3">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2">
            <label
              htmlFor="compare-new-playset-name"
              className="text-xs font-medium text-slate-300"
            >
              New Playset Name
            </label>
            <input
              id="compare-new-playset-name"
              type="text"
              aria-label="New playset name"
              disabled={creating}
              value={newPlaysetName}
              onChange={(e) => {
                setNewPlaysetName(e.target.value);
                setNameManuallyEdited(true);
              }}
              className="h-8 w-56 rounded-md border border-slate-700 bg-slate-950 px-2.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
            />
          </div>

          {duplicatePlaysetName && (
            <span className="inline-flex items-center gap-1 rounded border border-amber-500/40 bg-amber-950/50 px-2 py-0.5 text-[11px] font-medium text-amber-200">
              <AlertTriangle className="h-3 w-3 shrink-0 text-amber-400" />
              A playset named &ldquo;{newPlaysetName.trim()}&rdquo; already exists — Apply to
              Paradox matches launcher playsets by name and will overwrite that launcher playset.
            </span>
          )}

          {rightSnapshot && (
            <span className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-[11px] text-slate-300">
              Triage choices inherit from current playset
            </span>
          )}

          <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] text-slate-400">
            <span>
              {stageDelta.totalMods} mods · {stageDelta.enabledMods} enabled
            </span>
            <span className="text-slate-600">|</span>
            {stageDelta.isDirty ? (
              <span className="text-cyan-300">
                +{stageDelta.added} added · ~{stageDelta.moved} moved · !{stageDelta.toggled}{" "}
                toggled · -{stageDelta.removed} removed
                {stageDelta.separatorChanged ? " · sections edited" : ""}
              </span>
            ) : (
              <span>No staged changes</span>
            )}
            {stageDelta.notInstalledStagedCount > 0 && (
              <span className="inline-flex items-center gap-1 rounded border border-amber-500/40 bg-amber-950/50 px-1.5 py-0.5 font-sans text-[11px] font-medium text-amber-300">
                <AlertTriangle className="h-3 w-3" />
                {stageDelta.notInstalledStagedCount} not installed
              </span>
            )}
          </div>
        </div>

        <div className="flex items-center gap-2">
          {creating && (
            <span className="text-[11px] text-slate-400">
              Indexing can take up to a minute for large playsets…
            </span>
          )}
          <button
            type="button"
            disabled={creating}
            onClick={handleRequestClose}
            className="h-8 rounded-md border border-slate-700 bg-slate-800 px-3 text-xs font-medium text-slate-300 hover:bg-slate-700 disabled:opacity-40"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={createDisabled}
            onClick={() => void handleCreateAndActivate()}
            className="inline-flex h-8 items-center gap-1.5 rounded-md bg-cyan-600 px-3.5 text-xs font-semibold text-white hover:bg-cyan-500 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {creating ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                Creating &amp; indexing…
              </>
            ) : (
              "Create & Load Playset"
            )}
          </button>
        </div>
      </div>
    </ModalShell>
  );
}
