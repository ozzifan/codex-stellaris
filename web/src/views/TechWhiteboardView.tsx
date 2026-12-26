import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  Crosshair,
  GitBranch,
  Link2,
  Loader2,
  Lock,
  Plus,
  RotateCcw,
  Save,
  Search,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import { useLeavePrompt } from "../utils/useLeavePrompt";
import type {
  PatchSummary,
  TechLayoutEdit,
  TechNodeDto,
  TechSubgraphResponse,
} from "../api/types";

interface PendingEdit {
  tier?: number | null;
  prerequisites?: string[];
}

interface SvgEdge {
  source: string;
  target: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  isDirty: boolean;
  locked: boolean;
}

function sameStringArray(a: string[], b: string[]): boolean {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) {
    if (a[i] !== b[i]) return false;
  }
  return true;
}

function wouldCreateCycle(
  techId: string,
  candidatePrereqId: string,
  getPrereqs: (id: string) => string[],
): boolean {
  if (techId === candidatePrereqId) return true;
  // Adding edge: candidatePrereqId -> techId (techId depends on candidatePrereqId).
  // Cycle exists if techId is already reachable as an ancestor of candidatePrereqId.
  const visited = new Set<string>();
  const stack = [candidatePrereqId];
  while (stack.length > 0) {
    const cur = stack.pop()!;
    if (cur === techId) return true;
    if (visited.has(cur)) continue;
    visited.add(cur);
    for (const p of getPrereqs(cur)) {
      if (!visited.has(p)) stack.push(p);
    }
  }
  return false;
}

function areaBadgeClass(area: string | null): string {
  switch (area?.toLowerCase()) {
    case "physics":
      return "border-sky-500/40 bg-sky-500/15 text-sky-300";
    case "society":
      return "border-emerald-500/40 bg-emerald-500/15 text-emerald-300";
    case "engineering":
      return "border-amber-500/40 bg-amber-500/15 text-amber-300";
    default:
      return "border-slate-600 bg-slate-800 text-slate-300";
  }
}

