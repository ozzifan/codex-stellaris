import { useEffect, useMemo, useRef, useState } from "react";
import { ModalShell } from "./ModalShell";
import {
  AlertCircle,
  Ban,
  Binary,
  Check,
  Columns2,
  FileCode2,
  GitCompare,
  GitMerge,
  Layers,
  Loader2,
  Plus,
  Rows3,
  ShieldAlert,
  X,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  ConflictDiffResponse,
  ConflictRecordDto,
  DisableModResult,
  PatchSummary,
  ProvenanceEntryDto,
} from "../api/types";
import { ManualMergeModal } from "./ManualMergeModal";
import {
  TRUNCATION_BLOCK_REASON,
  isNonPatchableObjectTarget,
  isTruncationPatchTarget,
} from "../utils/patchRules";

interface ConflictDiffDrawerProps {
  conflict: ConflictRecordDto | null;
  patches: PatchSummary[];
  onClose: () => void;
  onResolved: (
    message: string,
    options?: { patchCreatedOnly?: boolean },
  ) => Promise<void> | void;
  onAcceptanceChanged?: (accepted: boolean) => Promise<void> | void;
  enabledModIds?: Set<string>;
  onDisableMod?: (registryId: string) => Promise<DisableModResult>;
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
    case "truncated":
      return {
        label: "truncated",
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

const BINARY_EXT_RE = /\.(dds|wav|ogg|mp3|mesh|anim|png|tga|bmp|font|ttf|otf|bin|cur|ico|bik|webm)$/i;

export function ConflictDiffDrawer({
  conflict,
  patches,
  onClose,
  onResolved,
  onAcceptanceChanged,
  enabledModIds,
  onDisableMod,
}: ConflictDiffDrawerProps) {
  const [leftLayer, setLeftLayer] = useState<number>(0);
  const [rightLayer, setRightLayer] = useState<number>(0);
  const [diffMode, setDiffMode] = useState<DiffMode>("side-by-side");
  const conflictKey = conflict
    ? `${conflict.conflict_id}:${conflict.resolution_fingerprint ?? ""}`
    : "";
  const diffSliceKey = conflict ? `${conflictKey}:${leftLayer}:${rightLayer}` : "";
  const [diffRecord, setDiffRecord] = useState<{
    sliceKey: string;
    data: ConflictDiffResponse | null;
    error: string | null;
  } | null>(null);
  const [loadingSliceKey, setLoadingSliceKey] = useState<string | null>(null);
  const [acceptedOverride, setAcceptedOverride] = useState<{
    key: string;
    accepted: boolean;
  } | null>(null);
  const [togglingKey, setTogglingKey] = useState<string | null>(null);
  const [disabling, setDisabling] = useState(false);
  const activeConflictKeyRef = useRef(conflictKey);
  activeConflictKeyRef.current = conflictKey;

  // Resolve-to-patch state
  const [targetPatchSlug, setTargetPatchSlug] = useState<string>("");
  const [creatingPatch, setCreatingPatch] = useState(false);
  const [newPatchName, setNewPatchName] = useState("");
  const [resolvingState, setResolvingState] = useState<{
    key: string;
    side: "left" | "right" | "create";
  } | null>(null);
  const [resolveIssue, setResolveIssue] = useState<{
    key: string;
    error: string;
    blockingRelpath: string | null;
  } | null>(null);
  const [manualMergeOpen, setManualMergeOpen] = useState(false);

  const diffData =
    diffSliceKey !== "" && diffRecord?.sliceKey === diffSliceKey ? diffRecord.data : null;
  const error =
    diffSliceKey !== "" && diffRecord?.sliceKey === diffSliceKey ? diffRecord.error : null;
  const loading = diffSliceKey !== "" && loadingSliceKey === diffSliceKey;
  const isAccepted =
    conflictKey !== "" && acceptedOverride?.key === conflictKey
      ? acceptedOverride.accepted
      : Boolean(conflict?.accepted);
  const togglingAccept = conflictKey !== "" && togglingKey === conflictKey;
  const resolvingSide =
    conflictKey !== "" && resolvingState?.key === conflictKey ? resolvingState.side : null;
  const resolveError =
    conflictKey !== "" && resolveIssue?.key === conflictKey ? resolveIssue.error : null;
  const resolveBlockingRelpath =
    conflictKey !== "" && resolveIssue?.key === conflictKey ? resolveIssue.blockingRelpath : null;

  const sortedTimeline = useMemo(() => {
    if (!conflict) return [];
    return [...conflict.timeline].sort((a, b) => a.layer_index - b.layer_index);
  }, [conflict]);

  useEffect(() => {
    activeConflictKeyRef.current = conflictKey;
    setManualMergeOpen(false);
  }, [conflictKey]);

  useEffect(() => {
    if (!conflict) {
      setDiffRecord(null);
      setResolveIssue(null);
      setManualMergeOpen(false);
      setAcceptedOverride(null);
      return;
    }
    const defaults = pickDefaultLayers(conflict);
    setLeftLayer(defaults.left);
    setRightLayer(defaults.right);
  }, [conflict]);

  useEffect(() => {
    if (!conflict) return;
    if (patches.length === 0) {
      if (!creatingPatch) {
        setTargetPatchSlug("__new__");
        setCreatingPatch(true);
      }
      return;
    }
    if (!targetPatchSlug || (targetPatchSlug !== "__new__" && !patches.some((p) => p.slug === targetPatchSlug))) {
      setTargetPatchSlug(patches[0].slug);
      setCreatingPatch(false);
    }
  }, [conflict, patches, targetPatchSlug, creatingPatch]);

  useEffect(() => {
    if (!conflict) return;
    const validLayers = new Set(conflict.timeline.map((e) => e.layer_index));
    if (!validLayers.has(leftLayer) || !validLayers.has(rightLayer)) return;

    let cancelled = false;
    const reqKey = conflictKey;
    const reqSliceKey = `${conflictKey}:${leftLayer}:${rightLayer}`;
    const reqConflictId = conflict.conflict_id;
    setLoadingSliceKey(reqSliceKey);

    api
      .getConflictDiff(reqConflictId, leftLayer, rightLayer)
      .then((res) => {
        if (
          !cancelled &&
          activeConflictKeyRef.current === reqKey &&
          res.conflict_id === reqConflictId
        ) {
          setDiffRecord({ sliceKey: reqSliceKey, data: res, error: null });
          if (res.accepted !== undefined) {
            setAcceptedOverride({ key: reqKey, accepted: Boolean(res.accepted) });
          }
        }
      })
      .catch((err) => {
        if (!cancelled && activeConflictKeyRef.current === reqKey) {
          setDiffRecord({
            sliceKey: reqSliceKey,
            data: null,
            error: err instanceof ApiError ? err.detail : "Failed to load conflict diff.",
          });
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoadingSliceKey((prev) => (prev === reqSliceKey ? null : prev));
        }
      });

    return () => {
      cancelled = true;
    };
  }, [conflict, conflictKey, leftLayer, rightLayer]);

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

  const isUnsupportedObjectRule =
    conflict.tier === "object" && isNonPatchableObjectTarget(conflict.rule, conflict.category);
  const isTruncationTarget =
    conflict.tier === "object" && isTruncationPatchTarget(conflict.rule, conflict.category);

  const isBinaryTier1 =
    conflict.tier === "file" &&
    (conflict.timeline.some((e) => BINARY_EXT_RE.test(e.relpath)) ||
      (diffData !== null &&
        (diffData.left_text.includes("\u0000") ||
          diffData.right_text.includes("\u0000") ||
          diffData.left_text.includes("\ufffd") ||
          diffData.right_text.includes("\ufffd"))));

  const selectedPatch = patches.find((p) => p.slug === targetPatchSlug) ?? null;
  const canResolveToSelectedPatch = Boolean(selectedPatch) && !creatingPatch;

  const handleCreateInlinePatch = async () => {
    if (!newPatchName.trim()) return;
    const reqKey = conflictKey;
    setResolvingState({ key: reqKey, side: "create" });
    setResolveIssue(null);
    try {
      const created = await api.createPatch({ name: newPatchName.trim() });
      if (activeConflictKeyRef.current === reqKey) {
        setNewPatchName("");
        setCreatingPatch(false);
        setTargetPatchSlug(created.meta.slug);
      }
      await onResolved(`Created patch "${created.meta.name}".`, {
        patchCreatedOnly: true,
      });
    } catch (err) {
      if (activeConflictKeyRef.current === reqKey) {
        setResolveIssue({
          key: reqKey,
          error: err instanceof ApiError ? err.detail : "Failed to create patch.",
          blockingRelpath: null,
        });
      }
    } finally {
      setResolvingState((prev) => (prev?.key === reqKey && prev.side === "create" ? null : prev));
    }
  };

  const handleQuickResolve = async (side: "left" | "right") => {
    if (!selectedPatch) return;
    const reqKey = conflictKey;
    const reqConflictId = conflict.conflict_id;
    const reqConflictLabel = conflict.key;
    const sourceLayer = side === "left" ? leftLayer : rightLayer;
    const sourceMod =
      side === "left"
        ? (leftEntry?.mod_name ?? `L${leftLayer}`)
        : (rightEntry?.mod_name ?? `L${rightLayer}`);
    setResolvingState({ key: reqKey, side });
    setResolveIssue(null);
    try {
      const res = await api.resolveConflictToPatch(selectedPatch.slug, {
        conflict_id: reqConflictId,
        source_layer: sourceLayer,
      });
      await onResolved(
        `Resolved "${reqConflictLabel}" from ${sourceMod} into patch "${selectedPatch.name}".${res.replaced ? " Replaced existing entry." : ""}`,
      );
    } catch (err) {
      if (activeConflictKeyRef.current === reqKey) {
        if (err instanceof ApiError) {
          setResolveIssue({
            key: reqKey,
            error: err.detail,
            blockingRelpath: err.blockingRelpath,
          });
        } else {
          setResolveIssue({
            key: reqKey,
            error: "Failed to resolve conflict to patch.",
            blockingRelpath: null,
          });
        }
      }
    } finally {
      setResolvingState((prev) => (prev?.key === reqKey && prev.side === side ? null : prev));
    }
  };

  const handleDisableMod = async (registryId: string) => {
    if (!onDisableMod || disabling) return;
    const reqKey = conflictKey;
    setDisabling(true);
    setResolveIssue((prev) => (prev?.key === reqKey ? null : prev));
    try {
      const res = await onDisableMod(registryId);
      if (activeConflictKeyRef.current !== reqKey) return;
      if (!res.ok) {
        setResolveIssue({
          key: reqKey,
          error: res.error,
          blockingRelpath: null,
        });
        return;
      }
      onClose();
    } catch (err) {
      if (activeConflictKeyRef.current !== reqKey) return;
      setResolveIssue({
        key: reqKey,
        error: err instanceof ApiError ? err.detail : "Failed to disable mod.",
        blockingRelpath: null,
      });
    } finally {
      setDisabling(false);
    }
  };

  const handleToggleAcceptance = async () => {
    const reqKey = conflictKey;
    const reqConflictId = conflict.conflict_id;
    const wasAccepted = isAccepted;
    setTogglingKey(reqKey);
    setResolveIssue((prev) => (prev?.key === reqKey ? null : prev));
    try {
      if (wasAccepted) {
        await api.unacceptConflicts({ conflict_ids: [reqConflictId] });
      } else {
        await api.acceptConflicts({ conflict_ids: [reqConflictId] });
      }
      if (activeConflictKeyRef.current === reqKey) {
        setAcceptedOverride({ key: reqKey, accepted: !wasAccepted });
      }
      await onAcceptanceChanged?.(!wasAccepted);
    } catch (err) {
      if (activeConflictKeyRef.current === reqKey) {
        setResolveIssue({
          key: reqKey,
          error: err instanceof ApiError ? err.detail : "Failed to update conflict acceptance.",
          blockingRelpath: null,
        });
      }
    } finally {
      setTogglingKey((prev) => (prev === reqKey ? null : prev));
    }
  };

  return (
    <>
      <ModalShell
        ariaLabel={`Conflict details for ${conflict.key}`}
        variant="drawer"
        onClose={onClose}
        closeDisabled={manualMergeOpen}
        backdropClassName="fixed inset-0 z-40 flex justify-end bg-slate-950/70 backdrop-blur-[1px]"
        panelClassName="flex h-full w-full max-w-6xl flex-col border-l border-slate-800 bg-slate-900 shadow-2xl"
      >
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
              {isAccepted && (
                <span className="rounded border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-300">
                  Accepted
                </span>
              )}
            </div>
            <h2 className="truncate font-mono text-sm font-semibold text-slate-100">
              {conflict.key}
            </h2>
            <p className="text-xs text-slate-400">{conflict.resolution_reason}</p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <button
              type="button"
              disabled={togglingAccept || disabling}
              onClick={() => void handleToggleAcceptance()}
              className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs font-semibold transition disabled:opacity-40 ${
                isAccepted
                  ? "border-emerald-500/50 bg-emerald-500/20 text-emerald-200 hover:bg-emerald-500/30"
                  : "border-slate-700 bg-slate-800 text-slate-200 hover:border-emerald-500/50 hover:text-emerald-200"
              }`}
            >
              {togglingAccept ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Check className="h-3.5 w-3.5" />
              )}
              {isAccepted ? "Accepted (Unaccept)" : "Accept Resolution"}
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded-md p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
              title="Close diff drawer"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Resolve to Patch Bar */}
        <div className="space-y-2 border-b border-slate-800 bg-slate-950/75 px-5 py-3 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-slate-300">Target Patch:</span>
              <select
                aria-label="Target Patch"
                value={creatingPatch ? "__new__" : targetPatchSlug}
                onChange={(e) => {
                  const val = e.target.value;
                  if (val === "__new__") {
                    setCreatingPatch(true);
                    setTargetPatchSlug("__new__");
                  } else {
                    setCreatingPatch(false);
                    setTargetPatchSlug(val);
                  }
                }}
                className="max-w-[230px] rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
              >
                {patches.map((p) => (
                  <option key={p.slug} value={p.slug}>
                    {p.name}
                  </option>
                ))}
                <option value="__new__">+ New Patch…</option>
              </select>

              {creatingPatch && (
                <div className="flex items-center gap-1.5">
                  <input
                    aria-label="New patch name"
                    type="text"
                    value={newPatchName}
                    onChange={(e) => setNewPatchName(e.target.value)}
                    placeholder="New patch name..."
                    className="w-44 rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
                  />
                  <button
                    type="button"
                    disabled={!newPatchName.trim() || resolvingSide !== null || disabling}
                    onClick={() => void handleCreateInlinePatch()}
                    className="inline-flex items-center gap-1 rounded-md bg-cyan-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-cyan-500 disabled:opacity-40"
                  >
                    {resolvingSide === "create" ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Plus className="h-3 w-3" />
                    )}
                    Create
                  </button>
                </div>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={
                  !canResolveToSelectedPatch ||
                  isUnsupportedObjectRule ||
                  resolvingSide !== null ||
                  disabling
                }
                onClick={() => void handleQuickResolve("left")}
                title={
                  isTruncationTarget
                    ? TRUNCATION_BLOCK_REASON
                    : isUnsupportedObjectRule
                      ? `Object-level new-file patching is not supported for ${conflict.rule}; use a Tier 1 full-file override instead.`
                      : `Copy ${leftEntry?.mod_name ?? "Left"} into selected patch`
                }
                className="inline-flex items-center gap-1.5 rounded-md border border-amber-500/40 bg-amber-500/15 px-2.5 py-1 text-[11px] font-semibold text-amber-200 hover:bg-amber-500/25 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {resolvingSide === "left" ? (
                  <Loader2 className="h-3 w-3 animate-spin" />
                ) : (
                  <Check className="h-3 w-3" />
                )}
                Take Left ({leftEntry?.mod_name ?? `L${leftLayer}`})
              </button>

              <button
                type="button"
                disabled={
                  !canResolveToSelectedPatch ||
                  isUnsupportedObjectRule ||
                  resolvingSide !== null ||
                  disabling
                }
                onClick={() => void handleQuickResolve("right")}
                title={
                  isTruncationTarget
                    ? TRUNCATION_BLOCK_REASON
                    : isUnsupportedObjectRule
                      ? `Object-level new-file patching is not supported for ${conflict.rule}; use a Tier 1 full-file override instead.`
                      : `Copy ${rightEntry?.mod_name ?? "Right"} into selected patch`
                }
                className="inline-flex items-center gap-1.5 rounded-md border border-cyan-500/40 bg-cyan-500/15 px-2.5 py-1 text-[11px] font-semibold text-cyan-200 hover:bg-cyan-500/25 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {resolvingSide === "right" ? (
                  <Loader2 className="h-3 w-3 animate-spin" />
                ) : (
                  <Check className="h-3 w-3" />
                )}
                Take Right ({rightEntry?.mod_name ?? `L${rightLayer}`})
              </button>

              <button
                type="button"
                disabled={
                  !canResolveToSelectedPatch ||
                  isUnsupportedObjectRule ||
                  isBinaryTier1 ||
                  loading ||
                  !diffData ||
                  resolvingSide !== null ||
                  disabling
                }
                onClick={() => setManualMergeOpen(true)}
                title={
                  isTruncationTarget
                    ? TRUNCATION_BLOCK_REASON
                    : isUnsupportedObjectRule
                      ? `Object-level new-file patching is not supported for ${conflict.rule}.`
                      : isBinaryTier1
                        ? "Text merge is disabled for binary assets."
                        : "Open side-by-side manual merge editor"
                }
                className="inline-flex items-center gap-1.5 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 text-[11px] font-semibold text-emerald-200 hover:bg-emerald-500/25 disabled:cursor-not-allowed disabled:opacity-40"
              >
                <GitMerge className="h-3 w-3" />
                Manual Merge / Edit
              </button>
            </div>
          </div>

          {isUnsupportedObjectRule && (
            <div
              className={`flex items-center gap-2 rounded-md border px-3 py-1.5 text-[11px] ${
                isTruncationTarget
                  ? "border-rose-500/35 bg-rose-950/30 text-rose-200"
                  : "border-amber-500/30 bg-amber-950/30 text-amber-200"
              }`}
            >
              <ShieldAlert
                className={`h-3.5 w-3.5 shrink-0 ${
                  isTruncationTarget ? "text-rose-400" : "text-amber-400"
                }`}
              />
              {isTruncationTarget ? (
                <span>{TRUNCATION_BLOCK_REASON}</span>
              ) : (
                <span>
                  Object-level new-file patching is disabled for{" "}
                  <span className="font-mono font-semibold">{conflict.rule}</span> folders (creating
                  a new file causes duplicate execution). Resolve via a Tier 1 full-file override
                  instead.
                </span>
              )}
            </div>
          )}

          {isBinaryTier1 && (
            <div className="flex items-center gap-2 rounded-md border border-violet-500/35 bg-violet-950/30 px-3 py-1.5 text-[11px] text-violet-200">
              <Binary className="h-3.5 w-3.5 shrink-0 text-violet-400" />
              <span>
                Binary Tier-1 asset detected — <strong>Take Left / Take Right</strong> copies raw bytes verbatim; text merge is disabled.
              </span>
            </div>
          )}

          {resolveError && (
            <div className="flex items-start gap-2 rounded-md border border-rose-500/40 bg-rose-950/40 px-3 py-1.5 text-[11px] text-rose-200">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-400" />
              <div className="space-y-0.5">
                <p>{resolveError}</p>
                {resolveBlockingRelpath && (
                  <p className="font-mono text-[10px] text-rose-300">
                    Blocking file: {resolveBlockingRelpath}
                  </p>
                )}
              </div>
            </div>
          )}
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
                const sharesLayer =
                  entry.status === "truncated" &&
                  sortedTimeline.some(
                    (other) => other !== entry && other.layer_index === entry.layer_index,
                  );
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
                      {!sharesLayer && (
                        <>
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
                        </>
                      )}
                      {onDisableMod &&
                        entry.layer_index > 0 &&
                        entry.registry_id &&
                        enabledModIds?.has(entry.registry_id) && (
                          <button
                            type="button"
                            disabled={disabling}
                            onClick={() => void handleDisableMod(entry.registry_id)}
                            title={`Disable "${entry.mod_name}" in active playset`}
                            className="inline-flex items-center gap-1 rounded border border-rose-500/35 bg-rose-500/10 px-2 py-1 text-[11px] font-medium text-rose-200 transition hover:bg-rose-500/20 disabled:cursor-not-allowed disabled:opacity-50"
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
                    {Array.from(
                      sortedTimeline
                        .reduce((map, e) => {
                          const prev = map.get(e.layer_index);
                          if (
                            !prev ||
                            (e.status === "winner" && prev.status !== "winner") ||
                            (prev.status === "truncated" && e.status !== "truncated")
                          ) {
                            map.set(e.layer_index, e);
                          }
                          return map;
                        }, new Map<number, ProvenanceEntryDto>())
                        .values(),
                    ).map((e) => (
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
                    {Array.from(
                      sortedTimeline
                        .reduce((map, e) => {
                          const prev = map.get(e.layer_index);
                          if (
                            !prev ||
                            (e.status === "winner" && prev.status !== "winner") ||
                            (prev.status === "truncated" && e.status !== "truncated")
                          ) {
                            map.set(e.layer_index, e);
                          }
                          return map;
                        }, new Map<number, ProvenanceEntryDto>())
                        .values(),
                    ).map((e) => (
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
      </ModalShell>

      {selectedPatch && diffData && (
        <ManualMergeModal
          open={manualMergeOpen}
          conflict={conflict}
          patchSlug={selectedPatch.slug}
          patchName={selectedPatch.name}
          leftLabel={leftEntry ? formatLayerLabel(leftEntry) : `L${leftLayer}`}
          rightLabel={rightEntry ? formatLayerLabel(rightEntry) : `L${rightLayer}`}
          leftLayer={leftLayer}
          rightLayer={rightLayer}
          leftText={diffData.left_text}
          rightText={diffData.right_text}
          initialSeedSide="right"
          onClose={() => setManualMergeOpen(false)}
          onSaved={async (res) => {
            await onResolved(
              `Saved manual merge for "${conflict.key}" into "${selectedPatch.name}".${res.replaced ? " Replaced existing entry." : ""}`,
            );
          }}
        />
      )}
    </>
  );
}
