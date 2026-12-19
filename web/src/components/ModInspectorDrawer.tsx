import { useEffect, useState } from "react";
import { ModalShell } from "./ModalShell";
import {
  AlertTriangle,
  ExternalLink,
  FolderArchive,
  FolderOpen,
  Globe,
  Swords,
  X,
} from "lucide-react";
import { api } from "../api/client";
import type { ModDetail, ModSummary, VersionStatus } from "../api/types";
import {
  openSteamWorkshopInClient,
  resolveSteamWorkshopId,
  steamClientWorkshopUrl,
  steamWebWorkshopUrl,
} from "../utils/steamUrl";

interface ModInspectorDrawerProps {
  registryId: string | null;
  fallbackMod: ModSummary | null;
  onClose: () => void;
  onViewConflicts: (registryId: string) => void;
  onNotify?: (kind: "ok" | "err", text: string) => void;
}

function versionBadgeClasses(status: VersionStatus): { label: string; cls: string } {
  switch (status) {
    case "compatible":
      return {
        label: "Compatible",
        cls: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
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

function formatEpoch(ts: number | string | null | undefined): string {
  if (ts === null || ts === undefined || ts === "") return "—";
  const num = Number(ts);
  if (!Number.isFinite(num) || num <= 0) return String(ts);
  return new Date(num * 1000).toLocaleString();
}

export function ModInspectorDrawer({
  registryId,
  fallbackMod,
  onClose,
  onViewConflicts,
  onNotify,
}: ModInspectorDrawerProps) {
  const [detail, setDetail] = useState<ModDetail | null>(fallbackMod);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!registryId) {
      setDetail(null);
      return;
    }
    setDetail(fallbackMod);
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
  }, [registryId, fallbackMod]);

  if (!registryId) return null;

  const mod = detail ?? fallbackMod;
  const workshopId = resolveSteamWorkshopId(registryId, mod);
  const vBadge = mod ? versionBadgeClasses(mod.version_status) : null;

  return (
    <ModalShell
      ariaLabel={mod?.name ?? registryId}
      variant="drawer"
      onClose={onClose}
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
            onClick={onClose}
            className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-5 overflow-y-auto p-5 text-xs">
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
                    onClick={(e) => {
                      e.preventDefault();
                      void openSteamWorkshopInClient(workshopId, (detail) =>
                        onNotify?.("err", detail),
                      );
                    }}
                    onAuxClick={(e) => {
                      if (e.button === 1) {
                        e.preventDefault();
                        void openSteamWorkshopInClient(workshopId, (detail) =>
                          onNotify?.("err", detail),
                        );
                      }
                    }}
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
                    className={`rounded-full border px-2.5 py-0.5 font-medium ${vBadge.cls}`}
                  >
                    {vBadge.label}
                    {mod.supported_version ? ` (${mod.supported_version})` : ""}
                  </span>
                )}
                {mod.is_outdated && (
                  <span className="rounded-full border border-amber-500/40 bg-amber-500/15 px-2.5 py-0.5 font-medium text-amber-300">
                    Stale Download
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

              {/* Action bar */}
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => onViewConflicts(mod.registry_id)}
                  className="inline-flex items-center gap-1.5 rounded-md bg-cyan-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500"
                >
                  <Swords className="h-3.5 w-3.5" />
                  View Mod Conflicts ({mod.win_count + mod.loss_count})
                </button>
                {workshopId && (
                  <>
                    <a
                      href={steamClientWorkshopUrl(workshopId)}
                      onClick={(e) => {
                        e.preventDefault();
                        void openSteamWorkshopInClient(workshopId, (detail) =>
                          onNotify?.("err", detail),
                        );
                      }}
                      onAuxClick={(e) => {
                        if (e.button === 1) {
                          e.preventDefault();
                          void openSteamWorkshopInClient(workshopId, (detail) =>
                            onNotify?.("err", detail),
                          );
                        }
                      }}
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
                  <dt className="text-slate-400">Conflicts</dt>
                  <dd className="text-slate-200">
                    <span className="text-emerald-400">{mod.win_count} wins</span>
                    {" / "}
                    <span className="text-rose-400">{mod.loss_count} overridden</span>
                  </dd>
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
              {mod.replace_path.length > 0 && (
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
                    <dd className="text-slate-200">
                      {formatEpoch(mod.steam.time_updated)}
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
    </ModalShell>
  );
}
