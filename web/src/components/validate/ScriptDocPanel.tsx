import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  BookOpen,
  Info,
  Loader2,
  Play,
  RefreshCw,
  Search,
  ShieldCheck,
  X,
} from "lucide-react";
import { api, ApiError } from "../../api/client";
import type {
  ScriptDocProblem,
  ScriptDocReportDto,
} from "../../api/types";

interface ScriptDocPanelProps {
  activePlaysetSlug?: string | null;
  /** Changes when a re-index has dropped the cached report. */
  refreshToken?: number;
  onInspectMod?: (registryId: string) => void;
  focusedModId?: string | null;
  onClearFocusedMod?: () => void;
  backLabel?: string | null;
  onBack?: () => void;
  /** Incremented by callers (e.g. Game Update jump) to reveal uncertain findings. */
  forceShowUncertainToken?: number;
}

const KIND_LABELS: Record<ScriptDocProblem, { label: string; cls: string }> = {
  unknown: {
    label: "Unknown",
    cls: "border-rose-500/40 bg-rose-500/15 text-rose-300",
  },
  wrong_kind: {
    label: "Wrong Kind",
    cls: "border-orange-500/40 bg-orange-500/15 text-orange-300",
  },
  bom: {
    label: "UTF-8 BOM",
    cls: "border-rose-500/40 bg-rose-500/15 text-rose-300",
  },
  capitalisation: {
    label: "Capitalisation",
    cls: "border-amber-500/40 bg-amber-500/15 text-amber-300",
  },
  unsure: {
    label: "Unsure",
    cls: "border-slate-600 bg-slate-800/80 text-slate-300",
  },
  elsewhere: {
    label: "Not in Playset",
    cls: "border-sky-500/40 bg-sky-500/15 text-sky-300",
  },
};

