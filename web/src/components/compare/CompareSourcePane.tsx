import { useMemo, useRef, useState, type MutableRefObject } from "react";
import { ArrowRight, GripVertical, Plus, Search } from "lucide-react";
import type { ModSummary, PlaysetItemDto } from "../../api/types";
import type { LeftRowAnnotation, StageComparison, StageModEntry } from "../../utils/playsetStaging";
import {
  COMPARE_DRAG_MIME,
  getCompareSeparatorClasses,
  resolveCompareModName,
  useClearDraggingOnWindowEnd,
  type CompareDragPayload,
} from "./compareShared";

export { COMPARE_DRAG_MIME, getCompareSeparatorClasses, resolveCompareModName, type CompareDragPayload };

type LeftFilter = "all" | "only_left" | "reordered" | "added_to_stage";

interface CompareSourcePaneProps {
  leftItems: PlaysetItemDto[];
  modsById: ReadonlyMap<string, ModSummary>;
  comparison: StageComparison;
  selectedIds: ReadonlySet<string>;
  onSelectedIdsChange: (next: Set<string>) => void;
  pinnedSectionTitle: string | null;
  loading: boolean;
  disabled?: boolean;
  stageDisabled?: boolean;
  simpleMode?: boolean;
  dragPayloadRef: MutableRefObject<CompareDragPayload | null>;
  onStageSingleMod: (registryId: string) => void;
  onAlignMod: (registryId: string) => void;
  onStageMissing: () => void;
}

function renderLeftStatusPill(ann: LeftRowAnnotation) {
  if (ann.status === "only_left") {
    return <span className="rounded border border-cyan-500/40 bg-cyan-500/15 px-1.5 py-0.5 text-[10px] font-medium text-cyan-200">Only in Left</span>;
  }
  if (ann.status === "added_to_stage") {
    return <span className="rounded border border-emerald-500/40 bg-emerald-500/15 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300">Added → #{ann.stagedPos}</span>;
  }
  if (ann.status === "in_both_reordered") {
    return <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-200">Order Differs (Right #{ann.stagedPos})</span>;
  }
  return <span className="rounded border border-slate-700 bg-slate-800/80 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">In Right #{ann.stagedPos}</span>;
}

