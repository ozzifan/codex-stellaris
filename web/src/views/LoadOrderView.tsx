import { useMemo, useState } from "react";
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
  ExternalLink,
  FileJson,
  FolderInput,
  Globe,
  GripVertical,
  Hash,
  Layers,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  X,
} from "lucide-react";
import type {
  ModSummary,
  PlaysetDetail,
  PlaysetItemDto,
  VersionStatus,
} from "../api/types";
import type { ImportMode } from "../components/ImportModal";

type QuickFilter = "all" | "enabled" | "disabled" | "conflicts" | "outdated";

interface LoadOrderViewProps {
  playset: PlaysetDetail | null;
  mods: ModSummary[];
  busyAction: string | null;
  onUpdateItems: (items: PlaysetItemDto[]) => Promise<void>;
  onOpenImport: (mode: ImportMode) => void;
  onRefreshSteam: () => Promise<void>;
  onInspectMod: (registryId: string) => void;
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

function getSeparatorTheme(color: string | null | undefined) {
  return SEPARATOR_COLORS[color ?? "cyan"] ?? SEPARATOR_COLORS.cyan;
}

function renderVersionBadge(status: VersionStatus, supportedVersion: string) {
  const ver = supportedVersion || "?";
  switch (status) {
    case "compatible":
      return (
        <span className="rounded border border-emerald-500/35 bg-emerald-500/15 px-1.5 py-0.5 font-mono text-[11px] text-emerald-300">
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

export function LoadOrderView({
  playset,
  mods,
  busyAction,
  onUpdateItems,
  onOpenImport,
  onRefreshSteam,
  onInspectMod,
}: LoadOrderViewProps) {
  const [search, setSearch] = useState("");
  const [quickFilter, setQuickFilter] = useState<QuickFilter>("all");
  const [dragIndex, setDragIndex] = useState<number | null>(null);
  const [dragOverIndex, setDragOverIndex] = useState<number | null>(null);

  const [addingSeparator, setAddingSeparator] = useState(false);
  const [newSepTitle, setNewSepTitle] = useState("");
  const [newSepColor, setNewSepColor] = useState("cyan");

  const [editingSepIndex, setEditingSepIndex] = useState<number | null>(null);
  const [editingSepTitle, setEditingSepTitle] = useState("");

  const [movingPosIndex, setMovingPosIndex] = useState<number | null>(null);
  const [movingPosValue, setMovingPosValue] = useState("");

  const modsById = useMemo(() => {
    const map = new Map<string, ModSummary>();
    for (const m of mods) {
      map.set(m.registry_id, m);
    }
    return map;
  }, [mods]);

  const items = playset?.items ?? [];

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

  // Determine visible rows considering collapsed separators, search, and quick filters
  const visibleRows = useMemo(() => {
    const query = search.trim().toLowerCase();
    const isFiltering = query.length > 0 || quickFilter !== "all";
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
        (!mod || (mod.version_status !== "older" && !mod.is_outdated))
      ) {
        return;
      }

      if (query) {
        const nameMatch = (mod?.name ?? "").toLowerCase().includes(query);
        const regMatch = (item.registry_id ?? "").toLowerCase().includes(query);
        const steamMatch = (mod?.remote_file_id ?? "").toLowerCase().includes(query);
        if (!nameMatch && !regMatch && !steamMatch) return;
      }

      rows.push({ item, index });
    });

    return rows;
  }, [items, modsById, search, quickFilter]);

  const moveItem = (fromIdx: number, toIdx: number) => {
    if (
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
    void onUpdateItems(next);
  };

  const moveToTargetPosition = (fromIdx: number, rawPos: string) => {
    const targetPos = Number.parseInt(rawPos.trim(), 10);
    setMovingPosIndex(null);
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

  const saveSeparatorRename = (idx: number) => {
    const trimmed = editingSepTitle.trim();
    if (!trimmed) {
      setEditingSepIndex(null);
      return;
    }
    const next = items.map((item, i) =>
      i === idx ? { ...item, title: trimmed } : item,
    );
    setEditingSepIndex(null);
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

  const filterButtons: Array<{ id: QuickFilter; label: string }> = [
    { id: "all", label: "All" },
    { id: "enabled", label: "Enabled" },
    { id: "disabled", label: "Disabled" },
    { id: "conflicts", label: "Has Conflicts" },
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
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search mods, IDs, Workshop ID..."
              className="h-8 w-64 rounded-md border border-slate-700 bg-slate-950 pr-7 pl-8 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
            />
            {search && (
              <button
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
        </div>

        {/* Action buttons */}
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            disabled={!playset || busyAction !== null}
            onClick={() => setAddingSeparator((prev) => !prev)}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-2.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
          >
            <Plus className="h-3.5 w-3.5 text-cyan-400" />
            Add Separator
          </button>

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

      {/* Inline Add Separator Bar */}
      {addingSeparator && (
        <form
          onSubmit={handleAddSeparator}
          className="flex flex-wrap items-center gap-2 rounded-xl border border-cyan-500/40 bg-slate-900 p-3"
        >
          <span className="text-xs font-medium text-cyan-300">New Separator:</span>
          <input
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
                const isEditing = editingSepIndex === index;

                return (
                  <div
                    key={item.id ?? `sep-${index}`}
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
                            type="text"
                            autoFocus
                            value={editingSepTitle}
                            onChange={(e) => setEditingSepTitle(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === "Enter") saveSeparatorRename(index);
                              if (e.key === "Escape") setEditingSepIndex(null);
                            }}
                            className="h-7 rounded border border-slate-600 bg-slate-950 px-2 text-xs text-slate-100 focus:border-cyan-400 focus:outline-none"
                          />
                          <button
                            type="button"
                            onClick={() => saveSeparatorRename(index)}
                            className="rounded bg-cyan-600 p-1 text-white hover:bg-cyan-500"
                          >
                            <Check className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            onClick={() => setEditingSepIndex(null)}
                            className="rounded bg-slate-800 p-1 text-slate-300 hover:bg-slate-700"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      ) : (
                        <span className={`text-xs font-semibold tracking-wide ${theme.text}`}>
                          {item.title || "Untitled Section"}
                        </span>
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
                        title="Rename separator"
                        onClick={() => {
                          setEditingSepIndex(index);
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
              const priority = priorityByIndex.get(index);

              return (
                <div
                  key={`${regId}-${index}`}
                  draggable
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
                  onClick={() => regId && onInspectMod(regId)}
                  className={`grid cursor-pointer grid-cols-[28px_46px_32px_1fr_auto] items-center gap-2 px-3 py-2 text-xs transition hover:bg-slate-800/50 ${
                    !item.enabled ? "opacity-55" : ""
                  } ${isDropTarget ? "ring-2 ring-inset ring-cyan-400" : ""}`}
                >
                  {/* Drag handle */}
                  <div
                    onClick={(e) => e.stopPropagation()}
                    className="flex items-center justify-center text-slate-500 hover:text-slate-300"
                  >
                    <GripVertical className="h-4 w-4 cursor-grab" />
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
                      onChange={() => toggleModEnabled(index)}
                      aria-label={`Enable ${mod?.name ?? regId}`}
                      className="h-4 w-4 cursor-pointer rounded accent-cyan-500"
                    />
                  </div>

                  {/* Mod Name & Metadata */}
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate font-medium text-slate-100">
                        {mod?.name ?? regId}
                      </span>

                      {!mod && (
                        <span className="rounded border border-rose-500/40 bg-rose-950/50 px-1.5 py-0.5 text-[10px] text-rose-300">
                          Not Installed
                        </span>
                      )}

                      {mod && renderVersionBadge(mod.version_status, mod.supported_version)}

                      {mod && mod.replace_path.length > 0 && (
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

                      {mod && mod.parse_warnings.length > 0 && (
                        <span
                          title={mod.parse_warnings.join("\n")}
                          className="inline-flex items-center gap-1 rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-300"
                        >
                          <AlertTriangle className="h-3 w-3" />
                          Warning ({mod.parse_warnings.length})
                        </span>
                      )}
                    </div>

                    <div className="mt-0.5 truncate font-mono text-[11px] text-slate-500">
                      {regId}
                    </div>
                  </div>

                  {/* Right side: win/loss, steam link, move buttons */}
                  <div
                    onClick={(e) => e.stopPropagation()}
                    className="flex items-center gap-2"
                  >
                    {mod && (mod.win_count > 0 || mod.loss_count > 0) && (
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

                    {mod?.remote_file_id && (
                      <a
                        href={`steam://url/CommunityFilePage/${mod.remote_file_id}`}
                        title="Open in Steam Workshop"
                        className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-cyan-300"
                      >
                        <ExternalLink className="h-3.5 w-3.5" />
                      </a>
                    )}

                    <div className="flex items-center gap-0.5 border-l border-slate-800 pl-1.5">
                      <button
                        type="button"
                        title="Move to Top"
                        disabled={index === 0}
                        onClick={() => moveItem(index, 0)}
                        className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-30"
                      >
                        <ArrowUpToLine className="h-3.5 w-3.5" />
                      </button>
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
                      <button
                        type="button"
                        title="Move to Bottom"
                        disabled={index === items.length - 1}
                        onClick={() => moveItem(index, items.length - 1)}
                        className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-30"
                      >
                        <ArrowDownToLine className="h-3.5 w-3.5" />
                      </button>

                      {movingPosIndex === index ? (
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
                            autoFocus
                            onChange={(e) => setMovingPosValue(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === "Escape") {
                                setMovingPosIndex(null);
                              }
                            }}
                            aria-label="Target priority position"
                            className="h-6 w-14 rounded border border-cyan-500/60 bg-slate-950 px-1.5 text-center font-mono text-[11px] text-slate-100 focus:outline-none"
                          />
                          <button
                            type="submit"
                            title="Confirm Move"
                            className="rounded p-1 text-emerald-400 hover:bg-slate-800"
                          >
                            <Check className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            title="Cancel Move"
                            onClick={() => setMovingPosIndex(null)}
                            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        </form>
                      ) : (
                        <button
                          type="button"
                          title="Move to Position"
                          onClick={() => {
                            setMovingPosIndex(index);
                            setMovingPosValue(String(priority ?? index + 1));
                          }}
                          className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-cyan-300"
                        >
                          <Hash className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