function FindingsTable({
  findings,
  onInspectMod,
}: {
  findings: ScriptDocReportDto["findings"];
  onInspectMod?: (registryId: string) => void;
}) {
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-800 bg-slate-950/60">
      <table className="w-full text-left text-xs">
        <thead className="border-b border-slate-800 bg-slate-900/80 text-[11px] text-slate-400 uppercase">
          <tr>
            <th className="px-3 py-2">Mod</th>
            <th className="px-3 py-2">File:Line</th>
            <th className="px-3 py-2">Name</th>
            <th className="px-3 py-2">Context</th>
            <th className="px-3 py-2">Kind</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-800/70">
          {findings.map((f, idx) => {
            const badge = KIND_LABELS[f.kind];
            return (
              <tr
                key={`${f.registry_id}-${f.file}-${f.line}-${f.name}-${idx}`}
                className="hover:bg-slate-900/50"
              >
                <td className="px-3 py-2 text-slate-200">
                  {f.registry_id && onInspectMod ? (
                    <button
                      type="button"
                      onClick={() => onInspectMod(f.registry_id)}
                      className="text-left font-medium text-cyan-300 hover:underline"
                    >
                      {f.mod_name || f.registry_id}
                    </button>
                  ) : (
                    <span>{f.mod_name || "—"}</span>
                  )}
                </td>
                <td className="px-3 py-2 font-mono text-[11px] text-slate-300">
                  {f.file}:{f.line}
                </td>
                <td className="px-3 py-2 font-mono text-[11px] font-semibold text-slate-100">
                  {f.name}
                </td>
                <td className="px-3 py-2 font-mono text-[11px] text-slate-400">
                  {f.ctx}
                </td>
                <td className="px-3 py-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span
                      className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${badge.cls}`}
                    >
                      {badge.label}
                    </span>
                    {f.uncertain && f.kind !== "elsewhere" && (
                      <span className="rounded border border-slate-600 bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                        Uncertain
                      </span>
                    )}
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function ScriptDocPanel({
  activePlaysetSlug,
  refreshToken = 0,
  onInspectMod,
  focusedModId = null,
  onClearFocusedMod,
  backLabel = null,
  onBack,
  forceShowUncertainToken = 0,
}: ScriptDocPanelProps) {
  const [report, setReport] = useState<ScriptDocReportDto | null>(null);
  const [loading, setLoading] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [modFilter, setModFilter] = useState<string>("all");
  const [kindFilter, setKindFilter] = useState<ScriptDocProblem | "all">("all");
  const [showUncertain, setShowUncertain] = useState(false);
  const [searchText, setSearchText] = useState("");

  useEffect(() => {
    if (forceShowUncertainToken > 0) {
      setShowUncertain(true);
    }
  }, [forceShowUncertainToken]);

  const loadSeqRef = useRef(0);
  const scanSeqRef = useRef(0);
  const reportEpochRef = useRef(0);

  /** Show a new report and drop a mod filter it has no findings for. */
  const showReport = useCallback((data: ScriptDocReportDto) => {
    setReport(data);
    setModFilter((prev) => (data.findings.some((f) => f.mod_name === prev) ? prev : "all"));
  }, []);

  const loadCached = useCallback(async () => {
    const loadSeq = ++loadSeqRef.current;
    const epoch = ++reportEpochRef.current;
    setLoading(true);
    setError(null);
    try {
      const data = await api.fetchScriptDocs();
      if (loadSeq === loadSeqRef.current && epoch === reportEpochRef.current) {
        showReport(data);
      }
    } catch (err) {
      if (loadSeq === loadSeqRef.current && epoch === reportEpochRef.current) {
        setReport(null);
        setError(
          err instanceof ApiError
            ? err.detail
            : "Failed to load script documentation status.",
        );
      }
    } finally {
      if (loadSeq === loadSeqRef.current) {
        setLoading(false);
      }
    }
  }, [showReport]);

  useEffect(() => {
    scanSeqRef.current += 1;
    setScanning(false);
    void loadCached();
  }, [loadCached, activePlaysetSlug, refreshToken]);

  const handleScan = async () => {
    const scanSeq = ++scanSeqRef.current;
    const epoch = ++reportEpochRef.current;
    setScanning(true);
    setError(null);
    try {
      const data = await api.scanScriptDocs();
      if (scanSeq === scanSeqRef.current && epoch === reportEpochRef.current) {
        showReport(data);
      }
    } catch (err) {
      if (scanSeq === scanSeqRef.current && epoch === reportEpochRef.current) {
        setError(
          err instanceof ApiError
            ? err.detail
            : "Failed to scan script documentation.",
        );
      }
    } finally {
      if (scanSeq === scanSeqRef.current) {
        setScanning(false);
      }
    }
  };

  const modNames = useMemo(() => {
    if (!report) return [];
    const set = new Set<string>();
    for (const f of report.findings) {
      if (f.mod_name) set.add(f.mod_name);
    }
    return Array.from(set).sort((a, b) => a.localeCompare(b));
  }, [report]);

  const { mainFindings, notInPlaysetFindings } = useMemo(() => {
    if (!report) return { mainFindings: [], notInPlaysetFindings: [] };
    const q = searchText.trim().toLowerCase();
    const main: ScriptDocReportDto["findings"] = [];
    const notInPlayset: ScriptDocReportDto["findings"] = [];
    for (const f of report.findings) {
      if (focusedModId && f.registry_id !== focusedModId) continue;
      if (modFilter !== "all" && f.mod_name !== modFilter) continue;
      if (kindFilter !== "all" && f.kind !== kindFilter) continue;
      if (q) {
        const hay = `${f.name} ${f.file} ${f.mod_name}`.toLowerCase();
        if (!hay.includes(q)) continue;
      }
      if (f.kind === "elsewhere") {
        notInPlayset.push(f);
      } else if (showUncertain || !f.uncertain) {
        main.push(f);
      }
    }
    return { mainFindings: main, notInPlaysetFindings: notInPlayset };
  }, [report, focusedModId, showUncertain, modFilter, kindFilter, searchText]);

  const focusedModName = useMemo(() => {
    if (!focusedModId) return null;
    const match = report?.findings.find((f) => f.registry_id === focusedModId);
    return match?.mod_name || focusedModId;
  }, [report, focusedModId]);

  const vanillaMissing = report !== null && !report.vanilla_available;
  const docsMissing = report !== null && report.vanilla_available && !report.docs_available;
  const docsStale = report !== null && report.docs_available && report.docs_stale;
  const scanDisabled = scanning || vanillaMissing;

  return (
    <div className="space-y-4">
      {/* Scope disclaimer banner — always visible */}
      <div className="flex items-start gap-2.5 rounded-lg border border-sky-500/30 bg-sky-950/30 px-3.5 py-2.5 text-xs text-sky-200">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-sky-400" />
        <span>
          Checks effect and trigger names only — does not check scopes, values, or
          changed behaviour.
        </span>
      </div>

      {/* Back / focused-mod navigation strip */}
      {(onBack || focusedModId) && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-800 bg-slate-900/60 px-3 py-2 text-xs">
          {onBack && (
            <button
              type="button"
              onClick={onBack}
              className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1 font-medium text-slate-200 hover:bg-slate-700"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              {backLabel || "Back"}
            </button>
          )}
          {focusedModId && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-cyan-500/40 bg-cyan-500/15 px-2.5 py-0.5 text-cyan-200">
              Filtered to: <strong className="font-semibold">{focusedModName}</strong>
              {onClearFocusedMod && (
                <button
                  type="button"
                  onClick={onClearFocusedMod}
                  aria-label="Clear mod filter"
                  className="rounded-full p-0.5 text-cyan-300 hover:bg-cyan-500/25 hover:text-white"
                >
                  <X className="h-3 w-3" />
                </button>
              )}
            </span>
          )}
        </div>
      )}

      {/* Header & Primary Action */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-900/60 px-4 py-3">
        <div className="flex items-center gap-2.5">
          <BookOpen className="h-4 w-4 text-cyan-400" />
          <div>
            <h3 className="text-sm font-semibold text-slate-100">
              Script Documentation Check
            </h3>
            <p className="text-xs text-slate-400">
              Compares active mod scripts against Stellaris&apos;s generated{" "}
              <span className="font-mono text-slate-300">effects.log</span> and{" "}
              <span className="font-mono text-slate-300">triggers.log</span>.
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void loadCached()}
            disabled={loading || scanning}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Re-check
          </button>
          <button
            type="button"
            onClick={() => void handleScan()}
            disabled={scanDisabled}
            className="inline-flex items-center gap-1.5 rounded-md bg-cyan-600 px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-cyan-500 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {scanning ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Play className="h-3.5 w-3.5" />
            )}
            Scan Script Docs
          </button>
        </div>
      </div>

      {/* Environment alerts */}
      {vanillaMissing && (
        <div className="flex items-start justify-between gap-3 rounded-lg border border-rose-500/40 bg-rose-950/40 px-3.5 py-2.5 text-xs text-rose-200">
          <div className="flex items-start gap-2">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
            <span>
              Stellaris game directory is not configured or unreadable. Configure{" "}
              <span className="font-mono">game_dir</span> to run script documentation
              checks.
            </span>
          </div>
        </div>
      )}

      {docsMissing && (
        <div className="flex items-start justify-between gap-3 rounded-lg border border-amber-500/40 bg-amber-950/40 px-3.5 py-2.5 text-xs text-amber-200">
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
            <span>
              Script documentation logs were not found. Launch Stellaris once so it
              generates{" "}
              <span className="font-mono">logs/script_documentation/</span>, then click{" "}
              <strong>Re-check</strong> or <strong>Scan Script Docs</strong>.
            </span>
          </div>
        </div>
      )}

      {docsStale && (
        <div className="flex items-start justify-between gap-3 rounded-lg border border-amber-500/40 bg-amber-950/40 px-3.5 py-2.5 text-xs text-amber-200">
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
            <span>
              <span className="font-mono">logs/script_documentation/</span> is older than
              the installed Stellaris executable. Launch Stellaris once to refresh the
              logs, then click <strong>Re-check</strong>.
            </span>
          </div>
        </div>
      )}

      {error && (
        <div className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-950/40 px-3.5 py-2.5 text-xs text-rose-200">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
          <span>{error}</span>
        </div>
      )}

      {/* Body */}
      {!report || !report.scanned ? (
        <div className="rounded-lg border border-slate-800 bg-slate-900/40 px-6 py-10 text-center text-xs text-slate-400">
          {loading
            ? "Loading script documentation status..."
            : "Click Scan Script Docs to check active mods for unknown or misplaced effect and trigger names."}
        </div>
      ) : (
        <>
          {/* Summary KPI strip */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900/60 px-3.5 py-2.5 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 font-mono text-rose-200">
                Unknown: {report.summary.unknown}
              </span>
              <span className="rounded border border-orange-500/40 bg-orange-500/15 px-2 py-0.5 font-mono text-orange-200">
                Wrong Kind: {report.summary.wrong_kind}
              </span>
              <span className="rounded border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 font-mono text-rose-200">
                BOM: {report.summary.bom}
              </span>
              <span className="rounded border border-sky-500/40 bg-sky-500/15 px-2 py-0.5 font-mono text-sky-200">
                Not in Playset: {report.summary.elsewhere}
              </span>
              <span className="rounded border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 font-mono text-amber-200">
                Uncertain: {report.summary.capitalisation + report.summary.unsure}
              </span>
              {report.truncated && (
                <span className="rounded border border-amber-500/40 bg-amber-950/60 px-2 py-0.5 text-amber-200">
                  Showing first {report.findings.length} of {report.total_findings}
                </span>
              )}
            </div>
            <div className="text-[11px] text-slate-400">
              {report.scanned_mod_count} mods • {report.scanned_file_count} files
              {report.skipped_file_count > 0
                ? ` • ${report.skipped_file_count} skipped`
                : ""}{" "}
              • {report.elapsed_ms} ms
            </div>
          </div>

          {/* Filter bar */}
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative flex-1 min-w-[180px]">
              <Search className="pointer-events-none absolute top-2 left-2.5 h-3.5 w-3.5 text-slate-500" />
              <input
                aria-label="Search findings"
                type="text"
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                placeholder="Filter by name, file, or mod..."
                className="w-full rounded-md border border-slate-700 bg-slate-900 py-1.5 pr-3 pl-8 text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
              />
            </div>

            <select
              aria-label="Filter by mod"
              value={modFilter}
              onChange={(e) => setModFilter(e.target.value)}
              className="rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
            >
              <option value="all">All Mods</option>
              {modNames.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>

            <select
              aria-label="Filter by kind"
              value={kindFilter}
              onChange={(e) =>
                setKindFilter(e.target.value as ScriptDocProblem | "all")
              }
              className="rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
            >
              <option value="all">All Kinds</option>
              <option value="unknown">Unknown</option>
              <option value="wrong_kind">Wrong Kind</option>
              <option value="bom">UTF-8 BOM</option>
              <option value="capitalisation">Capitalisation</option>
              <option value="unsure">Unsure</option>
              <option value="elsewhere">Not in Playset</option>
            </select>

            <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-200 select-none">
              <input
                type="checkbox"
                checked={showUncertain}
                onChange={(e) => setShowUncertain(e.target.checked)}
                className="h-3.5 w-3.5 accent-cyan-500"
              />
              Show Uncertain
            </label>
          </div>

          {/* Findings tables */}
          {mainFindings.length === 0 && notInPlaysetFindings.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-2 rounded-lg border border-emerald-500/30 bg-emerald-950/20 py-10 text-xs text-emerald-200">
              <ShieldCheck className="h-5 w-5 text-emerald-400" />
              <span>
                {report.total_findings === 0
                  ? "No script documentation findings in the active playset."
                  : "No findings match the current filters."}
              </span>
            </div>
          ) : (
            <div className="space-y-4">
              {mainFindings.length > 0 && (
                <FindingsTable findings={mainFindings} onInspectMod={onInspectMod} />
              )}

              {notInPlaysetFindings.length > 0 && (
                <section className="space-y-2">
                  <div className="rounded-lg border border-sky-500/30 bg-sky-950/25 px-3.5 py-2 text-xs">
                    <div className="font-semibold text-sky-200">
                      Not defined in this playset ({notInPlaysetFindings.length})
                    </div>
                    <p className="mt-0.5 text-[11px] text-sky-200/80">
                      Call-shaped names not defined by vanilla or any enabled mod. May be
                      removed in this game version or belong to an optional mod that is
                      not enabled.
                    </p>
                  </div>
                  <FindingsTable
                    findings={notInPlaysetFindings}
                    onInspectMod={onInspectMod}
                  />
                </section>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}
