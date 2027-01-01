import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  Ban,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  FileWarning,
  Info,
  Loader2,
  Pin,
  PinOff,
  RefreshCw,
  Search,
  Sparkles,
  Wrench,
} from "lucide-react";
import type {
  DisableModResult,
  ErrorLogBaselineMeta,
  ErrorLogCompareMode,
  ErrorLogEntryItem,
  ErrorLogReportResponse,
  ModSummary,
} from "../../api/types";

const ENTRY_RENDER_CAP = 200;
const MESSAGE_TAG_RE = /^\[[^\]]+:\d+\]/;

interface EntryRow<T extends ErrorLogEntryItem> {
  key: string;
  primary: T;
  entries: T[];
  totalOccurrences: number;
  newCount: number;
  hasNew: boolean;
}

function messageTagOrFull(message: string): string {
  const match = MESSAGE_TAG_RE.exec(message);
  return match ? match[0] : message;
}

function buildEntryRows<T extends ErrorLogEntryItem>(
  entries: T[],
  isDeduped: boolean,
  groupScopeOf: (entry: T) => unknown,
): EntryRow<T>[] {
  if (!isDeduped) {
    return entries.map((entry, idx) => ({
      key: `${entry.signature_hash}:${idx}`,
      primary: entry,
      entries: [entry],
      totalOccurrences: entry.occurrences,
      newCount: entry.is_new ? 1 : 0,
      hasNew: entry.is_new,
    }));
  }

  const groups = new Map<string, T[]>();
  for (const entry of entries) {
    const key = JSON.stringify([
      groupScopeOf(entry),
      entry.relpath,
      messageTagOrFull(entry.message),
    ]);
    const bucket = groups.get(key);
    if (bucket) bucket.push(entry);
    else groups.set(key, [entry]);
  }

  const rows: EntryRow<T>[] = [];
  for (const [key, groupEntries] of groups) {
    const primary = groupEntries.find((e) => e.is_new) ?? groupEntries[0];
    let totalOccurrences = 0;
    let newCount = 0;
    for (const e of groupEntries) {
      totalOccurrences += e.occurrences;
      if (e.is_new) newCount += 1;
    }
    rows.push({
      key,
      primary,
      entries: groupEntries,
      totalOccurrences,
      newCount,
      hasNew: newCount > 0,
    });
  }
  return rows;
}

export interface ErrorLogPanelProps {
  report: ErrorLogReportResponse | null;
  loading: boolean;
  error: string | null;
  compareMode: ErrorLogCompareMode;
  onCompareModeChange: (mode: ErrorLogCompareMode) => void;
  pinning: boolean;
  onPinCurrentLog: () => void;
  onClearPin: () => void;
  onRefresh: () => void;
  modNameMap: Map<string, ModSummary>;
  enabledModIds?: Set<string>;
  onInspectMod: (registryId: string) => void;
  onDisableMod?: (registryId: string) => Promise<DisableModResult>;
  showUnchanged: boolean;
  onToggleShowUnchanged: (next: boolean) => void;
  deduped?: boolean;
  onToggleDeduped?: (next: boolean) => void;
  focusedModId: string | null;
  onClearFocusedMod: () => void;
  cameFromBaseline: boolean;
  onBackToBaseline: () => void;
  backLabel?: string;
}

function formatShortTimestamp(isoOrEpoch: string | number | null | undefined): string {
  if (isoOrEpoch == null) return "";
  try {
    const d = typeof isoOrEpoch === "number" ? new Date(isoOrEpoch * 1000) : new Date(isoOrEpoch);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "";
  }
}

function formatBaselineMeta(meta: ErrorLogBaselineMeta | null): string {
  if (!meta) return "";
  const parts: string[] = [];
  const ts = formatShortTimestamp(meta.log_mtime_sec ?? meta.captured_at);
  if (ts) parts.push(ts);
  if (meta.game_version) parts.push(meta.game_version);
  parts.push(`${meta.unique_signatures} sig`);
  return parts.join(" · ");
}

function matchesSearch(
  query: string,
  entry: { relpath: string | null; message: string },
  extra: string[] = [],
): boolean {
  if (!query) return true;
  const hay = `${entry.relpath ?? ""} ${entry.message} ${extra.join(" ")}`.toLowerCase();
  return hay.includes(query);
}

function EntryLocation({ entry }: { entry: { relpath: string | null; first_line: number | null } }) {
  if (!entry.relpath) {
    return <span className="font-mono text-[11px] italic text-slate-500">(no file path)</span>;
  }
  return (
    <span className="font-mono text-[11px] text-cyan-300/90">
      {entry.relpath}
      {entry.first_line != null ? `:${entry.first_line}` : ""}
    </span>
  );
}

