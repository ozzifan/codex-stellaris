import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import {
  AlertTriangle,
  Archive,
  Copy,
  Download,
  History,
  Loader2,
  Lock,
  Play,
  Plus,
  Power,
  RefreshCw,
  RotateCw,
  ShieldAlert,
  Trash2,
  Unlock,
  Upload,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  FinalizeDryRunResponse,
  FinalizeProgressDto,
  ParadoxStatus,
  PlaysetDetail,
  PlaysetSummary,
  StatusResponse,
  VersionInfoResponse,
} from "../api/types";
import type { UiMode } from "../App";
import { conflictCounts } from "../utils/conflictCounts";
import { countPinnedMods } from "../utils/frozenRefs";
import { BackupsModal, formatBytes } from "./BackupsModal";
import { ModalShell } from "./ModalShell";

const PARADOX_IDLE: ParadoxStatus = {
  stellaris_running: false,
  launcher_running: false,
  blocked_apply: false,
};

interface TopBarProps {
  status: StatusResponse | null;
  paradoxStatus?: ParadoxStatus;
  playsets: PlaysetSummary[];
  activeSlug: string | null;
  activePlayset?: PlaysetDetail | null;
  busyAction: string | null;
  uiMode?: UiMode | null;
  modeChromeReady?: boolean;
  onSetUiMode?: (mode: UiMode) => void;
  onSelectPlayset: (slug: string) => void;
  /** Resolves to an error message when no playset was created, else null. */
  onCreatePlayset: (name: string, cloneFrom?: string) => Promise<string | null>;
  onDeletePlayset: (slug: string) => Promise<void>;
  onExportPlayset: (slug: string) => Promise<void>;
  onReindex: (full: boolean) => Promise<void>;
  onApplyToParadox: (slug: string) => Promise<void>;
  onLaunch: (mode: "steam" | "direct", force?: boolean) => Promise<void>;
  onFinalizePlayset?: (slug: string) => Promise<void>;
  onUnfinalizePlayset?: (slug: string, setLive: boolean) => Promise<void>;
  onFrozenModsChanged?: () => void;
  onOpenResume?: () => void;
  onSetTargetVersion?: (targetVersion: string | null) => Promise<void>;
  onApplyUpdate?: () => Promise<void>;
  onRestart?: () => Promise<void>;
  onShutdown?: () => Promise<void>;
}

