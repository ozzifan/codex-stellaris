import { useMemo, useRef, useState, type DragEvent, type MutableRefObject } from "react";
import { ArrowDown, ArrowUp, Crosshair, GripVertical, RotateCcw, Search, Undo2, X } from "lucide-react";
import type { ModSummary, PlaysetItemDto } from "../../api/types";
import type { StageComparison, StageDropTarget, StageModEntry } from "../../utils/playsetStaging";
import {
  COMPARE_DRAG_MIME,
  getCompareSeparatorClasses,
  readDragPayload,
  resolveCompareModName,
  resolveRowDropPosition,
  useClearDraggingOnWindowEnd,
  type CompareDragPayload,
} from "./compareShared";

type RightFilter = "all" | "changed" | "enabled";
type HoverDropState = StageDropTarget | null;

interface CompareTargetPaneProps {
  stagedItems: PlaysetItemDto[];
  modsById: ReadonlyMap<string, ModSummary>;
  comparison: StageComparison;
  selectedIds: ReadonlySet<string>;
  onSelectedIdsChange: (next: Set<string>) => void;
  pinnedSeparatorId: string | null;
  onTogglePinSeparator: (separatorId: string) => void;
  undoCount: number;
  loading: boolean;
  disabled?: boolean;
  dragPayloadRef: MutableRefObject<CompareDragPayload | null>;
  onDropMods: (mods: StageModEntry[], target: StageDropTarget) => void;
  onMoveSeparator: (fromIndex: number, target: StageDropTarget) => void;
  onToggleModEnabled: (itemIndex: number) => void;
  onRemoveItem: (itemIndex: number) => void;
  onRemoveSelectedMods: () => void;
  onUndo: () => void;
  onReset: () => void;
}

interface MoveButtonsProps {
  label: string;
  disabled: boolean;
  /** Positions of the neighbouring rows in the staged list, if there are any. */
  prev: number | undefined;
  next: number | undefined;
  onMove: (target: StageDropTarget) => void;
}

/** Keyboard alternative to dragging a row. */
function MoveButtons({ label, disabled, prev, next, onMove }: MoveButtonsProps) {
  const cls = "rounded p-0.5 text-slate-400 hover:bg-slate-800 hover:text-cyan-200 disabled:opacity-40";
  return (
    <>
      <button type="button" disabled={disabled || prev === undefined} aria-label={`Move ${label} up`} onClick={() => prev !== undefined && onMove({ kind: "before", itemIndex: prev })} className={cls}>
        <ArrowUp className="h-3 w-3" />
      </button>
      <button type="button" disabled={disabled || next === undefined} aria-label={`Move ${label} down`} onClick={() => next !== undefined && onMove({ kind: "after", itemIndex: next })} className={cls}>
        <ArrowDown className="h-3 w-3" />
      </button>
    </>
  );
}

