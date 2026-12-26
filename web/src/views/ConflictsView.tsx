import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  ChevronLeft,
  ChevronRight,
  Loader2,
  Swords,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  CategoryCountDto,
  ConflictFilterPayload,
  ConflictRecordDto,
  ConflictScope,
  ModSummary,
  ProvenanceEntryDto,
  RelativeReorderResponse,
  ToastAction,
} from "../api/types";
import { ConflictBulkBar } from "../components/conflicts/ConflictBulkBar";
import { ConflictFilterBar } from "../components/conflicts/ConflictFilterBar";
import { ConflictRow } from "../components/conflicts/ConflictRow";
import { ReorderPreviewModal } from "../components/conflicts/ReorderPreviewModal";

export interface ConflictsViewProps {
  mods: ModSummary[];
  modFilter: string | null;
  onModFilterChange: (registryId: string | null) => void;
  onSelectConflict: (conflict: ConflictRecordDto) => void;
  refreshToken?: number;
  actionCompletedToken?: number;
  onFilterCleared?: () => void;
  activePlaysetSlug?: string | null;
  onTriageChanged?: () => Promise<void> | void;
  onReordered?: () => Promise<void> | void;
  onToast?: (kind: "ok" | "err", text: string, action?: ToastAction) => void;
}

interface ReorderTargetState {
  conflict: ConflictRecordDto;
  winner: ProvenanceEntryDto;
  eligibleLosers: ProvenanceEntryDto[];
}