export function TopBar({
  status,
  paradoxStatus = PARADOX_IDLE,
  playsets,
  activeSlug,
  activePlayset = null,
  busyAction,
  uiMode,
  modeChromeReady,
  onSetUiMode,
  onSelectPlayset,
  onCreatePlayset,
  onDeletePlayset,
  onExportPlayset,
  onReindex,
  onApplyToParadox,
  onLaunch,
  onFinalizePlayset,
  onUnfinalizePlayset,
  onFrozenModsChanged,
  onOpenResume,
  onSetTargetVersion,
  onApplyUpdate,
  onRestart,
  onShutdown,
}: TopBarProps) {
  const resolved = modeChromeReady !== false && uiMode !== null && uiMode !== undefined;
  const simpleMode = resolved && uiMode === "simple";
  const showToggle = resolved && Boolean(onSetUiMode);
  const pendingResolution = modeChromeReady === false || uiMode === null;
  const [showCreateDialog, setShowCreateDialog] = useState(false);
  const [createMode, setCreateMode] = useState<"new" | "clone">("new");
  const [newPlaysetName, setNewPlaysetName] = useState("");
  const [createError, setCreateError] = useState<string | null>(null);
  const [launchMenuOpen, setLaunchMenuOpen] = useState(false);
  const [updateLauncherConfirmOpen, setUpdateLauncherConfirmOpen] = useState(false);
  const [versionMenuOpen, setVersionMenuOpen] = useState(false);
  const [powerMenuOpen, setPowerMenuOpen] = useState(false);
  const [backupsOpen, setBackupsOpen] = useState(false);
  const [finalizeDialogOpen, setFinalizeDialogOpen] = useState(false);
  const [unfinalizeDialogOpen, setUnfinalizeDialogOpen] = useState(false);
  const [unfinalizeSetLive, setUnfinalizeSetLive] = useState(true);
  const pinnedCount = countPinnedMods(activePlayset?.items);
  const [finalizePreview, setFinalizePreview] = useState<FinalizeDryRunResponse | null>(null);
  const [finalizePreviewLoading, setFinalizePreviewLoading] = useState(false);
  const [finalizePreviewError, setFinalizePreviewError] = useState<string | null>(null);
  const [finalizeProgress, setFinalizeProgress] = useState<FinalizeProgressDto | null>(null);
  const [customVersionInput, setCustomVersionInput] = useState("");
  const [versionInfo, setVersionInfo] = useState<VersionInfoResponse | null>(null);
  const [versionLoading, setVersionLoading] = useState(false);
  const [versionError, setVersionError] = useState<string | null>(null);
  const [checkingUpdates, setCheckingUpdates] = useState(false);
  const [updateCheckError, setUpdateCheckError] = useState<string | null>(null);

  useEffect(() => {
    if (!powerMenuOpen) return;
    let cancelled = false;
    setVersionLoading(true);
    setVersionError(null);
    void api
      .getSystemVersion()
      .then((info) => {
        if (!cancelled) setVersionInfo(info);
      })
      .catch((err) => {
        if (!cancelled) {
          setVersionError(err instanceof ApiError ? err.detail : "Failed to load version info.");
        }
      })
      .finally(() => {
        if (!cancelled) setVersionLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [powerMenuOpen]);

  const handleCheckUpdates = async () => {
    if (checkingUpdates) return;
    setCheckingUpdates(true);
    setUpdateCheckError(null);
    try {
      const check = await api.checkSystemUpdates();
      setVersionInfo((prev) => (prev ? { ...prev, last_update_check: check } : prev));
    } catch (err) {
      setUpdateCheckError(err instanceof ApiError ? err.detail : "Failed to check for updates.");
    } finally {
      setCheckingUpdates(false);
    }
  };

  useEffect(() => {
    if (!launchMenuOpen && !versionMenuOpen && !powerMenuOpen) return;
    const onMouseDown = (e: MouseEvent) => {
      const inside = (e.target as Element).closest<HTMLElement>("[data-menu]")?.dataset.menu;
      if (inside !== "launch") setLaunchMenuOpen(false);
      if (inside !== "version") setVersionMenuOpen(false);
      if (inside !== "power") setPowerMenuOpen(false);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // Focus would be lost with the menu: give it back to the button that opened it.
      document.activeElement?.closest("[data-menu]")?.querySelector("button")?.focus();
      setLaunchMenuOpen(false);
      setVersionMenuOpen(false);
      setPowerMenuOpen(false);
    };
    document.addEventListener("mousedown", onMouseDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [launchMenuOpen, versionMenuOpen, powerMenuOpen]);

  const handleOpenCreate = (mode: "new" | "clone") => {
    setCreateMode(mode);
    const active = playsets.find((p) => p.slug === activeSlug);
    setNewPlaysetName(mode === "clone" && active ? `${active.name} (Copy)` : "");
    setCreateError(null);
    setShowCreateDialog(true);
  };

  const handleCreateSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = newPlaysetName.trim();
    if (!trimmed || busyAction !== null) return;
    setCreateError(null);
    const error = await onCreatePlayset(
      trimmed,
      createMode === "clone" && activeSlug ? activeSlug : undefined,
    );
    if (error) {
      setCreateError(error);
      return;
    }
    setShowCreateDialog(false);
    setNewPlaysetName("");
  };

  const applyDisabled =
    !activeSlug || paradoxStatus.blocked_apply || busyAction !== null;

  const isFinalized = activePlayset?.finalized === true;
  const finalizedTooltip = [
    activePlayset?.finalized_at ? `Finalized at ${activePlayset.finalized_at}` : "Finalized playset",
    activePlayset?.finalized_game_version
      ? `Stellaris ${activePlayset.finalized_game_version}`
      : null,
  ]
    .filter(Boolean)
    .join(" · ");

  useEffect(() => {
    if (!finalizeDialogOpen || !activeSlug) return;
    let cancelled = false;
    setFinalizePreview(null);
    setFinalizePreviewError(null);
    setFinalizePreviewLoading(true);
    void api
      .previewFinalizePlayset(activeSlug)
      .then((res) => {
        if (!cancelled) setFinalizePreview(res);
      })
      .catch((err) => {
        if (!cancelled) {
          setFinalizePreviewError(
            err instanceof ApiError ? err.detail : "Could not preview finalize changes.",
          );
        }
      })
      .finally(() => {
        if (!cancelled) setFinalizePreviewLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [finalizeDialogOpen, activeSlug]);

  useEffect(() => {
    if (busyAction !== "finalize" || !finalizeDialogOpen) {
      setFinalizeProgress(null);
      return;
    }
    let cancelled = false;
    let inFlight = false;
    const poll = () => {
      if (inFlight || cancelled) return;
      inFlight = true;
      void api
        .getFinalizeProgress()
        .then((res) => {
          if (!cancelled) setFinalizeProgress(res);
        })
        .catch(() => {
          // Ignore poll errors silently and keep the last displayed progress.
        })
        .finally(() => {
          inFlight = false;
        });
    };
    poll();
    const timer = window.setInterval(poll, 500);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [busyAction, finalizeDialogOpen]);

  const { unreviewed: unreviewedConflicts, title: conflictsTitle } = conflictCounts(status);

  return (
    <header className="border-b border-slate-800/90 bg-slate-900/95 backdrop-blur">
      <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-3 px-4 py-3">
        {/* Brand + Playset Switcher */}
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-cyan-500/15 ring-1 ring-cyan-400/30">
              <span className="text-sm font-bold tracking-wider text-cyan-300">SC</span>
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-sm font-semibold tracking-wide text-slate-100">
                  Codex: Stellaris
                </h1>
                {status?.game_version && (
                  <div className="relative" data-menu="version">
                    <button
                      type="button"
                      title={
                        status.target_game_version
                          ? `Target game version override active (installed: v${status.installed_game_version?.version ?? "unknown"})`
                          : "Target game version (Auto: installed Stellaris). Click to aim for another version."
                      }
                      disabled={busyAction !== null}
                      aria-expanded={versionMenuOpen}
                      onClick={() => {
                        setCustomVersionInput(status.target_game_version ?? "");
                        setVersionMenuOpen((v) => !v);
                      }}
                      className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-mono text-[11px] ring-1 transition disabled:opacity-50 ${
                        status.target_game_version
                          ? "bg-amber-500/15 text-amber-200 ring-amber-500/50 hover:bg-amber-500/25"
                          : "bg-slate-800 text-cyan-300 ring-slate-700 hover:bg-slate-700"
                      }`}
                    >
                      <span>
                        {status.target_game_version
                          ? `Target: v${status.target_game_version}`
                          : `v${status.game_version.version}`}
                      </span>
                    </button>

                    {versionMenuOpen && (
                      <div className="absolute left-0 z-30 mt-1.5 w-64 rounded-lg border border-slate-700 bg-slate-900 p-2.5 shadow-xl">
                        <div className="mb-2 flex items-center justify-between">
                          <span className="text-[11px] font-semibold text-slate-200">
                            Target Game Version
                          </span>
                          {status.installed_game_version && (
                            <span className="font-mono text-[10px] text-slate-400">
                              Installed: {status.installed_game_version.mods_compatibility_version}
                            </span>
                          )}
                        </div>

                        <button
                          type="button"
                          onClick={() => {
                            setVersionMenuOpen(false);
                            if (onSetTargetVersion) void onSetTargetVersion(null);
                          }}
                          className={`mb-2 flex w-full items-center justify-between rounded px-2 py-1 text-left text-[11px] transition ${
                            !status.target_game_version
                              ? "bg-cyan-500/15 font-semibold text-cyan-200 ring-1 ring-cyan-500/40"
                              : "bg-slate-800/70 text-slate-300 hover:bg-slate-800"
                          }`}
                        >
                          <span>Auto (Installed)</span>
                          <span className="font-mono text-[10px] text-slate-400">
                            {status.installed_game_version?.mods_compatibility_version ?? "auto"}
                          </span>
                        </button>

                        {(status.available_target_versions?.length ?? 0) > 0 && (
                          <div className="mb-2 flex flex-wrap gap-1">
                            {status.available_target_versions?.slice(0, 10).map((ver) => {
                              const active = status.target_game_version === ver;
                              return (
                                <button
                                  key={ver}
                                  type="button"
                                  onClick={() => {
                                    setVersionMenuOpen(false);
                                    if (onSetTargetVersion) void onSetTargetVersion(ver);
                                  }}
                                  className={`rounded px-2 py-0.5 font-mono text-[11px] transition ${
                                    active
                                      ? "bg-amber-500/20 font-semibold text-amber-200 ring-1 ring-amber-500/50"
                                      : "border border-slate-700 bg-slate-950 text-slate-300 hover:border-cyan-500/50 hover:text-cyan-200"
                                  }`}
                                >
                                  {ver}
                                </button>
                              );
                            })}
                          </div>
                        )}

                        <form
                          onSubmit={(e) => {
                            e.preventDefault();
                            const trimmed = customVersionInput.trim();
                            setVersionMenuOpen(false);
                            if (onSetTargetVersion) {
                              void onSetTargetVersion(trimmed || null);
                            }
                          }}
                          className="flex items-center gap-1.5 border-t border-slate-800 pt-2"
                        >
                          <input
                            type="text"
                            value={customVersionInput}
                            onChange={(e) => setCustomVersionInput(e.target.value)}
                            placeholder="e.g. 4.6 or 4.5.4"
                            aria-label="Custom Target Version"
                            className="h-7 min-w-0 flex-1 rounded border border-slate-700 bg-slate-950 px-2 font-mono text-[11px] text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
                          />
                          <button
                            type="submit"
                            className="h-7 rounded bg-cyan-600 px-2.5 text-[11px] font-semibold text-white hover:bg-cyan-500"
                          >
                            Apply
                          </button>
                        </form>
                      </div>
                    )}
                  </div>
                )}
              </div>
              {!pendingResolution && (
                <p className="text-[11px] text-slate-400">
                  {simpleMode ? "Load Order Manager" : "VFS Load Order & Conflict Analyzer"}
                </p>
              )}
            </div>
          </div>

          <div className="h-6 w-px bg-slate-800" />

          {/* Playset selector + actions */}
          <div className="flex items-center gap-1.5">
            <select
              aria-label="Active Playset"
              value={activeSlug ?? ""}
              onChange={(e) => {
                if (e.target.value) onSelectPlayset(e.target.value);
              }}
              disabled={playsets.length === 0 || busyAction !== null}
              className="h-8 rounded-md border border-slate-700 bg-slate-950 px-2.5 text-xs font-medium text-slate-100 focus:border-cyan-500 focus:outline-none"
            >
              {playsets.length === 0 ? (
                <option value="">No Playsets</option>
              ) : (
                playsets.map((ps) => (
                  <option key={ps.slug} value={ps.slug}>
                    {ps.name} ({ps.enabled_count}/{ps.mod_count})
                  </option>
                ))
              )}
            </select>

            <button
              type="button"
              title="New Playset"
              onClick={() => handleOpenCreate("new")}
              disabled={busyAction !== null}
              className="inline-flex h-8 items-center gap-1 rounded-md border border-slate-700 bg-slate-800/80 px-2 text-xs text-slate-200 hover:bg-slate-700 disabled:opacity-50"
            >
              <Plus className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">New</span>
            </button>

            <button
              type="button"
              title="Clone Active Playset"
              onClick={() => handleOpenCreate("clone")}
              disabled={!activeSlug || busyAction !== null}
              className="inline-flex h-8 items-center gap-1 rounded-md border border-slate-700 bg-slate-800/80 px-2 text-xs text-slate-200 hover:bg-slate-700 disabled:opacity-50"
            >
              <Copy className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Clone</span>
            </button>

            <button
              type="button"
              title="Export Active Playset as Paradox JSON"
              onClick={() => activeSlug && void onExportPlayset(activeSlug)}
              disabled={!activeSlug || busyAction !== null}
              className="inline-flex h-8 items-center gap-1 rounded-md border border-slate-700 bg-slate-800/80 px-2 text-xs text-slate-200 hover:bg-slate-700 disabled:opacity-50"
            >
              <Download className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Export</span>
            </button>

            <button
              type="button"
              title="Delete Active Playset"
              onClick={() => {
                if (!activeSlug) return;
                if (
                  window.confirm(
                    `Delete playset "${status?.active_playset_name ?? activeSlug}"?`,
                  )
                ) {
                  void onDeletePlayset(activeSlug);
                }
              }}
              disabled={!activeSlug || busyAction !== null}
              className="inline-flex h-8 items-center rounded-md border border-slate-700 bg-slate-800/80 px-2 text-xs text-rose-300 hover:border-rose-500/50 hover:bg-rose-950/50 disabled:opacity-50"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>

            {activeSlug && (onFinalizePlayset || onUnfinalizePlayset) && (
              isFinalized ? (
                <button
                  type="button"
                  title={finalizedTooltip}
                  disabled={busyAction !== null || !onUnfinalizePlayset}
                  onClick={() => {
                    setUnfinalizeSetLive(true);
                    setUnfinalizeDialogOpen(true);
                  }}
                  className="inline-flex h-8 items-center gap-1.5 rounded-full border border-emerald-500/45 bg-emerald-500/15 px-2.5 text-xs font-semibold text-emerald-300 transition hover:bg-emerald-500/25 disabled:opacity-50"
                >
                  <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                  <Lock className="h-3 w-3" />
                  Finalized
                </button>
              ) : (
                <button
                  type="button"
                  title="Snapshot enabled Workshop mods and Codex patches and lock this playset"
                  disabled={busyAction !== null || !onFinalizePlayset}
                  onClick={() => setFinalizeDialogOpen(true)}
                  className="inline-flex h-8 items-center gap-1.5 rounded-full border border-amber-500/40 bg-slate-900 px-2.5 text-xs font-medium text-amber-200 transition hover:border-amber-400/70 hover:bg-amber-500/15 disabled:opacity-50"
                >
                  <Unlock className="h-3 w-3" />
                  Finalize
                </button>
              )
            )}
          </div>
        </div>

        {/* Summary Pills */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1.5 rounded-full border border-slate-700/80 bg-slate-950/80 px-3 py-1 text-xs">
            <span className="text-slate-400">Active Mods</span>
            <span className="font-mono font-semibold text-cyan-300">
              {status?.active_mods ?? 0}
            </span>
          </div>
          {!pendingResolution && !simpleMode && (
            <>
              <div
                title={conflictsTitle}
                className="flex items-center gap-1.5 rounded-full border border-amber-500/30 bg-amber-500/10 px-3 py-1 text-xs"
              >
                <span className="text-amber-200/80">Mod Conflicts</span>
                <span className="font-mono font-semibold text-amber-300">
                  {unreviewedConflicts}
                </span>
              </div>
              <div className="flex items-center gap-1.5 rounded-full border border-indigo-500/30 bg-indigo-500/10 px-3 py-1 text-xs">
                <span className="text-indigo-200/80">Vanilla Overrides</span>
                <span className="font-mono font-semibold text-indigo-300">
                  {status?.vanilla_overrides ?? 0}
                </span>
              </div>
            </>
          )}
        </div>

        {/* Primary Action Buttons */}
        <div className="flex flex-wrap items-center gap-2">
          {showToggle && onSetUiMode && (
            <div
              role="group"
              aria-label="Interface mode"
              className="inline-flex h-8 items-center rounded-md border border-slate-700 bg-slate-950 p-0.5 text-xs"
            >
              <button
                type="button"
                aria-pressed={uiMode === "simple"}
                onClick={() => onSetUiMode("simple")}
                className={`rounded px-2.5 py-1 text-[11px] font-medium transition ${
                  uiMode === "simple"
                    ? "bg-cyan-600/25 text-cyan-200 ring-1 ring-cyan-500/40"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Simple
              </button>
              <button
                type="button"
                aria-pressed={uiMode === "advanced"}
                onClick={() => onSetUiMode("advanced")}
                className={`rounded px-2.5 py-1 text-[11px] font-medium transition ${
                  uiMode === "advanced"
                    ? "bg-cyan-600/25 text-cyan-200 ring-1 ring-cyan-500/40"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Advanced
              </button>
            </div>
          )}

          <button
            type="button"
            onClick={() => void onReindex(false)}
            disabled={busyAction !== null}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${busyAction === "reindex" ? "animate-spin text-cyan-400" : ""}`}
            />
            {pendingResolution ? "Refresh" : simpleMode ? "Refresh mods" : "Re-index"}
          </button>

          <button
            type="button"
            onClick={() => activeSlug && void onApplyToParadox(activeSlug)}
            disabled={applyDisabled}
            title={
              paradoxStatus.blocked_apply
                ? "Disabled while Stellaris or Paradox Launcher is running"
                : "Write active load order to dlc_load.json and launcher-v2.sqlite"
            }
            className={`relative inline-flex h-8 items-center gap-1.5 rounded-md px-3 text-xs font-semibold transition ${
              paradoxStatus.blocked_apply
                ? "cursor-not-allowed border border-rose-500/30 bg-rose-950/40 text-rose-300/60"
                : "border border-cyan-400/40 bg-cyan-600 text-white hover:bg-cyan-500 disabled:opacity-50"
            }`}
          >
            <Upload className="h-3.5 w-3.5" />
            Apply to Paradox
            {status?.has_unapplied_changes && !paradoxStatus.blocked_apply && (
              <span className="ml-1 inline-flex items-center gap-1 rounded-full bg-amber-400 px-1.5 py-0.2 text-[10px] font-bold text-slate-950">
                Unapplied
              </span>
            )}
          </button>

          {onOpenResume && (
            <button
              type="button"
              onClick={onOpenResume}
              disabled={busyAction !== null}
              title="Restore playset and resume a recent campaign"
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
            >
              <History className="h-3.5 w-3.5" />
              Resume
            </button>
          )}

          <div className="relative" data-menu="launch">
            <button
              type="button"
              aria-expanded={launchMenuOpen}
              onClick={() => setLaunchMenuOpen((prev) => !prev)}
              disabled={busyAction !== null}
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-emerald-500/40 bg-emerald-600/90 px-3 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" />
              Launch Stellaris
            </button>
            {launchMenuOpen && (
              <div
                onMouseLeave={() => setLaunchMenuOpen(false)}
                className="absolute right-0 z-30 mt-1 w-48 rounded-md border border-slate-700 bg-slate-900 py-1 shadow-xl"
              >
                <button
                  type="button"
                  onClick={() => {
                    setLaunchMenuOpen(false);
                    void onLaunch("direct");
                  }}
                  className="flex w-full items-center justify-between px-3 py-1.5 text-left text-xs text-slate-200 hover:bg-slate-800"
                >
                  <span>Direct Executable</span>
                  <span className="text-[10px] text-slate-400">EXE</span>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setLaunchMenuOpen(false);
                    if ((status?.last_apply_skipped_frozen?.length ?? 0) > 0) {
                      setUpdateLauncherConfirmOpen(true);
                    } else {
                      void onLaunch("steam");
                    }
                  }}
                  className="flex w-full items-center justify-between px-3 py-1.5 text-left text-xs text-slate-200 hover:bg-slate-800"
                >
                  <span>Update Launcher</span>
                  <span className="text-[10px] text-slate-400">Launcher</span>
                </button>
              </div>
            )}
          </div>

          {(onRestart || onShutdown) && (
            <div className="relative" data-menu="power">
              <button
                type="button"
                aria-label="Server power menu"
                aria-expanded={powerMenuOpen}
                title="Backups, restart or shut down Codex: Stellaris"
                onClick={() => setPowerMenuOpen((prev) => !prev)}
                disabled={busyAction !== null}
                className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-slate-700 bg-slate-800 text-slate-300 hover:bg-slate-700 hover:text-slate-100 disabled:opacity-50"
              >
                <Power className="h-3.5 w-3.5" />
              </button>
              {powerMenuOpen && (
                <div
                  role="menu"
                  aria-label="Server power menu"
                  className="absolute right-0 z-30 mt-1 w-64 rounded-md border border-slate-700 bg-slate-900 py-1 shadow-xl"
                >
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setPowerMenuOpen(false);
                      setBackupsOpen(true);
                    }}
                    className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs text-slate-200 hover:bg-slate-800"
                  >
                    <Archive className="h-3.5 w-3.5 text-cyan-300" />
                    <span>Backups…</span>
                  </button>
                  {onRestart && (
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setPowerMenuOpen(false);
                        void onRestart();
                      }}
                      className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs text-slate-200 hover:bg-slate-800"
                    >
                      <RotateCw className="h-3.5 w-3.5 text-cyan-300" />
                      <span>Restart Codex</span>
                    </button>
                  )}
                  {onShutdown && (
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setPowerMenuOpen(false);
                        void onShutdown();
                      }}
                      className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs text-rose-300 hover:bg-slate-800"
                    >
                      <Power className="h-3.5 w-3.5 text-rose-400" />
                      <span>Shut Down Codex</span>
                    </button>
                  )}

                  <div className="mt-1 border-t border-slate-800 px-3 py-2 text-[11px] text-slate-300">
                    {versionLoading && !versionInfo ? (
                      <p className="text-slate-400">Loading version…</p>
                    ) : versionError && !versionInfo ? (
                      <p className="text-rose-300">{versionError}</p>
                    ) : versionInfo ? (
                      <div className="space-y-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium text-slate-200">Codex: Stellaris</span>
                          <span className="font-mono text-cyan-300">v{versionInfo.version}</span>
                        </div>

                        <p className="text-[10px] text-slate-400">
                          {versionInfo.install_mode === "git" ? (
                            <>
                              {versionInfo.branch ?? "detached"} ·{" "}
                              <span className="font-mono">
                                {versionInfo.commit_sha ?? "unknown"}
                              </span>
                              {versionInfo.commits_since_tag &&
                              versionInfo.commits_since_tag > 0 ? (
                                <span> (+{versionInfo.commits_since_tag} commits)</span>
                              ) : null}
                              {versionInfo.dirty ? (
                                <span className="text-amber-300"> (dirty)</span>
                              ) : null}
                            </>
                          ) : versionInfo.install_mode === "windows-installer" ? (
                            <>
                              Windows installer
                              {versionInfo.commit_sha ? (
                                <>
                                  {" "}
                                  · <span className="font-mono">{versionInfo.commit_sha}</span>
                                </>
                              ) : null}
                            </>
                          ) : (
                            "Python package"
                          )}
                        </p>

                        {versionInfo.git_error && (
                          <p
                            className="text-[10px] text-amber-300"
                            title={versionInfo.git_error}
                          >
                            {versionInfo.git_error}
                          </p>
                        )}

                        {versionInfo.install_mode === "git" && versionInfo.restart_pending && (
                          <p className="text-[10px] font-medium text-amber-300">
                            Codex files changed since it started. Restart to use them.
                          </p>
                        )}

                        {versionError && (
                          <p className="text-[10px] text-rose-300">{versionError}</p>
                        )}

                        <div className="pt-0.5">
                          {checkingUpdates ? (
                            <button
                              type="button"
                              disabled
                              className="inline-flex w-full items-center justify-center gap-1.5 rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] font-medium text-slate-300 opacity-75"
                            >
                              <Loader2 className="h-3 w-3 animate-spin" />
                              <span>Checking…</span>
                            </button>
                          ) : updateCheckError ? (
                            <div className="space-y-1">
                              <p className="text-[10px] text-rose-300">{updateCheckError}</p>
                              <button
                                type="button"
                                onClick={() => void handleCheckUpdates()}
                                className="text-[11px] font-medium text-cyan-300 hover:text-cyan-200 hover:underline"
                              >
                                Retry
                              </button>
                            </div>
                          ) : !versionInfo.last_update_check ? (
                            <button
                              type="button"
                              onClick={() => void handleCheckUpdates()}
                              className="inline-flex w-full items-center justify-center rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700"
                            >
                              Check for updates
                            </button>
                          ) : !versionInfo.last_update_check.update_available ? (
                            <div className="flex items-center justify-between gap-2">
                              {versionInfo.restart_pending ? (
                                <span />
                              ) : (
                                <span className="font-medium text-emerald-300">Up to date</span>
                              )}
                              <button
                                type="button"
                                onClick={() => void handleCheckUpdates()}
                                className="text-[10px] text-slate-400 hover:text-slate-200 hover:underline"
                              >
                                Re-check
                              </button>
                            </div>
                          ) : versionInfo.install_mode === "git" ? (
                            <div className="space-y-1">
                              {versionInfo.last_update_check.can_apply_update && onApplyUpdate ? (
                                <button
                                  type="button"
                                  onClick={() => {
                                    setPowerMenuOpen(false);
                                    void onApplyUpdate();
                                  }}
                                  className="inline-flex w-full items-center justify-center rounded border border-cyan-500/40 bg-cyan-600/90 px-2 py-1 text-[11px] font-semibold text-white hover:bg-cyan-500"
                                >
                                  Update now ({versionInfo.last_update_check.behind_count} behind)
                                </button>
                              ) : (
                                <p className="text-[10px] text-amber-300">
                                  {versionInfo.last_update_check.behind_count} behind
                                  {versionInfo.last_update_check.blocked_reason
                                    ? ` — ${versionInfo.last_update_check.blocked_reason}`
                                    : ""}
                                </p>
                              )}
                              <div className="flex justify-end">
                                <button
                                  type="button"
                                  onClick={() => void handleCheckUpdates()}
                                  className="text-[10px] text-slate-400 hover:text-slate-200 hover:underline"
                                >
                                  Re-check
                                </button>
                              </div>
                            </div>
                          ) : (
                            <div className="flex items-center justify-between gap-2">
                              <a
                                href={
                                  versionInfo.last_update_check.release_url ||
                                  versionInfo.last_update_check.asset_url ||
                                  versionInfo.repo_url
                                }
                                target="_blank"
                                rel="noopener noreferrer"
                                className="font-medium text-amber-300 hover:text-amber-200 hover:underline"
                              >
                                Update available: v{versionInfo.last_update_check.latest_version} ↗
                              </a>
                              <button
                                type="button"
                                onClick={() => void handleCheckUpdates()}
                                className="shrink-0 text-[10px] text-slate-400 hover:text-slate-200 hover:underline"
                              >
                                Re-check
                              </button>
                            </div>
                          )}
                        </div>

                        <div className="border-t border-slate-800/80 pt-1.5">
                          <a
                            href={versionInfo.repo_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-[10px] text-slate-400 hover:text-cyan-300 hover:underline"
                          >
                            GitHub Repository ↗
                          </a>
                        </div>
                      </div>
                    ) : null}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Live Safety Banner when Stellaris or Paradox Launcher is running */}
      {paradoxStatus.blocked_apply && (
        <div className="border-t border-rose-500/40 bg-rose-950/70 px-4 py-2 text-xs text-rose-200">
          <div className="mx-auto flex max-w-[1600px] items-center gap-2">
            <ShieldAlert className="h-4 w-4 shrink-0 text-rose-400" />
            <span>
              <strong>Apply to Paradox is locked:</strong>{" "}
              {paradoxStatus.check_failed || (!paradoxStatus.stellaris_running && !paradoxStatus.launcher_running) ? (
                "Could not verify whether Stellaris or Paradox Launcher is running — writes are blocked for safety."
              ) : (
                <>
                  {paradoxStatus.stellaris_running && paradoxStatus.launcher_running
                    ? "Stellaris and Paradox Launcher are currently running."
                    : paradoxStatus.stellaris_running
                      ? "Stellaris (stellaris.exe) is currently running."
                      : "Paradox Launcher (dowser / Paradox Launcher.exe) is currently running."}{" "}
                  Close them before writing to <code>dlc_load.json</code> or{" "}
                  <code>launcher-v2.sqlite</code>.
                </>
              )}
            </span>
          </div>
        </div>
      )}

      {/* Unapplied changes subtle reminder when not blocked */}
      {!paradoxStatus.blocked_apply && status?.has_unapplied_changes && (
        <div className="border-t border-amber-500/30 bg-amber-950/30 px-4 py-1.5 text-xs text-amber-200/90">
          <div className="mx-auto flex max-w-[1600px] items-center gap-2">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-400" />
            <span>
              Your active Codex playset differs from Paradox Launcher&apos;s{" "}
              <code>dlc_load.json</code>. Click <strong>Apply to Paradox</strong> to sync.
            </span>
          </div>
        </div>
      )}

      {/* Game version drift warning banner */}
      {status?.game_version_drift_warning && (
        <div
          role="alert"
          className="border-t border-amber-500/40 bg-amber-950/40 px-4 py-1.5 text-xs text-amber-200"
        >
          <div className="mx-auto flex max-w-[1600px] flex-wrap items-center gap-2">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-400" />
            <span>
              {status.game_version_drift_warning}{" "}
              <span className="text-amber-300/90">
                To roll back: Steam → Library → Right-click Stellaris → Properties → Betas.
              </span>
            </span>
          </div>
        </div>
      )}

      {/* Frozen snapshot warnings banner */}
      {status?.frozen_snapshot_warnings && status.frozen_snapshot_warnings.length > 0 && (
        <div
          role="alert"
          className="border-t border-rose-500/40 bg-rose-950/40 px-4 py-1.5 text-xs text-rose-200"
        >
          <div className="mx-auto flex max-w-[1600px] items-start gap-2">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-400" />
            <span>
              <strong>Frozen snapshot warning:</strong>{" "}
              {status.frozen_snapshot_warnings.join(" ")}
            </span>
          </div>
        </div>
      )}

      {/* Create / Clone Playset Dialog */}
      {/* Portalled: the header's backdrop blur would otherwise pin a fixed overlay to the header. */}
      {showCreateDialog &&
        createPortal(
          <ModalShell
            ariaLabel={createMode === "clone" ? "Clone Active Playset" : "Create New Playset"}
            onClose={() => setShowCreateDialog(false)}
            backdropClassName="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm"
            panelClassName="w-full max-w-md rounded-xl border border-slate-700 bg-slate-900 p-5 shadow-2xl"
          >
          <form onSubmit={(e) => void handleCreateSubmit(e)}>
            <h2 className="text-sm font-semibold text-slate-100">
              {createMode === "clone" ? "Clone Active Playset" : "Create New Playset"}
            </h2>
            <p className="mt-1 text-xs text-slate-400">
              {createMode === "clone"
                ? "Creates an independent copy of the current load order and separators."
                : "Creates an empty playset ready for mods and separators."}
            </p>
            <input
              aria-label="Playset name"
              type="text"
              autoFocus
              value={newPlaysetName}
              onChange={(e) => setNewPlaysetName(e.target.value)}
              placeholder="Playset name..."
              className="mt-3 w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-cyan-500 focus:outline-none"
            />
            {createError && (
              <p role="alert" className="mt-2 text-xs text-rose-300">
                {createError}
              </p>
            )}
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowCreateDialog(false)}
                className="rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-700"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={!newPlaysetName.trim() || busyAction !== null}
                className="rounded-md bg-cyan-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
              >
                {createMode === "clone" ? "Clone Playset" : "Create Playset"}
              </button>
            </div>
          </form>
        </ModalShell>,
          document.body,
        )}
      {/* Finalize Playset Confirmation Dialog */}
      {/* Portalled: the header's backdrop blur would otherwise pin a fixed overlay to the header. */}
      {finalizeDialogOpen &&
        activeSlug &&
        createPortal(
          <ModalShell
            ariaLabel="Finalize Playset"
            onClose={() => setFinalizeDialogOpen(false)}
            closeDisabled={busyAction === "finalize"}
            backdropClassName="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm"
          panelClassName="w-full max-w-md rounded-xl border border-slate-700 bg-slate-900 p-5 shadow-2xl"
        >
          <h2 className="text-sm font-semibold text-slate-100">
            Finalize &ldquo;{activePlayset?.name ?? activeSlug}&rdquo;?
          </h2>
          <p className="mt-1 text-xs text-slate-400">
            Freezes enabled Workshop mods and Codex patches in the deduplicated frozen store and locks this playset against accidental edits.
          </p>

          <div className="mt-3 space-y-2 rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs">
            {finalizePreviewLoading ? (
              <div className="flex items-center gap-2 text-slate-400">
                <Loader2 className="h-3.5 w-3.5 animate-spin text-cyan-400" />
                <span>Checking enabled mods and patches…</span>
              </div>
            ) : finalizePreviewError ? (
              <p role="alert" className="text-rose-300">
                {finalizePreviewError}
              </p>
            ) : finalizePreview ? (
              <>
                <div className="flex justify-between gap-2 text-slate-200">
                  <span>{finalizePreview.mods_to_freeze} mods and patches to freeze</span>
                  <span className="font-mono text-slate-400">
                    ~{formatBytes(finalizePreview.estimated_bytes)}
                  </span>
                </div>
                <div className="text-slate-400">
                  {finalizePreview.already_frozen} already pinned
                </div>
                <div className="text-slate-400">
                  Installed game version:{" "}
                  <span className="font-mono text-slate-200">
                    {status?.installed_game_version?.raw_version ??
                      status?.installed_game_version?.version ??
                      status?.game_version?.raw_version ??
                      status?.game_version?.version ??
                      "Unknown"}
                  </span>
                </div>
                {finalizePreview.missing_mods.length > 0 && (
                  <div
                    role="alert"
                    className="mt-2 space-y-1 rounded border border-rose-500/40 bg-rose-950/40 p-2 text-rose-200"
                  >
                    <p className="font-semibold">
                      Cannot finalize — missing mod(s) or snapshot(s):
                    </p>
                    <ul className="list-disc pl-4 text-[11px]">
                      {finalizePreview.missing_mods.map((m) => (
                        <li key={m.registry_id}>
                          <span className="font-medium">{m.name}</span>: {m.reason}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </>
            ) : null}
          </div>

          {busyAction === "finalize" && (
            <div className="mt-3 space-y-1.5 rounded-lg border border-slate-800 bg-slate-950/70 p-3 text-xs">
              {finalizeProgress?.active && finalizeProgress.total_bytes > 0 ? (() => {
                const progressPct = Math.max(
                  0,
                  Math.min(
                    100,
                    Math.round(
                      (finalizeProgress.done_bytes / finalizeProgress.total_bytes) * 100,
                    ),
                  ),
                );
                return (
                  <>
                    <div className="flex items-center justify-between gap-2 text-slate-200">
                      <span>
                        Freezing {finalizeProgress.done_mods}/{finalizeProgress.total_mods} ·{" "}
                        {formatBytes(finalizeProgress.done_bytes)} /{" "}
                        {formatBytes(finalizeProgress.total_bytes)}
                      </span>
                      <span className="font-mono text-[11px] text-emerald-300">
                        {progressPct}%
                      </span>
                    </div>
                    <div
                      role="progressbar"
                      aria-valuemin={0}
                      aria-valuemax={100}
                      aria-valuenow={progressPct}
                      className="h-2 w-full overflow-hidden rounded-full bg-slate-800"
                    >
                      <div
                        className="h-full rounded-full bg-emerald-500 transition-all duration-200"
                        style={{ width: `${progressPct}%` }}
                      />
                    </div>
                    {finalizeProgress.current_mod && (
                      <p className="truncate font-mono text-[11px] text-slate-400">
                        {finalizeProgress.current_mod}
                      </p>
                    )}
                  </>
                );
              })() : (
                <>
                  <div className="text-slate-300">Preparing snapshot…</div>
                  <div
                    role="progressbar"
                    aria-label="Preparing snapshot"
                    className="h-2 w-full overflow-hidden rounded-full bg-slate-800"
                  >
                    <div className="h-full w-1/3 animate-pulse rounded-full bg-cyan-500/80" />
                  </div>
                </>
              )}
            </div>
          )}

          <div className="mt-4 flex justify-end gap-2">
            <button
              type="button"
              disabled={busyAction === "finalize"}
              onClick={() => setFinalizeDialogOpen(false)}
              className="rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-700 disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={
                finalizePreviewLoading ||
                Boolean(finalizePreviewError) ||
                !finalizePreview ||
                finalizePreview.missing_mods.length > 0 ||
                busyAction !== null
              }
              onClick={() => {
                if (!onFinalizePlayset) return;
                void onFinalizePlayset(activeSlug).finally(() => {
                  setFinalizeDialogOpen(false);
                });
              }}
              className="rounded-md bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
            >
              {busyAction === "finalize" ? "Finalizing…" : "Finalize Playset"}
            </button>
          </div>
        </ModalShell>,
          document.body,
        )}

      {/* Update Launcher Confirmation Dialog */}
      {/* Portalled: the header's backdrop blur would otherwise pin a fixed overlay to the header. */}
      {updateLauncherConfirmOpen &&
        createPortal(
          <ModalShell
            ariaLabel="Update Launcher"
            onClose={() => setUpdateLauncherConfirmOpen(false)}
            backdropClassName="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm"
          panelClassName="w-full max-w-md rounded-xl border border-slate-700 bg-slate-900 p-5 shadow-2xl"
        >
          <h2 className="text-sm font-semibold text-slate-100">Update Launcher</h2>
          <p className="mt-2 text-xs text-slate-300">
            Opens Paradox Launcher to register the new frozen mods. Close it without clicking Play,
            then click Apply to Paradox again.
          </p>
          <div className="mt-4 flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setUpdateLauncherConfirmOpen(false)}
              className="rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-700"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => {
                setUpdateLauncherConfirmOpen(false);
                void onLaunch("steam", true);
              }}
              className="rounded-md bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
            >
              Open Paradox Launcher
            </button>
          </div>
        </ModalShell>,
          document.body,
        )}

      {/* Un-finalize Playset Confirmation Dialog */}
      {/* Portalled for the same reason as Backups below. */}
      {unfinalizeDialogOpen &&
        activeSlug &&
        createPortal(
          <ModalShell
            ariaLabel="Un-finalize Playset"
            onClose={() => setUnfinalizeDialogOpen(false)}
            closeDisabled={busyAction === "finalize"}
            backdropClassName="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm"
            panelClassName="w-full max-w-md rounded-xl border border-slate-700 bg-slate-900 p-5 shadow-2xl"
          >
            <h2 className="text-sm font-semibold text-slate-100">
              Un-finalize &ldquo;{activePlayset?.name ?? activeSlug}&rdquo;?
            </h2>
            <p className="mt-2 text-xs text-slate-300">
              Unlocks editing for this playset (reordering, enabling/disabling, adding/removing mods, and changing frozen version pins). Frozen snapshots stay on disk.
            </p>
            {pinnedCount > 0 && (
              <label className="mt-3 flex items-start gap-2 text-xs text-slate-200">
                <input
                  type="checkbox"
                  checked={unfinalizeSetLive}
                  onChange={(e) => setUnfinalizeSetLive(e.target.checked)}
                  className="mt-0.5"
                />
                <span>
                  Also switch {pinnedCount} frozen {pinnedCount === 1 ? "mod or patch" : "mods and patches"} to Live
                  <span className="mt-0.5 block text-slate-400">
                    Uses the currently installed versions, including updates since the freeze. Clear this to keep the
                    frozen versions, for example for a small edit during a campaign.
                  </span>
                </span>
              </label>
            )}
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                disabled={busyAction === "finalize"}
                onClick={() => setUnfinalizeDialogOpen(false)}
                className="rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-700 disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => {
                  if (!onUnfinalizePlayset) return;
                  void onUnfinalizePlayset(activeSlug, pinnedCount > 0 && unfinalizeSetLive).finally(() => {
                    setUnfinalizeDialogOpen(false);
                  });
                }}
                className="rounded-md bg-amber-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-amber-500 disabled:opacity-50"
              >
                Un-finalize
              </button>
            </div>
          </ModalShell>,
          document.body,
        )}

      {/* Portalled: the header's backdrop blur would otherwise pin a fixed overlay to the header. */}
      {backupsOpen &&
        createPortal(
          <BackupsModal
            onClose={() => setBackupsOpen(false)}
            indexing={status?.indexing?.state === "indexing"}
            onFrozenModsChanged={onFrozenModsChanged}
          />,
          document.body,
        )}
    </header>
  );
}
