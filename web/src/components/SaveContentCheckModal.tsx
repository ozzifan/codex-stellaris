import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  FileSearch,
  Loader2,
  Search,
  ShieldAlert,
  X,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  SaveContentAvailableSave,
  SaveContentCategoryGroup,
  SaveContentMatchItem,
  SaveContentModResult,
  SaveContentUsageResponse,
} from "../api/types";
import { ModalShell } from "./ModalShell";

export interface SaveContentCheckModalProps {
  open: boolean;
  registryId: string | null;
  activePlaysetSlug: string | null;
  onClose: () => void;
  onClearRegistryFilter: () => void;
}

const FALLBACK_CAVEAT =
  "Warnings only — only the listed object types are checked. Flags, variables, modifiers (including static modifiers), technologies, and other folders are not checked here. Zero matches does not mean a mod can be safely removed mid-campaign.";

const MAX_IDS_INITIAL_DISPLAY = 50;

interface ScanParams {
  campaign_dir?: string;
  save_filename?: string;
  registry_id?: string;
}

function saveKey(save: Pick<SaveContentAvailableSave, "campaign_dir" | "save_filename">): string {
  return `${save.campaign_dir}\0${save.save_filename}`;
}

function parseSaveKey(value: string): { campaign_dir: string; save_filename: string } | null {
  const sep = value.indexOf("\0");
  if (sep === -1) return null;
  return {
    campaign_dir: value.slice(0, sep),
    save_filename: value.slice(sep + 1),
  };
}

function hasAnyMatch(mod: SaveContentModResult): boolean {
  return (
    mod.primary_match_count > 0 ||
    mod.shared_match_count > 0 ||
    mod.ship_design_match_count > 0
  );
}

function groupsContainQuery(groups: SaveContentCategoryGroup[], q: string): boolean {
  return groups.some((group) =>
    group.matches.some((item) => item.id.toLowerCase().includes(q)),
  );
}

function modMatchesQuery(mod: SaveContentModResult, query: string): boolean {
  if (!query) return true;
  if (mod.name.toLowerCase().includes(query)) return true;
  return (
    groupsContainQuery(mod.primary_categories, query) ||
    groupsContainQuery(mod.shared_categories, query) ||
    groupsContainQuery(mod.ship_design_categories, query)
  );
}

function formatSaveOptionLabel(save: SaveContentAvailableSave): string {
  const linkedSuffix = save.linked_to_playset ? " (Linked)" : "";
  return `${save.empire_name} — ${save.in_game_date} (v${save.game_version})${linkedSuffix}`;
}

interface MatchChipsListProps {
  groupKey: string;
  matches: SaveContentMatchItem[];
  showAlsoDefinedBy: boolean;
  forceShowAll: boolean;
  expandedGroups: ReadonlySet<string>;
  onExpandGroup: (groupKey: string) => void;
}

function MatchChipsList({
  groupKey,
  matches,
  showAlsoDefinedBy,
  forceShowAll,
  expandedGroups,
  onExpandGroup,
}: MatchChipsListProps) {
  const isExpanded = forceShowAll || expandedGroups.has(groupKey);
  const visibleMatches = isExpanded ? matches : matches.slice(0, MAX_IDS_INITIAL_DISPLAY);
  const hiddenCount = matches.length - visibleMatches.length;

  return (
    <div className="flex flex-wrap items-start gap-1.5">
      {visibleMatches.map((item) => {
        const hasDefinedBy = showAlsoDefinedBy && item.also_defined_by.length > 0;
        const hasPatches = item.also_in_patches.length > 0;
        return (
          <div
            key={item.id}
            className="inline-flex max-w-full flex-wrap items-center gap-x-1.5 gap-y-0.5 rounded border border-slate-700/80 bg-slate-900/90 px-2 py-0.5 text-[11px]"
          >
            <code className="break-all font-mono text-slate-100">{item.id}</code>
            {hasDefinedBy && (
              <span className="text-[10px] text-slate-400">
                Also defined by: {item.also_defined_by.join(", ")}
              </span>
            )}
            {hasPatches && (
              <span className="text-[10px] text-cyan-300/90">
                also in patch: {item.also_in_patches.join(", ")}
              </span>
            )}
          </div>
        );
      })}
      {hiddenCount > 0 && (
        <button
          type="button"
          onClick={() => onExpandGroup(groupKey)}
          className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] font-medium text-cyan-300 hover:bg-slate-700"
        >
          Show all ({matches.length})
        </button>
      )}
    </div>
  );
}

