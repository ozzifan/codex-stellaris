import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowDown,
  ArrowDownToLine,
  ArrowUp,
  ArrowUpToLine,
  Check,
  ChevronDown,
  ChevronRight,
  Clock,
  Crosshair,
  ExternalLink,
  FileJson,
  FileSearch,
  FolderInput,
  FolderSymlink,
  GitCompare,
  Globe,
  GripVertical,
  Hash,
  History,
  Info,
  Layers,
  Lightbulb,
  Link2,
  MoreHorizontal,
  Pencil,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Sparkles,
  Tag,
  Trash2,
  Unlock,
  X,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  FrozenModVersionDto,
  ModRecordDto,
  ModRecordsResponse,
  ModSuggestionsBundleDto,
  ModSummary,
  ParadoxStatus,
  PlaysetDetail,
  PlaysetItemDto,
  PlaysetSummary,
  VersionDetail,
  VersionStatus,
} from "../api/types";
import { appendLinkMovesSummary, formatPairOutcomeToast } from "../utils/modRecords";
import { formatBytes } from "../components/BackupsModal";
import { countPinnedMods, expectedStoreKeyForRegistryId, isPatchStoreKey } from "../utils/frozenRefs";
import { FixDependenciesModal } from "../components/FixDependenciesModal";
import type { ImportMode } from "../components/ImportModal";
import { ModContextMenu } from "../components/ModContextMenu";
import { PlaysetCompareModal } from "../components/PlaysetCompareModal";
import { PlaysetHistoryModal } from "../components/PlaysetHistoryModal";
import {
  resolveSteamWorkshopId,
  steamClientLinkHandlers,
  steamClientWorkshopUrl,
} from "../utils/steamUrl";

type QuickFilter = "all" | "enabled" | "disabled" | "conflicts" | "outdated";

const CODEX_PATCH_ID_RE = /^(?:mod\/)?codex_patch_/i;

interface LoadOrderViewProps {
  playset: PlaysetDetail | null;
  mods: ModSummary[];
  busyAction: string | null;
  playsets?: PlaysetSummary[];
  paradoxStatus?: ParadoxStatus | null;
  modRecords?: Record<string, ModRecordDto>;
  modSuggestions?: Record<string, ModSuggestionsBundleDto>;
  onModRecordsChanged?: (res: ModRecordsResponse) => void;
  onRefreshAll?: () => Promise<void> | void;
  onUpdateItems: (
    items: PlaysetItemDto[],
    options?: { draggedRegistryId?: string },
  ) => Promise<void>;
  onOpenImport: (mode: ImportMode) => void;
  onRefreshSteam: () => Promise<void>;
  onSyncWorkshop?: () => Promise<void>;
  onInspectMod: (registryId: string) => void;
  onViewConflicts?: (registryId: string) => void;
  onPlaysetChanged?: (message?: string) => Promise<void> | void;
  onNotify?: (kind: "ok" | "err", text: string) => void;
  simpleMode?: boolean;
  finalized?: boolean;
  frozenVersionsByKey?: ReadonlyMap<string, FrozenModVersionDto[]>;
  frozenModsLoaded?: boolean;
  onChangeFrozenRef?: (registryId: string, frozenRef: string | null) => Promise<void> | void;
  onSetAllLive?: () => Promise<void> | void;
  onCheckAgainstSave?: () => void;
}

const SEPARATOR_COLORS: Record<
  string,
  { label: string; border: string; bg: string; text: string; dot: string }
> = {
  slate: {
    label: "Slate",
    border: "border-slate-600/60",
    bg: "bg-slate-800/70",
    text: "text-slate-200",
    dot: "bg-slate-400",
  },
  cyan: {
    label: "Cyan",
    border: "border-cyan-500/40",
    bg: "bg-cyan-950/40",
    text: "text-cyan-200",
    dot: "bg-cyan-400",
  },
  emerald: {
    label: "Emerald",
    border: "border-emerald-500/40",
    bg: "bg-emerald-950/40",
    text: "text-emerald-200",
    dot: "bg-emerald-400",
  },
  amber: {
    label: "Amber",
    border: "border-amber-500/40",
    bg: "bg-amber-950/40",
    text: "text-amber-200",
    dot: "bg-amber-400",
  },
  rose: {
    label: "Rose",
    border: "border-rose-500/40",
    bg: "bg-rose-950/40",
    text: "text-rose-200",
    dot: "bg-rose-400",
  },
  violet: {
    label: "Violet",
    border: "border-violet-500/40",
    bg: "bg-violet-950/40",
    text: "text-violet-200",
    dot: "bg-violet-400",
  },
};

function separatorKey(item: PlaysetItemDto, index: number): string {
  return item.id ?? `sep-${index}`;
}

function getSeparatorTheme(color: string | null | undefined) {
  return SEPARATOR_COLORS[color ?? "cyan"] ?? SEPARATOR_COLORS.cyan;
}

function renderVersionBadge(
  status: VersionStatus,
  supportedVersion: string,
  versionDetail?: VersionDetail,
) {
  const ver = supportedVersion || "?";
  const effective = versionDetail ?? status;
  switch (effective) {
    case "compatible":
      return (
        <span className="rounded border border-emerald-500/35 bg-emerald-500/15 px-1.5 py-0.5 font-mono text-[11px] text-emerald-300">
          {ver}
        </span>
      );
    case "major_older":
      return (
        <span
          title={`Targets an older major game version (${ver})`}
          className="rounded border border-rose-500/45 bg-rose-500/15 px-1.5 py-0.5 font-mono text-[11px] font-medium text-rose-300"
        >
          Major Outdated ({ver})
        </span>
      );
    case "minor_older":
      return (
        <span
          title={`Targets an older minor game version (${ver})`}
          className="rounded border border-slate-700 bg-slate-800/80 px-1.5 py-0.5 font-mono text-[11px] text-slate-400"
        >
          {ver}
        </span>
      );
    case "older":
      return (
        <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 font-mono text-[11px] text-amber-300">
          Outdated ({ver})
        </span>
      );
    case "newer":
      return (
        <span className="rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 font-mono text-[11px] text-sky-300">
          Newer Version ({ver})
        </span>
      );
    case "invalid":
      return (
        <span className="rounded border border-rose-500/40 bg-rose-500/15 px-1.5 py-0.5 font-mono text-[11px] text-rose-300">
          Invalid Version ({ver})
        </span>
      );
    default:
      return (
        <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[11px] text-slate-400">
          {ver}
        </span>
      );
  }
}

function formatSteamUpdateInfo(raw: number | string | null | undefined): {
  shortDate: string;
  fullTimestamp: string;
} | null {
  if (raw === null || raw === undefined || raw === "") return null;
  const ts = Number(raw);
  if (!Number.isFinite(ts) || ts <= 0) return null;
  const d = new Date(ts * 1000);
  if (Number.isNaN(d.getTime())) return null;
  return {
    shortDate: d.toLocaleDateString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
    }),
    fullTimestamp: d.toLocaleString(),
  };
}

function getModTags(mod: ModSummary | undefined): string[] {
  if (!mod) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  const push = (raw: unknown) => {
    let val = "";
    if (typeof raw === "string") {
      val = raw.trim();
    } else if (raw && typeof raw === "object" && "tag" in raw) {
      val = String((raw as { tag?: unknown }).tag ?? "").trim();
    }
    if (!val) return;
    const key = val.toLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      out.push(val);
    }
  };
  for (const t of mod.tags) push(t);
  for (const t of mod.steam?.tags ?? []) push(t);
  return out;
}

