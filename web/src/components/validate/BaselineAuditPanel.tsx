import { useState } from "react";
import {
  AlertCircle,
  Ban,
  Eye,
  EyeOff,
  FileWarning,
  Info,
  Loader2,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldCheck,
  Swords,
  Wrench,
  X,
} from "lucide-react";
import { api, ApiError } from "../../api/client";
import type {
  AuditFinding,
  BaselineReport,
  DisableModResult,
  ModSummary,
} from "../../api/types";

const DISABLE_ELIGIBLE_CODES = new Set([
  "missing_descriptor",
  "missing_mod_files",
  "dead_mod",
  "replace_path_clobber",
  "vanilla_wins_fios",
  "major_version_older",
  "minor_version_older",
  "version_invalid",
  "version_newer",
  "workshop_delisted",
  "duplicate_workshop_id",
  "duplicate_mod_name",
  "engine_log_errors",
]);

const SEVERITY_OPTIONS = [
  { value: "all", label: "All Severities" },
  { value: "error", label: "Errors" },
  { value: "warning", label: "Warnings" },
  { value: "info", label: "Info" },
] as const;

const CATEGORY_OPTIONS = [
  { value: "all", label: "All Categories" },
  { value: "dependencies", label: "Dependencies" },
  { value: "files", label: "Files" },
  { value: "conflicts", label: "Conflicts" },
  { value: "compatibility", label: "Compatibility" },
  { value: "logs", label: "Error Log" },
  { value: "patches", label: "Patches" },
  { value: "launcher", label: "Launcher" },
] as const;

function severityBadge(severity: AuditFinding["severity"]): { label: string; cls: string } {
  if (severity === "error") {
    return { label: "Error", cls: "border-rose-500/40 bg-rose-500/15 text-rose-300" };
  }
  if (severity === "warning") {
    return { label: "Warning", cls: "border-amber-500/40 bg-amber-500/15 text-amber-300" };
  }
  return { label: "Info", cls: "border-sky-500/40 bg-sky-500/15 text-sky-300" };
}

interface BaselineAuditPanelProps {
  baselineReport: BaselineReport | null;
  baselineLoading: boolean;
  healthColor: string;
  severityFilter: string;
  onSeverityFilterChange: (val: string) => void;
  categoryFilter: string;
  onCategoryFilterChange: (val: string) => void;
  baselineSearch: string;
  onBaselineSearchChange: (val: string) => void;
  filteredFindings: AuditFinding[];
  modNameMap: Map<string, ModSummary>;
  onRefreshBaseline: () => void;
  onInspectMod: (registryId: string) => void;
  onJumpToConflicts: (registryId?: string) => void;
  onJumpToPatchBuilder: () => void;
  onJumpToErrorLog?: (registryId: string) => void;
  showIgnored?: boolean;
  onToggleShowIgnored?: (next: boolean) => void;
  enabledModIds?: Set<string>;
  onDisableMod?: (registryId: string) => Promise<DisableModResult>;
}