export function SaveContentCheckModal({
  open,
  registryId,
  activePlaysetSlug,
  onClose,
  onClearRegistryFilter,
}: SaveContentCheckModalProps) {
  const [data, setData] = useState<SaveContentUsageResponse | null>(null);
  const [fallbackSaves, setFallbackSaves] = useState<SaveContentAvailableSave[] | null>(null);
  const [selectedValue, setSelectedValue] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [filterText, setFilterText] = useState("");
  const [showZeroMatches, setShowZeroMatches] = useState(false);
  const [expandedShipDesigns, setExpandedShipDesigns] = useState<Set<string>>(() => new Set());
  const [expandedCategoryGroups, setExpandedCategoryGroups] = useState<Set<string>>(
    () => new Set(),
  );

  const reqSeqRef = useRef(0);
  const wasOpenRef = useRef(false);
  const prevRegistryIdRef = useRef<string | null>(registryId);
  const dataRef = useRef<SaveContentUsageResponse | null>(null);
  dataRef.current = data;
  const fallbackSavesRef = useRef<SaveContentAvailableSave[] | null>(null);
  fallbackSavesRef.current = fallbackSaves;
  const activePlaysetSlugRef = useRef<string | null>(activePlaysetSlug);
  activePlaysetSlugRef.current = activePlaysetSlug;
  const lastExplicitSaveRef = useRef<{ campaign_dir: string; save_filename: string } | null>(null);
  const lastFailedParamsRef = useRef<ScanParams | null>(null);

  useEffect(() => {
    return () => {
      reqSeqRef.current += 1;
    };
  }, []);

  const executeScan = useCallback(async (params: ScanParams, preservePreviousOnError = false) => {
    const seq = ++reqSeqRef.current;
    setLoading(true);
    setError(null);
    try {
      const res = await api.getSaveContentUsage(params);
      if (seq !== reqSeqRef.current) return;
      setData(res);
      setFallbackSaves(res.available_saves.length > 0 ? res.available_saves : null);
      setSelectedValue(res.selected_save ? saveKey(res.selected_save) : "");
      setExpandedShipDesigns(new Set());
      setExpandedCategoryGroups(new Set());
      lastFailedParamsRef.current = null;
    } catch (err) {
      if (seq !== reqSeqRef.current) return;
      const detail = err instanceof ApiError ? err.detail : "Failed to scan save gamestate.";
      setError(detail);
      lastFailedParamsRef.current = params;

      const priorData = dataRef.current;
      if (preservePreviousOnError && priorData?.selected_save) {
        setSelectedValue(saveKey(priorData.selected_save));
        return;
      }

      const knownSaves = priorData?.available_saves ?? fallbackSavesRef.current ?? [];
      if (knownSaves.length === 0) {
        try {
          const campaignsRes = await api.listCampaignSaves(25);
          if (seq !== reqSeqRef.current) return;
          const slug = activePlaysetSlugRef.current;
          const mapped: SaveContentAvailableSave[] = campaignsRes.campaigns.map((c) => ({
            campaign_dir: c.campaign_dir,
            save_filename: c.save_filename,
            empire_name: c.empire_name,
            in_game_date: c.in_game_date,
            game_version: c.game_version,
            mtime_epoch: c.mtime_epoch,
            linked_to_playset: slug !== null && c.matched_playset_slug === slug,
          }));
          setFallbackSaves(mapped);
          if (mapped.length > 0) {
            if (params.campaign_dir && params.save_filename) {
              const requestedKey = saveKey({
                campaign_dir: params.campaign_dir,
                save_filename: params.save_filename,
              });
              const matched = mapped.find((s) => saveKey(s) === requestedKey);
              if (matched) {
                setSelectedValue(requestedKey);
              } else {
                const preferred = mapped.find((s) => s.linked_to_playset) ?? mapped[0];
                setSelectedValue(saveKey(preferred));
              }
            } else {
              const preferred = mapped.find((s) => s.linked_to_playset) ?? mapped[0];
              setSelectedValue(saveKey(preferred));
            }
          }
        } catch {
          // Keep primary scan error visible even if campaign save fallback fails.
        }
      }
    } finally {
      if (seq === reqSeqRef.current) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!open) {
      if (wasOpenRef.current) {
        reqSeqRef.current += 1;
        wasOpenRef.current = false;
      }
      prevRegistryIdRef.current = registryId;
      return;
    }

    const isOpening = !wasOpenRef.current;
    const registryChanged = prevRegistryIdRef.current !== registryId;
    wasOpenRef.current = true;
    prevRegistryIdRef.current = registryId;

    if (isOpening) {
      setData(null);
      setFallbackSaves(null);
      setSelectedValue("");
      setError(null);
      setFilterText("");
      setShowZeroMatches(false);
      setExpandedShipDesigns(new Set());
      setExpandedCategoryGroups(new Set());
      lastExplicitSaveRef.current = null;
      lastFailedParamsRef.current = null;
      void executeScan(registryId ? { registry_id: registryId } : {});
      return;
    }

    if (registryChanged) {
      // Preserve known save list if switching from single-mod to playset view before clearing data.
      const existingSaves = dataRef.current?.available_saves;
      if (existingSaves && existingSaves.length > 0) {
        setFallbackSaves(existingSaves);
      }
      setData(null);
      setError(null);
      setFilterText("");
      setShowZeroMatches(false);
      setExpandedShipDesigns(new Set());
      setExpandedCategoryGroups(new Set());
      const params: ScanParams = {};
      if (lastExplicitSaveRef.current) {
        params.campaign_dir = lastExplicitSaveRef.current.campaign_dir;
        params.save_filename = lastExplicitSaveRef.current.save_filename;
      }
      if (registryId) {
        params.registry_id = registryId;
      }
      void executeScan(params);
    }
  }, [open, registryId, executeScan]);

  const availableSaves = useMemo(() => {
    if (data && data.available_saves.length > 0) return data.available_saves;
    return fallbackSaves ?? [];
  }, [data, fallbackSaves]);

  const activeSaveOption = useMemo(() => {
    if (selectedValue) {
      const found = availableSaves.find((s) => saveKey(s) === selectedValue);
      if (found) return found;
    }
    return data?.selected_save ?? null;
  }, [availableSaves, data?.selected_save, selectedValue]);

  const trimmedQuery = filterText.trim().toLowerCase();

  const filteredMods = useMemo(() => {
    if (!data) return [];
    if (registryId !== null) {
      return data.mods;
    }
    return data.mods.filter((mod) => {
      if (!showZeroMatches && !hasAnyMatch(mod)) return false;
      return modMatchesQuery(mod, trimmedQuery);
    });
  }, [data, registryId, showZeroMatches, trimmedQuery]);

  if (!open) return null;

  const handleSelectSave = (nextValue: string) => {
    const parsed = parseSaveKey(nextValue);
    if (!parsed) return;
    setSelectedValue(nextValue);
    lastExplicitSaveRef.current = parsed;
    const params: ScanParams = {
      campaign_dir: parsed.campaign_dir,
      save_filename: parsed.save_filename,
    };
    if (registryId) {
      params.registry_id = registryId;
    }
    void executeScan(params, Boolean(data?.selected_save));
  };

  const handleRetry = () => {
    const params =
      lastFailedParamsRef.current ??
      (lastExplicitSaveRef.current
        ? {
            ...lastExplicitSaveRef.current,
            ...(registryId ? { registry_id: registryId } : {}),
          }
        : registryId
          ? { registry_id: registryId }
          : {});
    void executeScan(params, Boolean(data?.selected_save));
  };

  const toggleShipDesigns = (modRegistryId: string) => {
    setExpandedShipDesigns((prev) => {
      const next = new Set(prev);
      if (next.has(modRegistryId)) {
        next.delete(modRegistryId);
      } else {
        next.add(modRegistryId);
      }
      return next;
    });
  };

  const expandCategoryGroup = (groupKey: string) => {
    setExpandedCategoryGroups((prev) => {
      const next = new Set(prev);
      next.add(groupKey);
      return next;
    });
  };

  const caveatText = data?.caveat || FALLBACK_CAVEAT;
  const isSwitchError = Boolean(error && data?.selected_save);

  return (
    <ModalShell
      ariaLabel="Save-Game Content Check"
      onClose={onClose}
      backdropClassName="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
      panelClassName="flex max-h-[88vh] w-full max-w-4xl flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl"
    >
      {/* Header */}
      <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
        <div className="flex items-center gap-2">
          <FileSearch className="h-4 w-4 text-cyan-400" />
          <h2 className="text-sm font-semibold text-slate-100">Save-Game Content Check</h2>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close Save-Game Content Check modal"
          className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Body */}
      <div className="flex-1 space-y-3 overflow-y-auto p-5">
        {/* Save Selector */}
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-950/60 px-3.5 py-2.5">
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
            <label
              htmlFor="save-content-select"
              className="shrink-0 text-xs font-medium text-slate-300"
            >
              Save file
            </label>
            <select
              id="save-content-select"
              aria-label="Save file"
              value={selectedValue}
              disabled={loading || availableSaves.length === 0}
              onChange={(e) => handleSelectSave(e.target.value)}
              className="min-w-[220px] flex-1 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none disabled:opacity-50"
            >
              {availableSaves.length === 0 ? (
                <option value="">No saves available</option>
              ) : (
                availableSaves.map((s) => {
                  const key = saveKey(s);
                  return (
                    <option key={key} value={key}>
                      {formatSaveOptionLabel(s)}
                    </option>
                  );
                })
              )}
            </select>
            {activeSaveOption?.linked_to_playset && (
              <span className="shrink-0 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold text-emerald-200">
                Linked
              </span>
            )}
          </div>

          {!loading && data && data.selected_save && (
            <div className="flex items-center gap-2 text-[11px] text-slate-400">
              <span>{data.token_count.toLocaleString()} tokens</span>
              <span className="text-slate-700">·</span>
              <span>{data.scan_ms} ms</span>
              {data.cache_hit && (
                <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                  cached
                </span>
              )}
            </div>
          )}
        </div>

        {/* Always-visible guardrail banner */}
        <div
          role="note"
          className="flex items-start gap-2.5 rounded-lg border border-amber-500/35 bg-amber-950/30 px-3.5 py-2.5 text-xs text-amber-100"
        >
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
          <p className="leading-relaxed">{caveatText}</p>
        </div>

        {/* Error banner */}
        {error && (
          <div
            role="alert"
            className="flex items-center justify-between gap-3 rounded-lg border border-rose-500/40 bg-rose-950/50 p-3 text-xs text-rose-200"
          >
            <div className="flex items-start gap-2">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
              <span>
                {isSwitchError
                  ? `Could not scan selected save (${error}). Showing results from the previous save.`
                  : error}
              </span>
            </div>
            <button
              type="button"
              onClick={handleRetry}
              disabled={loading}
              className="shrink-0 rounded border border-rose-400/40 bg-rose-900/50 px-2.5 py-1 text-[11px] font-semibold text-rose-100 hover:bg-rose-900 disabled:opacity-50"
            >
              Try again
            </button>
          </div>
        )}

        {/* Loading state — never show another save's mods while scanning */}
        {loading && (
          <div className="flex items-center justify-center gap-2.5 rounded-lg border border-slate-800 bg-slate-950/50 py-12 text-xs text-slate-300">
            <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
            <span>Scanning save gamestate…</span>
          </div>
        )}

        {/* Warnings list */}
        {!loading && data && data.warnings.length > 0 && (
          <div className="space-y-1 rounded-lg border border-amber-500/40 bg-amber-950/35 p-3 text-xs text-amber-200">
            <div className="flex items-center gap-1.5 font-semibold text-amber-300">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
              Save check warnings
            </div>
            <ul className="list-disc space-y-0.5 pl-5 text-[11px]">
              {data.warnings.map((w, idx) => (
                <li key={idx}>{w}</li>
              ))}
            </ul>
          </div>
        )}

        {/* Single-mod banner or Playset controls */}
        {!loading && data && data.selected_save !== null && (
          <>
            {registryId !== null ? (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/40 px-3.5 py-2 text-xs">
                <span className="text-slate-300">
                  Scoped to selected mod{" "}
                  <code className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[11px] text-slate-200">
                    {data.mods[0]?.name ?? registryId}
                  </code>
                </span>
                <button
                  type="button"
                  onClick={onClearRegistryFilter}
                  className="rounded-md border border-cyan-500/40 bg-cyan-500/15 px-2.5 py-1 text-[11px] font-semibold text-cyan-200 hover:bg-cyan-500/25"
                >
                  Show all mods in playset
                </button>
              </div>
            ) : (
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="relative min-w-[220px] flex-1">
                  <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
                  <input
                    type="text"
                    value={filterText}
                    onChange={(e) => setFilterText(e.target.value)}
                    placeholder="Filter by mod name or object ID…"
                    aria-label="Filter by mod name or object ID"
                    className="w-full rounded-md border border-slate-700 bg-slate-950/80 py-1.5 pl-8 pr-3 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
                  />
                </div>
                <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-slate-300 select-none">
                  <input
                    type="checkbox"
                    checked={showZeroMatches}
                    onChange={(e) => setShowZeroMatches(e.target.checked)}
                    className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-900 text-cyan-500 focus:ring-cyan-500/50"
                  />
                  Show mods with 0 matches
                </label>
              </div>
            )}
          </>
        )}

        {/* Empty save state */}
        {!loading && !error && data && data.selected_save === null && (
          <div className="rounded-lg border border-slate-800 bg-slate-950/60 px-4 py-10 text-center text-xs text-slate-400">
            No Stellaris save files were found to scan.
          </div>
        )}

        {/* Mod results */}
        {!loading && data && data.selected_save !== null && (
          <>
            {filteredMods.length === 0 ? (
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 px-4 py-8 text-center text-xs text-slate-400">
                {registryId !== null
                  ? "No matching mod data found for this mod in the active playset."
                  : data.mods.length === 0
                    ? "No enabled non-patch mods in the active playset to check."
                    : trimmedQuery
                      ? "No mods or matched object IDs match your filter."
                      : "No enabled mods matched checked object categories in this save. Use \"Show mods with 0 matches\" to view all checked mods."}
              </div>
            ) : (
              <div className="space-y-2.5">
                {filteredMods.map((mod) => {
                  const shipExpanded = expandedShipDesigns.has(mod.registry_id);
                  const noMatches = !hasAnyMatch(mod);
                  return (
                    <div
                      key={mod.registry_id}
                      className="space-y-2.5 rounded-lg border border-slate-800 bg-slate-950/60 p-3.5"
                    >
                      {/* Card header */}
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-xs font-semibold text-slate-100">{mod.name}</span>
                          <span
                            className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                              mod.primary_match_count > 0
                                ? "border-amber-500/40 bg-amber-500/15 text-amber-200"
                                : "border-slate-700 bg-slate-800/80 text-slate-400"
                            }`}
                          >
                            {mod.primary_match_count} primary
                          </span>
                          {mod.shared_match_count > 0 && (
                            <span className="rounded-full border border-slate-700 bg-slate-800/70 px-2 py-0.5 text-[10px] font-medium text-slate-300">
                              {mod.shared_match_count} shared
                            </span>
                          )}
                          {mod.ship_design_match_count > 0 && (
                            <span className="rounded-full border border-slate-700 bg-slate-800/70 px-2 py-0.5 text-[10px] font-medium text-slate-300">
                              {mod.ship_design_match_count} ship designs
                            </span>
                          )}
                        </div>
                        <span className="text-[11px] text-slate-500">
                          {mod.checked_id_count} checked IDs
                          {mod.unchecked_id_count > 0
                            ? ` · ${mod.unchecked_id_count} unchecked`
                            : ""}
                        </span>
                      </div>

                      {noMatches && (
                        <p className="text-[11px] text-slate-400">
                          0 matches found in checked object categories.
                        </p>
                      )}

                      {/* Primary categories */}
                      {mod.primary_categories.length > 0 && (
                        <div className="space-y-2">
                          {mod.primary_categories.map((group) => (
                            <div key={group.category} className="space-y-1">
                              <div className="text-[11px] font-medium text-slate-300">
                                {group.label}{" "}
                                <span className="text-slate-500">({group.matches.length})</span>
                              </div>
                              <MatchChipsList
                                groupKey={`${mod.registry_id}:primary:${group.category}`}
                                matches={group.matches}
                                showAlsoDefinedBy={false}
                                forceShowAll={Boolean(trimmedQuery)}
                                expandedGroups={expandedCategoryGroups}
                                onExpandGroup={expandCategoryGroup}
                              />
                            </div>
                          ))}
                        </div>
                      )}

                      {/* Shared categories ("Also defined by other mods") */}
                      {mod.shared_categories.length > 0 && (
                        <div className="space-y-2 rounded-md border border-slate-800/90 bg-slate-900/50 p-2.5">
                          <div className="text-[11px] font-semibold text-slate-300">
                            Also defined by other mods ({mod.shared_match_count})
                          </div>
                          {mod.shared_categories.map((group) => (
                            <div key={group.category} className="space-y-1">
                              <div className="text-[11px] font-medium text-slate-400">
                                {group.label}{" "}
                                <span className="text-slate-500">({group.matches.length})</span>
                              </div>
                              <MatchChipsList
                                groupKey={`${mod.registry_id}:shared:${group.category}`}
                                matches={group.matches}
                                showAlsoDefinedBy
                                forceShowAll={Boolean(trimmedQuery)}
                                expandedGroups={expandedCategoryGroups}
                                onExpandGroup={expandCategoryGroup}
                              />
                            </div>
                          ))}
                        </div>
                      )}

                      {/* Ship designs (collapsed by default) */}
                      {mod.ship_design_categories.length > 0 && (
                        <div className="rounded-md border border-slate-800/90 bg-slate-900/40">
                          <button
                            type="button"
                            aria-expanded={shipExpanded}
                            onClick={() => toggleShipDesigns(mod.registry_id)}
                            className="flex w-full items-center gap-1.5 px-2.5 py-1.5 text-left text-[11px] font-medium text-slate-300 hover:bg-slate-800/50"
                          >
                            {shipExpanded ? (
                              <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
                            ) : (
                              <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
                            )}
                            <span>Ship designs ({mod.ship_design_match_count})</span>
                          </button>
                          {shipExpanded && (
                            <div className="space-y-2 border-t border-slate-800/80 p-2.5">
                              {mod.ship_design_categories.map((group) => (
                                <div key={group.category} className="space-y-1">
                                  <div className="text-[11px] font-medium text-slate-400">
                                    {group.label}{" "}
                                    <span className="text-slate-500">
                                      ({group.matches.length})
                                    </span>
                                  </div>
                                  <MatchChipsList
                                    groupKey={`${mod.registry_id}:ship:${group.category}`}
                                    matches={group.matches}
                                    showAlsoDefinedBy
                                    forceShowAll={Boolean(trimmedQuery)}
                                    expandedGroups={expandedCategoryGroups}
                                    onExpandGroup={expandCategoryGroup}
                                  />
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </>
        )}
      </div>
    </ModalShell>
  );
}
