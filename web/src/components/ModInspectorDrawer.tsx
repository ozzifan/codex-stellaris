import { useEffect, useMemo, useRef, useState } from "react";
import { ModalShell } from "./ModalShell";
import {
  AlertTriangle,
  Check,
  ExternalLink,
  FilePlus2,
  FileSearch,
  FolderArchive,
  FolderOpen,
  GitFork,
  Globe,
  Info,
  Lightbulb,
  Link2,
  Plus,
  Swords,
  Trash2,
  X,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  ForkModResponse,
  ModDetail,
  ModRecordDto,
  ModRecordsResponse,
  ModSuggestionsBundleDto,
  ModSummary,
  PatchSummary,
  SteamLinkSuggestionDto,
  VersionDetail,
  VersionStatus,
} from "../api/types";
import { ForkModModal } from "./ForkModModal";
import { WholeFilePatchModal } from "./WholeFilePatchModal";
import { formatPairOutcomeToast } from "../utils/modRecords";
import { isCodexPatch } from "../utils/patchRules";
import {
  resolveSteamWorkshopId,
  steamClientLinkHandlers,
  steamClientWorkshopUrl,
  steamWebWorkshopUrl,
} from "../utils/steamUrl";

interface ModInspectorDrawerProps {
  registryId: string | null;
  fallbackMod: ModSummary | null;
  allMods?: ModSummary[];
  patches?: PatchSummary[];
  finalized?: boolean;
  modRecord?: ModRecordDto | null;
  modSuggestions?: ModSuggestionsBundleDto | null;
  onModRecordsChanged?: (res: ModRecordsResponse) => void;
  onRefreshAll?: () => Promise<void> | void;
  onForked?: (res: ForkModResponse) => Promise<void> | void;
  onClose: () => void;
  onViewConflicts: (registryId: string) => void;
  onNotify?: (kind: "ok" | "err" | "warn", text: string) => void;
  simpleMode?: boolean;
  enabledModIds?: ReadonlySet<string>;
  busy?: boolean;
  onCheckAgainstSave?: (registryId: string) => void;
}

function versionBadgeClasses(
  status: VersionStatus,
  versionDetail?: VersionDetail,
): { label: string; cls: string; title?: string } {
  const effective = versionDetail ?? status;
  switch (effective) {
    case "compatible":
      return {
        label: "Compatible",
        cls: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
      };
    case "major_older":
      return {
        label: "Major Outdated",
        cls: "border-rose-500/45 bg-rose-500/15 text-rose-300",
        title: "Targets an older major game version",
      };
    case "minor_older":
      return {
        label: "Older Minor Version",
        cls: "border-slate-700 bg-slate-800/80 text-slate-400",
        title: "Targets an older minor game version",
      };
    case "older":
      return {
        label: "Outdated",
        cls: "border-amber-500/40 bg-amber-500/15 text-amber-300",
      };
    case "newer":
      return {
        label: "Newer Version",
        cls: "border-sky-500/40 bg-sky-500/15 text-sky-300",
      };
    case "invalid":
      return {
        label: "Invalid Version",
        cls: "border-rose-500/40 bg-rose-500/15 text-rose-300",
      };
    default:
      return {
        label: "Unknown",
        cls: "border-slate-600 bg-slate-800 text-slate-300",
      };
  }
}

function formatSteamUpdateInfo(raw: number | string | null | undefined): {
  shortDate: string;
  fullTimestamp: string;
} | null {
  if (raw === null || raw === undefined || raw === "") return null;
  const num = Number(raw);
  if (!Number.isFinite(num) || num <= 0) return null;
  const d = new Date(num * 1000);
  if (Number.isNaN(d.getTime())) return null;
  return {
    shortDate: d.toLocaleDateString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
    }),
    fullTimestamp: d.toLocaleString(),
  };
}