export function ErrorLogPanel({
  report,
  loading,
  error,
  compareMode,
  onCompareModeChange,
  pinning,
  onPinCurrentLog,
  onClearPin,
  onRefresh,
  modNameMap,
  enabledModIds,
  onInspectMod,
  onDisableMod,
  showUnchanged,
  onToggleShowUnchanged,
  deduped,
  onToggleDeduped,
  focusedModId,
  onClearFocusedMod,
  cameFromBaseline,
  onBackToBaseline,
  backLabel,
}: ErrorLogPanelProps) {
  const [localDeduped, setLocalDeduped] = useState(true);
  const isDeduped = deduped ?? localDeduped;
  const handleSetDeduped = onToggleDeduped ?? setLocalDeduped;
  const [search, setSearch] = useState("");
  const [expandedMods, setExpandedMods] = useState<Set<string>>(() => new Set());
  const [expandedCaps, setExpandedCaps] = useState<Set<string>>(() => new Set());
  const [expandedRows, setExpandedRows] = useState<Set<string>>(() => new Set());
  const [knockOnOpen, setKnockOnOpen] = useState(false);
  const [overriddenOpen, setOverriddenOpen] = useState(false);
  const [disablingModId, setDisablingModId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const cardRefs = useRef<Map<string, HTMLDivElement>>(new Map());
  const lastKnockOnModeRef = useRef<string | null>(null);

  const effectiveMode = report?.compare_mode ?? (compareMode === "auto" ? "all" : compareMode);
  const lastRunMeta = report?.baselines.last_run ?? null;
  const pinnedMeta = report?.baselines.pinned ?? null;
  const totalActiveUnique =
    (report?.summary.active_new_unique ?? 0) + (report?.summary.active_unchanged_unique ?? 0);
  const totalNoiseLines = report
    ? report.noise_counts.duplicate_object +
      report.noise_counts.descriptor +
      report.noise_counts.empire_designs
    : 0;
  const totalUnchangedCount = report
    ? report.summary.active_unchanged_unique +
      report.summary.knock_on_unchanged_unique +
      report.summary.overridden_unchanged_unique
    : 0;

  // Auto-expand knock-on section when new knock-on errors exist for a newly loaded mode.
  useEffect(() => {
    if (!report) return;
    const key = `${report.playset_slug ?? ""}|${report.compare_mode}|${report.summary.knock_on_new_unique}`;
    if (lastKnockOnModeRef.current === key) return;
    lastKnockOnModeRef.current = key;
    setKnockOnOpen(report.summary.knock_on_new_unique > 0);
  }, [report]);

  // Auto-expand and scroll to focusedModId when jumping from Baseline Health.
  useEffect(() => {
    if (!focusedModId || !report) return;
    setExpandedMods((prev) => {
      if (prev.has(focusedModId)) return prev;
      const next = new Set(prev);
      next.add(focusedModId);
      return next;
    });
    const el = cardRefs.current.get(focusedModId);
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [focusedModId, report]);

  const query = search.trim().toLowerCase();

  const visibleModGroups = useMemo(() => {
    if (!report) return [];
    const result: Array<{
      group: ErrorLogReportResponse["mod_groups"][number];
      entries: ErrorLogEntryItem[];
    }> = [];

    for (const grp of report.mod_groups) {
      const isFocused = focusedModId === grp.registry_id;
      const modAllowed =
        effectiveMode === "all" || grp.new_unique > 0 || showUnchanged || isFocused;
      if (!modAllowed) continue;

      const modSummary = modNameMap.get(grp.registry_id);
      const displayModName = modSummary?.name ?? grp.mod_name;
      const modMatchesSelf = query
        ? `${displayModName} ${grp.registry_id}`.toLowerCase().includes(query)
        : false;

      const entries = grp.entries.filter((e) => {
        if (effectiveMode !== "all" && !showUnchanged && !isFocused && !e.is_new) {
          return false;
        }
        if (effectiveMode !== "all" && !showUnchanged && isFocused && grp.new_unique > 0 && !e.is_new) {
          return false;
        }
        if (!query || modMatchesSelf) return true;
        return matchesSearch(query, e, [displayModName, grp.registry_id]);
      });

      if (entries.length === 0) continue;
      result.push({ group: grp, entries });
    }
    return result;
  }, [report, effectiveMode, showUnchanged, focusedModId, query, modNameMap]);

  const visibleKnockOnEntries = useMemo(() => {
    if (!report) return [];
    return report.knock_on_entries.filter((e) => {
      if (effectiveMode !== "all" && !showUnchanged && !e.is_new) return false;
      return matchesSearch(query, e, [e.is_vanilla_file ? "vanilla" : "unattributed"]);
    });
  }, [report, effectiveMode, showUnchanged, query]);

  const visibleOverriddenEntries = useMemo(() => {
    if (!report) return [];
    return report.overridden_entries.filter((e) => {
      if (effectiveMode !== "all" && !showUnchanged && !e.is_new) return false;
      return matchesSearch(query, e, [
        e.source_mod_name,
        e.source_registry_id,
        e.overridden_by_mod_name,
        e.overridden_by_registry_id,
        e.overridden_object_id ?? "",
      ]);
    });
  }, [report, effectiveMode, showUnchanged, query]);

  const toggleModExpanded = (registryId: string) => {
    setExpandedMods((prev) => {
      const next = new Set(prev);
      if (next.has(registryId)) next.delete(registryId);
      else next.add(registryId);
      return next;
    });
  };

  const toggleCapExpanded = (key: string) => {
    setExpandedCaps((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const toggleRowExpanded = (key: string) => {
    setExpandedRows((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const handleDisable = async (registryId: string) => {
    if (!onDisableMod || disablingModId) return;
    setDisablingModId(registryId);
    setActionError(null);
    try {
      const res = await onDisableMod(registryId);
      if (!res.ok) {
        setActionError(res.error);
      }
    } catch {
      setActionError("Failed to disable mod.");
    } finally {
      setDisablingModId(null);
    }
  };

  const showShortSessionHint =
    effectiveMode === "last_run" &&
    lastRunMeta !== null &&
    totalActiveUnique >= 8 &&
    lastRunMeta.unique_signatures < Math.floor(totalActiveUnique * 0.25);

  const isCleanEmeraldState =
    Boolean(report?.log_available) &&
    effectiveMode !== "all" &&
    report!.summary.active_new_unique === 0 &&
    report!.summary.knock_on_new_unique === 0 &&
    !showUnchanged &&
    focusedModId == null;

  const compareLabel = effectiveMode === "pinned" ? "Pinned Baseline" : "Last Run";

  return (
    <div className="space-y-4">
      {/* Return pill when entered from Baseline Health */}
      {cameFromBaseline && (
        <div className="flex items-center justify-between gap-2">
          <button
            type="button"
            onClick={() => {
              onClearFocusedMod();
              onBackToBaseline();
            }}
            className="inline-flex items-center gap-1.5 rounded-full border border-cyan-500/40 bg-cyan-500/10 px-3 py-1 text-xs font-medium text-cyan-200 transition hover:bg-cyan-500/20"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            {backLabel ?? "Back to Baseline Health"}
          </button>
          {focusedModId && (
            <button
              type="button"
              onClick={onClearFocusedMod}
              className="text-[11px] text-slate-400 hover:text-slate-200"
            >
              Clear focus filter
            </button>
          )}
        </div>
      )}

      {/* Top Control Bar */}
      <div className="space-y-2.5 rounded-lg border border-slate-800 bg-slate-900/60 p-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          {/* Segmented Compare Mode toggle */}
          <div className="flex flex-wrap items-center gap-1 rounded-md border border-slate-800 bg-slate-950/70 p-1">
            <button
              type="button"
              disabled={!lastRunMeta}
              title={
                lastRunMeta
                  ? `Compare against Last Run (${formatBaselineMeta(lastRunMeta)})`
                  : "Apply and launch Stellaris once to capture a Last Run baseline"
              }
              onClick={() => onCompareModeChange("last_run")}
              className={`rounded px-2.5 py-1 text-xs font-medium transition disabled:cursor-not-allowed disabled:opacity-45 ${
                effectiveMode === "last_run"
                  ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                  : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              }`}
            >
              <span>Last Run</span>
              {lastRunMeta && (
                <span className="ml-1.5 font-mono text-[10px] text-slate-300/80">
                  {formatBaselineMeta(lastRunMeta)}
                </span>
              )}
            </button>

            <button
              type="button"
              disabled={!pinnedMeta}
              title={
                pinnedMeta
                  ? `Compare against Pinned Baseline (${formatBaselineMeta(pinnedMeta)})`
                  : "Pin the current error.log to create a known-good baseline"
              }
              onClick={() => onCompareModeChange("pinned")}
              className={`rounded px-2.5 py-1 text-xs font-medium transition disabled:cursor-not-allowed disabled:opacity-45 ${
                effectiveMode === "pinned"
                  ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                  : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              }`}
            >
              <span>Pinned Baseline</span>
              {pinnedMeta && (
                <span className="ml-1.5 font-mono text-[10px] text-slate-300/80">
                  {formatBaselineMeta(pinnedMeta)}
                </span>
              )}
            </button>

            <button
              type="button"
              onClick={() => onCompareModeChange("all")}
              className={`rounded px-2.5 py-1 text-xs font-medium transition ${
                effectiveMode === "all"
                  ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                  : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              }`}
            >
              Show All
            </button>
          </div>

          {/* Pin & Refresh Actions */}
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={!report?.log_available || pinning}
              onClick={onPinCurrentLog}
              className="inline-flex items-center gap-1.5 rounded-md border border-cyan-500/40 bg-cyan-600/20 px-2.5 py-1.5 text-xs font-semibold text-cyan-200 transition hover:bg-cyan-600/30 disabled:cursor-not-allowed disabled:opacity-45"
            >
              {pinning ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Pin className="h-3.5 w-3.5" />}
              {pinnedMeta ? "Update Pin" : "Pin Current Log"}
            </button>

            {pinnedMeta && (
              <button
                type="button"
                disabled={pinning}
                onClick={onClearPin}
                className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs font-medium text-slate-200 transition hover:bg-slate-700 disabled:opacity-45"
              >
                <PinOff className="h-3.5 w-3.5" />
                Clear Pin
              </button>
            )}

            <button
              type="button"
              disabled={loading}
              onClick={onRefresh}
              className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </button>
          </div>
        </div>

        {/* Short-session hint */}
        {showShortSessionHint && (
          <div className="flex items-start gap-2 rounded-md border border-sky-500/30 bg-sky-950/30 px-2.5 py-1.5 text-[11px] text-sky-200">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-sky-400" />
            <span>
              Your Last Run baseline only recorded {lastRunMeta!.unique_signatures} unique errors
              compared to {totalActiveUnique} active errors now (it may be from a short menu
              launch). Consider pinning a full-play session as your Pinned Baseline.
            </span>
          </div>
        )}

        {/* Search & Show Unchanged */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="relative flex-1 min-w-[220px] max-w-md">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
            <input
              aria-label="Filter error log"
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter by mod, file path, or error text…"
              className="w-full rounded-md border border-slate-700 bg-slate-950 py-1 pl-8 pr-2.5 text-xs text-slate-200 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
            />
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center gap-0.5 rounded-md border border-slate-700 bg-slate-950/70 p-0.5">
              <button
                type="button"
                aria-pressed={isDeduped}
                onClick={() => handleSetDeduped(true)}
                className={`rounded px-2 py-0.5 text-[11px] font-medium transition ${
                  isDeduped
                    ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                    : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                }`}
              >
                Deduped
              </button>
              <button
                type="button"
                aria-pressed={!isDeduped}
                onClick={() => handleSetDeduped(false)}
                className={`rounded px-2 py-0.5 text-[11px] font-medium transition ${
                  !isDeduped
                    ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                    : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                }`}
              >
                Raw
              </button>
            </div>

            {effectiveMode !== "all" && (
              <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-slate-700 bg-slate-800/80 px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700">
                <input
                  type="checkbox"
                  checked={showUnchanged}
                  onChange={(e) => onToggleShowUnchanged(e.target.checked)}
                  className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-900 text-cyan-500 focus:ring-cyan-500"
                />
                <span>Show Unchanged ({totalUnchangedCount})</span>
              </label>
            )}

            {report && report.summary.active_fuzzy_matched_unique > 0 && (
              <span className="inline-flex items-center gap-1 rounded-full border border-sky-500/35 bg-sky-500/10 px-2 py-0.5 text-[11px] text-sky-200">
                <Sparkles className="h-3 w-3" />
                {report.summary.active_fuzzy_matched_unique} matched by digits-collapsed fallback
              </span>
            )}

            {report && report.summary.truncated_signatures > 0 && (
              <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/35 bg-amber-500/10 px-2 py-0.5 text-[11px] text-amber-200">
                {report.summary.truncated_signatures} more unique entries omitted (30,000 cap)
              </span>
            )}
          </div>
        </div>
      </div>

      {/* Staleness Warnings Banner */}
      {report && report.staleness_warnings.length > 0 && (
        <div
          role="status"
          className="space-y-1.5 rounded-lg border border-amber-500/40 bg-amber-950/35 px-3.5 py-2.5 text-xs text-amber-200"
        >
          {report.staleness_warnings.map((w, idx) => (
            <div key={`${w.code}:${idx}`} className="flex items-start gap-2">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
              <span>{w.message}</span>
            </div>
          ))}
        </div>
      )}

      {/* Errors */}
      {(error || actionError) && (
        <div
          role="alert"
          className="flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-950/40 px-3 py-2 text-xs text-rose-200"
        >
          <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
          <span>{error ?? actionError}</span>
        </div>
      )}

      {/* Loading State (initial fetch) */}
      {loading && !report ? (
        <div className="flex items-center justify-center gap-2 rounded-lg border border-slate-800 bg-slate-900/40 py-14 text-xs text-slate-400">
          <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
          Loading error.log analysis...
        </div>
      ) : !report ? null : !report.log_available ? (
        <div className="flex flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-slate-700 bg-slate-900/40 py-14 text-center">
          <FileWarning className="h-8 w-8 text-slate-400" />
          <div className="text-sm font-semibold text-slate-200">No error.log found</div>
          <div className="max-w-md text-xs text-slate-400">
            Could not find <code className="text-slate-300">&lt;user_dir&gt;/logs/error.log</code>.
            Launch <span className="italic">Stellaris</span> once to generate a session error log.
          </div>
        </div>
      ) : isCleanEmeraldState ? (
        <div className="flex flex-col items-center justify-center gap-2.5 rounded-lg border border-emerald-500/35 bg-emerald-950/25 py-12 text-center">
          <CheckCircle2 className="h-8 w-8 text-emerald-400" />
          <div className="text-sm font-semibold text-emerald-200">
            No new errors since {compareLabel}
          </div>
          <div className="text-xs text-slate-300">
            {totalUnchangedCount} unchanged baseline error(s) and {totalNoiseLines} noise line(s)
            hidden.
          </div>
          {totalUnchangedCount > 0 && (
            <button
              type="button"
              onClick={() => onToggleShowUnchanged(true)}
              className="mt-1 rounded-md border border-emerald-500/40 bg-emerald-600/20 px-3 py-1 text-xs font-semibold text-emerald-200 hover:bg-emerald-600/30"
            >
              Show Unchanged
            </button>
          )}
        </div>
      ) : (
        <div className="space-y-4">
          {/* Section 1: Active Mod Errors */}
          <section className="space-y-2">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                Active Mod Errors ({visibleModGroups.length} mod
                {visibleModGroups.length === 1 ? "" : "s"})
              </h3>
            </div>

            {visibleModGroups.length === 0 ? (
              <div className="rounded-lg border border-slate-800 bg-slate-900/40 px-4 py-6 text-center text-xs text-slate-400">
                No active mod errors match the current filter.
              </div>
            ) : (
              visibleModGroups.map(({ group, entries }) => {
                const modName = modNameMap.get(group.registry_id)?.name ?? group.mod_name;
                const isExpanded = expandedMods.has(group.registry_id) || focusedModId === group.registry_id;
                const rows = buildEntryRows(entries, isDeduped, () => group.registry_id);
                const capKey = `mod:${group.registry_id}`;
                const showAllRows = expandedCaps.has(capKey);
                const renderedRows = showAllRows ? rows : rows.slice(0, ENTRY_RENDER_CAP);
                const hiddenCount = rows.length - renderedRows.length;
                const canDisable =
                  Boolean(onDisableMod) &&
                  (enabledModIds === undefined || enabledModIds.has(group.registry_id));

                return (
                  <div
                    key={group.registry_id}
                    ref={(el) => {
                      if (el) cardRefs.current.set(group.registry_id, el);
                      else cardRefs.current.delete(group.registry_id);
                    }}
                    className={`rounded-lg border bg-slate-900/60 transition ${
                      focusedModId === group.registry_id
                        ? "border-cyan-500/70 ring-1 ring-cyan-500/30"
                        : "border-slate-800 hover:border-slate-700"
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2.5">
                      <button
                        type="button"
                        onClick={() => toggleModExpanded(group.registry_id)}
                        className="flex min-w-0 flex-1 items-center gap-2 text-left"
                      >
                        {isExpanded ? (
                          <ChevronDown className="h-4 w-4 shrink-0 text-slate-400" />
                        ) : (
                          <ChevronRight className="h-4 w-4 shrink-0 text-slate-400" />
                        )}
                        <span className="font-mono text-[10px] text-slate-500">
                          #{group.load_order}
                        </span>
                        <span className="truncate text-sm font-semibold text-slate-100">
                          {modName}
                        </span>
                        <span
                          className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                            group.new_unique > 0
                              ? "border-amber-500/40 bg-amber-500/15 text-amber-200"
                              : "border-slate-700 bg-slate-800 text-slate-300"
                          }`}
                        >
                          {group.new_unique} new
                        </span>
                        {effectiveMode !== "all" && group.unchanged_unique > 0 && (
                          <span className="text-[11px] text-slate-400">
                            ({group.unchanged_unique} unchanged)
                          </span>
                        )}
                      </button>

                      <div className="flex shrink-0 items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => onInspectMod(group.registry_id)}
                          className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] text-cyan-300 hover:bg-slate-700"
                        >
                          Inspect
                        </button>
                        {canDisable && (
                          <button
                            type="button"
                            disabled={disablingModId !== null}
                            onClick={() => void handleDisable(group.registry_id)}
                            className="inline-flex items-center gap-1 rounded border border-rose-500/35 bg-rose-500/10 px-2 py-0.5 text-[11px] font-medium text-rose-200 hover:bg-rose-500/20 disabled:opacity-50"
                          >
                            {disablingModId === group.registry_id ? (
                              <Loader2 className="h-3 w-3 animate-spin" />
                            ) : (
                              <Ban className="h-3 w-3" />
                            )}
                            Disable
                          </button>
                        )}
                      </div>
                    </div>

                    {isExpanded && (
                      <div className="divide-y divide-slate-800/80 border-t border-slate-800 px-3 py-1">
                        {renderedRows.map((row) => {
                          const rowKey = `mod:${group.registry_id}:${row.key}`;
                          const isGrouped = row.entries.length > 1;
                          const isRowOpen = isGrouped && expandedRows.has(rowKey);
                          const innerCapKey = `cap:${rowKey}`;
                          const showAllInner = expandedCaps.has(innerCapKey);
                          const renderedInner = showAllInner
                            ? row.entries
                            : row.entries.slice(0, ENTRY_RENDER_CAP);
                          const hiddenInner = row.entries.length - renderedInner.length;

                          return (
                            <div key={rowKey} className="space-y-1 py-2">
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <EntryLocation entry={row.primary} />
                                  {showUnchanged && effectiveMode !== "all" && row.hasNew && (
                                    <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-200">
                                      New
                                    </span>
                                  )}
                                  {row.primary.matched_via_fuzzy && (
                                    <span className="rounded border border-sky-500/35 bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-medium text-sky-200">
                                      Fuzzy
                                    </span>
                                  )}
                                  {isGrouped && (
                                    <button
                                      type="button"
                                      aria-expanded={isRowOpen}
                                      onClick={() => toggleRowExpanded(rowKey)}
                                      className="inline-flex items-center gap-1 rounded-full border border-slate-700 bg-slate-800 px-2 py-0.5 text-[10px] font-medium text-slate-200 hover:bg-slate-700"
                                    >
                                      {isRowOpen ? (
                                        <ChevronDown className="h-3 w-3 text-slate-400" />
                                      ) : (
                                        <ChevronRight className="h-3 w-3 text-slate-400" />
                                      )}
                                      {effectiveMode !== "all" && row.newCount > 0
                                        ? `${row.entries.length} similar, ${row.newCount} new`
                                        : `${row.entries.length} similar`}
                                    </button>
                                  )}
                                </div>
                                <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                                  ×{row.totalOccurrences}
                                </span>
                              </div>
                              <pre className="whitespace-pre-wrap break-words font-mono text-[11px] leading-relaxed text-slate-200">
                                {row.primary.message}
                              </pre>
                              {isRowOpen && (
                                <div className="ml-3 mt-1.5 divide-y divide-slate-800/60 border-l border-slate-700/80 pl-3">
                                  {renderedInner.map((entry, idx) => (
                                    <div key={`${entry.signature_hash}:${idx}`} className="space-y-1 py-1.5">
                                      <div className="flex flex-wrap items-center justify-between gap-2">
                                        <div className="flex flex-wrap items-center gap-1.5">
                                          <EntryLocation entry={entry} />
                                          {showUnchanged && effectiveMode !== "all" && entry.is_new && (
                                            <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-200">
                                              New
                                            </span>
                                          )}
                                          {entry.matched_via_fuzzy && (
                                            <span className="rounded border border-sky-500/35 bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-medium text-sky-200">
                                              Fuzzy
                                            </span>
                                          )}
                                        </div>
                                        <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                                          ×{entry.occurrences}
                                        </span>
                                      </div>
                                      <pre className="whitespace-pre-wrap break-words font-mono text-[11px] leading-relaxed text-slate-300">
                                        {entry.message}
                                      </pre>
                                    </div>
                                  ))}
                                  {hiddenInner > 0 && (
                                    <div className="py-1.5 text-center">
                                      <button
                                        type="button"
                                        onClick={() => toggleCapExpanded(innerCapKey)}
                                        className="text-xs font-medium text-cyan-300 hover:underline"
                                      >
                                        Show all {row.entries.length} entries
                                      </button>
                                    </div>
                                  )}
                                </div>
                              )}
                            </div>
                          );
                        })}
                        {hiddenCount > 0 && (
                          <div className="py-2 text-center">
                            <button
                              type="button"
                              onClick={() => toggleCapExpanded(capKey)}
                              className="text-xs font-medium text-cyan-300 hover:underline"
                            >
                              {isDeduped
                                ? `Show all ${rows.length} rows`
                                : `Show all ${rows.length} entries`}
                            </button>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </section>

          {/* Section 2: Vanilla / Unattributed Knock-On Errors */}
          <section className="rounded-lg border border-slate-800 bg-slate-900/50">
            <button
              type="button"
              onClick={() => setKnockOnOpen((prev) => !prev)}
              className="flex w-full items-center justify-between gap-2 px-3 py-2.5 text-left"
            >
              <div className="flex items-center gap-2">
                {knockOnOpen ? (
                  <ChevronDown className="h-4 w-4 text-slate-400" />
                ) : (
                  <ChevronRight className="h-4 w-4 text-slate-400" />
                )}
                <span className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                  Vanilla / Unattributed Knock-On Errors
                </span>
                <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                  {visibleKnockOnEntries.length}
                </span>
              </div>
            </button>

            {knockOnOpen && (
              <div className="divide-y divide-slate-800/80 border-t border-slate-800 px-3 py-1">
                {visibleKnockOnEntries.length === 0 ? (
                  <div className="py-4 text-center text-xs text-slate-500">
                    No vanilla or unattributed knock-on errors.
                  </div>
                ) : (() => {
                  const knockOnRows = buildEntryRows(visibleKnockOnEntries, isDeduped, () => "");
                  const renderedKnockOnRows = expandedCaps.has("knock_on")
                    ? knockOnRows
                    : knockOnRows.slice(0, ENTRY_RENDER_CAP);
                  return (
                    <>
                      {renderedKnockOnRows.map((row) => {
                        const rowKey = `knock_on:${row.key}`;
                        const isGrouped = row.entries.length > 1;
                        const isRowOpen = isGrouped && expandedRows.has(rowKey);
                        const innerCapKey = `cap:${rowKey}`;
                        const showAllInner = expandedCaps.has(innerCapKey);
                        const renderedInner = showAllInner
                          ? row.entries
                          : row.entries.slice(0, ENTRY_RENDER_CAP);
                        const hiddenInner = row.entries.length - renderedInner.length;

                        return (
                          <div key={rowKey} className="space-y-1 py-2">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <EntryLocation entry={row.primary} />
                                {row.primary.is_vanilla_file && (
                                  <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                                    Vanilla
                                  </span>
                                )}
                                {showUnchanged && effectiveMode !== "all" && row.hasNew && (
                                  <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-200">
                                    New
                                  </span>
                                )}
                                {row.primary.matched_via_fuzzy && (
                                  <span className="rounded border border-sky-500/35 bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-medium text-sky-200">
                                    Fuzzy
                                  </span>
                                )}
                                {isGrouped && (
                                  <button
                                    type="button"
                                    aria-expanded={isRowOpen}
                                    onClick={() => toggleRowExpanded(rowKey)}
                                    className="inline-flex items-center gap-1 rounded-full border border-slate-700 bg-slate-800 px-2 py-0.5 text-[10px] font-medium text-slate-200 hover:bg-slate-700"
                                  >
                                    {isRowOpen ? (
                                      <ChevronDown className="h-3 w-3 text-slate-400" />
                                    ) : (
                                      <ChevronRight className="h-3 w-3 text-slate-400" />
                                    )}
                                    {effectiveMode !== "all" && row.newCount > 0
                                      ? `${row.entries.length} similar, ${row.newCount} new`
                                      : `${row.entries.length} similar`}
                                  </button>
                                )}
                              </div>
                              <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                                ×{row.totalOccurrences}
                              </span>
                            </div>
                            <pre className="whitespace-pre-wrap break-words font-mono text-[11px] leading-relaxed text-slate-200">
                              {row.primary.message}
                            </pre>
                            {isRowOpen && (
                              <div className="ml-3 mt-1.5 divide-y divide-slate-800/60 border-l border-slate-700/80 pl-3">
                                {renderedInner.map((entry, idx) => (
                                  <div key={`${entry.signature_hash}:${idx}`} className="space-y-1 py-1.5">
                                    <div className="flex flex-wrap items-center justify-between gap-2">
                                      <div className="flex flex-wrap items-center gap-1.5">
                                        <EntryLocation entry={entry} />
                                        {showUnchanged && effectiveMode !== "all" && entry.is_new && (
                                          <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-200">
                                            New
                                          </span>
                                        )}
                                        {entry.matched_via_fuzzy && (
                                          <span className="rounded border border-sky-500/35 bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-medium text-sky-200">
                                            Fuzzy
                                          </span>
                                        )}
                                      </div>
                                      <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                                        ×{entry.occurrences}
                                      </span>
                                    </div>
                                    <pre className="whitespace-pre-wrap break-words font-mono text-[11px] leading-relaxed text-slate-300">
                                      {entry.message}
                                    </pre>
                                  </div>
                                ))}
                                {hiddenInner > 0 && (
                                  <div className="py-1.5 text-center">
                                    <button
                                      type="button"
                                      onClick={() => toggleCapExpanded(innerCapKey)}
                                      className="text-xs font-medium text-cyan-300 hover:underline"
                                    >
                                      Show all {row.entries.length} entries
                                    </button>
                                  </div>
                                )}
                              </div>
                            )}
                          </div>
                        );
                      })}
                      {!expandedCaps.has("knock_on") && knockOnRows.length > ENTRY_RENDER_CAP && (
                        <div className="py-2 text-center">
                          <button
                            type="button"
                            onClick={() => toggleCapExpanded("knock_on")}
                            className="text-xs font-medium text-cyan-300 hover:underline"
                          >
                            {isDeduped
                              ? `Show all ${knockOnRows.length} rows`
                              : `Show all ${knockOnRows.length} entries`}
                          </button>
                        </div>
                      )}
                    </>
                  );
                })()}
              </div>
            )}
          </section>

          {/* Section 3: Already Overridden by Winning Mod / Patch (collapsed by default) */}
          <section className="rounded-lg border border-slate-800 bg-slate-900/50">
            <button
              type="button"
              onClick={() => setOverriddenOpen((prev) => !prev)}
              className="flex w-full items-center justify-between gap-2 px-3 py-2.5 text-left"
            >
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  {overriddenOpen ? (
                    <ChevronDown className="h-4 w-4 shrink-0 text-slate-400" />
                  ) : (
                    <ChevronRight className="h-4 w-4 shrink-0 text-slate-400" />
                  )}
                  <span className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                    Already Overridden by Winning Mod / Patch
                  </span>
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                    {visibleOverriddenEntries.length}
                  </span>
                </div>
                <div className="ml-6 mt-0.5 text-[11px] text-slate-400">
                  Parse-time errors logged while reading files or blocks already replaced by a
                  winning mod or patch
                </div>
              </div>
            </button>

            {overriddenOpen && (
              <div className="divide-y divide-slate-800/80 border-t border-slate-800 px-3 py-1">
                {visibleOverriddenEntries.length === 0 ? (
                  <div className="py-4 text-center text-xs text-slate-500">
                    No overridden parse-time errors.
                  </div>
                ) : (() => {
                  const overriddenRows = buildEntryRows(
                    visibleOverriddenEntries,
                    isDeduped,
                    (e) => [e.source_registry_id, e.overridden_by_registry_id],
                  );
                  const renderedOverriddenRows = expandedCaps.has("overridden")
                    ? overriddenRows
                    : overriddenRows.slice(0, ENTRY_RENDER_CAP);
                  return (
                    <>
                      {renderedOverriddenRows.map((row) => {
                        const rowKey = `overridden:${row.key}`;
                        const isGrouped = row.entries.length > 1;
                        const isRowOpen = isGrouped && expandedRows.has(rowKey);
                        const innerCapKey = `cap:${rowKey}`;
                        const showAllInner = expandedCaps.has(innerCapKey);
                        const renderedInner = showAllInner
                          ? row.entries
                          : row.entries.slice(0, ENTRY_RENDER_CAP);
                        const hiddenInner = row.entries.length - renderedInner.length;

                        return (
                          <div key={rowKey} className="space-y-1 py-2">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <EntryLocation entry={row.primary} />
                                <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                                  Source:{" "}
                                  {modNameMap.get(row.primary.source_registry_id)?.name ??
                                    row.primary.source_mod_name}
                                </span>
                                <span className="inline-flex items-center gap-1 rounded border border-emerald-500/35 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] text-emerald-200">
                                  <Wrench className="h-3 w-3" />
                                  Overridden by{" "}
                                  {modNameMap.get(row.primary.overridden_by_registry_id)?.name ??
                                    row.primary.overridden_by_mod_name}
                                </span>
                                {row.primary.override_reason === "tier2_object" &&
                                  row.primary.overridden_object_id && (
                                    <span className="rounded border border-slate-700 bg-slate-950 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                                      {row.primary.overridden_object_id}
                                    </span>
                                  )}
                                {showUnchanged && effectiveMode !== "all" && row.hasNew && (
                                  <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-200">
                                    New
                                  </span>
                                )}
                                {row.primary.matched_via_fuzzy && (
                                  <span className="rounded border border-sky-500/35 bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-medium text-sky-200">
                                    Fuzzy
                                  </span>
                                )}
                                {isGrouped && (
                                  <button
                                    type="button"
                                    aria-expanded={isRowOpen}
                                    onClick={() => toggleRowExpanded(rowKey)}
                                    className="inline-flex items-center gap-1 rounded-full border border-slate-700 bg-slate-800 px-2 py-0.5 text-[10px] font-medium text-slate-200 hover:bg-slate-700"
                                  >
                                    {isRowOpen ? (
                                      <ChevronDown className="h-3 w-3 text-slate-400" />
                                    ) : (
                                      <ChevronRight className="h-3 w-3 text-slate-400" />
                                    )}
                                    {effectiveMode !== "all" && row.newCount > 0
                                      ? `${row.entries.length} similar, ${row.newCount} new`
                                      : `${row.entries.length} similar`}
                                  </button>
                                )}
                              </div>
                              <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                                ×{row.totalOccurrences}
                              </span>
                            </div>
                            <pre className="whitespace-pre-wrap break-words font-mono text-[11px] leading-relaxed text-slate-200">
                              {row.primary.message}
                            </pre>
                            {isRowOpen && (
                              <div className="ml-3 mt-1.5 divide-y divide-slate-800/60 border-l border-slate-700/80 pl-3">
                                {renderedInner.map((entry, idx) => (
                                  <div
                                    key={`${entry.signature_hash}:${entry.overridden_by_registry_id}:${entry.overridden_object_id ?? ""}:${idx}`}
                                    className="space-y-1 py-1.5"
                                  >
                                    <div className="flex flex-wrap items-center justify-between gap-2">
                                      <div className="flex flex-wrap items-center gap-1.5">
                                        <EntryLocation entry={entry} />
                                        {entry.override_reason === "tier2_object" &&
                                          entry.overridden_object_id && (
                                            <span className="rounded border border-slate-700 bg-slate-950 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                                              {entry.overridden_object_id}
                                            </span>
                                          )}
                                        {showUnchanged && effectiveMode !== "all" && entry.is_new && (
                                          <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-200">
                                            New
                                          </span>
                                        )}
                                        {entry.matched_via_fuzzy && (
                                          <span className="rounded border border-sky-500/35 bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-medium text-sky-200">
                                            Fuzzy
                                          </span>
                                        )}
                                      </div>
                                      <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                                        ×{entry.occurrences}
                                      </span>
                                    </div>
                                    <pre className="whitespace-pre-wrap break-words font-mono text-[11px] leading-relaxed text-slate-300">
                                      {entry.message}
                                    </pre>
                                  </div>
                                ))}
                                {hiddenInner > 0 && (
                                  <div className="py-1.5 text-center">
                                    <button
                                      type="button"
                                      onClick={() => toggleCapExpanded(innerCapKey)}
                                      className="text-xs font-medium text-cyan-300 hover:underline"
                                    >
                                      Show all {row.entries.length} entries
                                    </button>
                                  </div>
                                )}
                              </div>
                            )}
                          </div>
                        );
                      })}
                      {!expandedCaps.has("overridden") &&
                        overriddenRows.length > ENTRY_RENDER_CAP && (
                          <div className="py-2 text-center">
                            <button
                              type="button"
                              onClick={() => toggleCapExpanded("overridden")}
                              className="text-xs font-medium text-cyan-300 hover:underline"
                            >
                              {isDeduped
                                ? `Show all ${overriddenRows.length} rows`
                                : `Show all ${overriddenRows.length} entries`}
                            </button>
                          </div>
                        )}
                    </>
                  );
                })()}
              </div>
            )}
          </section>
        </div>
      )}

      {/* Footer Meta Bar */}
      {report && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-[11px] text-slate-400">
          <div className="flex flex-wrap items-center gap-3">
            {report.error_log_mtime != null && (
              <span>error.log modified: {formatShortTimestamp(report.error_log_mtime)}</span>
            )}
            {report.session_game_version && (
              <span>Version: {report.session_game_version}</span>
            )}
          </div>
          <div>
            Filtered noise: {report.noise_counts.duplicate_object} duplicate-object notices,{" "}
            {report.noise_counts.descriptor} descriptor lines,{" "}
            {report.noise_counts.empire_designs} saved empire designs
          </div>
        </div>
      )}
    </div>
  );
}
