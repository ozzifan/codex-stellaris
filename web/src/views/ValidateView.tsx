import { useCallback, useEffect, useMemo, useRef, useState, type SetStateAction } from "react";
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  BookOpen,
  CheckCircle2,
  CloudDownload,
  Code2,
  FileWarning,
  FlaskConical,
  GitCompareArrows,
  Info,
  Loader2,
  Play,
  Search,
  ShieldAlert,
  Sparkles,
  Trash2,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import { ScriptImpactPanel } from "../components/ScriptImpactPanel";
import { BaselineAuditPanel } from "../components/validate/BaselineAuditPanel";
import { ErrorLogPanel } from "../components/validate/ErrorLogPanel";
import { GameUpdatePanel } from "../components/validate/GameUpdatePanel";
import { ScriptDocPanel } from "../components/validate/ScriptDocPanel";
import type {
  AuditFinding,
  BaselineReport,
  CandidateScore,
  CandidatesReport,
  DisableModResult,
  ErrorLogCompareMode,
  ErrorLogReportResponse,
  ModSummary,
  PlaysetDetail,
  RiskTier,
  Severity,
  VersionDetail,
  WhatIfAddMod,
  WhatIfReport,
} from "../api/types";

export type ValidateSubTab =
  | "baseline"
  | "error-log"
  | "triage"
  | "whatif"
  | "script-impact"
  | "script-docs"
  | "game-update";

/** The What-If sandbox queue and its last report, kept by the parent across tab changes. */
export interface WhatIfState {
  addMods: Record<string, WhatIfAddMod>;
  disableIds: string[];
  result: { playsetKey: string; report: WhatIfReport } | null;
}
export const EMPTY_WHAT_IF: WhatIfState = { addMods: {}, disableIds: [], result: null };

type WhatIfResultTab = "new" | "resolved" | "winners" | "audit";

interface ValidateViewProps {
  activePlayset: PlaysetDetail | null;
  mods: ModSummary[];
  baselineReport: BaselineReport | null;
  baselineLoading: boolean;
  baselineShowIgnored?: boolean;
  onToggleBaselineShowIgnored?: (next: boolean) => void;
  busyAction: string | null;
  onRefreshBaseline: () => void;
  onInspectMod: (registryId: string) => void;
  onJumpToConflicts: (registryId?: string) => void;
  onJumpToPatchBuilder: () => void;
  onRefreshSteam: () => Promise<void>;
  onApplySimulatedOrder: (simulatedEnabledOrder: string[]) => Promise<boolean>;
  enabledModIds?: Set<string>;
  onDisableMod?: (registryId: string) => Promise<DisableModResult>;
  onEnableMods?: (registryIds: string[]) => Promise<boolean>;
  subTab?: ValidateSubTab;
  onSubTabChange?: (tab: ValidateSubTab) => void;
  whatIf?: WhatIfState;
  onWhatIfChange?: (update: SetStateAction<WhatIfState>) => void;
  /** Changes after each re-index, which drops the cached script reports. */
  indexEpoch?: number;
}

const TIER_OPTIONS: { value: RiskTier | "all"; label: string }[] = [
  { value: "all", label: "All" },
  { value: "Blocked", label: "Blocked" },
  { value: "Conflict", label: "Conflict" },
  { value: "Caution", label: "Caution" },
  { value: "Clean", label: "Clean" },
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

function tierBadge(tier: RiskTier): string {
  switch (tier) {
    case "Blocked":
      return "border-rose-500/50 bg-rose-500/15 text-rose-300";
    case "Conflict":
      return "border-orange-500/50 bg-orange-500/15 text-orange-300";
    case "Caution":
      return "border-amber-500/50 bg-amber-500/15 text-amber-300";
    case "Clean":
      return "border-emerald-500/50 bg-emerald-500/15 text-emerald-300";
  }
}

function versionDetailBadge(detail: VersionDetail): { label: string; cls: string } {
  switch (detail) {
    case "major_older":
      return { label: "Major Older", cls: "border-rose-500/40 bg-rose-500/15 text-rose-300" };
    case "minor_older":
      return { label: "Minor Older", cls: "border-amber-500/40 bg-amber-500/15 text-amber-300" };
    case "compatible":
      return { label: "Compatible", cls: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300" };
    case "newer":
      return { label: "Newer", cls: "border-sky-500/40 bg-sky-500/15 text-sky-300" };
    case "invalid":
      return { label: "Invalid Ver", cls: "border-amber-500/40 bg-amber-500/15 text-amber-300" };
    case "unknown":
      return { label: "Unknown Ver", cls: "border-slate-700 bg-slate-800/70 text-slate-300" };
  }
}

function isMissingOnDisk(c: CandidateScore): boolean {
  return c.reasons.includes("Mod files missing on disk");
}

function formatUnixDate(ts: number | null): string {
  if (!ts) return "—";
  try {
    return new Date(ts * 1000).toLocaleDateString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
    });
  } catch {
    return "—";
  }
}

