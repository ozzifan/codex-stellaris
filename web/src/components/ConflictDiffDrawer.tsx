import { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Columns2,
  FileCode2,
  GitCompare,
  Layers,
  Loader2,
  Rows3,
  X,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  ConflictDiffResponse,
  ConflictRecordDto,
  ProvenanceEntryDto,
} from "../api/types";

interface ConflictDiffDrawerProps {
  conflict: ConflictRecordDto | null;
  onClose: () => void;
}

type DiffMode = "side-by-side" | "unified";

interface DiffOp {
  type: "equal" | "delete" | "insert";
  leftLine: number | null;
  rightLine: number | null;
  text: string;
}

interface SideBySideRow {
  leftLine: number | null;
  leftText: string | null;
  leftKind: "equal" | "delete" | "empty";
  rightLine: number | null;
  rightText: string | null;
  rightKind: "equal" | "insert" | "empty";
}

const MAX_LCS_CELLS = 2_000_000;

function computeLineDiff(leftText: string, rightText: string): {
  ops: DiffOp[];
  truncated: boolean;
} {
  const leftLines = leftText === "" ? [] : leftText.replace(/\r\n/g, "\n").split("\n");
  const rightLines = rightText === "" ? [] : rightText.replace(/\r\n/g, "\n").split("\n");
  const m = leftLines.length;
  const n = rightLines.length;

  // Guard against quadratic memory blowup on massive files
  if (m * n > MAX_LCS_CELLS) {
    const ops: DiffOp[] = [];
    const maxLen = Math.max(m, n);
    for (let i = 0; i < maxLen; i++) {
      const hasL = i < m;
      const hasR = i < n;
      if (hasL && hasR && leftLines[i] === rightLines[i]) {
        ops.push({ type: "equal", leftLine: i + 1, rightLine: i + 1, text: leftLines[i] });
      } else {
        if (hasL) ops.push({ type: "delete", leftLine: i + 1, rightLine: null, text: leftLines[i] });
        if (hasR) ops.push({ type: "insert", leftLine: null, rightLine: i + 1, text: rightLines[i] });
      }
    }
    return { ops, truncated: true };
  }

  // Standard DP LCS table (Int32Array for speed and compact memory)
  const cols = n + 1;
  const dp = new Int32Array((m + 1) * cols);

  for (let i = m - 1; i >= 0; i--) {
    const rowOff = i * cols;
    const nextRowOff = (i + 1) * cols;
    for (let j = n - 1; j >= 0; j--) {
      if (leftLines[i] === rightLines[j]) {
        dp[rowOff + j] = dp[nextRowOff + j + 1] + 1;
      } else {
        const down = dp[nextRowOff + j];
        const right = dp[rowOff + j + 1];
        dp[rowOff + j] = down >= right ? down : right;
      }
    }
  }

  const ops: DiffOp[] = [];
  let i = 0;
  let j = 0;
  while (i < m && j < n) {
    if (leftLines[i] === rightLines[j]) {
      ops.push({ type: "equal", leftLine: i + 1, rightLine: j + 1, text: leftLines[i] });
      i++;
      j++;
    } else if (dp[(i + 1) * cols + j] >= dp[i * cols + (j + 1)]) {
      ops.push({ type: "delete", leftLine: i + 1, rightLine: null, text: leftLines[i] });
      i++;
    } else {
      ops.push({ type: "insert", leftLine: null, rightLine: j + 1, text: rightLines[j] });
      j++;
    }
  }
  while (i < m) {
    ops.push({ type: "delete", leftLine: i + 1, rightLine: null, text: leftLines[i] });
    i++;
  }
  while (j < n) {
    ops.push({ type: "insert", leftLine: null, rightLine: j + 1, text: rightLines[j] });
    j++;
  }

  return { ops, truncated: false };
}