export function TechWhiteboardView() {
  const initialParams = useMemo(() => {
    const qs = new URLSearchParams(window.location.search);
    return {
      tech: qs.get("tech"),
      area: qs.get("area"),
    };
  }, []);

  const [allNodes, setAllNodes] = useState<TechNodeDto[]>([]);
  const [areas, setAreas] = useState<string[]>([]);
  const [serverMaxTier, setServerMaxTier] = useState<number>(5);
  const [patches, setPatches] = useState<PatchSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  // Scope & Filters
  const [focusTechId, setFocusTechId] = useState<string | null>(initialParams.tech);
  const [subgraph, setSubgraph] = useState<TechSubgraphResponse | null>(null);
  const [areaFilter, setAreaFilter] = useState<string>(
    initialParams.area || (initialParams.tech ? "all" : "physics"),
  );
  const [searchQuery, setSearchQuery] = useState("");
  const [dirtyOnly, setDirtyOnly] = useState(false);
  const [showAllEdges, setShowAllEdges] = useState(false);

  // Interactive editing state
  const [pendingEdits, setPendingEdits] = useState<Record<string, PendingEdit>>({});
  const [selectedTechId, setSelectedTechId] = useState<string | null>(initialParams.tech);
  const [hoveredTechId, setHoveredTechId] = useState<string | null>(null);
  const [rewireTargetId, setRewireTargetId] = useState<string | null>(null);
  const [draggedTechId, setDraggedTechId] = useState<string | null>(null);
  const [dragOverTier, setDragOverTier] = useState<string | null>(null);

  // Patch saving state
  const [selectedSlug, setSelectedSlug] = useState("");
  const [creatingPatch, setCreatingPatch] = useState(false);
  const [newPatchName, setNewPatchName] = useState("");
  const [saving, setSaving] = useState(false);

  // SVG measurement refs
  const canvasRef = useRef<HTMLDivElement | null>(null);
  const cardRefs = useRef<Map<string, HTMLDivElement>>(new Map());
  const [svgEdges, setSvgEdges] = useState<SvgEdge[]>([]);
  const [svgSize, setSvgSize] = useState<{ width: number; height: number }>({
    width: 0,
    height: 0,
  });

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [treeRes, patchesRes] = await Promise.all([
        api.getTechTree(),
        api.listPatches().catch(() => ({ patches: [] as PatchSummary[] })),
      ]);
      setAllNodes(treeRes.nodes);
      setAreas(treeRes.areas);
      setServerMaxTier(Math.max(5, treeRes.max_tier));
      setPatches(patchesRes.patches);
      if (patchesRes.patches.length > 0) {
        setSelectedSlug((prev) => prev || patchesRes.patches[0].slug);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to load technology tree.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  useEffect(() => {
    if (!focusTechId) {
      setSubgraph(null);
      return;
    }
    let cancelled = false;
    api
      .getTechSubgraph(focusTechId, 4)
      .then((res) => {
        if (!cancelled) setSubgraph(res);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.detail : `Failed to load subgraph for ${focusTechId}.`);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [focusTechId]);

  const nodeById = useMemo(() => {
    const map = new Map<string, TechNodeDto>();
    for (const n of allNodes) map.set(n.tech_id, n);
    return map;
  }, [allNodes]);

  const getEffectiveTier = useCallback(
    (node: TechNodeDto): number | null => {
      const edit = pendingEdits[node.tech_id];
      if (edit && edit.tier !== undefined) return edit.tier;
      return node.tier;
    },
    [pendingEdits],
  );

  const getEffectivePrereqs = useCallback(
    (node: TechNodeDto): string[] => {
      const edit = pendingEdits[node.tech_id];
      if (edit && edit.prerequisites !== undefined) return edit.prerequisites;
      return node.prerequisites;
    },
    [pendingEdits],
  );

  const getEffectivePrereqsById = useCallback(
    (techId: string): string[] => {
      const node = nodeById.get(techId);
      if (!node) return [];
      return getEffectivePrereqs(node);
    },
    [nodeById, getEffectivePrereqs],
  );

  const isNodeDirty = useCallback(
    (node: TechNodeDto): boolean => {
      const edit = pendingEdits[node.tech_id];
      if (!edit) return false;
      const tierChanged = edit.tier !== undefined && edit.tier !== node.tier;
      const prereqChanged =
        edit.prerequisites !== undefined &&
        !sameStringArray(edit.prerequisites, node.prerequisites);
      return tierChanged || prereqChanged;
    },
    [pendingEdits],
  );

  const dirtyNodes = useMemo(
    () => allNodes.filter((n) => isNodeDirty(n)),
    [allNodes, isNodeDirty],
  );
  useLeavePrompt(dirtyNodes.length > 0);

  const subgraphIds = useMemo(() => {
    if (!focusTechId || !subgraph) return null;
    return new Set(subgraph.nodes.map((n) => n.tech_id));
  }, [focusTechId, subgraph]);

  const visibleNodes = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return allNodes.filter((n) => {
      if (subgraphIds && !subgraphIds.has(n.tech_id)) return false;
      if (areaFilter !== "all" && (n.area ?? "").toLowerCase() !== areaFilter.toLowerCase()) {
        return false;
      }
      if (dirtyOnly && !isNodeDirty(n)) return false;
      if (
        q &&
        !n.tech_id.toLowerCase().includes(q) &&
        !n.name.toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [allNodes, subgraphIds, areaFilter, dirtyOnly, isNodeDirty, searchQuery]);

  const maxVisibleTier = useMemo(() => {
    let maxT = serverMaxTier;
    for (const n of visibleNodes) {
      const t = getEffectiveTier(n);
      if (t !== null && t > maxT) maxT = t;
    }
    return maxT;
  }, [serverMaxTier, visibleNodes, getEffectiveTier]);

  const tierColumns = useMemo(() => {
    const cols: (number | null)[] = [];
    for (let t = 0; t <= maxVisibleTier; t += 1) {
      cols.push(t);
    }
    cols.push(null); // Untiered
    return cols;
  }, [maxVisibleTier]);

  const nodesByTier = useMemo(() => {
    const grouped = new Map<string, TechNodeDto[]>();
    for (const t of tierColumns) {
      grouped.set(t === null ? "untiered" : String(t), []);
    }
    for (const n of visibleNodes) {
      const t = getEffectiveTier(n);
      const key = t === null ? "untiered" : String(t);
      const list = grouped.get(key) ?? [];
      list.push(n);
      grouped.set(key, list);
    }
    return grouped;
  }, [tierColumns, visibleNodes, getEffectiveTier]);

  // Update node tier
  const setNodeTier = useCallback(
    (techId: string, newTier: number | null) => {
      const node = nodeById.get(techId);
      if (!node) return;
      setError(null);
      setPendingEdits((prev) => {
        const cur = prev[techId] ?? {};
        const next: PendingEdit = { ...cur };
        if (newTier === node.tier) {
          delete next.tier;
        } else {
          next.tier = newTier;
        }
        if (next.tier === undefined && next.prerequisites === undefined) {
          const copy = { ...prev };
          delete copy[techId];
          return copy;
        }
        return { ...prev, [techId]: next };
      });
    },
    [nodeById],
  );

  // Toggle prerequisite for rewireTargetId
  const togglePrerequisite = useCallback(
    (targetTechId: string, prereqId: string) => {
      const targetNode = nodeById.get(targetTechId);
      if (!targetNode) return;
      if (targetNode.has_complex_prerequisites) {
        setError(
          `Cannot rewire prerequisites for "${targetTechId}": complex OR/NOR prerequisites must be edited in Patch Builder.`,
        );
        return;
      }
      if (targetTechId === prereqId) return;

      const curPrereqs = getEffectivePrereqs(targetNode);
      const exists = curPrereqs.includes(prereqId);

      if (!exists && wouldCreateCycle(targetTechId, prereqId, getEffectivePrereqsById)) {
        setError(
          `Cycle rejected: adding "${prereqId}" as a prerequisite of "${targetTechId}" would create a circular dependency.`,
        );
        return;
      }

      setError(null);
      const updated = exists
        ? curPrereqs.filter((p) => p !== prereqId)
        : [...curPrereqs, prereqId];

      setPendingEdits((prev) => {
        const cur = prev[targetTechId] ?? {};
        const next: PendingEdit = { ...cur };
        if (sameStringArray(updated, targetNode.prerequisites)) {
          delete next.prerequisites;
        } else {
          next.prerequisites = updated;
        }
        if (next.tier === undefined && next.prerequisites === undefined) {
          const copy = { ...prev };
          delete copy[targetTechId];
          return copy;
        }
        return { ...prev, [targetTechId]: next };
      });
    },
    [nodeById, getEffectivePrereqs, getEffectivePrereqsById],
  );

  const resetNode = useCallback((techId: string) => {
    setPendingEdits((prev) => {
      const copy = { ...prev };
      delete copy[techId];
      return copy;
    });
  }, []);

  // Compute SVG Bezier curves between visible cards
  const recomputeEdges = useCallback(() => {
    const container = canvasRef.current;
    if (!container) return;

    const cRect = container.getBoundingClientRect();
    setSvgSize({
      width: container.scrollWidth,
      height: container.scrollHeight,
    });

    const visibleSet = new Set(visibleNodes.map((n) => n.tech_id));
    const activeId = rewireTargetId ?? hoveredTechId ?? selectedTechId ?? focusTechId;
    const allowAll = showAllEdges && visibleNodes.length <= 80;

    const edges: SvgEdge[] = [];
    for (const node of visibleNodes) {
      const prereqs = getEffectivePrereqs(node);
      for (const pId of prereqs) {
        if (!visibleSet.has(pId)) continue;
        const isRelevant =
          allowAll ||
          (activeId !== null && (node.tech_id === activeId || pId === activeId));
        if (!isRelevant) continue;

        const srcEl = cardRefs.current.get(pId);
        const dstEl = cardRefs.current.get(node.tech_id);
        if (!srcEl || !dstEl) continue;

        const sRect = srcEl.getBoundingClientRect();
        const dRect = dstEl.getBoundingClientRect();

        const x1 = sRect.right - cRect.left + container.scrollLeft;
        const y1 = sRect.top - cRect.top + container.scrollTop + sRect.height / 2;
        const x2 = dRect.left - cRect.left + container.scrollLeft;
        const y2 = dRect.top - cRect.top + container.scrollTop + dRect.height / 2;

        const edit = pendingEdits[node.tech_id];
        const isDirty =
          edit?.prerequisites !== undefined && !node.prerequisites.includes(pId);

        edges.push({
          source: pId,
          target: node.tech_id,
          x1,
          y1,
          x2,
          y2,
          isDirty,
          locked: node.has_complex_prerequisites,
        });
      }
    }
    setSvgEdges(edges);
  }, [
    visibleNodes,
    rewireTargetId,
    hoveredTechId,
    selectedTechId,
    focusTechId,
    showAllEdges,
    getEffectivePrereqs,
    pendingEdits,
  ]);

  useLayoutEffect(() => {
    recomputeEdges();
  }, [recomputeEdges]);

  useEffect(() => {
    const onResize = () => recomputeEdges();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [recomputeEdges]);

  const handleSaveLayout = async () => {
    if (dirtyNodes.length === 0) return;
    setSaving(true);
    setError(null);
    setSuccessMsg(null);
    try {
      let targetSlug = selectedSlug;
      if (creatingPatch) {
        const trimmed = newPatchName.trim();
        if (!trimmed) {
          setError("Enter a name for the new patch mod.");
          setSaving(false);
          return;
        }
        const created = await api.createPatch({ name: trimmed });
        targetSlug = created.meta.slug;
        setSelectedSlug(targetSlug);
        setCreatingPatch(false);
        setNewPatchName("");
      }
      if (!targetSlug) {
        setError("Select or create a target patch mod.");
        setSaving(false);
        return;
      }

      const edits: TechLayoutEdit[] = dirtyNodes.map((n) => {
        const edit = pendingEdits[n.tech_id] ?? {};
        const payload: TechLayoutEdit = { tech_id: n.tech_id };
        if (edit.tier !== undefined) payload.tier = edit.tier;
        if (edit.prerequisites !== undefined) payload.prerequisites = edit.prerequisites;
        return payload;
      });

      const res = await api.saveTechLayoutToPatch(targetSlug, { edits });
      setPendingEdits({});
      setRewireTargetId(null);
      await loadData();
      setSuccessMsg(
        `Saved ${res.updated_count} tech layout edit(s) to patch "${targetSlug}". Deploy in Patch Builder to apply to your playset.`,
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to save tech layout.");
    } finally {
      setSaving(false);
    }
  };

  // Memoised so that hovering a card redraws only the edges.
  const tierColumnCards = useMemo(
    () => (
      <div className="relative z-20 flex min-w-max items-start gap-4">
        {tierColumns.map((tierVal) => {
          const colKey = tierVal === null ? "untiered" : String(tierVal);
          const colNodes = nodesByTier.get(colKey) ?? [];
          if (focusTechId !== null && colNodes.length === 0) {
            return null;
          }
          const isDropActive = dragOverTier === colKey;

          return (
            <div
              key={colKey}
              onDragOver={(e) => {
                e.preventDefault();
                setDragOverTier(colKey);
              }}
              onDragLeave={() => setDragOverTier((prev) => (prev === colKey ? null : prev))}
              onDrop={(e) => {
                e.preventDefault();
                setDragOverTier(null);
                const tid = e.dataTransfer.getData("text/plain") || draggedTechId;
                if (tid) setNodeTier(tid, tierVal);
                setDraggedTechId(null);
              }}
              className={`flex w-72 shrink-0 flex-col rounded-xl border transition ${
                isDropActive
                  ? "border-cyan-400 bg-cyan-950/25"
                  : "border-slate-800 bg-slate-900/60"
              }`}
            >
              <div className="flex items-center justify-between border-b border-slate-800 px-3 py-2">
                <span className="text-xs font-bold text-slate-200">
                  {tierVal === null ? "Untiered" : `Tier ${tierVal}`}
                </span>
                <span className="rounded-full bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-slate-400">
                  {colNodes.length}
                </span>
              </div>

              <div className="space-y-2.5 p-2.5">
                {colNodes.length === 0 ? (
                  <div className="rounded-lg border border-dashed border-slate-800 py-8 text-center text-[11px] text-slate-500">
                    Drop tech card here
                  </div>
                ) : (
                  colNodes.map((node) => {
                    const dirty = isNodeDirty(node);
                    const effTier = getEffectiveTier(node);
                    const effPrereqs = getEffectivePrereqs(node);
                    const isSelected = selectedTechId === node.tech_id;
                    const isRewireTarget = rewireTargetId === node.tech_id;
                    const isPrereqOfRewireTarget =
                      rewireTargetId !== null &&
                      rewireTargetId !== node.tech_id &&
                      (getEffectivePrereqsById(rewireTargetId).includes(node.tech_id));

                    return (
                      <div
                        key={node.tech_id}
                        ref={(el) => {
                          if (el) cardRefs.current.set(node.tech_id, el);
                          else cardRefs.current.delete(node.tech_id);
                        }}
                        draggable
                        onDragStart={(e) => {
                          setDraggedTechId(node.tech_id);
                          e.dataTransfer.setData("text/plain", node.tech_id);
                        }}
                        onDragEnd={() => {
                          setDraggedTechId(null);
                          setDragOverTier(null);
                        }}
                        onMouseEnter={() => setHoveredTechId(node.tech_id)}
                        onMouseLeave={() =>
                          setHoveredTechId((prev) => (prev === node.tech_id ? null : prev))
                        }
                        onClick={() => {
                          if (rewireTargetId && rewireTargetId !== node.tech_id) {
                            togglePrerequisite(rewireTargetId, node.tech_id);
                          } else {
                            setSelectedTechId(node.tech_id);
                          }
                        }}
                        className={`cursor-pointer rounded-lg border p-2.5 text-xs shadow-sm transition ${
                          isRewireTarget
                            ? "border-violet-400 bg-violet-950/40 ring-1 ring-violet-400/50"
                            : isPrereqOfRewireTarget
                              ? "border-cyan-400 bg-cyan-950/35"
                              : dirty
                                ? "border-amber-500/60 bg-amber-950/20"
                                : isSelected
                                  ? "border-cyan-500/60 bg-slate-800/90"
                                  : "border-slate-800 bg-slate-950/80 hover:border-slate-700"
                        }`}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            {/* The click bubbles to the card. */}
                            <button
                              type="button"
                              aria-label={
                                rewireTargetId && !isRewireTarget
                                  ? `${node.name}: prerequisite of ${rewireTargetId}`
                                  : undefined
                              }
                              aria-pressed={
                                rewireTargetId && !isRewireTarget
                                  ? isPrereqOfRewireTarget
                                  : isSelected
                              }
                              className="block w-full truncate text-left font-semibold text-slate-100"
                            >
                              {node.name}
                            </button>
                            <div className="truncate font-mono text-[10px] text-slate-400">
                              {node.tech_id}
                            </div>
                          </div>
                          <div className="flex shrink-0 items-center gap-1">
                            {dirty && (
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  resetNode(node.tech_id);
                                }}
                                title="Reset changes for this tech"
                                className="rounded p-0.5 text-amber-300 hover:bg-amber-500/20"
                              >
                                <RotateCcw className="h-3 w-3" />
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                setFocusTechId(node.tech_id);
                              }}
                              title="Focus subgraph"
                              className="rounded p-0.5 text-slate-400 hover:bg-slate-800 hover:text-cyan-300"
                            >
                              <Crosshair className="h-3 w-3" />
                            </button>
                          </div>
                        </div>

                        {/* Badges */}
                        <div className="mt-1.5 flex flex-wrap items-center gap-1">
                          {node.area && (
                            <span
                              className={`rounded border px-1.5 py-0.5 text-[10px] capitalize ${areaBadgeClass(node.area)}`}
                            >
                              {node.area}
                            </span>
                          )}
                          {node.cost !== null && (
                            <span className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                              {node.cost}
                            </span>
                          )}
                          {node.is_rare && (
                            <span className="inline-flex items-center gap-0.5 rounded border border-violet-500/40 bg-violet-500/15 px-1.5 py-0.5 text-[10px] text-violet-300">
                              <Sparkles className="h-2.5 w-2.5" />
                              Rare
                            </span>
                          )}
                          {node.is_dangerous && (
                            <span className="rounded border border-rose-500/40 bg-rose-500/15 px-1.5 py-0.5 text-[10px] text-rose-300">
                              Dangerous
                            </span>
                          )}
                          {node.has_complex_prerequisites && (
                            <span
                              title="Complex OR/NOR prerequisites — tier edits allowed; prereq edits must use Patch Builder"
                              className="inline-flex items-center gap-0.5 rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300"
                            >
                              <Lock className="h-2.5 w-2.5" />
                              OR/NOR
                            </span>
                          )}
                        </div>

                        {/* Prerequisites chips */}
                        {effPrereqs.length > 0 && (
                          <div className="mt-2 flex flex-wrap gap-1">
                            {effPrereqs.map((pId) => (
                              <span
                                key={pId}
                                className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-300"
                              >
                                {pId}
                                {!node.has_complex_prerequisites && (
                                  <button
                                    type="button"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      togglePrerequisite(node.tech_id, pId);
                                    }}
                                    title={`Remove prerequisite ${pId}`}
                                    className="text-slate-500 hover:text-rose-400"
                                  >
                                    <X className="h-2.5 w-2.5" />
                                  </button>
                                )}
                              </span>
                            ))}
                          </div>
                        )}

                        {/* Footer Controls: Accessible Tier Select + Rewire Prereqs */}
                        <div
                          className="mt-2 flex items-center justify-between gap-2 border-t border-slate-800/80 pt-2"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <select
                            aria-label={`Tier for ${node.tech_id}`}
                            value={effTier === null ? "untiered" : String(effTier)}
                            onChange={(e) => {
                              const v = e.target.value;
                              setNodeTier(node.tech_id, v === "untiered" ? null : Number(v));
                            }}
                            className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[10px] text-slate-200 focus:border-cyan-500 focus:outline-none"
                          >
                            {tierColumns.map((t) => (
                              <option
                                key={t === null ? "untiered" : t}
                                value={t === null ? "untiered" : String(t)}
                              >
                                {t === null ? "Untiered" : `Tier ${t}`}
                              </option>
                            ))}
                          </select>

                          <button
                            type="button"
                            disabled={node.has_complex_prerequisites}
                            onClick={() =>
                              setRewireTargetId((prev) =>
                                prev === node.tech_id ? null : node.tech_id,
                              )
                            }
                            title={
                              node.has_complex_prerequisites
                                ? "Complex OR/NOR prerequisites cannot be rewired here"
                                : "Click to add/remove prerequisites for this tech"
                            }
                            className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium transition disabled:cursor-not-allowed disabled:opacity-40 ${
                              isRewireTarget
                                ? "border-violet-400 bg-violet-500/25 text-violet-200"
                                : "border-slate-700 bg-slate-900 text-slate-300 hover:border-cyan-500/50 hover:text-cyan-200"
                            }`}
                          >
                            <Link2 className="h-2.5 w-2.5" />
                            {isRewireTarget ? "Rewiring..." : "Rewire Prereqs"}
                          </button>
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </div>
          );
        })}
      </div>
    ),
    [
      tierColumns,
      nodesByTier,
      focusTechId,
      dragOverTier,
      draggedTechId,
      selectedTechId,
      rewireTargetId,
      isNodeDirty,
      getEffectiveTier,
      getEffectivePrereqs,
      getEffectivePrereqsById,
      setNodeTier,
      togglePrerequisite,
      resetNode,
    ],
  );

  return (
    <div className="flex h-screen flex-col bg-slate-950 text-slate-100">
      {/* Top Toolbar */}
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 bg-slate-900/90 px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2">
            <GitBranch className="h-4 w-4 text-cyan-400" />
            <h1 className="text-sm font-bold tracking-tight text-slate-100">
              Tech Whiteboard
            </h1>
            <span className="rounded-full bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-cyan-300">
              {visibleNodes.length} / {allNodes.length}
            </span>
          </div>

          {/* Area Filter */}
          <div className="flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-xs">
            {["all", "physics", "society", "engineering", ...areas.filter((a) => !["physics", "society", "engineering"].includes(a.toLowerCase()))].map((a) => (
              <button
                key={a}
                type="button"
                onClick={() => setAreaFilter(a)}
                className={`rounded-md px-2.5 py-1 capitalize transition ${
                  areaFilter.toLowerCase() === a.toLowerCase()
                    ? "bg-cyan-500/20 font-semibold text-cyan-200"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {a}
              </button>
            ))}
          </div>

          {/* Search */}
          <div className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
            <input
              aria-label="Search technologies"
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Filter tech name or ID..."
              className="w-52 rounded-md border border-slate-700 bg-slate-950 py-1 pr-2.5 pl-8 text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
            />
          </div>

          {/* Dirty Only Toggle */}
          <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-300">
            <input
              type="checkbox"
              checked={dirtyOnly}
              onChange={(e) => setDirtyOnly(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-900 text-cyan-500 focus:ring-0"
            />
            Dirty only ({dirtyNodes.length})
          </label>

          {/* Show All Edges */}
          {visibleNodes.length <= 80 && (
            <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-300">
              <input
                type="checkbox"
                checked={showAllEdges}
                onChange={(e) => setShowAllEdges(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-900 text-cyan-500 focus:ring-0"
              />
              Show all curves
            </label>
          )}

          {/* Focus Subgraph Pill */}
          {focusTechId && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-cyan-500/40 bg-cyan-500/15 px-2.5 py-1 text-xs text-cyan-200">
              <Crosshair className="h-3 w-3" />
              Focus: <span className="font-mono">{focusTechId}</span>
              <button
                type="button"
                onClick={() => setFocusTechId(null)}
                className="rounded-full p-0.5 hover:bg-cyan-500/25"
                title="Clear subgraph focus"
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          )}
        </div>

        {/* Save Controls */}
        <div className="flex flex-wrap items-center gap-2">
          {rewireTargetId && (
            <div className="flex items-center gap-2 rounded-md border border-violet-500/50 bg-violet-950/60 px-2.5 py-1 text-xs text-violet-200">
              <Link2 className="h-3.5 w-3.5 text-violet-300" />
              <span>
                Rewiring <strong className="font-mono">{rewireTargetId}</strong> — click cards to toggle prereqs
              </span>
              <button
                type="button"
                onClick={() => setRewireTargetId(null)}
                className="rounded bg-violet-500/20 px-1.5 py-0.5 text-[10px] hover:bg-violet-500/30"
              >
                Done
              </button>
            </div>
          )}

          {creatingPatch ? (
            <input
              aria-label="New patch name"
              type="text"
              value={newPatchName}
              onChange={(e) => setNewPatchName(e.target.value)}
              placeholder="New patch name..."
              className="w-44 rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
            />
          ) : (
            <select
              aria-label="Target patch"
              value={selectedSlug}
              onChange={(e) => setSelectedSlug(e.target.value)}
              className="max-w-[200px] rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-200 focus:border-cyan-500 focus:outline-none"
            >
              {patches.length === 0 && <option value="">No patches yet</option>}
              {patches.map((p) => (
                <option key={p.slug} value={p.slug}>
                  {p.name}
                </option>
              ))}
            </select>
          )}

          <button
            type="button"
            onClick={() => setCreatingPatch((v) => !v)}
            className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800 px-2 py-1 text-xs text-slate-300 hover:bg-slate-700"
            title={creatingPatch ? "Use existing patch" : "Create new patch"}
          >
            {creatingPatch ? <ArrowLeft className="h-3 w-3" /> : <Plus className="h-3 w-3" />}
            {creatingPatch ? "Existing" : "New"}
          </button>

          {dirtyNodes.length > 0 && (
            <button
              type="button"
              onClick={() => {
                setPendingEdits({});
                setError(null);
              }}
              className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs text-slate-300 hover:bg-slate-700"
            >
              <Trash2 className="h-3.5 w-3.5" />
              Discard ({dirtyNodes.length})
            </button>
          )}

          <button
            type="button"
            disabled={saving || dirtyNodes.length === 0}
            onClick={() => void handleSaveLayout()}
            className="inline-flex items-center gap-1.5 rounded-md bg-cyan-600 px-3 py-1 text-xs font-semibold text-white transition hover:bg-cyan-500 disabled:cursor-not-allowed disabled:opacity-45"
          >
            {saving ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Save className="h-3.5 w-3.5" />
            )}
            Save {dirtyNodes.length > 0 ? `${dirtyNodes.length} ` : ""}to Patch
          </button>
        </div>
      </header>

      {/* Banners */}
      {error && (
        <div className="mx-4 mt-3 flex items-center justify-between gap-2 rounded-lg border border-rose-500/40 bg-rose-950/60 px-3.5 py-2 text-xs text-rose-200">
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
            <span>{error}</span>
          </div>
          <button aria-label="Dismiss error" type="button" onClick={() => setError(null)}>
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {successMsg && (
        <div className="mx-4 mt-3 flex items-center justify-between gap-2 rounded-lg border border-emerald-500/40 bg-emerald-950/60 px-3.5 py-2 text-xs text-emerald-200">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
            <span>{successMsg}</span>
          </div>
          <button aria-label="Dismiss notification" type="button" onClick={() => setSuccessMsg(null)}>
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {subgraph && subgraph.missing_prerequisites.length > 0 && (
        <div className="mx-4 mt-2 rounded-lg border border-amber-500/30 bg-amber-950/30 px-3.5 py-1.5 text-[11px] text-amber-200">
          Missing prerequisite IDs in active playset:{" "}
          <span className="font-mono">{subgraph.missing_prerequisites.join(", ")}</span>
        </div>
      )}

      {/* Whiteboard Canvas */}
      {loading ? (
        <div className="flex flex-1 items-center justify-center gap-2 text-sm text-slate-400">
          <Loader2 className="h-5 w-5 animate-spin text-cyan-400" />
          Building technology graph...
        </div>
      ) : (
        <div
          ref={canvasRef}
          className="relative flex-1 overflow-auto p-4"
        >
          {/* SVG Overlay for Prerequisite -> Unlock Curves */}
          <svg
            width={svgSize.width}
            height={svgSize.height}
            className="pointer-events-none absolute top-0 left-0 z-10"
          >
            <defs>
              <marker
                id="arrow-cyan"
                markerWidth="8"
                markerHeight="6"
                refX="7"
                refY="3"
                orient="auto"
              >
                <polygon points="0 0, 8 3, 0 6" fill="#22d3ee" />
              </marker>
              <marker
                id="arrow-amber"
                markerWidth="8"
                markerHeight="6"
                refX="7"
                refY="3"
                orient="auto"
              >
                <polygon points="0 0, 8 3, 0 6" fill="#fbbf24" />
              </marker>
            </defs>
            {svgEdges.map((edge) => {
              const dx = Math.max(48, Math.abs(edge.x2 - edge.x1) * 0.45);
              const d = `M ${edge.x1} ${edge.y1} C ${edge.x1 + dx} ${edge.y1}, ${edge.x2 - dx} ${edge.y2}, ${edge.x2} ${edge.y2}`;
              return (
                <path
                  key={`${edge.source}->${edge.target}`}
                  d={d}
                  fill="none"
                  stroke={edge.isDirty ? "#fbbf24" : "#22d3ee"}
                  strokeWidth={edge.isDirty ? 2.4 : 1.75}
                  strokeOpacity={0.75}
                  markerEnd={edge.isDirty ? "url(#arrow-amber)" : "url(#arrow-cyan)"}
                  className={edge.locked ? "" : "pointer-events-auto cursor-pointer hover:stroke-rose-400"}
                  onClick={() => {
                    if (!edge.locked) {
                      togglePrerequisite(edge.target, edge.source);
                    }
                  }}
                >
                  <title>
                    {edge.source} → {edge.target}
                    {edge.locked ? " (locked OR/NOR block)" : " (click to remove)"}
                  </title>
                </path>
              );
            })}
          </svg>

          {tierColumnCards}
        </div>
      )}
    </div>
  );
}
