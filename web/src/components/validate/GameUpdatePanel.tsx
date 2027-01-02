import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  FileDiff,
  GitCompareArrows,
  Info,
  Loader2,
  Play,
  RefreshCw,
  Search,
  X,
} from "lucide-react";
import { api, ApiError } from "../../api/client";
import type {
  GameUpdateDiffResponse,
  GameUpdateMigrationFinding,
  GameUpdateModRollupRow,
  GameUpdateOverlapItem,
  GameUpdateResponse,
} from "../../api/types";
import { ModalShell } from "../ModalShell";

type SignalFilter =
  | "all"
  | "overlap"
  | "migration"
  | "silent"
  | "script-docs"
  | "error-log";

interface GameUpdatePanelProps {
  activePlaysetSlug?: string | null;
  activePlaysetKey?: string | null;
  refreshToken?: number;
  onInspectMod: (registryId: string) => void;
  onJumpToScriptDocs: (registryId: string) => void;
  onJumpToErrorLog: (registryId: string) => void;
}

const CHANGE_BADGE_CLS: Record<"modified" | "removed" | "added", string> = {
  modified: "border-amber-500/40 bg-amber-500/15 text-amber-200",
  removed: "border-rose-500/40 bg-rose-500/15 text-rose-200",
  added: "border-emerald-500/40 bg-emerald-500/15 text-emerald-200",
};

function parseSnapshotVersion(snapshotId: string): number[] | null {
  const match = /^(\d+(?:\.\d+)*)/.exec(snapshotId.trim());
  if (!match) return null;
  return match[1].split(".").map((n) => Number.parseInt(n, 10));
}

function compareSnapshotVersions(a: string, b: string): number {
  const va = parseSnapshotVersion(a);
  const vb = parseSnapshotVersion(b);
  if (!va || !vb) return 0;
  const len = Math.max(va.length, vb.length);
  for (let i = 0; i < len; i += 1) {
    const da = va[i] ?? 0;
    const db = vb[i] ?? 0;
    if (da !== db) return da - db;
  }
  return 0;
}

function LoggedBadge({ logged }: { logged: boolean | null }) {
  if (logged === false) {
    return (
      <span className="rounded border border-rose-500/40 bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-rose-200">
        Silent (unlogged)
      </span>
    );
  }
  if (logged === true) {
    return (
      <span className="rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-sky-200">
        Logged
      </span>
    );
  }
  return (
    <span className="rounded border border-slate-700 bg-slate-800/80 px-1.5 py-0.5 text-[10px] font-medium text-slate-400">
      Unknown
    </span>
  );
}

function UnifiedDiffBlock({ diffText }: { diffText: string }) {
  if (!diffText.trim()) {
    return (
      <div className="rounded-md border border-slate-800 bg-slate-950/70 px-4 py-6 text-center text-xs text-slate-400">
        No textual differences.
      </div>
    );
  }
  const lines = diffText.split("\n");
  return (
    <pre className="max-h-[55vh] overflow-auto rounded-md border border-slate-800 bg-slate-950/90 p-3 font-mono text-[11px] leading-relaxed">
      {lines.map((line, i) => {
        let cls = "text-slate-300";
        if (line.startsWith("+++") || line.startsWith("---")) {
          cls = "text-slate-400 font-semibold";
        } else if (line.startsWith("@@")) {
          cls = "text-cyan-300 bg-cyan-950/40";
        } else if (line.startsWith("+")) {
          cls = "text-emerald-300 bg-emerald-950/35";
        } else if (line.startsWith("-")) {
          cls = "text-rose-300 bg-rose-950/35";
        }
        return (
          <div key={i} className={`whitespace-pre px-1 ${cls}`}>
            {line || " "}
          </div>
        );
      })}
    </pre>
  );
}

function CopyPathButton({ path, label }: { path: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    };
  }, []);

  const handleCopy = async () => {
    try {
      await navigator.clipboard?.writeText(path);
      setCopied(true);
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
      }
      timerRef.current = window.setTimeout(() => {
        setCopied(false);
        timerRef.current = null;
      }, 1500);
    } catch {
      // Clipboard API unavailable in some environments.
    }
  };

  return (
    <button
      type="button"
      onClick={() => void handleCopy()}
      title={`Copy ${path}`}
      className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300 hover:bg-slate-700 hover:text-slate-100"
    >
      {copied ? (
        <Check className="h-3 w-3 text-emerald-400" />
      ) : (
        <Copy className="h-3 w-3" />
      )}
      {label ?? "Copy"}
    </button>
  );
}