export function LoadOrderView({
  playset,
  mods,
  busyAction,
  playsets = [],
  paradoxStatus = null,
  modRecords = {},
  modSuggestions,
  onModRecordsChanged,
  onRefreshAll,
  onUpdateItems,
  onOpenImport,
  onRefreshSteam,
  onSyncWorkshop,
  onInspectMod,
  onViewConflicts,
  onPlaysetChanged,
  onNotify,
  simpleMode = false,
  finalized = false,
  frozenVersionsByKey,
  frozenModsLoaded = false,
  onChangeFrozenRef,
  onSetAllLive,
  onCheckAgainstSave,
}: LoadOrderViewProps) {
  const pinnedCount = countPinnedMods(playset?.items);
  const lockedTitle = finalized ? "Un-finalize playset to edit" : undefined;
  const [search, setSearch] = useState("");
  const [quickFilter, setQuickFilter] = useState<QuickFilter>("all");
  const [selectedTag, setSelectedTag] = useState("");
  const [dragIndex, setDragIndex] = useState<number | null>(null);
  const [dragOverIndex, setDragOverIndex] = useState<number | null>(null);

  const [targetSepKey, setTargetSepKey] = useState<string | null>(null);
  const [pickingSepForKey, setPickingSepForKey] = useState<string | null>(null);

  const [addingSeparator, setAddingSeparator] = useState(false);
  const [newSepTitle, setNewSepTitle] = useState("");
  const [newSepColor, setNewSepColor] = useState("cyan");

  const [addingMod, setAddingMod] = useState(false);
  const [addModSearch, setAddModSearch] = useState("");
  const [selectedAddModId, setSelectedAddModId] = useState("");

  const [editingSepKey, setEditingSepKey] = useState<string | null>(null);
  const [editingSepTitle, setEditingSepTitle] = useState("");

  const [movingPosKey, setMovingPosKey] = useState<string | null>(null);
  const [movingPosValue, setMovingPosValue] = useState("");

  useEffect(() => {
    if (finalized) {
      setPickingSepForKey(null);
      setMovingPosKey(null);
    }
  }, [finalized]);

  const [contextMenu, setContextMenu] = useState<{
    index: number;
    registryId: string;
    anchor: { x: number; y: number };
    returnFocusTo: HTMLElement | null;
  } | null>(null);

  const [historyOpen, setHistoryOpen] = useState(false);
  const [compareOpen, setCompareOpen] = useState(false);
  const [fixDepsOpen, setFixDepsOpen] = useState(false);
  const [compareLeftSlug, setCompareLeftSlug] = useState<string | undefined>(undefined);
  const [compareRightSlug, setCompareRightSlug] = useState<string | undefined>(undefined);
  const [compareLeftSnapshot, setCompareLeftSnapshot] = useState<string | undefined>(undefined);
  const [undoing, setUndoing] = useState(false);
  const [toolError, setToolError] = useState<string | null>(null);
  const [toolNotice, setToolNotice] = useState<string | null>(null);
  const [pickLinkMode, setPickLinkMode] = useState<{
    sourceRegistryId: string;
    direction: "after" | "before";
  } | null>(null);
  const [linking, setLinking] = useState(false);

  const modsById = useMemo(() => {
    const map = new Map<string, ModSummary>();
    for (const m of mods) {
      map.set(m.registry_id, m);
    }
    return map;
  }, [mods]);

  const items = useMemo(() => playset?.items ?? [], [playset?.items]);

  useEffect(() => {
    if (simpleMode && quickFilter === "conflicts") {
      setQuickFilter("all");
    }
  }, [simpleMode, quickFilter]);

  useEffect(() => {
    setTargetSepKey(null);
    setPickingSepForKey(null);
    setMovingPosKey(null);
    setAddingMod(false);
    setAddModSearch("");
    setSelectedAddModId("");
    setContextMenu(null);
    setPickLinkMode(null);
  }, [playset?.slug]);

  const presentRegistryIds = useMemo(() => {
    const set = new Set<string>();
    for (const item of items) {
      if (item.type === "mod" && item.registry_id) {
        set.add(item.registry_id);
      }
    }
    return set;
  }, [items]);

  const availableMods = useMemo(
    () =>
      mods
        .filter((m) => !presentRegistryIds.has(m.registry_id))
        .sort((a, b) => a.name.localeCompare(b.name)),
    [mods, presentRegistryIds],
  );

  const filteredAvailableMods = useMemo(() => {
    const q = addModSearch.trim().toLowerCase();
    if (!q) return availableMods;
    return availableMods.filter(
      (m) =>
        m.name.toLowerCase().includes(q) ||
        m.registry_id.toLowerCase().includes(q) ||
        (m.remote_file_id ?? "").toLowerCase().includes(q),
    );
  }, [availableMods, addModSearch]);

  const resolvedAddModId = useMemo(() => {
    if (
      selectedAddModId &&
      filteredAvailableMods.some((m) => m.registry_id === selectedAddModId)
    ) {
      return selectedAddModId;
    }
    return filteredAvailableMods[0]?.registry_id ?? "";
  }, [filteredAvailableMods, selectedAddModId]);

  const separators = useMemo(
    () =>
      items
        .map((item, index) => ({
          item,
          index,
          key: separatorKey(item, index),
        }))
        .filter((entry) => entry.item.type === "separator"),
    [items],
  );

  const targetSep = useMemo(
    () => separators.find((s) => s.key === targetSepKey) ?? null,
    [separators, targetSepKey],
  );

  const allTags = useMemo(() => {
    const seen = new Set<string>();
    const tags: string[] = [];
    for (const item of items) {
      if (item.type !== "mod" || !item.registry_id) continue;
      for (const t of getModTags(modsById.get(item.registry_id))) {
        const lower = t.toLowerCase();
        if (!seen.has(lower)) {
          seen.add(lower);
          tags.push(t);
        }
      }
    }
    return tags.sort((a, b) => a.localeCompare(b));
  }, [items, modsById]);

  // Compute 1..N priority index for enabled mod items
  const priorityByIndex = useMemo(() => {
    const priorities = new Map<number, number>();
    let rank = 1;
    items.forEach((item, idx) => {
      if (item.type === "mod" && item.enabled) {
        priorities.set(idx, rank++);
      }
    });
    return priorities;
  }, [items]);

  // Determine visible rows considering collapsed separators, search, tag, and quick filters
  const visibleRows = useMemo(() => {
    const query = search.trim().toLowerCase();
    const tagLower = selectedTag.trim().toLowerCase();
    const isFiltering = query.length > 0 || quickFilter !== "all" || tagLower.length > 0;
    const rows: Array<{ item: PlaysetItemDto; index: number }> = [];
    let insideCollapsed = false;

    items.forEach((item, index) => {
      if (item.type === "separator") {
        insideCollapsed = Boolean(item.collapsed);
        if (!isFiltering || (query && (item.title ?? "").toLowerCase().includes(query))) {
          rows.push({ item, index });
        }
        return;
      }

      if (!isFiltering && insideCollapsed) {
        return;
      }

      const mod = item.registry_id ? modsById.get(item.registry_id) : undefined;
      const modTags = getModTags(mod);
      if (quickFilter === "enabled" && !item.enabled) return;
      if (quickFilter === "disabled" && item.enabled) return;
      if (
        quickFilter === "conflicts" &&
        (!mod || (mod.win_count === 0 && mod.loss_count === 0))
      ) {
        return;
      }
      if (
        quickFilter === "outdated" &&
        (!mod ||
          !(
            mod.version_detail === "major_older" ||
            (mod.version_detail == null && mod.version_status === "older") ||
            Boolean(mod.is_outdated)
          ))
      ) {
        return;
      }
      if (tagLower && !modTags.some((t) => t.toLowerCase() === tagLower)) {
        return;
      }

      if (query) {
        const nameMatch = (mod?.name ?? "").toLowerCase().includes(query);
        const regMatch = (item.registry_id ?? "").toLowerCase().includes(query);
        const steamMatch = (mod?.remote_file_id ?? "").toLowerCase().includes(query);
        const tagMatch = modTags.some((t) => t.toLowerCase().includes(query));
        if (!nameMatch && !regMatch && !steamMatch && !tagMatch) return;
      }

      rows.push({ item, index });
    });

    return rows;
  }, [items, modsById, search, quickFilter, selectedTag]);

  const moveItem = (fromIdx: number, toIdx: number) => {
    if (
      finalized ||
      fromIdx < 0 ||
      toIdx < 0 ||
      fromIdx >= items.length ||
      toIdx >= items.length ||
      fromIdx === toIdx
    ) {
      return;
    }
    const next = [...items];
    const [moved] = next.splice(fromIdx, 1);
    next.splice(toIdx, 0, moved);
    const draggedRegistryId = moved.type === "mod" ? (moved.registry_id ?? undefined) : undefined;
    void onUpdateItems(next, draggedRegistryId ? { draggedRegistryId } : undefined);
  };

  const moveToTargetPosition = (fromIdx: number, rawPos: string) => {
    setMovingPosKey(null);
    if (finalized) return;
    const targetPos = Number.parseInt(rawPos.trim(), 10);
    if (Number.isNaN(targetPos) || targetPos < 1 || items.length === 0) {
      return;
    }

    let targetIdx: number | null = null;
    for (const [idx, rank] of priorityByIndex.entries()) {
      if (rank === targetPos) {
        targetIdx = idx;
        break;
      }
    }
    if (targetIdx === null) {
      targetIdx = Math.min(targetPos - 1, items.length - 1);
    }

    moveItem(fromIdx, targetIdx);
  };

  const moveToSeparatorBottom = (fromIdx: number, sepKey: string) => {
    setPickingSepForKey(null);
    if (finalized) return;
    const sepEntry = separators.find((s) => s.key === sepKey);
    if (!sepEntry) return;

    let nextSepIdx = items.length;
    for (let i = sepEntry.index + 1; i < items.length; i += 1) {
      if (items[i].type === "separator") {
        nextSepIdx = i;
        break;
      }
    }
    const destIdx = fromIdx < nextSepIdx ? nextSepIdx - 1 : nextSepIdx;
    moveItem(fromIdx, destIdx);
  };

  const toggleModEnabled = (idx: number) => {
    const next = items.map((item, i) =>
      i === idx ? { ...item, enabled: !item.enabled } : item,
    );
    void onUpdateItems(next);
  };

  const toggleSeparatorCollapsed = (idx: number) => {
    const next = items.map((item, i) =>
      i === idx ? { ...item, collapsed: !item.collapsed } : item,
    );
    void onUpdateItems(next);
  };

  const changeSeparatorColor = (idx: number, color: string) => {
    const next = items.map((item, i) => (i === idx ? { ...item, color } : item));
    void onUpdateItems(next);
  };

  const deleteSeparator = (idx: number) => {
    const next = items.filter((_, i) => i !== idx);
    void onUpdateItems(next);
  };

  const removeItem = (idx: number) => {
    if (idx < 0 || idx >= items.length) return;
    const next = items.filter((_, i) => i !== idx);
    void onUpdateItems(next);
  };

  const saveSeparatorRename = (idx: number) => {
    const trimmed = editingSepTitle.trim();
    if (!trimmed) {
      setEditingSepKey(null);
      return;
    }
    const next = items.map((item, i) =>
      i === idx ? { ...item, title: trimmed } : item,
    );
    setEditingSepKey(null);
    void onUpdateItems(next);
  };

  const handleAddSeparator = (e: React.FormEvent) => {
    e.preventDefault();
    const title = newSepTitle.trim();
    if (!title) return;
    const sep: PlaysetItemDto = {
      type: "separator",
      registry_id: null,
      enabled: true,
      note: "",
      id: `sep-${Date.now()}`,
      title,
      collapsed: false,
      color: newSepColor,
    };
    setAddingSeparator(false);
    setNewSepTitle("");
    void onUpdateItems([sep, ...items]);
  };

  const handleAddMod = (e: React.FormEvent) => {
    e.preventDefault();
    if (!playset || !resolvedAddModId) return;

    let trailingPatchStart = items.length;
    for (let i = items.length - 1; i >= 0; i -= 1) {
      const cur = items[i];
      if (cur.type === "mod" && cur.registry_id && CODEX_PATCH_ID_RE.test(cur.registry_id)) {
        trailingPatchStart = i;
      } else {
        break;
      }
    }

    let insertIdx = trailingPatchStart;
    if (targetSep) {
      let nextSepIdx = items.length;
      for (let i = targetSep.index + 1; i < items.length; i += 1) {
        if (items[i].type === "separator") {
          nextSepIdx = i;
          break;
        }
      }
      insertIdx = Math.min(nextSepIdx, Math.max(targetSep.index + 1, trailingPatchStart));
    }

    const newItem: PlaysetItemDto = {
      type: "mod",
      registry_id: resolvedAddModId,
      enabled: true,
      note: "",
      id: null,
      title: null,
      collapsed: false,
      color: null,
    };
    const next = [...items];
    next.splice(insertIdx, 0, newItem);
    setAddingMod(false);
    setAddModSearch("");
    setSelectedAddModId("");
    void onUpdateItems(next);
  };

  const activeContextMenu = useMemo(() => {
    if (!contextMenu) return null;
    const rowItem = items[contextMenu.index];
    if (!rowItem || rowItem.type !== "mod" || rowItem.registry_id !== contextMenu.registryId) {
      return null;
    }
    return {
      ...contextMenu,
      item: rowItem,
      mod: rowItem.registry_id ? modsById.get(rowItem.registry_id) : undefined,
    };
  }, [contextMenu, items, modsById]);

  useEffect(() => {
    if (!pickLinkMode) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !linking && !activeContextMenu) {
        setPickLinkMode(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [pickLinkMode, linking, activeContextMenu]);

  const handlePickRowTarget = async (clickedRegId: string) => {
    if (!pickLinkMode || linking || !clickedRegId) return;
    if (clickedRegId === pickLinkMode.sourceRegistryId) return;
    const modA =
      pickLinkMode.direction === "after" ? pickLinkMode.sourceRegistryId : clickedRegId;
    const modB =
      pickLinkMode.direction === "after" ? clickedRegId : pickLinkMode.sourceRegistryId;
    const modAName = modsById.get(modA)?.name ?? modA;
    const modBName = modsById.get(modB)?.name ?? modB;
    setLinking(true);
    try {
      const res = await api.createModLink(modA, modB);
      onModRecordsChanged?.(res);
      if (res.playset_updated) {
        await onRefreshAll?.();
      }
      const baseMsg = formatPairOutcomeToast(modAName, modBName, res.pair_outcome, {
        simpleMode,
      });
      const msg = res.warning ? `${baseMsg} (${res.warning})` : baseMsg;
      if (onNotify) onNotify("ok", msg);
      else setToolNotice(msg);
      setPickLinkMode(null);
    } catch (err) {
      const detail = err instanceof ApiError ? err.detail : "Failed to create load-after link.";
      if (onNotify) onNotify("err", detail);
      else setToolError(detail);
      setPickLinkMode(null);
    } finally {
      setLinking(false);
    }
  };

  const openContextMenuAt = (
    index: number,
    registryId: string,
    anchor: { x: number; y: number },
    returnFocusTo: HTMLElement | null,
  ) => {
    setContextMenu({ index, registryId, anchor, returnFocusTo });
  };

  const handleUndoLast = async () => {
    if (!playset || undoing) return;
    setUndoing(true);
    setToolError(null);
    try {
      const res = await api.listPlaysetSnapshots(playset.slug);
      if (res.snapshots.length === 0) {
        setToolError("No snapshots available to undo.");
        return;
      }
      const latest = res.snapshots[0];
      await api.restorePlaysetSnapshot(playset.slug, latest.snapshot_id);
      await onPlaysetChanged?.(`Reverted ${playset.name} to snapshot "${latest.label || latest.snapshot_id}".`);
    } catch (err) {
      setToolError(err instanceof ApiError ? err.detail : "Failed to undo last change.");
    } finally {
      setUndoing(false);
    }
  };

  const filterButtons: Array<{ id: QuickFilter; label: string }> = [
    { id: "all", label: "All" },
    { id: "enabled", label: "Enabled" },
    { id: "disabled", label: "Disabled" },
    ...(simpleMode ? [] : [{ id: "conflicts" as const, label: "Has Conflicts" }]),
    { id: "outdated", label: "Outdated" },
  ];

  return (
    <div className="space-y-3">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/80 p-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <div className="relative">
            <Search className="pointer-events-none absolute top-2.5 left-2.5 h-3.5 w-3.5 text-slate-400" />
            <input
              aria-label="Search mods"
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search mods, IDs, Workshop ID..."
              className="h-8 w-64 rounded-md border border-slate-700 bg-slate-950 pr-7 pl-8 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
            />
            {search && (
              <button
                aria-label="Clear search"
                type="button"
                onClick={() => setSearch("")}
                className="absolute top-2 right-2 text-slate-400 hover:text-slate-200"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1 rounded-lg border border-slate-800 bg-slate-950 p-1">
            {filterButtons.map((fb) => (
              <button
                key={fb.id}
                type="button"
                onClick={() => setQuickFilter(fb.id)}
                className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${
                  quickFilter === fb.id
                    ? "bg-cyan-600/25 text-cyan-300 ring-1 ring-cyan-500/40"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {fb.label}
              </button>
            ))}
          </div>

          <div className="relative flex items-center">
            <Tag className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-slate-400" />
            <select
              value={selectedTag}
              onChange={(e) => setSelectedTag(e.target.value)}
              aria-label="Filter by Workshop category"
              className="h-8 rounded-md border border-slate-700 bg-slate-950 pr-6 pl-8 text-xs text-slate-200 focus:border-cyan-500 focus:outline-none"
            >
              <option value="">All Categories ({allTags.length})</option>
              {allTags.map((tag) => (
                <option key={tag} value={tag}>
                  {tag}
                </option>
              ))}
            </select>
          </div>

          {targetSep && (
            <span className="inline-flex h-8 items-center gap-1.5 rounded-md border border-cyan-500/40 bg-cyan-500/15 px-2.5 text-xs font-medium text-cyan-200">
              <Crosshair className="h-3.5 w-3.5 text-cyan-300" />
              Target: {targetSep.item.title || "Untitled Section"}
              <button
                type="button"
                title="Clear target separator"
                onClick={() => setTargetSepKey(null)}
                className="ml-0.5 rounded p-0.5 text-cyan-300 hover:bg-cyan-500/20"
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          )}
        </div>

        {/* Action buttons */}
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            disabled={!playset || busyAction !== null || undoing}
            onClick={() => void handleUndoLast()}
            title="Restore the most recent snapshot (reversible toggle)"
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-2.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
          >
            <RotateCcw className={`h-3.5 w-3.5 text-amber-400 ${undoing ? "animate-spin" : ""}`} />
            {undoing ? "Undoing..." : "Undo / Toggle Last"}
          </button>

          <button
            type="button"
            disabled={!playset || busyAction !== null}
            onClick={() => {
              setToolError(null);
              setHistoryOpen(true);
            }}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-2.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
          >
            <History className="h-3.5 w-3.5 text-cyan-400" />
            History
          </button>

          <button
            type="button"
            disabled={!playset || busyAction !== null}
            onClick={() => {
              setToolError(null);
              setCompareLeftSlug(undefined);
              setCompareRightSlug(undefined);
              setCompareLeftSnapshot(undefined);
              setCompareOpen(true);
            }}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-2.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
          >
            <GitCompare className="h-3.5 w-3.5 text-cyan-400" />
            Compare
          </button>

          <button
            type="button"
            disabled={!playset || busyAction !== null}
            onClick={() => onCheckAgainstSave?.()}
            title="Check which enabled mod objects appear in a save file"
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-2.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
          >
            <FileSearch className="h-3.5 w-3.5 text-cyan-400" />
            Check against save
          </button>

          <button
            type="button"
            disabled={!playset || busyAction !== null}
            onClick={() => {
              setToolError(null);
              setFixDepsOpen(true);
            }}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-cyan-500/40 bg-cyan-500/15 px-2.5 text-xs font-semibold text-cyan-200 hover:bg-cyan-500/25 disabled:opacity-50"
          >
            <Sparkles className="h-3.5 w-3.5 text-cyan-300" />
            Fix Late Deps
          </button>

          <button
            type="button"
            disabled={!playset || busyAction !== null}
            onClick={() => {
              setAddingSeparator((prev) => !prev);
              setAddingMod(false);
            }}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-2.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
          >
            <Plus className="h-3.5 w-3.5 text-cyan-400" />
            Add Separator
          </button>

          <button
            type="button"
            disabled={finalized || !playset || busyAction !== null || availableMods.length === 0}
            onClick={() => {
              if (finalized) return;
              setAddingMod((prev) => !prev);
              setAddingSeparator(false);
            }}
            title={
              finalized
                ? lockedTitle
                : availableMods.length === 0
                  ? "All installed mods are already in this playset"
                  : `Add an installed mod not yet in this playset (${availableMods.length} available)`
            }
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-2.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
          >
            <Plus className="h-3.5 w-3.5 text-emerald-400" />
            Add Mod
            <span className="rounded-full bg-slate-900 px-1.5 py-0.2 font-mono text-[10px] text-cyan-300">
              {availableMods.length}
            </span>
          </button>

          {onSetAllLive && pinnedCount > 0 && (
            <button
              type="button"
              disabled={finalized || busyAction !== null}
              onClick={() => {
                if (
                  window.confirm(
                    `Switch ${pinnedCount} frozen mod(s) and patch(es) to their currently installed versions? Undo brings the frozen versions back.`,
                  )
                ) {
                  void onSetAllLive();
                }
              }}
              title={lockedTitle ?? "Switch every frozen mod and patch in this playset to its installed version"}
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-2.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
            >
              <Unlock className="h-3.5 w-3.5 text-amber-400" />
              Set All to Live
              <span className="rounded-full bg-slate-900 px-1.5 py-0.2 font-mono text-[10px] text-cyan-300">
                {pinnedCount}
              </span>
            </button>
          )}

          <button
            type="button"
            onClick={() => onOpenImport("paradox")}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-2.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
          >
            <FolderInput className="h-3.5 w-3.5" />
            Import from Paradox
          </button>

          <button
            type="button"
            onClick={() => onOpenImport("collection")}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-2.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
          >
            <Globe className="h-3.5 w-3.5" />
            Import Steam Collection
          </button>

          <button
            type="button"
            onClick={() => onOpenImport("json")}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-2.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
          >
            <FileJson className="h-3.5 w-3.5" />
            Import JSON
          </button>

          <button
            type="button"
            disabled={
              !onSyncWorkshop ||
              busyAction !== null ||
              Boolean(paradoxStatus?.blocked_apply)
            }
            onClick={() => void onSyncWorkshop?.()}
            title={
              paradoxStatus?.blocked_apply
                ? "Cannot sync Workshop descriptors while Stellaris or Paradox Launcher is running"
                : "Sync Steam Workshop ugc_*.mod descriptors on disk, re-index changes, and refresh Steam metadata"
            }
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-2.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${busyAction === "sync-workshop" ? "animate-spin text-cyan-400" : "text-emerald-400"}`}
            />
            Sync Workshop
          </button>

          <button
            type="button"
            disabled={busyAction !== null}
            onClick={() => void onRefreshSteam()}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-2.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${busyAction === "steam" ? "animate-spin text-cyan-400" : ""}`}
            />
            Refresh Steam
          </button>
        </div>
      </div>

      {/* Inline Add Separator / Add Mod Bar */}
      {toolError && (
        <div className="flex items-center justify-between gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
          <span>{toolError}</span>
          <button
            aria-label="Dismiss error"
            type="button"
            onClick={() => setToolError(null)}
            className="rounded p-0.5 text-rose-300 hover:bg-rose-500/20"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {toolNotice && (
        <div
          role="status"
          className="flex items-center justify-between gap-2 rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-200"
        >
          <span>{toolNotice}</span>
          <button
            aria-label="Dismiss notice"
            type="button"
            onClick={() => setToolNotice(null)}
            className="rounded p-0.5 text-emerald-300 hover:bg-emerald-500/20"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {pickLinkMode && (
        <div
          role="status"
          className="sticky top-2 z-20 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-cyan-500/50 bg-slate-900/95 px-3.5 py-2 text-xs text-cyan-100 shadow-lg backdrop-blur-xs"
        >
          <div className="flex items-center gap-2">
            <Link2 className="h-3.5 w-3.5 shrink-0 text-cyan-400" />
            <span>
              {linking
                ? "Saving link..."
                : pickLinkMode.direction === "after"
                  ? `Click the mod that ${modsById.get(pickLinkMode.sourceRegistryId)?.name ?? pickLinkMode.sourceRegistryId} should always load after. Press Esc to cancel.`
                  : `Click the mod that ${modsById.get(pickLinkMode.sourceRegistryId)?.name ?? pickLinkMode.sourceRegistryId} should always load before. Press Esc to cancel.`}
            </span>
          </div>
          <button
            type="button"
            disabled={linking}
            onClick={() => setPickLinkMode(null)}
            className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
          >
            Cancel
          </button>
        </div>
      )}

      {addingMod && availableMods.length > 0 && (
        <form
          onSubmit={handleAddMod}
          className="flex flex-wrap items-center gap-2 rounded-xl border border-emerald-500/40 bg-slate-900 p-3"
        >
          <span className="text-xs font-medium text-emerald-300">Add Mod:</span>
          <input
            type="text"
            value={addModSearch}
            onChange={(e) => setAddModSearch(e.target.value)}
            placeholder="Filter available mods by name, ID, or Workshop ID..."
            aria-label="Filter available mods"
            className="h-8 w-56 rounded-md border border-slate-700 bg-slate-950 px-2.5 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
          />
          <select
            aria-label="Select mod to add"
            value={resolvedAddModId}
            onChange={(e) => setSelectedAddModId(e.target.value)}
            className="h-8 min-w-[240px] flex-1 rounded-md border border-slate-700 bg-slate-950 px-2.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
          >
            {filteredAvailableMods.length === 0 ? (
              <option value="">No matching available mods</option>
            ) : (
              filteredAvailableMods.map((m) => (
                <option key={m.registry_id} value={m.registry_id}>
                  {m.name} ({m.registry_id})
                </option>
              ))
            )}
          </select>
          <button
            type="submit"
            disabled={!resolvedAddModId || busyAction !== null}
            className="h-8 rounded-md bg-emerald-600 px-3 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            Add to Playset
          </button>
          <button
            type="button"
            onClick={() => {
              setAddingMod(false);
              setAddModSearch("");
              setSelectedAddModId("");
            }}
            className="h-8 rounded-md border border-slate-700 bg-slate-800 px-2.5 text-xs text-slate-300 hover:bg-slate-700"
          >
            Cancel
          </button>
        </form>
      )}

      {addingSeparator && (
        <form
          onSubmit={handleAddSeparator}
          className="flex flex-wrap items-center gap-2 rounded-xl border border-cyan-500/40 bg-slate-900 p-3"
        >
          <span className="text-xs font-medium text-cyan-300">New Separator:</span>
          <input
            aria-label="New separator name"
            type="text"
            autoFocus
            value={newSepTitle}
            onChange={(e) => setNewSepTitle(e.target.value)}
            placeholder="e.g. Core Overhauls, UI & Graphics, Patches..."
            className="h-8 flex-1 min-w-[200px] rounded-md border border-slate-700 bg-slate-950 px-2.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
          />
          <div className="flex items-center gap-1.5">
            {Object.entries(SEPARATOR_COLORS).map(([key, theme]) => (
              <button
                key={key}
                type="button"
                title={theme.label}
                onClick={() => setNewSepColor(key)}
                className={`h-5 w-5 rounded-full ${theme.dot} ${
                  newSepColor === key ? "ring-2 ring-white ring-offset-2 ring-offset-slate-900" : "opacity-60 hover:opacity-100"
                }`}
              />
            ))}
          </div>
          <button
            type="submit"
            disabled={!newSepTitle.trim()}
            className="h-8 rounded-md bg-cyan-600 px-3 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
          >
            Add
          </button>
          <button
            type="button"
            onClick={() => setAddingSeparator(false)}
            className="h-8 rounded-md border border-slate-700 bg-slate-800 px-2.5 text-xs text-slate-300 hover:bg-slate-700"
          >
            Cancel
          </button>
        </form>
      )}

      {/* Load Order List */}
      {!playset ? (
        <div className="rounded-xl border border-dashed border-slate-700 bg-slate-900/50 p-10 text-center text-sm text-slate-400">
          No active playset selected. Create a new playset or import one from Paradox Launcher, Steam Collection, or JSON.
        </div>
      ) : visibleRows.length === 0 ? (
        <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-10 text-center text-sm text-slate-400">
          {items.length === 0
            ? "This playset has no mods yet. Import a playset or add mods."
            : "No mods match the current search or filter."}
        </div>
      ) : (
        <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900/70">
          <div className="grid grid-cols-[28px_46px_32px_1fr_auto] items-center gap-2 border-b border-slate-800 bg-slate-950/70 px-3 py-2 text-[11px] font-semibold tracking-wider text-slate-400 uppercase">
            <span />
            <span className="text-center">#</span>
            <span className="text-center">On</span>
            <span>Mod / Section</span>
            <span className="text-right">Status &amp; Order</span>
          </div>

          <div className="divide-y divide-slate-800/70">
            {visibleRows.map(({ item, index }) => {
              const isDropTarget = dragOverIndex === index && dragIndex !== index;

              if (item.type === "separator") {
                const theme = getSeparatorTheme(item.color);
                const sepKey = separatorKey(item, index);
                const isEditing = editingSepKey === sepKey;
                const isTargetSep = targetSep?.key === sepKey;

                return (
                  <div
                    key={sepKey}
                    draggable={!isEditing}
                    onDragStart={() => setDragIndex(index)}
                    onDragOver={(e) => {
                      e.preventDefault();
                      setDragOverIndex(index);
                    }}
                    onDragLeave={() => setDragOverIndex(null)}
                    onDrop={(e) => {
                      e.preventDefault();
                      if (dragIndex !== null) {
                        moveItem(dragIndex, index);
                      }
                      setDragIndex(null);
                      setDragOverIndex(null);
                    }}
                    onDragEnd={() => {
                      setDragIndex(null);
                      setDragOverIndex(null);
                    }}
                    className={`flex flex-wrap items-center justify-between gap-2 border-l-4 px-3 py-2 ${theme.border} ${theme.bg} ${
                      isDropTarget ? "ring-2 ring-inset ring-cyan-400" : ""
                    }`}
                  >
                    <div className="flex items-center gap-2">
                      <GripVertical className="h-4 w-4 cursor-grab text-slate-400" />
                      <button
                        type="button"
                        onClick={() => toggleSeparatorCollapsed(index)}
                        className="rounded p-0.5 text-slate-300 hover:bg-slate-800/70"
                        title={item.collapsed ? "Expand section" : "Collapse section"}
                      >
                        {item.collapsed ? (
                          <ChevronRight className="h-4 w-4" />
                        ) : (
                          <ChevronDown className="h-4 w-4" />
                        )}
                      </button>

                      {isEditing ? (
                        <div className="flex items-center gap-1.5">
                          <input
                            aria-label="Separator name"
                            type="text"
                            autoFocus
                            value={editingSepTitle}
                            onChange={(e) => setEditingSepTitle(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === "Enter") saveSeparatorRename(index);
                              if (e.key === "Escape") setEditingSepKey(null);
                            }}
                            className="h-7 rounded border border-slate-600 bg-slate-950 px-2 text-xs text-slate-100 focus:border-cyan-400 focus:outline-none"
                          />
                          <button
                            aria-label="Save separator name"
                            type="button"
                            onClick={() => saveSeparatorRename(index)}
                            className="rounded bg-cyan-600 p-1 text-white hover:bg-cyan-500"
                          >
                            <Check className="h-3.5 w-3.5" />
                          </button>
                          <button
                            aria-label="Cancel rename"
                            type="button"
                            onClick={() => setEditingSepKey(null)}
                            className="rounded bg-slate-800 p-1 text-slate-300 hover:bg-slate-700"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      ) : (
                        <div className="flex items-center gap-2">
                          <span className={`text-xs font-semibold tracking-wide ${theme.text}`}>
                            {item.title || "Untitled Section"}
                          </span>
                          {isTargetSep && (
                            <span className="rounded border border-cyan-400/50 bg-cyan-500/20 px-1.5 py-0.5 text-[10px] font-semibold tracking-wider text-cyan-200 uppercase">
                              Target
                            </span>
                          )}
                        </div>
                      )}
                    </div>

                    <div className="flex items-center gap-2">
                      {/* Color dots */}
                      <div className="hidden items-center gap-1 sm:flex">
                        {Object.entries(SEPARATOR_COLORS).map(([key, c]) => (
                          <button
                            key={key}
                            type="button"
                            title={`Color: ${c.label}`}
                            onClick={() => changeSeparatorColor(index, key)}
                            className={`h-3 w-3 rounded-full ${c.dot} ${
                              (item.color ?? "cyan") === key
                                ? "ring-1 ring-white ring-offset-1 ring-offset-slate-900"
                                : "opacity-45 hover:opacity-90"
                            }`}
                          />
                        ))}
                      </div>

                      <button
                        type="button"
                        title={
                          isTargetSep
                            ? "Clear Target Separator"
                            : "Flag as Target Separator for one-click Send to Category"
                        }
                        onClick={() => setTargetSepKey(isTargetSep ? null : sepKey)}
                        className={`rounded p-1 transition ${
                          isTargetSep
                            ? "bg-cyan-500/25 text-cyan-200 ring-1 ring-cyan-400/50"
                            : "text-slate-400 hover:bg-slate-800 hover:text-cyan-300"
                        }`}
                      >
                        <Crosshair className="h-3.5 w-3.5" />
                      </button>

                      <button
                        type="button"
                        title="Rename separator"
                        onClick={() => {
                          setEditingSepKey(sepKey);
                          setEditingSepTitle(item.title ?? "");
                        }}
                        className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
                      >
                        <Pencil className="h-3.5 w-3.5" />
                      </button>

                      <div className="flex items-center gap-0.5">
                        <button
                          type="button"
                          title="Move Up"
                          disabled={index === 0}
                          onClick={() => moveItem(index, index - 1)}
                          className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-30"
                        >
                          <ArrowUp className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          title="Move Down"
                          disabled={index === items.length - 1}
                          onClick={() => moveItem(index, index + 1)}
                          className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-30"
                        >
                          <ArrowDown className="h-3.5 w-3.5" />
                        </button>
                      </div>

                      <button
                        type="button"
                        title="Delete separator"
                        onClick={() => deleteSeparator(index)}
                        className="rounded p-1 text-rose-400/80 hover:bg-rose-950/60 hover:text-rose-300"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                );
              }

              const regId = item.registry_id ?? "";
              const mod = regId ? modsById.get(regId) : undefined;
              const workshopId = resolveSteamWorkshopId(regId, mod);
              const priority = priorityByIndex.get(index);
              const modTags = getModTags(mod);
              const record = regId ? modRecords[regId] : undefined;
              const loadAfterLinks = record?.load_after ?? [];
              const hasLinkWarning = Boolean(
                record && (record.check_again_count > 0 || record.in_cycle),
              );
              const suggestionCount = regId ? (modSuggestions?.[regId]?.suggestion_count ?? 0) : 0;
              const isPickSource = pickLinkMode?.sourceRegistryId === regId;
              const activateRow = () => {
                if (!regId) return;
                if (pickLinkMode) {
                  if (!isPickSource) void handlePickRowTarget(regId);
                  return;
                }
                onInspectMod(regId);
              };

              const storeKey = expectedStoreKeyForRegistryId(regId);
              const keySnapshots = storeKey ? (frozenVersionsByKey?.get(storeKey) ?? []) : [];
              const pinnedRef = item.frozen_ref ?? null;
              const matchedSnapshot = pinnedRef
                ? keySnapshots.find((v) => v.frozen_ref === pinnedRef) ?? null
                : null;
              const showFrozenPicker =
                storeKey !== null && (keySnapshots.length > 0 || pinnedRef !== null);
              const snapshotMissing =
                frozenModsLoaded && pinnedRef !== null && matchedSnapshot === null;
              const displayName = mod?.name ?? matchedSnapshot?.mod_name ?? regId;

              return (
                <div
                  key={`${regId}-${index}`}
                  data-mod-row-id={regId || undefined}
                  tabIndex={0}
                  draggable={!pickLinkMode && !finalized}
                  onDragStart={() => {
                    if (finalized) return;
                    setDragIndex(index);
                  }}
                  onDragOver={(e) => {
                    if (finalized) return;
                    e.preventDefault();
                    setDragOverIndex(index);
                  }}
                  onDragLeave={() => setDragOverIndex(null)}
                  onDrop={(e) => {
                    e.preventDefault();
                    if (!finalized && dragIndex !== null) {
                      moveItem(dragIndex, index);
                    }
                    setDragIndex(null);
                    setDragOverIndex(null);
                  }}
                  onDragEnd={() => {
                    setDragIndex(null);
                    setDragOverIndex(null);
                  }}
                  onClick={activateRow}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    openContextMenuAt(
                      index,
                      regId,
                      { x: e.clientX, y: e.clientY },
                      e.currentTarget,
                    );
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && e.target === e.currentTarget) {
                      e.preventDefault();
                      activateRow();
                    } else if (e.key === "ContextMenu" || (e.key === "F10" && e.shiftKey)) {
                      e.preventDefault();
                      const rect = e.currentTarget.getBoundingClientRect();
                      const returnTarget =
                        document.activeElement instanceof HTMLElement &&
                        e.currentTarget.contains(document.activeElement)
                          ? document.activeElement
                          : e.currentTarget;
                      openContextMenuAt(
                        index,
                        regId,
                        { x: rect.left + 32, y: rect.top + rect.height / 2 },
                        returnTarget,
                      );
                    }
                  }}
                  className={`grid grid-cols-[28px_46px_32px_1fr_auto] items-center gap-2 px-3 py-2 text-xs transition focus:outline-none focus:ring-1 focus:ring-inset focus:ring-cyan-400/70 ${
                    isPickSource
                      ? "cursor-not-allowed opacity-45 ring-1 ring-inset ring-cyan-500/40"
                      : pickLinkMode
                        ? "cursor-crosshair hover:bg-cyan-950/40"
                        : "cursor-pointer hover:bg-slate-800/50"
                  } ${!item.enabled ? "opacity-55" : ""} ${
                    isDropTarget ? "ring-2 ring-inset ring-cyan-400" : ""
                  }`}
                >
                  {/* Drag handle */}
                  <div
                    onClick={(e) => e.stopPropagation()}
                    title={lockedTitle}
                    className={`flex items-center justify-center ${
                      finalized
                        ? "cursor-not-allowed text-slate-700"
                        : "text-slate-500 hover:text-slate-300"
                    }`}
                  >
                    <GripVertical className={`h-4 w-4 ${finalized ? "" : "cursor-grab"}`} />
                  </div>

                  {/* Priority index */}
                  <div className="text-center font-mono text-[11px] font-semibold text-slate-400">
                    {priority !== undefined ? priority : "—"}
                  </div>

                  {/* Enable checkbox */}
                  <div
                    onClick={(e) => e.stopPropagation()}
                    className="flex items-center justify-center"
                  >
                    <input
                      type="checkbox"
                      checked={item.enabled}
                      disabled={finalized}
                      title={lockedTitle}
                      onChange={() => {
                        if (!finalized) toggleModEnabled(index);
                      }}
                      aria-label={`Enable ${displayName}`}
                      className="h-4 w-4 cursor-pointer rounded accent-cyan-500 disabled:cursor-not-allowed disabled:opacity-50"
                    />
                  </div>

                  {/* Mod Name & Metadata */}
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate font-medium text-slate-100">
                        {displayName}
                      </span>

                      {!mod && !matchedSnapshot && (
                        <span className="rounded border border-rose-500/40 bg-rose-950/50 px-1.5 py-0.5 text-[10px] text-rose-300">
                          Not Installed
                        </span>
                      )}

                      {!mod && matchedSnapshot && matchedSnapshot.mod_version && (
                        <span className="rounded border border-slate-700 bg-slate-800/80 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                          v{matchedSnapshot.mod_version}
                        </span>
                      )}

                      {showFrozenPicker && (
                        <div
                          onClick={(e) => e.stopPropagation()}
                          className="inline-flex items-center gap-1.5"
                        >
                          <select
                            aria-label={`Frozen version for ${displayName}`}
                            value={pinnedRef ?? ""}
                            disabled={finalized || !onChangeFrozenRef}
                            title={lockedTitle ?? "Select Live or Frozen snapshot version"}
                            onChange={(e) => {
                              if (finalized || !onChangeFrozenRef) return;
                              const nextVal = e.target.value;
                              void onChangeFrozenRef(regId, nextVal === "" ? null : nextVal);
                            }}
                            className="h-5 max-w-[260px] rounded border border-slate-700 bg-slate-950 px-1.5 text-[10px] text-slate-200 focus:border-cyan-500 focus:outline-none disabled:cursor-not-allowed disabled:opacity-55"
                          >
                            <option value="">
                              {storeKey && isPatchStoreKey(storeKey) ? "Live Patch" : "Live Workshop"}
                            </option>
                            {snapshotMissing && pinnedRef && (
                              <option value={pinnedRef}>
                                Frozen · {pinnedRef.split("/")[1] ?? pinnedRef} (missing)
                              </option>
                            )}
                            {keySnapshots.map((snap) => {
                              const dateStr = snap.captured_at
                                ? new Date(snap.captured_at).toLocaleDateString()
                                : "";
                              const ver = snap.mod_version || snap.digest;
                              return (
                                <option key={snap.frozen_ref} value={snap.frozen_ref}>
                                  {`Frozen · ${ver} · ${dateStr} (${formatBytes(snap.total_bytes)}, ${snap.references.length} refs)`}
                                </option>
                              );
                            })}
                          </select>
                          {snapshotMissing && (
                            <span className="rounded border border-rose-500/40 bg-rose-950/50 px-1.5 py-0.5 text-[10px] font-medium text-rose-300">
                              Snapshot missing
                            </span>
                          )}
                        </div>
                      )}

                      {mod &&
                        renderVersionBadge(
                          mod.version_status,
                          mod.supported_version,
                          mod.version_detail,
                        )}

                      {mod?.steam_delisted && (
                        <span
                          title="Steam's public API returns no details for this mod. It may be unlisted, hidden or removed, so Codex can't check it for updates."
                          className="inline-flex items-center gap-1 rounded border border-slate-600/70 bg-slate-800/80 px-1.5 py-0.5 text-[10px] font-medium text-slate-300"
                        >
                          <Info className="h-3 w-3 text-slate-400" />
                          No Workshop details
                        </span>
                      )}

                      {mod?.author_warning && (
                        <span
                          title={
                            mod.warning_snippet || "Author notice in Steam title or description"
                          }
                          className="inline-flex items-center gap-1 rounded border border-sky-500/35 bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-medium text-sky-300"
                        >
                          <Info className="h-3 w-3" />
                          Author notice
                        </span>
                      )}

                      {!simpleMode && mod && mod.replace_path.length > 0 && (
                        <span
                          title={`replace_path: ${mod.replace_path.join(", ")}`}
                          className="inline-flex items-center gap-1 rounded border border-indigo-500/40 bg-indigo-500/15 px-1.5 py-0.5 text-[10px] text-indigo-300"
                        >
                          <Layers className="h-3 w-3" />
                          replace_path ({mod.replace_path.length})
                        </span>
                      )}

                      {mod?.is_outdated && (
                        <span
                          title="Local Workshop download is older than latest Steam update"
                          className="inline-flex items-center gap-1 rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-300"
                        >
                          <Clock className="h-3 w-3" />
                          Stale Download
                        </span>
                      )}

                      {record?.upstream_update_available && (
                        <span
                          title="The original Steam Workshop mod has been updated since this fork was created"
                          className="inline-flex items-center gap-1 rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-300"
                        >
                          Upstream updated
                        </span>
                      )}

                      {mod && mod.parse_warnings.length > 0 && (
                        <span
                          title={mod.parse_warnings.join("\n")}
                          className="inline-flex items-center gap-1 rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-300"
                        >
                          <AlertTriangle className="h-3 w-3" />
                          Warning ({mod.parse_warnings.length})
                        </span>
                      )}

                      {loadAfterLinks.length > 0 && (
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            onInspectMod(regId);
                          }}
                          title="Inspect load-after links"
                          className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium transition ${
                            hasLinkWarning
                              ? "border-amber-500/40 bg-amber-500/15 text-amber-300 hover:bg-amber-500/25"
                              : "border-cyan-500/35 bg-cyan-500/10 text-cyan-200 hover:bg-cyan-500/20"
                          }`}
                        >
                          <Link2 className="h-2.5 w-2.5" />
                          {loadAfterLinks.length === 1
                            ? `After ${loadAfterLinks[0].target_name || loadAfterLinks[0].target}`
                            : `After ${loadAfterLinks.length} mods`}
                        </button>
                      )}

                      {suggestionCount > 0 && (
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            onInspectMod(regId);
                          }}
                          title="Steam description load-order suggestion(s) — click to review"
                          className="inline-flex items-center gap-1 rounded-full border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-medium text-sky-300 transition hover:bg-sky-500/25"
                        >
                          <Lightbulb className="h-2.5 w-2.5" />
                          {suggestionCount === 1 ? "1 tip" : `${suggestionCount} tips`}
                        </button>
                      )}
                    </div>

                    <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                      <span className="truncate font-mono text-[11px] text-slate-500">
                        {regId}
                      </span>
                      {(() => {
                        const updateInfo = formatSteamUpdateInfo(
                          mod?.steam_updated_at ?? mod?.steam?.time_updated,
                        );
                        if (!updateInfo) return null;
                        return (
                          <span
                            title={updateInfo.fullTimestamp}
                            className="text-[11px] text-slate-400"
                          >
                            Updated {updateInfo.shortDate}
                          </span>
                        );
                      })()}
                      {modTags.slice(0, 4).map((tag) => {
                        const isActiveTag = selectedTag.toLowerCase() === tag.toLowerCase();
                        return (
                          <button
                            key={tag}
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              setSelectedTag(isActiveTag ? "" : tag);
                            }}
                            title={`Filter by ${tag}`}
                            className={`rounded px-1.5 py-0.2 text-[10px] transition ${
                              isActiveTag
                                ? "border border-cyan-400/50 bg-cyan-500/20 text-cyan-200"
                                : "border border-slate-700/80 bg-slate-800/70 text-slate-300 hover:border-slate-600 hover:text-slate-100"
                            }`}
                          >
                            {tag}
                          </button>
                        );
                      })}
                      {modTags.length > 4 && (
                        <span
                          title={modTags.join(", ")}
                          className="rounded border border-slate-800 bg-slate-900 px-1.5 py-0.2 text-[10px] text-slate-400"
                        >
                          +{modTags.length - 4}
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Right side: win/loss, steam link, move buttons */}
                  <div
                    onClick={(e) => e.stopPropagation()}
                    className="flex items-center gap-2"
                  >
                    {!simpleMode && mod && (mod.win_count > 0 || mod.loss_count > 0) && (
                      <div className="flex items-center gap-1 font-mono text-[11px]">
                        {mod.win_count > 0 && (
                          <span
                            title={`${mod.win_count} winning override(s)`}
                            className="rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 text-emerald-300"
                          >
                            +{mod.win_count}
                          </span>
                        )}
                        {mod.loss_count > 0 && (
                          <span
                            title={`${mod.loss_count} overridden conflict(s)`}
                            className="rounded border border-rose-500/30 bg-rose-500/10 px-1.5 py-0.5 text-rose-300"
                          >
                            -{mod.loss_count}
                          </span>
                        )}
                      </div>
                    )}

                    {workshopId && (
                      <a
                        href={steamClientWorkshopUrl(workshopId)}
                        title="Open in Steam Workshop"
                        {...steamClientLinkHandlers(workshopId, (detail) => {
                          if (onNotify) onNotify("err", detail);
                          else setToolError(detail);
                        })}
                        className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-cyan-300"
                      >
                        <ExternalLink className="h-3.5 w-3.5" />
                      </a>
                    )}

                    <div className="flex items-center gap-0.5 border-l border-slate-800 pl-1.5">
                      <button
                        type="button"
                        title="Always load after..."
                        disabled={!regId || linking}
                        onClick={() =>
                          setPickLinkMode({
                            sourceRegistryId: regId,
                            direction: "after",
                          })
                        }
                        className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-cyan-300 disabled:opacity-30"
                      >
                        <Link2 className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        title={lockedTitle ?? "Move to Top"}
                        disabled={finalized || index === 0}
                        onClick={() => moveItem(index, 0)}
                        className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-30"
                      >
                        <ArrowUpToLine className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        title={lockedTitle ?? "Move Up"}
                        disabled={finalized || index === 0}
                        onClick={() => moveItem(index, index - 1)}
                        className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-30"
                      >
                        <ArrowUp className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        title={lockedTitle ?? "Move Down"}
                        disabled={finalized || index === items.length - 1}
                        onClick={() => moveItem(index, index + 1)}
                        className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-30"
                      >
                        <ArrowDown className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        title={lockedTitle ?? "Move to Bottom"}
                        disabled={finalized || index === items.length - 1}
                        onClick={() => moveItem(index, items.length - 1)}
                        className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-30"
                      >
                        <ArrowDownToLine className="h-3.5 w-3.5" />
                      </button>

                      {separators.length > 0 && (
                        pickingSepForKey === regId ? (
                          <div className="ml-1 flex items-center gap-1">
                            <select
                              autoFocus
                              defaultValue=""
                              disabled={finalized}
                              aria-label="Choose target separator"
                              title={lockedTitle}
                              onChange={(e) => {
                                if (!finalized && e.target.value) {
                                  moveToSeparatorBottom(index, e.target.value);
                                }
                              }}
                              onKeyDown={(e) => {
                                if (e.key === "Escape") {
                                  setPickingSepForKey(null);
                                }
                              }}
                              className="h-6 max-w-[160px] rounded border border-cyan-500/60 bg-slate-950 px-1.5 text-[11px] text-slate-100 focus:outline-none"
                            >
                              <option value="" disabled>
                                Send to section...
                              </option>
                              {separators.map((sep) => (
                                <option key={sep.key} value={sep.key}>
                                  {sep.item.title || "Untitled Section"}
                                </option>
                              ))}
                            </select>
                            <button
                              type="button"
                              title="Cancel"
                              onClick={() => setPickingSepForKey(null)}
                              className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                            >
                              <X className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        ) : targetSep ? (
                          <button
                            type="button"
                            disabled={finalized}
                            title={
                              lockedTitle ??
                              `Send to bottom of "${targetSep.item.title || "Untitled Section"}"`
                            }
                            onClick={() => moveToSeparatorBottom(index, targetSep.key)}
                            className="rounded p-1 text-cyan-300 hover:bg-cyan-500/20 hover:text-cyan-200 disabled:opacity-30"
                          >
                            <FolderSymlink className="h-3.5 w-3.5" />
                          </button>
                        ) : (
                          <button
                            type="button"
                            disabled={finalized}
                            title={lockedTitle ?? "Move to Separator..."}
                            onClick={() => setPickingSepForKey(regId)}
                            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-cyan-300 disabled:opacity-30"
                          >
                            <FolderSymlink className="h-3.5 w-3.5" />
                          </button>
                        )
                      )}

                      {movingPosKey === regId ? (
                        <form
                          onSubmit={(e) => {
                            e.preventDefault();
                            moveToTargetPosition(index, movingPosValue);
                          }}
                          className="ml-1 flex items-center gap-1"
                        >
                          <input
                            type="number"
                            min={1}
                            max={items.length}
                            value={movingPosValue}
                            disabled={finalized}
                            title={lockedTitle}
                            autoFocus
                            onChange={(e) => setMovingPosValue(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === "Escape") {
                                setMovingPosKey(null);
                              }
                            }}
                            aria-label="Target priority position"
                            className="h-6 w-14 rounded border border-cyan-500/60 bg-slate-950 px-1.5 text-center font-mono text-[11px] text-slate-100 focus:outline-none disabled:opacity-50"
                          />
                          <button
                            type="submit"
                            disabled={finalized}
                            title={lockedTitle ?? "Confirm Move"}
                            className="rounded p-1 text-emerald-400 hover:bg-slate-800 disabled:opacity-30"
                          >
                            <Check className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            title="Cancel Move"
                            onClick={() => setMovingPosKey(null)}
                            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        </form>
                      ) : (
                        <button
                          type="button"
                          disabled={finalized}
                          title={lockedTitle ?? "Move to Position"}
                          onClick={() => {
                            setMovingPosKey(regId);
                            setMovingPosValue(String(priority ?? index + 1));
                          }}
                          className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-cyan-300 disabled:opacity-30"
                        >
                          <Hash className="h-3.5 w-3.5" />
                        </button>
                      )}

                      <button
                        type="button"
                        aria-label={`Mod actions for ${displayName}`}
                        title="Mod actions"
                        aria-haspopup="menu"
                        aria-expanded={activeContextMenu?.index === index}
                        onPointerDown={(e) => {
                          if (activeContextMenu?.index === index) {
                            e.stopPropagation();
                          }
                        }}
                        onClick={(e) => {
                          e.stopPropagation();
                          if (activeContextMenu?.index === index) {
                            setContextMenu(null);
                            return;
                          }
                          const rect = e.currentTarget.getBoundingClientRect();
                          openContextMenuAt(
                            index,
                            regId,
                            { x: rect.right, y: rect.bottom + 4 },
                            e.currentTarget,
                          );
                        }}
                        className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-cyan-300"
                      >
                        <MoreHorizontal className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      <PlaysetHistoryModal
        open={historyOpen}
        playsetSlug={playset?.slug ?? null}
        playsetName={playset?.name ?? ""}
        onClose={() => setHistoryOpen(false)}
        onRestored={async (msg) => {
          await onPlaysetChanged?.(msg);
        }}
        onCompareSnapshot={(snapshotId) => {
          if (!playset) return;
          setHistoryOpen(false);
          setCompareLeftSlug(playset.slug);
          setCompareRightSlug(playset.slug);
          setCompareLeftSnapshot(snapshotId);
          setCompareOpen(true);
        }}
      />

      <PlaysetCompareModal
        open={compareOpen}
        currentSlug={playset?.slug ?? null}
        playsets={playsets}
        mods={mods}
        initialLeftSlug={compareLeftSlug}
        initialRightSlug={compareRightSlug}
        initialLeftSnapshot={compareLeftSnapshot}
        simpleMode={simpleMode}
        onActivatedPlayset={async (created) => {
          const warn = created.triage_warning ? ` (${created.triage_warning})` : "";
          await onPlaysetChanged?.(
            appendLinkMovesSummary(
              `Created and loaded playset "${created.name}".${warn}`,
              created.link_moves,
            ),
          );
        }}
        onClose={() => setCompareOpen(false)}
      />

      <FixDependenciesModal
        open={fixDepsOpen}
        playsetSlug={playset?.slug ?? null}
        playsetName={playset?.name ?? ""}
        simpleMode={simpleMode}
        onClose={() => setFixDepsOpen(false)}
        onApplied={async (msg) => {
          await onPlaysetChanged?.(msg);
        }}
      />

      {activeContextMenu && (
        <ModContextMenu
          anchor={activeContextMenu.anchor}
          registryId={activeContextMenu.registryId}
          mod={activeContextMenu.mod}
          enabled={activeContextMenu.item.enabled}
          index={activeContextMenu.index}
          itemsLength={items.length}
          separatorsCount={separators.length}
          targetSepTitle={
            targetSep ? targetSep.item.title || "Untitled Section" : null
          }
          busyAction={busyAction}
          blockedApply={Boolean(paradoxStatus?.blocked_apply)}
          finalized={finalized}
          canSyncWorkshop={Boolean(onSyncWorkshop)}
          canViewConflicts={Boolean(onViewConflicts)}
          hideViewConflicts={Boolean(simpleMode)}
          returnFocusTo={activeContextMenu.returnFocusTo}
          onClose={() => setContextMenu(null)}
          onSteamOpenError={(detail) => {
            if (onNotify) onNotify("err", detail);
            else setToolError(detail);
          }}
          onCopyWorkshopId={(wid, ok) => {
            if (ok) {
              const msg = `Copied Workshop ID ${wid} to clipboard.`;
              if (onNotify) onNotify("ok", msg);
              else setToolNotice(msg);
            } else {
              const msg = `Clipboard unavailable; Workshop ID is ${wid}.`;
              if (onNotify) onNotify("err", msg);
              else setToolError(msg);
            }
          }}
          onSyncWorkshop={() => {
            void onSyncWorkshop?.();
          }}
          onToggleEnabled={() => toggleModEnabled(activeContextMenu.index)}
          onInspectMod={() => {
            if (activeContextMenu.registryId) {
              onInspectMod(activeContextMenu.registryId);
            }
          }}
          onViewConflicts={() => {
            if (activeContextMenu.registryId && onViewConflicts) {
              onViewConflicts(activeContextMenu.registryId);
            }
          }}
          onMoveToTop={() => moveItem(activeContextMenu.index, 0)}
          onMoveToBottom={() => moveItem(activeContextMenu.index, items.length - 1)}
          onSendToTargetSection={() => {
            if (targetSep) {
              moveToSeparatorBottom(activeContextMenu.index, targetSep.key);
            }
          }}
          onPickSection={() => setPickingSepForKey(activeContextMenu.registryId)}
          onPickLoadAfter={() =>
            setPickLinkMode({
              sourceRegistryId: activeContextMenu.registryId,
              direction: "after",
            })
          }
          onPickLoadBefore={() =>
            setPickLinkMode({
              sourceRegistryId: activeContextMenu.registryId,
              direction: "before",
            })
          }
          onRemoveFromPlayset={() => removeItem(activeContextMenu.index)}
        />
      )}
    </div>
  );
}
