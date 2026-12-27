import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  ChevronDown,
  ChevronRight,
  Code2,
  Eye,
  EyeOff,
  Info,
  Loader2,
  Play,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldCheck,
  Swords,
  Wrench,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  ScriptImpactFindingDto,
  ScriptImpactKind,
  ScriptImpactReportDto,
  Severity,
} from "../api/types";

interface ScriptImpactPanelProps {
  activePlaysetSlug?: string | null;
  /** Changes when a re-index has dropped the cached report. */
  refreshToken?: number;
  onInspectMod: (registryId: string) => void;
  onJumpToConflicts: (registryId?: string) => void;
}

const SEVERITY_OPTIONS: { value: Severity | "all"; label: string }[] = [
  { value: "all", label: "All" },
  { value: "error", label: "Errors" },
  { value: "warning", label: "Warnings" },
  { value: "info", label: "Info" },
];

function severityBadge(severity: Severity): { label: string; cls: string } {
  switch (severity) {
    case "error":
      return {
        label: "Error",
        cls: "border-rose-500/40 bg-rose-500/15 text-rose-300",
      };
    case "warning":
      return {
        label: "Warning",
        cls: "border-amber-500/40 bg-amber-500/15 text-amber-300",
      };
    case "info":
      return {
        label: "Info",
        cls: "border-sky-500/40 bg-sky-500/15 text-sky-300",
      };
  }
}

function kindBadge(kind: ScriptImpactKind): { label: string; cls: string } {
  switch (kind) {
    case "missing_reference":
      return {
        label: "Missing Ref",
        cls: "border-rose-500/30 bg-rose-950/50 text-rose-200",
      };
    case "broken_reference":
      return {
        label: "Broken Self-Ref",
        cls: "border-orange-500/30 bg-orange-950/50 text-orange-200",
      };
    case "dropped_producer":
      return {
        label: "Dropped Flag/Var",
        cls: "border-amber-500/30 bg-amber-950/50 text-amber-200",
      };
    case "overridden_dependency":
      return {
        label: "Overridden Dep",
        cls: "border-sky-500/30 bg-sky-950/50 text-sky-200",
      };
  }
}