export function ModInspectorDrawer({
  registryId,
  fallbackMod,
  allMods = [],
  patches = [],
  finalized = false,
  modRecord = null,
  modSuggestions = null,
  onModRecordsChanged,
  onRefreshAll,
  onForked,
  onClose,
  onViewConflicts,
  onNotify,
  simpleMode = false,
  enabledModIds,
  busy = false,
  onCheckAgainstSave,
}: ModInspectorDrawerProps) {
  const [detail, setDetail] = useState<ModDetail | null>(fallbackMod);
  const [loading, setLoading] = useState(false);

  const [draftNotes, setDraftNotes] = useState("");
  const lastSyncedNotesRef = useRef<{ registryId: string | null; notes: string }>({
    registryId: null,
    notes: "",
  });
  const [recordBusy, setRecordBusy] = useState<string | null>(null);
  const [recordError, setRecordError] = useState<string | null>(null);
  const [linkSearch, setLinkSearch] = useState("");
  const [selectedTargetId, setSelectedTargetId] = useState("");
  const [forkModalOpen, setForkModalOpen] = useState(false);
  const [wholeFileModalOpen, setWholeFileModalOpen] = useState(false);

  const incomingNotes = modRecord?.notes ?? "";
  useEffect(() => {
    if (!registryId) {
      lastSyncedNotesRef.current = { registryId: null, notes: "" };
      setDraftNotes("");
      setRecordError(null);
      setLinkSearch("");
      setSelectedTargetId("");
      return;
    }
    if (lastSyncedNotesRef.current.registryId !== registryId) {
      lastSyncedNotesRef.current = { registryId, notes: incomingNotes };
      setDraftNotes(incomingNotes);
      setRecordError(null);
      setLinkSearch("");
      setSelectedTargetId("");
    } else if (lastSyncedNotesRef.current.notes !== incomingNotes) {
      lastSyncedNotesRef.current = { registryId, notes: incomingNotes };
      setDraftNotes(incomingNotes);
    }
  }, [registryId, incomingNotes]);

  // Refetch when the listed mod really changed, not each time the list is rebuilt.
  const fallbackModRef = useRef(fallbackMod);
  fallbackModRef.current = fallbackMod;
  const fallbackKey = JSON.stringify(fallbackMod);
  useEffect(() => {
    if (!registryId) {
      setDetail(null);
      return;
    }
    setDetail(fallbackModRef.current);
    let cancelled = false;
    setLoading(true);
    api
      .getModDetail(registryId)
      .then((res) => {
        if (!cancelled) setDetail(res);
      })
      .catch(() => {
        // Keep fallbackMod if detail fetch fails
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [registryId, fallbackKey]);

  const existingTargets = useMemo(
    () => new Set((modRecord?.load_after ?? []).map((l) => l.target)),
    [modRecord?.load_after],
  );

  const linkCandidates = useMemo(() => {
    if (!registryId) return [];
    const q = linkSearch.trim().toLowerCase();
    return allMods
      .filter((m) => m.registry_id !== registryId && !existingTargets.has(m.registry_id))
      .filter(
        (m) =>
          !q ||
          m.name.toLowerCase().includes(q) ||
          m.registry_id.toLowerCase().includes(q),
      )
      .sort((a, b) => a.name.localeCompare(b.name));
  }, [allMods, registryId, existingTargets, linkSearch]);

  const resolvedTargetId = useMemo(() => {
    if (
      selectedTargetId &&
      linkCandidates.some((m) => m.registry_id === selectedTargetId)
    ) {
      return selectedTargetId;
    }
    return linkCandidates[0]?.registry_id ?? "";
  }, [linkCandidates, selectedTargetId]);

  if (!registryId) return null;

  const mod = detail ?? fallbackMod;
  const workshopId = resolveSteamWorkshopId(registryId, mod);
  const vBadge = mod ? versionBadgeClasses(mod.version_status, mod.version_detail) : null;
  const steamUpdateInfo = mod
    ? formatSteamUpdateInfo(mod.steam_updated_at ?? mod.steam?.time_updated)
    : null;
  const loadAfter = modRecord?.load_after ?? [];
  const loadBefore = modRecord?.load_before ?? [];
  const suggestions = modSuggestions?.suggestions ?? [];
  const conflicts = modSuggestions?.conflicts ?? [];
  const advice = modSuggestions?.advice ?? [];

  const confirmDiscardNotes = () =>
    draftNotes === incomingNotes || window.confirm("Discard your unsaved notes for this mod?");
  const handleClose = () => {
    if (confirmDiscardNotes()) onClose();
  };

  const handleSaveNotes = async () => {
    setRecordBusy("notes");
    setRecordError(null);
    try {
      const res = await api.updateModNotes(registryId, draftNotes);
      onModRecordsChanged?.(res);
      onNotify?.("ok", `Saved notes for ${mod?.name ?? registryId}.`);
    } catch (err) {
      setRecordError(err instanceof ApiError ? err.detail : "Failed to save notes.");
    } finally {
      setRecordBusy(null);
    }
  };

  const handleAddLink = async () => {
    if (!resolvedTargetId) return;
    const targetName =
      allMods.find((m) => m.registry_id === resolvedTargetId)?.name ?? resolvedTargetId;
    setRecordBusy("add-link");
    setRecordError(null);
    try {
      const res = await api.createModLink(registryId, resolvedTargetId);
      onModRecordsChanged?.(res);
      if (res.playset_updated) {
        await onRefreshAll?.();
      }
      setLinkSearch("");
      setSelectedTargetId("");
      const baseToast = formatPairOutcomeToast(
        mod?.name ?? registryId,
        targetName,
        res.pair_outcome,
        { simpleMode },
      );
      onNotify?.("ok", res.warning ? `${baseToast} (${res.warning})` : baseToast);
    } catch (err) {
      setRecordError(err instanceof ApiError ? err.detail : "Failed to add link.");
    } finally {
      setRecordBusy(null);
    }
  };

  const handleRemoveLink = async (sourceId: string, targetId: string, key: string) => {
    setRecordBusy(key);
    setRecordError(null);
    try {
      const res = await api.deleteModLink(sourceId, targetId);
      onModRecordsChanged?.(res);
    } catch (err) {
      setRecordError(err instanceof ApiError ? err.detail : "Failed to remove link.");
    } finally {
      setRecordBusy(null);
    }
  };

  const handleMarkChecked = async (targetId: string) => {
    setRecordBusy(`check:${targetId}`);
    setRecordError(null);
    try {
      const res = await api.markModLinkChecked(registryId, targetId);
      onModRecordsChanged?.(res);
    } catch (err) {
      setRecordError(err instanceof ApiError ? err.detail : "Failed to mark link checked.");
    } finally {
      setRecordBusy(null);
    }
  };

  const handleMarkUpstreamChecked = async () => {
    setRecordBusy("upstream-checked");
    setRecordError(null);
    try {
      const res = await api.markUpstreamChecked(registryId);
      onModRecordsChanged?.(res);
    } catch (err) {
      setRecordError(err instanceof ApiError ? err.detail : "Failed to mark upstream checked.");
    } finally {
      setRecordBusy(null);
    }
  };

  const handleAcceptSuggestion = async (s: SteamLinkSuggestionDto) => {
    setRecordBusy(`accept:${s.target_registry_id}`);
    setRecordError(null);
    try {
      const res = await api.createModLink(s.mod_registry_id, s.target_registry_id, {
        source: "steam",
        quote: s.quote,
      });
      onModRecordsChanged?.(res);
      if (res.playset_updated) {
        await onRefreshAll?.();
      }
      const baseToast = formatPairOutcomeToast(s.mod_name, s.target_name, res.pair_outcome, {
        simpleMode,
      });
      onNotify?.("ok", res.warning ? `${baseToast} (${res.warning})` : baseToast);
    } catch (err) {
      setRecordError(err instanceof ApiError ? err.detail : "Failed to accept suggestion.");
    } finally {
      setRecordBusy(null);
    }
  };

  const handleDismissSuggestion = async (s: SteamLinkSuggestionDto) => {
    setRecordBusy(`dismiss:${s.target_registry_id}`);
    setRecordError(null);
    try {
      const res = await api.dismissModSuggestion(s.mod_registry_id, s.target_registry_id);
      onModRecordsChanged?.(res);
    } catch (err) {
      setRecordError(err instanceof ApiError ? err.detail : "Failed to dismiss suggestion.");
    } finally {
      setRecordBusy(null);
    }
  };

  return (
    <ModalShell
      ariaLabel={mod?.name ?? registryId}
      variant="drawer"
      onClose={handleClose}
      backdropClassName="fixed inset-0 z-40 flex justify-end bg-slate-950/60 backdrop-blur-[1px]"
      panelClassName="flex h-full w-full max-w-lg flex-col border-l border-slate-800 bg-slate-900 shadow-2xl"
    >
        <div className="flex items-start justify-between gap-3 border-b border-slate-800 px-5 py-4">
          <div className="min-w-0">
            <h2 className="truncate text-base font-semibold text-slate-100">
              {mod?.name ?? registryId}
            </h2>
            <p className="mt-0.5 truncate font-mono text-xs text-slate-400">
              {registryId}
            </p>
          </div>
          <button
            type="button"
            aria-label="Close"
            onClick={handleClose}
            className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-5 overflow-y-auto p-5 text-xs">
          {/* Mod Record (always editable even for uninstalled mods) */}
          <section className="space-y-3 rounded-lg border border-slate-800 bg-slate-950/70 p-3.5">
            <div className="flex items-center justify-between gap-2">
              <h3 className="inline-flex items-center gap-1.5 text-[11px] font-semibold tracking-wider text-slate-300 uppercase">
                <Link2 className="h-3.5 w-3.5 text-cyan-400" />
                Mod Record &amp; Load-After Links
              </h3>
              {modRecord?.in_cycle && (
                <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300">
                  In Cycle
                </span>
              )}
            </div>

            {recordError && (
              <div className="rounded border border-rose-500/40 bg-rose-950/40 px-2.5 py-2 text-[11px] text-rose-200">
                {recordError}
              </div>
            )}

            {/* Always loads after */}
            <div className="space-y-1.5">
              <div className="text-[11px] font-medium text-slate-400">
                Always loads after ({loadAfter.length})
              </div>
              {loadAfter.length === 0 ? (
                <p className="text-[11px] text-slate-500">No outgoing load-after links.</p>
              ) : (
                <ul className="space-y-1.5">
                  {loadAfter.map((link) => (
                    <li
                      key={link.target}
                      className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-800 bg-slate-900/70 px-2.5 py-1.5"
                    >
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="truncate font-medium text-slate-100">
                            {link.target_name || link.target}
                          </span>
                          <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.2 font-mono text-[10px] text-slate-300">
                            {link.source}
                          </span>
                          {link.in_cycle && (
                            <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.2 text-[10px] font-medium text-amber-300">
                              Cycle
                            </span>
                          )}
                          {link.check_again && (
                            <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.2 text-[10px] font-medium text-amber-300">
                              Updated — check again
                            </span>
                          )}
                        </div>
                      </div>
                      <div className="flex items-center gap-1">
                        {link.check_again && (
                          <button
                            type="button"
                            disabled={recordBusy !== null}
                            onClick={() => void handleMarkChecked(link.target)}
                            className="inline-flex items-center gap-1 rounded border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-amber-200 hover:bg-amber-500/25 disabled:opacity-50"
                          >
                            <Check className="h-3 w-3" />
                            Mark checked
                          </button>
                        )}
                        <button
                          type="button"
                          disabled={recordBusy !== null}
                          onClick={() =>
                            void handleRemoveLink(
                              registryId,
                              link.target,
                              `rm-after:${link.target}`,
                            )
                          }
                          className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[10px] text-rose-300 hover:bg-rose-950/50 disabled:opacity-50"
                        >
                          <Trash2 className="h-3 w-3" />
                          Remove
                        </button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {/* Inline add link picker */}
            {allMods.length > 0 && (
              <div className="space-y-1.5 border-t border-slate-800/80 pt-2.5">
                <div className="text-[11px] font-medium text-slate-400">
                  Add load-after link
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <input
                    type="text"
                    value={linkSearch}
                    onChange={(e) => setLinkSearch(e.target.value)}
                    placeholder="Filter mods..."
                    aria-label="Filter mods to link after"
                    className="h-7 w-32 rounded border border-slate-700 bg-slate-900 px-2 text-[11px] text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
                  />
                  <select
                    aria-label="Select target mod to load after"
                    value={resolvedTargetId}
                    onChange={(e) => setSelectedTargetId(e.target.value)}
                    className="h-7 min-w-[140px] flex-1 rounded border border-slate-700 bg-slate-900 px-2 text-[11px] text-slate-100 focus:border-cyan-500 focus:outline-none"
                  >
                    {linkCandidates.length === 0 ? (
                      <option value="">No matching mods</option>
                    ) : (
                      linkCandidates.map((m) => (
                        <option key={m.registry_id} value={m.registry_id}>
                          {m.name}
                        </option>
                      ))
                    )}
                  </select>
                  <button
                    type="button"
                    disabled={!resolvedTargetId || recordBusy !== null}
                    onClick={() => void handleAddLink()}
                    className="inline-flex h-7 items-center gap-1 rounded bg-cyan-600 px-2.5 text-[11px] font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
                  >
                    <Plus className="h-3 w-3" />
                    Add link
                  </button>
                </div>
              </div>
            )}

            {/* Loaded before (reverse links) */}
            {loadBefore.length > 0 && (
              <div className="space-y-1.5 border-t border-slate-800/80 pt-2.5">
                <div className="text-[11px] font-medium text-slate-400">
                  Loaded before ({loadBefore.length})
                </div>
                <ul className="space-y-1.5">
                  {loadBefore.map((dep) => (
                    <li
                      key={dep.dependent}
                      className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-800 bg-slate-900/70 px-2.5 py-1.5"
                    >
                      <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                        <span className="truncate font-medium text-slate-200">
                          {dep.dependent_name || dep.dependent}
                        </span>
                        <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.2 font-mono text-[10px] text-slate-300">
                          {dep.source}
                        </span>
                        {dep.in_cycle && (
                          <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.2 text-[10px] font-medium text-amber-300">
                            Cycle
                          </span>
                        )}
                        {dep.check_again && (
                          <span className="rounded border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.2 text-[10px] font-medium text-amber-300">
                            Updated — check again
                          </span>
                        )}
                      </div>
                      <button
                        type="button"
                        disabled={recordBusy !== null}
                        onClick={() =>
                          void handleRemoveLink(
                            dep.dependent,
                            registryId,
                            `rm-before:${dep.dependent}`,
                          )
                        }
                        className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[10px] text-rose-300 hover:bg-rose-950/50 disabled:opacity-50"
                      >
                        <Trash2 className="h-3 w-3" />
                        Remove
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {/* Steam Description Load-Order Suggestions, Conflicts & Advice */}
            {suggestions.length > 0 && (
              <div className="space-y-1.5 border-t border-slate-800/80 pt-2.5">
                <div className="inline-flex items-center gap-1.5 text-[11px] font-medium text-sky-300">
                  <Lightbulb className="h-3.5 w-3.5" />
                  Suggested Links ({suggestions.length})
                </div>
                <ul className="space-y-2">
                  {suggestions.map((s) => (
                    <li
                      key={`${s.mod_registry_id}:${s.target_registry_id}`}
                      className="space-y-1.5 rounded border border-sky-500/30 bg-sky-950/20 px-2.5 py-2"
                    >
                      <div className="text-[11px] font-medium text-slate-100">
                        Always load after {s.target_name}
                      </div>
                      <div className="text-[10px] text-slate-400">
                        from {s.source_mod_name}&apos;s Steam description
                      </div>
                      <blockquote className="border-l-2 border-sky-500/40 pl-2 text-[11px] text-slate-300">
                        {s.quote}
                      </blockquote>
                      <div className="flex items-center gap-1.5 pt-0.5">
                        <button
                          type="button"
                          disabled={recordBusy !== null}
                          onClick={() => void handleAcceptSuggestion(s)}
                          className="inline-flex items-center gap-1 rounded bg-sky-600 px-2 py-0.5 text-[10px] font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
                        >
                          <Check className="h-3 w-3" />
                          Accept
                        </button>
                        <button
                          type="button"
                          disabled={recordBusy !== null}
                          onClick={() => void handleDismissSuggestion(s)}
                          className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[10px] text-slate-300 hover:bg-slate-700 disabled:opacity-50"
                        >
                          <X className="h-3 w-3" />
                          Reject
                        </button>
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {conflicts.length > 0 && (
              <div className="space-y-1.5 border-t border-slate-800/80 pt-2.5">
                <div className="inline-flex items-center gap-1.5 text-[11px] font-medium text-amber-300">
                  <AlertTriangle className="h-3.5 w-3.5" />
                  Conflicting Suggestions ({conflicts.length})
                </div>
                <ul className="space-y-2">
                  {conflicts.map((c) => {
                    const cyclePath = (c.conflict_cycle_names ?? c.conflict_cycle ?? []).join(
                      " → ",
                    );
                    return (
                      <li
                        key={`${c.mod_registry_id}:${c.target_registry_id}`}
                        className="space-y-1.5 rounded border border-amber-500/40 bg-amber-950/20 px-2.5 py-2"
                      >
                        <div className="text-[11px] font-medium text-amber-200">
                          Conflicts with existing links: {cyclePath}
                        </div>
                        <div className="text-[10px] text-slate-400">
                          from {c.source_mod_name}&apos;s Steam description
                        </div>
                        <blockquote className="border-l-2 border-amber-500/40 pl-2 text-[11px] text-slate-300">
                          {c.quote}
                        </blockquote>
                        <div className="flex items-center gap-1.5 pt-0.5">
                          <button
                            type="button"
                            disabled={recordBusy !== null}
                            onClick={() => void handleDismissSuggestion(c)}
                            className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[10px] text-slate-300 hover:bg-slate-700 disabled:opacity-50"
                          >
                            <X className="h-3 w-3" />
                            Dismiss
                          </button>
                        </div>
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}

            {advice.length > 0 && (
              <div className="space-y-1.5 border-t border-slate-800/80 pt-2.5">
                <div className="text-[11px] font-medium text-slate-400">
                  Load-Order Advice ({advice.length})
                </div>
                <ul className="space-y-1.5">
                  {advice.map((a, idx) => (
                    <li
                      key={`${a.source_mod_id}:${idx}`}
                      className="rounded border border-slate-800 bg-slate-900/60 px-2.5 py-1.5 text-[11px] text-slate-300"
                    >
                      <div className="text-[10px] text-slate-500">
                        from {a.source_mod_name}&apos;s Steam description
                      </div>
                      <p className="mt-0.5">{a.quote}</p>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {/* Notes */}
            <div className="space-y-1.5 border-t border-slate-800/80 pt-2.5">
              <div className="flex items-center justify-between">
                <label
                  htmlFor="mod-record-notes"
                  className="text-[11px] font-medium text-slate-400"
                >
                  Notes
                </label>
                <span className="font-mono text-[10px] text-slate-500">
                  {draftNotes.length}/10000
                </span>
              </div>
              <textarea
                id="mod-record-notes"
                rows={3}
                maxLength={10000}
                value={draftNotes}
                onChange={(e) => setDraftNotes(e.target.value)}
                placeholder="Personal notes for this mod across playsets..."
                className="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
              />
              <div className="flex justify-end">
                <button
                  type="button"
                  disabled={recordBusy !== null}
                  onClick={() => void handleSaveNotes()}
                  className="rounded bg-cyan-600 px-3 py-1 text-[11px] font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
                >
                  {recordBusy === "notes" ? "Saving..." : "Save Notes"}
                </button>
              </div>
            </div>
          </section>

          {!mod ? (
            <div className="space-y-3">
              <div className="rounded-lg border border-slate-800 bg-slate-950 p-4 text-slate-400">
                {loading
                  ? "Loading mod descriptor..."
                  : "Mod descriptor not found on disk."}
              </div>
              {workshopId && (
                <div className="flex flex-wrap gap-2">
                  <a
                    href={steamClientWorkshopUrl(workshopId)}
                    {...steamClientLinkHandlers(workshopId, (detail) =>
                      onNotify?.("err", detail),
                    )}
                    className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
                  >
                    <ExternalLink className="h-3.5 w-3.5" />
                    Open in Steam Workshop
                  </a>
                  <a
                    href={steamWebWorkshopUrl(workshopId)}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
                  >
                    <Globe className="h-3.5 w-3.5" />
                    Open in Browser
                  </a>
                </div>
              )}
            </div>
          ) : (
            <>
              {/* Quick badges & actions */}
              <div className="flex flex-wrap items-center gap-2">
                {vBadge && (
                  <span
                    title={vBadge.title}
                    className={`rounded-full border px-2.5 py-0.5 font-medium ${vBadge.cls}`}
                  >
                    {vBadge.label}
                    {mod.supported_version ? ` (${mod.supported_version})` : ""}
                  </span>
                )}
                {mod.steam_delisted && (
                  <span
                    title="Steam's public API returns no details for this mod. It may be unlisted, hidden or removed, so Codex can't check it for updates."
                    className="inline-flex items-center gap-1 rounded-full border border-slate-600/70 bg-slate-800/80 px-2.5 py-0.5 font-medium text-slate-300"
                  >
                    <Info className="h-3 w-3 text-slate-400" />
                    No Workshop details
                  </span>
                )}
                {mod.is_outdated && (
                  <span className="rounded-full border border-amber-500/40 bg-amber-500/15 px-2.5 py-0.5 font-medium text-amber-300">
                    Stale Download
                  </span>
                )}
                {modRecord?.upstream_update_available && (
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/40 bg-amber-500/15 px-2.5 py-0.5 font-medium text-amber-300">
                    Upstream updated
                    <button
                      type="button"
                      disabled={recordBusy !== null}
                      onClick={() => void handleMarkUpstreamChecked()}
                      className="rounded border border-amber-400/50 bg-amber-500/20 px-1.5 py-0.2 text-[10px] font-semibold text-amber-100 hover:bg-amber-500/35 disabled:opacity-50"
                    >
                      Mark checked
                    </button>
                  </span>
                )}
                {mod.is_archive ? (
                  <span className="inline-flex items-center gap-1 rounded-full border border-slate-700 bg-slate-800 px-2.5 py-0.5 text-slate-300">
                    <FolderArchive className="h-3 w-3" />
                    Archive (.zip)
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1 rounded-full border border-slate-700 bg-slate-800 px-2.5 py-0.5 text-slate-300">
                    <FolderOpen className="h-3 w-3" />
                    Directory
                  </span>
                )}
              </div>

              {mod.author_warning && (
                <div className="space-y-1 rounded-lg border border-sky-500/35 bg-sky-950/25 px-3 py-2 text-[11px] text-sky-200">
                  <div className="inline-flex items-center gap-1.5 font-semibold text-sky-300">
                    <Info className="h-3.5 w-3.5 shrink-0" />
                    Author notice
                  </div>
                  {mod.warning_snippet && (
                    <p className="text-slate-300">{mod.warning_snippet}</p>
                  )}
                </div>
              )}

              {mod.confirmed_for_game && (
                <div className="space-y-1 rounded-lg border border-slate-700 bg-slate-900/70 px-3 py-2 text-[11px] text-slate-300">
                  <div className="font-medium text-slate-200">
                    Mentions {mod.confirmed_match || "current version"}
                  </div>
                  {mod.confirmed_snippet && (
                    <p className="text-slate-400">{`"${mod.confirmed_snippet}"`}</p>
                  )}
                </div>
              )}

              {/* Action bar */}
              <div className="flex flex-wrap gap-2">
                {!simpleMode && (
                  <button
                    type="button"
                    onClick={() => {
                      if (confirmDiscardNotes()) onViewConflicts(mod.registry_id);
                    }}
                    className="inline-flex items-center gap-1.5 rounded-md bg-cyan-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500"
                  >
                    <Swords className="h-3.5 w-3.5" />
                    View Mod Conflicts ({mod.win_count + mod.loss_count})
                  </button>
                )}
                {enabledModIds?.has(registryId) && !isCodexPatch(registryId) && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onCheckAgainstSave?.(registryId)}
                    className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
                  >
                    <FileSearch className="h-3.5 w-3.5 text-cyan-400" />
                    Check against save
                  </button>
                )}
                {workshopId && !modRecord?.upstream_workshop_id && (
                  <button
                    type="button"
                    onClick={() => setForkModalOpen(true)}
                    className="inline-flex items-center gap-1.5 rounded-md border border-cyan-500/40 bg-cyan-500/15 px-3 py-1.5 text-xs font-medium text-cyan-200 hover:bg-cyan-500/25"
                  >
                    <GitFork className="h-3.5 w-3.5" />
                    Fork Locally…
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setWholeFileModalOpen(true)}
                  className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
                >
                  <FilePlus2 className="h-3.5 w-3.5" />
                  Override Whole File…
                </button>
                {workshopId && (
                  <>
                    <a
                      href={steamClientWorkshopUrl(workshopId)}
                      {...steamClientLinkHandlers(workshopId, (detail) =>
                        onNotify?.("err", detail),
                      )}
                      className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                      Open in Steam Workshop
                    </a>
                    <a
                      href={steamWebWorkshopUrl(workshopId)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
                    >
                      <Globe className="h-3.5 w-3.5" />
                      Open in Browser
                    </a>
                  </>
                )}
              </div>

              {/* Descriptor fields */}
              <section className="space-y-2 rounded-lg border border-slate-800 bg-slate-950/70 p-3.5">
                <h3 className="text-[11px] font-semibold tracking-wider text-slate-400 uppercase">
                  Descriptor Metadata
                </h3>
                <dl className="grid grid-cols-[120px_1fr] gap-y-1.5 gap-x-3">
                  <dt className="text-slate-400">Version</dt>
                  <dd className="font-mono text-slate-200">{mod.version ?? "—"}</dd>
                  <dt className="text-slate-400">Supported</dt>
                  <dd className="font-mono text-slate-200">
                    {mod.supported_version || "—"}
                  </dd>
                  <dt className="text-slate-400">Workshop ID</dt>
                  <dd className="font-mono text-slate-200">
                    {mod.remote_file_id ?? workshopId ?? "—"}
                  </dd>
                  {!simpleMode && (
                    <>
                      <dt className="text-slate-400">Conflicts</dt>
                      <dd className="text-slate-200">
                        <span className="text-emerald-400">{mod.win_count} wins</span>
                        {" / "}
                        <span className="text-rose-400">{mod.loss_count} overridden</span>
                      </dd>
                    </>
                  )}
                  <dt className="text-slate-400">Location</dt>
                  <dd className="break-all font-mono text-[11px] text-slate-300">
                    {mod.archive ?? mod.path ?? "—"}
                  </dd>
                </dl>

                {mod.tags.length > 0 && (
                  <div className="pt-2">
                    <div className="mb-1 text-[11px] text-slate-400">Tags</div>
                    <div className="flex flex-wrap gap-1.5">
                      {mod.tags.map((t) => (
                        <span
                          key={t}
                          className="rounded bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300"
                        >
                          {t}
                        </span>
                      ))}
                    </div>
                  </div>
                )}
              </section>

              {/* replace_path */}
              {!simpleMode && mod.replace_path.length > 0 && (
                <section className="space-y-2 rounded-lg border border-indigo-500/30 bg-indigo-950/20 p-3.5">
                  <h3 className="text-[11px] font-semibold tracking-wider text-indigo-300 uppercase">
                    replace_path Directives ({mod.replace_path.length})
                  </h3>
                  <ul className="space-y-1 font-mono text-[11px] text-indigo-200">
                    {mod.replace_path.map((rp) => (
                      <li key={rp}>{rp}</li>
                    ))}
                  </ul>
                </section>
              )}

              {/* dependencies */}
              {mod.dependencies.length > 0 && (
                <section className="space-y-2 rounded-lg border border-slate-800 bg-slate-950/70 p-3.5">
                  <h3 className="text-[11px] font-semibold tracking-wider text-slate-400 uppercase">
                    Dependencies ({mod.dependencies.length})
                  </h3>
                  <ul className="list-disc space-y-1 pl-4 text-slate-300">
                    {mod.dependencies.map((dep) => (
                      <li key={dep}>{dep}</li>
                    ))}
                  </ul>
                </section>
              )}

              {/* parse_warnings */}
              {mod.parse_warnings.length > 0 && (
                <section className="space-y-2 rounded-lg border border-amber-500/40 bg-amber-950/30 p-3.5">
                  <h3 className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wider text-amber-300 uppercase">
                    <AlertTriangle className="h-3.5 w-3.5" />
                    Parse Warnings ({mod.parse_warnings.length})
                  </h3>
                  <ul className="list-disc space-y-1 pl-4 text-amber-200">
                    {mod.parse_warnings.map((w, idx) => (
                      <li key={idx}>{w}</li>
                    ))}
                  </ul>
                </section>
              )}

              {/* Steam Metadata */}
              {mod.steam && (
                <section className="space-y-2 rounded-lg border border-slate-800 bg-slate-950/70 p-3.5">
                  <h3 className="text-[11px] font-semibold tracking-wider text-slate-400 uppercase">
                    Steam Workshop Info
                  </h3>
                  <dl className="grid grid-cols-[120px_1fr] gap-y-1.5 gap-x-3">
                    <dt className="text-slate-400">Workshop Title</dt>
                    <dd className="text-slate-200">{mod.steam.title || "—"}</dd>
                    <dt className="text-slate-400">Updated</dt>
                    <dd
                      className="text-slate-200"
                      title={steamUpdateInfo?.fullTimestamp}
                    >
                      {steamUpdateInfo ? steamUpdateInfo.shortDate : "—"}
                    </dd>
                  </dl>
                  {mod.steam.description && (
                    <div className="mt-2 max-h-64 overflow-y-auto whitespace-pre-wrap rounded border border-slate-800 bg-slate-900 p-2.5 text-[11px] leading-relaxed text-slate-300">
                      {mod.steam.description}
                    </div>
                  )}
                </section>
              )}
            </>
          )}
        </div>
      <ForkModModal
        open={forkModalOpen && Boolean(mod && workshopId)}
        registryId={registryId}
        modName={mod?.name ?? registryId}
        workshopId={workshopId ?? ""}
        finalized={finalized}
        onClose={() => setForkModalOpen(false)}
        onForked={async (res) => {
          if (onForked) {
            await onForked(res);
          } else {
            await onRefreshAll?.();
          }
        }}
        onNotify={onNotify}
      />
      <WholeFilePatchModal
        open={wholeFileModalOpen && Boolean(mod)}
        allMods={allMods.length > 0 ? allMods : mod ? [mod] : []}
        patches={patches}
        initialSourceRegistryId={registryId}
        onClose={() => setWholeFileModalOpen(false)}
        onAdded={async () => {
          await onRefreshAll?.();
        }}
        onNotify={onNotify}
      />
    </ModalShell>
  );
}