export function BaselineAuditPanel({
  baselineReport,
  baselineLoading,
  healthColor,
  severityFilter,
  onSeverityFilterChange,
  categoryFilter,
  onCategoryFilterChange,
  baselineSearch,
  onBaselineSearchChange,
  filteredFindings,
  modNameMap,
  onRefreshBaseline,
  onInspectMod,
  onJumpToConflicts,
  onJumpToPatchBuilder,
  onJumpToErrorLog,
  showIgnored = false,
  onToggleShowIgnored,
  enabledModIds,
  onDisableMod,
}: BaselineAuditPanelProps) {
  const [ignoringId, setIgnoringId] = useState<string | null>(null);
  const [ignoreError, setIgnoreError] = useState<string | null>(null);
  const [disabling, setDisabling] = useState(false);
  const ignoredCount = baselineReport?.ignored_count ?? 0;

  const handleDisableMod = async (registryId: string) => {
    if (!onDisableMod || disabling) return;
    setDisabling(true);
    setIgnoreError(null);
    try {
      const res = await onDisableMod(registryId);
      if (!res.ok) {
        setIgnoreError(res.error);
      }
    } catch (err) {
      setIgnoreError(err instanceof ApiError ? err.detail : "Failed to disable mod.");
    } finally {
      setDisabling(false);
    }
  };

  const handleToggleIgnore = async (finding: AuditFinding) => {
    setIgnoringId(finding.finding_id);
    setIgnoreError(null);
    try {
      if (finding.ignored) {
        await api.unignoreFindings({
          source: "baseline",
          finding_ids: [finding.finding_id],
        });
      } else {
        await api.ignoreFindings({
          source: "baseline",
          finding_ids: [finding.finding_id],
        });
      }
      onRefreshBaseline();
    } catch (err) {
      setIgnoreError(
        err instanceof ApiError ? err.detail : "Failed to update baseline ignore state.",
      );
      onRefreshBaseline();
    } finally {
      setIgnoringId(null);
    }
  };

  return (
    <div className="space-y-4">
      {/* KPI Strip */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
          <div className="text-[11px] uppercase tracking-wider text-slate-400">Health Score</div>
          <div className={`mt-1 font-mono text-2xl font-bold ${healthColor}`}>
            {baselineReport ? `${baselineReport.summary.health_score}/100` : "—"}
          </div>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
          <div className="text-[11px] uppercase tracking-wider text-slate-400">Errors</div>
          <div className="mt-1 font-mono text-2xl font-bold text-rose-300">
            {baselineReport?.summary.errors ?? 0}
          </div>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
          <div className="text-[11px] uppercase tracking-wider text-slate-400">Warnings</div>
          <div className="mt-1 font-mono text-2xl font-bold text-amber-300">
            {baselineReport?.summary.warnings ?? 0}
          </div>
        </div>
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
          <div className="text-[11px] uppercase tracking-wider text-slate-400">Info</div>
          <div className="mt-1 font-mono text-2xl font-bold text-sky-300">
            {baselineReport?.summary.infos ?? 0}
          </div>
        </div>
        <div className="flex items-center justify-end rounded-lg border border-slate-800 bg-slate-900/70 p-3">
          <button
            type="button"
            onClick={onRefreshBaseline}
            disabled={baselineLoading}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${baselineLoading ? "animate-spin" : ""}`} />
            Re-Audit
          </button>
        </div>
      </div>

      {ignoreError && (
        <div
          role="alert"
          className="flex items-center justify-between gap-2 rounded-lg border border-rose-500/40 bg-rose-950/40 px-3 py-2 text-xs text-rose-200"
        >
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
            <span>{ignoreError}</span>
          </div>
          <button
            type="button"
            aria-label="Dismiss error"
            onClick={() => setIgnoreError(null)}
            className="rounded p-0.5 text-rose-300 hover:bg-rose-500/20 hover:text-rose-100"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Filters */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900/50 p-3">
        <div className="flex flex-wrap items-center gap-1.5">
          {SEVERITY_OPTIONS.map((opt) => (
            <button
              key={opt.value}
              type="button"
              onClick={() => onSeverityFilterChange(opt.value)}
              className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${
                severityFilter === opt.value
                  ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                  : "bg-slate-800/70 text-slate-400 hover:text-slate-200"
              }`}
            >
              {opt.label}
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            aria-pressed={showIgnored}
            onClick={() => onToggleShowIgnored?.(!showIgnored)}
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
            <span>Show Ignored ({ignoredCount})</span>
          </button>

          <select
            aria-label="Category"
            value={categoryFilter}
            onChange={(e) => onCategoryFilterChange(e.target.value)}
            className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-200 focus:border-cyan-500 focus:outline-none"
          >
            {CATEGORY_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>

          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
            <input
              aria-label="Search findings"
              type="text"
              value={baselineSearch}
              onChange={(e) => onBaselineSearchChange(e.target.value)}
              placeholder="Filter findings..."
              className="w-52 rounded-md border border-slate-700 bg-slate-950 py-1 pl-8 pr-2.5 text-xs text-slate-200 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
            />
          </div>
        </div>
      </div>

      {/* Findings List */}
      {baselineLoading && !baselineReport ? (
        <div className="flex items-center justify-center gap-2 rounded-lg border border-slate-800 bg-slate-900/40 py-12 text-xs text-slate-400">
          <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
          Running baseline health audit...
        </div>
      ) : filteredFindings.length === 0 ? (
        <div className="flex flex-col items-center justify-center gap-2 rounded-lg border border-slate-800 bg-slate-900/40 py-12 text-center">
          <ShieldCheck className="h-8 w-8 text-emerald-400" />
          <div className="text-sm font-semibold text-slate-200">No matching findings</div>
          <div className="text-xs text-slate-400">
            {baselineReport?.summary.total_findings === 0
              ? ignoredCount > 0 && !showIgnored
                ? `Active playset passed (${ignoredCount} ignored finding(s) hidden).`
                : "Your active playset passed all baseline health checks."
              : "Try clearing your severity, category, or search filters."}
          </div>
        </div>
      ) : (
        <div className="space-y-2">
          {filteredFindings.map((finding) => {
            const sev = severityBadge(finding.severity);
            const isIgnored = Boolean(finding.ignored);
            const isBusy = ignoringId === finding.finding_id;
            const showConflictsLink =
              finding.category === "conflicts" || finding.category === "files";
            const showPatchLink = finding.category === "patches";
            const showErrorLogLink =
              finding.code === "engine_log_errors" &&
              finding.registry_ids.length > 0 &&
              Boolean(onJumpToErrorLog);

            return (
              <div
                key={finding.finding_id}
                className={`rounded-lg border border-slate-800 bg-slate-900/60 p-3.5 transition hover:border-slate-700 ${
                  isIgnored ? "opacity-65" : ""
                }`}
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase ${sev.cls}`}
                    >
                      {sev.label}
                    </span>
                    <span className="rounded border border-slate-700 bg-slate-800/80 px-1.5 py-0.5 text-[10px] font-medium uppercase text-slate-300">
                      {finding.category}
                    </span>
                    <span className="font-mono text-[11px] text-slate-400">{finding.code}</span>
                    {isIgnored && (
                      <span className="rounded border border-slate-600 bg-slate-800 px-1.5 py-0.5 text-[10px] font-medium text-slate-300">
                        Ignored
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-2">
                    {showConflictsLink && (
                      <button
                        type="button"
                        onClick={() => onJumpToConflicts(finding.registry_ids[0])}
                        className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] text-cyan-300 hover:bg-slate-700"
                      >
                        <Swords className="h-3 w-3" />
                        View Conflicts
                      </button>
                    )}
                    {showPatchLink && (
                      <button
                        type="button"
                        onClick={onJumpToPatchBuilder}
                        className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] text-cyan-300 hover:bg-slate-700"
                      >
                        <Wrench className="h-3 w-3" />
                        Open Patch Builder
                      </button>
                    )}
                    {showErrorLogLink && (
                      <button
                        type="button"
                        onClick={() => onJumpToErrorLog?.(finding.registry_ids[0])}
                        className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] text-cyan-300 hover:bg-slate-700"
                      >
                        <FileWarning className="h-3 w-3" />
                        View in Error Log
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => void handleToggleIgnore(finding)}
                      className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] font-medium transition disabled:opacity-40 ${
                        isIgnored
                          ? "border-amber-500/40 bg-amber-500/10 text-amber-200 hover:bg-amber-500/20"
                          : "border-slate-700 bg-slate-800 text-slate-300 hover:bg-slate-700"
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

                <div className="mt-2 text-sm font-semibold text-slate-100">{finding.title}</div>
                <div className="mt-1 text-xs text-slate-300">{finding.detail}</div>

                {finding.suggested_action && (
                  <div className="mt-2 flex items-start gap-1.5 rounded border border-slate-800 bg-slate-950/60 px-2.5 py-1.5 text-[11px] text-slate-300">
                    <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-cyan-400" />
                    <span>{finding.suggested_action}</span>
                  </div>
                )}

                {finding.registry_ids.length > 0 && (
                  <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
                    {finding.registry_ids.map((regId) => {
                      const mod = modNameMap.get(regId);
                      const label = mod?.name ?? regId;
                      const showDisable =
                        Boolean(onDisableMod) &&
                        DISABLE_ELIGIBLE_CODES.has(finding.code) &&
                        Boolean(enabledModIds?.has(regId));
                      return (
                        <div key={regId} className="inline-flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() => onInspectMod(regId)}
                            className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800/80 px-2 py-0.5 text-[11px] text-slate-200 hover:border-cyan-500/50 hover:text-cyan-200"
                          >
                            <span>{label}</span>
                          </button>
                          {showDisable && (
                            <button
                              type="button"
                              disabled={disabling}
                              onClick={() => void handleDisableMod(regId)}
                              title={`Disable "${label}" in active playset`}
                              className="inline-flex items-center gap-1 rounded border border-rose-500/35 bg-rose-500/10 px-1.5 py-0.5 text-[11px] font-medium text-rose-200 transition hover:bg-rose-500/20 disabled:cursor-not-allowed disabled:opacity-50"
                            >
                              {disabling ? (
                                <Loader2 className="h-3 w-3 animate-spin" />
                              ) : (
                                <Ban className="h-3 w-3" />
                              )}
                              Disable
                            </button>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
