import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Binary,
  Check,
  ChevronDown,
  ChevronRight,
  Code2,
  FilePlus2,
  GitBranch,
  GitCommitHorizontal,
  GitCompare,
  History,
  Loader2,
  Package,
  Pin,
  Plus,
  RefreshCw,
  Rocket,
  RotateCcw,
  Save,
  Search,
  Trash2,
  UploadCloud,
  X,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import { appendLinkMovesSummary } from "../utils/modRecords";
import { formatAutoDisabledPatchesWarning } from "../utils/autoDisable";
import {
  NON_PATCHABLE_RULES,
  TRUNCATION_BLOCK_REASON,
  isTruncationFolder,
} from "../utils/patchRules";
import { useLeavePrompt } from "../utils/useLeavePrompt";
import type {
  AutoDisabledPatchDto,
  EligibleExternalModDto,
  EntryStalenessDto,
  ModSummary,
  ParadoxStatus,
  PatchCommitDto,
  PatchDetail,
  PatchEntryDto,
  PatchSummary,
  PlaysetSummary,
  TrackedExternalPatchDto,
  UpstreamDiffResultDto,
} from "../api/types";
import { WholeFilePatchModal } from "../components/WholeFilePatchModal";
import { PinSourcesModal } from "../components/patches/PinSourcesModal";
import { TrackExternalModModal } from "../components/patches/TrackExternalModModal";
import {
  UpstreamDiffModal,
  formatPinOriginLabel,
} from "../components/patches/UpstreamDiffModal";

export { formatPinOriginLabel };

function stalenessBadgeMeta(staleness: EntryStalenessDto): {
  label: string;
  className: string;
  isBlockedRule: boolean;
  isMuted: boolean;
} {
  switch (staleness.status) {
    case "rule_changed": {
      const isBlockedRule =
        staleness.live_rule != null && NON_PATCHABLE_RULES.has(staleness.live_rule);
      if (isBlockedRule) {
        return {
          label: "Folder no longer accepts object patches",
          className: "border-rose-500/40 bg-rose-500/15 text-rose-300",
          isBlockedRule: true,
          isMuted: false,
        };
      }
      return {
        label: "Rule changed",
        className: "border-amber-500/40 bg-amber-500/15 text-amber-300",
        isBlockedRule: false,
        isMuted: false,
      };
    }
    case "source_changed":
      return {
        label: "Source changed",
        className: "border-amber-500/40 bg-amber-500/15 text-amber-300",
        isBlockedRule: false,
        isMuted: false,
      };
    case "source_object_missing":
      return {
        label: "Source no longer defines this object",
        className: "border-rose-500/40 bg-rose-500/15 text-rose-300",
        isBlockedRule: false,
        isMuted: false,
      };
    case "source_not_in_playset":
      return {
        label: "Source mod not in playset",
        className: "border-amber-500/40 bg-amber-500/15 text-amber-300",
        isBlockedRule: false,
        isMuted: false,
      };
    case "source_not_installed":
      return {
        label: "Source mod not installed",
        className: "border-rose-500/40 bg-rose-500/15 text-rose-300",
        isBlockedRule: false,
        isMuted: false,
      };
    case "unknown":
      return {
        label: "Source not tracked",
        className: "border-slate-700 bg-slate-800/70 text-slate-400",
        isBlockedRule: false,
        isMuted: true,
      };
  }
}

export type PatchBuilderRefreshResult = {
  ok?: boolean;
  autoDisabledPatches?: AutoDisabledPatchDto[];
} | void;

interface PatchBuilderViewProps {
  patches: PatchSummary[];
  allMods?: ModSummary[];
  enabledModIds: ReadonlySet<string>;
  activePlaysetSlug: string | null;
  playsets?: PlaysetSummary[];
  paradoxStatus: ParadoxStatus | null;
  onRefresh: () => Promise<PatchBuilderRefreshResult>;
  onToast: (kind: "ok" | "err" | "warn", text: string) => void;
  onDirtyChange?: (dirty: boolean) => void;
}

type PatchGroupKey =
  | "not_deployed"
  | "unpublished"
  | "not_in_playset"
  | "deployed";

const PATCH_GROUP_ORDER: ReadonlyArray<{ key: PatchGroupKey; label: string }> = [
  { key: "not_deployed", label: "Not Deployed" },
  { key: "unpublished", label: "Unpublished Changes" },
  { key: "not_in_playset", label: "Deployed, not in playset" },
  { key: "deployed", label: "Deployed" },
];

function classifyPatchGroup(
  p: PatchSummary,
  enabledModIds: ReadonlySet<string>,
): PatchGroupKey {
  if (!p.deployed) return "not_deployed";
  if (p.needs_deploy) return "unpublished";
  if (!enabledModIds.has(p.registry_id)) return "not_in_playset";
  return "deployed";
}

function comparePatchesByName(a: PatchSummary, b: PatchSummary): number {
  const byName = a.name.localeCompare(b.name, undefined, { sensitivity: "base" });
  if (byName !== 0) return byName;
  return a.slug.localeCompare(b.slug);
}

type PinnedOrderState = {
  playsetSlug: string | null;
  entries: Map<string, { group: PatchGroupKey; rank: number }>;
};

type MainSubTab = "entries" | "history";

function renderUnifiedDiffLines(diffText: string) {
  const lines = diffText.split("\n");
  return lines.map((line, idx) => {
    let cls = "text-slate-300";
    if (line.startsWith("+") && !line.startsWith("+++")) {
      cls = "bg-emerald-950/45 text-emerald-200";
    } else if (line.startsWith("-") && !line.startsWith("---")) {
      cls = "bg-rose-950/45 text-rose-200";
    } else if (line.startsWith("@@")) {
      cls = "bg-cyan-950/35 text-cyan-300";
    } else if (
      line.startsWith("diff --git") ||
      line.startsWith("index ") ||
      line.startsWith("---") ||
      line.startsWith("+++") ||
      line.startsWith("commit ") ||
      line.startsWith("Author:") ||
      line.startsWith("Date:")
    ) {
      cls = "text-amber-300/90 font-semibold";
    }
    return (
      <div key={idx} className={`px-3 py-0.5 font-mono text-[11px] leading-5 whitespace-pre-wrap break-all ${cls}`}>
        {line || " "}
      </div>
    );
  });
}

