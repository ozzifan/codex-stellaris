import { Eye, EyeOff, Filter, RotateCcw, Search, X } from "lucide-react";
import type { CategoryCountDto, ConflictScope, ModSummary } from "../../api/types";

export const SCOPE_OPTIONS: { value: ConflictScope | "all"; label: string }[] = [
  { value: "mod_conflict", label: "Mod Conflicts" },
  { value: "vanilla_override", label: "Vanilla Overrides" },
  { value: "vanilla_wins", label: "Vanilla Wins" },
  { value: "additive_merge", label: "Additive Merges" },
  { value: "duplicate_ok", label: "Duplicate OK" },
  { value: "all", label: "All Scopes" },
];

export const TIER_OPTIONS: { value: "all" | "file" | "object"; label: string }[] = [
  { value: "all", label: "All Tiers" },
  { value: "file", label: "File (Tier 1)" },
  { value: "object", label: "Object (Tier 2)" },
];

export const RULE_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "All Rules" },
  { value: "LOAD_ORDER", label: "LOAD_ORDER" },
  { value: "LIOS", label: "LIOS (Last In)" },
  { value: "FIOS", label: "FIOS (First In)" },
  { value: "FIOS_TRUNCATE", label: "FIOS_TRUNCATE (Truncating)" },
  { value: "REPLACE_PATH", label: "REPLACE_PATH" },
  { value: "LOCA_REPLACE", label: "LOCA_REPLACE" },
  { value: "LOCA_ORDINARY", label: "LOCA_ORDINARY" },
  { value: "MERGE", label: "MERGE" },
  { value: "DUPL", label: "DUPL" },
  { value: "UNKNOWN_DEFAULT", label: "UNKNOWN_DEFAULT" },
];

export const EXPECTED_HINT =
  "The winning mod lists every mod it overrides here as a dependency, so the override is probably intended. " +
  "This is a hint, not a check: the winning version can still leave out content from the other mod.";

export const PAGE_SIZE_OPTIONS = [25, 50, 100] as const;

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

interface ConflictFilterBarProps {
  mods: ModSummary[];
  sortedMods: ModSummary[];
  modFilter: string | null;
  onClearModFilter: () => void;
  scope: ConflictScope | "all";
  onScopeChange: (val: ConflictScope | "all") => void;
  tier: "all" | "file" | "object";
  onTierChange: (val: "all" | "file" | "object") => void;
  rule: string;
  onRuleChange: (val: string) => void;
  winnerMod: string;
  onWinnerModChange: (val: string) => void;
  loserMod: string;
  onLoserModChange: (val: string) => void;
  searchInput: string;
  onSearchInputChange: (val: string) => void;
  onClearSearch: () => void;
  categoryInput: string;
  onCategoryInputChange: (val: string) => void;
  onSelectCategoryChip: (cat: string) => void;
  categoryCounts: CategoryCountDto[];
  hideIdentical: boolean;
  onHideIdenticalChange: (val: boolean) => void;
  hidePatched: boolean;
  onHidePatchedChange: (val: boolean) => void;
  expectedOnly: boolean;
  onExpectedOnlyChange: (val: boolean) => void;
  includeAccepted: boolean;
  onIncludeAcceptedChange: (val: boolean) => void;
  acceptedCount: number;
  pageSize: number;
  onPageSizeChange: (val: number) => void;
  hasCustomFilters: boolean;
  onResetFilters: () => void;
}