export function ScriptImpactPanel({
  activePlaysetSlug,
  refreshToken = 0,
  onInspectMod,
  onJumpToConflicts,
}: ScriptImpactPanelProps) {
  const [report, setReport] = useState<ScriptImpactReportDto | null>(null);
  const [loading, setLoading] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [severityFilter, setSeverityFilter] = useState<Severity | "all">("all");
  const [affectedModFilter, setAffectedModFilter] = useState<string>("all");
  const [winningModFilter, setWinningModFilter] = useState<string>("all");
  const [searchText, setSearchText] = useState("");
  const [overrideSummaryOpen, setOverrideSummaryOpen] = useState(true);
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({});
  const [showIgnored, setShowIgnored] = useState(false);
  const showIgnoredRef = useRef(false);
  const activePlaysetSlugRef = useRef(activePlaysetSlug);
  const loadSeqRef = useRef(0);
  const scanSeqRef = useRef(0);
  const reportEpochRef = useRef(0);
  const [ignoringId, setIgnoringId] = useState<string | null>(null);

  useEffect(() => {
    activePlaysetSlugRef.current = activePlaysetSlug;
  }, [activePlaysetSlug]);

  /** Show a new report and drop mod filters it has no findings for. */
  const showReport = useCallback((data: ScriptImpactReportDto) => {
    setReport(data);
    setAffectedModFilter((prev) =>
      data.findings.some((f) => f.affected_registry_id === prev) ? prev : "all",
    );
    setWinningModFilter((prev) =>
      data.findings.some((f) => f.winning_registry_id === prev) ? prev : "all",
    );
  }, []);

  const loadCached = useCallback(async (includeIgnored = false) => {
    const loadSeq = ++loadSeqRef.current;
    const epoch = ++reportEpochRef.current;
    setLoading(true);
    setError(null);
    try {
      const data = includeIgnored
        ? await api.fetchScriptImpact(true)
        : await api.fetchScriptImpact();
      if (loadSeq === loadSeqRef.current && epoch === reportEpochRef.current) {
        showReport(data);
      }
    } catch (err) {
      if (loadSeq === loadSeqRef.current && epoch === reportEpochRef.current) {
        setReport(null);
        setError(err instanceof ApiError ? err.detail : "Failed to load script impact report.");
      }
    } finally {
      if (loadSeq === loadSeqRef.current) {
        setLoading(false);
      }
    }
  }, [showReport]);

  useEffect(() => {
    // Invalidate any in-flight scan of a previous playset or a previous index
    scanSeqRef.current += 1;
    setScanning(false);
    void loadCached(showIgnoredRef.current);
  }, [loadCached, activePlaysetSlug, refreshToken]);

  const handleToggleShowIgnored = () => {
    const next = !showIgnoredRef.current;
    showIgnoredRef.current = next;
    setShowIgnored(next);
    void loadCached(next);
  };

  const handleScan = async () => {
    const scanSeq = ++scanSeqRef.current;
    const scanSlug = activePlaysetSlugRef.current;
    const requestedIncludeIgnored = showIgnoredRef.current;
    setScanning(true);
    setError(null);
    try {
      const data = requestedIncludeIgnored
        ? await api.scanScriptImpact(true)
        : await api.scanScriptImpact();
      if (scanSeq === scanSeqRef.current && activePlaysetSlugRef.current === scanSlug) {
        reportEpochRef.current += 1;
        setExpandedIds({});
        if (showIgnoredRef.current === requestedIncludeIgnored) {
          showReport(data);
        } else {
          await loadCached(showIgnoredRef.current);
        }
      }
    } catch (err) {
      if (scanSeq === scanSeqRef.current && activePlaysetSlugRef.current === scanSlug) {
        setError(err instanceof ApiError ? err.detail : "Failed to scan script impact.");
      }
    } finally {
      if (scanSeq === scanSeqRef.current) {
        setScanning(false);
      }
    }
  };

  const handleToggleIgnore = async (finding: ScriptImpactFindingDto) => {
    setIgnoringId(finding.finding_id);
    setError(null);
    try {
      if (finding.ignored) {
        await api.unignoreFindings({
          source: "script_impact",
          finding_ids: [finding.finding_id],
        });
      } else {
        await api.ignoreFindings({
          source: "script_impact",
          finding_ids: [finding.finding_id],
        });
      }
      await loadCached(showIgnoredRef.current);
    } catch (err) {
      // 409: the report on screen is out of date.
      if (err instanceof ApiError && err.status === 409) await loadCached(showIgnoredRef.current);
      setError(
        err instanceof ApiError ? err.detail : "Failed to update script impact ignore state.",
      );
    } finally {
      setIgnoringId(null);
    }
  };

  const toggleExpanded = (findingId: string) => {
    setExpandedIds((prev) => ({
      ...prev,
      [findingId]: !prev[findingId],
    }));
  };

  const affectedModOptions = useMemo(() => {
    if (!report) return [];
    const map = new Map<string, string>();
    for (const f of report.findings) {
      if (f.affected_registry_id) {
        map.set(f.affected_registry_id, f.affected_mod);
      }
    }
    return Array.from(map.entries()).sort((a, b) => a[1].localeCompare(b[1]));
  }, [report]);

  const winningModOptions = useMemo(() => {
    if (!report) return [];
    const map = new Map<string, string>();
    for (const f of report.findings) {
      if (f.winning_registry_id) {
        map.set(f.winning_registry_id, f.winning_mod);
      }
    }
    return Array.from(map.entries()).sort((a, b) => a[1].localeCompare(b[1]));
  }, [report]);

  const filteredFindings = useMemo(() => {
    if (!report) return [];
    const q = searchText.trim().toLowerCase();
    return report.findings.filter((f) => {
      if (severityFilter !== "all" && f.severity !== severityFilter) return false;
      if (affectedModFilter !== "all" && f.affected_registry_id !== affectedModFilter) return false;
      if (winningModFilter !== "all" && f.winning_registry_id !== winningModFilter) return false;
      if (!q) return true;
      return (
        f.title.toLowerCase().includes(q) ||
        f.detail.toLowerCase().includes(q) ||
        f.symbol.toLowerCase().includes(q) ||
        f.category.toLowerCase().includes(q) ||
        f.affected_mod.toLowerCase().includes(q) ||
        f.winning_mod.toLowerCase().includes(q) ||
        f.source_relpath.toLowerCase().includes(q) ||
        f.sample_call_sites.some(
          (cs) =>
            cs.relpath.toLowerCase().includes(q) ||
            cs.context.toLowerCase().includes(q),
        )
      );
    });
  }, [report, severityFilter, affectedModFilter, winningModFilter, searchText]);

  const summary = report?.summary ?? {};
  const missingRefCount = summary.missing_reference ?? 0;
  const brokenRefCount = summary.broken_reference ?? 0;
  const droppedProducerCount = summary.dropped_producer ?? 0;
  const overriddenDepCount = summary.overridden_dependency ?? 0;

  return (
    <div className="space-y-4">
      {/* Header & Scan Trigger */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-900/60 p-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2 text-sm font-semibold text-slate-100">
            <Code2 className="h-4 w-4 text-cyan-400" />
            Script Impact Analyzer
          </div>
          <p className="text-xs text-slate-400">
            Static reference, self-ownership, and dropped flag/variable/event analysis across active
            mod overrides.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {report?.scanned && (
            <div className="text-right text-[11px] text-slate-400">
              <div>
                <span className="font-mono text-slate-200">{report.affected_mod_count}</span> affected
                mods ·{" "}
                <span className="font-mono text-slate-200">{report.scanned_file_count}</span> files
                scanned
              </div>
              <div className="text-[10px] text-slate-500">
                Completed in {report.elapsed_ms} ms
              </div>
            </div>
          )}

          <button
            type="button"
            disabled={scanning || loading}
            onClick={() => void handleScan()}
            className="inline-flex items-center gap-1.5 rounded-md border border-cyan-500/40 bg-cyan-500/15 px-3 py-1.5 text-xs font-semibold text-cyan-200 transition hover:bg-cyan-500/25 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {scanning ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                Scanning…
              </>
            ) : report?.scanned ? (
              <>
                <RefreshCw className="h-3.5 w-3.5" />
                Re-scan Script Impact
              </>
            ) : (
              <>
                <Play className="h-3.5 w-3.5" />
                Scan Script Impact
              </>
            )}
          </button>
        </div>
      </div>

      {error && (
        <div className="flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
          <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
          <span>{error}</span>
        </div>
      )}

      {loading && !report && (
        <div className="flex items-center justify-center gap-2 rounded-lg border border-slate-800 bg-slate-900/40 py-10 text-xs text-slate-400">
          <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
          Loading cached script impact report…
        </div>
      )}

      {report && !report.scanned && !loading && (
        <div className="rounded-lg border border-slate-800 bg-slate-900/40 px-4 py-10 text-center">
          <Code2 className="mx-auto h-7 w-7 text-slate-500" />
          <div className="mt-2 text-sm font-semibold text-slate-200">
            Script Impact has not been scanned yet
          </div>
          <p className="mx-auto mt-1 max-w-md text-xs text-slate-400">
            Run an on-demand static scan to detect missing inline scripts, broken technology
            references, dropped flags/variables, and overridden dependencies.
          </p>
          <button
            type="button"
            disabled={scanning || loading}
            onClick={() => void handleScan()}
            className="mt-4 inline-flex items-center gap-1.5 rounded-md border border-cyan-500/40 bg-cyan-500/15 px-3.5 py-1.5 text-xs font-semibold text-cyan-200 transition hover:bg-cyan-500/25 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" />
            Scan Script Impact
          </button>
        </div>
      )}

      {report && report.scanned && (
        <>
          {/* Summary KPI Strip */}
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <div className="rounded-lg border border-rose-500/30 bg-rose-950/20 p-3">
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-rose-300">
                <span>Missing Refs</span>
                <AlertCircle className="h-3.5 w-3.5 text-rose-400" />
              </div>
              <div className="mt-1 font-mono text-2xl font-bold text-rose-200">
                {missingRefCount}
              </div>
              <div className="mt-0.5 text-[11px] text-rose-300/70">
                Reachable inline scripts & techs
              </div>
            </div>

            <div className="rounded-lg border border-orange-500/30 bg-orange-950/20 p-3">
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-orange-300">
                <span>Broken Self-Refs</span>
                <AlertTriangle className="h-3.5 w-3.5 text-orange-400" />
              </div>
              <div className="mt-1 font-mono text-2xl font-bold text-orange-200">
                {brokenRefCount}
              </div>
              <div className="mt-0.5 text-[11px] text-orange-300/70">
                Shadowed symbols still called
              </div>
            </div>

            <div className="rounded-lg border border-amber-500/30 bg-amber-950/20 p-3">
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-amber-300">
                <span>Dropped Flags/Vars</span>
                <AlertTriangle className="h-3.5 w-3.5 text-amber-400" />
              </div>
              <div className="mt-1 font-mono text-2xl font-bold text-amber-200">
                {droppedProducerCount}
              </div>
              <div className="mt-0.5 text-[11px] text-amber-300/70">
                Missing in winning override block
              </div>
            </div>

            <div className="rounded-lg border border-sky-500/30 bg-sky-950/20 p-3">
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-sky-300">
                <span>Overridden Deps</span>
                <Info className="h-3.5 w-3.5 text-sky-400" />
              </div>
              <div className="mt-1 font-mono text-2xl font-bold text-sky-200">
                {overriddenDepCount}
              </div>
              <div className="mt-0.5 text-[11px] text-sky-300/70">
                {report.override_groups.length} mod override pairs
              </div>
            </div>
          </div>

          {report.truncated && (
            <div className="flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-950/30 px-3 py-2 text-xs text-amber-200">
              <Info className="h-4 w-4 shrink-0 text-amber-400" />
              <span>
                Showing top <strong className="font-mono">{report.findings.length}</strong> of{" "}
                <strong className="font-mono">{report.total_findings}</strong> total findings.
                Summary counts and Override Impact Summary reflect all findings.
              </span>
            </div>
          )}

          {/* Collapsible Override Impact Summary */}
          {report.override_groups.length > 0 && (
            <div className="rounded-lg border border-slate-800 bg-slate-900/50">
              <button
                type="button"
                onClick={() => setOverrideSummaryOpen((prev) => !prev)}
                className="flex w-full items-center justify-between px-4 py-2.5 text-left text-xs font-semibold text-slate-200 hover:bg-slate-800/40"
              >
                <div className="flex items-center gap-2">
                  {overrideSummaryOpen ? (
                    <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
                  ) : (
                    <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
                  )}
                  <span>Override Impact Summary</span>
                  <span className="rounded-full bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-slate-300">
                    {report.override_groups.length} pairs
                  </span>
                </div>
                <span className="text-[11px] font-normal text-slate-400">
                  Grouped mod-over-mod overrides
                </span>
              </button>

              {overrideSummaryOpen && (
                <div className="divide-y divide-slate-800/80 border-t border-slate-800 px-4 py-2">
                  {report.override_groups.map((grp) => (
                    <div
                      key={`${grp.affected_registry_id}->${grp.winning_registry_id}`}
                      className="flex flex-wrap items-center justify-between gap-2 py-2 text-xs"
                    >
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-semibold text-slate-200">{grp.affected_mod}</span>
                          <ArrowRight className="h-3 w-3 text-slate-500" />
                          <span className="font-semibold text-cyan-300">{grp.winning_mod}</span>
                          <span className="rounded-full border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 font-mono text-[10px] text-sky-300">
                            {grp.finding_count} {grp.finding_count === 1 ? "symbol" : "symbols"}
                          </span>
                        </div>
                        {grp.symbols.length > 0 && (
                          <div className="flex flex-wrap gap-1">
                            {grp.symbols.map((sym) => (
                              <span
                                key={sym}
                                className="rounded border border-slate-800 bg-slate-950/70 px-1.5 py-0.5 font-mono text-[10px] text-slate-400"
                              >
                                {sym}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>

                      <div className="flex items-center gap-1.5">
                        {grp.affected_registry_id && (
                          <button
                            type="button"
                            onClick={() => onInspectMod(grp.affected_registry_id)}
                            className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800/80 px-2 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700"
                          >
                            <Wrench className="h-3 w-3" />
                            Inspect Mod
                          </button>
                        )}
                        {grp.affected_registry_id && (
                          <button
                            type="button"
                            onClick={() => onJumpToConflicts(grp.affected_registry_id)}
                            className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800/80 px-2 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700"
                          >
                            <Swords className="h-3 w-3" />
                            View Conflicts
                          </button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Filters */}
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-800 bg-slate-900/50 p-3">
            <div className="flex items-center gap-1">
              {SEVERITY_OPTIONS.map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  onClick={() => setSeverityFilter(opt.value)}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${
                    severityFilter === opt.value
                      ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                      : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>

            <select
              aria-label="Filter by affected mod"
              value={affectedModFilter}
              onChange={(e) => setAffectedModFilter(e.target.value)}
              className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-200 focus:border-cyan-500 focus:outline-none"
            >
              <option value="all">All Affected Mods</option>
              {affectedModOptions.map(([id, name]) => (
                <option key={id} value={id}>
                  Affected: {name}
                </option>
              ))}
            </select>

            <select
              aria-label="Filter by winning mod"
              value={winningModFilter}
              onChange={(e) => setWinningModFilter(e.target.value)}
              className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-200 focus:border-cyan-500 focus:outline-none"
            >
              <option value="all">All Winning Mods</option>
              {winningModOptions.map(([id, name]) => (
                <option key={id} value={id}>
                  Winner: {name}
                </option>
              ))}
            </select>

            <div className="relative min-w-[200px] flex-1">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
              <input
                aria-label="Search findings"
                type="text"
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                placeholder="Search symbol, file, mod, or snippet..."
                className="w-full rounded-md border border-slate-700 bg-slate-950 py-1 pl-8 pr-3 text-xs text-slate-200 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
              />
            </div>

            <button
              type="button"
              aria-pressed={showIgnored}
              onClick={handleToggleShowIgnored}
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium transition ${
                showIgnored
                  ? "border-cyan-500/50 bg-cyan-500/20 text-cyan-200"
                  : "border-slate-700 bg-slate-800/80 text-slate-300 hover:bg-slate-700"
              }`}
            >
              {showIgnored ? (
                <Eye className="h-3 w-3 text-cyan-300" />
              ) : (
                <EyeOff className="h-3 w-3 text-slate-400" />
              )}
              <span>Show Ignored ({report.ignored_count ?? 0})</span>
            </button>

            <span className="text-[11px] text-slate-400">
              {filteredFindings.length} / {report.findings.length} shown
            </span>
          </div>

          {/* Findings List */}
          {filteredFindings.length === 0 ? (
            <div className="rounded-lg border border-slate-800 bg-slate-900/40 py-10 text-center">
              <ShieldCheck className="mx-auto h-7 w-7 text-emerald-400" />
              <div className="mt-2 text-xs font-semibold text-slate-200">
                {report.findings.length === 0
                  ? "No script impact issues detected in active mods."
                  : "No findings match the current filters."}
              </div>
            </div>
          ) : (
            <div className="space-y-2">
              {filteredFindings.map((finding) => (
                <ScriptImpactFindingRow
                  key={finding.finding_id}
                  finding={finding}
                  expanded={Boolean(expandedIds[finding.finding_id])}
                  ignoring={ignoringId === finding.finding_id}
                  onToggle={() => toggleExpanded(finding.finding_id)}
                  onToggleIgnore={() => void handleToggleIgnore(finding)}
                  onInspectMod={onInspectMod}
                  onJumpToConflicts={onJumpToConflicts}
                />
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}

function ScriptImpactFindingRow({
  finding,
  expanded,
  ignoring,
  onToggle,
  onToggleIgnore,
  onInspectMod,
  onJumpToConflicts,
}: {
  finding: ScriptImpactFindingDto;
  expanded: boolean;
  ignoring: boolean;
  onToggle: () => void;
  onToggleIgnore: () => void;
  onInspectMod: (registryId: string) => void;
  onJumpToConflicts: (registryId?: string) => void;
}) {
  const sev = severityBadge(finding.severity);
  const kind = kindBadge(finding.kind);
  const isIgnored = Boolean(finding.ignored);

  return (
    <div
      className={`rounded-lg border border-slate-800 bg-slate-900/60 text-xs ${
        isIgnored ? "opacity-65" : ""
      }`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2 p-3">
        <div className="min-w-0 flex-1 space-y-1.5">
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={onToggle}
              aria-expanded={expanded}
              className="inline-flex items-center gap-1 rounded px-1 py-0.5 text-slate-300 hover:bg-slate-800"
            >
              {expanded ? (
                <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
              )}
              <span
                className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase ${sev.cls}`}
              >
                {sev.label}
              </span>
            </button>

            <span
              className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${kind.cls}`}
            >
              {kind.label}
            </span>

            <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] uppercase text-slate-300">
              {finding.tier} · {finding.rule}
            </span>

            <span className="font-mono text-[11px] text-cyan-300">
              {finding.category} / {finding.symbol}
            </span>

            <span className="rounded-full bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-slate-300">
              {finding.call_site_count} {finding.call_site_count === 1 ? "call site" : "call sites"}
            </span>

            {isIgnored && (
              <span className="rounded border border-slate-600 bg-slate-800 px-1.5 py-0.5 text-[10px] font-medium text-slate-300">
                Ignored
              </span>
            )}
          </div>

          <div className="font-semibold text-slate-100">{finding.title}</div>

          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-400">
            <span>
              Affected: <strong className="text-slate-200">{finding.affected_mod}</strong>
            </span>
            {finding.winning_mod && (
              <span className="inline-flex items-center gap-1">
                <ArrowRight className="h-3 w-3 text-slate-500" />
                Winner: <strong className="text-cyan-300">{finding.winning_mod}</strong>
              </span>
            )}
            {finding.source_relpath && (
              <span className="font-mono text-[10px] text-slate-500">{finding.source_relpath}</span>
            )}
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {finding.affected_registry_id && (
            <button
              type="button"
              onClick={() => onInspectMod(finding.affected_registry_id)}
              className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800/80 px-2 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700"
            >
              <Wrench className="h-3 w-3" />
              Inspect Mod
            </button>
          )}
          {finding.affected_registry_id && (
            <button
              type="button"
              onClick={() => onJumpToConflicts(finding.affected_registry_id)}
              className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800/80 px-2 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700"
            >
              <Swords className="h-3 w-3" />
              View Conflicts
            </button>
          )}
          <button
            type="button"
            disabled={ignoring}
            onClick={onToggleIgnore}
            className={`inline-flex items-center gap-1 rounded border px-2 py-1 text-[11px] font-medium transition disabled:opacity-40 ${
              isIgnored
                ? "border-amber-500/40 bg-amber-500/10 text-amber-200 hover:bg-amber-500/20"
                : "border-slate-700 bg-slate-800/80 text-slate-300 hover:bg-slate-700"
            }`}
          >
            {isIgnored ? (
              <>
                <RotateCcw className="h-3 w-3" />
                Un-ignore
              </>
            ) : (
              <>
                <EyeOff className="h-3 w-3" />
                Ignore
              </>
            )}
          </button>
        </div>
      </div>

      {expanded && (
        <div className="space-y-2 border-t border-slate-800/80 bg-slate-950/50 px-4 py-3">
          <p className="text-[11px] leading-relaxed text-slate-300">{finding.detail}</p>

          {finding.sample_call_sites.length > 0 && (
            <div className="space-y-1.5">
              <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                Sample Call Sites
              </div>
              <div className="space-y-1">
                {finding.sample_call_sites.map((cs, idx) => (
                  <div
                    key={`${cs.relpath}:${cs.line}:${idx}`}
                    className="rounded border border-slate-800 bg-slate-950 px-2.5 py-1.5 font-mono text-[11px]"
                  >
                    <div className="text-cyan-300">
                      {cs.relpath}:{cs.line}
                    </div>
                    {cs.context && (
                      <div className="mt-0.5 truncate text-[10px] text-slate-400">
                        {cs.context}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
