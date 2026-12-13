import { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  ChevronLeft,
  ChevronRight,
  Filter,
  Loader2,
  RotateCcw,
  Search,
  Swords,
  X,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  ConflictRecordDto,
  ConflictScope,
  ModSummary,
} from "../api/types";

interface ConflictsViewProps {
  mods: ModSummary[];
  modFilter: string | null;
  onModFilterChange: (registryId: string | null) => void;
  onSelectConflict: (conflict: ConflictRecordDto) => void;
  refreshToken?: number;
}

const SCOPE_OPTIONS: { value: ConflictScope | "all"; label: string }[] = [
  { value: "mod_conflict", label: "Mod Conflicts" },
  { value: "vanilla_override", label: "Vanilla Overrides" },
  { value: "vanilla_wins", label: "Vanilla Wins" },
  { value: "additive_merge", label: "Additive Merges" },
  { value: "duplicate_ok", label: "Duplicate OK" },
  { value: "all", label: "All Scopes" },
];

const TIER_OPTIONS: { value: "all" | "file" | "object"; label: string }[] = [
  { value: "all", label: "All Tiers" },
  { value: "file", label: "File (Tier 1)" },
  { value: "object", label: "Object (Tier 2)" },
];

const RULE_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "All Rules" },
  { value: "LOAD_ORDER", label: "LOAD_ORDER" },
  { value: "LIOS", label: "LIOS (Last In)" },
  { value: "FIOS", label: "FIOS (First In)" },
  { value: "REPLACE_PATH", label: "REPLACE_PATH" },
  { value: "LOCA_REPLACE", label: "LOCA_REPLACE" },
  { value: "LOCA_ORDINARY", label: "LOCA_ORDINARY" },
  { value: "MERGE", label: "MERGE" },
  { value: "DUPL", label: "DUPL" },
  { value: "UNKNOWN_DEFAULT", label: "UNKNOWN_DEFAULT" },
];

const COMMON_CATEGORIES = [
  "common/defines",
  "common/scripted_variables",
  "common/traits",
  "common/buildings",
  "common/districts",
  "common/technology",
  "common/traditions",
  "common/edicts",
  "common/policies",
  "common/decisions",
  "common/governments",
  "common/ship_sizes",
  "events",
  "localisation",
  "interface",
  "gfx",
];

const PAGE_SIZE = 50;

function scopeBadge(scope: ConflictScope): { label: string; cls: string } {
  switch (scope) {
    case "mod_conflict":
      return {
        label: "Mod Conflict",
        cls: "border-amber-500/40 bg-amber-500/15 text-amber-300",
      };
    case "vanilla_override":
      return {
        label: "Vanilla Override",
        cls: "border-sky-500/40 bg-sky-500/15 text-sky-300",
      };
    case "vanilla_wins":
      return {
        label: "Vanilla Wins",
        cls: "border-rose-500/40 bg-rose-500/15 text-rose-300",
      };
    case "additive_merge":
      return {
        label: "Additive Merge",
        cls: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
      };
    case "duplicate_ok":
      return {
        label: "Duplicate OK",
        cls: "border-slate-600 bg-slate-800 text-slate-300",
      };
  }
}

function rulePillClass(rule: string): string {
  switch (rule.toUpperCase()) {
    case "LIOS":
    case "LOCA_REPLACE":
      return "border-violet-500/40 bg-violet-500/15 text-violet-300";
    case "FIOS":
    case "LOCA_ORDINARY":
      return "border-cyan-500/40 bg-cyan-500/15 text-cyan-300";
    case "LOAD_ORDER":
      return "border-amber-500/40 bg-amber-500/15 text-amber-300";
    case "REPLACE_PATH":
      return "border-rose-500/40 bg-rose-500/15 text-rose-300";
    case "MERGE":
      return "border-emerald-500/40 bg-emerald-500/15 text-emerald-300";
    default:
      return "border-slate-600 bg-slate-800 text-slate-300";
  }
}