function toSideBySideRows(ops: DiffOp[]): SideBySideRow[] {
  const rows: SideBySideRow[] = [];
  let idx = 0;
  while (idx < ops.length) {
    const op = ops[idx];
    if (op.type === "equal") {
      rows.push({
        leftLine: op.leftLine,
        leftText: op.text,
        leftKind: "equal",
        rightLine: op.rightLine,
        rightText: op.text,
        rightKind: "equal",
      });
      idx++;
      continue;
    }

    const deletes: DiffOp[] = [];
    const inserts: DiffOp[] = [];
    while (idx < ops.length && ops[idx].type !== "equal") {
      if (ops[idx].type === "delete") deletes.push(ops[idx]);
      else inserts.push(ops[idx]);
      idx++;
    }

    const count = Math.max(deletes.length, inserts.length);
    for (let k = 0; k < count; k++) {
      const del = deletes[k];
      const ins = inserts[k];
      rows.push({
        leftLine: del ? del.leftLine : null,
        leftText: del ? del.text : null,
        leftKind: del ? "delete" : "empty",
        rightLine: ins ? ins.rightLine : null,
        rightText: ins ? ins.text : null,
        rightKind: ins ? "insert" : "empty",
      });
    }
  }
  return rows;
}

function statusBadge(status: ProvenanceEntryDto["status"]): { label: string; cls: string } {
  switch (status) {
    case "winner":
      return {
        label: "winner",
        cls: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
      };
    case "overridden":
      return {
        label: "overridden",
        cls: "border-amber-500/40 bg-amber-500/15 text-amber-300",
      };
    case "shadowed_by_file":
      return {
        label: "shadowed_by_file",
        cls: "border-violet-500/40 bg-violet-500/15 text-violet-300",
      };
    case "suppressed_by_replace_path":
      return {
        label: "suppressed_by_replace_path",
        cls: "border-rose-500/40 bg-rose-500/15 text-rose-300",
      };
  }
}

function pickDefaultLayers(conflict: ConflictRecordDto): { left: number; right: number } {
  const sorted = [...conflict.timeline].sort((a, b) => a.layer_index - b.layer_index);
  const right =
    sorted.find((e) => e.layer_index === conflict.winner_layer)?.layer_index ??
    sorted[sorted.length - 1]?.layer_index ??
    0;

  // Prefer a non-vanilla losing layer if available, otherwise any losing layer, otherwise any != right
  const losingMod = conflict.losing_layers.find((idx) => idx !== 0 && idx !== right);
  const losingAny = conflict.losing_layers.find((idx) => idx !== right);
  const other = sorted.find((e) => e.layer_index !== right)?.layer_index;

  const left = losingMod ?? losingAny ?? other ?? right;
  return { left, right };
}

function formatLayerLabel(entry: ProvenanceEntryDto): string {
  const prefix = entry.layer_index === 0 ? "Vanilla (L0)" : `L${entry.layer_index}`;
  return `${prefix} — ${entry.mod_name}`;
}

