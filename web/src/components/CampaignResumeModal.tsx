import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  History,
  Loader2,
  Play,
  RotateCcw,
  ShieldAlert,
  X,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  CampaignSaveSummaryDto,
  LinkMoveDto,
  ParadoxStatus,
  RestoreCampaignResponse,
  ResumeCampaignResponse,
} from "../api/types";
import { appendLinkMovesSummary } from "../utils/modRecords";
import { ModalShell } from "./ModalShell";

interface CampaignResumeModalProps {
  open: boolean;
  paradoxStatus: ParadoxStatus | null;
  onClose: () => void;
  onChanged: () => Promise<void>;
  onToast: (kind: "ok" | "err", text: string) => void;
}

function campaignKey(c: CampaignSaveSummaryDto): string {
  return `${c.campaign_dir}::${c.save_filename}`;
}

function asLinkMoves(raw: Record<string, unknown>[] | undefined): LinkMoveDto[] | undefined {
  if (!raw || raw.length === 0) return undefined;
  return raw as unknown as LinkMoveDto[];
}

function formatMatchBadge(c: CampaignSaveSummaryDto): string {
  if (c.match_kind === "recorded_playset" || c.match_kind === "exact_playset_match") {
    return `Playset: ${c.matched_playset_name ?? c.matched_playset_slug ?? "Matched"}`;
  }
  if (c.match_kind === "recorded_order") {
    return `Saved order → ${c.target_playset_name ?? "Campaign playset"}`;
  }
  return `From save (${c.mod_count} mods) → ${c.target_playset_name ?? "Campaign playset"}`;
}

function formatDiffSummary(c: CampaignSaveSummaryDto): string {
  const { added_count, removed_count, reordered } = c.diff_vs_current;
  const parts: string[] = [];
  if (added_count > 0) parts.push(`+${added_count}`);
  if (removed_count > 0) parts.push(`-${removed_count}`);
  if (reordered) parts.push("reordered");
  return parts.length > 0 ? parts.join(" · ") : "Differs";
}

function appendWarnings(
  parts: string[],
  res: RestoreCampaignResponse,
): void {
  if (res.probably_renamed.length > 0) {
    parts.push(`${res.probably_renamed.length} probably renamed`);
  }
  if (res.missing_mod_names.length > 0) {
    parts.push(`${res.missing_mod_names.length} missing`);
  }
  const extraWarnings = [...(res.warnings ?? []), ...(res.link_warnings ?? [])].filter(Boolean);
  if (extraWarnings.length > 0) {
    parts.push(extraWarnings.join(" | "));
  }
}

function buildRestoreMessage(res: RestoreCampaignResponse): string {
  const base = `Restored playset "${res.active_playset_name}".`;
  const details: string[] = [];
  appendWarnings(details, res);
  const full = details.length > 0 ? `${base} (${details.join("; ")})` : base;
  return appendLinkMovesSummary(full, asLinkMoves(res.link_moves));
}

function buildResumeMessage(
  empireName: string,
  res: ResumeCampaignResponse,
): string {
  const base = `Launched "${empireName}" with playset "${res.active_playset_name}".`;
  const details: string[] = [];
  appendWarnings(details, res);
  if (res.skipped_unregistered_mods && res.skipped_unregistered_mods.length > 0) {
    details.push(`unregistered in launcher: ${res.skipped_unregistered_mods.join(", ")}`);
  }
  const full = details.length > 0 ? `${base} (${details.join("; ")})` : base;
  return appendLinkMovesSummary(full, asLinkMoves(res.link_moves));
}

function buildConfirmPrompt(c: CampaignSaveSummaryDto): string | null {
  const issues: string[] = [];
  if (c.mod_count === 0) {
    issues.push("This save lists 0 mods (will launch vanilla / empty playset).");
  }
  if (c.missing_mod_names.length > 0) {
    issues.push(
      `Missing (uninstalled) mods (${c.missing_mod_names.length}): ${c.missing_mod_names.join(", ")}.`,
    );
  }
  if (c.ambiguous_mod_names.length > 0) {
    issues.push(
      `Ambiguous mod matches (${c.ambiguous_mod_names.length}): ${c.ambiguous_mod_names.join(", ")}.`,
    );
  }
  if (issues.length === 0) return null;
  return [
    `Restore & Launch "${c.empire_name}" (${c.in_game_date}) with warnings?`,
    "",
    ...issues.map((line) => `• ${line}`),
    "",
    "Continue anyway?",
  ].join("\n");
}