export function ConflictsView({
  mods,
  modFilter,
  onModFilterChange,
  onSelectConflict,
  refreshToken = 0,
  actionCompletedToken = 0,
  onFilterCleared,
  activePlaysetSlug = null,
  onTriageChanged,
  onReordered,
  onToast,
}: ConflictsViewProps) {
  const [scope, setScope] = useState<ConflictScope | "all">("mod_conflict");
  const [tier, setTier] = useState<"all" | "file" | "object">("all");
  const [rule, setRule] = useState<string>("");
  const [winnerMod, setWinnerMod] = useState<string>("");
  const [loserMod, setLoserMod] = useState<string>("");
  const [categoryInput, setCategoryInput] = useState<string>("");
  const [debouncedCategory, setDebouncedCategory] = useState<string>("");
  const [searchInput, setSearchInput] = useState<string>("");
  const [debouncedSearch, setDebouncedSearch] = useState<string>("");
  const [hideIdentical, setHideIdentical] = useState<boolean>(true);
  const [hidePatched, setHidePatched] = useState<boolean>(false);
  const [expectedOnly, setExpectedOnly] = useState<boolean>(false);
  const [includeAccepted, setIncludeAccepted] = useState<boolean>(false);
  const [pageSize, setPageSize] = useState<number>(50);
  const [offset, setOffset] = useState<number>(0);

  const [items, setItems] = useState<ConflictRecordDto[]>([]);
  const [total, setTotal] = useState<number>(0);
  const [acceptedCount, setAcceptedCount] = useState<number>(0);
  const [unacceptedCount, setUnacceptedCount] = useState<number>(0);
  const [categoryCounts, setCategoryCounts] = useState<CategoryCountDto[]>([]);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());
  const [triageBusy, setTriageBusy] = useState<boolean>(false);
  const [localRefresh, setLocalRefresh] = useState<number>(0);
  const [reorderTarget, setReorderTarget] = useState<ReorderTargetState | null>(null);

  const listSeqRef = useRef(0);
  const filterSignature = JSON.stringify([
    scope,
    tier,
    rule,
    debouncedCategory,
    modFilter ?? "",
    winnerMod,
    loserMod,
    debouncedSearch,
    hideIdentical,
    hidePatched,
    expectedOnly,
    includeAccepted,
  ]);
  const prevFilterSignatureRef = useRef(filterSignature);
  const pendingReturnCheckRef = useRef(false);
  const prevActionTokenRef = useRef(actionCompletedToken);
  const onFilterClearedRef = useRef(onFilterCleared);
  onFilterClearedRef.current = onFilterCleared;

  // Debounce search & category inputs
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(searchInput.trim());
      setOffset(0);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedCategory(categoryInput.trim());
      setOffset(0);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [categoryInput]);

  // Reset pagination when modFilter or activePlaysetSlug changes externally
  useEffect(() => {
    setOffset(0);
  }, [modFilter, activePlaysetSlug]);

  // Clear selection whenever external context or refreshToken changes
  useEffect(() => {
    setSelectedIds(new Set());
  }, [modFilter, activePlaysetSlug, refreshToken]);

  useEffect(() => {
    if (prevFilterSignatureRef.current !== filterSignature) {
      prevFilterSignatureRef.current = filterSignature;
      pendingReturnCheckRef.current = false;
    }
    if (actionCompletedToken > prevActionTokenRef.current) {
      prevActionTokenRef.current = actionCompletedToken;
      pendingReturnCheckRef.current = true;
    }

    let cancelled = false;
    const seq = ++listSeqRef.current;
    setLoading(true);
    setError(null);

    api
      .listConflicts({
        scope,
        tier: tier === "all" ? undefined : tier,
        rule: rule || undefined,
        category: debouncedCategory || undefined,
        mod: modFilter || undefined,
        winner_mod: winnerMod || undefined,
        loser_mod: loserMod || undefined,
        search: debouncedSearch || undefined,
        hide_identical: hideIdentical,
        hide_patched: hidePatched,
        expected_only: expectedOnly,
        include_accepted: includeAccepted,
        limit: pageSize,
        offset,
      })
      .then((res) => {
        if (cancelled || seq !== listSeqRef.current) return;
        if (res.total > 0 && offset >= res.total) {
          const lastPageOffset = Math.max(
            0,
            (Math.ceil(res.total / pageSize) - 1) * pageSize,
          );
          if (lastPageOffset !== offset) {
            setOffset(lastPageOffset);
            return;
          }
        }
        setItems(res.items);
        setTotal(res.total);
        setAcceptedCount(res.accepted_count ?? 0);
        setUnacceptedCount(
          res.unaccepted_count ?? res.items.filter((i) => !i.accepted).length,
        );
        setCategoryCounts(res.category_counts ?? []);
        if (pendingReturnCheckRef.current) {
          pendingReturnCheckRef.current = false;
          const allDealtWith =
            res.total === 0 ||
            (res.total === res.items.length &&
              res.items.length > 0 &&
              res.items.every(
                (item) =>
                  Boolean(item.accepted) || (item.patched_by?.length ?? 0) > 0,
              ));
          if (allDealtWith) {
            onFilterClearedRef.current?.();
          }
        }
      })
      .catch((err) => {
        if (cancelled || seq !== listSeqRef.current) return;
        pendingReturnCheckRef.current = false;
        setError(err instanceof ApiError ? err.detail : "Failed to load conflicts.");
        setItems([]);
        setTotal(0);
        setAcceptedCount(0);
        setUnacceptedCount(0);
        setCategoryCounts([]);
      })
      .finally(() => {
        if (!cancelled && seq === listSeqRef.current) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [
    scope,
    tier,
    rule,
    winnerMod,
    loserMod,
    debouncedCategory,
    modFilter,
    debouncedSearch,
    hideIdentical,
    hidePatched,
    expectedOnly,
    includeAccepted,
    pageSize,
    offset,
    refreshToken,
    localRefresh,
    actionCompletedToken,
    filterSignature,
  ]);

  const sortedMods = useMemo(
    () => [...mods].sort((a, b) => a.name.localeCompare(b.name)),
    [mods],
  );

  const isFilterPending =
    categoryInput.trim() !== debouncedCategory || searchInput.trim() !== debouncedSearch;

  const currentFilterPayload: ConflictFilterPayload = useMemo(
    () => ({
      scope,
      tier: tier === "all" ? null : tier,
      rule: rule || null,
      category: debouncedCategory || null,
      mod: modFilter || null,
      winner_mod: winnerMod || null,
      loser_mod: loserMod || null,
      search: debouncedSearch || null,
      hide_identical: hideIdentical,
      hide_patched: hidePatched,
      expected_only: expectedOnly,
    }),
    [
      scope,
      tier,
      rule,
      debouncedCategory,
      modFilter,
      winnerMod,
      loserMod,
      debouncedSearch,
      hideIdentical,
      hidePatched,
      expectedOnly,
    ],
  );

  const hasCustomFilters =
    scope !== "mod_conflict" ||
    tier !== "all" ||
    rule !== "" ||
    winnerMod !== "" ||
    loserMod !== "" ||
    categoryInput !== "" ||
    searchInput !== "" ||
    modFilter !== null ||
    !hideIdentical ||
    hidePatched ||
    expectedOnly ||
    includeAccepted;

  const clearSelection = () => {
    setSelectedIds(new Set());
  };

  const handleResetFilters = () => {
    setScope("mod_conflict");
    setTier("all");
    setRule("");
    setWinnerMod("");
    setLoserMod("");
    setCategoryInput("");
    setDebouncedCategory("");
    setSearchInput("");
    setDebouncedSearch("");
    setHideIdentical(true);
    setHidePatched(false);
    setExpectedOnly(false);
    setIncludeAccepted(false);
    setOffset(0);
    clearSelection();
    onModFilterChange(null);
  };

  const pageIds = useMemo(() => items.map((c) => c.conflict_id), [items]);
  const allOnPageSelected =
    pageIds.length > 0 && pageIds.every((id) => selectedIds.has(id));

  const selectedItemsOnPage = useMemo(
    () => items.filter((c) => selectedIds.has(c.conflict_id)),
    [items, selectedIds],
  );
  const selectedUnacceptedIds = useMemo(
    () => selectedItemsOnPage.filter((c) => !c.accepted).map((c) => c.conflict_id),
    [selectedItemsOnPage],
  );
  const selectedAcceptedIds = useMemo(
    () => selectedItemsOnPage.filter((c) => Boolean(c.accepted)).map((c) => c.conflict_id),
    [selectedItemsOnPage],
  );

  const handleToggleSelectRow = (conflictId: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(conflictId)) {
        next.delete(conflictId);
      } else {
        next.add(conflictId);
      }
      return next;
    });
  };

  const handleToggleSelectAllOnPage = () => {
    if (allOnPageSelected) {
      clearSelection();
    } else {
      setSelectedIds(new Set(pageIds));
    }
  };

  const triggerUndoableAcceptToast = (
    acceptedAdded: number,
    addedFingerprints: string[],
    playsetSlug: string,
  ) => {
    if (addedFingerprints.length > 0) {
      onToast?.("ok", `Accepted ${acceptedAdded} conflict(s).`, {
        label: "Undo",
        onClick: async () => {
          try {
            await api.unacceptConflicts({
              fingerprints: addedFingerprints,
              playset_slug: playsetSlug,
            });
            setLocalRefresh((n) => n + 1);
            await onTriageChanged?.();
            onToast?.("ok", `Restored ${addedFingerprints.length} conflict(s) to unreviewed.`);
          } catch (err) {
            onToast?.(
              "err",
              err instanceof ApiError ? err.detail : "Failed to undo conflict acceptance.",
            );
          }
        },
      });
    } else {
      onToast?.("ok", `Accepted ${acceptedAdded} conflict(s).`);
    }
  };

  const handleToggleRowAccept = async (conflict: ConflictRecordDto) => {
    setTriageBusy(true);
    try {
      if (conflict.accepted) {
        await api.unacceptConflicts({ conflict_ids: [conflict.conflict_id] });
      } else {
        await api.acceptConflicts({ conflict_ids: [conflict.conflict_id] });
        pendingReturnCheckRef.current = true;
      }
      setSelectedIds((prev) => {
        if (!prev.has(conflict.conflict_id)) return prev;
        const next = new Set(prev);
        next.delete(conflict.conflict_id);
        return next;
      });
      setLocalRefresh((n) => n + 1);
      await onTriageChanged?.();
    } catch (err) {
      onToast?.(
        "err",
        err instanceof ApiError ? err.detail : "Failed to update conflict acceptance.",
      );
    } finally {
      setTriageBusy(false);
    }
  };

  const handleAcceptSelected = async () => {
    if (selectedUnacceptedIds.length === 0) return;
    setTriageBusy(true);
    try {
      const res = await api.acceptConflicts({ conflict_ids: selectedUnacceptedIds });
      pendingReturnCheckRef.current = true;
      clearSelection();
      setLocalRefresh((n) => n + 1);
      await onTriageChanged?.();
      triggerUndoableAcceptToast(res.accepted_added, res.added_fingerprints, res.playset_slug);
    } catch (err) {
      onToast?.(
        "err",
        err instanceof ApiError ? err.detail : "Failed to accept selected conflicts.",
      );
    } finally {
      setTriageBusy(false);
    }
  };

  const handleUnacceptSelected = async () => {
    if (selectedAcceptedIds.length === 0) return;
    setTriageBusy(true);
    try {
      const res = await api.unacceptConflicts({ conflict_ids: selectedAcceptedIds });
      clearSelection();
      setLocalRefresh((n) => n + 1);
      await onTriageChanged?.();
      onToast?.("ok", `Unaccepted ${res.unaccepted_removed} conflict(s).`);
    } catch (err) {
      onToast?.(
        "err",
        err instanceof ApiError ? err.detail : "Failed to unaccept selected conflicts.",
      );
    } finally {
      setTriageBusy(false);
    }
  };

  const handleAcceptAllFiltered = async () => {
    if (unacceptedCount === 0 || isFilterPending || loading) return;
    if (
      unacceptedCount > 25 &&
      !window.confirm(`Accept all ${unacceptedCount} matching conflicts?`)
    ) {
      return;
    }
    setTriageBusy(true);
    try {
      const res = await api.acceptConflicts({
        accept_filtered: true,
        filters: currentFilterPayload,
      });
      pendingReturnCheckRef.current = true;
      clearSelection();
      setOffset(0);
      setLocalRefresh((n) => n + 1);
      await onTriageChanged?.();
      triggerUndoableAcceptToast(res.accepted_added, res.added_fingerprints, res.playset_slug);
    } catch (err) {
      onToast?.(
        "err",
        err instanceof ApiError ? err.detail : "Failed to accept matching conflicts.",
      );
    } finally {
      setTriageBusy(false);
    }
  };

  const handleUnacceptAllFiltered = async () => {
    if (acceptedCount === 0 || isFilterPending || loading) return;
    if (
      acceptedCount > 25 &&
      !window.confirm(`Unaccept all ${acceptedCount} matching accepted conflicts?`)
    ) {
      return;
    }
    setTriageBusy(true);
    try {
      const res = await api.unacceptConflicts({
        unaccept_filtered: true,
        filters: currentFilterPayload,
      });
      clearSelection();
      setOffset(0);
      setLocalRefresh((n) => n + 1);
      await onTriageChanged?.();
      onToast?.("ok", `Unaccepted ${res.unaccepted_removed} conflict(s).`);
    } catch (err) {
      onToast?.(
        "err",
        err instanceof ApiError ? err.detail : "Failed to unaccept matching conflicts.",
      );
    } finally {
      setTriageBusy(false);
    }
  };

  const handleReorderApplied = async (res: RelativeReorderResponse) => {
    clearSelection();
    await onReordered?.();
    setLocalRefresh((n) => n + 1);
    const snapSuffix = res.snapshot_id ? " (Undo snapshot saved)" : "";
    onToast?.(
      "ok",
      `Moved "${res.moved_name}" ${res.relation} "${res.target_name}"${snapSuffix}.`,
    );
  };

  const pageStart = total === 0 ? 0 : offset + 1;
  const pageEnd = Math.min(offset + items.length, total);
  const currentPage = Math.floor(offset / pageSize) + 1;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <div className="space-y-4">
      <ConflictFilterBar
        mods={mods}
        sortedMods={sortedMods}
        modFilter={modFilter}
        onClearModFilter={() => {
          onModFilterChange(null);
          setOffset(0);
          clearSelection();
        }}
        scope={scope}
        onScopeChange={(val) => {
          setScope(val);
          setOffset(0);
          clearSelection();
        }}
        tier={tier}
        onTierChange={(val) => {
          setTier(val);
          setOffset(0);
          clearSelection();
        }}
        rule={rule}
        onRuleChange={(val) => {
          setRule(val);
          setOffset(0);
          clearSelection();
        }}
        winnerMod={winnerMod}
        onWinnerModChange={(val) => {
          setWinnerMod(val);
          if (modFilter !== null) onModFilterChange(null);
          setOffset(0);
          clearSelection();
        }}
        loserMod={loserMod}
        onLoserModChange={(val) => {
          setLoserMod(val);
          if (modFilter !== null) onModFilterChange(null);
          setOffset(0);
          clearSelection();
        }}
        searchInput={searchInput}
        onSearchInputChange={(val) => {
          setSearchInput(val);
          clearSelection();
        }}
        onClearSearch={() => {
          setSearchInput("");
          setDebouncedSearch("");
          setOffset(0);
          clearSelection();
        }}
        categoryInput={categoryInput}
        onCategoryInputChange={(val) => {
          setCategoryInput(val);
          clearSelection();
        }}
        onSelectCategoryChip={(cat) => {
          setCategoryInput(cat);
          setDebouncedCategory(cat.trim());
          setOffset(0);
          clearSelection();
        }}
        categoryCounts={categoryCounts}
        hideIdentical={hideIdentical}
        onHideIdenticalChange={(val) => {
          setHideIdentical(val);
          setOffset(0);
          clearSelection();
        }}
        hidePatched={hidePatched}
        onHidePatchedChange={(val) => {
          setHidePatched(val);
          setOffset(0);
          clearSelection();
        }}
        expectedOnly={expectedOnly}
        onExpectedOnlyChange={(val) => {
          setExpectedOnly(val);
          setOffset(0);
          clearSelection();
        }}
        includeAccepted={includeAccepted}
        onIncludeAcceptedChange={(val) => {
          setIncludeAccepted(val);
          setOffset(0);
          clearSelection();
        }}
        acceptedCount={acceptedCount}
        pageSize={pageSize}
        onPageSizeChange={(val) => {
          setPageSize(val);
          setOffset(0);
          clearSelection();
        }}
        hasCustomFilters={hasCustomFilters}
        onResetFilters={handleResetFilters}
      />

      {/* Results Table */}
      <section className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900/70">
        <ConflictBulkBar
          selectedCount={selectedItemsOnPage.length}
          selectedUnacceptedCount={selectedUnacceptedIds.length}
          selectedAcceptedCount={selectedAcceptedIds.length}
          unacceptedCount={unacceptedCount}
          acceptedCount={acceptedCount}
          includeAccepted={includeAccepted}
          busy={triageBusy}
          // Counts shown on the bulk buttons are stale until the list reloads for the current filter.
          filterPending={isFilterPending || loading}
          onAcceptSelected={() => void handleAcceptSelected()}
          onUnacceptSelected={() => void handleUnacceptSelected()}
          onClearSelection={clearSelection}
          onAcceptAllFiltered={() => void handleAcceptAllFiltered()}
          onUnacceptAllFiltered={() => void handleUnacceptAllFiltered()}
        />

        {error ? (
          <div className="flex items-center gap-2 p-6 text-xs text-rose-300">
            <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
            <span>{error}</span>
          </div>
        ) : loading && items.length === 0 ? (
          <div className="flex items-center justify-center gap-2 py-16 text-xs text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
            Loading conflicts...
          </div>
        ) : items.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-2 py-16 text-center">
            <Swords className="h-7 w-7 text-slate-600" />
            <p className="text-sm font-medium text-slate-300">No matching conflicts found</p>
            <p className="text-xs text-slate-500">
              {acceptedCount > 0 && !includeAccepted
                ? `${acceptedCount} accepted conflict(s) hidden — click "Show Accepted (${acceptedCount})" to review them.`
                : "Try broadening your scope, rule, mod, or search filters."}
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-slate-800 bg-slate-950/60 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  <th className="w-9 px-3 py-2.5">
                    <input
                      type="checkbox"
                      aria-label="Select all conflicts on page"
                      checked={allOnPageSelected}
                      onChange={handleToggleSelectAllOnPage}
                      className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-950 text-cyan-500 focus:ring-cyan-500"
                    />
                  </th>
                  <th className="px-3 py-2.5">Key / Category</th>
                  <th className="px-3 py-2.5">Scope &amp; Tier</th>
                  <th className="px-3 py-2.5">Winning Mod</th>
                  <th className="px-3 py-2.5">Overridden</th>
                  <th className="px-3 py-2.5">Why This Won</th>
                  <th className="px-4 py-2.5 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {items.map((c) => (
                  <ConflictRow
                    key={c.conflict_id}
                    conflict={c}
                    selected={selectedIds.has(c.conflict_id)}
                    busy={triageBusy}
                    activePlaysetSlug={activePlaysetSlug}
                    onToggleSelect={handleToggleSelectRow}
                    onToggleAccept={(row) => void handleToggleRowAccept(row)}
                    onOpenReorder={(row, winner, eligibleLosers) =>
                      setReorderTarget({ conflict: row, winner, eligibleLosers })
                    }
                    onSelectConflict={onSelectConflict}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}

        {/* Pagination Footer */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-800 bg-slate-950/60 px-4 py-2.5 text-xs text-slate-400">
          <div className="flex items-center gap-2">
            <span>
              Showing{" "}
              <span className="font-mono text-slate-200">
                {pageStart}–{pageEnd}
              </span>{" "}
              of <span className="font-mono text-slate-200">{total}</span> conflict
              {total === 1 ? "" : "s"}
            </span>
            {loading && <Loader2 className="h-3.5 w-3.5 animate-spin text-cyan-400" />}
          </div>

          <div className="flex items-center gap-2">
            <span className="text-[11px] text-slate-500">
              Page {currentPage} / {totalPages}
            </span>
            <button
              type="button"
              disabled={offset === 0 || loading}
              onClick={() => {
                setOffset((prev) => Math.max(0, prev - pageSize));
                clearSelection();
              }}
              className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs text-slate-200 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
              Prev
            </button>
            <button
              type="button"
              disabled={offset + pageSize >= total || loading}
              onClick={() => {
                setOffset((prev) => prev + pageSize);
                clearSelection();
              }}
              className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs text-slate-200 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
            >
              Next
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </section>

      {reorderTarget && activePlaysetSlug && (
        <ReorderPreviewModal
          conflict={reorderTarget.conflict}
          activePlaysetSlug={activePlaysetSlug}
          winner={reorderTarget.winner}
          eligibleLosers={reorderTarget.eligibleLosers}
          onClose={() => setReorderTarget(null)}
          onApplied={handleReorderApplied}
        />
      )}
    </div>
  );
}