function OverlapDiffModal({
  item,
  oldSnapshotId,
  newSnapshotId,
  onClose,
}: {
  item: GameUpdateOverlapItem;
  oldSnapshotId: string;
  newSnapshotId: string;
  onClose: () => void;
}) {
  const [diff, setDiff] = useState<GameUpdateDiffResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<"old-vs-new" | "new-vs-mod">("old-vs-new");

  useEffect(() => {
    let cancelled = false;
    setDiff(null);
    setLoading(true);
    setError(null);
    api
      .getGameUpdateDiff({
        old_snapshot_id: oldSnapshotId,
        new_snapshot_id: newSnapshotId,
        vanilla_relpath: item.vanilla_relpath,
        old_vanilla_relpath: item.old_vanilla_relpath ?? null,
        new_vanilla_relpath: item.new_vanilla_relpath ?? null,
        mod_relpath: item.mod_relpath,
        mod_registry_id: item.registry_id,
        object_id: item.object_id,
      })
      .then((res) => {
        if (!cancelled) setDiff(res);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(
            err instanceof ApiError
              ? err.detail
              : "Failed to load unified diff.",
          );
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [
    oldSnapshotId,
    newSnapshotId,
    item.vanilla_relpath,
    item.old_vanilla_relpath,
    item.new_vanilla_relpath,
    item.mod_relpath,
    item.registry_id,
    item.object_id,
  ]);

  const pathsDiffer = item.vanilla_relpath !== item.mod_relpath;
  const vanillaMoved = Boolean(
    item.old_vanilla_relpath &&
      item.new_vanilla_relpath &&
      item.old_vanilla_relpath !== item.new_vanilla_relpath,
  );
  const truncationParts: string[] = [];
  if (diff?.old_vanilla_truncated) truncationParts.push("old vanilla file");
  if (diff?.new_vanilla_truncated) truncationParts.push("new vanilla file");
  if (diff?.mod_truncated) truncationParts.push("mod file");
  if (diff?.diff_truncated) truncationParts.push("unified diff output");

  return (
    <ModalShell
      ariaLabel="Overlap Diff"
      onClose={onClose}
      panelClassName="flex max-h-[90vh] w-full max-w-5xl flex-col overflow-hidden rounded-xl border border-slate-700 bg-slate-900 shadow-2xl"
    >
      <div className="flex items-start justify-between gap-4 border-b border-slate-800 px-5 py-3.5">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <FileDiff className="h-4 w-4 shrink-0 text-cyan-400" />
            <h3 className="text-sm font-semibold text-slate-100">
              Overlap Diff — {item.mod_name}
            </h3>
            {item.object_id && (
              <span className="rounded border border-cyan-500/40 bg-cyan-500/15 px-1.5 py-0.5 font-mono text-[10px] text-cyan-200">
                {item.object_id}
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
            {vanillaMoved ? (
              <>
                <span className="font-mono text-slate-200">
                  Old: {item.old_vanilla_relpath} → New: {item.new_vanilla_relpath}
                </span>
                <CopyPathButton
                  path={item.new_vanilla_relpath ?? item.vanilla_relpath}
                  label="Copy vanilla path"
                />
              </>
            ) : (
              <>
                <span className="font-mono text-slate-200">
                  {pathsDiffer ? `Vanilla: ${item.vanilla_relpath}` : item.vanilla_relpath}
                </span>
                <CopyPathButton path={item.vanilla_relpath} label="Copy vanilla path" />
              </>
            )}
            {pathsDiffer && (
              <>
                <span className="text-slate-600">•</span>
                <span className="font-mono text-slate-200">
                  Mod: {item.mod_relpath}
                </span>
                <CopyPathButton path={item.mod_relpath} label="Copy mod path" />
              </>
            )}
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close diff modal"
          className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto px-5 py-4">
        {loading && (
          <div className="flex items-center justify-center gap-2 py-12 text-xs text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
            Loading unified diffs…
          </div>
        )}

        {error && (
          <div className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-950/40 px-3.5 py-2.5 text-xs text-rose-200">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
            <span>{error}</span>
          </div>
        )}

        {!loading && !error && diff && (
          <>
            {diff.object_slice_fallback && (
              <div className="flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-950/35 px-3 py-2 text-xs text-amber-200">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                <span>
                  Could not isolate object{" "}
                  <span className="font-mono">{diff.object_id}</span> on every side —
                  showing full-file diff instead.
                </span>
              </div>
            )}

            {truncationParts.length > 0 && (
              <div className="flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-950/35 px-3 py-2 text-xs text-amber-200">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                <span>
                  Truncated for display: {truncationParts.join(", ")}.
                </span>
              </div>
            )}

            <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-800 pb-2">
              <button
                type="button"
                onClick={() => setActiveTab("old-vs-new")}
                className={`rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                  activeTab === "old-vs-new"
                    ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                    : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                }`}
              >
                Old Vanilla → New Vanilla ({diff.old_snapshot_id} → {diff.new_snapshot_id})
              </button>
              <button
                type="button"
                onClick={() => setActiveTab("new-vs-mod")}
                className={`rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                  activeTab === "new-vs-mod"
                    ? "bg-cyan-500/20 text-cyan-200 ring-1 ring-cyan-500/40"
                    : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                }`}
              >
                New Vanilla → Mod ({diff.new_snapshot_id} → {diff.mod_name})
              </button>
            </div>

            {activeTab === "old-vs-new" ? (
              <UnifiedDiffBlock diffText={diff.old_vs_new_diff} />
            ) : (
              <UnifiedDiffBlock diffText={diff.new_vs_mod_diff} />
            )}
          </>
        )}
      </div>
    </ModalShell>
  );
}

function MigrationHitCard({ finding }: { finding: GameUpdateMigrationFinding }) {
  const [expanded, setExpanded] = useState(false);

  return (
    <div className="rounded-md border border-slate-800 bg-slate-950/70 p-2.5 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="font-mono text-[11px] font-semibold text-slate-100">
            {finding.rule_id}
          </span>
          <span
            className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
              finding.status === "confirmed"
                ? "border-amber-500/40 bg-amber-500/15 text-amber-200"
                : "border-slate-600 bg-slate-800 text-slate-300"
            }`}
          >
            {finding.status}
          </span>
          <LoggedBadge logged={finding.logged} />
          {finding.overridden ? (
            <span className="rounded border border-slate-700 bg-slate-800/80 px-1.5 py-0.5 text-[10px] text-slate-400">
              Overridden{finding.overridden_by ? ` by ${finding.overridden_by}` : ""}
            </span>
          ) : (
            <span className="rounded border border-cyan-500/40 bg-cyan-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-cyan-200">
              Active
            </span>
          )}
        </div>
        <span className="font-mono text-[11px] text-slate-400">
          {finding.display_path || finding.relpath}:{finding.line}
        </span>
      </div>

      {finding.snippet && (
        <pre className="mt-1.5 overflow-x-auto rounded border border-slate-800/80 bg-slate-900/90 px-2 py-1 font-mono text-[11px] text-rose-200">
          {finding.snippet}
        </pre>
      )}

      {finding.new_recipe && (
        <div className="mt-1.5 text-[11px] text-slate-300">
          <span className="font-semibold text-emerald-300">Fix:</span>{" "}
          <span className="font-mono text-slate-200">{finding.new_recipe}</span>
        </div>
      )}

      {(finding.when || finding.evidence || finding.source) && (
        <div className="mt-1.5">
          <button
            type="button"
            onClick={() => setExpanded((prev) => !prev)}
            className="inline-flex items-center gap-1 text-[11px] text-slate-400 hover:text-slate-200"
          >
            {expanded ? (
              <ChevronDown className="h-3 w-3" />
            ) : (
              <ChevronRight className="h-3 w-3" />
            )}
            Details
          </button>
          {expanded && (
            <div className="mt-1.5 space-y-1 rounded border border-slate-800 bg-slate-900/60 p-2 text-[11px] text-slate-300">
              {finding.when && (
                <div>
                  <span className="font-semibold text-slate-400">When:</span> {finding.when}
                </div>
              )}
              {finding.evidence && (
                <div>
                  <span className="font-semibold text-slate-400">Evidence:</span>{" "}
                  {finding.evidence}
                </div>
              )}
              {finding.source && (
                <div>
                  <span className="font-semibold text-slate-400">Source:</span>{" "}
                  {finding.source}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function GameUpdatePanel({
  activePlaysetSlug,
  activePlaysetKey,
  refreshToken = 0,
  onInspectMod,
  onJumpToScriptDocs,
  onJumpToErrorLog,
}: GameUpdatePanelProps) {
  const [data, setData] = useState<GameUpdateResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [oldSnapshotId, setOldSnapshotId] = useState<string>("");
  const [newSnapshotId, setNewSnapshotId] = useState<string>("");
  const [selectedPackIds, setSelectedPackIds] = useState<string[]>([]);
  const packsInitializedRef = useRef(false);

  const [searchText, setSearchText] = useState("");
  const [signalFilter, setSignalFilter] = useState<SignalFilter>("all");
  const [showOverridden, setShowOverridden] = useState(false);
  const [expandedMods, setExpandedMods] = useState<Set<string>>(() => new Set());
  const [diffTarget, setDiffTarget] = useState<GameUpdateOverlapItem | null>(null);

  const loadSeqRef = useRef(0);
  const scanSeqRef = useRef(0);
  const userPickedOldRef = useRef(false);
  const userPickedNewRef = useRef(false);
  const prevPlaysetSlugRef = useRef(activePlaysetSlug);

  const applyResponseDefaults = useCallback((res: GameUpdateResponse) => {
    const validSnapIds = new Set(res.snapshots.map((s) => s.snapshot_id));
    setOldSnapshotId((prev) => {
      if (userPickedOldRef.current && prev && validSnapIds.has(prev)) return prev;
      return res.default_old_snapshot_id ?? "";
    });
    setNewSnapshotId((prev) => {
      if (userPickedNewRef.current && prev && validSnapIds.has(prev)) return prev;
      return res.default_new_snapshot_id ?? "";
    });
    const validPackIds = new Set(res.rule_packs.map((p) => p.pack_id));
    setSelectedPackIds((prev) => {
      if (!packsInitializedRef.current) {
        packsInitializedRef.current = true;
        return res.rule_packs
          .filter((p) => p.rule_count > 0)
          .map((p) => p.pack_id);
      }
      return prev.filter((id) => validPackIds.has(id));
    });
  }, []);

  const loadGameUpdate = useCallback(async () => {
    const seq = ++loadSeqRef.current;
    setLoading(true);
    setError(null);
    try {
      const res = await api.getGameUpdate();
      if (seq !== loadSeqRef.current) return;
      setData(res);
      applyResponseDefaults(res);
    } catch (err) {
      if (seq !== loadSeqRef.current) return;
      setError(
        err instanceof ApiError
          ? err.detail
          : "Failed to load Game Update report status.",
      );
    } finally {
      if (seq === loadSeqRef.current) {
        setLoading(false);
      }
    }
  }, [applyResponseDefaults]);

  useEffect(() => {
    if (prevPlaysetSlugRef.current !== activePlaysetSlug) {
      prevPlaysetSlugRef.current = activePlaysetSlug;
      userPickedOldRef.current = false;
      userPickedNewRef.current = false;
    }
    scanSeqRef.current += 1;
    setScanning(false);
    setDiffTarget(null);
    setExpandedMods(new Set());
    void loadGameUpdate();
  }, [loadGameUpdate, activePlaysetSlug, activePlaysetKey, refreshToken]);

  useEffect(() => {
    if (!data?.vanilla_snapshot_capturing) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      const loadSeq = loadSeqRef.current;
      const scanSeq = scanSeqRef.current;
      void api
        .getGameUpdate()
        .then((res) => {
          if (
            cancelled ||
            loadSeq !== loadSeqRef.current ||
            scanSeq !== scanSeqRef.current
          ) {
            return;
          }
          setData(res);
          applyResponseDefaults(res);
        })
        .catch(() => {
          // Transient polling errors will retry on the next tick.
        });
    }, 3000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [data?.vanilla_snapshot_capturing, applyResponseDefaults]);

  const handleScan = async () => {
    if (selectedPackIds.length === 0) return;
    const seq = ++scanSeqRef.current;
    setScanning(true);
    setError(null);
    try {
      const res = await api.scanGameUpdate({
        old_snapshot_id:
          data && data.snapshots.length >= 2 && oldSnapshotId ? oldSnapshotId : null,
        new_snapshot_id:
          data && data.snapshots.length >= 2 && newSnapshotId ? newSnapshotId : null,
        pack_ids: selectedPackIds,
      });
      if (seq !== scanSeqRef.current) return;
      setData(res);
      applyResponseDefaults(res);
    } catch (err) {
      if (seq !== scanSeqRef.current) return;
      setError(
        err instanceof ApiError ? err.detail : "Game Update scan failed.",
      );
    } finally {
      if (seq === scanSeqRef.current) {
        setScanning(false);
      }
    }
  };

  const togglePack = (packId: string) => {
    setSelectedPackIds((prev) =>
      prev.includes(packId)
        ? prev.filter((id) => id !== packId)
        : [...prev, packId],
    );
  };

  const toggleModExpanded = (registryId: string) => {
    setExpandedMods((prev) => {
      const next = new Set(prev);
      if (next.has(registryId)) next.delete(registryId);
      else next.add(registryId);
      return next;
    });
  };

  const overlapsByMod = useMemo(() => {
    const map = new Map<string, GameUpdateOverlapItem[]>();
    for (const item of data?.report?.overlap.items ?? []) {
      if (!showOverridden && !item.is_winner) continue;
      const list = map.get(item.registry_id);
      if (list) list.push(item);
      else map.set(item.registry_id, [item]);
    }
    return map;
  }, [data?.report?.overlap.items, showOverridden]);

  const migrationsByMod = useMemo(() => {
    const map = new Map<string, GameUpdateMigrationFinding[]>();
    for (const finding of data?.report?.migration.findings ?? []) {
      if (!showOverridden && finding.overridden) continue;
      const list = map.get(finding.registry_id);
      if (list) list.push(finding);
      else map.set(finding.registry_id, [finding]);
    }
    return map;
  }, [data?.report?.migration.findings, showOverridden]);

  const filteredRows = useMemo(() => {
    const rows: GameUpdateModRollupRow[] = data?.mod_rollup ?? [];
    const q = searchText.trim().toLowerCase();
    return rows.filter((row) => {
      if (q) {
        const hay = `${row.mod_name} ${row.registry_id}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      const overlapCount = showOverridden
        ? row.overlap_active + row.overlap_overridden
        : row.overlap_active;
      const migrationCount = showOverridden
        ? row.migration_active + row.migration_overridden
        : row.migration_active;
      const silentCount = showOverridden
        ? row.migration_silent
        : row.migration_active_silent;

      switch (signalFilter) {
        case "overlap":
          return overlapCount > 0;
        case "migration":
          return migrationCount > 0;
        case "silent":
          return silentCount > 0;
        case "script-docs":
          return row.script_docs_total > 0;
        case "error-log":
          return row.error_log_total > 0;
        case "all":
          return (
            overlapCount > 0 ||
            migrationCount > 0 ||
            row.script_docs_total > 0 ||
            row.error_log_total > 0
          );
      }
    });
  }, [data?.mod_rollup, searchText, signalFilter, showOverridden]);

  const snapshots = data?.snapshots ?? [];
  const hasTwoSnapshots = snapshots.length >= 2;
  const currentId = data?.current_snapshot_id ?? null;
  const currentSnapshotMissing =
    currentId !== null && !snapshots.some((s) => s.snapshot_id === currentId);
  const newIsNotCurrent =
    hasTwoSnapshots &&
    Boolean(newSnapshotId) &&
    currentId !== null &&
    newSnapshotId !== currentId;
  const snapshotsIdentical =
    hasTwoSnapshots &&
    Boolean(oldSnapshotId) &&
    Boolean(newSnapshotId) &&
    oldSnapshotId === newSnapshotId;
  const snapshotsReversed =
    hasTwoSnapshots &&
    Boolean(oldSnapshotId) &&
    Boolean(newSnapshotId) &&
    oldSnapshotId !== newSnapshotId &&
    compareSnapshotVersions(oldSnapshotId, newSnapshotId) > 0;
  const overlap = data?.report?.overlap ?? null;
  const migration = data?.report?.migration ?? null;
  const scanDisabled = scanning || selectedPackIds.length === 0 || snapshotsIdentical;

  return (
    <div className="space-y-4">
      {/* Factual disclaimer banner */}
      <div className="flex items-start gap-2.5 rounded-lg border border-sky-500/30 bg-sky-950/30 px-3.5 py-2.5 text-xs text-sky-200">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-sky-400" />
        <span>
          Shows concrete vanilla file changes, known migration patterns, script checks,
          and log errors. Zero matches here does not guarantee a mod is compatible with
          this game version.
        </span>
      </div>

      {/* Controls card */}
      <div className="space-y-3 rounded-lg border border-slate-800 bg-slate-900/60 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <GitCompareArrows className="h-4 w-4 text-cyan-400" />
            <div>
              <h3 className="text-sm font-semibold text-slate-100">
                Game Update Report
              </h3>
              <p className="text-xs text-slate-400">
                Compare vanilla snapshots, scan migration knowledge rules, and inspect
                per-mod signals across your active playset.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void loadGameUpdate()}
              disabled={loading || scanning}
              className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </button>
            <button
              type="button"
              onClick={() => void handleScan()}
              disabled={scanDisabled}
              title={
                selectedPackIds.length === 0
                  ? "Select at least one rule pack to scan"
                  : undefined
              }
              className="inline-flex items-center gap-1.5 rounded-md bg-cyan-600 px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-cyan-500 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {scanning ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play className="h-3.5 w-3.5" />
              )}
              Run Game Update Scan
            </button>
          </div>
        </div>

        {/* Snapshot selectors */}
        <div className="grid gap-3 md:grid-cols-2">
          <label className="space-y-1 text-xs">
            <span className="font-medium text-slate-300">From (Old Vanilla)</span>
            <select
              aria-label="From (Old Vanilla)"
              value={oldSnapshotId}
              onChange={(e) => {
                userPickedOldRef.current = true;
                setOldSnapshotId(e.target.value);
              }}
              disabled={!hasTwoSnapshots}
              className="w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none disabled:opacity-50"
            >
              {snapshots.length === 0 ? (
                <option value="">No snapshots captured</option>
              ) : (
                snapshots.map((snap) => (
                  <option key={snap.snapshot_id} value={snap.snapshot_id}>
                    {snap.snapshot_id}
                    {snap.is_current ? " (installed)" : ""}
                  </option>
                ))
              )}
            </select>
          </label>

          <label className="space-y-1 text-xs">
            <span className="font-medium text-slate-300">To (New Vanilla)</span>
            <select
              aria-label="To (New Vanilla)"
              value={newSnapshotId}
              onChange={(e) => {
                userPickedNewRef.current = true;
                setNewSnapshotId(e.target.value);
              }}
              disabled={!hasTwoSnapshots}
              className="w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none disabled:opacity-50"
            >
              {snapshots.length === 0 ? (
                <option value="">No snapshots captured</option>
              ) : (
                snapshots.map((snap) => (
                  <option key={snap.snapshot_id} value={snap.snapshot_id}>
                    {snap.snapshot_id}
                    {snap.is_current ? " (installed)" : ""}
                  </option>
                ))
              )}
            </select>
          </label>
        </div>

        {/* Snapshot status notices */}
        {data?.vanilla_snapshot_capturing && (
          <div className="flex items-center gap-2 rounded-md border border-cyan-500/30 bg-cyan-950/30 px-3 py-2 text-xs text-cyan-200">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-cyan-400" />
            Capturing vanilla snapshot in the background…
          </div>
        )}

        {data && !hasTwoSnapshots && (
          <div className="flex items-start gap-2 rounded-md border border-sky-500/30 bg-sky-950/25 px-3 py-2 text-xs text-sky-200">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-sky-400" />
            <span>
              Codex automatically captures vanilla snapshots on startup or re-index
              while Stellaris is closed. Migration Rules, Script Docs, and Error Log
              still work right now.
            </span>
          </div>
        )}

        {currentSnapshotMissing && (
          <div className="flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-950/35 px-3 py-2 text-xs text-amber-200">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
            <span>
              No snapshot of installed version{" "}
              <span className="font-mono font-semibold">{currentId}</span> yet — Codex
              captures it when it starts or re-indexes while Stellaris is closed.
            </span>
          </div>
        )}

        {newIsNotCurrent && (
          <div className="flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-950/35 px-3 py-2 text-xs text-amber-200">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
            <span>
              Selected <strong>To (New Vanilla)</strong> snapshot (
              <span className="font-mono">{newSnapshotId}</span>) is not the currently
              installed build (<span className="font-mono">{currentId}</span>).
            </span>
          </div>
        )}

        {snapshotsIdentical && (
          <div className="flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-950/35 px-3 py-2 text-xs text-amber-200">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
            <span>
              <strong>From</strong> and <strong>To</strong> snapshots must be different
              to compare game versions.
            </span>
          </div>
        )}

        {snapshotsReversed && (
          <div className="flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-950/35 px-3 py-2 text-xs text-amber-200">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
            <span>
              Selected <strong>From</strong> snapshot (
              <span className="font-mono">{oldSnapshotId}</span>) is newer than{" "}
              <strong>To</strong> (<span className="font-mono">{newSnapshotId}</span>);
              added/removed labels will be inverted.
            </span>
          </div>
        )}

        {data?.snapshot_warnings?.map((w, idx) => (
          <div
            key={`snap-w-${idx}`}
            className="flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-950/35 px-3 py-2 text-xs text-amber-200"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
            <span>{w}</span>
          </div>
        ))}

        {/* Rule pack toggles */}
        <div className="space-y-1.5">
          <div className="text-xs font-medium text-slate-300">
            Migration Rule Packs
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {(data?.rule_packs ?? []).length === 0 ? (
              <span className="text-xs text-slate-500">No rule packs found.</span>
            ) : (
              (data?.rule_packs ?? []).map((pack) => {
                const checked = selectedPackIds.includes(pack.pack_id);
                const hasWarnings = pack.warnings.length > 0;
                return (
                  <label
                    key={pack.pack_id}
                    className={`inline-flex cursor-pointer items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs select-none transition ${
                      checked
                        ? "border-cyan-500/50 bg-cyan-500/15 text-cyan-100"
                        : "border-slate-700 bg-slate-950 text-slate-300 hover:bg-slate-800"
                    }`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => togglePack(pack.pack_id)}
                      className="h-3.5 w-3.5 accent-cyan-500"
                    />
                    <span className="font-mono font-semibold">{pack.pack_id}</span>
                    <span className="text-[11px] text-slate-400">
                      ({pack.source} · {pack.rule_count} rules)
                    </span>
                    {hasWarnings && (
                      <span
                        title={pack.warnings.join("\n")}
                        aria-label={`Warnings for pack ${pack.pack_id}`}
                        className="inline-flex items-center text-amber-400"
                      >
                        <AlertTriangle className="h-3.5 w-3.5" />
                      </span>
                    )}
                  </label>
                );
              })
            )}
          </div>
        </div>

        {/* Last scan metadata chip */}
        {data?.scanned && data.report && (
          <div className="flex flex-wrap items-center gap-2 border-t border-slate-800 pt-2.5 text-[11px] text-slate-400">
            <span className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-200">
              Last scan:{" "}
              <span className="font-mono">
                {data.report.old_snapshot_id && data.report.new_snapshot_id
                  ? `${data.report.old_snapshot_id} → ${data.report.new_snapshot_id}`
                  : "No snapshot diff"}
              </span>
            </span>
            <span className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-200">
              Packs:{" "}
              <span className="font-mono">{data.report.pack_ids.join(", ")}</span>
            </span>
            {overlap?.available && (
              <span>
                {overlap.changed_vanilla_file_count} changed vanilla files ·{" "}
                {overlap.active_overlaps} active overlaps
              </span>
            )}
            {migration && (
              <span>
                {migration.scanned_mod_count} mods · {migration.scanned_file_count} files
                scanned
              </span>
            )}
          </div>
        )}
      </div>

      {error && (
        <div className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-950/40 px-3.5 py-2.5 text-xs text-rose-200">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
          <span>{error}</span>
        </div>
      )}

      {/* Overlap unavailable or warnings */}
      {overlap && !overlap.available && overlap.reason && (
        <div className="flex items-start gap-2 rounded-lg border border-slate-700 bg-slate-900/60 px-3.5 py-2.5 text-xs text-slate-300">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" />
          <span>Vanilla overlap skipped: {overlap.reason}</span>
        </div>
      )}

      {overlap?.warnings.map((w, idx) => (
        <div
          key={`ov-w-${idx}`}
          className="flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-950/35 px-3.5 py-2 text-xs text-amber-200"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
          <span>{w}</span>
        </div>
      ))}

      {migration?.warnings.map((w, idx) => (
        <div
          key={`mig-w-${idx}`}
          className="flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-950/35 px-3.5 py-2 text-xs text-amber-200"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
          <span>{w}</span>
        </div>
      ))}

      {/* Truncation notices */}
      {overlap?.truncated && (
        <div className="flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-950/40 px-3.5 py-2 text-xs text-amber-200">
          <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" />
          <span>
            Showing {overlap.items.length} of {overlap.total_items} overlaps
          </span>
        </div>
      )}

      {migration?.truncated && (
        <div className="flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-950/40 px-3.5 py-2 text-xs text-amber-200">
          <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" />
          <span>
            Showing {migration.findings.length} of {migration.total_findings} migration
            findings
          </span>
        </div>
      )}

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-[180px] flex-1">
          <Search className="pointer-events-none absolute top-2 left-2.5 h-3.5 w-3.5 text-slate-500" />
          <input
            aria-label="Search mods"
            type="text"
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            placeholder="Filter by mod name or ID..."
            className="w-full rounded-md border border-slate-700 bg-slate-900 py-1.5 pr-3 pl-8 text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
          />
        </div>

        <select
          aria-label="Filter by signal"
          value={signalFilter}
          onChange={(e) => setSignalFilter(e.target.value as SignalFilter)}
          className="rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
        >
          <option value="all">All with signals</option>
          <option value="overlap">Vanilla Overlap</option>
          <option value="migration">Migration Rules</option>
          <option value="silent">Silent Rules Only</option>
          <option value="script-docs">Script Docs</option>
          <option value="error-log">Error Log</option>
        </select>

        <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-200 select-none">
          <input
            type="checkbox"
            checked={showOverridden}
            onChange={(e) => setShowOverridden(e.target.checked)}
            className="h-3.5 w-3.5 accent-cyan-500"
          />
          Show overridden hits
        </label>
      </div>

      {/* Per-Mod Rollup Table */}
      <div className="overflow-x-auto rounded-lg border border-slate-800 bg-slate-950/60">
        <table className="w-full text-left text-xs">
          <thead className="border-b border-slate-800 bg-slate-900/80 text-[11px] uppercase text-slate-400">
            <tr>
              <th className="w-8 px-2 py-2" />
              <th className="px-3 py-2">Mod</th>
              <th className="px-3 py-2">Vanilla Overlap</th>
              <th className="px-3 py-2">Migration Rules</th>
              <th className="px-3 py-2">Script Docs</th>
              <th className="px-3 py-2">
                Error Log{" "}
                {data?.error_log_compare_mode && (
                  <span className="font-mono text-[10px] normal-case text-slate-500">
                    ({data.error_log_compare_mode})
                  </span>
                )}
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70">
            {filteredRows.length === 0 ? (
              <tr>
                <td
                  colSpan={6}
                  className="px-4 py-8 text-center text-xs text-slate-400"
                >
                  {loading
                    ? "Loading game update signals…"
                    : data?.scanned
                      ? "No mods match the current filters."
                      : "Click Run Game Update Scan to inspect vanilla overlaps and migration rules. Existing Script Docs and Error Log signals appear here automatically."}
                </td>
              </tr>
            ) : (
              filteredRows.map((row) => {
                const isExpanded = expandedMods.has(row.registry_id);
                const modOverlaps = overlapsByMod.get(row.registry_id) ?? [];
                const modMigrations = migrationsByMod.get(row.registry_id) ?? [];
                const confirmed = showOverridden
                  ? row.migration_confirmed
                  : row.migration_active_confirmed;
                const lead = showOverridden
                  ? row.migration_lead
                  : row.migration_active_lead;
                const silent = showOverridden
                  ? row.migration_silent
                  : row.migration_active_silent;

                return (
                  <Fragment key={row.registry_id}>
                    <tr className="hover:bg-slate-900/50">
                      <td className="px-2 py-2">
                        <button
                          type="button"
                          onClick={() => toggleModExpanded(row.registry_id)}
                          aria-label={`${isExpanded ? "Collapse" : "Expand"} ${row.mod_name}`}
                          className="rounded p-0.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
                        >
                          {isExpanded ? (
                            <ChevronDown className="h-4 w-4" />
                          ) : (
                            <ChevronRight className="h-4 w-4" />
                          )}
                        </button>
                      </td>

                      <td className="px-3 py-2">
                        <button
                          type="button"
                          onClick={() => onInspectMod(row.registry_id)}
                          className="text-left font-medium text-cyan-300 hover:underline"
                        >
                          {row.mod_name}
                        </button>
                      </td>

                      <td className="px-3 py-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-mono text-slate-200">
                            {row.overlap_active}
                          </span>
                          {showOverridden && row.overlap_overridden > 0 && (
                            <span className="text-[11px] text-slate-500">
                              +{row.overlap_overridden} overridden
                            </span>
                          )}
                        </div>
                      </td>

                      <td className="px-3 py-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          {confirmed > 0 && (
                            <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-200">
                              Confirmed: {confirmed}
                            </span>
                          )}
                          {lead > 0 && (
                            <span className="rounded border border-slate-600 bg-slate-800 px-1.5 py-0.5 text-[10px] font-semibold text-slate-300">
                              Lead: {lead}
                            </span>
                          )}
                          {silent > 0 && (
                            <span className="rounded border border-rose-500/40 bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-rose-200">
                              Silent: {silent}
                            </span>
                          )}
                          {confirmed === 0 && lead === 0 && silent === 0 && (
                            <span className="text-slate-500">0</span>
                          )}
                        </div>
                      </td>

                      <td className="px-3 py-2">
                        {!data?.script_docs_scanned ? (
                          <span className="text-slate-500">Not scanned</span>
                        ) : row.script_docs_total > 0 ? (
                          <button
                            type="button"
                            onClick={() => onJumpToScriptDocs(row.registry_id)}
                            className="rounded border border-cyan-500/40 bg-cyan-500/15 px-2 py-0.5 font-mono text-[11px] font-semibold text-cyan-200 hover:bg-cyan-500/25"
                          >
                            {row.script_docs_total}
                            {data.script_docs_truncated ? "+" : ""}
                          </button>
                        ) : (
                          <span className="text-slate-500">0</span>
                        )}
                      </td>

                      <td className="px-3 py-2">
                        {row.error_log_total > 0 ? (
                          <button
                            type="button"
                            onClick={() => onJumpToErrorLog(row.registry_id)}
                            className="rounded border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 font-mono text-[11px] font-semibold text-amber-200 hover:bg-amber-500/25"
                          >
                            {row.error_log_new_unique} / {row.error_log_total}
                          </button>
                        ) : (
                          <span className="text-slate-500">0</span>
                        )}
                      </td>
                    </tr>

                    {isExpanded && (
                      <tr className="bg-slate-950/90">
                        <td colSpan={6} className="space-y-4 px-5 py-3.5">
                          {/* Section 1: Changed Vanilla Overlaps */}
                          <section className="space-y-2">
                            <h4 className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                              Changed Vanilla Overlaps ({modOverlaps.length})
                            </h4>
                            {modOverlaps.length === 0 ? (
                              <p className="text-xs text-slate-500">
                                {showOverridden
                                  ? "No changed vanilla overlaps for this mod."
                                  : "No active changed vanilla overlaps for this mod."}
                              </p>
                            ) : (
                              <div className="space-y-1.5">
                                {modOverlaps.map((item, idx) => {
                                  const pathsDiffer =
                                    item.vanilla_relpath !== item.mod_relpath;
                                  const rowChange =
                                    item.object_change ?? item.vanilla_change;
                                  return (
                                    <div
                                      key={`${item.registry_id}-${item.vanilla_relpath}-${item.mod_relpath}-${item.object_id ?? "file"}-${idx}`}
                                      className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-800 bg-slate-900/60 px-3 py-2 text-xs"
                                    >
                                      <div className="flex flex-wrap items-center gap-1.5">
                                        <span
                                          className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase ${CHANGE_BADGE_CLS[rowChange]}`}
                                        >
                                          {rowChange}
                                        </span>
                                        {item.is_winner ? (
                                          <span className="rounded border border-cyan-500/40 bg-cyan-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-cyan-200">
                                            Active
                                          </span>
                                        ) : (
                                          <span className="rounded border border-slate-700 bg-slate-800/80 px-1.5 py-0.5 text-[10px] text-slate-400">
                                            Overridden
                                            {item.overridden_by
                                              ? ` by ${item.overridden_by}`
                                              : ""}
                                          </span>
                                        )}
                                        <span className="font-mono text-[11px] text-slate-100">
                                          {item.vanilla_relpath}
                                        </span>
                                        {pathsDiffer && (
                                          <span className="font-mono text-[11px] text-slate-400">
                                            (mod: {item.mod_relpath})
                                          </span>
                                        )}
                                        {item.object_id && (
                                          <span className="rounded border border-slate-700 bg-slate-950 px-1.5 py-0.5 font-mono text-[10px] text-cyan-200">
                                            {item.object_id}
                                          </span>
                                        )}
                                      </div>

                                      {data?.report?.old_snapshot_id &&
                                        data?.report?.new_snapshot_id && (
                                          <button
                                            type="button"
                                            onClick={() => setDiffTarget(item)}
                                            className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700"
                                          >
                                            <FileDiff className="h-3 w-3 text-cyan-400" />
                                            Inspect Diff
                                          </button>
                                        )}
                                    </div>
                                  );
                                })}
                              </div>
                            )}
                          </section>

                          {/* Section 2: Migration Rule Hits */}
                          <section className="space-y-2">
                            <h4 className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                              Migration Rule Hits ({modMigrations.length})
                            </h4>
                            {modMigrations.length === 0 ? (
                              <p className="text-xs text-slate-500">
                                {showOverridden
                                  ? "No migration rule hits for this mod."
                                  : "No active migration rule hits for this mod."}
                              </p>
                            ) : (
                              <div className="space-y-2">
                                {modMigrations.map((finding, idx) => (
                                  <MigrationHitCard
                                    key={`${finding.rule_id}-${finding.relpath}-${finding.line}-${idx}`}
                                    finding={finding}
                                  />
                                ))}
                              </div>
                            )}
                          </section>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {/* Overlap Diff Modal */}
      {diffTarget &&
        data?.report?.old_snapshot_id &&
        data?.report?.new_snapshot_id && (
          <OverlapDiffModal
            item={diffTarget}
            oldSnapshotId={data.report.old_snapshot_id}
            newSnapshotId={data.report.new_snapshot_id}
            onClose={() => setDiffTarget(null)}
          />
        )}
    </div>
  );
}