export function ConflictFilterBar({
  mods,
  sortedMods,
  modFilter,
  onClearModFilter,
  scope,
  onScopeChange,
  tier,
  onTierChange,
  rule,
  onRuleChange,
  winnerMod,
  onWinnerModChange,
  loserMod,
  onLoserModChange,
  searchInput,
  onSearchInputChange,
  onClearSearch,
  categoryInput,
  onCategoryInputChange,
  onSelectCategoryChip,
  categoryCounts,
  hideIdentical,
  onHideIdenticalChange,
  hidePatched,
  onHidePatchedChange,
  expectedOnly,
  onExpectedOnlyChange,
  includeAccepted,
  onIncludeAcceptedChange,
  acceptedCount,
  pageSize,
  onPageSizeChange,
  hasCustomFilters,
  onResetFilters,
}: ConflictFilterBarProps) {
  const normalizedCat = categoryInput.trim().toLowerCase();

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 text-xs font-semibold text-slate-200">
          <Filter className="h-3.5 w-3.5 text-cyan-400" />
          <span>Conflict Filters</span>
          {modFilter && (
            <span className="inline-flex items-center gap-1 rounded-full border border-cyan-500/40 bg-cyan-500/15 px-2 py-0.5 text-[11px] font-normal text-cyan-200">
              Mod: {mods.find((m) => m.registry_id === modFilter)?.name ?? modFilter}
              <button
                type="button"
                onClick={onClearModFilter}
                className="rounded-full p-0.5 hover:bg-cyan-500/20"
                title="Clear mod filter"
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-300 select-none">
            <input
              type="checkbox"
              checked={hideIdentical}
              onChange={(e) => onHideIdenticalChange(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-950 text-cyan-500 focus:ring-cyan-500"
            />
            Hide Identical
          </label>

          <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-300 select-none">
            <input
              type="checkbox"
              checked={hidePatched}
              onChange={(e) => onHidePatchedChange(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-950 text-cyan-500 focus:ring-cyan-500"
            />
            Hide Patched
          </label>

          <label
            title={EXPECTED_HINT}
            className="flex cursor-pointer items-center gap-2 text-xs text-slate-300 select-none"
          >
            <input
              type="checkbox"
              checked={expectedOnly}
              onChange={(e) => onExpectedOnlyChange(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-950 text-cyan-500 focus:ring-cyan-500"
            />
            Expected Only
          </label>

          <button
            type="button"
            aria-pressed={includeAccepted}
            onClick={() => onIncludeAcceptedChange(!includeAccepted)}
            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium transition ${
              includeAccepted
                ? "border-emerald-500/50 bg-emerald-500/20 text-emerald-200"
                : "border-slate-700 bg-slate-800/80 text-slate-300 hover:bg-slate-700"
            }`}
          >
            {includeAccepted ? (
              <Eye className="h-3 w-3 text-emerald-300" />
            ) : (
              <EyeOff className="h-3 w-3 text-slate-400" />
            )}
            <span>Show Accepted ({acceptedCount})</span>
          </button>

          <select
            aria-label="Page Size"
            value={pageSize}
            onChange={(e) => onPageSizeChange(Number(e.target.value))}
            className="rounded-md border border-slate-700 bg-slate-950 px-2 py-1 text-[11px] text-slate-200 focus:border-cyan-500 focus:outline-none"
          >
            {PAGE_SIZE_OPTIONS.map((sz) => (
              <option key={sz} value={sz}>
                {sz} / page
              </option>
            ))}
          </select>

          {hasCustomFilters && (
            <button
              type="button"
              onClick={onResetFilters}
              className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1 text-[11px] text-slate-300 hover:bg-slate-700"
            >
              <RotateCcw className="h-3 w-3" />
              Reset
            </button>
          )}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-7">
        {/* Search */}
        <div className="relative lg:col-span-2">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
          <input
            aria-label="Search conflicts"
            type="text"
            value={searchInput}
            onChange={(e) => onSearchInputChange(e.target.value)}
            placeholder="Search object ID, file path, mod name, or reason..."
            className="w-full rounded-md border border-slate-700 bg-slate-950 py-1.5 pr-7 pl-8 text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
          />
          {searchInput && (
            <button
              type="button"
              onClick={onClearSearch}
              className="absolute top-1/2 right-2 -translate-y-1/2 text-slate-500 hover:text-slate-300"
              aria-label="Clear search"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        {/* Scope */}
        <select
          aria-label="Scope"
          value={scope}
          onChange={(e) => onScopeChange(e.target.value as ConflictScope | "all")}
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
          onChange={(e) => onTierChange(e.target.value as "all" | "file" | "object")}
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
          onChange={(e) => onRuleChange(e.target.value)}
          className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
        >
          {RULE_OPTIONS.map((opt) => (
            <option key={opt.value || "all"} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>

        {/* Winning Mod */}
        <select
          aria-label="Winning Mod"
          value={winnerMod}
          onChange={(e) => onWinnerModChange(e.target.value)}
          className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
        >
          <option value="">All Winners</option>
          <option value="vanilla">Vanilla</option>
          {sortedMods.map((m) => (
            <option key={m.registry_id} value={m.registry_id}>
              {m.name}
            </option>
          ))}
        </select>

        {/* Overridden Mod */}
        <select
          aria-label="Overridden Mod"
          value={loserMod}
          onChange={(e) => onLoserModChange(e.target.value)}
          className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
        >
          <option value="">All Overridden</option>
          <option value="vanilla">Vanilla</option>
          {sortedMods.map((m) => (
            <option key={m.registry_id} value={m.registry_id}>
              {m.name}
            </option>
          ))}
        </select>
      </div>

      {/* Category row + Category Chips */}
      <div className="mt-2.5 flex flex-wrap items-center gap-2">
        <div className="relative w-full sm:w-72">
          <input
            aria-label="Category prefix"
            type="text"
            list="stellaris-categories"
            value={categoryInput}
            onChange={(e) => onCategoryInputChange(e.target.value)}
            placeholder="Category prefix (e.g. common/traits, events)..."
            className="w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 pr-7 text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
          />
          {categoryInput && (
            <button
              type="button"
              onClick={() => onSelectCategoryChip("")}
              className="absolute top-1/2 right-2 -translate-y-1/2 text-slate-500 hover:text-slate-300"
              aria-label="Clear category"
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

        {categoryCounts.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5">
            {categoryCounts.map((chip) => {
              const active = normalizedCat === chip.category.toLowerCase();
              return (
                <button
                  key={chip.category}
                  type="button"
                  aria-pressed={active}
                  onClick={() => onSelectCategoryChip(active ? "" : chip.category)}
                  className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 font-mono text-[11px] transition ${
                    active
                      ? "border-cyan-400/60 bg-cyan-500/20 text-cyan-200"
                      : "border-slate-700/80 bg-slate-950/70 text-slate-300 hover:border-slate-600 hover:text-slate-100"
                  }`}
                >
                  <span>
                    {chip.category} ({chip.count})
                  </span>
                </button>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}
