import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertCircle, CheckCircle2, Layers, Swords, X } from "lucide-react";
import { api, ApiError } from "./api/client";
import type {
  ModSummary,
  PlaysetDetail,
  PlaysetItemDto,
  PlaysetSummary,
  StatusResponse,
} from "./api/types";
import { ImportModal, type ImportMode } from "./components/ImportModal";
import { ModInspectorDrawer } from "./components/ModInspectorDrawer";
import { TopBar } from "./components/TopBar";
import { LoadOrderView } from "./views/LoadOrderView";

type ActiveTab = "load-order" | "conflicts";

export default function App() {
  const [activeTab, setActiveTab] = useState<ActiveTab>("load-order");
  const [conflictModFilter, setConflictModFilter] = useState<string | null>(null);

  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [playsets, setPlaysets] = useState<PlaysetSummary[]>([]);
  const [activePlayset, setActivePlayset] = useState<PlaysetDetail | null>(null);
  const [mods, setMods] = useState<ModSummary[]>([]);

  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [toast, setToast] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const [importOpen, setImportOpen] = useState(false);
  const [importMode, setImportMode] = useState<ImportMode>("paradox");
  const [inspectedModId, setInspectedModId] = useState<string | null>(null);

  const showToast = useCallback((kind: "ok" | "err", text: string) => {
    setToast({ kind, text });
  }, []);

  const refreshAll = useCallback(async () => {
    try {
      const [statusRes, listRes, modsRes] = await Promise.all([
        api.getStatus(),
        api.listPlaysets(),
        api.listMods(),
      ]);
      setStatus(statusRes);
      setPlaysets(listRes.playsets);
      setMods(modsRes.mods);

      if (listRes.active_slug) {
        const ps = await api.getPlayset(listRes.active_slug);
        setActivePlayset(ps);
      } else {
        setActivePlayset(null);
      }
    } catch (err) {
      const msg = err instanceof ApiError ? err.detail : "Failed to load Codex state.";
      showToast("err", msg);
    }
  }, [showToast]);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  const handleSelectPlayset = async (slug: string) => {
    setBusyAction("activate");
    try {
      await api.activatePlayset(slug);
      await refreshAll();
    } catch (err) {
      showToast("err", err instanceof ApiError ? err.detail : "Failed to switch playset.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleCreatePlayset = async (name: string, cloneFrom?: string) => {
    setBusyAction("create");
    try {
      const created = await api.createPlayset({ name, clone_from: cloneFrom });
      await api.activatePlayset(created.slug);
      await refreshAll();
      showToast("ok", `Created playset "${created.name}".`);
    } catch (err) {
      showToast("err", err instanceof ApiError ? err.detail : "Failed to create playset.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleDeletePlayset = async (slug: string) => {
    setBusyAction("delete");
    try {
      await api.deletePlayset(slug);
      await refreshAll();
      showToast("ok", "Playset deleted.");
    } catch (err) {
      showToast("err", err instanceof ApiError ? err.detail : "Failed to delete playset.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleExportPlayset = async (slug: string) => {
    setBusyAction("export");
    try {
      const res = await api.exportPlaysetJson(slug);
      const blob = new Blob([JSON.stringify(res.export, null, 2)], {
        type: "application/json",
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${slug}.json`;
      a.click();
      URL.revokeObjectURL(url);
      showToast(
        "ok",
        res.warnings.length > 0
          ? `Exported "${slug}.json" (${res.warnings.length} warning(s)).`
          : `Exported "${slug}.json".`,
      );
    } catch (err) {
      showToast("err", err instanceof ApiError ? err.detail : "Export failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleReindex = async (full: boolean) => {
    setBusyAction("reindex");
    try {
      await api.reindex(full);
      await refreshAll();
      showToast("ok", "WorldIndex refreshed.");
    } catch (err) {
      showToast("err", err instanceof ApiError ? err.detail : "Re-index failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleApplyToParadox = async (slug: string) => {
    setBusyAction("apply");
    try {
      const res = await api.applyPlayset(slug);
      await refreshAll();
      showToast(
        "ok",
        `Applied ${res.applied_mods ?? 0} enabled mod(s) to Paradox Launcher.`,
      );
    } catch (err) {
      showToast(
        "err",
        err instanceof ApiError ? err.detail : "Failed to apply playset to Paradox.",
      );
    } finally {
      setBusyAction(null);
    }
  };

  const handleLaunch = async (mode: "steam" | "direct") => {
    setBusyAction("launch");
    try {
      await api.launchStellaris(mode);
      showToast("ok", `Launched Stellaris (${mode}).`);
    } catch (err) {
      showToast("err", err instanceof ApiError ? err.detail : "Launch failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleUpdateItems = async (items: PlaysetItemDto[]) => {
    if (!activePlayset) return;
    // Optimistically update local order for snappy drag/toggle
    setActivePlayset({ ...activePlayset, items });
    try {
      await api.updatePlayset(activePlayset.slug, { items });
      await refreshAll();
    } catch (err) {
      showToast("err", err instanceof ApiError ? err.detail : "Failed to save load order.");
      await refreshAll();
    }
  };

  const handleRefreshSteam = async () => {
    setBusyAction("steam");
    try {
      const res = await api.refreshSteam();
      await refreshAll();
      showToast("ok", `Refreshed Steam metadata for ${res.refreshed_count} mod(s).`);
    } catch (err) {
      showToast("err", err instanceof ApiError ? err.detail : "Steam refresh failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const inspectedFallbackMod = useMemo(
    () => (inspectedModId ? mods.find((m) => m.registry_id === inspectedModId) ?? null : null),
    [mods, inspectedModId],
  );

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <TopBar
        status={status}
        playsets={playsets}
        activeSlug={status?.active_playset_slug ?? null}
        busyAction={busyAction}
        onSelectPlayset={(slug) => void handleSelectPlayset(slug)}
        onCreatePlayset={handleCreatePlayset}
        onDeletePlayset={handleDeletePlayset}
        onExportPlayset={handleExportPlayset}
        onReindex={handleReindex}
        onApplyToParadox={handleApplyToParadox}
        onLaunch={handleLaunch}
      />

      <main className="mx-auto max-w-[1600px] space-y-4 px-4 py-4">
        {/* Toast notification */}
        {toast && (
          <div
            className={`flex items-center justify-between gap-3 rounded-lg border px-4 py-2.5 text-xs ${
              toast.kind === "ok"
                ? "border-emerald-500/40 bg-emerald-950/50 text-emerald-200"
                : "border-rose-500/40 bg-rose-950/50 text-rose-200"
            }`}
          >
            <div className="flex items-center gap-2">
              {toast.kind === "ok" ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-400" />
              ) : (
                <AlertCircle className="h-4 w-4 text-rose-400" />
              )}
              <span>{toast.text}</span>
            </div>
            <button
              type="button"
              onClick={() => setToast(null)}
              className="rounded p-0.5 hover:bg-slate-800/70"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        {/* Navigation Tabs */}
        <div className="flex items-center justify-between border-b border-slate-800">
          <nav className="flex gap-1">
            <button
              type="button"
              onClick={() => setActiveTab("load-order")}
              className={`inline-flex items-center gap-2 border-b-2 px-4 py-2.5 text-xs font-semibold transition ${
                activeTab === "load-order"
                  ? "border-cyan-400 text-cyan-300"
                  : "border-transparent text-slate-400 hover:text-slate-200"
              }`}
            >
              <Layers className="h-3.5 w-3.5" />
              Load Order
            </button>

            <button
              type="button"
              onClick={() => setActiveTab("conflicts")}
              className={`inline-flex items-center gap-2 border-b-2 px-4 py-2.5 text-xs font-semibold transition ${
                activeTab === "conflicts"
                  ? "border-cyan-400 text-cyan-300"
                  : "border-transparent text-slate-400 hover:text-slate-200"
              }`}
            >
              <Swords className="h-3.5 w-3.5" />
              Conflicts &amp; Overrides
              {status && (
                <span className="rounded-full bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-amber-300">
                  {status.mod_conflicts}
                </span>
              )}
            </button>
          </nav>

          {status && (
            <div className="hidden text-[11px] text-slate-400 sm:block">
              Indexed{" "}
              <span className="font-mono text-slate-200">{status.file_count}</span> files /{" "}
              <span className="font-mono text-slate-200">{status.object_count}</span> objects
            </div>
          )}
        </div>

        {/* Active View */}
        {activeTab === "load-order" ? (
          <LoadOrderView
            playset={activePlayset}
            mods={mods}
            busyAction={busyAction}
            onUpdateItems={handleUpdateItems}
            onOpenImport={(mode) => {
              setImportMode(mode);
              setImportOpen(true);
            }}
            onRefreshSteam={handleRefreshSteam}
            onInspectMod={(regId) => setInspectedModId(regId)}
          />
        ) : (
          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-8 text-center">
            <Swords className="mx-auto h-8 w-8 text-cyan-400/70" />
            <h2 className="mt-3 text-sm font-semibold text-slate-100">
              Conflicts &amp; Overrides View
            </h2>
            <p className="mt-1 text-xs text-slate-400">
              {conflictModFilter
                ? `Filtered to mod: ${conflictModFilter}`
                : "Detailed conflict browser & provenance diff drawer will be mounted here."}
            </p>
            {conflictModFilter && (
              <button
                type="button"
                onClick={() => setConflictModFilter(null)}
                className="mt-3 rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-700"
              >
                Clear Mod Filter
              </button>
            )}
          </div>
        )}
      </main>

      <ImportModal
        open={importOpen}
        initialMode={importMode}
        onClose={() => setImportOpen(false)}
        onImported={async (msg) => {
          await refreshAll();
          showToast("ok", msg);
        }}
      />

      <ModInspectorDrawer
        registryId={inspectedModId}
        fallbackMod={inspectedFallbackMod}
        onClose={() => setInspectedModId(null)}
        onViewConflicts={(regId) => {
          setInspectedModId(null);
          setConflictModFilter(regId);
          setActiveTab("conflicts");
        }}
      />
    </div>
  );
}