export function CompareTargetPane(props: CompareTargetPaneProps) {
  const {
    stagedItems, modsById, comparison, selectedIds, onSelectedIdsChange,
    pinnedSeparatorId, onTogglePinSeparator, undoCount, loading, disabled = false,
    dragPayloadRef, onDropMods, onMoveSeparator, onToggleModEnabled, onRemoveItem,
    onRemoveSelectedMods, onUndo, onReset,
  } = props;
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<RightFilter>("all");
  const [hoverDrop, setHoverDrop] = useState<HoverDropState>(null);
  const [draggingCount, setDraggingCount] = useState(0);
  const anchorRegIdRef = useRef<string | null>(null);

  useClearDraggingOnWindowEnd(draggingCount, setDraggingCount);

  const activeSelectedIds = useMemo(() => {
    if (selectedIds.size === 0) return selectedIds;
    const stagedModIds = new Set<string>();
    for (const item of stagedItems) {
      if (item.type === "mod" && typeof item.registry_id === "string") {
        const regId = item.registry_id.trim();
        if (regId) stagedModIds.add(regId);
      }
    }
    const next = new Set<string>();
    for (const id of selectedIds) if (stagedModIds.has(id)) next.add(id);
    return next;
  }, [selectedIds, stagedItems]);

  const changedCount = useMemo(() => {
    let count = 0;
    for (const ann of comparison.rightByRegId.values()) if (ann.changed) count += 1;
    return count;
  }, [comparison.rightByRegId]);

  const visibleEntries = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (filter === "all" && !q) return stagedItems.map((item, index) => ({ item, index }));
    const out: Array<{ item: PlaysetItemDto; index: number }> = [];
    stagedItems.forEach((item, index) => {
      if (item.type === "separator") return;
      const regId = (item.registry_id ?? "").trim();
      const ann = comparison.rightByRegId.get(regId);
      if (!regId || !ann) return;
      if (filter === "changed" && !ann.changed) return;
      if (filter === "enabled" && !item.enabled) return;
      if (q) {
        const name = resolveCompareModName(regId, modsById.get(regId)).toLowerCase();
        if (!name.includes(q) && !regId.toLowerCase().includes(q)) return;
      }
      out.push({ item, index });
    });
    return out;
  }, [stagedItems, comparison.rightByRegId, filter, search, modsById]);

  const visibleModIds = useMemo(
    () => visibleEntries.filter((e) => e.item.type === "mod" && Boolean(e.item.registry_id?.trim())).map((e) => e.item.registry_id!.trim()),
    [visibleEntries],
  );

  const handleToggleSelectMod = (regId: string, shiftKey: boolean) => {
    if (disabled) return;
    const next = new Set(activeSelectedIds);
    if (shiftKey && anchorRegIdRef.current) {
      const aIdx = visibleModIds.indexOf(anchorRegIdRef.current);
      const bIdx = visibleModIds.indexOf(regId);
      if (aIdx !== -1 && bIdx !== -1) {
        for (let i = Math.min(aIdx, bIdx); i <= Math.max(aIdx, bIdx); i += 1) next.add(visibleModIds[i]);
        onSelectedIdsChange(next);
        return;
      }
    }
    if (next.has(regId)) next.delete(regId);
    else next.add(regId);
    anchorRegIdRef.current = regId;
    onSelectedIdsChange(next);
  };

  const buildRightDragEntries = (draggedRegId: string, draggedItem: PlaysetItemDto): StageModEntry[] => {
    if (!activeSelectedIds.has(draggedRegId)) {
      return [{ registry_id: draggedRegId, enabled: draggedItem.enabled, note: draggedItem.note ?? "" }];
    }
    const entries: StageModEntry[] = [];
    for (const item of stagedItems) {
      const rId = item.type === "mod" && item.registry_id ? item.registry_id.trim() : "";
      if (rId && activeSelectedIds.has(rId)) entries.push({ registry_id: rId, enabled: item.enabled, note: item.note ?? "" });
    }
    return entries;
  };

  const dispatchDrop = (e: DragEvent<HTMLElement>, target: StageDropTarget) => {
    e.preventDefault();
    e.stopPropagation();
    const payload = readDragPayload(e, dragPayloadRef);
    dragPayloadRef.current = null;
    setDraggingCount(0);
    setHoverDrop(null);
    if (disabled || !payload) return;
    if (payload.separatorIndex !== undefined && payload.mods.length === 0) onMoveSeparator(payload.separatorIndex, target);
    else if (payload.mods.length > 0) onDropMods(payload.mods, target);
  };

  const filterPills: Array<{ id: RightFilter; label: string }> = [
    { id: "all", label: `All (${comparison.stageDelta.totalMods})` },
    { id: "changed", label: `Changed (${changedCount})` },
    { id: "enabled", label: `Enabled (${comparison.stageDelta.enabledMods})` },
  ];

  return (
    <div data-testid="compare-target-pane" className="flex min-h-0 flex-1 flex-col">
      <div className="space-y-2 border-b border-slate-800 bg-slate-950/40 px-3.5 py-2.5">
        <div className="relative">
          <Search className="pointer-events-none absolute top-2 left-2.5 h-3.5 w-3.5 text-slate-500" />
          <input type="text" disabled={disabled} value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search staged target playset" placeholder="Search Staged Right mods..." className="h-7 w-full rounded-md border border-slate-700 bg-slate-950 pr-2.5 pl-8 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none disabled:opacity-50" />
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1">
            {filterPills.map((pill) => (
              <button key={pill.id} type="button" disabled={disabled} aria-pressed={filter === pill.id} onClick={() => setFilter(pill.id)} className={`rounded-md px-2 py-0.5 text-[11px] font-medium transition disabled:opacity-50 ${filter === pill.id ? "bg-cyan-600/25 text-cyan-200 ring-1 ring-cyan-500/40" : "bg-slate-900 text-slate-400 hover:text-slate-200"}`}>
                {pill.label}
              </button>
            ))}
          </div>
          <div className="flex items-center gap-1.5">
            {draggingCount > 1 && (
              <span className="rounded border border-cyan-500/40 bg-cyan-500/20 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-cyan-200">
                Dragging {draggingCount} mods
              </span>
            )}
            {activeSelectedIds.size > 0 && (
              <button type="button" disabled={disabled} onClick={onRemoveSelectedMods} className="rounded-md border border-rose-500/40 bg-rose-950/40 px-2 py-0.5 text-[11px] font-medium text-rose-200 hover:bg-rose-900/50 disabled:opacity-40">
                Remove Selected ({activeSelectedIds.size})
              </button>
            )}
            <button type="button" disabled={disabled || undoCount === 0} aria-label="Undo staged change" onClick={onUndo} className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-40">
              <Undo2 className="h-3 w-3 text-cyan-400" /> {undoCount > 0 ? `Undo (${undoCount})` : "Undo"}
            </button>
            <button type="button" disabled={disabled || !comparison.stageDelta.isDirty} aria-label="Reset staged changes" onClick={onReset} className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-40">
              <RotateCcw className="h-3 w-3 text-amber-400" /> Reset
            </button>
          </div>
        </div>
      </div>

      <div className="flex flex-1 flex-col divide-y divide-slate-800/70 overflow-y-auto">
        {loading ? (
          <div className="py-10 text-center text-xs text-slate-400">Loading target playset...</div>
        ) : (
          <>
            {visibleEntries.map(({ item, index }, pos) => {
              const prev = visibleEntries[pos - 1]?.index;
              const next = visibleEntries[pos + 1]?.index;
              if (item.type === "separator") {
                const sepId = item.id ?? `sep-${index}`;
                const title = item.title || "Untitled Section";
                const isPinned = pinnedSeparatorId === sepId;
                const isSectionDrop = hoverDrop?.kind === "section" && hoverDrop.separatorIndex === index;
                const showSepBefore = hoverDrop?.kind === "before" && hoverDrop.itemIndex === index;
                const showSepAfter = hoverDrop?.kind === "after" && hoverDrop.itemIndex === index;
                return (
                  <div
                    key={`right-sep-${sepId}`}
                    data-testid={`right-sep-row-${sepId}`}
                    draggable={!disabled}
                    onDragStart={(e) => {
                      if (disabled) { e.preventDefault(); return; }
                      const payload: CompareDragPayload = { source: "right", mods: [], separatorIndex: index };
                      dragPayloadRef.current = payload;
                      try { e.dataTransfer?.setData(COMPARE_DRAG_MIME, JSON.stringify(payload)); } catch { /* fallback */ }
                    }}
                    onDragEnd={() => { dragPayloadRef.current = null; setDraggingCount(0); setHoverDrop(null); }}
                    onDragOver={(e) => {
                      if (disabled) return;
                      e.preventDefault();
                      const isSepDrag = dragPayloadRef.current?.separatorIndex !== undefined && dragPayloadRef.current.mods.length === 0;
                      setHoverDrop(isSepDrag ? { kind: resolveRowDropPosition(e), itemIndex: index } : { kind: "section", separatorIndex: index });
                    }}
                    onDragLeave={() =>
                      setHoverDrop((p) =>
                        (p?.kind === "section" && p.separatorIndex === index) || ((p?.kind === "before" || p?.kind === "after") && p.itemIndex === index) ? null : p,
                      )
                    }
                    onDrop={(e) => {
                      const payload = readDragPayload(e, dragPayloadRef);
                      const target: StageDropTarget =
                        payload?.separatorIndex !== undefined && payload.mods.length === 0
                          ? { kind: resolveRowDropPosition(e), itemIndex: index }
                          : { kind: "section", separatorIndex: index };
                      dispatchDrop(e, target);
                    }}
                    className={`relative flex items-center justify-between gap-2 border-l-4 px-3 py-1.5 text-xs font-semibold transition ${getCompareSeparatorClasses(item.color)} ${isSectionDrop ? "ring-2 ring-inset ring-cyan-400" : ""}`}
                  >
                    {showSepBefore && <div data-testid={`right-sep-drop-before-${sepId}`} className="pointer-events-none absolute inset-x-0 top-0 h-0.5 bg-cyan-400" />}
                    {showSepAfter && <div data-testid={`right-sep-drop-after-${sepId}`} className="pointer-events-none absolute inset-x-0 bottom-0 h-0.5 bg-cyan-400" />}
                    <div className="flex min-w-0 items-center gap-2">
                      <GripVertical className="h-3.5 w-3.5 shrink-0 cursor-grab opacity-70" />
                      <span className="truncate">{title}</span>
                      {isSectionDrop && <span className="rounded bg-cyan-500/25 px-1.5 py-0.5 text-[10px] text-cyan-100">Drop at end of &ldquo;{title}&rdquo;</span>}
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      <MoveButtons label={`section ${title}`} disabled={disabled} prev={prev} next={next} onMove={(target) => onMoveSeparator(index, target)} />
                      <button type="button" disabled={disabled} aria-pressed={isPinned} aria-label={`Pin section ${title} as staging target`} onClick={() => onTogglePinSeparator(sepId)} className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-[10px] font-medium transition disabled:opacity-40 ${isPinned ? "border border-cyan-400 bg-cyan-500/30 text-cyan-100" : "border border-slate-600/70 bg-slate-900/70 text-slate-300 hover:bg-slate-800"}`}>
                        <Crosshair className="h-3 w-3" /> Target
                      </button>
                      <button type="button" disabled={disabled} aria-label={`Remove section ${title}`} onClick={() => onRemoveItem(index)} className="rounded p-0.5 text-slate-300 hover:bg-rose-950/60 hover:text-rose-300 disabled:opacity-40">
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                );
              }

              const regId = (item.registry_id ?? "").trim();
              const ann = comparison.rightByRegId.get(regId);
              if (!regId || !ann) return null;
              const displayName = resolveCompareModName(regId, modsById.get(regId));
              const isSelected = activeSelectedIds.has(regId);
              const showBefore = hoverDrop?.kind === "before" && hoverDrop.itemIndex === index;
              const showAfter = hoverDrop?.kind === "after" && hoverDrop.itemIndex === index;

              return (
                <div
                  key={`right-${regId}`}
                  data-testid={`right-mod-row-${regId}`}
                  draggable={!disabled}
                  onDragStart={(e) => {
                    if (disabled) { e.preventDefault(); return; }
                    const modsToDrag = buildRightDragEntries(regId, item);
                    const payload: CompareDragPayload = { source: "right", mods: modsToDrag };
                    dragPayloadRef.current = payload;
                    setDraggingCount(modsToDrag.length > 1 ? modsToDrag.length : 0);
                    try {
                      e.dataTransfer?.setData(COMPARE_DRAG_MIME, JSON.stringify(payload));
                      if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
                    } catch { /* fallback */ }
                  }}
                  onDragEnd={() => { dragPayloadRef.current = null; setDraggingCount(0); setHoverDrop(null); }}
                  onDragOver={(e) => { if (!disabled) { e.preventDefault(); setHoverDrop({ kind: resolveRowDropPosition(e), itemIndex: index }); } }}
                  onDragLeave={() => setHoverDrop((p) => ((p?.kind === "before" || p?.kind === "after") && p.itemIndex === index ? null : p))}
                  onDrop={(e) => dispatchDrop(e, { kind: resolveRowDropPosition(e), itemIndex: index })}
                  className={`relative flex items-center gap-2 px-3 py-1.5 text-xs transition hover:bg-slate-800/50 ${isSelected ? "bg-cyan-950/25" : ""} ${!item.enabled ? "opacity-65" : ""}`}
                >
                  {showBefore && <div className="pointer-events-none absolute inset-x-0 top-0 h-0.5 bg-cyan-400" />}
                  {showAfter && <div className="pointer-events-none absolute inset-x-0 bottom-0 h-0.5 bg-cyan-400" />}
                  <input
                    type="checkbox"
                    disabled={disabled}
                    checked={isSelected}
                    aria-label={`Select staged ${displayName}`}
                    onClick={(e) => e.stopPropagation()}
                    onChange={(e) => handleToggleSelectMod(regId, Boolean((e.nativeEvent as MouseEvent).shiftKey))}
                    className="h-3.5 w-3.5 shrink-0 cursor-pointer rounded accent-cyan-500"
                  />
                  <GripVertical className="h-3.5 w-3.5 shrink-0 cursor-grab text-slate-500" />
                  <span className="w-8 shrink-0 text-right font-mono text-[11px] text-slate-400">#{ann.stagedPos}</span>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="truncate font-medium text-slate-100">{displayName}</span>
                      {!ann.installed && <span className="rounded border border-amber-500/40 bg-amber-950/50 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">Not Installed</span>}
                      {ann.added && <span className="rounded border border-emerald-500/40 bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">+ Added</span>}
                      {ann.moved && <span className="rounded border border-cyan-500/40 bg-cyan-500/15 px-1.5 py-0.5 font-mono text-[10px] text-cyan-200">Moved (was #{ann.basePos})</span>}
                      {ann.toggled && <span className="rounded border border-violet-500/40 bg-violet-500/15 px-1.5 py-0.5 text-[10px] text-violet-200">Toggled</span>}
                    </div>
                    <div className="truncate font-mono text-[10px] text-slate-500">{regId}</div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    <MoveButtons label={displayName} disabled={disabled} prev={prev} next={next} onMove={(target) => onDropMods([{ registry_id: regId, enabled: item.enabled, note: item.note }], target)} />
                    <button
                      type="button"
                      disabled={disabled}
                      aria-label={`Toggle ${displayName} enabled`}
                      onClick={() => onToggleModEnabled(index)}
                      className={`rounded px-2 py-0.5 font-mono text-[10px] font-medium transition disabled:opacity-40 ${
                        item.enabled ? "border border-emerald-500/40 bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25" : "border border-slate-700 bg-slate-800 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      {item.enabled ? "enabled" : "disabled"}
                    </button>
                    <button type="button" disabled={disabled} aria-label={`Remove ${displayName} from stage`} onClick={() => onRemoveItem(index)} className="rounded p-1 text-slate-400 hover:bg-rose-950/60 hover:text-rose-300 disabled:opacity-40">
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              );
            })}
            <div
              data-testid="right-end-dropzone"
              onDragOver={(e) => { if (!disabled) { e.preventDefault(); setHoverDrop({ kind: "end" }); } }}
              onDragLeave={() => setHoverDrop((p) => (p?.kind === "end" ? null : p))}
              onDrop={(e) => dispatchDrop(e, { kind: "end" })}
              className={`min-h-12 flex-1 px-4 py-3 text-center text-[11px] transition ${
                hoverDrop?.kind === "end" ? "border-t-2 border-cyan-400 bg-cyan-950/30 text-cyan-200" : "text-slate-500"
              }`}
            >
              {visibleEntries.length === 0
                ? stagedItems.length === 0
                  ? "No mods in staged playset. Drag or stage mods from the Left source pane."
                  : "No staged mods match the current filter."
                : "Drop here to place at end of load order (before Codex patches)"}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