export function CompareSourcePane(props: CompareSourcePaneProps) {
  const {
    leftItems, modsById, comparison, selectedIds, onSelectedIdsChange,
    pinnedSectionTitle, loading, disabled = false, stageDisabled = false, simpleMode = false,
    dragPayloadRef, onStageSingleMod, onAlignMod, onStageMissing,
  } = props;
  const actionDisabled = disabled || stageDisabled;
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<LeftFilter>("all");
  const [draggingCount, setDraggingCount] = useState(0);
  const anchorRegIdRef = useRef<string | null>(null);

  useClearDraggingOnWindowEnd(draggingCount, setDraggingCount);

  const visibleEntries = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (filter === "all" && !q) return leftItems.map((item, index) => ({ item, index }));
    const out: Array<{ item: PlaysetItemDto; index: number }> = [];
    let pendingSep: { item: PlaysetItemDto; index: number } | null = null;
    leftItems.forEach((item, index) => {
      if (item.type === "separator") {
        pendingSep = { item, index };
        return;
      }
      const regId = typeof item.registry_id === "string" ? item.registry_id.trim() : "";
      const ann = regId ? comparison.leftByRegId.get(regId) : undefined;
      if (!ann) return;
      if (filter === "only_left" && ann.status !== "only_left") return;
      if (filter === "reordered" && ann.status !== "in_both_reordered") return;
      if (filter === "added_to_stage" && ann.status !== "added_to_stage") return;
      if (q) {
        const name = resolveCompareModName(regId, modsById.get(regId)).toLowerCase();
        if (!name.includes(q) && !regId.toLowerCase().includes(q)) return;
      }
      if (pendingSep) {
        out.push(pendingSep);
        pendingSep = null;
      }
      out.push({ item, index });
    });
    return out;
  }, [leftItems, comparison.leftByRegId, filter, search, modsById]);

  const sectionInstalledModsMap = useMemo(() => {
    const map = new Map<number, string[]>();
    let curSep: number | null = null;
    for (const { item, index } of visibleEntries) {
      if (item.type === "separator") {
        curSep = index;
        map.set(index, []);
        continue;
      }
      const regId = typeof item.registry_id === "string" ? item.registry_id.trim() : "";
      if (curSep !== null && regId && comparison.leftByRegId.get(regId)?.installed) {
        map.get(curSep)?.push(regId);
      }
    }
    return map;
  }, [visibleEntries, comparison.leftByRegId]);

  const visibleModIds = useMemo(
    () => visibleEntries.filter((e) => e.item.type === "mod" && Boolean(e.item.registry_id?.trim())).map((e) => e.item.registry_id!.trim()),
    [visibleEntries],
  );
  const visibleInstalledIds = useMemo(
    () => visibleModIds.filter((id) => comparison.leftByRegId.get(id)?.installed),
    [visibleModIds, comparison.leftByRegId],
  );
  const allVisibleInstalledSelected =
    visibleInstalledIds.length > 0 && visibleInstalledIds.every((id) => selectedIds.has(id));

  const selectedMissingCount = useMemo(() => {
    let count = 0;
    for (const id of selectedIds) if (comparison.leftByRegId.get(id)?.status === "only_left") count += 1;
    return count;
  }, [selectedIds, comparison.leftByRegId]);

  const handleToggleSelectMod = (regId: string, shiftKey: boolean) => {
    if (disabled) return;
    const next = new Set(selectedIds);
    if (shiftKey && anchorRegIdRef.current) {
      const aIdx = visibleModIds.indexOf(anchorRegIdRef.current);
      const bIdx = visibleModIds.indexOf(regId);
      if (aIdx !== -1 && bIdx !== -1) {
        for (let i = Math.min(aIdx, bIdx); i <= Math.max(aIdx, bIdx); i += 1) {
          const id = visibleModIds[i];
          if (comparison.leftByRegId.get(id)?.installed || id === regId) next.add(id);
        }
        onSelectedIdsChange(next);
        return;
      }
    }
    if (next.has(regId)) next.delete(regId);
    else next.add(regId);
    anchorRegIdRef.current = regId;
    onSelectedIdsChange(next);
  };

  const toggleIdBatch = (ids: string[], allSelected: boolean) => {
    if (disabled) return;
    const next = new Set(selectedIds);
    for (const id of ids) {
      if (allSelected) next.delete(id);
      else next.add(id);
    }
    onSelectedIdsChange(next);
  };

  const buildDragEntries = (draggedRegId: string, draggedItem: PlaysetItemDto): StageModEntry[] => {
    if (!selectedIds.has(draggedRegId)) {
      return [{ registry_id: draggedRegId, enabled: draggedItem.enabled, note: draggedItem.note ?? "" }];
    }
    const entries: StageModEntry[] = [];
    for (const item of leftItems) {
      const rId = item.type === "mod" && item.registry_id ? item.registry_id.trim() : "";
      if (rId && selectedIds.has(rId)) entries.push({ registry_id: rId, enabled: item.enabled, note: item.note ?? "" });
    }
    return entries;
  };

  const filterPills: Array<{ id: LeftFilter; label: string }> = [
    { id: "all", label: `All (${comparison.leftCounts.all})` },
    { id: "only_left", label: `Only in Left (${comparison.leftCounts.onlyLeft})` },
    { id: "reordered", label: `Order Differs (${comparison.leftCounts.reordered})` },
    { id: "added_to_stage", label: `Added to Stage (${comparison.leftCounts.addedToStage})` },
  ];

  const stageMissingTitle = pinnedSectionTitle
    ? `Stage missing selected mods into "${pinnedSectionTitle}"`
    : "Stage missing selected mods at end of load order (before Codex patches)";

  return (
    <div data-testid="compare-source-pane" className="flex min-h-0 flex-1 flex-col border-b border-slate-800 lg:border-b-0 lg:border-r">
      <div className="space-y-2 border-b border-slate-800 bg-slate-950/40 px-3.5 py-2.5">
        <div className="relative">
          <Search className="pointer-events-none absolute top-2 left-2.5 h-3.5 w-3.5 text-slate-500" />
          <input type="text" disabled={disabled} value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search left playset" placeholder="Search Left source mods..." className="h-7 w-full rounded-md border border-slate-700 bg-slate-950 pr-2.5 pl-8 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none disabled:opacity-50" />
        </div>
        <div className="flex flex-wrap items-center gap-1">
          {filterPills.map((pill) => (
            <button key={pill.id} type="button" disabled={disabled} aria-pressed={filter === pill.id} onClick={() => setFilter(pill.id)} className={`rounded-md px-2 py-0.5 text-[11px] font-medium transition disabled:opacity-50 ${filter === pill.id ? "bg-cyan-600/25 text-cyan-200 ring-1 ring-cyan-500/40" : "bg-slate-900 text-slate-400 hover:text-slate-200"}`}>
              {pill.label}
            </button>
          ))}
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-slate-900/80 px-3.5 py-2 text-xs">
        <div className="flex items-center gap-2.5">
          <label className="inline-flex cursor-pointer items-center gap-1.5 text-slate-300">
            <input
              type="checkbox"
              aria-label="Select visible left mods"
              checked={allVisibleInstalledSelected}
              disabled={disabled || visibleInstalledIds.length === 0}
              onChange={() => toggleIdBatch(visibleInstalledIds, allVisibleInstalledSelected)}
              className="h-3.5 w-3.5 rounded accent-cyan-500"
            />
            <span>Select Visible</span>
          </label>
          <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[11px] text-slate-300">{selectedIds.size} selected</span>
          {selectedIds.size > 0 && (
            <button type="button" disabled={disabled} onClick={() => onSelectedIdsChange(new Set())} className="text-[11px] text-slate-400 hover:text-slate-200 disabled:opacity-40">
              Clear
            </button>
          )}
          {draggingCount > 1 && (
            <span className="rounded border border-cyan-500/40 bg-cyan-500/20 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-cyan-200">
              Dragging {draggingCount} mods
            </span>
          )}
        </div>
        <button
          type="button"
          disabled={actionDisabled || selectedMissingCount === 0}
          title={stageMissingTitle}
          onClick={onStageMissing}
          className="inline-flex items-center gap-1 rounded-md bg-cyan-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-cyan-500 disabled:cursor-not-allowed disabled:opacity-40"
        >
          Stage Missing ({selectedMissingCount}) →
        </button>
      </div>

      <div className="flex-1 divide-y divide-slate-800/70 overflow-y-auto">
        {loading ? (
          <div className="py-10 text-center text-xs text-slate-400">Loading source playset...</div>
        ) : visibleEntries.length === 0 ? (
          <div className="py-10 text-center text-xs text-slate-400">
            {leftItems.length === 0 ? "Source playset has no mods." : "No source mods match the current filter."}
          </div>
        ) : (
          visibleEntries.map(({ item, index }) => {
            if (item.type === "separator") {
              const title = item.title || "Untitled Section";
              const sectionMods = sectionInstalledModsMap.get(index) ?? [];
              const allSecSel = sectionMods.length > 0 && sectionMods.every((id) => selectedIds.has(id));
              return (
                <div key={item.id ?? `left-sep-${index}`} className={`flex items-center justify-between gap-2 border-l-4 px-3 py-1.5 text-xs font-semibold ${getCompareSeparatorClasses(item.color)}`}>
                  <span className="truncate">{title}</span>
                  <button
                    type="button"
                    disabled={disabled || sectionMods.length === 0}
                    aria-label={`Select section ${title}`}
                    onClick={() => toggleIdBatch(sectionMods, allSecSel)}
                    className="rounded border border-slate-600/70 bg-slate-900/70 px-2 py-0.5 text-[10px] font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-40"
                  >
                    Select Section
                  </button>
                </div>
              );
            }

            const regId = (item.registry_id ?? "").trim();
            const ann = comparison.leftByRegId.get(regId);
            if (!regId || !ann) return null;
            const mod = modsById.get(regId);
            const displayName = resolveCompareModName(regId, mod);
            const isSelected = selectedIds.has(regId);
            const conflictTotal = (mod?.win_count ?? 0) + (mod?.loss_count ?? 0);

            return (
              <div
                key={`left-${regId}`}
                data-testid={`left-mod-row-${regId}`}
                draggable={!actionDisabled}
                onDragStart={(e) => {
                  if (actionDisabled) { e.preventDefault(); return; }
                  const modsToDrag = buildDragEntries(regId, item);
                  const payload: CompareDragPayload = { source: "left", mods: modsToDrag };
                  dragPayloadRef.current = payload;
                  setDraggingCount(modsToDrag.length > 1 ? modsToDrag.length : 0);
                  try {
                    e.dataTransfer?.setData(COMPARE_DRAG_MIME, JSON.stringify(payload));
                    if (e.dataTransfer) e.dataTransfer.effectAllowed = "copyMove";
                  } catch { /* synthetic drag fallback */ }
                }}
                onDragEnd={() => { dragPayloadRef.current = null; setDraggingCount(0); }}
                onClick={(e) => { if (!disabled && (e.shiftKey || e.ctrlKey || e.metaKey)) handleToggleSelectMod(regId, e.shiftKey); }}
                className={`flex items-center gap-2 px-3 py-1.5 text-xs transition hover:bg-slate-800/50 ${isSelected ? "bg-cyan-950/25" : ""} ${!item.enabled ? "opacity-65" : ""}`}
              >
                <input
                  type="checkbox"
                  disabled={disabled}
                  checked={isSelected}
                  aria-label={`Select ${displayName}`}
                  onClick={(e) => e.stopPropagation()}
                  onChange={(e) => handleToggleSelectMod(regId, Boolean((e.nativeEvent as MouseEvent).shiftKey))}
                  className="h-3.5 w-3.5 shrink-0 cursor-pointer rounded accent-cyan-500"
                />
                <GripVertical className="h-3.5 w-3.5 shrink-0 cursor-grab text-slate-500" />
                <span className="w-8 shrink-0 text-right font-mono text-[11px] text-slate-400">#{ann.leftPos}</span>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="truncate font-medium text-slate-100">{displayName}</span>
                    {!ann.installed && <span className="rounded border border-amber-500/40 bg-amber-950/50 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">Not Installed</span>}
                    {mod?.supported_version && <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">{mod.supported_version}</span>}
                    {!simpleMode && conflictTotal > 0 && (
                      <span title={`${mod?.win_count ?? 0}W / ${mod?.loss_count ?? 0}L in active playset`} className="rounded border border-amber-500/35 bg-amber-500/10 px-1.5 py-0.5 font-mono text-[10px] text-amber-200">
                        {conflictTotal} {conflictTotal === 1 ? "conflict" : "conflicts"}
                      </span>
                    )}
                    {ann.toggledVsStage && <span className="rounded border border-violet-500/40 bg-violet-500/15 px-1.5 py-0.5 text-[10px] text-violet-200">Toggled</span>}
                  </div>
                  <div className="truncate font-mono text-[10px] text-slate-500">{regId}</div>
                </div>
                <div className="flex shrink-0 items-center gap-1.5">
                  {renderLeftStatusPill(ann)}
                  {ann.status === "only_left" && (
                    <button
                      type="button"
                      disabled={actionDisabled}
                      aria-label={`+ Stage ${displayName}`}
                      onClick={(e) => { e.stopPropagation(); onStageSingleMod(regId); }}
                      className="inline-flex items-center gap-0.5 rounded border border-cyan-500/50 bg-cyan-500/15 px-2 py-0.5 text-[11px] font-semibold text-cyan-200 hover:bg-cyan-500/25 disabled:opacity-40"
                    >
                      <Plus className="h-3 w-3" /> Stage
                    </button>
                  )}
                  {ann.status === "in_both_reordered" && (
                    <button
                      type="button"
                      disabled={actionDisabled}
                      aria-label={`Align ${displayName}`}
                      onClick={(e) => { e.stopPropagation(); onAlignMod(regId); }}
                      className="inline-flex items-center gap-0.5 rounded border border-amber-500/50 bg-amber-500/15 px-2 py-0.5 text-[11px] font-semibold text-amber-200 hover:bg-amber-500/25 disabled:opacity-40"
                    >
                      Align <ArrowRight className="h-3 w-3" />
                    </button>
                  )}
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