export function ConflictDiffDrawer({ conflict, onClose }: ConflictDiffDrawerProps) {
  const [leftLayer, setLeftLayer] = useState<number>(0);
  const [rightLayer, setRightLayer] = useState<number>(0);
  const [diffMode, setDiffMode] = useState<DiffMode>("side-by-side");
  const [diffData, setDiffData] = useState<ConflictDiffResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const sortedTimeline = useMemo(() => {
    if (!conflict) return [];
    return [...conflict.timeline].sort((a, b) => a.layer_index - b.layer_index);
  }, [conflict]);

  useEffect(() => {
    if (!conflict) {
      setDiffData(null);
      setError(null);
      return;
    }
    const defaults = pickDefaultLayers(conflict);
    setLeftLayer(defaults.left);
    setRightLayer(defaults.right);
  }, [conflict]);

  useEffect(() => {
    if (!conflict) return;
    const validLayers = new Set(conflict.timeline.map((e) => e.layer_index));
    if (!validLayers.has(leftLayer) || !validLayers.has(rightLayer)) return;

    let cancelled = false;
    setLoading(true);
    setError(null);

    api
      .getConflictDiff(conflict.conflict_id, leftLayer, rightLayer)
      .then((res) => {
        if (!cancelled) setDiffData(res);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.detail : "Failed to load conflict diff.");
          setDiffData(null);
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [conflict, leftLayer, rightLayer]);

  const diffResult = useMemo(() => {
    if (!diffData) return null;
    return computeLineDiff(diffData.left_text, diffData.right_text);
  }, [diffData]);

  const sideBySideRows = useMemo(() => {
    if (!diffResult) return [];
    return toSideBySideRows(diffResult.ops);
  }, [diffResult]);

  if (!conflict) return null;

  const leftEntry = sortedTimeline.find((e) => e.layer_index === leftLayer) ?? null;
  const rightEntry = sortedTimeline.find((e) => e.layer_index === rightLayer) ?? null;

  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-slate-950/70 backdrop-blur-[1px]">
      <div className="flex h-full w-full max-w-6xl flex-col border-l border-slate-800 bg-slate-900 shadow-2xl">
        {/* Header */}
        <div className="flex items-start justify-between gap-4 border-b border-slate-800 px-5 py-4">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded border border-cyan-500/35 bg-cyan-500/15 px-2 py-0.5 font-mono text-[11px] font-semibold text-cyan-300">
                {conflict.rule}
              </span>
              <span className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-300">
                {conflict.tier}
              </span>
              <span className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-300">
                {conflict.category}
              </span>
              {conflict.identical && (
                <span className="rounded border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[11px] text-emerald-300">
                  Identical content
                </span>
              )}
            </div>
            <h2 className="truncate font-mono text-sm font-semibold text-slate-100">
              {conflict.key}
            </h2>
            <p className="text-xs text-slate-400">{conflict.resolution_reason}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
            title="Close diff drawer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 space-y-4 overflow-y-auto p-5">
          {/* Layer Provenance Timeline */}
          <section className="rounded-xl border border-slate-800 bg-slate-950/70 p-4">
            <div className="mb-3 flex items-center justify-between">
              <h3 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
                <Layers className="h-3.5 w-3.5 text-cyan-400" />
                Layer Provenance Timeline ({sortedTimeline.length})
              </h3>
              <span className="text-[11px] text-slate-500">
                Ordered from Vanilla (L0) to highest load-order layer
              </span>
            </div>

            <div className="space-y-2">
              {sortedTimeline.map((entry) => {
                const badge = statusBadge(entry.status);
                const isLeft = entry.layer_index === leftLayer;
                const isRight = entry.layer_index === rightLayer;
                const spanText =
                  entry.start_line !== null && entry.end_line !== null
                    ? `L${entry.start_line}–${entry.end_line}`
                    : entry.status === "suppressed_by_replace_path"
                      ? "Suppressed"
                      : "Full file";

                return (
                  <div
                    key={`${entry.layer_index}-${entry.relpath}`}
                    className={`flex flex-wrap items-center justify-between gap-3 rounded-lg border px-3 py-2 text-xs ${
                      entry.status === "winner"
                        ? "border-emerald-500/35 bg-emerald-950/20"
                        : "border-slate-800 bg-slate-900/70"
                    }`}
                  >
                    <div className="flex min-w-0 flex-1 items-center gap-2.5">
                      <span className="w-9 shrink-0 rounded bg-slate-800 px-1.5 py-0.5 text-center font-mono text-[11px] text-slate-300">
                        {entry.layer_index === 0 ? "L0" : `L${entry.layer_index}`}
                      </span>
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="truncate font-semibold text-slate-100">
                            {entry.mod_name}
                          </span>
                          <span
                            className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${badge.cls}`}
                          >
                            {badge.label}
                          </span>
                        </div>
                        <div className="mt-0.5 flex flex-wrap items-center gap-2 font-mono text-[11px] text-slate-400">
                          <span className="truncate">{entry.relpath}</span>
                          <span className="text-slate-600">•</span>
                          <span>{spanText}</span>
                        </div>
                      </div>
                    </div>

                    <div className="flex shrink-0 items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => setLeftLayer(entry.layer_index)}
                        className={`rounded border px-2 py-1 text-[11px] font-medium transition ${
                          isLeft
                            ? "border-amber-400/60 bg-amber-500/20 text-amber-200"
                            : "border-slate-700 bg-slate-800 text-slate-300 hover:bg-slate-700"
                        }`}
                      >
                        {isLeft ? "Left ✓" : "Set Left"}
                      </button>
                      <button
                        type="button"
                        onClick={() => setRightLayer(entry.layer_index)}
                        className={`rounded border px-2 py-1 text-[11px] font-medium transition ${
                          isRight
                            ? "border-cyan-400/60 bg-cyan-500/20 text-cyan-200"
                            : "border-slate-700 bg-slate-800 text-slate-300 hover:bg-slate-700"
                        }`}
                      >
                        {isRight ? "Right ✓" : "Set Right"}
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </section>

          {/* Diff Controls */}
          <section className="rounded-xl border border-slate-800 bg-slate-950/70">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 px-4 py-3">
              <div className="flex flex-wrap items-center gap-3 text-xs">
                <label className="flex items-center gap-2">
                  <span className="font-semibold text-amber-300">Left:</span>
                  <select
                    value={leftLayer}
                    onChange={(e) => setLeftLayer(Number(e.target.value))}
                    className="max-w-[240px] rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                  >
                    {sortedTimeline.map((e) => (
                      <option key={`l-${e.layer_index}`} value={e.layer_index}>
                        {formatLayerLabel(e)}
                      </option>
                    ))}
                  </select>
                </label>

                <GitCompare className="h-4 w-4 text-slate-500" />

                <label className="flex items-center gap-2">
                  <span className="font-semibold text-cyan-300">Right:</span>
                  <select
                    value={rightLayer}
                    onChange={(e) => setRightLayer(Number(e.target.value))}
                    className="max-w-[240px] rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                  >
                    {sortedTimeline.map((e) => (
                      <option key={`r-${e.layer_index}`} value={e.layer_index}>
                        {formatLayerLabel(e)}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <div className="inline-flex rounded-md border border-slate-700 bg-slate-900 p-0.5 text-xs">
                <button
                  type="button"
                  onClick={() => setDiffMode("side-by-side")}
                  className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 font-medium transition ${
                    diffMode === "side-by-side"
                      ? "bg-cyan-500/20 text-cyan-300"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  <Columns2 className="h-3.5 w-3.5" />
                  Side-by-Side
                </button>
                <button
                  type="button"
                  onClick={() => setDiffMode("unified")}
                  className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 font-medium transition ${
                    diffMode === "unified"
                      ? "bg-cyan-500/20 text-cyan-300"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  <Rows3 className="h-3.5 w-3.5" />
                  Unified
                </button>
              </div>
            </div>

            {/* Diff Content */}
            {loading ? (
              <div className="flex items-center justify-center gap-2 py-14 text-xs text-slate-400">
                <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
                Loading layer text diff...
              </div>
            ) : error ? (
              <div className="flex items-center gap-2 p-5 text-xs text-rose-300">
                <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
                <span>{error}</span>
              </div>
            ) : diffData && diffResult ? (
              <div>
                {diffResult.truncated && (
                  <div className="border-b border-amber-500/30 bg-amber-950/30 px-4 py-2 text-[11px] text-amber-200">
                    Large file detected: using fast line-aligned comparison instead of full LCS diff.
                  </div>
                )}

                {diffData.left_text === "" && diffData.right_text === "" ? (
                  <div className="flex flex-col items-center justify-center gap-2 py-12 text-xs text-slate-400">
                    <FileCode2 className="h-6 w-6 text-slate-600" />
                    <span>Both selected layers have empty or suppressed content.</span>
                  </div>
                ) : diffMode === "side-by-side" ? (
                  <div className="overflow-x-auto">
                    <div className="grid min-w-[760px] grid-cols-2 border-b border-slate-800 bg-slate-900/90 font-mono text-[11px] text-slate-400">
                      <div className="truncate border-r border-slate-800 px-3 py-1.5">
                        {leftEntry ? formatLayerLabel(leftEntry) : `L${leftLayer}`}
                        {leftEntry?.relpath ? ` (${leftEntry.relpath})` : ""}
                      </div>
                      <div className="truncate px-3 py-1.5">
                        {rightEntry ? formatLayerLabel(rightEntry) : `L${rightLayer}`}
                        {rightEntry?.relpath ? ` (${rightEntry.relpath})` : ""}
                      </div>
                    </div>

                    <div className="max-h-[55vh] overflow-y-auto font-mono text-[11px] leading-5">
                      {sideBySideRows.map((row, idx) => (
                        <div
                          key={idx}
                          className="grid min-w-[760px] grid-cols-2 border-b border-slate-900/60"
                        >
                          {/* Left Cell */}
                          <div
                            className={`flex border-r border-slate-800 ${
                              row.leftKind === "delete"
                                ? "bg-rose-950/45 text-rose-200"
                                : row.leftKind === "empty"
                                  ? "bg-slate-950/90 text-slate-600"
                                  : "text-slate-300"
                            }`}
                          >
                            <span className="w-11 shrink-0 select-none border-r border-slate-800/70 px-2 text-right text-slate-500">
                              {row.leftLine ?? ""}
                            </span>
                            <span className="w-5 shrink-0 select-none text-center text-rose-400">
                              {row.leftKind === "delete" ? "-" : ""}
                            </span>
                            <pre className="flex-1 whitespace-pre-wrap break-all pr-2">
                              {row.leftText ?? ""}
                            </pre>
                          </div>

                          {/* Right Cell */}
                          <div
                            className={`flex ${
                              row.rightKind === "insert"
                                ? "bg-emerald-950/45 text-emerald-200"
                                : row.rightKind === "empty"
                                  ? "bg-slate-950/90 text-slate-600"
                                  : "text-slate-300"
                            }`}
                          >
                            <span className="w-11 shrink-0 select-none border-r border-slate-800/70 px-2 text-right text-slate-500">
                              {row.rightLine ?? ""}
                            </span>
                            <span className="w-5 shrink-0 select-none text-center text-emerald-400">
                              {row.rightKind === "insert" ? "+" : ""}
                            </span>
                            <pre className="flex-1 whitespace-pre-wrap break-all pr-2">
                              {row.rightText ?? ""}
                            </pre>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                ) : (
                  <div className="max-h-[55vh] overflow-auto font-mono text-[11px] leading-5">
                    {diffResult.ops.map((op, idx) => (
                      <div
                        key={idx}
                        className={`flex border-b border-slate-900/60 ${
                          op.type === "delete"
                            ? "bg-rose-950/45 text-rose-200"
                            : op.type === "insert"
                              ? "bg-emerald-950/45 text-emerald-200"
                              : "text-slate-300"
                        }`}
                      >
                        <span className="w-11 shrink-0 select-none border-r border-slate-800/70 px-2 text-right text-slate-500">
                          {op.leftLine ?? ""}
                        </span>
                        <span className="w-11 shrink-0 select-none border-r border-slate-800/70 px-2 text-right text-slate-500">
                          {op.rightLine ?? ""}
                        </span>
                        <span
                          className={`w-6 shrink-0 select-none text-center font-bold ${
                            op.type === "delete"
                              ? "text-rose-400"
                              : op.type === "insert"
                                ? "text-emerald-400"
                                : "text-slate-600"
                          }`}
                        >
                          {op.type === "delete" ? "-" : op.type === "insert" ? "+" : " "}
                        </span>
                        <pre className="flex-1 whitespace-pre-wrap break-all pr-3">
                          {op.text}
                        </pre>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ) : null}
          </section>
        </div>
      </div>
    </div>
  );
}