export function ConflictsView({
  mods,
  modFilter,
  onModFilterChange,
  onSelectConflict,
  refreshToken = 0,
}: ConflictsViewProps) {
  const [scope, setScope] = useState<ConflictScope | "all">("mod_conflict");
  const [tier, setTier] = useState<"all" | "file" | "object">("all");
  const [rule, setRule] = useState<string>("");
  const [categoryInput, setCategoryInput] = useState<string>("");
  const [debouncedCategory, setDebouncedCategory] = useState<string>("");
  const [searchInput, setSearchInput] = useState<string>("");
  const [debouncedSearch, setDebouncedSearch] = useState<string>("");
  const [hideIdentical, setHideIdentical] = useState<boolean>(true);
  const [hidePatched, setHidePatched] = useState<boolean>(false);
  const [offset, setOffset] = useState<number>(0);

  const [items, setItems] = useState<ConflictRecordDto[]>([]);
  const [total, setTotal] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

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

  // Reset pagination when modFilter changes externally (e.g. from ModInspectorDrawer)
  useEffect(() => {
    setOffset(0);
  }, [modFilter]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);

    api
      .listConflicts({
        scope,
        tier: tier === "all" ? undefined : tier,
        rule: rule || undefined,
        category: debouncedCategory || undefined,
        mod: modFilter || undefined,
        search: debouncedSearch || undefined,
        hide_identical: hideIdentical,
        hide_patched: hidePatched,
        limit: PAGE_SIZE,
        offset,
      })
      .then((res) => {
        if (!cancelled) {
          setItems(res.items);
          setTotal(res.total);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.detail : "Failed to load conflicts.");
          setItems([]);
          setTotal(0);
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [
    scope,
    tier,
    rule,
    debouncedCategory,
    modFilter,
    debouncedSearch,
    hideIdentical,
    hidePatched,
    offset,
    refreshToken,
  ]);

  const sortedMods = useMemo(
    () => [...mods].sort((a, b) => a.name.localeCompare(b.name)),
    [mods],
  );

  const hasCustomFilters =
    scope !== "mod_conflict" ||
    tier !== "all" ||
    rule !== "" ||
    categoryInput !== "" ||
    searchInput !== "" ||
    modFilter !== null ||
    !hideIdentical ||
    hidePatched;

  const handleResetFilters = () => {
    setScope("mod_conflict");
    setTier("all");
    setRule("");
    setCategoryInput("");
    setDebouncedCategory("");
    setSearchInput("");
    setDebouncedSearch("");
    setHideIdentical(true);
    setHidePatched(false);
    setOffset(0);
    onModFilterChange(null);
  };

  const pageStart = total === 0 ? 0 : offset + 1;
  const pageEnd = Math.min(offset + items.length, total);
  const currentPage = Math.floor(offset / PAGE_SIZE) + 1;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="space-y-4">
      {/* Filter Bar */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs font-semibold text-slate-200">
            <Filter className="h-3.5 w-3.5 text-cyan-400" />
            <span>Conflict Filters</span>
            {modFilter && (
              <span className="inline-flex items-center gap-1 rounded-full border border-cyan-500/40 bg-cyan-500/15 px-2 py-0.5 text-[11px] font-normal text-cyan-200">
                Mod: {mods.find((m) => m.registry_id === modFilter)?.name ?? modFilter}
                <button
                  type="button"
                  onClick={() => onModFilterChange(null)}
                  className="rounded-full p-0.5 hover:bg-cyan-500/20"
                  title="Clear mod filter"
                >
                  <X className="h-3 w-3" />
                </button>
              </span>
            )}
          </div>

          <div className="flex items-center gap-3">
            <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-300 select-none">
              <input
                type="checkbox"
                checked={hideIdentical}
                onChange={(e) => {
                  setHideIdentical(e.target.checked);
                  setOffset(0);
                }}
                className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-950 text-cyan-500 focus:ring-cyan-500"
              />
              Hide Identical
            </label>

            <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-300 select-none">
              <input
                type="checkbox"
                checked={hidePatched}
                onChange={(e) => {
                  setHidePatched(e.target.checked);
                  setOffset(0);
                }}
                className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-950 text-cyan-500 focus:ring-cyan-500"
              />
              Hide Patched
            </label>

            {hasCustomFilters && (
              <button
                type="button"
                onClick={handleResetFilters}
                className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1 text-[11px] text-slate-300 hover:bg-slate-700"
              >
                <RotateCcw className="h-3 w-3" />
                Reset
              </button>
            )}
          </div>
        </div>

        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-6">
          {/* Search */}
          <div className="relative lg:col-span-2">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
            <input
              type="text"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Search object ID, file path, or reason..."
              className="w-full rounded-md border border-slate-700 bg-slate-950 py-1.5 pr-7 pl-8 text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
            />
            {searchInput && (
              <button
                type="button"
                onClick={() => setSearchInput("")}
                className="absolute top-1/2 right-2 -translate-y-1/2 text-slate-500 hover:text-slate-300"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          {/* Scope */}
          <select
            aria-label="Scope"
            value={scope}
            onChange={(e) => {
              setScope(e.target.value as ConflictScope | "all");
              setOffset(0);
            }}
            className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
          >
            {SCOPE_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>

          {/* Tier */}
          <select
            aria-label="Tier"
            value={tier}
            onChange={(e) => {
              setTier(e.target.value as "all" | "file" | "object");
              setOffset(0);
            }}
            className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
          >
            {TIER_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>

          {/* Rule */}
          <select
            aria-label="Rule"
            value={rule}
            onChange={(e) => {
              setRule(e.target.value);
              setOffset(0);
            }}
            className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
          >
            {RULE_OPTIONS.map((opt) => (
              <option key={opt.value || "all"} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>

          {/* Mod */}
          <select
            aria-label="Mod"
            value={modFilter ?? ""}
            onChange={(e) => {
              const val = e.target.value;
              onModFilterChange(val ? val : null);
              setOffset(0);
            }}
            className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
          >
            <option value="">All Mods</option>
            {modFilter && !sortedMods.some((m) => m.registry_id === modFilter) && (
              <option value={modFilter}>{modFilter}</option>
            )}
            {sortedMods.map((m) => (
              <option key={m.registry_id} value={m.registry_id}>
                {m.name}
              </option>
            ))}
          </select>
        </div>

        {/* Category row */}
        <div className="mt-2.5 flex flex-wrap items-center gap-2">
          <div className="relative w-full sm:w-72">
            <input
              type="text"
              list="stellaris-categories"
              value={categoryInput}
              onChange={(e) => setCategoryInput(e.target.value)}
              placeholder="Category prefix (e.g. common/traits, events)..."
              className="w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 pr-7 text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
            />
            {categoryInput && (
              <button
                type="button"
                onClick={() => setCategoryInput("")}
                className="absolute top-1/2 right-2 -translate-y-1/2 text-slate-500 hover:text-slate-300"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
            <datalist id="stellaris-categories">
              {COMMON_CATEGORIES.map((cat) => (
                <option key={cat} value={cat} />
              ))}
            </datalist>
          </div>
          <span className="text-[11px] text-slate-500">
            Click any conflict row to inspect layer provenance and diff text.
          </span>
        </div>
      </section>

      {/* Results Table */}
      <section className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900/70">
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
              Try broadening your scope, rule, or search filters.
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-slate-800 bg-slate-950/60 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  <th className="px-4 py-2.5">Key / Category</th>
                  <th className="px-3 py-2.5">Scope &amp; Tier</th>
                  <th className="px-3 py-2.5">Winning Mod</th>
                  <th className="px-3 py-2.5">Overridden</th>
                  <th className="px-4 py-2.5">Why This Won</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {items.map((c) => {
                  const sBadge = scopeBadge(c.scope);
                  const winner =
                    c.timeline.find((e) => e.layer_index === c.winner_layer) ??
                    c.timeline.find((e) => e.status === "winner");
                  const losers = c.timeline.filter((e) =>
                    c.losing_layers.includes(e.layer_index),
                  );
                  const loserNames = losers.map((l) => l.mod_name);
                  const loserSummary =
                    loserNames.length === 0
                      ? "—"
                      : loserNames.length <= 2
                        ? loserNames.join(", ")
                        : `${loserNames.slice(0, 2).join(", ")} +${loserNames.length - 2} more`;

                  return (
                    <tr
                      key={c.conflict_id}
                      onClick={() => onSelectConflict(c)}
                      className="cursor-pointer transition hover:bg-slate-800/50"
                    >
                      <td className="max-w-xs px-4 py-2.5 align-top">
                        <div className="truncate font-mono font-medium text-slate-100" title={c.key}>
                          {c.key}
                        </div>
                        <div className="mt-0.5 truncate font-mono text-[11px] text-slate-400">
                          {c.category}
                        </div>
                        {c.patched_by && c.patched_by.length > 0 && (
                          <div className="mt-1 flex flex-wrap gap-1">
                            {c.patched_by.map((p) => (
                              <span
                                key={`${p.slug}-${p.entry_id}`}
                                className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${
                                  p.deployed
                                    ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                                    : "border-cyan-500/40 bg-cyan-500/15 text-cyan-300"
                                }`}
                              >
                                Patched ({p.name})
                              </span>
                            ))}
                          </div>
                        )}
                      </td>

                      <td className="whitespace-nowrap px-3 py-2.5 align-top">
                        <div className="flex items-center gap-1.5">
                          <span
                            className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${sBadge.cls}`}
                          >
                            {sBadge.label}
                          </span>
                          <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                            {c.tier}
                          </span>
                        </div>
                      </td>

                      <td className="max-w-[200px] px-3 py-2.5 align-top">
                        <div
                          className="truncate font-medium text-emerald-300"
                          title={winner?.mod_name}
                        >
                          {winner ? winner.mod_name : `Layer ${c.winner_layer}`}
                        </div>
                        {winner && (
                          <div className="mt-0.5 font-mono text-[10px] text-slate-500">
                            {winner.layer_index === 0 ? "Vanilla (L0)" : `L${winner.layer_index}`}
                          </div>
                        )}
                      </td>

                      <td className="max-w-[220px] px-3 py-2.5 align-top">
                        <div
                          className="truncate text-slate-300"
                          title={loserNames.join(", ")}
                        >
                          {loserSummary}
                        </div>
                        {losers.length > 0 && (
                          <div className="mt-0.5 text-[10px] text-slate-500">
                            {losers.length} layer{losers.length === 1 ? "" : "s"}
                          </div>
                        )}
                      </td>

                      <td className="max-w-sm px-4 py-2.5 align-top">
                        <div className="flex items-start gap-2">
                          <span
                            title={c.resolution_reason}
                            className={`shrink-0 rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${rulePillClass(c.rule)}`}
                          >
                            {c.rule}
                          </span>
                          <span
                            className="line-clamp-2 text-[11px] text-slate-400"
                            title={c.resolution_reason}
                          >
                            {c.resolution_reason}
                          </span>
                        </div>
                      </td>
                    </tr>
                  );
                })}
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
              onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_SIZE))}
              className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs text-slate-200 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
              Prev
            </button>
            <button
              type="button"
              disabled={offset + PAGE_SIZE >= total || loading}
              onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
              className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs text-slate-200 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
            >
              Next
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