export function CampaignResumeModal({
  open,
  paradoxStatus,
  onClose,
  onChanged,
  onToast,
}: CampaignResumeModalProps) {
  const [campaigns, setCampaigns] = useState<CampaignSaveSummaryDto[]>([]);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [inFlight, setInFlight] = useState<"restore" | "resume" | null>(null);
  const reqSeqRef = useRef(0);

  const reload = useCallback(async () => {
    const seq = ++reqSeqRef.current;
    setLoading(true);
    setFetchError(null);
    try {
      const res = await api.listCampaignSaves(8);
      if (seq !== reqSeqRef.current) return;
      setCampaigns(res.campaigns);
      setWarnings(res.warnings ?? []);
      setSelectedKey((prev) => {
        if (prev && res.campaigns.some((c) => campaignKey(c) === prev)) {
          return prev;
        }
        return res.campaigns.length > 0 ? campaignKey(res.campaigns[0]) : null;
      });
    } catch (err) {
      if (seq !== reqSeqRef.current) return;
      setFetchError(
        err instanceof ApiError ? err.detail : "Failed to load recent campaigns.",
      );
    } finally {
      if (seq === reqSeqRef.current) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    setActionError(null);
    void reload();
  }, [open, reload]);

  if (!open) return null;

  const selected =
    campaigns.find((c) => campaignKey(c) === selectedKey) ?? null;
  const blockedApply = Boolean(paradoxStatus?.blocked_apply);

  const handleListKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (campaigns.length === 0) return;
    const currentIndex = campaigns.findIndex((c) => campaignKey(c) === selectedKey);
    let next: number;
    if (e.key === "ArrowDown") {
      next = currentIndex < campaigns.length - 1 ? currentIndex + 1 : 0;
    } else if (e.key === "ArrowUp") {
      next = currentIndex > 0 ? currentIndex - 1 : campaigns.length - 1;
    } else {
      return;
    }
    e.preventDefault();
    setSelectedKey(campaignKey(campaigns[next]));
    e.currentTarget.querySelectorAll<HTMLElement>('[role="option"]')[next]?.focus();
  };

  const handleRestore = async () => {
    if (!selected || inFlight !== null) return;
    setInFlight("restore");
    setActionError(null);
    let succeeded = false;
    let message = "";
    try {
      const res = await api.restoreCampaignSave(
        selected.campaign_dir,
        selected.save_filename,
      );
      succeeded = true;
      message = buildRestoreMessage(res);
    } catch (err) {
      setActionError(
        err instanceof ApiError ? err.detail : "Failed to restore campaign playset.",
      );
      await reload();
    } finally {
      await onChanged();
      setInFlight(null);
    }
    if (succeeded) {
      onToast("ok", message);
      onClose();
    }
  };

  const handleResume = async () => {
    if (!selected || blockedApply || inFlight !== null) return;
    const confirmText = buildConfirmPrompt(selected);
    if (confirmText && !window.confirm(confirmText)) {
      return;
    }
    setInFlight("resume");
    setActionError(null);
    try {
      const res = await api.resumeCampaignSave(
        selected.campaign_dir,
        selected.save_filename,
      );
      await onChanged();
      onClose();
      onToast("ok", buildResumeMessage(selected.empire_name, res));
    } catch (err) {
      await onChanged();
      await reload();
      setActionError(
        err instanceof ApiError ? err.detail : "Failed to restore & launch campaign.",
      );
    } finally {
      setInFlight(null);
    }
  };

  const hasSelectedWarnings =
    selected !== null &&
    (selected.probably_renamed.length > 0 ||
      selected.missing_mod_names.length > 0 ||
      selected.ambiguous_mod_names.length > 0);

  return (
    <ModalShell
      ariaLabel="Resume Campaign"
      onClose={onClose}
      closeDisabled={inFlight !== null}
      backdropClassName="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
      panelClassName="flex max-h-[85vh] w-full max-w-2xl flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl"
    >
      {/* Header */}
      <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
        <div className="flex items-center gap-2">
          <History className="h-4 w-4 text-cyan-400" />
          <h2 className="text-sm font-semibold text-slate-100">Resume Campaign</h2>
        </div>
        <button
          type="button"
          onClick={onClose}
          disabled={inFlight !== null}
          aria-label="Close Resume Campaign modal"
          className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-50"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Body */}
      <div className="flex-1 space-y-3 overflow-y-auto p-5">
        {fetchError && (
          <div className="flex items-center justify-between gap-3 rounded-lg border border-rose-500/40 bg-rose-950/50 p-3 text-xs text-rose-200">
            <div className="flex items-start gap-2">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
              <span>{fetchError}</span>
            </div>
            <button
              type="button"
              onClick={() => void reload()}
              disabled={loading || inFlight !== null}
              className="shrink-0 rounded border border-rose-400/40 bg-rose-900/50 px-2.5 py-1 text-[11px] font-semibold text-rose-100 hover:bg-rose-900 disabled:opacity-50"
            >
              Retry
            </button>
          </div>
        )}

        {actionError && (
          <div className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-950/50 p-3 text-xs text-rose-200">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
            <span>{actionError}</span>
          </div>
        )}

        {warnings.length > 0 && (
          <div className="space-y-1 rounded-lg border border-amber-500/40 bg-amber-950/35 p-3 text-xs text-amber-200">
            <div className="flex items-center gap-1.5 font-semibold text-amber-300">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
              Save scan warnings
            </div>
            <ul className="list-disc space-y-0.5 pl-5 text-[11px]">
              {warnings.map((w, idx) => (
                <li key={idx}>{w}</li>
              ))}
            </ul>
          </div>
        )}

        {blockedApply && (
          <div className="flex items-start gap-2 rounded-lg border border-rose-500/35 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
            <span>
              <strong>Restore &amp; Launch is locked</strong> while Stellaris or Paradox Launcher is
              running. You can still <strong>Restore Playset</strong> inside Codex.
            </span>
          </div>
        )}

        {loading && campaigns.length === 0 ? (
          <div className="flex items-center justify-center gap-2 py-10 text-xs text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
            Scanning recent campaign saves...
          </div>
        ) : campaigns.length === 0 && !fetchError ? (
          <div className="rounded-lg border border-slate-800 bg-slate-950/60 px-4 py-8 text-center text-xs text-slate-400">
            No recent Stellaris campaign saves found.
          </div>
        ) : (
          <div
            role="listbox"
            aria-label="Recent campaigns"
            onKeyDown={handleListKeyDown}
            className="space-y-1.5"
          >
            {campaigns.map((c) => {
              const key = campaignKey(c);
              const isSelected = key === selectedKey;
              return (
                <button
                  key={key}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  disabled={inFlight !== null}
                  onClick={() => setSelectedKey(key)}
                  className={`w-full rounded-lg border px-3.5 py-2.5 text-left transition focus:outline-none focus:ring-2 focus:ring-cyan-500/60 disabled:opacity-60 ${
                    isSelected
                      ? "border-cyan-400/70 bg-cyan-950/35 ring-1 ring-cyan-500/30"
                      : "border-slate-800 bg-slate-950/70 hover:border-slate-700 hover:bg-slate-900/90"
                  }`}
                >
                  {/* Primary line */}
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-semibold text-slate-100">
                        {c.empire_name}
                      </span>
                      <span className="font-mono text-[11px] text-slate-400">
                        {c.in_game_date}
                      </span>
                      {c.is_continue_target && (
                        <span className="rounded-full border border-cyan-500/40 bg-cyan-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-cyan-200">
                          Continue
                        </span>
                      )}
                      {c.ironman && (
                        <span className="rounded-full border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-200">
                          Ironman
                        </span>
                      )}
                    </div>

                    {c.diff_vs_current.matches_current ? (
                      <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-200">
                        <CheckCircle2 className="h-3 w-3" />
                        Matches current
                      </span>
                    ) : (
                      <span className="rounded-full border border-amber-500/35 bg-amber-500/10 px-2 py-0.5 font-mono text-[10px] font-medium text-amber-200">
                        {formatDiffSummary(c)}
                      </span>
                    )}
                  </div>

                  {/* Secondary line */}
                  <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
                    <span>{new Date(c.mtime_epoch * 1000).toLocaleString()}</span>
                    <span className="text-slate-700">·</span>
                    <span
                      className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
                        c.version_mismatch
                          ? "border border-amber-500/40 bg-amber-500/15 text-amber-200"
                          : "bg-slate-800/80 text-slate-300"
                      }`}
                    >
                      v{c.game_version}
                    </span>
                    <span className="text-slate-700">·</span>
                    <span className="rounded bg-slate-800/70 px-1.5 py-0.5 text-[10px] text-slate-300">
                      {formatMatchBadge(c)}
                    </span>
                  </div>
                </button>
              );
            })}
          </div>
        )}

        {/* Selected-campaign warnings */}
        {selected && hasSelectedWarnings && (
          <div className="space-y-2 rounded-lg border border-amber-500/35 bg-amber-950/30 p-3 text-xs text-amber-100">
            {selected.probably_renamed.length > 0 && (
              <div>
                <div className="font-semibold text-amber-300">
                  Probably renamed ({selected.probably_renamed.length})
                </div>
                <ul className="mt-0.5 list-disc space-y-0.5 pl-5 text-[11px] text-amber-200/90">
                  {selected.probably_renamed.map((r) => (
                    <li key={`${r.registry_id}-${r.save_name}`}>
                      &ldquo;{r.save_name}&rdquo; &rarr; &ldquo;{r.matched_name}&rdquo; (probably
                      renamed)
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {selected.missing_mod_names.length > 0 && (
              <div>
                <div className="font-semibold text-rose-300">
                  Missing / uninstalled ({selected.missing_mod_names.length})
                </div>
                <ul className="mt-0.5 list-disc space-y-0.5 pl-5 text-[11px] text-rose-200/90">
                  {selected.missing_mod_names.map((name) => (
                    <li key={name}>{name}</li>
                  ))}
                </ul>
              </div>
            )}

            {selected.ambiguous_mod_names.length > 0 && (
              <div>
                <div className="font-semibold text-amber-300">
                  Ambiguous matches ({selected.ambiguous_mod_names.length})
                </div>
                <ul className="mt-0.5 list-disc space-y-0.5 pl-5 text-[11px] text-amber-200/90">
                  {selected.ambiguous_mod_names.map((name) => (
                    <li key={name}>{name}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Footer */}
      <div className="flex items-center justify-end gap-2 border-t border-slate-800 px-5 py-3.5">
        <button
          type="button"
          onClick={() => void handleRestore()}
          disabled={!selected || inFlight !== null}
          className="inline-flex h-8 items-center gap-1.5 rounded-md border border-slate-600 bg-slate-800 px-3 text-xs font-medium text-slate-100 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {inFlight === "restore" ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <RotateCcw className="h-3.5 w-3.5" />
          )}
          Restore Playset
        </button>

        <button
          type="button"
          onClick={() => void handleResume()}
          disabled={!selected || blockedApply || inFlight !== null}
          title={
            blockedApply
              ? "Disabled while Stellaris or Paradox Launcher is running"
              : "Restore playset, apply to Paradox Launcher, and launch Stellaris"
          }
          className={`inline-flex h-8 items-center gap-1.5 rounded-md px-3.5 text-xs font-semibold transition ${
            blockedApply
              ? "cursor-not-allowed border border-rose-500/30 bg-rose-950/40 text-rose-300/60"
              : "border border-emerald-500/40 bg-emerald-600/90 text-white hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50"
          }`}
        >
          {inFlight === "resume" ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Play className="h-3.5 w-3.5" />
          )}
          Restore &amp; Launch
        </button>
      </div>
    </ModalShell>
  );
}