export function PatchBuilderView({
  patches,
  allMods = [],
  enabledModIds,
  activePlaysetSlug,
  playsets = [],
  paradoxStatus,
  onRefresh,
  onToast,
  onDirtyChange,
}: PatchBuilderViewProps) {
  const formatPlaysetSlug = (slug: string) =>
    playsets.find((p) => p.slug === slug)?.name ?? slug;
  const [selectedSlug, setSelectedSlug] = useState<string | null>(null);
  const [patchDetail, setPatchDetail] = useState<PatchDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);

  // New Patch inline form
  const [showNewPatchForm, setShowNewPatchForm] = useState(false);
  const [newPatchName, setNewPatchName] = useState("");
  const [newPatchSlug, setNewPatchSlug] = useState("");
  const [newPatchDesc, setNewPatchDesc] = useState("");

  // Sub-tabs
  const [subTab, setSubTab] = useState<MainSubTab>("entries");

  // Entries & Editor state
  const [entrySearch, setEntrySearch] = useState("");
  const [selectedEntryId, setSelectedEntryId] = useState<string | null>(null);
  const [editorContent, setEditorContent] = useState("");
  const [editorTargetFilename, setEditorTargetFilename] = useState("");
  const [editorDirty, setEditorDirty] = useState(false);
  const detailReqIdRef = useRef(0);
  const loadedEntryKeyRef = useRef<string | null>(null);
  const [showAddEntryForm, setShowAddEntryForm] = useState(false);
  const [wholeFileModalOpen, setWholeFileModalOpen] = useState(false);
  const [pinSourcesOpen, setPinSourcesOpen] = useState(false);
  const [upstreamDiffTarget, setUpstreamDiffTarget] = useState<{
    title: string;
    loadDiff: () => Promise<UpstreamDiffResultDto>;
    onRepin?: () => Promise<void>;
  } | null>(null);

  const [externalExpanded, setExternalExpanded] = useState(false);
  const [externalPatches, setExternalPatches] = useState<TrackedExternalPatchDto[]>([]);
  const [eligibleExternalMods, setEligibleExternalMods] = useState<EligibleExternalModDto[]>([]);
  const [externalStoreError, setExternalStoreError] = useState<string | null>(null);
  const [externalLoadError, setExternalLoadError] = useState<string | null>(null);
  const [externalLoading, setExternalLoading] = useState(false);
  const [trackModalState, setTrackModalState] = useState<{
    open: boolean;
    existingPatch: TrackedExternalPatchDto | null;
  }>({ open: false, existingPatch: null });

  const loadExternalPatches = useCallback(async () => {
    setExternalLoading(true);
    try {
      const res = await api.listExternalPatches();
      setExternalPatches(res.tracked ?? []);
      setEligibleExternalMods(res.eligible_mods ?? []);
      setExternalStoreError(res.store_error ?? null);
      setExternalLoadError(null);
    } catch (err) {
      setExternalStoreError(null);
      setExternalLoadError(
        err instanceof ApiError ? err.detail : "Failed to load tracked external mods.",
      );
    } finally {
      setExternalLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadExternalPatches();
  }, [loadExternalPatches]);
  const [customTier, setCustomTier] = useState<"object" | "file">("object");
  const [customCategory, setCustomCategory] = useState("common/buildings");
  const [customKey, setCustomKey] = useState("");
  const [customRule, setCustomRule] = useState("");
  const [customTargetFilename, setCustomTargetFilename] = useState("");
  const [customContent, setCustomContent] = useState("");

  // Git History state
  const [historyScope, setHistoryScope] = useState<"selected" | "all">("selected");
  const [commits, setCommits] = useState<PatchCommitDto[]>([]);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [selectedSha, setSelectedSha] = useState<string | null>(null);
  const [commitDiff, setCommitDiff] = useState<string>("");
  const [loadingDiff, setLoadingDiff] = useState(false);
  const historyReqIdRef = useRef(0);

  const blockedApply = paradoxStatus?.blocked_apply ?? false;

  const hasUnsavedWork =
    editorDirty ||
    (showAddEntryForm &&
      Boolean(
        customKey.trim() ||
          customContent.trim() ||
          customTargetFilename.trim() ||
          customRule ||
          customCategory.trim() !== "common/buildings",
      )) ||
    (showNewPatchForm &&
      Boolean(newPatchName.trim() || newPatchSlug.trim() || newPatchDesc.trim()));

  useLeavePrompt(hasUnsavedWork);

  const onDirtyChangeRef = useRef(onDirtyChange);
  onDirtyChangeRef.current = onDirtyChange;

  useEffect(() => {
    onDirtyChangeRef.current?.(hasUnsavedWork);
  }, [hasUnsavedWork]);

  useEffect(() => {
    return () => {
      onDirtyChangeRef.current?.(false);
    };
  }, []);

  const pinnedOrderRef = useRef<PinnedOrderState | null>(null);

  const { groupedPatches, orderedPatches } = useMemo(() => {
    if (patches.length === 0) {
      pinnedOrderRef.current = null;
      return {
        groupedPatches: [] as Array<{
          key: PatchGroupKey;
          label: string;
          items: PatchSummary[];
        }>,
        orderedPatches: [] as PatchSummary[],
      };
    }

    const prev = pinnedOrderRef.current;
    let entries: Map<string, { group: PatchGroupKey; rank: number }>;

    if (prev === null || prev.playsetSlug !== activePlaysetSlug) {
      entries = new Map();
      const buckets = new Map<PatchGroupKey, PatchSummary[]>();
      for (const p of patches) {
        const g = classifyPatchGroup(p, enabledModIds);
        const list = buckets.get(g);
        if (list) list.push(p);
        else buckets.set(g, [p]);
      }
      for (const { key } of PATCH_GROUP_ORDER) {
        const list = buckets.get(key);
        if (!list) continue;
        list.sort(comparePatchesByName);
        list.forEach((p, idx) => {
          entries.set(p.slug, { group: key, rank: idx });
        });
      }
      pinnedOrderRef.current = { playsetSlug: activePlaysetSlug, entries };
    } else {
      entries = new Map();
      const newcomersByGroup = new Map<PatchGroupKey, PatchSummary[]>();
      const minRankByGroup = new Map<PatchGroupKey, number>();

      for (const p of patches) {
        const existing = prev.entries.get(p.slug);
        if (existing) {
          entries.set(p.slug, existing);
          const currentMin = minRankByGroup.get(existing.group);
          if (currentMin === undefined || existing.rank < currentMin) {
            minRankByGroup.set(existing.group, existing.rank);
          }
        } else {
          const g = classifyPatchGroup(p, enabledModIds);
          const list = newcomersByGroup.get(g);
          if (list) list.push(p);
          else newcomersByGroup.set(g, [p]);
        }
      }

      for (const [group, newcomers] of newcomersByGroup) {
        newcomers.sort(comparePatchesByName);
        const minRank = minRankByGroup.get(group) ?? 0;
        const startRank = minRank - newcomers.length;
        newcomers.forEach((p, idx) => {
          entries.set(p.slug, { group, rank: startRank + idx });
        });
      }

      pinnedOrderRef.current = { playsetSlug: activePlaysetSlug, entries };
    }

    const groupedBuckets = new Map<PatchGroupKey, PatchSummary[]>();
    for (const p of patches) {
      const pin = entries.get(p.slug)!;
      const list = groupedBuckets.get(pin.group);
      if (list) list.push(p);
      else groupedBuckets.set(pin.group, [p]);
    }

    const grouped: Array<{
      key: PatchGroupKey;
      label: string;
      items: PatchSummary[];
    }> = [];
    const ordered: PatchSummary[] = [];

    for (const { key, label } of PATCH_GROUP_ORDER) {
      const items = groupedBuckets.get(key);
      if (!items || items.length === 0) continue;
      items.sort((a, b) => entries.get(a.slug)!.rank - entries.get(b.slug)!.rank);
      grouped.push({ key, label, items });
      ordered.push(...items);
    }

    return { groupedPatches: grouped, orderedPatches: ordered };
  }, [patches, enabledModIds, activePlaysetSlug]);

  // Auto-select first patch in the grouped/sorted list when patches load
  useEffect(() => {
    if (orderedPatches.length === 0) {
      setSelectedSlug(null);
      setPatchDetail(null);
      return;
    }
    if (!selectedSlug || !orderedPatches.some((p) => p.slug === selectedSlug)) {
      setSelectedSlug(orderedPatches[0].slug);
    }
  }, [orderedPatches, selectedSlug]);

  const loadPatchDetail = useCallback(
    async (slug: string) => {
      const reqId = ++detailReqIdRef.current;
      setLoadingDetail(true);
      try {
        const detail = await api.getPatch(slug);
        if (reqId !== detailReqIdRef.current) return;
        setPatchDetail(detail);
        setSelectedEntryId((prev) =>
          detail.entries.some((e) => e.entry_id === prev)
            ? prev
            : (detail.entries[0]?.entry_id ?? null),
        );
      } catch (err) {
        if (reqId !== detailReqIdRef.current) return;
        onToast("err", err instanceof ApiError ? err.detail : "Failed to load patch details.");
        setPatchDetail(null);
      } finally {
        if (reqId === detailReqIdRef.current) {
          setLoadingDetail(false);
        }
      }
    },
    [onToast],
  );

  useEffect(() => {
    if (selectedSlug) {
      void loadPatchDetail(selectedSlug);
    }
  }, [selectedSlug, patches, loadPatchDetail]);

  const selectedEntry: PatchEntryDto | null = useMemo(() => {
    if (!patchDetail || !selectedEntryId) return null;
    return patchDetail.entries.find((e) => e.entry_id === selectedEntryId) ?? null;
  }, [patchDetail, selectedEntryId]);

  const { untrackedCount, newInPatchCount } = useMemo(() => {
    if (!patchDetail) return { untrackedCount: 0, newInPatchCount: 0 };
    let untracked = 0;
    let newInPatch = 0;
    for (const e of patchDetail.entries) {
      if (e.source_pin_origin === "new_in_patch") {
        newInPatch += 1;
      } else if (!e.source_registry_id || !e.source_hash) {
        untracked += 1;
      }
    }
    return { untrackedCount: untracked, newInPatchCount: newInPatch };
  }, [patchDetail]);

  const handleUntrackExternal = async (patch: TrackedExternalPatchDto) => {
    setBusyAction(`ext-del:${patch.track_id}`);
    try {
      await api.deleteExternalPatch(patch.track_id);
      onToast("ok", `Stopped tracking "${patch.name}".`);
      await loadExternalPatches();
      await onRefresh();
    } catch (err) {
      onToast("err", err instanceof ApiError ? err.detail : "Failed to untrack external mod.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleRepinExternalEntry = async (
    trackId: string,
    entryId: string,
    sourceRegistryId: string,
  ) => {
    setBusyAction(`ext-repin:${trackId}:${entryId}`);
    try {
      await api.pinExternalPatch(trackId, {
        entries: [{ entry_id: entryId, source_registry_id: sourceRegistryId }],
      });
      onToast("ok", "Re-pinned upstream baseline to current files.");
      await loadExternalPatches();
      await onRefresh();
    } catch (err) {
      onToast("err", err instanceof ApiError ? err.detail : "Failed to re-pin entry.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleResetExternalStore = async () => {
    if (
      !window.confirm(
        "Reset tracked_patches.json? The unreadable file will be quarantined and all tracked external mods will be untracked.",
      )
    ) {
      return;
    }
    setBusyAction("ext-reset");
    try {
      await api.resetExternalPatches();
      onToast("ok", "Reset tracked_patches.json.");
    } catch (err) {
      onToast(
        "err",
        err instanceof ApiError ? err.detail : "Failed to reset tracked_patches.json.",
      );
    } finally {
      setBusyAction(null);
      await loadExternalPatches();
      await onRefresh();
    }
  };

  useEffect(() => {
    if (!selectedEntry) {
      loadedEntryKeyRef.current = null;
      setEditorContent("");
      setEditorTargetFilename("");
      setEditorDirty(false);
      return;
    }
    const entryKey = `${selectedEntry.entry_id}:${selectedEntry.updated_at}`;
    const sameEntryId = loadedEntryKeyRef.current?.startsWith(`${selectedEntry.entry_id}:`) ?? false;
    if (sameEntryId && editorDirty) {
      return;
    }
    if (loadedEntryKeyRef.current === entryKey) {
      return;
    }
    loadedEntryKeyRef.current = entryKey;
    setEditorContent(selectedEntry.content);
    setEditorTargetFilename(selectedEntry.target_filename);
    setEditorDirty(false);
  }, [selectedEntry, editorDirty]);

  /** Ask before an action would throw away unsaved edits in the entry editor. */
  const confirmDiscardEdits = () =>
    !editorDirty || window.confirm("You have unsaved changes to this entry. Discard them?");

  const selectPatch = (slug: string) => {
    if (slug === selectedSlug || !confirmDiscardEdits()) return;
    setSelectedSlug(slug);
  };

  const selectEntry = (entryId: string) => {
    if (entryId === selectedEntryId || !confirmDiscardEdits()) return;
    setSelectedEntryId(entryId);
  };

  const loadHistory = useCallback(async () => {
    const reqId = ++historyReqIdRef.current;
    setLoadingHistory(true);
    try {
      const slugFilter = historyScope === "selected" && selectedSlug ? selectedSlug : undefined;
      const res = await api.getPatchesHistory({ slug: slugFilter, limit: 100 });
      if (reqId !== historyReqIdRef.current) return;
      setCommits(res.commits);
      if (res.commits.length === 0) {
        setSelectedSha(null);
        setCommitDiff("");
      } else {
        setSelectedSha((prev) =>
          res.commits.some((c) => c.sha === prev) ? prev : res.commits[0].sha,
        );
      }
    } catch (err) {
      if (reqId !== historyReqIdRef.current) return;
      onToast("err", err instanceof ApiError ? err.detail : "Failed to load Git history.");
      setCommits([]);
    } finally {
      if (reqId === historyReqIdRef.current) {
        setLoadingHistory(false);
      }
    }
  }, [historyScope, selectedSlug, onToast]);

  useEffect(() => {
    if (subTab === "history") {
      void loadHistory();
    }
  }, [subTab, loadHistory]);

  useEffect(() => {
    if (subTab !== "history" || !selectedSha) {
      setCommitDiff("");
      return;
    }
    let cancelled = false;
    setLoadingDiff(true);
    api
      .getPatchCommitDiff(selectedSha)
      .then((res) => {
        if (!cancelled) setCommitDiff(res.diff);
      })
      .catch((err) => {
        if (!cancelled) {
          setCommitDiff("");
          onToast("err", err instanceof ApiError ? err.detail : "Failed to load commit diff.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingDiff(false);
      });
    return () => {
      cancelled = true;
    };
  }, [subTab, selectedSha, onToast]);

  const filteredEntries = useMemo(() => {
    if (!patchDetail) return [];
    const q = entrySearch.trim().toLowerCase();
    if (!q) return patchDetail.entries;
    return patchDetail.entries.filter(
      (e) =>
        e.key.toLowerCase().includes(q) ||
        e.category.toLowerCase().includes(q) ||
        e.source_mod.toLowerCase().includes(q) ||
        e.target_filename.toLowerCase().includes(q) ||
        e.rule.toLowerCase().includes(q),
    );
  }, [patchDetail, entrySearch]);

  const handleCreatePatch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newPatchName.trim() || !confirmDiscardEdits()) return;
    setBusyAction("create-patch");
    try {
      const created = await api.createPatch({
        name: newPatchName.trim(),
        slug: newPatchSlug.trim() || undefined,
        description: newPatchDesc.trim(),
      });
      setNewPatchName("");
      setNewPatchSlug("");
      setNewPatchDesc("");
      setShowNewPatchForm(false);
      await onRefresh();
      setSelectedSlug(created.meta.slug);
      onToast("ok", `Created patch "${created.meta.name}".`);
    } catch (err) {
      onToast("err", err instanceof ApiError ? err.detail : "Failed to create patch.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleDeploy = async (slug: string) => {
    setBusyAction(`deploy:${slug}`);
    try {
      const res = await api.deployPatch(slug);
      const refreshRes = await onRefresh();
      await loadPatchDetail(slug);
      const keeping = res.finalized_playsets_keeping_frozen ?? [];
      const keepingNote =
        keeping.length > 0
          ? ` Finalized playset${keeping.length === 1 ? "" : "s"} keeping frozen version: ${keeping.map(formatPlaysetSlug).join(", ")}.`
          : "";
      const baseMsg = `${appendLinkMovesSummary(
        `Deployed "${slug}" (${res.registry_id}). Remember to Apply to Paradox.`,
        res.link_moves,
      )}${keepingNote}`;
      const autoDisabled = refreshRes?.autoDisabledPatches ?? [];
      if (autoDisabled.length > 0) {
        onToast("warn", `${baseMsg} ${formatAutoDisabledPatchesWarning(autoDisabled)}`);
      } else if (keeping.length > 0) {
        onToast("warn", baseMsg);
      } else {
        onToast("ok", baseMsg);
      }
    } catch (err) {
      onToast("err", err instanceof ApiError ? err.detail : "Failed to deploy patch.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleUndeploy = async (slug: string) => {
    setBusyAction(`undeploy:${slug}`);
    try {
      const res = await api.undeployPatch(slug);
      const refreshRes = await onRefresh();
      await loadPatchDetail(slug);
      const extra =
        res.other_playsets_referencing && res.other_playsets_referencing.length > 0
          ? ` Still referenced in playsets: ${res.other_playsets_referencing.join(", ")}.`
          : "";
      const keeping = res.finalized_playsets_keeping_frozen ?? [];
      const keepingNote =
        keeping.length > 0
          ? ` Finalized playset${keeping.length === 1 ? "" : "s"} keeping frozen version: ${keeping.map(formatPlaysetSlug).join(", ")}.`
          : "";
      const baseMsg = `Undeployed "${slug}".${extra}${keepingNote}`;
      const autoDisabled = refreshRes?.autoDisabledPatches ?? [];
      if (autoDisabled.length > 0) {
        onToast("warn", `${baseMsg} ${formatAutoDisabledPatchesWarning(autoDisabled)}`);
      } else if (keeping.length > 0) {
        onToast("warn", baseMsg);
      } else {
        onToast("ok", baseMsg);
      }
    } catch (err) {
      onToast("err", err instanceof ApiError ? err.detail : "Failed to undeploy patch.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleDeletePatch = async (patch: PatchSummary) => {
    const msg = patch.deployed
      ? `Delete patch "${patch.name}" and undeploy it from Paradox mod folder?`
      : `Delete patch "${patch.name}" from codex_patches/?`;
    if (!window.confirm(msg)) return;
    setBusyAction(`delete:${patch.slug}`);
    try {
      await api.deletePatch(patch.slug, patch.deployed);
      const refreshRes = await onRefresh();
      const baseMsg = `Deleted patch "${patch.name}".`;
      const autoDisabled = refreshRes?.autoDisabledPatches ?? [];
      if (autoDisabled.length > 0) {
        onToast("warn", `${baseMsg} ${formatAutoDisabledPatchesWarning(autoDisabled)}`);
      } else {
        onToast("ok", baseMsg);
      }
    } catch (err) {
      onToast("err", err instanceof ApiError ? err.detail : "Failed to delete patch.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleSaveEntry = async () => {
    if (!selectedSlug || !selectedEntry) return;
    setBusyAction("save-entry");
    try {
      await api.updatePatchEntry(selectedSlug, selectedEntry.entry_id, {
        content: selectedEntry.content_kind === "binary" ? undefined : editorContent,
        target_filename: editorTargetFilename.trim() || undefined,
      });
      // Keep loadedEntryKeyRef as it is: clearing it would make the editor effect reload the
      // pre-save text until the refreshed detail arrives. The new updated_at loads the saved copy.
      setEditorDirty(false);
      await onRefresh();
      await loadPatchDetail(selectedSlug);
      onToast("ok", `Saved & committed "${selectedEntry.key}".`);
    } catch (err) {
      onToast("err", err instanceof ApiError ? err.detail : "Failed to save entry.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleResaveWithCurrentRule = async (entry: PatchEntryDto, liveRule: string) => {
    if (!selectedSlug) return;
    setBusyAction("resave-rule");
    try {
      const trimmed = editorTargetFilename.trim();
      const targetFilename =
        trimmed !== "" && trimmed !== (entry.target_filename ?? "").trim()
          ? trimmed
          : undefined;
      await api.updatePatchEntry(selectedSlug, entry.entry_id, {
        rule: liveRule,
        content: entry.content_kind === "binary" ? undefined : editorContent,
        ...(targetFilename !== undefined ? { target_filename: targetFilename } : {}),
      });
      setEditorDirty(false);
      await onRefresh();
      await loadPatchDetail(selectedSlug);
      onToast("ok", `Re-saved "${entry.key}" with rule ${liveRule}.`);
    } catch (err) {
      onToast(
        "err",
        err instanceof ApiError ? err.detail : "Failed to re-save entry with current rule.",
      );
    } finally {
      setBusyAction(null);
    }
  };

  const handleDeleteCorruptEntry = async (fileName: string) => {
    if (!selectedSlug) return;
    if (!window.confirm(`Delete the unreadable entry file "${fileName}" from "${selectedSlug}"?`)) return;
    const stem = fileName.replace(/\.json$/i, "");
    setBusyAction(`delete-corrupt:${fileName}`);
    try {
      await api.deletePatchEntry(selectedSlug, stem);
      await onRefresh();
      await loadPatchDetail(selectedSlug);
      onToast("ok", `Deleted unreadable entry "${fileName}".`);
    } catch (err) {
      onToast("err", err instanceof ApiError ? err.detail : "Failed to delete entry file.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleDeleteEntry = async () => {
    if (!selectedSlug || !selectedEntry) return;
    if (!window.confirm(`Delete entry "${selectedEntry.key}" from "${selectedSlug}"?`)) return;
    setBusyAction("delete-entry");
    try {
      await api.deletePatchEntry(selectedSlug, selectedEntry.entry_id);
      await onRefresh();
      await loadPatchDetail(selectedSlug);
      onToast("ok", `Deleted entry "${selectedEntry.key}".`);
    } catch (err) {
      onToast("err", err instanceof ApiError ? err.detail : "Failed to delete entry.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleAddCustomEntry = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedSlug || !customCategory.trim() || !customKey.trim()) return;
    if (!confirmDiscardEdits()) return;
    setBusyAction("add-entry");
    try {
      const res = await api.createPatchEntry(selectedSlug, {
        tier: customTier,
        category: customCategory.trim(),
        key: customKey.trim(),
        ...(customTier === "file" ? { rule: "LOAD_ORDER" } : customRule ? { rule: customRule } : {}),
        target_filename: customTargetFilename.trim() || null,
        content: customContent,
      });
      setCustomKey("");
      setCustomTargetFilename("");
      setCustomContent("");
      setShowAddEntryForm(false);
      await onRefresh();
      await loadPatchDetail(selectedSlug);
      setSelectedEntryId(res.entry.entry_id);
      onToast("ok", `Added custom entry "${res.entry.key}".`);
    } catch (err) {
      onToast("err", err instanceof ApiError ? err.detail : "Failed to add custom entry.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleRevertOrRestore = async (sha: string, mode: "revert" | "restore") => {
    const scopeSlug = historyScope === "selected" ? selectedSlug : null;
    if (mode === "restore" && !scopeSlug) {
      const confirmed = window.confirm(
        `Restore ENTIRE codex_patches/ tree to commit ${sha.slice(0, 7)}?\n\nThis will revert all patches in the workspace to their state at that commit (creating a new restore commit).`,
      );
      if (!confirmed) return;
    } else if (mode === "restore" && scopeSlug) {
      const confirmed = window.confirm(
        `Restore patch "${scopeSlug}" to commit ${sha.slice(0, 7)}?`,
      );
      if (!confirmed) return;
    } else if (
      !window.confirm(
        `Revert commit ${sha.slice(0, 7)}?\n\nThis will undo that commit's changes${scopeSlug ? ` to "${scopeSlug}"` : " in every patch it touched"} (creating a new revert commit).`,
      )
    ) {
      return;
    }

    setBusyAction(`${mode}:${sha}`);
    try {
      await api.revertPatchCommit(sha, { mode, slug: scopeSlug });
      await onRefresh();
      if (selectedSlug) {
        await loadPatchDetail(selectedSlug);
      }
      await loadHistory();
      onToast(
        "ok",
        mode === "revert"
          ? `Reverted commit ${sha.slice(0, 7)}.`
          : scopeSlug
            ? `Restored "${scopeSlug}" to ${sha.slice(0, 7)}.`
            : `Restored workspace tree to ${sha.slice(0, 7)}.`,
      );
    } catch (err) {
      onToast("err", err instanceof ApiError ? err.detail : `Git ${mode} failed.`);
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
      {/* Left Sidebar: Patch Mods */}
      <aside className="space-y-3 lg:col-span-4 xl:col-span-3">
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
          <div className="mb-3 flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Package className="h-4 w-4 text-cyan-400" />
              <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
                Patch Mods ({patches.length})
              </h2>
            </div>
            <button
              type="button"
              onClick={() => setShowNewPatchForm((v) => !v)}
              className="inline-flex items-center gap-1 rounded-md border border-cyan-500/40 bg-cyan-500/15 px-2 py-1 text-[11px] font-medium text-cyan-200 hover:bg-cyan-500/25"
            >
              <Plus className="h-3 w-3" />
              New Patch
            </button>
          </div>

          {blockedApply && (
            <div className="mb-3 flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-950/30 p-2.5 text-[11px] text-amber-200">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
              <span>
                Stellaris or Paradox Launcher is running. Deploy &amp; Undeploy are disabled until closed.
              </span>
            </div>
          )}

          {showNewPatchForm && (
            <form
              onSubmit={(e) => void handleCreatePatch(e)}
              className="mb-3 space-y-2 rounded-lg border border-slate-700 bg-slate-950/80 p-3 text-xs"
            >
              <input
                aria-label="Patch name"
                type="text"
                required
                value={newPatchName}
                onChange={(e) => setNewPatchName(e.target.value)}
                placeholder="Patch Name (e.g. Balance Fixes)"
                className="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
              />
              <input
                aria-label="Patch slug"
                type="text"
                value={newPatchSlug}
                onChange={(e) => setNewPatchSlug(e.target.value)}
                placeholder="Slug (optional, e.g. balance-fixes)"
                className="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 font-mono text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
              />
              <input
                aria-label="Patch description"
                type="text"
                value={newPatchDesc}
                onChange={(e) => setNewPatchDesc(e.target.value)}
                placeholder="Description (optional)"
                className="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
              />
              <div className="flex justify-end gap-1.5 pt-1">
                <button
                  type="button"
                  onClick={() => setShowNewPatchForm(false)}
                  className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-[11px] text-slate-300 hover:bg-slate-700"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busyAction === "create-patch"}
                  className="inline-flex items-center gap-1 rounded bg-cyan-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
                >
                  {busyAction === "create-patch" ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <Check className="h-3 w-3" />
                  )}
                  Create
                </button>
              </div>
            </form>
          )}

          {patches.length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-800 py-8 text-center text-xs text-slate-500">
              No patch mods yet. Click <strong>+ New Patch</strong> or resolve a conflict from{" "}
              <strong>Conflicts &amp; Overrides</strong>.
            </div>
          ) : (
            <div className="space-y-4">
              {groupedPatches.map((group) => (
                <div key={group.key} className="space-y-2">
                  <h3 className="px-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    {group.label} ({group.items.length})
                  </h3>
                  {group.items.map((p) => {
                    const isSelected = p.slug === selectedSlug;
                    return (
                      <div
                        key={p.slug}
                        onClick={() => selectPatch(p.slug)}
                        className={`cursor-pointer rounded-lg border p-3 transition ${
                          isSelected
                            ? "border-cyan-500/60 bg-cyan-950/20"
                            : "border-slate-800 bg-slate-950/60 hover:border-slate-700"
                        }`}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            {/* The click bubbles to the card. */}
                            <button
                              type="button"
                              aria-current={isSelected}
                              className="block w-full truncate text-left text-xs font-semibold text-slate-100"
                            >
                              {p.name}
                            </button>
                            <div className="mt-0.5 truncate font-mono text-[10px] text-slate-400">
                              {p.slug} • {p.entry_count} entr{p.entry_count === 1 ? "y" : "ies"}
                            </div>
                          </div>
                        </div>

                        <div className="mt-2 flex flex-wrap items-center gap-1.5">
                          {p.deployed ? (
                            <span className="rounded border border-emerald-500/40 bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300">
                              Deployed
                            </span>
                          ) : (
                            <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
                              Not Deployed
                            </span>
                          )}
                          {p.needs_deploy && (
                            <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
                              Unpublished Changes
                            </span>
                          )}
                        </div>

                        <div
                          className="mt-2.5 flex flex-wrap items-center gap-1.5 border-t border-slate-800/80 pt-2"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <button
                            type="button"
                            disabled={blockedApply || busyAction !== null}
                            onClick={() => void handleDeploy(p.slug)}
                            title={
                              blockedApply
                                ? "Close Stellaris and Paradox Launcher before deploying"
                                : "Deploy to user_dir/mod/ and add to active playset"
                            }
                            className="inline-flex items-center gap-1 rounded border border-emerald-500/40 bg-emerald-500/15 px-2 py-1 text-[10px] font-medium text-emerald-200 hover:bg-emerald-500/25 disabled:cursor-not-allowed disabled:opacity-40"
                          >
                            {busyAction === `deploy:${p.slug}` ? (
                              <Loader2 className="h-3 w-3 animate-spin" />
                            ) : (
                              <Rocket className="h-3 w-3" />
                            )}
                            {p.deployed ? "Redeploy" : "Deploy"}
                          </button>

                          {p.deployed && (
                            <button
                              type="button"
                              disabled={blockedApply || busyAction !== null}
                              onClick={() => void handleUndeploy(p.slug)}
                              title={
                                blockedApply
                                  ? "Close Stellaris and Paradox Launcher before undeploying"
                                  : "Remove Codex-managed mod from user_dir/mod/"
                              }
                              className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[10px] font-medium text-slate-200 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
                            >
                              {busyAction === `undeploy:${p.slug}` ? (
                                <Loader2 className="h-3 w-3 animate-spin" />
                              ) : (
                                <UploadCloud className="h-3 w-3 rotate-180" />
                              )}
                              Undeploy
                            </button>
                          )}

                          <button
                            type="button"
                            disabled={(p.deployed && blockedApply) || busyAction !== null}
                            onClick={() => void handleDeletePatch(p)}
                            title="Delete patch from workspace"
                            className="ml-auto inline-flex items-center gap-1 rounded border border-rose-500/30 bg-rose-500/10 px-2 py-1 text-[10px] font-medium text-rose-300 hover:bg-rose-500/20 disabled:cursor-not-allowed disabled:opacity-40"
                          >
                            <Trash2 className="h-3 w-3" />
                            Delete
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              ))}
            </div>
          )}
        </div>
      </aside>

      {/* Main Pane */}
      <section className="space-y-4 lg:col-span-8 xl:col-span-9">
        <div className="rounded-xl border border-slate-800 bg-slate-900/70">
          {/* Sub-tab header */}
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 px-4 py-2.5">
            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => setSubTab("entries")}
                className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                  subTab === "entries"
                    ? "bg-cyan-500/20 text-cyan-300"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                <Code2 className="h-3.5 w-3.5" />
                Entries &amp; Editor
              </button>
              <button
                type="button"
                onClick={() => setSubTab("history")}
                className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                  subTab === "history"
                    ? "bg-cyan-500/20 text-cyan-300"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                <History className="h-3.5 w-3.5" />
                Git History
              </button>
            </div>

            {patchDetail && (
              <div className="flex items-center gap-2 font-mono text-[11px] text-slate-400">
                <span>{patchDetail.registry_id}</span>
                {patchDetail.latest_sha && (
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">
                    {patchDetail.latest_sha.slice(0, 7)}
                  </span>
                )}
              </div>
            )}
          </div>

          {subTab === "entries" ? (
            !selectedSlug ? (
              <div className="py-16 text-center text-xs text-slate-500">
                Select or create a patch mod on the left to inspect and edit its entries.
              </div>
            ) : loadingDetail && !patchDetail ? (
              <div className="flex items-center justify-center gap-2 py-16 text-xs text-slate-400">
                <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
                Loading patch entries...
              </div>
            ) : patchDetail ? (
              <div className="space-y-4 p-4">
                {/* Toolbar */}
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="relative w-full sm:w-80">
                    <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
                    <input
                      aria-label="Search entries"
                      type="text"
                      value={entrySearch}
                      onChange={(e) => setEntrySearch(e.target.value)}
                      placeholder="Search entries by key, category, mod, or file..."
                      className="w-full rounded-md border border-slate-700 bg-slate-950 py-1.5 pr-7 pl-8 text-xs text-slate-100 placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
                    />
                    {entrySearch && (
                      <button
                        aria-label="Clear search"
                        type="button"
                        onClick={() => setEntrySearch("")}
                        className="absolute top-1/2 right-2 -translate-y-1/2 text-slate-500 hover:text-slate-300"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    {(untrackedCount > 0 || newInPatchCount > 0) && (
                      <button
                        type="button"
                        onClick={() => setPinSourcesOpen(true)}
                        className="inline-flex items-center gap-1.5 rounded-md border border-amber-500/40 bg-amber-500/15 px-3 py-1.5 text-xs font-medium text-amber-200 hover:bg-amber-500/25"
                      >
                        <Pin className="h-3.5 w-3.5" />
                        {untrackedCount > 0
                          ? `Pin Sources (${untrackedCount} untracked)`
                          : `Pin Sources (${newInPatchCount} new)`}
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => {
                        if (!confirmDiscardEdits()) return;
                        if (selectedEntry) {
                          setEditorContent(selectedEntry.content);
                          setEditorTargetFilename(selectedEntry.target_filename);
                        }
                        setEditorDirty(false);
                        setWholeFileModalOpen(true);
                      }}
                      className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
                    >
                      <FilePlus2 className="h-3.5 w-3.5" />
                      Add Whole File from Mod…
                    </button>
                    <button
                      type="button"
                      onClick={() => setShowAddEntryForm((v) => !v)}
                      className="inline-flex items-center gap-1.5 rounded-md border border-cyan-500/40 bg-cyan-500/15 px-3 py-1.5 text-xs font-medium text-cyan-200 hover:bg-cyan-500/25"
                    >
                      <FilePlus2 className="h-3.5 w-3.5" />
                      Add Custom Entry
                    </button>
                  </div>
                </div>

                {/* Add Custom Entry Form */}
                {showAddEntryForm && (
                  <form
                    onSubmit={(e) => void handleAddCustomEntry(e)}
                    className="space-y-3 rounded-lg border border-slate-700 bg-slate-950/80 p-4 text-xs"
                  >
                    <div className="flex items-center justify-between">
                      <h3 className="font-semibold text-slate-200">New Custom Patch Entry</h3>
                      <button
                        aria-label="Close form"
                        type="button"
                        onClick={() => setShowAddEntryForm(false)}
                        className="text-slate-400 hover:text-slate-200"
                      >
                        <X className="h-4 w-4" />
                      </button>
                    </div>
                    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                      <select
                        aria-label="Entry type"
                        value={customTier}
                        onChange={(e) => setCustomTier(e.target.value as "object" | "file")}
                        className="rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-100"
                      >
                        <option value="object">Object (Tier 2)</option>
                        <option value="file">File (Tier 1)</option>
                      </select>
                      <input
                        aria-label="Category"
                        type="text"
                        required
                        value={customCategory}
                        onChange={(e) => setCustomCategory(e.target.value)}
                        placeholder="Category (e.g. common/buildings)"
                        className="rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 font-mono text-xs text-slate-100"
                      />
                      <input
                        aria-label="Object key or relpath"
                        type="text"
                        required
                        value={customKey}
                        onChange={(e) => setCustomKey(e.target.value)}
                        placeholder="Object key or relpath"
                        className="rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 font-mono text-xs text-slate-100"
                      />
                      {customTier === "object" ? (
                        <select
                          aria-label="Load rule"
                          value={customRule}
                          onChange={(e) => setCustomRule(e.target.value)}
                          className="rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 font-mono text-xs text-slate-100"
                        >
                          <option value="">Auto (folder rule)</option>
                          <option value="LIOS">LIOS</option>
                          <option value="FIOS">FIOS</option>
                          <option value="LOCA_REPLACE">LOCA_REPLACE</option>
                          <option value="UNKNOWN_DEFAULT">UNKNOWN_DEFAULT</option>
                        </select>
                      ) : (
                        <input
                          aria-label="Target relpath"
                          type="text"
                          value={customTargetFilename}
                          onChange={(e) => setCustomTargetFilename(e.target.value)}
                          placeholder="Target relpath (optional)"
                          className="rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 font-mono text-xs text-slate-100"
                        />
                      )}
                    </div>
                    {customTier === "object" && (
                      <input
                        aria-label="Target filename"
                        type="text"
                        value={customTargetFilename}
                        onChange={(e) => setCustomTargetFilename(e.target.value)}
                        placeholder="Target filename override (optional, e.g. ~zz_codex_custom.txt)"
                        className="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 font-mono text-xs text-slate-100"
                      />
                    )}
                    {(() => {
                      const cat = customCategory.trim().replace(/\\/g, "/").replace(/^\/+|\/+$/g, "");
                      const tgt = customTargetFilename.trim().replace(/\\/g, "/").replace(/^\/+/, "");
                      const joinedPath = tgt
                        ? cat && !tgt.toLowerCase().startsWith(`${cat.toLowerCase()}/`)
                          ? `${cat}/${tgt}`
                          : tgt
                        : cat;
                      if (
                        customTier === "object" &&
                        (isTruncationFolder(customCategory) || isTruncationFolder(joinedPath))
                      ) {
                        return (
                          <div className="flex items-start gap-2 rounded border border-rose-500/35 bg-rose-950/30 px-3 py-2 text-[11px] text-rose-200">
                            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-400" />
                            <span>{TRUNCATION_BLOCK_REASON}</span>
                          </div>
                        );
                      }
                      if (customTier === "file" && isTruncationFolder(customCategory)) {
                        return (
                          <div className="flex items-start gap-2 rounded border border-amber-500/30 bg-amber-950/30 px-3 py-2 text-[11px] text-amber-200">
                            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
                            <span>
                              Use a full relative path in{" "}
                              <span className="font-mono font-semibold">target_filename</span> (for
                              example{" "}
                              <span className="font-mono">
                                common/solar_system_initializers/~zz_restore.txt
                              </span>
                              ).
                            </span>
                          </div>
                        );
                      }
                      return null;
                    })()}
                    <textarea
                      aria-label="Entry content"
                      rows={6}
                      value={customContent}
                      onChange={(e) => setCustomContent(e.target.value)}
                      placeholder="Clausewitz script or file content..."
                      spellCheck={false}
                      className="w-full rounded border border-slate-700 bg-slate-900 p-2.5 font-mono text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                    />
                    <div className="flex justify-end gap-2">
                      <button
                        type="button"
                        onClick={() => setShowAddEntryForm(false)}
                        className="rounded border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-700"
                      >
                        Cancel
                      </button>
                      <button
                        type="submit"
                        disabled={busyAction === "add-entry"}
                        className="inline-flex items-center gap-1.5 rounded bg-cyan-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
                      >
                        {busyAction === "add-entry" ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Plus className="h-3.5 w-3.5" />
                        )}
                        Add &amp; Commit
                      </button>
                    </div>
                  </form>
                )}

                {(patchDetail.corrupt_entries?.length ?? 0) > 0 && (
                  <div
                    role="alert"
                    className="rounded-lg border border-amber-500/40 bg-amber-950/20 p-3 text-xs text-amber-200"
                  >
                    <div className="mb-2 flex items-start gap-2">
                      <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
                      <span>
                        Some entry files in this patch could not be read. Deploying and rebuilding
                        are blocked until each one is fixed by hand or deleted.
                      </span>
                    </div>
                    <ul className="space-y-1">
                      {patchDetail.corrupt_entries?.map((name) => (
                        <li key={name} className="flex items-center justify-between gap-2">
                          <span className="truncate font-mono">entries/{name}</span>
                          <button
                            type="button"
                            disabled={busyAction !== null}
                            aria-label={`Delete entries/${name}`}
                            onClick={() => void handleDeleteCorruptEntry(name)}
                            className="inline-flex items-center gap-1 rounded border border-red-500/40 px-2 py-0.5 text-red-300 hover:bg-red-500/10 disabled:opacity-50"
                          >
                            <Trash2 className="h-3 w-3" />
                            Delete
                          </button>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* Entry List + Editor Split */}
                <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
                  {/* Entries List */}
                  <div className="max-h-[58vh] space-y-1.5 overflow-y-auto rounded-lg border border-slate-800 bg-slate-950/60 p-2 xl:col-span-5">
                    {filteredEntries.length === 0 ? (
                      <div className="py-10 text-center text-xs text-slate-500">
                        {patchDetail.entries.length === 0
                          ? "No entries in this patch yet."
                          : "No entries match your search."}
                      </div>
                    ) : (
                      filteredEntries.map((entry) => {
                        const active = entry.entry_id === selectedEntryId;
                        return (
                          <button
                            key={entry.entry_id}
                            type="button"
                            onClick={() => selectEntry(entry.entry_id)}
                            className={`w-full rounded-md border p-2.5 text-left transition ${
                              active
                                ? "border-cyan-500/60 bg-cyan-950/25"
                                : "border-slate-800/80 bg-slate-900/60 hover:border-slate-700"
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="truncate font-mono text-xs font-semibold text-slate-100">
                                {entry.key}
                              </span>
                              <div className="flex shrink-0 items-center gap-1">
                                {entry.content_kind === "binary" && (
                                  <span className="rounded border border-violet-500/40 bg-violet-500/15 px-1.5 py-0.5 font-mono text-[10px] text-violet-300">
                                    binary
                                  </span>
                                )}
                                <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                                  {entry.rule}
                                </span>
                              </div>
                            </div>
                            <div className="mt-1 flex flex-wrap items-center gap-1.5 font-mono text-[10px] text-slate-400">
                              <span>{entry.tier}</span>
                              <span>•</span>
                              <span className="truncate">{entry.category}</span>
                            </div>
                            {entry.staleness && (() => {
                              const meta = stalenessBadgeMeta(entry.staleness);
                              return (
                                <div className="mt-1.5">
                                  <span
                                    className={`inline-block rounded border px-1.5 py-0.5 text-[10px] font-medium ${meta.className}`}
                                  >
                                    {meta.label}
                                  </span>
                                </div>
                              );
                            })()}
                            <div className="mt-1 truncate text-[10px] text-slate-500">
                              From: <span className="text-slate-300">{entry.source_mod}</span> →{" "}
                              <span className="font-mono text-cyan-300/90">
                                {entry.target_filename}
                              </span>
                            </div>
                          </button>
                        );
                      })
                    )}
                  </div>

                  {/* Entry Editor */}
                  <div className="flex flex-col rounded-lg border border-slate-800 bg-slate-950/60 xl:col-span-7">
                    {!selectedEntry ? (
                      <div className="flex flex-1 items-center justify-center py-16 text-xs text-slate-500">
                        Select an entry to inspect or edit.
                      </div>
                    ) : (
                      <div className="flex h-full flex-col">
                        <div className="space-y-2 border-b border-slate-800 p-3 text-xs">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="font-mono font-semibold text-slate-100">
                              {selectedEntry.key}
                            </span>
                            <div className="flex items-center gap-1.5">
                              <button
                                type="button"
                                disabled={busyAction !== null}
                                onClick={() => void handleSaveEntry()}
                                className="inline-flex items-center gap-1 rounded bg-cyan-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
                              >
                                {busyAction === "save-entry" ? (
                                  <Loader2 className="h-3 w-3 animate-spin" />
                                ) : (
                                  <Save className="h-3 w-3" />
                                )}
                                Save &amp; Commit
                              </button>
                              <button
                                type="button"
                                disabled={busyAction !== null}
                                onClick={() => void handleDeleteEntry()}
                                className="inline-flex items-center gap-1 rounded border border-rose-500/40 bg-rose-500/15 px-2.5 py-1 text-[11px] font-medium text-rose-200 hover:bg-rose-500/25 disabled:opacity-50"
                              >
                                <Trash2 className="h-3 w-3" />
                                Delete Entry
                              </button>
                            </div>
                          </div>

                          <label className="flex items-center gap-2">
                            <span className="shrink-0 text-slate-400">Target filename:</span>
                            <input
                              type="text"
                              value={editorTargetFilename}
                              onChange={(e) => {
                                setEditorTargetFilename(e.target.value);
                                setEditorDirty(true);
                              }}
                              className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                            />
                          </label>

                          {(selectedEntry.source_pin_origin || selectedEntry.source_hash) && (
                            <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-800 bg-slate-900/70 px-2.5 py-1.5 text-[11px] text-slate-300">
                              <div className="flex min-w-0 flex-wrap items-center gap-2">
                                <span className="truncate font-mono text-[10px] text-slate-400">
                                  {selectedEntry.source_registry_id || selectedEntry.source_mod}
                                </span>
                                {selectedEntry.source_pin_origin && (
                                  <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-200">
                                    {formatPinOriginLabel(selectedEntry)}
                                  </span>
                                )}
                              </div>
                              {selectedEntry.source_pin_origin !== "new_in_patch" && (
                                <button
                                  type="button"
                                  onClick={() => {
                                    const slug = patchDetail.meta.slug;
                                    const eid = selectedEntry.entry_id;
                                    const srcId = selectedEntry.source_registry_id;
                                    setUpstreamDiffTarget({
                                      title: selectedEntry.key,
                                      loadDiff: () => api.getNativeUpstreamDiff(slug, eid),
                                      onRepin: srcId
                                        ? async () => {
                                            await api.pinPatchSources(slug, {
                                              pins: [
                                                {
                                                  entry_id: eid,
                                                  source_registry_id: srcId,
                                                  mark_new_in_patch: false,
                                                },
                                              ],
                                            });
                                          }
                                        : undefined,
                                    });
                                  }}
                                  className="inline-flex shrink-0 items-center gap-1 rounded border border-cyan-500/40 bg-cyan-500/15 px-2 py-0.5 text-[10px] font-medium text-cyan-200 hover:bg-cyan-500/25"
                                >
                                  <GitCompare className="h-3 w-3" />
                                  View Upstream Diff
                                </button>
                              )}
                            </div>
                          )}

                          {selectedEntry.staleness && (() => {
                            const staleness = selectedEntry.staleness;
                            const meta = stalenessBadgeMeta(staleness);
                            const canResave =
                              staleness.status === "rule_changed" &&
                              staleness.live_rule != null &&
                              !meta.isBlockedRule;
                            return (
                              <div
                                className={`flex flex-wrap items-start justify-between gap-2 rounded border px-2.5 py-2 text-[11px] ${meta.className}`}
                              >
                                <div className="min-w-0 space-y-0.5">
                                  <div className="font-semibold">{meta.label}</div>
                                  <div className="text-[11px] opacity-90">{staleness.detail}</div>
                                  {staleness.status === "rule_changed" && meta.isBlockedRule && (
                                    <div className="text-[11px] italic opacity-90">
                                      replace this entry with a full-file override
                                    </div>
                                  )}
                                </div>
                                {canResave && staleness.live_rule && (
                                  <button
                                    type="button"
                                    disabled={busyAction !== null}
                                    onClick={() =>
                                      void handleResaveWithCurrentRule(
                                        selectedEntry,
                                        staleness.live_rule!,
                                      )
                                    }
                                    className="inline-flex shrink-0 items-center gap-1 rounded border border-amber-400/50 bg-amber-500/20 px-2 py-1 text-[11px] font-semibold text-amber-100 hover:bg-amber-500/30 disabled:cursor-not-allowed disabled:opacity-50"
                                  >
                                    {busyAction === "resave-rule" ? (
                                      <Loader2 className="h-3 w-3 animate-spin" />
                                    ) : (
                                      <RotateCcw className="h-3 w-3" />
                                    )}
                                    Re-save with current rule
                                  </button>
                                )}
                              </div>
                            );
                          })()}

                          {Object.keys(selectedEntry.local_vars).length > 0 && (
                            <div className="rounded border border-slate-800 bg-slate-900/70 px-2.5 py-1.5 font-mono text-[10px] text-slate-300">
                              <span className="text-slate-400">Preserved @vars: </span>
                              {Object.entries(selectedEntry.local_vars)
                                .map(([k, v]) => `${k} = ${v}`)
                                .join(" • ")}
                            </div>
                          )}
                        </div>

                        {selectedEntry.content_kind === "binary" ? (
                          <div className="flex flex-1 flex-col items-center justify-center gap-2 p-8 text-center">
                            <Binary className="h-8 w-8 text-violet-400" />
                            <p className="text-xs font-semibold text-slate-200">
                              Binary Asset Override (Text Editing Disabled)
                            </p>
                            <p className="max-w-md text-[11px] text-slate-400">
                              Raw bytes from <span className="text-slate-200">{selectedEntry.source_mod}</span>{" "}
                              (<span className="font-mono">{selectedEntry.source_relpath}</span>) are stored verbatim in{" "}
                              <span className="font-mono text-violet-300">
                                {selectedEntry.blob_path ?? `blobs/${selectedEntry.entry_id}.bin`}
                              </span>{" "}
                              and copied byte-for-byte into <span className="font-mono">mod_tree/</span>.
                            </p>
                          </div>
                        ) : (
                          <textarea
                            aria-label="Entry content"
                            value={editorContent}
                            onChange={(e) => {
                              setEditorContent(e.target.value);
                              setEditorDirty(true);
                            }}
                            spellCheck={false}
                            rows={16}
                            className="min-h-[360px] flex-1 resize-y bg-slate-950 p-3 font-mono text-xs leading-5 text-slate-100 focus:outline-none"
                          />
                        )}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            ) : null
          ) : (
            /* Git History Sub-tab */
            <div className="space-y-4 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-xs">
                  <GitBranch className="h-4 w-4 text-cyan-400" />
                  <span className="font-semibold text-slate-200">Workspace Git History</span>
                </div>

                <div className="inline-flex rounded-md border border-slate-700 bg-slate-950 p-0.5 text-xs">
                  <button
                    type="button"
                    disabled={!selectedSlug}
                    onClick={() => setHistoryScope("selected")}
                    className={`rounded px-2.5 py-1 font-medium transition disabled:opacity-40 ${
                      historyScope === "selected"
                        ? "bg-cyan-500/20 text-cyan-300"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {selectedSlug ? `Patch: ${selectedSlug}` : "Selected Patch"}
                  </button>
                  <button
                    type="button"
                    onClick={() => setHistoryScope("all")}
                    className={`rounded px-2.5 py-1 font-medium transition ${
                      historyScope === "all"
                        ? "bg-cyan-500/20 text-cyan-300"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    All Patches
                  </button>
                </div>
              </div>

              {loadingHistory ? (
                <div className="flex items-center justify-center gap-2 py-12 text-xs text-slate-400">
                  <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
                  Loading Git commits...
                </div>
              ) : commits.length === 0 ? (
                <div className="py-12 text-center text-xs text-slate-500">
                  No commits recorded yet.
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
                  {/* Commit Timeline */}
                  <div className="max-h-[58vh] space-y-2 overflow-y-auto rounded-lg border border-slate-800 bg-slate-950/60 p-2 xl:col-span-5">
                    {commits.map((c) => {
                      const active = c.sha === selectedSha;
                      return (
                        <div
                          key={c.sha}
                          onClick={() => setSelectedSha(c.sha)}
                          className={`cursor-pointer rounded-md border p-2.5 transition ${
                            active
                              ? "border-cyan-500/60 bg-cyan-950/25"
                              : "border-slate-800 bg-slate-900/60 hover:border-slate-700"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="inline-flex items-center gap-1 font-mono text-[11px] font-semibold text-cyan-300">
                              <GitCommitHorizontal className="h-3.5 w-3.5" />
                              {c.short_sha}
                            </span>
                            <span className="text-[10px] text-slate-500">
                              {new Date(c.author_date).toLocaleString()}
                            </span>
                          </div>
                          {/* The click bubbles to the row. */}
                          <button
                            type="button"
                            aria-current={active}
                            className="mt-1 block w-full text-left text-xs text-slate-100"
                          >
                            {c.message}
                          </button>
                          <div
                            className="mt-2 flex flex-wrap items-center gap-1.5"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <button
                              type="button"
                              disabled={busyAction !== null}
                              onClick={() => void handleRevertOrRestore(c.sha, "revert")}
                              className="inline-flex items-center gap-1 rounded border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-medium text-amber-200 hover:bg-amber-500/25 disabled:opacity-40"
                            >
                              <RotateCcw className="h-2.5 w-2.5" />
                              Revert Commit
                            </button>
                            <button
                              type="button"
                              disabled={busyAction !== null}
                              onClick={() => void handleRevertOrRestore(c.sha, "restore")}
                              className="inline-flex items-center gap-1 rounded border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 text-[10px] font-medium text-rose-200 hover:bg-rose-500/25 disabled:opacity-40"
                            >
                              Restore Tree Here
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>

                  {/* Unified Diff Viewer */}
                  <div className="flex max-h-[58vh] flex-col overflow-hidden rounded-lg border border-slate-800 bg-slate-950 xl:col-span-7">
                    <div className="border-b border-slate-800 bg-slate-900/90 px-3 py-2 font-mono text-[11px] text-slate-300">
                      {selectedSha ? `Commit Diff: ${selectedSha}` : "Select a commit"}
                    </div>
                    {loadingDiff ? (
                      <div className="flex items-center justify-center gap-2 py-12 text-xs text-slate-400">
                        <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
                        Loading commit diff...
                      </div>
                    ) : (
                      <div className="flex-1 overflow-auto py-2">
                        {commitDiff ? renderUnifiedDiffLines(commitDiff) : (
                          <div className="px-4 py-8 text-center text-xs text-slate-500">
                            No diff output.
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>

        {/* Tracked External Mods (compact collapsible section) */}
        <div className="rounded-xl border border-slate-800 bg-slate-900/70">
          <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
            <button
              type="button"
              onClick={() => setExternalExpanded((v) => !v)}
              className="flex items-center gap-2 text-xs font-semibold text-slate-200 hover:text-white"
            >
              {externalExpanded ? (
                <ChevronDown className="h-4 w-4 text-slate-400" />
              ) : (
                <ChevronRight className="h-4 w-4 text-slate-400" />
              )}
              <span>Tracked External Mods</span>
              <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                {externalPatches.length}
              </span>
            </button>
            <button
              type="button"
              onClick={() => setTrackModalState({ open: true, existingPatch: null })}
              className="inline-flex items-center gap-1 rounded border border-cyan-500/40 bg-cyan-500/15 px-2.5 py-1 text-[11px] font-medium text-cyan-200 hover:bg-cyan-500/25"
            >
              <Plus className="h-3.5 w-3.5" />
              Track Local Mod
            </button>
          </div>

          {externalExpanded && (
            <div className="space-y-3 border-t border-slate-800 p-4 text-xs">
              {externalLoadError && !externalStoreError && (
                <div
                  role="alert"
                  className="rounded-lg border border-rose-500/40 bg-rose-950/30 px-3 py-2 text-rose-200"
                >
                  {externalLoadError}
                </div>
              )}

              {externalStoreError && (
                <div
                  role="alert"
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/40 bg-amber-950/30 px-3 py-2 text-amber-200"
                >
                  <span className="min-w-0 flex-1">{externalStoreError}</span>
                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() => void handleResetExternalStore()}
                    className="shrink-0 rounded border border-rose-500/40 bg-rose-500/15 px-2.5 py-1 text-[11px] font-semibold text-rose-200 hover:bg-rose-500/25 disabled:opacity-40"
                  >
                    Reset Sidecar
                  </button>
                </div>
              )}

              {externalLoading && externalPatches.length === 0 ? (
                <div className="flex items-center gap-2 text-slate-400">
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-cyan-400" />
                  Loading tracked external mods...
                </div>
              ) : externalPatches.length === 0 ? (
                <div className="text-slate-500">
                  No external local mods are currently tracked. Click Track Local Mod to pin source
                  files for an external patch mod.
                </div>
              ) : (
                <div className="space-y-2">
                  {externalPatches.map((ext) => (
                    <div
                      key={ext.track_id}
                      className="rounded-lg border border-slate-800 bg-slate-950/60 p-3"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex min-w-0 flex-wrap items-center gap-2">
                          <span className="truncate font-semibold text-slate-100">{ext.name}</span>
                          <span className="font-mono text-[10px] text-slate-400">
                            {ext.registry_id}
                          </span>
                          {!ext.installed && (
                            <span className="rounded border border-rose-500/40 bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-medium text-rose-200">
                              Uninstalled
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() =>
                              setTrackModalState({ open: true, existingPatch: ext })
                            }
                            className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[10px] font-medium text-slate-200 hover:bg-slate-700"
                          >
                            <Plus className="h-3 w-3" />
                            Pin more files
                          </button>
                          <button
                            type="button"
                            disabled={busyAction !== null}
                            onClick={() => void handleUntrackExternal(ext)}
                            className="inline-flex items-center gap-1 rounded border border-rose-500/30 bg-rose-500/10 px-2 py-0.5 text-[10px] font-medium text-rose-300 hover:bg-rose-500/20 disabled:opacity-40"
                          >
                            <Trash2 className="h-3 w-3" />
                            Untrack
                          </button>
                        </div>
                      </div>

                      {ext.entries.length > 0 && (
                        <div className="mt-2 divide-y divide-slate-800/70 rounded border border-slate-800/80 bg-slate-900/40">
                          {ext.entries.map((ent) => {
                            const badge = ent.staleness ? stalenessBadgeMeta(ent.staleness) : null;
                            const originText = formatPinOriginLabel(ent);
                            return (
                              <div
                                key={ent.entry_id}
                                className="flex flex-wrap items-center justify-between gap-2 px-2.5 py-1.5"
                              >
                                <div className="min-w-0 flex-1 space-y-0.5">
                                  <div className="flex flex-wrap items-center gap-1.5">
                                    <span className="truncate font-mono text-[11px] text-slate-100">
                                      {ent.source_relpath || ent.key}
                                    </span>
                                    {badge && (
                                      <span
                                        className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${badge.className}`}
                                      >
                                        {badge.label}
                                      </span>
                                    )}
                                  </div>
                                  <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] text-slate-400">
                                    <span>{ent.source_registry_id || "no source"}</span>
                                    {originText && <span>• {originText}</span>}
                                  </div>
                                </div>
                                <div className="flex shrink-0 items-center gap-1.5">
                                  {ent.source_pin_origin !== "new_in_patch" && (
                                    <button
                                      type="button"
                                      onClick={() => {
                                        setUpstreamDiffTarget({
                                          title: ent.source_relpath || ent.key,
                                          loadDiff: () =>
                                            api.getExternalUpstreamDiff(
                                              ext.track_id,
                                              ent.entry_id,
                                            ),
                                          onRepin: ent.source_registry_id
                                            ? async () => {
                                                await api.pinExternalPatch(ext.track_id, {
                                                  entries: [
                                                    {
                                                      entry_id: ent.entry_id,
                                                      source_registry_id: ent.source_registry_id,
                                                    },
                                                  ],
                                                });
                                                await loadExternalPatches();
                                              }
                                            : undefined,
                                        });
                                      }}
                                      className="inline-flex items-center gap-1 rounded border border-cyan-500/40 bg-cyan-500/15 px-2 py-0.5 text-[10px] font-medium text-cyan-200 hover:bg-cyan-500/25"
                                    >
                                      <GitCompare className="h-3 w-3" />
                                      View Diff
                                    </button>
                                  )}
                                  {ent.source_registry_id && (
                                    <button
                                      type="button"
                                      disabled={busyAction !== null}
                                      onClick={() =>
                                        void handleRepinExternalEntry(
                                          ext.track_id,
                                          ent.entry_id,
                                          ent.source_registry_id,
                                        )
                                      }
                                      className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[10px] font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-40"
                                    >
                                      <RefreshCw className="h-3 w-3" />
                                      Re-pin
                                    </button>
                                  )}
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </section>
      <WholeFilePatchModal
        open={wholeFileModalOpen}
        allMods={allMods}
        patches={patches}
        initialPatchSlug={selectedSlug}
        onClose={() => setWholeFileModalOpen(false)}
        onAdded={async (res) => {
          await onRefresh();
          setSelectedSlug(res.patch.meta.slug);
          setSelectedEntryId(res.entry.entry_id);
          await loadPatchDetail(res.patch.meta.slug);
        }}
        onNotify={onToast}
      />
      {patchDetail && (
        <PinSourcesModal
          open={pinSourcesOpen}
          slug={patchDetail.meta.slug}
          patchDetail={patchDetail}
          onClose={() => setPinSourcesOpen(false)}
          onRefresh={async () => {
            await onRefresh();
            await loadPatchDetail(patchDetail.meta.slug);
          }}
        />
      )}
      <UpstreamDiffModal
        open={upstreamDiffTarget !== null}
        title={upstreamDiffTarget?.title ?? ""}
        loadDiff={
          upstreamDiffTarget?.loadDiff ??
          (() => Promise.reject(new Error("No diff target selected.")))
        }
        onRepin={upstreamDiffTarget?.onRepin}
        onRefresh={async () => {
          await onRefresh();
          if (selectedSlug) await loadPatchDetail(selectedSlug);
        }}
        onClose={() => setUpstreamDiffTarget(null)}
      />
      <TrackExternalModModal
        open={trackModalState.open}
        existingPatch={trackModalState.existingPatch}
        eligibleMods={eligibleExternalMods}
        allMods={allMods}
        enabledModIds={enabledModIds}
        onClose={() => setTrackModalState({ open: false, existingPatch: null })}
        onSaved={loadExternalPatches}
        onRefresh={onRefresh}
      />
    </div>
  );
}
