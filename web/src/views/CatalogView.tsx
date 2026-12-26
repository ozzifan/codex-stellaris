import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  BookOpen,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  FolderTree,
  Loader2,
  RotateCcw,
  Search,
  Send,
  Swords,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  CatalogCategory,
  CatalogEntrySummary,
  ModSummary,
} from "../api/types";
import type { InspectedCatalogTarget } from "../components/EntityInspectorDrawer";

interface CatalogViewProps {
  mods: ModSummary[];
  onInspectEntity: (target: InspectedCatalogTarget) => void;
  refreshToken?: number;
}

const PAGE_SIZE = 50;

export function CatalogView({
  mods,
  onInspectEntity,
  refreshToken = 0,
}: CatalogViewProps) {
  const [categories, setCategories] = useState<CatalogCategory[]>([]);
  const [loadingCategories, setLoadingCategories] = useState(true);

  const [selectedCategoryId, setSelectedCategoryId] = useState<string>("technology");
  const [selectedIsCurated, setSelectedIsCurated] = useState<boolean>(true);
  const [searchInput, setSearchInput] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [modFilter, setModFilter] = useState<string>("");
  const [overriddenOnly, setOverriddenOnly] = useState(false);
  const [showOtherFolders, setShowOtherFolders] = useState(false);
  const [offset, setOffset] = useState(0);

  const [items, setItems] = useState<CatalogEntrySummary[]>([]);
  const [total, setTotal] = useState(0);
  const [loadingEntries, setLoadingEntries] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Debounce search input
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setSearchQuery(searchInput.trim());
      setOffset(0);
    }, 220);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => {
    let cancelled = false;
    setLoadingCategories(true);
    api
      .getCatalogCategories()
      .then((res) => {
        if (!cancelled) {
          setCategories(res.categories);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.detail : "Failed to load catalog categories.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingCategories(false);
      });
    return () => {
      cancelled = true;
    };
  }, [refreshToken]);

  const entriesReqIdRef = useRef(0);

  const fetchEntries = useCallback(async () => {
    const reqId = ++entriesReqIdRef.current;
    setLoadingEntries(true);
    setError(null);
    try {
      const res = await api.getCatalogEntries({
        category: selectedCategoryId && selectedIsCurated ? selectedCategoryId : undefined,
        folder: selectedCategoryId && !selectedIsCurated ? selectedCategoryId : undefined,
        mod: modFilter || undefined,
        search: searchQuery || undefined,
        overridden_only: overriddenOnly,
        limit: PAGE_SIZE,
        offset,
      });
      if (reqId !== entriesReqIdRef.current) return;
      if (res.items.length === 0 && res.total > 0 && offset > 0) {
        // The results shrank below this page: changing the offset fetches the last one.
        setOffset(Math.floor((res.total - 1) / PAGE_SIZE) * PAGE_SIZE);
        return;
      }
      setItems(res.items);
      setTotal(res.total);
    } catch (err) {
      if (reqId !== entriesReqIdRef.current) return;
      setError(err instanceof ApiError ? err.detail : "Failed to load catalog entries.");
    } finally {
      if (reqId === entriesReqIdRef.current) {
        setLoadingEntries(false);
      }
    }
  }, [selectedCategoryId, selectedIsCurated, modFilter, searchQuery, overriddenOnly, offset]);

  useEffect(() => {
    void fetchEntries();
  }, [fetchEntries, refreshToken]);

  const curatedCategories = useMemo(
    () => categories.filter((c) => c.curated),
    [categories],
  );
  const genericFolders = useMemo(
    () => categories.filter((c) => !c.curated),
    [categories],
  );

  const totalCountAll = useMemo(
    () => categories.reduce((sum, c) => sum + c.count, 0),
    [categories],
  );

  const activeCategoryLabel = useMemo(() => {
    if (!selectedCategoryId) return "All Indexed Objects";
    const found = categories.find((c) => c.id === selectedCategoryId);
    return found ? found.name : selectedCategoryId;
  }, [categories, selectedCategoryId]);

  const pageIndex = Math.floor(offset / PAGE_SIZE) + 1;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  const handleSelectCategory = (id: string, curated: boolean) => {
    setSelectedCategoryId(id);
    setSelectedIsCurated(curated);
    setOffset(0);
  };

  const handleResetFilters = () => {
    setSearchInput("");
    setSearchQuery("");
    setModFilter("");
    setOverriddenOnly(false);
    setOffset(0);
  };

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-[260px_1fr]">
      {/* Category Sidebar */}
      <aside className="space-y-4 rounded-xl border border-slate-800 bg-slate-900/70 p-3">
        <div className="flex items-center justify-between px-1">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
            <BookOpen className="h-3.5 w-3.5 text-cyan-400" />
            Encyclopedia
          </div>
          {loadingCategories && <Loader2 className="h-3.5 w-3.5 animate-spin text-slate-400" />}
        </div>

        <button
          type="button"
          onClick={() => handleSelectCategory("", true)}
          className={`flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-xs transition ${
            selectedCategoryId === ""
              ? "bg-cyan-500/15 font-semibold text-cyan-200 ring-1 ring-cyan-500/40"
              : "text-slate-300 hover:bg-slate-800/70"
          }`}
        >
          <span>All Objects</span>
          <span className="font-mono text-[10px] text-slate-400">{totalCountAll}</span>
        </button>

        <div className="space-y-1">
          <div className="px-1 text-[10px] font-semibold tracking-wider text-slate-400 uppercase">
            Curated Categories
          </div>
          <div className="space-y-0.5">
            {curatedCategories.map((cat) => {
              const active = selectedCategoryId === cat.id && selectedIsCurated;
              return (
                <button
                  key={cat.id}
                  type="button"
                  onClick={() => handleSelectCategory(cat.id, true)}
                  className={`flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-xs transition ${
                    active
                      ? "bg-cyan-500/15 font-semibold text-cyan-200 ring-1 ring-cyan-500/40"
                      : "text-slate-300 hover:bg-slate-800/70"
                  }`}
                >
                  <span className="truncate">{cat.name}</span>
                  <span className="ml-2 shrink-0 font-mono text-[10px] text-slate-400">
                    {cat.count}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        {genericFolders.length > 0 && (
          <div className="space-y-1">
            <button
              type="button"
              onClick={() => setShowOtherFolders((v) => !v)}
              className="flex w-full items-center justify-between rounded-lg px-1 py-1 text-[10px] font-semibold tracking-wider text-slate-400 uppercase transition hover:bg-slate-800/50 hover:text-slate-200"
            >
              <span className="flex items-center gap-1">
                <FolderTree className="h-3 w-3" />
                Other Folders ({genericFolders.length})
              </span>
              {showOtherFolders ? (
                <ChevronDown className="h-3 w-3" />
              ) : (
                <ChevronRight className="h-3 w-3" />
              )}
            </button>
            {showOtherFolders && (
              <div className="max-h-72 space-y-0.5 overflow-y-auto pr-1">
                {genericFolders.map((folder) => {
                  const active = selectedCategoryId === folder.id && !selectedIsCurated;
                  return (
                    <button
                      key={folder.id}
                      type="button"
                      onClick={() => handleSelectCategory(folder.id, false)}
                      className={`flex w-full items-center justify-between rounded-lg px-2.5 py-1 text-left text-[11px] transition ${
                        active
                          ? "bg-cyan-500/15 font-semibold text-cyan-200 ring-1 ring-cyan-500/40"
                          : "text-slate-400 hover:bg-slate-800/70 hover:text-slate-200"
                      }`}
                    >
                      <span className="truncate font-mono">{folder.name}</span>
                      <span className="ml-2 shrink-0 font-mono text-[10px] text-slate-500">
                        {folder.count}
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </aside>

      {/* Main Content */}
      <div className="space-y-3">
        {/* Toolbar */}
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/70 p-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <div className="relative">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
              <input
                aria-label="Search the encyclopedia"
                type="text"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="Search name, ID, or tooltip..."
                className="w-64 rounded-md border border-slate-700 bg-slate-950 py-1.5 pr-3 pl-8 text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
              />
            </div>

            <select
              aria-label="Winning source"
              value={modFilter}
              onChange={(e) => {
                setModFilter(e.target.value);
                setOffset(0);
              }}
              className="max-w-[220px] rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-cyan-500 focus:outline-none"
            >
              <option value="">All Winning Sources</option>
              <option value="Vanilla">Vanilla</option>
              {mods.map((m) => (
                <option key={m.registry_id} value={m.registry_id}>
                  {m.name}
                </option>
              ))}
            </select>

            <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-300 hover:border-slate-600">
              <input
                type="checkbox"
                checked={overriddenOnly}
                onChange={(e) => {
                  setOverriddenOnly(e.target.checked);
                  setOffset(0);
                }}
                className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-900 text-cyan-500 focus:ring-0"
              />
              Overridden only
            </label>

            {(searchInput || modFilter || overriddenOnly) && (
              <button
                type="button"
                onClick={handleResetFilters}
                className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-300 hover:bg-slate-700"
              >
                <RotateCcw className="h-3 w-3" />
                Reset
              </button>
            )}
          </div>

          <button
            type="button"
            onClick={() => {
              window.open("/?view=tech-whiteboard", "_blank", "noopener,noreferrer");
            }}
            className="inline-flex items-center gap-1.5 rounded-md border border-cyan-500/40 bg-cyan-500/15 px-3 py-1.5 text-xs font-semibold text-cyan-200 transition hover:bg-cyan-500/25"
          >
            <ExternalLink className="h-3.5 w-3.5" />
            Open Tech Whiteboard
          </button>
        </div>

        {/* Error banner */}
        {error && (
          <div className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-950/40 p-3 text-xs text-rose-200">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
            <span>{error}</span>
          </div>
        )}

        {/* Table Header / Count */}
        <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900/70">
          <div className="flex items-center justify-between border-b border-slate-800 px-4 py-2.5 text-xs">
            <div className="flex items-center gap-2">
              <span className="font-semibold text-slate-100">{activeCategoryLabel}</span>
              <span className="rounded-full bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-cyan-300">
                {total}
              </span>
            </div>
            {loadingEntries && (
              <span className="inline-flex items-center gap-1.5 text-[11px] text-slate-400">
                <Loader2 className="h-3.5 w-3.5 animate-spin text-cyan-400" />
                Loading...
              </span>
            )}
          </div>

          {items.length === 0 && !loadingEntries ? (
            <div className="px-6 py-12 text-center text-xs text-slate-400">
              No winning catalog objects match the current filter.
            </div>
          ) : (
            <div className="divide-y divide-slate-800/80">
              {items.map((item) => (
                <div
                  key={`${item.category}:${item.object_id}`}
                  onClick={() =>
                    onInspectEntity({
                      category: item.category,
                      object_id: item.object_id,
                    })
                  }
                  className="flex cursor-pointer items-center justify-between gap-4 px-4 py-2.5 transition hover:bg-slate-800/45"
                >
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate text-xs font-semibold text-slate-100">
                        {item.name}
                      </span>
                      <span className="font-mono text-[11px] text-cyan-300/90">
                        {item.object_id}
                      </span>
                      <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                        {item.category}
                      </span>
                    </div>
                    {item.description && (
                      <p className="truncate text-[11px] text-slate-400">{item.description}</p>
                    )}
                  </div>

                  <div className="flex shrink-0 items-center gap-2.5">
                    {item.layer_count > 1 && (
                      <span
                        title={`Touched by ${item.layer_count} layers`}
                        className="inline-flex items-center gap-1 rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-300"
                      >
                        <Swords className="h-3 w-3" />
                        {item.layer_count}L
                      </span>
                    )}
                    <span className="max-w-[180px] truncate rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-[11px] text-emerald-300">
                      {item.winner_mod}
                    </span>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onInspectEntity({
                          category: item.category,
                          object_id: item.object_id,
                        });
                      }}
                      className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700"
                    >
                      <Send className="h-3 w-3 text-cyan-400" />
                      Inspect / Patch
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* Pagination */}
          {total > PAGE_SIZE && (
            <div className="flex items-center justify-between border-t border-slate-800 px-4 py-2.5 text-xs text-slate-400">
              <span>
                Showing {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={offset === 0}
                  onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
                  className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-1 text-xs text-slate-200 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <ChevronLeft className="h-3.5 w-3.5" />
                  Prev
                </button>
                <span className="px-2 font-mono text-[11px]">
                  {pageIndex} / {totalPages}
                </span>
                <button
                  type="button"
                  disabled={offset + PAGE_SIZE >= total}
                  onClick={() => setOffset((o) => o + PAGE_SIZE)}
                  className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-1 text-xs text-slate-200 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  Next
                  <ChevronRight className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