export function ValidateView({
  activePlayset,
  mods,
  baselineReport,
  baselineLoading,
  baselineShowIgnored = false,
  onToggleBaselineShowIgnored,
  busyAction,
  onRefreshBaseline,
  onInspectMod,
  onJumpToConflicts,
  onJumpToPatchBuilder,
  onRefreshSteam,
  onApplySimulatedOrder,
  enabledModIds,
  onDisableMod,
  onEnableMods,
  subTab: controlledSubTab,
  onSubTabChange,
  whatIf: controlledWhatIf,
  onWhatIfChange,
  indexEpoch,
}: ValidateViewProps) {
  const [localSubTab, setLocalSubTab] = useState<ValidateSubTab>("baseline");
  const subTab = controlledSubTab ?? localSubTab;

  // Error Log state
  const [errorLogReport, setErrorLogReport] = useState<ErrorLogReportResponse | null>(null);
  const [errorLogLoading, setErrorLogLoading] = useState(false);
  const [errorLogError, setErrorLogError] = useState<string | null>(null);
  const [errorLogCompareMode, setErrorLogCompareMode] = useState<ErrorLogCompareMode>("auto");
  const [errorLogPinning, setErrorLogPinning] = useState(false);
  const [errorLogShowUnchanged, setErrorLogShowUnchanged] = useState(false);
  const [errorLogDeduped, setErrorLogDeduped] = useState(true);
  const [focusedErrorModId, setFocusedErrorModId] = useState<string | null>(null);
  const [cameFromBaseline, setCameFromBaseline] = useState(false);
  const [errorLogBackTarget, setErrorLogBackTarget] = useState<ValidateSubTab | null>(null);
  const [focusedScriptDocModId, setFocusedScriptDocModId] = useState<string | null>(null);
  const [scriptDocBackTarget, setScriptDocBackTarget] = useState<ValidateSubTab | null>(null);
  const [scriptDocUncertainToken, setScriptDocUncertainToken] = useState(0);
  const errorLogReqSeqRef = useRef(0);
  const skipNextErrorLogFetchRef = useRef(false);

  const setSubTab = (tab: ValidateSubTab) => {
    if (tab !== "error-log") {
      setCameFromBaseline(false);
      setErrorLogBackTarget(null);
      setFocusedErrorModId(null);
    }
    if (tab !== "script-docs") {
      setFocusedScriptDocModId(null);
      setScriptDocBackTarget(null);
    }
    if (controlledSubTab === undefined) {
      setLocalSubTab(tab);
    }
    onSubTabChange?.(tab);
  };

  // Baseline filters
  const [severityFilter, setSeverityFilter] = useState<Severity | "all">("all");
  const [categoryFilter, setCategoryFilter] = useState<string>("all");
  const [baselineSearch, setBaselineSearch] = useState("");

  // Disabled-Mod Triage state
  const [candidatesReport, setCandidatesReport] = useState<CandidatesReport | null>(null);
  const [triageLoading, setTriageLoading] = useState(false);
  const [triageScanning, setTriageScanning] = useState(false);
  const [triageError, setTriageError] = useState<string | null>(null);
  const [tierFilter, setTierFilter] = useState<RiskTier | "all">("all");
  const [confirmedOnly, setConfirmedOnly] = useState(false);
  const [triageSearch, setTriageSearch] = useState("");

  // What-If Sandbox state
  const [localWhatIf, setLocalWhatIf] = useState(EMPTY_WHAT_IF);
  const whatIf = controlledWhatIf ?? localWhatIf;
  const setWhatIf = onWhatIfChange ?? setLocalWhatIf;
  const { addMods: selectedAddMods, disableIds: disableModIds } = whatIf;
  const setSelectedAddMods = (
    update: (prev: WhatIfState["addMods"]) => WhatIfState["addMods"],
  ) => setWhatIf((prev) => ({ ...prev, addMods: update(prev.addMods), result: null }));
  const setDisableModIds = (update: (prev: string[]) => string[]) =>
    setWhatIf((prev) => ({ ...prev, disableIds: update(prev.disableIds), result: null }));
  const [activeModSearch, setActiveModSearch] = useState("");
  const [manualAddQuery, setManualAddQuery] = useState("");
  // A simulation is only valid for the playset revision it was run against.
  const playsetKey = activePlayset ? `${activePlayset.slug}@${activePlayset.updated_at}` : "";
  const whatIfReport = whatIf.result?.playsetKey === playsetKey ? whatIf.result.report : null;
  const [whatIfLoading, setWhatIfLoading] = useState(false);
  const [whatIfError, setWhatIfError] = useState<string | null>(null);
  const [whatIfResultTab, setWhatIfResultTab] = useState<WhatIfResultTab>("new");
  const [applyingSimulation, setApplyingSimulation] = useState(false);
  const [enablingTriage, setEnablingTriage] = useState(false);
  const [enablingIds, setEnablingIds] = useState<Set<string> | null>(null);
  const candidatesReqSeqRef = useRef(0);
  const candidatesScannedRef = useRef(false);
  const prevIndexEpochRef = useRef(indexEpoch);

  const modNameMap = useMemo(() => {
    const map = new Map<string, ModSummary>();
    for (const m of mods) {
      map.set(m.registry_id, m);
    }
    return map;
  }, [mods]);

  const loadCachedCandidates = useCallback(async () => {
    const seq = ++candidatesReqSeqRef.current;
    setTriageLoading(true);
    setTriageScanning(false);
    setTriageError(null);
    try {
      const res = await api.fetchValidateCandidates();
      if (seq !== candidatesReqSeqRef.current) return;
      candidatesScannedRef.current = res.scanned;
      setCandidatesReport(res);
    } catch (err) {
      if (seq !== candidatesReqSeqRef.current) return;
      setTriageError(err instanceof ApiError ? err.detail : "Failed to load candidate triage.");
    } finally {
      if (seq === candidatesReqSeqRef.current) {
        setTriageLoading(false);
      }
    }
  }, []);

  const handleScanCandidates = useCallback(async () => {
    const seq = ++candidatesReqSeqRef.current;
    setTriageScanning(true);
    setTriageLoading(false);
    setTriageError(null);
    try {
      const res = await api.scanValidateCandidates();
      if (seq !== candidatesReqSeqRef.current) return;
      candidatesScannedRef.current = res.scanned;
      setCandidatesReport(res);
    } catch (err) {
      if (seq !== candidatesReqSeqRef.current) return;
      setTriageError(err instanceof ApiError ? err.detail : "Failed to scan disabled mods.");
    } finally {
      if (seq === candidatesReqSeqRef.current) {
        setTriageScanning(false);
      }
    }
  }, []);

  useEffect(() => {
    void loadCachedCandidates();
  }, [loadCachedCandidates, activePlayset?.slug]);

  const fetchErrorLog = useCallback(async (mode: ErrorLogCompareMode) => {
    const seq = ++errorLogReqSeqRef.current;
    setErrorLogLoading(true);
    setErrorLogError(null);
    try {
      const res = await api.getErrorLogReport(mode);
      if (seq !== errorLogReqSeqRef.current) return;
      setErrorLogReport(res);
    } catch (err) {
      if (seq !== errorLogReqSeqRef.current) return;
      if (
        err instanceof ApiError &&
        err.status === 404 &&
        (mode === "last_run" || mode === "pinned")
      ) {
        skipNextErrorLogFetchRef.current = true;
        setErrorLogCompareMode("auto");
        void fetchErrorLog("auto");
        return;
      }
      setErrorLogError(err instanceof ApiError ? err.detail : "Failed to load error log report.");
    } finally {
      if (seq === errorLogReqSeqRef.current) {
        setErrorLogLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    if (skipNextErrorLogFetchRef.current) {
      skipNextErrorLogFetchRef.current = false;
      return;
    }
    void fetchErrorLog(errorLogCompareMode);
  }, [fetchErrorLog, errorLogCompareMode, activePlayset?.slug, indexEpoch]);

  const handlePinCurrentLog = useCallback(async () => {
    const seq = ++errorLogReqSeqRef.current;
    setErrorLogPinning(true);
    setErrorLogError(null);
    const attempt = async (force: boolean): Promise<void> => {
      try {
        const res = await api.pinErrorLogBaseline(force);
        if (seq !== errorLogReqSeqRef.current) return;
        setErrorLogReport(res);
        if (errorLogCompareMode !== "pinned") {
          skipNextErrorLogFetchRef.current = true;
          setErrorLogCompareMode("pinned");
        }
        onRefreshBaseline();
      } catch (err) {
        if (seq !== errorLogReqSeqRef.current) return;
        if (
          !force &&
          err instanceof ApiError &&
          err.status === 409 &&
          err.code === "stale_error_log"
        ) {
          const proceed = window.confirm(`${err.detail}\n\nPin this log anyway?`);
          if (!proceed) return;
          await attempt(true);
          return;
        }
        throw err;
      }
    };
    try {
      await attempt(false);
    } catch (err) {
      if (seq !== errorLogReqSeqRef.current) return;
      setErrorLogError(err instanceof ApiError ? err.detail : "Failed to pin baseline.");
    } finally {
      if (seq === errorLogReqSeqRef.current) {
        setErrorLogPinning(false);
      }
    }
  }, [errorLogCompareMode, onRefreshBaseline]);

  const handleClearPin = useCallback(async () => {
    const seq = ++errorLogReqSeqRef.current;
    setErrorLogPinning(true);
    setErrorLogError(null);
    try {
      const res = await api.clearErrorLogPin();
      if (seq !== errorLogReqSeqRef.current) return;
      setErrorLogReport(res);
      if (errorLogCompareMode !== "auto") {
        skipNextErrorLogFetchRef.current = true;
        setErrorLogCompareMode("auto");
      }
      onRefreshBaseline();
    } catch (err) {
      if (seq !== errorLogReqSeqRef.current) return;
      setErrorLogError(err instanceof ApiError ? err.detail : "Failed to clear pinned baseline.");
    } finally {
      if (seq === errorLogReqSeqRef.current) {
        setErrorLogPinning(false);
      }
    }
  }, [errorLogCompareMode, onRefreshBaseline]);

  const handleRefreshErrorLog = useCallback(() => {
    void fetchErrorLog(errorLogCompareMode);
    onRefreshBaseline();
  }, [fetchErrorLog, errorLogCompareMode, onRefreshBaseline]);

  const handleErrorLogDisableMod = useCallback(
    async (registryId: string): Promise<DisableModResult> => {
      if (!onDisableMod) return { ok: false, error: "Disable not available." };
      const res = await onDisableMod(registryId);
      if (res.ok) {
        void fetchErrorLog(errorLogCompareMode);
      }
      return res;
    },
    [onDisableMod, fetchErrorLog, errorLogCompareMode],
  );

  const handleJumpToErrorLog = (registryId: string) => {
    setCameFromBaseline(true);
    setErrorLogBackTarget("baseline");
    setFocusedErrorModId(registryId);
    const matchingGroup = errorLogReport?.mod_groups.find((g) => g.registry_id === registryId);
    if (matchingGroup && matchingGroup.new_unique === 0) {
      setErrorLogShowUnchanged(true);
    }
    setSubTab("error-log");
  };

  const handleJumpToErrorLogFromGameUpdate = (registryId: string) => {
    setCameFromBaseline(true);
    setErrorLogBackTarget("game-update");
    setFocusedErrorModId(registryId);
    const matchingGroup = errorLogReport?.mod_groups.find((g) => g.registry_id === registryId);
    if (matchingGroup && matchingGroup.new_unique === 0) {
      setErrorLogShowUnchanged(true);
    }
    setSubTab("error-log");
  };

  const handleJumpToScriptDocsFromGameUpdate = (registryId: string) => {
    setScriptDocBackTarget("game-update");
    setFocusedScriptDocModId(registryId);
    setScriptDocUncertainToken((prev) => prev + 1);
    setSubTab("script-docs");
  };

  const errorLogTabBadge = useMemo(() => {
    const meta = baselineReport?.error_log_summary;
    if (meta) {
      if (!meta.log_available) return null;
      if (meta.has_baseline) {
        return meta.active_new_unique > 0
          ? {
              label: `${meta.active_new_unique} new`,
              cls: "bg-amber-500/20 text-amber-200 ring-1 ring-amber-500/35",
            }
          : {
              label: "0 new",
              cls: "bg-emerald-500/20 text-emerald-200 ring-1 ring-emerald-500/35",
            };
      }
      return {
        label: `${meta.active_total_unique}`,
        cls: "bg-slate-800 text-slate-300",
      };
    }
    if (!errorLogReport?.log_available) return null;
    const autoMode = errorLogReport.baselines.pinned
      ? "pinned"
      : errorLogReport.baselines.last_run
        ? "last_run"
        : "all";
    if (errorLogReport.compare_mode !== autoMode) return null;
    const total =
      errorLogReport.summary.active_new_unique + errorLogReport.summary.active_unchanged_unique;
    if (autoMode !== "all") {
      return errorLogReport.summary.active_new_unique > 0
        ? {
            label: `${errorLogReport.summary.active_new_unique} new`,
            cls: "bg-amber-500/20 text-amber-200 ring-1 ring-amber-500/35",
          }
        : {
            label: "0 new",
            cls: "bg-emerald-500/20 text-emerald-200 ring-1 ring-emerald-500/35",
          };
    }
    return { label: `${total}`, cls: "bg-slate-800 text-slate-300" };
  }, [baselineReport?.error_log_summary, errorLogReport]);

  useEffect(() => {
    if (prevIndexEpochRef.current === indexEpoch) return;
    prevIndexEpochRef.current = indexEpoch;
    if (candidatesScannedRef.current) {
      void handleScanCandidates();
    } else {
      void loadCachedCandidates();
    }
  }, [indexEpoch, handleScanCandidates, loadCachedCandidates]);

  const handleRefreshSteamAndTriage = async () => {
    await onRefreshSteam();
    if (candidatesScannedRef.current || candidatesReport?.scanned) {
      await handleScanCandidates();
    } else {
      await loadCachedCandidates();
    }
  };

  // Filtered baseline findings
  const filteredFindings = useMemo(() => {
    if (!baselineReport) return [];
    const q = baselineSearch.trim().toLowerCase();
    return baselineReport.findings.filter((f) => {
      if (severityFilter !== "all" && f.severity !== severityFilter) return false;
      if (categoryFilter !== "all" && f.category !== categoryFilter) return false;
      if (q) {
        const hay = `${f.code} ${f.title} ${f.detail} ${f.registry_ids.join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [baselineReport, severityFilter, categoryFilter, baselineSearch]);

  // Filtered candidate items
  const filteredCandidates = useMemo(() => {
    if (!candidatesReport) return [];
    const q = triageSearch.trim().toLowerCase();
    return candidatesReport.items.filter((c) => {
      if (tierFilter !== "all" && c.risk_tier !== tierFilter) return false;
      if (confirmedOnly && !c.confirmed_for_game) return false;
      if (q) {
        const hay = `${c.name} ${c.registry_id} ${c.reasons.join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [candidatesReport, tierFilter, confirmedOnly, triageSearch]);

  // Active enabled mods for What-If disable picker
  const activeEnabledMods = useMemo(() => {
    if (!activePlayset) return [];
    return activePlayset.items
      .filter((item) => item.type === "mod" && item.enabled && item.registry_id)
      .map((item, idx) => {
        const regId = item.registry_id as string;
        const mod = modNameMap.get(regId);
        return {
          index: idx,
          registry_id: regId,
          name: mod?.name ?? regId,
        };
      });
  }, [activePlayset, modNameMap]);

  const filteredActiveMods = useMemo(() => {
    const q = activeModSearch.trim().toLowerCase();
    if (!q) return activeEnabledMods;
    return activeEnabledMods.filter(
      (m) => m.name.toLowerCase().includes(q) || m.registry_id.toLowerCase().includes(q),
    );
  }, [activeEnabledMods, activeModSearch]);

  // Disabled/unlisted mods available for manual add in What-If
  const availableAddableMods = useMemo(() => {
    const activeSet = new Set(activeEnabledMods.map((m) => m.registry_id));
    const q = manualAddQuery.trim().toLowerCase();
    return mods
      .filter((m) => !activeSet.has(m.registry_id) && !selectedAddMods[m.registry_id])
      .filter((m) =>
        q
          ? m.name.toLowerCase().includes(q) || m.registry_id.toLowerCase().includes(q)
          : true,
      )
      .slice(0, 30);
  }, [mods, activeEnabledMods, selectedAddMods, manualAddQuery]);

  const selectedAddList = useMemo(() => Object.values(selectedAddMods), [selectedAddMods]);

  const missingOnDiskIds = useMemo(() => {
    const ids = new Set<string>();
    for (const c of candidatesReport?.items ?? []) {
      if (isMissingOnDisk(c)) ids.add(c.registry_id);
    }
    return ids;
  }, [candidatesReport]);

  const enableableSelectedIds = useMemo(
    () => Object.keys(selectedAddMods).filter((id) => !missingOnDiskIds.has(id)),
    [selectedAddMods, missingOnDiskIds],
  );

  const handleEnableCandidateIds = async (ids: string[], bulk = false) => {
    if (ids.length === 0 || !onEnableMods || !activePlayset || enablingTriage) return;
    setEnablingTriage(true);
    setEnablingIds(bulk ? null : new Set(ids));
    let enabledOk: boolean;
    try {
      enabledOk = await onEnableMods(ids);
      if (enabledOk) {
        const enabledSet = new Set(ids);
        setSelectedAddMods((prev) => {
          const next = { ...prev };
          for (const id of enabledSet) {
            delete next[id];
          }
          return next;
        });
      }
    } finally {
      setEnablingTriage(false);
      setEnablingIds(null);
    }
    if (enabledOk) {
      void (candidatesScannedRef.current ? handleScanCandidates() : loadCachedCandidates());
    }
  };

  const toggleCandidateForWhatIf = (candidate: CandidateScore) => {
    setSelectedAddMods((prev) => {
      const next = { ...prev };
      if (next[candidate.registry_id]) {
        delete next[candidate.registry_id];
      } else {
        next[candidate.registry_id] = {
          registry_id: candidate.registry_id,
          placement: "bottom",
          target_index: null,
        };
      }
      return next;
    });
  };

  const addModToWhatIf = (registryId: string) => {
    setSelectedAddMods((prev) => ({
      ...prev,
      [registryId]: {
        registry_id: registryId,
        placement: "bottom",
        target_index: null,
      },
    }));
  };

  const updateAddModPlacement = (
    registryId: string,
    placement: "bottom" | "top" | "index",
    targetIndex?: number | null,
  ) => {
    setSelectedAddMods((prev) => {
      const existing = prev[registryId];
      if (!existing) return prev;
      return {
        ...prev,
        [registryId]: {
          ...existing,
          placement,
          target_index: placement === "index" ? (targetIndex ?? 0) : null,
        },
      };
    });
  };

  const removeAddMod = (registryId: string) => {
    setSelectedAddMods((prev) => {
      const next = { ...prev };
      delete next[registryId];
      return next;
    });
  };

  const toggleDisableMod = (registryId: string) => {
    setDisableModIds((prev) =>
      prev.includes(registryId) ? prev.filter((id) => id !== registryId) : [...prev, registryId],
    );
  };

  const handleRunSimulation = async () => {
    setWhatIfLoading(true);
    setWhatIfError(null);
    try {
      const res = await api.runWhatIfSimulation({
        add_mods: selectedAddList,
        disable_mods: disableModIds,
        reorder_moves: [],
      });
      // Drop the report if the queue was edited while the simulation ran.
      setWhatIf((prev) =>
        prev.addMods === selectedAddMods && prev.disableIds === disableModIds
          ? { ...prev, result: { playsetKey, report: res } }
          : prev,
      );
    } catch (err) {
      setWhatIfError(err instanceof ApiError ? err.detail : "What-If simulation failed.");
    } finally {
      setWhatIfLoading(false);
    }
  };

  const handleApplySimulation = async () => {
    if (!whatIfReport) return;
    setApplyingSimulation(true);
    try {
      const ok = await onApplySimulatedOrder(whatIfReport.simulated_enabled_order);
      if (ok) {
        setWhatIf(EMPTY_WHAT_IF);
      }
    } finally {
      setApplyingSimulation(false);
    }
  };

  const healthScore = baselineReport?.summary.health_score ?? 100;
  const healthColor =
    healthScore >= 85
      ? "text-emerald-300"
      : healthScore >= 60
        ? "text-amber-300"
        : "text-rose-300";

  return (
    <div className="space-y-4">
      {/* Sub-tab Navigation */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-900/60 px-3 py-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => setSubTab("baseline")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
              subTab === "baseline"
                ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
            }`}
          >
            <Activity className="h-3.5 w-3.5" />
            Baseline Health
            {baselineReport && (
              <span className="rounded-full bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                {baselineReport.summary.total_findings}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => setSubTab("error-log")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
              subTab === "error-log"
                ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
            }`}
          >
            <FileWarning className="h-3.5 w-3.5" />
            Error Log
            {errorLogTabBadge && (
              <span
                className={`rounded-full px-1.5 py-0.5 font-mono text-[10px] ${errorLogTabBadge.cls}`}
              >
                {errorLogTabBadge.label}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => setSubTab("triage")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
              subTab === "triage"
                ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
            }`}
          >
            <ShieldAlert className="h-3.5 w-3.5" />
            Disabled-Mod Triage
            {candidatesReport && (
              <span className="rounded-full bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                {candidatesReport.total_candidates}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => setSubTab("whatif")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
              subTab === "whatif"
                ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
            }`}
          >
            <FlaskConical className="h-3.5 w-3.5" />
            What-If Sandbox
            {(selectedAddList.length > 0 || disableModIds.length > 0) && (
              <span className="rounded-full bg-cyan-500/20 px-1.5 py-0.5 font-mono text-[10px] text-cyan-300">
                {selectedAddList.length + disableModIds.length} queued
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => setSubTab("script-impact")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
              subTab === "script-impact"
                ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
            }`}
          >
            <Code2 className="h-3.5 w-3.5" />
            Script Impact
          </button>

          <button
            type="button"
            onClick={() => setSubTab("script-docs")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
              subTab === "script-docs"
                ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
            }`}
          >
            <BookOpen className="h-3.5 w-3.5" />
            Script Docs
          </button>

          <button
            type="button"
            onClick={() => setSubTab("game-update")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
              subTab === "game-update"
                ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
            }`}
          >
            <GitCompareArrows className="h-3.5 w-3.5" />
            Game Update
          </button>
        </div>

        <div className="text-[11px] text-slate-400">
          {activePlayset ? (
            <>
              Active Playset:{" "}
              <span className="font-semibold text-slate-200">{activePlayset.name}</span>
            </>
          ) : (
            "No active playset"
          )}
        </div>
      </div>

      {/* 1. BASELINE HEALTH SUB-TAB */}
      {subTab === "baseline" && (
        <BaselineAuditPanel
          baselineReport={baselineReport}
          baselineLoading={baselineLoading}
          healthColor={healthColor}
          severityFilter={severityFilter}
          onSeverityFilterChange={(v) => setSeverityFilter(v as Severity | "all")}
          categoryFilter={categoryFilter}
          onCategoryFilterChange={setCategoryFilter}
          baselineSearch={baselineSearch}
          onBaselineSearchChange={setBaselineSearch}
          filteredFindings={filteredFindings}
          modNameMap={modNameMap}
          onRefreshBaseline={onRefreshBaseline}
          onInspectMod={onInspectMod}
          onJumpToConflicts={onJumpToConflicts}
          onJumpToPatchBuilder={onJumpToPatchBuilder}
          onJumpToErrorLog={handleJumpToErrorLog}
          showIgnored={baselineShowIgnored}
          onToggleShowIgnored={onToggleBaselineShowIgnored}
          enabledModIds={enabledModIds}
          onDisableMod={onDisableMod}
        />
      )}

      {/* 1b. ERROR LOG SUB-TAB */}
      {subTab === "error-log" && (
        <ErrorLogPanel
          report={errorLogReport}
          loading={errorLogLoading}
          error={errorLogError}
          compareMode={errorLogCompareMode}
          onCompareModeChange={setErrorLogCompareMode}
          pinning={errorLogPinning}
          onPinCurrentLog={() => void handlePinCurrentLog()}
          onClearPin={() => void handleClearPin()}
          onRefresh={handleRefreshErrorLog}
          modNameMap={modNameMap}
          enabledModIds={enabledModIds}
          onInspectMod={onInspectMod}
          onDisableMod={onDisableMod ? handleErrorLogDisableMod : undefined}
          showUnchanged={errorLogShowUnchanged}
          onToggleShowUnchanged={setErrorLogShowUnchanged}
          deduped={errorLogDeduped}
          onToggleDeduped={setErrorLogDeduped}
          focusedModId={focusedErrorModId}
          onClearFocusedMod={() => setFocusedErrorModId(null)}
          cameFromBaseline={cameFromBaseline}
          onBackToBaseline={() => setSubTab(errorLogBackTarget ?? "baseline")}
          backLabel={
            errorLogBackTarget === "game-update" ? "Back to Game Update" : undefined
          }
        />
      )}

      {/* 2. DISABLED-MOD TRIAGE SUB-TAB */}
      {subTab === "triage" && (
        <div className="space-y-4">
          {/* Action Bar */}
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-900/60 p-3">
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => void handleScanCandidates()}
                disabled={triageScanning}
                className="inline-flex items-center gap-1.5 rounded-md bg-cyan-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
              >
                {triageScanning ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Sparkles className="h-3.5 w-3.5" />
                )}
                {triageScanning ? "Scanning Disabled Mods..." : "Scan Disabled Mods"}
              </button>

              <button
                type="button"
                onClick={() => void handleRefreshSteamAndTriage()}
                disabled={busyAction === "steam" || triageScanning}
                className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
              >
                <CloudDownload
                  className={`h-3.5 w-3.5 ${busyAction === "steam" ? "animate-pulse" : ""}`}
                />
                Refresh Steam
              </button>

              {selectedAddList.length > 0 && (
                <button
                  type="button"
                  onClick={() => setSubTab("whatif")}
                  className="inline-flex items-center gap-1.5 rounded-md border border-cyan-500/40 bg-cyan-500/15 px-3 py-1.5 text-xs font-semibold text-cyan-200 hover:bg-cyan-500/25"
                >
                  <FlaskConical className="h-3.5 w-3.5" />
                  Simulate {selectedAddList.length} Selected
                  <ArrowRight className="h-3.5 w-3.5" />
                </button>
              )}

              {enableableSelectedIds.length > 0 && (
                <button
                  type="button"
                  disabled={enablingTriage || !activePlayset || !onEnableMods}
                  onClick={() => void handleEnableCandidateIds(enableableSelectedIds, true)}
                  title={!activePlayset ? "No active playset" : undefined}
                  className="inline-flex items-center gap-1.5 rounded-md border border-emerald-500/40 bg-emerald-600/20 px-3 py-1.5 text-xs font-semibold text-emerald-200 hover:bg-emerald-600/30 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {enablingTriage && enablingIds === null ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Play className="h-3.5 w-3.5" />
                  )}
                  {enablingTriage && enablingIds === null
                    ? "Enabling…"
                    : `Enable Selected (${enableableSelectedIds.length})`}
                </button>
              )}
            </div>

            {candidatesReport && (
              <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
                <span>
                  Scanned{" "}
                  <span className="font-mono text-slate-200">
                    {candidatesReport.scanned_count}/{candidatesReport.total_candidates}
                  </span>
                </span>
              </div>
            )}
          </div>

          {triageError && (
            <div className="flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
              <AlertCircle className="h-4 w-4 text-rose-400" />
              <span>{triageError}</span>
            </div>
          )}

          {/* Filters */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900/50 p-3">
            <div className="flex flex-wrap items-center gap-1.5">
              {TIER_OPTIONS.map((opt) => {
                const count =
                  opt.value === "all"
                    ? candidatesReport?.scanned_count ?? 0
                    : candidatesReport?.tier_counts?.[opt.value] ?? 0;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => setTierFilter(opt.value)}
                    className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition ${
                      tierFilter === opt.value
                        ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                        : "bg-slate-800/70 text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    <span>{opt.label}</span>
                    {candidatesReport?.scanned && (
                      <span className="rounded bg-slate-900/70 px-1 font-mono text-[10px] text-slate-300">
                        {count}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>

            <div className="flex flex-wrap items-center gap-3">
              <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-slate-300">
                <input
                  type="checkbox"
                  checked={confirmedOnly}
                  onChange={(e) => setConfirmedOnly(e.target.checked)}
                  className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-900 text-cyan-500 focus:ring-cyan-500"
                />
                Mentions Game Version
              </label>

              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
                <input
                  aria-label="Search mods"
                  type="text"
                  value={triageSearch}
                  onChange={(e) => setTriageSearch(e.target.value)}
                  placeholder="Search disabled mods..."
                  className="w-56 rounded-md border border-slate-700 bg-slate-950 py-1 pl-8 pr-2.5 text-xs text-slate-200 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
                />
              </div>
            </div>
          </div>

          {/* Candidate Rows */}
          {triageLoading && !candidatesReport ? (
            <div className="flex items-center justify-center gap-2 rounded-lg border border-slate-800 bg-slate-900/40 py-12 text-xs text-slate-400">
              <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
              Loading disabled-mod triage...
            </div>
          ) : !candidatesReport?.scanned ? (
            <div className="flex flex-col items-center justify-center gap-3 rounded-lg border border-dashed border-slate-700 bg-slate-900/40 py-14 text-center">
              <ShieldAlert className="h-8 w-8 text-slate-400" />
              <div className="text-sm font-semibold text-slate-200">
                {candidatesReport?.total_candidates ?? 0} disabled or unlisted mod(s) ready to scan
              </div>
              <div className="max-w-md text-xs text-slate-400">
                Click <span className="font-semibold text-cyan-300">Scan Disabled Mods</span> to
                index and score disabled mods on demand (cached in{" "}
                <code className="text-slate-300">.stellariscodex_cache/</code>).
              </div>
            </div>
          ) : filteredCandidates.length === 0 ? (
            <div className="rounded-lg border border-slate-800 bg-slate-900/40 py-10 text-center text-xs text-slate-400">
              No disabled mods match the current filters.
            </div>
          ) : (
            <div className="space-y-2">
              {filteredCandidates.map((c) => {
                const checked = Boolean(selectedAddMods[c.registry_id]);
                const verBadge = versionDetailBadge(c.version_detail);
                const missingOnDisk = isMissingOnDisk(c);
                const enableDisabled =
                  !activePlayset || !onEnableMods || enablingTriage || missingOnDisk;
                const isEnablingThis = enablingTriage && Boolean(enablingIds?.has(c.registry_id));
                const enableTitle = missingOnDisk
                  ? "Mod files are missing on disk"
                  : !activePlayset
                    ? "No active playset"
                    : `Enable ${c.name} in ${activePlayset.name}`;

                return (
                  <div
                    key={c.registry_id}
                    tabIndex={0}
                    onClick={() => onInspectMod(c.registry_id)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && e.target === e.currentTarget) {
                        e.preventDefault();
                        onInspectMod(c.registry_id);
                      }
                    }}
                    className={`group cursor-pointer rounded-lg border p-3 transition focus:outline-none focus:ring-1 focus:ring-inset focus:ring-cyan-400/70 ${
                      checked
                        ? "border-cyan-500/50 bg-cyan-950/20 hover:bg-cyan-950/35"
                        : "border-slate-800 bg-slate-900/60 hover:border-slate-600 hover:bg-slate-800/70"
                    }`}
                  >
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="flex min-w-0 flex-1 items-start gap-3">
                        <label
                          onClick={(e) => e.stopPropagation()}
                          className="mt-0.5 flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-400"
                          title="Select for What-If simulation"
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            aria-label={`Select ${c.name} for What-If simulation`}
                            onChange={() => toggleCandidateForWhatIf(c)}
                            className="h-4 w-4 rounded border-slate-600 bg-slate-900 text-cyan-500 focus:ring-cyan-500"
                          />
                        </label>

                        <div className="space-y-1.5">
                          <div className="flex flex-wrap items-center gap-2">
                            <span
                              className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${tierBadge(c.risk_tier)}`}
                            >
                              {c.risk_tier}
                            </span>

                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                onInspectMod(c.registry_id);
                              }}
                              className="cursor-pointer text-left text-sm font-semibold text-slate-100 group-hover:text-cyan-300 hover:underline"
                            >
                              {c.name}
                            </button>

                            <span
                              className={`rounded border px-1.5 py-0.5 text-[10px] ${verBadge.cls}`}
                              title={`supported_version: ${c.supported_version || "none"}`}
                            >
                              {c.supported_version || "?"} · {verBadge.label}
                            </span>

                            {c.confirmed_for_game && (
                              <span
                                title={c.confirmed_snippet || "Game version mentioned in the Steam description"}
                                className="inline-flex items-center gap-1 rounded border border-emerald-500/40 bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300"
                              >
                                <CheckCircle2 className="h-3 w-3" />
                                Mentions this version
                              </span>
                            )}

                            {c.author_warning && (
                              <span
                                title={c.warning_snippet || "Author deprecation warning"}
                                className="inline-flex items-center gap-1 rounded border border-rose-500/40 bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-medium text-rose-300"
                              >
                                <AlertTriangle className="h-3 w-3" />
                                Author Warning
                              </span>
                            )}

                            {c.steam_delisted && (
                              <span
                                title="Steam's public API returns no details for this mod. It may be unlisted, hidden or removed, so Codex can't check it for updates."
                                className="inline-flex items-center gap-1 rounded border border-slate-600/70 bg-slate-800/80 px-1.5 py-0.5 text-[10px] font-medium text-slate-300"
                              >
                                <Info className="h-3 w-3 text-slate-400" />
                                No Workshop details
                              </span>
                            )}

                            {c.is_outdated && (
                              <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
                                Stale
                              </span>
                            )}

                            {c.in_playset && (
                              <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                                In Playset (Disabled)
                              </span>
                            )}
                          </div>

                          {c.reasons.length > 0 && (
                            <div className="text-xs text-slate-300">{c.reasons.join(" · ")}</div>
                          )}

                          <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-slate-400">
                            <span>
                              Obj Conflicts:{" "}
                              <strong className="text-slate-200">{c.mod_object_conflicts}</strong>
                            </span>
                            <span>
                              File Conflicts:{" "}
                              <strong className="text-slate-200">{c.mod_file_conflicts}</strong>
                            </span>
                            <span>
                              Assets: <strong className="text-slate-200">{c.asset_conflicts}</strong>
                            </span>
                            <span>
                              Vanilla Overrides:{" "}
                              <strong className="text-slate-200">{c.vanilla_overrides}</strong>
                            </span>
                            <span>
                              Steam Updated:{" "}
                              <strong className="text-slate-200">
                                {formatUnixDate(c.steam_updated_at)}
                              </strong>
                            </span>
                          </div>
                        </div>
                      </div>

                      <button
                        type="button"
                        disabled={enableDisabled}
                        title={enableTitle}
                        onClick={(e) => {
                          e.stopPropagation();
                          void handleEnableCandidateIds([c.registry_id]);
                        }}
                        className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-emerald-500/40 bg-emerald-600/20 px-2.5 py-1 text-xs font-semibold text-emerald-200 hover:bg-emerald-600/30 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        {isEnablingThis ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Play className="h-3.5 w-3.5" />
                        )}
                        {isEnablingThis ? "Enabling…" : "Enable"}
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* 3. WHAT-IF SANDBOX SUB-TAB */}
      {subTab === "whatif" && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {/* Left: Mods to Add */}
            <div className="space-y-3 rounded-lg border border-slate-800 bg-slate-900/60 p-3.5">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                  Simulate Adding Disabled Mods ({selectedAddList.length})
                </h3>
                {selectedAddList.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setSelectedAddMods(() => ({}))}
                    className="text-[11px] text-slate-400 hover:text-slate-200"
                  >
                    Clear All
                  </button>
                )}
              </div>

              {selectedAddList.length === 0 ? (
                <div className="rounded border border-dashed border-slate-700 bg-slate-950/40 px-3 py-4 text-center text-xs text-slate-400">
                  Select mods from <span className="text-cyan-300">Disabled-Mod Triage</span> or
                  add one below.
                </div>
              ) : (
                <div className="space-y-2">
                  {selectedAddList.map((item) => {
                    const mod = modNameMap.get(item.registry_id);
                    return (
                      <div
                        key={item.registry_id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-800 bg-slate-950/70 px-2.5 py-2"
                      >
                        <button
                          type="button"
                          onClick={() => onInspectMod(item.registry_id)}
                          className="truncate text-xs font-medium text-slate-200 hover:text-cyan-300"
                        >
                          {mod?.name ?? item.registry_id}
                        </button>

                        <div className="flex items-center gap-1.5">
                          <select
                            aria-label="Placement"
                            value={item.placement}
                            onChange={(e) =>
                              updateAddModPlacement(
                                item.registry_id,
                                e.target.value as "bottom" | "top" | "index",
                                item.target_index,
                              )
                            }
                            className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-[11px] text-slate-200"
                          >
                            <option value="bottom">Bottom (Highest Priority)</option>
                            <option value="top">Top (Index 0)</option>
                            <option value="index">Target #</option>
                          </select>

                          {item.placement === "index" && (
                            <input
                              aria-label="Target position"
                              type="number"
                              min={0}
                              max={activeEnabledMods.length}
                              value={item.target_index ?? 0}
                              onChange={(e) =>
                                updateAddModPlacement(
                                  item.registry_id,
                                  "index",
                                  Math.max(0, Number.parseInt(e.target.value || "0", 10)),
                                )
                              }
                              className="w-16 rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[11px] text-slate-200"
                            />
                          )}

                          <button
                            type="button"
                            onClick={() => removeAddMod(item.registry_id)}
                            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-rose-300"
                            title="Remove from simulation"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}

              {/* Quick-add search */}
              <div className="space-y-1.5 border-t border-slate-800 pt-2.5">
                <div className="relative">
                  <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
                  <input
                    aria-label="Workshop ID or installed mod"
                    type="text"
                    value={manualAddQuery}
                    onChange={(e) => setManualAddQuery(e.target.value)}
                    placeholder="Quick-add any disabled mod..."
                    className="w-full rounded border border-slate-700 bg-slate-950 py-1 pl-8 pr-2.5 text-xs text-slate-200 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
                  />
                </div>
                {manualAddQuery.trim() && (
                  <div className="max-h-36 space-y-1 overflow-y-auto rounded border border-slate-800 bg-slate-950 p-1.5">
                    {availableAddableMods.length === 0 ? (
                      <div className="px-2 py-1 text-[11px] text-slate-500">No matches</div>
                    ) : (
                      availableAddableMods.map((m) => (
                        <button
                          key={m.registry_id}
                          type="button"
                          onClick={() => {
                            addModToWhatIf(m.registry_id);
                            setManualAddQuery("");
                          }}
                          className="flex w-full items-center justify-between rounded px-2 py-1 text-left text-xs text-slate-200 hover:bg-slate-800"
                        >
                          <span className="truncate">{m.name}</span>
                          <span className="ml-2 text-[10px] text-cyan-400">+ Add</span>
                        </button>
                      ))
                    )}
                  </div>
                )}
              </div>
            </div>

            {/* Right: Active Mods to Disable */}
            <div className="space-y-3 rounded-lg border border-slate-800 bg-slate-900/60 p-3.5">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                  Simulate Disabling Active Mods ({disableModIds.length})
                </h3>
                {disableModIds.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setDisableModIds(() => [])}
                    className="text-[11px] text-slate-400 hover:text-slate-200"
                  >
                    Clear All
                  </button>
                )}
              </div>

              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
                <input
                  aria-label="Search active mods"
                  type="text"
                  value={activeModSearch}
                  onChange={(e) => setActiveModSearch(e.target.value)}
                  placeholder="Filter active enabled mods..."
                  className="w-full rounded border border-slate-700 bg-slate-950 py-1 pl-8 pr-2.5 text-xs text-slate-200 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
                />
              </div>

              <div className="max-h-56 space-y-1 overflow-y-auto rounded border border-slate-800 bg-slate-950/60 p-1.5">
                {filteredActiveMods.length === 0 ? (
                  <div className="px-2 py-3 text-center text-xs text-slate-500">
                    No active enabled mods found.
                  </div>
                ) : (
                  filteredActiveMods.map((m) => {
                    const checked = disableModIds.includes(m.registry_id);
                    return (
                      <label
                        key={m.registry_id}
                        className={`flex cursor-pointer items-center justify-between gap-2 rounded px-2 py-1 text-xs ${
                          checked
                            ? "bg-rose-950/40 text-rose-200"
                            : "text-slate-300 hover:bg-slate-800/70"
                        }`}
                      >
                        <div className="flex items-center gap-2 truncate">
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggleDisableMod(m.registry_id)}
                            className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-900 text-rose-500 focus:ring-rose-500"
                          />
                          <span className="font-mono text-[10px] text-slate-500">#{m.index}</span>
                          <span className="truncate">{m.name}</span>
                        </div>
                        {checked && (
                          <span className="shrink-0 text-[10px] text-rose-300">Will Disable</span>
                        )}
                      </label>
                    );
                  })
                )}
              </div>
            </div>
          </div>

          {/* Simulation Action Bar */}
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-900/60 p-3">
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => void handleRunSimulation()}
                disabled={whatIfLoading}
                className="inline-flex items-center gap-1.5 rounded-md bg-cyan-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
              >
                {whatIfLoading ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Play className="h-3.5 w-3.5" />
                )}
                {whatIfLoading ? "Simulating..." : "Run Simulation"}
              </button>
              <span className="text-[11px] text-slate-400">
                Read-only in-memory simulation — never modifies your saved playset or Paradox
                files.
              </span>
            </div>

            {whatIfReport && activePlayset && (
              <button
                type="button"
                onClick={() => void handleApplySimulation()}
                disabled={applyingSimulation}
                className="inline-flex items-center gap-1.5 rounded-md border border-emerald-500/40 bg-emerald-600/20 px-3 py-1.5 text-xs font-semibold text-emerald-200 hover:bg-emerald-600/30 disabled:opacity-50"
              >
                {applyingSimulation ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <CheckCircle2 className="h-3.5 w-3.5" />
                )}
                Apply Simulation to Playset
              </button>
            )}
          </div>

          {whatIfError && (
            <div className="flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
              <AlertCircle className="h-4 w-4 text-rose-400" />
              <span>{whatIfError}</span>
            </div>
          )}

          {/* Simulation Results */}
          {whatIfReport && (
            <div className="space-y-4">
              {/* Delta KPI Strip */}
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
                <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
                  <div className="text-[11px] uppercase tracking-wider text-slate-400">
                    Mod Conflicts
                  </div>
                  <div className="mt-1 font-mono text-lg font-bold text-slate-100">
                    {whatIfReport.summary.baseline_mod_conflicts} →{" "}
                    {whatIfReport.summary.simulated_mod_conflicts}{" "}
                    <span
                      className={`text-xs ${
                        whatIfReport.summary.delta_mod_conflicts > 0
                          ? "text-rose-300"
                          : whatIfReport.summary.delta_mod_conflicts < 0
                            ? "text-emerald-300"
                            : "text-slate-400"
                      }`}
                    >
                      ({whatIfReport.summary.delta_mod_conflicts >= 0 ? "+" : ""}
                      {whatIfReport.summary.delta_mod_conflicts})
                    </span>
                  </div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
                  <div className="text-[11px] uppercase tracking-wider text-slate-400">
                    New Conflicts
                  </div>
                  <div className="mt-1 font-mono text-lg font-bold text-rose-300">
                    {whatIfReport.summary.new_conflicts_count}
                  </div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
                  <div className="text-[11px] uppercase tracking-wider text-slate-400">
                    Resolved
                  </div>
                  <div className="mt-1 font-mono text-lg font-bold text-emerald-300">
                    {whatIfReport.summary.resolved_conflicts_count}
                  </div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
                  <div className="text-[11px] uppercase tracking-wider text-slate-400">
                    Winner Changed
                  </div>
                  <div className="mt-1 font-mono text-lg font-bold text-amber-300">
                    {whatIfReport.summary.winner_changed_count}
                  </div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
                  <div className="text-[11px] uppercase tracking-wider text-slate-400">
                    Audit Errors Delta
                  </div>
                  <div className="mt-1 font-mono text-lg font-bold text-slate-100">
                    +{whatIfReport.summary.new_audit_errors} / -
                    {whatIfReport.summary.resolved_audit_errors}
                  </div>
                </div>
              </div>

              {(whatIfReport.link_moves?.length ?? 0) > 0 && (
                <div className="rounded-lg border border-cyan-500/35 bg-cyan-950/30 px-3.5 py-2.5 text-xs text-cyan-100">
                  <div className="font-semibold text-cyan-200">
                    Linked mod(s) moved automatically in this simulation
                  </div>
                  <ul className="mt-1 list-inside list-disc space-y-0.5 text-[11px] text-cyan-100/90">
                    {(whatIfReport.link_moves ?? []).map((m) => (
                      <li key={`${m.registry_id}->${m.anchor_registry_id}`}>
                        {m.mod_name} below {m.anchor_mod_name}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Result Sub-tabs */}
              <div className="flex flex-wrap gap-1.5 border-b border-slate-800 pb-2">
                <button
                  type="button"
                  onClick={() => setWhatIfResultTab("new")}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium ${
                    whatIfResultTab === "new"
                      ? "bg-rose-500/20 text-rose-200 ring-1 ring-rose-500/40"
                      : "bg-slate-800/70 text-slate-400 hover:text-slate-200"
                  }`}
                >
                  New Conflicts ({whatIfReport.new_conflicts.length})
                </button>
                <button
                  type="button"
                  onClick={() => setWhatIfResultTab("resolved")}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium ${
                    whatIfResultTab === "resolved"
                      ? "bg-emerald-500/20 text-emerald-200 ring-1 ring-emerald-500/40"
                      : "bg-slate-800/70 text-slate-400 hover:text-slate-200"
                  }`}
                >
                  Resolved Conflicts ({whatIfReport.resolved_conflicts.length})
                </button>
                <button
                  type="button"
                  onClick={() => setWhatIfResultTab("winners")}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium ${
                    whatIfResultTab === "winners"
                      ? "bg-amber-500/20 text-amber-200 ring-1 ring-amber-500/40"
                      : "bg-slate-800/70 text-slate-400 hover:text-slate-200"
                  }`}
                >
                  Winner Changes ({whatIfReport.winner_changed.length})
                </button>
                <button
                  type="button"
                  onClick={() => setWhatIfResultTab("audit")}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium ${
                    whatIfResultTab === "audit"
                      ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                      : "bg-slate-800/70 text-slate-400 hover:text-slate-200"
                  }`}
                >
                  Audit Delta (
                  {whatIfReport.audit_delta.new_findings.length +
                    whatIfReport.audit_delta.resolved_findings.length}
                  )
                </button>
              </div>

              {/* Result List */}
              {whatIfResultTab === "new" && (
                <ConflictSummaryList
                  items={whatIfReport.new_conflicts}
                  emptyText="No new destructive conflicts introduced."
                />
              )}
              {whatIfResultTab === "resolved" && (
                <ConflictSummaryList
                  items={whatIfReport.resolved_conflicts}
                  emptyText="No existing conflicts resolved."
                />
              )}
              {whatIfResultTab === "winners" && (
                <div className="space-y-2">
                  {whatIfReport.winner_changed.length === 0 ? (
                    <div className="rounded-lg border border-slate-800 bg-slate-900/40 py-8 text-center text-xs text-slate-400">
                      No conflict winners changed.
                    </div>
                  ) : (
                    whatIfReport.winner_changed.map((w) => (
                      <div
                        key={w.conflict_id}
                        className="rounded-lg border border-slate-800 bg-slate-900/60 p-3 text-xs"
                      >
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] uppercase text-slate-300">
                            {w.tier} · {w.rule}
                          </span>
                          <span className="font-mono text-slate-200">
                            {w.category} / {w.key}
                          </span>
                        </div>
                        <div className="mt-1.5 flex flex-wrap items-center gap-2 text-slate-300">
                          <span className="text-rose-300">{w.before_winner}</span>
                          <ArrowRight className="h-3 w-3 text-slate-500" />
                          <span className="text-emerald-300">{w.after_winner}</span>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              )}
              {whatIfResultTab === "audit" && (
                <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                  <AuditDeltaColumn
                    title="New Findings"
                    findings={whatIfReport.audit_delta.new_findings}
                    emptyText="No new audit findings."
                  />
                  <AuditDeltaColumn
                    title="Resolved Findings"
                    findings={whatIfReport.audit_delta.resolved_findings}
                    emptyText="No resolved audit findings."
                  />
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {subTab === "script-impact" && (
        <ScriptImpactPanel
          activePlaysetSlug={activePlayset?.slug ?? null}
          refreshToken={indexEpoch}
          onInspectMod={onInspectMod}
          onJumpToConflicts={onJumpToConflicts}
        />
      )}

      {subTab === "script-docs" && (
        <ScriptDocPanel
          activePlaysetSlug={activePlayset?.slug ?? null}
          refreshToken={indexEpoch}
          onInspectMod={onInspectMod}
          focusedModId={focusedScriptDocModId}
          onClearFocusedMod={() => setFocusedScriptDocModId(null)}
          backLabel={
            scriptDocBackTarget === "game-update" ? "Back to Game Update" : null
          }
          onBack={
            scriptDocBackTarget ? () => setSubTab(scriptDocBackTarget) : undefined
          }
          forceShowUncertainToken={scriptDocUncertainToken}
        />
      )}

      {subTab === "game-update" && (
        <GameUpdatePanel
          activePlaysetSlug={activePlayset?.slug ?? null}
          activePlaysetKey={activePlayset?.updated_at ?? null}
          refreshToken={indexEpoch}
          onInspectMod={onInspectMod}
          onJumpToScriptDocs={handleJumpToScriptDocsFromGameUpdate}
          onJumpToErrorLog={handleJumpToErrorLogFromGameUpdate}
        />
      )}
    </div>
  );
}

function ConflictSummaryList({
  items,
  emptyText,
}: {
  items: WhatIfReport["new_conflicts"];
  emptyText: string;
}) {
  if (items.length === 0) {
    return (
      <div className="rounded-lg border border-slate-800 bg-slate-900/40 py-8 text-center text-xs text-slate-400">
        {emptyText}
      </div>
    );
  }
  return (
    <div className="space-y-2">
      {items.map((c) => (
        <div
          key={c.conflict_id}
          className="rounded-lg border border-slate-800 bg-slate-900/60 p-3 text-xs"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] uppercase text-slate-300">
                {c.tier} · {c.rule}
              </span>
              <span className="font-mono text-slate-100">
                {c.category} / {c.key}
              </span>
            </div>
            <span className="text-[11px] text-slate-400">
              Winner: <strong className="text-cyan-300">{c.winner_mod}</strong> (
              {c.participant_count} layers)
            </span>
          </div>
        </div>
      ))}
    </div>
  );
}

function AuditDeltaColumn({
  title,
  findings,
  emptyText,
}: {
  title: string;
  findings: AuditFinding[];
  emptyText: string;
}) {
  return (
    <div className="space-y-2 rounded-lg border border-slate-800 bg-slate-900/50 p-3">
      <div className="text-xs font-semibold uppercase tracking-wider text-slate-300">
        {title} ({findings.length})
      </div>
      {findings.length === 0 ? (
        <div className="py-4 text-center text-xs text-slate-500">{emptyText}</div>
      ) : (
        findings.map((f) => {
          const sev = severityBadge(f.severity);
          return (
            <div
              key={f.finding_id}
              className="rounded border border-slate-800 bg-slate-950/70 p-2.5 text-xs"
            >
              <div className="flex items-center gap-2">
                <span
                  className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase ${sev.cls}`}
                >
                  {sev.label}
                </span>
                <span className="font-semibold text-slate-200">{f.title}</span>
              </div>
              <div className="mt-1 text-[11px] text-slate-400">{f.detail}</div>
            </div>
          );
        })
      )}
    </div>
  );
}
