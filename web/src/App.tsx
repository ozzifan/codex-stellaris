import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  BookOpen,
  CheckCircle2,
  Layers,
  Loader2,
  Power,
  ShieldCheck,
  Swords,
  Wrench,
  X,
} from "lucide-react";
import { api, ApiError } from "./api/client";
import type {
  AutoDisabledPatchDto,
  BaselineReport,
  ConflictRecordDto,
  DisableModResult,
  FrozenModVersionDto,
  LauncherPlaysetMatch,
  ModRecordDto,
  ModRecordsResponse,
  ModSuggestionsBundleDto,
  ModSummary,
  ParadoxStatus,
  PatchSummary,
  PlaysetDetail,
  PlaysetItemDto,
  PlaysetSummary,
  StatusResponse,
  ToastAction,
} from "./api/types";
import { CampaignResumeModal } from "./components/CampaignResumeModal";
import { ConflictDiffDrawer } from "./components/ConflictDiffDrawer";
import {
  EntityInspectorDrawer,
  type InspectedCatalogTarget,
} from "./components/EntityInspectorDrawer";
import { ImportModal, type ImportMode } from "./components/ImportModal";
import { IndexingProgressCard } from "./components/IndexingProgressCard";
import { LauncherPlaysetDialog } from "./components/LauncherPlaysetDialog";
import { ModInspectorDrawer } from "./components/ModInspectorDrawer";
import { SaveContentCheckModal } from "./components/SaveContentCheckModal";
import { TopBar } from "./components/TopBar";
import { CatalogView } from "./views/CatalogView";
import { ConflictsView } from "./views/ConflictsView";
import { LoadOrderView } from "./views/LoadOrderView";
import { PatchBuilderView } from "./views/PatchBuilderView";
import { TechWhiteboardView } from "./views/TechWhiteboardView";
import { EMPTY_WHAT_IF, ValidateView, type ValidateSubTab } from "./views/ValidateView";
import { appendLinkMovesSummary, formatLinkMovesSummary } from "./utils/modRecords";
import { formatAutoDisabledPatchesWarning } from "./utils/autoDisable";
import { conflictCounts } from "./utils/conflictCounts";

type ActiveTab = "load-order" | "conflicts" | "patches" | "validate" | "catalog";

export type UiMode = "simple" | "advanced";

const UI_MODE_KEY = "codex.uiMode";

function readStoredUiMode(): UiMode | null {
  try {
    const raw = window.localStorage.getItem(UI_MODE_KEY);
    return raw === "simple" || raw === "advanced" ? raw : null;
  } catch {
    return null;
  }
}

function writeStoredUiMode(mode: UiMode): void {
  try {
    window.localStorage.setItem(UI_MODE_KEY, mode);
  } catch {
    // Storage can be unavailable (private mode).
  }
}

const TAB_LABELS: Record<ActiveTab, string> = {
  "load-order": "Load Order",
  conflicts: "Conflicts & Overrides",
  patches: "Patch Builder",
  validate: "Validate",
  catalog: "Catalog",
};


// The server keeps reporting its last automatic Workshop sync until it restarts,
// so remember which one was announced to avoid repeating the toast on every reload.
const ANNOUNCED_WORKSHOP_SYNC_KEY = "codex.announcedWorkshopSync";

function readAnnouncedWorkshopSync(): string | null {
  try {
    return window.localStorage.getItem(ANNOUNCED_WORKSHOP_SYNC_KEY);
  } catch {
    return null;
  }
}

function rememberAnnouncedWorkshopSync(syncedAt: string): void {
  try {
    window.localStorage.setItem(ANNOUNCED_WORKSHOP_SYNC_KEY, syncedAt);
  } catch {
    // Storage can be unavailable (private mode); the in-memory ref still prevents repeats.
  }
}

const CODEX_PATCH_ID_RE = /^mod\/codex_patch_[^/]+\.mod$/i;

const ANNOUNCED_AUTO_DISABLE_STORAGE_KEY = "codex.announcedAutoDisableAt";

function readAnnouncedAutoDisableAt(): string | null {
  try {
    return window.localStorage.getItem(ANNOUNCED_AUTO_DISABLE_STORAGE_KEY);
  } catch {
    return null;
  }
}

function rememberAnnouncedAutoDisableAt(ts: string): void {
  try {
    window.localStorage.setItem(ANNOUNCED_AUTO_DISABLE_STORAGE_KEY, ts);
  } catch {
    // Storage can be unavailable (private mode); the in-memory ref still prevents repeats.
  }
}

export default function App() {
  const isTechWhiteboard =
    typeof window !== "undefined" &&
    new URLSearchParams(window.location.search).get("view") === "tech-whiteboard";

  return (
    <ReadinessGate>
      {(onTriggerReindex, readyEpoch, onWaitForReindex) =>
        isTechWhiteboard ? (
          <TechWhiteboardView />
        ) : (
          <MainApp
            onTriggerReindex={onTriggerReindex}
            readyEpoch={readyEpoch}
            onWaitForReindex={onWaitForReindex}
          />
        )
      }
    </ReadinessGate>
  );
}

interface ReadinessGateProps {
  children: (
    onTriggerReindex: (full: boolean) => Promise<StatusResponse | null>,
    readyEpoch: number,
    onWaitForReindex: () => void,
  ) => ReactNode;
}

function ReadinessGate({ children }: ReadinessGateProps) {
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [reindexing, setReindexing] = useState(false);
  const [hasBeenReady, setHasBeenReady] = useState(false);
  const [readyEpoch, setReadyEpoch] = useState(0);
  const prevReadyRef = useRef(false);

  const indexingState = status?.indexing?.state;
  const shouldPoll =
    !fetchError &&
    (status === null || reindexing || indexingState === "indexing");

  useEffect(() => {
    if (!shouldPoll) return;
    let cancelled = false;

    const poll = async () => {
      try {
        const res = await api.getStatus();
        if (cancelled) return;
        setStatus(res);
        setFetchError(null);
        if (res.indexing?.state !== "indexing") {
          setReindexing(false);
        }
      } catch (err) {
        if (cancelled) return;
        setFetchError(
          err instanceof ApiError ? err.detail : "Failed to connect to Codex: Stellaris.",
        );
        setReindexing(false);
      }
    };

    void poll();
    const timer = window.setInterval(() => {
      void poll();
    }, 400);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [shouldPoll]);

  const handleRetry = useCallback(async () => {
    setRetrying(true);
    setFetchError(null);
    try {
      const res = await api.reindex(false, true);
      setStatus(res);
      if (res.indexing?.state === "indexing") {
        setReindexing(true);
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setReindexing(true);
      } else {
        setFetchError(
          err instanceof ApiError ? err.detail : "Failed to restart indexing.",
        );
      }
    } finally {
      setRetrying(false);
    }
  }, []);

  const handleTriggerReindex = useCallback(async (full: boolean) => {
    try {
      const res = await api.reindex(full, true);
      setStatus(res);
      setFetchError(null);
      if (res.indexing?.state === "indexing") {
        setReindexing(true);
      }
      return res;
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setReindexing(true);
        return null;
      }
      throw err;
    }
  }, []);

  const handleWaitForReindex = useCallback(() => {
    setFetchError(null);
    setReindexing(true);
  }, []);

  const isReady =
    status !== null &&
    !reindexing &&
    !fetchError &&
    indexingState !== "indexing" &&
    indexingState !== "error";

  useEffect(() => {
    if (isReady) {
      if (!prevReadyRef.current && hasBeenReady) {
        setReadyEpoch((n) => n + 1);
      }
      setHasBeenReady(true);
    }
    prevReadyRef.current = isReady;
  }, [isReady, hasBeenReady]);

  if (!isReady) {
    const progressCard = (
      <IndexingProgressCard
        progress={status?.indexing ?? null}
        errorMessage={fetchError}
        retrying={retrying}
        onRetry={() => void handleRetry()}
      />
    );
    if (hasBeenReady) {
      return (
        <>
          {children(handleTriggerReindex, readyEpoch, handleWaitForReindex)}
          <div className="fixed inset-0 z-50 bg-slate-950/85 backdrop-blur-xs">
            {progressCard}
          </div>
        </>
      );
    }
    return progressCard;
  }

  return <>{children(handleTriggerReindex, readyEpoch, handleWaitForReindex)}</>;
}

// The full text is remembered, so the notice returns when a different folder is involved.
const HIDDEN_DATA_NOTICE_KEY = "codex.hiddenDataNotices";

function readHiddenDataNotices(): string[] {
  try {
    const raw: unknown = JSON.parse(window.localStorage.getItem(HIDDEN_DATA_NOTICE_KEY) ?? "[]");
    return Array.isArray(raw) ? raw.filter((t): t is string => typeof t === "string") : [];
  } catch {
    return [];
  }
}

function hideDataNotice(text: string): void {
  try {
    const next = [...readHiddenDataNotices().filter((t) => t !== text), text];
    window.localStorage.setItem(HIDDEN_DATA_NOTICE_KEY, JSON.stringify(next));
  } catch {
    // Storage can be unavailable (private mode); the notice then returns on the next page load.
  }
}

interface Toast {
  kind: "ok" | "err" | "warn";
  text: string;
  action?: ToastAction;
  /** Stays until dismissed, like an error. */
  sticky?: boolean;
}

/** Errors stay until dismissed, and an Undo stays until a newer Undo replaces it. */
function addToast(toasts: Toast[], next: Toast): Toast[] {
  return [
    ...toasts.filter(
      (t) => t.text !== next.text && (t.kind === "err" || t.sticky || (t.action && !next.action)),
    ),
    next,
  ];
}

type RefreshResult =
  | { ok: true; baselineOk: boolean; status: StatusResponse }
  | { ok: false; error: string; baselineOk: false };

interface MainAppProps {
  onTriggerReindex: (full: boolean) => Promise<StatusResponse | null>;
  readyEpoch?: number;
  onWaitForReindex?: () => void;
}

function MainApp({ onTriggerReindex, readyEpoch = 0, onWaitForReindex }: MainAppProps) {
  const [activeTab, setActiveTab] = useState<ActiveTab>("load-order");
  const [returnTab, setReturnTab] = useState<ActiveTab | null>(null);
  const [validateSubTab, setValidateSubTab] = useState<ValidateSubTab>("baseline");
  const [whatIf, setWhatIf] = useState(EMPTY_WHAT_IF);
  const [conflictModFilter, setConflictModFilter] = useState<string | null>(null);
  const [uiMode, setUiMode] = useState<UiMode | null>(() => readStoredUiMode());
  const uiModeRef = useRef<UiMode | null>(uiMode);
  uiModeRef.current = uiMode;
  const [patchesLoadFailed, setPatchesLoadFailed] = useState(false);
  const [patchEditorDirty, setPatchEditorDirty] = useState(false);

  const modeChromeReady = uiMode !== null || patchesLoadFailed;
  const effectiveUiMode: UiMode | null = uiMode ?? (patchesLoadFailed ? "advanced" : null);
  const simpleMode = effectiveUiMode === "simple";

  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [paradoxStatus, setParadoxStatus] = useState<ParadoxStatus | null>(null);
  const [playsets, setPlaysets] = useState<PlaysetSummary[]>([]);
  const [activePlayset, setActivePlayset] = useState<PlaysetDetail | null>(null);
  const activePlaysetRef = useRef<PlaysetDetail | null>(activePlayset);
  activePlaysetRef.current = activePlayset;
  const pendingDisabledIdsRef = useRef<Set<string>>(new Set());
  const pendingEnableRef = useRef(false);
  const [mods, setMods] = useState<ModSummary[]>([]);
  const [modRecords, setModRecords] = useState<Record<string, ModRecordDto>>({});
  const modRecordsRef = useRef<Record<string, ModRecordDto>>({});
  modRecordsRef.current = modRecords;
  const [, setModRecordWarnings] = useState<string[]>([]);
  const lastWarnedRecordsKeyRef = useRef<string>("");
  const [modSuggestions, setModSuggestions] = useState<Record<string, ModSuggestionsBundleDto>>({});
  const suggestionsReqSeqRef = useRef(0);
  const [frozenVersions, setFrozenVersions] = useState<FrozenModVersionDto[]>([]);
  const [frozenModsLoaded, setFrozenModsLoaded] = useState(false);
  const frozenModsReqSeqRef = useRef(0);
  const lastReadyEpochRef = useRef(readyEpoch);
  const [syncReindexEpoch, setSyncReindexEpoch] = useState(0);
  const [patches, setPatches] = useState<PatchSummary[]>([]);
  const [baselineReport, setBaselineReport] = useState<BaselineReport | null>(null);
  const [baselineLoading, setBaselineLoading] = useState(false);
  const [baselineIncludeIgnored, setBaselineIncludeIgnored] = useState(false);
  const baselineIncludeIgnoredRef = useRef(false);
  const baselineReqSeqRef = useRef(0);
  const refreshSeqRef = useRef(0);
  const latestRefreshRef = useRef<Promise<RefreshResult> | null>(null);

  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const lastNotifiedWorkshopSyncRef = useRef<string | null>(null);
  const pendingAutoDisabledPatchIdsRef = useRef<Set<string>>(new Set());
  const trackedExternalPatchIdsRef = useRef<Set<string>>(new Set());
  const isTrackedPatchId = useCallback(
    (regId: string) =>
      CODEX_PATCH_ID_RE.test(regId) || trackedExternalPatchIdsRef.current.has(regId),
    [],
  );
  const lastNotifiedAutoDisableAtRef = useRef<string | null>(null);
  const serverConfirmedEnabledPatchIdsRef = useRef<Set<string>>(new Set());

  const [importOpen, setImportOpen] = useState(false);
  const [importMode, setImportMode] = useState<ImportMode>("paradox");
  const [resumeOpen, setResumeOpen] = useState(false);
  const [saveCheckOpen, setSaveCheckOpen] = useState(false);
  const [saveCheckRegistryId, setSaveCheckRegistryId] = useState<string | null>(null);
  const [launcherQuestion, setLauncherQuestion] = useState<{
    slug: string;
    matches: LauncherPlaysetMatch[];
  } | null>(null);
  const [powerState, setPowerState] = useState<
    "idle" | "updating" | "restarting" | "shutting_down" | "restart_timeout"
  >("idle");
  const restartingFromInstanceIdRef = useRef<string | null>(null);
  const updateOldCommitRef = useRef<string | null>(null);
  const [inspectedModId, setInspectedModId] = useState<string | null>(null);
  const [inspectedEntity, setInspectedEntity] = useState<InspectedCatalogTarget | null>(null);
  const [selectedConflict, setSelectedConflict] = useState<ConflictRecordDto | null>(null);
  const [conflictRefreshToken, setConflictRefreshToken] = useState(0);
  const [conflictActionToken, setConflictActionToken] = useState(0);

  const confirmLeaveActiveTab = useCallback(() => {
    if (activeTab === "patches" && patchEditorDirty) {
      return window.confirm("You have unsaved changes to this entry. Discard them?");
    }
    return true;
  }, [activeTab, patchEditorDirty]);

  const jumpToTab = useCallback(
    (target: ActiveTab): boolean => {
      if (activeTab !== target) {
        if (!confirmLeaveActiveTab()) return false;
        setReturnTab(activeTab);
        setActiveTab(target);
      }
      return true;
    },
    [activeTab, confirmLeaveActiveTab],
  );

  const returnToOriginTab = useCallback(() => {
    if (returnTab !== null) {
      if (!confirmLeaveActiveTab()) return;
      setActiveTab(returnTab);
      setReturnTab(null);
    }
  }, [returnTab, confirmLeaveActiveTab]);

  const handleSelectTab = useCallback(
    (tab: ActiveTab) => {
      if (tab !== activeTab) {
        if (!confirmLeaveActiveTab()) return;
        setActiveTab(tab);
        setReturnTab(null);
      }
    },
    [activeTab, confirmLeaveActiveTab],
  );

  const handleSetUiMode = useCallback(
    (next: UiMode) => {
      if (next === effectiveUiMode) return;
      if (next === "simple" && !confirmLeaveActiveTab()) return;
      uiModeRef.current = next;
      setUiMode(next);
      setPatchesLoadFailed(false);
      writeStoredUiMode(next);
      if (next === "simple") {
        setActiveTab("load-order");
        setReturnTab(null);
        setSelectedConflict(null);
        setInspectedEntity(null);
        setInspectedModId(null);
      }
    },
    [effectiveUiMode, confirmLeaveActiveTab],
  );

  const showToast = useCallback(
    (kind: "ok" | "err" | "warn", text: string, action?: ToastAction) => {
      setToasts((prev) => addToast(prev, { kind, text, action }));
    },
    [],
  );

  // Kind "err" because a warning is replaced by the next message.
  const shownPathWarningsRef = useRef<Set<string>>(new Set());
  const pathWarnings = status?.paths.errors.join("\n") ?? "";
  const unusedDataNotice = status?.paths.unused_data_notice ?? null;
  useEffect(() => {
    const currentErrors = pathWarnings ? pathWarnings.split("\n") : [];
    const nextShown = new Set<string>(currentErrors);
    for (const text of currentErrors) {
      if (shownPathWarningsRef.current.has(text)) continue;
      if (text !== unusedDataNotice) {
        showToast("err", text);
      } else if (!readHiddenDataNotices().includes(text)) {
        const action = { label: "Don't show again", onClick: () => hideDataNotice(text) };
        setToasts((prev) => addToast(prev, { kind: "warn", text, action, sticky: true }));
      }
    }
    shownPathWarningsRef.current = nextShown;
  }, [pathWarnings, unusedDataNotice, showToast]);

  const dismissToast = (toast: Toast) => setToasts((prev) => prev.filter((t) => t !== toast));

  const surfaceModRecordWarnings = useCallback(
    (warnings: string[]) => {
      setModRecordWarnings(warnings);
      const key = warnings.join("\n");
      if (!key) {
        lastWarnedRecordsKeyRef.current = "";
        return;
      }
      if (key === lastWarnedRecordsKeyRef.current) return;
      lastWarnedRecordsKeyRef.current = key;
      showToast("err", warnings.join(" | "));
    },
    [showToast],
  );

  const applyModRecordsSnapshot = useCallback(
    (res: ModRecordsResponse) => {
      modRecordsRef.current = res.records;
      setModRecords(res.records);
      surfaceModRecordWarnings(res.warnings);
    },
    [surfaceModRecordWarnings],
  );

  const fetchModSuggestions = useCallback(async () => {
    const seq = ++suggestionsReqSeqRef.current;
    try {
      const res = await api.getModSuggestions();
      if (seq !== suggestionsReqSeqRef.current) return;
      setModSuggestions(res.mods);
      if (res.warnings.length > 0) surfaceModRecordWarnings(res.warnings);
    } catch (err) {
      // Non-blocking: preserve previous modSuggestions on 503 or transient errors.
      console.warn("Failed to fetch Steam load-order suggestions:", err);
    }
  }, [surfaceModRecordWarnings]);

  const handleModRecordsChanged = useCallback(
    (res: ModRecordsResponse) => {
      applyModRecordsSnapshot(res);
      void fetchModSuggestions();
    },
    [applyModRecordsSnapshot, fetchModSuggestions],
  );

  const refreshBaseline = useCallback(async (includeIgnored?: boolean) => {
    const inc = includeIgnored ?? baselineIncludeIgnoredRef.current;
    const seq = ++baselineReqSeqRef.current;
    setBaselineLoading(true);
    try {
      const report = inc
        ? await api.fetchValidateBaseline(true)
        : await api.fetchValidateBaseline();
      if (seq === baselineReqSeqRef.current) {
        setBaselineReport(report);
      }
    } catch {
      // Keep previous baseline report if transient error occurs
    } finally {
      if (seq === baselineReqSeqRef.current) {
        setBaselineLoading(false);
      }
    }
  }, []);

  const handleToggleBaselineIncludeIgnored = useCallback(
    (next: boolean) => {
      baselineIncludeIgnoredRef.current = next;
      setBaselineIncludeIgnored(next);
      void refreshBaseline(next);
    },
    [refreshBaseline],
  );

  const refreshTriageStatus = useCallback(async () => {
    try {
      const statusRes = await api.getStatus();
      setStatus(statusRes);
    } catch {
      // Ignore transient status refresh error
    }
  }, []);

  const runRefresh = useCallback(
    async (): Promise<RefreshResult> => {
      const refreshSeq = ++refreshSeqRef.current;
      const baselineSeq = ++baselineReqSeqRef.current;
      try {
        const [
          statusRes,
          listRes,
          modsRes,
          patchesResult,
          baselineRes,
          recordsResult,
          externalPatchesResult,
        ] = await Promise.all([
          api.getStatus(),
          api.listPlaysets(),
          api.listMods(),
          api.listPatches().then(
            (data) => ({ ok: true as const, patches: data.patches }),
            (err) => ({
              ok: false as const,
              error: err instanceof ApiError ? err.detail : "Failed to load patches.",
            }),
          ),
          (baselineIncludeIgnoredRef.current
            ? api.fetchValidateBaseline(true)
            : api.fetchValidateBaseline()
          ).catch(() => null),
          api.getModRecords().then(
            (data) => ({ ok: true as const, data }),
            (err) => ({
              ok: false as const,
              detail: err instanceof ApiError ? err.detail : "unavailable",
            }),
          ),
          api.listExternalPatches().then(
            (data) => ({ ok: true as const, tracked: data.tracked }),
            () => ({ ok: false as const, tracked: [] as { registry_id: string }[] }),
          ),
        ]);
        const playsetResult = listRes.active_slug
          ? await api.getPlayset(listRes.active_slug).then(
              (playset) => ({ ok: true as const, playset }),
              (error: unknown) => ({ ok: false as const, error }),
            )
          : null;
        const baselineOk = baselineRes !== null;
        // A newer refresh owns the screen now; callers read the state, so wait for it.
        if (refreshSeq !== refreshSeqRef.current) return latestRefreshRef.current!;
        setStatus(statusRes);
        setPlaysets(listRes.playsets);
        setMods(modsRes.mods);
        if (patchesResult.ok) {
          setPatches(patchesResult.patches);
          setPatchesLoadFailed(false);
          if (uiModeRef.current === null) {
            const next: UiMode = patchesResult.patches.length > 0 ? "advanced" : "simple";
            uiModeRef.current = next;
            setUiMode(next);
            writeStoredUiMode(next);
          }
        } else {
          setPatchesLoadFailed(true);
          showToast("err", patchesResult.error);
        }
        if (recordsResult.ok) {
          applyModRecordsSnapshot(recordsResult.data);
        } else {
          surfaceModRecordWarnings([
            `Mod records unavailable, links not enforced: ${recordsResult.detail}`,
          ]);
        }
        if (baselineSeq === baselineReqSeqRef.current && baselineRes) {
          setBaselineReport(baselineRes);
        }

        if (externalPatchesResult.ok) {
          trackedExternalPatchIdsRef.current = new Set(
            externalPatchesResult.tracked.map((t) => t.registry_id),
          );
        }

        if (playsetResult) {
          if (!playsetResult.ok) throw playsetResult.error;
          const ps = playsetResult.playset;
          const confirmedPatches = new Set<string>();
          for (const item of ps.items) {
            if (
              item.type === "mod" &&
              item.enabled &&
              item.registry_id &&
              isTrackedPatchId(item.registry_id)
            ) {
              confirmedPatches.add(item.registry_id);
            }
          }
          serverConfirmedEnabledPatchIdsRef.current = confirmedPatches;
          pendingAutoDisabledPatchIdsRef.current.clear();
          activePlaysetRef.current = ps;
          setActivePlayset(ps);
        } else {
          serverConfirmedEnabledPatchIdsRef.current = new Set();
          pendingAutoDisabledPatchIdsRef.current.clear();
          activePlaysetRef.current = null;
          setActivePlayset(null);
        }
        setConflictRefreshToken((n) => n + 1);
        return { ok: true, baselineOk, status: statusRes };
      } catch (err) {
        if (refreshSeq !== refreshSeqRef.current) return latestRefreshRef.current!;
        const msg = err instanceof ApiError ? err.detail : "Failed to load Codex state.";
        showToast("err", msg);
        return { ok: false, error: msg, baselineOk: false };
      } finally {
        if (baselineSeq === baselineReqSeqRef.current) {
          setBaselineLoading(false);
        }
      }
    },
    [applyModRecordsSnapshot, isTrackedPatchId, showToast, surfaceModRecordWarnings],
  );

  const refreshAll = useCallback(
    () => (latestRefreshRef.current = runRefresh()),
    [runRefresh],
  );

  const refreshAllVoid = useCallback(async () => {
    await refreshAll();
  }, [refreshAll]);

  const handleModForked = useCallback(async () => {
    if (onWaitForReindex) {
      onWaitForReindex();
    } else {
      await refreshAll();
    }
  }, [onWaitForReindex, refreshAll]);

  const handlePatchBuilderRefresh = useCallback(async (): Promise<{
    ok: boolean;
    autoDisabledPatches?: AutoDisabledPatchDto[];
  }> => {
    const refreshed = await refreshAll();
    if (!refreshed.ok) {
      return { ok: false, autoDisabledPatches: [] };
    }
    const at = refreshed.status.auto_disable_at;
    const disabled = refreshed.status.auto_disabled_patches ?? [];
    if (
      at &&
      disabled.length > 0 &&
      lastNotifiedAutoDisableAtRef.current !== at &&
      readAnnouncedAutoDisableAt() !== at
    ) {
      lastNotifiedAutoDisableAtRef.current = at;
      rememberAnnouncedAutoDisableAt(at);
      return { ok: true, autoDisabledPatches: disabled };
    }
    return { ok: true, autoDisabledPatches: [] };
  }, [refreshAll]);

  const fetchFrozenMods = useCallback(async () => {
    const seq = ++frozenModsReqSeqRef.current;
    try {
      const res = await api.getFrozenMods();
      if (seq === frozenModsReqSeqRef.current) {
        setFrozenVersions(res.versions);
        setFrozenModsLoaded(true);
      }
    } catch {
      // Leave frozenModsLoaded as-is so "Snapshot missing" does not flash on error.
    }
  }, []);

  const frozenVersionsByKey = useMemo(() => {
    const map = new Map<string, FrozenModVersionDto[]>();
    for (const v of frozenVersions) {
      const existing = map.get(v.store_key);
      if (existing) {
        existing.push(v);
      } else {
        map.set(v.store_key, [v]);
      }
    }
    return map;
  }, [frozenVersions]);

  useEffect(() => {
    void refreshAll();
    void fetchModSuggestions();
    void fetchFrozenMods();
  }, [refreshAll, fetchModSuggestions, fetchFrozenMods]);

  useEffect(() => {
    if (readyEpoch > lastReadyEpochRef.current) {
      lastReadyEpochRef.current = readyEpoch;
      void refreshAll();
      void fetchModSuggestions();
      void fetchFrozenMods();
    }
  }, [readyEpoch, refreshAll, fetchModSuggestions, fetchFrozenMods]);

  useEffect(() => {
    const sync = status?.last_workshop_sync;
    if (!sync || !sync.synced_at) return;
    if (lastNotifiedWorkshopSyncRef.current === sync.synced_at) return;
    lastNotifiedWorkshopSyncRef.current = sync.synced_at;
    if (readAnnouncedWorkshopSync() === sync.synced_at) return;
    rememberAnnouncedWorkshopSync(sync.synced_at);
    const changeCount = sync.created.length + sync.updated.length + sync.pruned.length;
    if (changeCount === 0) return;

    const parts: string[] = [];
    if (sync.created.length > 0) {
      parts.push(
        `+${sync.created.length} new descriptor${sync.created.length === 1 ? "" : "s"}`,
      );
    }
    if (sync.updated.length > 0) {
      parts.push(`${sync.updated.length} updated`);
    }
    if (sync.pruned.length > 0) {
      parts.push(
        `${sync.pruned.length} unsubscribed descriptor${sync.pruned.length === 1 ? "" : "s"} pruned`,
      );
    }
    showToast("ok", `Automatic Workshop sync: ${parts.join(", ")}.`);
  }, [status?.last_workshop_sync, showToast]);

  useEffect(() => {
    const at = status?.auto_disable_at;
    const disabled = status?.auto_disabled_patches ?? [];
    if (!at || disabled.length === 0) return;
    if (lastNotifiedAutoDisableAtRef.current === at) return;
    if (readAnnouncedAutoDisableAt() === at) {
      lastNotifiedAutoDisableAtRef.current = at;
      return;
    }
    // Claimed before the refresh, whose new status would otherwise start another one.
    lastNotifiedAutoDisableAtRef.current = at;
    void (async () => {
      await refreshAll();
      rememberAnnouncedAutoDisableAt(at);
      showToast("warn", formatAutoDisabledPatchesWarning(disabled));
    })();
  }, [status?.auto_disable_at, status?.auto_disabled_patches, refreshAll, showToast]);

  useEffect(() => {
    setSelectedConflict(null);
    setInspectedEntity(null);
    setInspectedModId(null);
  }, [activeTab]);

  useEffect(() => {
    setWhatIf(EMPTY_WHAT_IF);
  }, [activePlayset?.slug]);

  // The tech whiteboard saves patch entries from its own browser tab.
  useEffect(() => {
    const onVisibility = async () => {
      if (document.visibilityState !== "visible") return;
      const refreshSeq = refreshSeqRef.current;
      try {
        const res = await api.listPatches();
        if (refreshSeq === refreshSeqRef.current) setPatches(res.patches);
      } catch {
        // The next refresh reports a real failure.
      }
    };
    const listener = () => void onVisibility();
    document.addEventListener("visibilitychange", listener);
    return () => document.removeEventListener("visibilitychange", listener);
  }, []);

  useEffect(() => {
    let cancelled = false;
    const poll = async () => {
      if (document.visibilityState !== "visible") return;
      try {
        const res = await api.getParadoxStatus();
        if (!cancelled) setParadoxStatus(res);
      } catch {
        // Ignore transient polling errors
      }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 3000);
    const onVisibility = () => {
      if (document.visibilityState === "visible") void poll();
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);

  const handleSelectPlayset = async (slug: string) => {
    setBusyAction("activate");
    try {
      const res = await api.activatePlayset(slug);
      await refreshAll();
      if (res.link_moves && res.link_moves.length > 0) {
        showToast(
          "ok",
          appendLinkMovesSummary(`Activated "${res.name}".`, res.link_moves),
        );
      }
    } catch (err) {
      showToast("err", err instanceof ApiError ? err.detail : "Failed to switch playset.");
    } finally {
      setBusyAction(null);
    }
  };

  /** Returns the error when no playset was created; the dialog shows it. */
  const handleCreatePlayset = async (name: string, cloneFrom?: string): Promise<string | null> => {
    setBusyAction("create");
    let playsetCreated = false;
    try {
      const created = await api.createPlayset({ name, clone_from: cloneFrom });
      playsetCreated = true;
      const res = await api.activatePlayset(created.slug);
      await refreshAll();
      const warn = created.triage_warning ? ` (${created.triage_warning})` : "";
      showToast(
        "ok",
        appendLinkMovesSummary(`Created playset "${created.name}".${warn}`, res.link_moves),
      );
    } catch (err) {
      const msg = err instanceof ApiError ? err.detail : "Failed to create playset.";
      if (!playsetCreated) return msg;
      showToast("err", msg);
      // The playset exists, so the list must show it. The error above already says what failed.
      await refreshAll().catch(() => undefined);
    } finally {
      setBusyAction(null);
    }
    return null;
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
      const res = await onTriggerReindex(full);
      if (res && res.indexing?.state !== "indexing") {
        await refreshAll();
        void fetchModSuggestions();
        void fetchFrozenMods();
        setSyncReindexEpoch((n) => n + 1);
        showToast("ok", "WorldIndex refreshed.");
      }
    } catch (err) {
      showToast("err", err instanceof ApiError ? err.detail : "Re-index failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleApplyToParadox = async (slug: string, launcherChoice?: string) => {
    setLauncherQuestion(null);
    setBusyAction("apply");
    try {
      const res = await api.applyPlayset(slug, launcherChoice);
      if (res.launcher_matches?.length) {
        setLauncherQuestion({ slug, matches: res.launcher_matches });
        return;
      }
      await refreshAll();
      const skipped = res.skipped_unregistered_mods ?? [];
      const baseMsg = `Applied ${res.enabled_count ?? 0} enabled mod(s) to Paradox Launcher.`;
      const skippedNote =
        skipped.length > 0
          ? ` Ready for Direct Executable launch via dlc_load.json. Unregistered in launcher SQLite (${skipped.join(", ")}): if launching via Paradox Launcher / Steam, open Paradox Launcher once to register, close it, then click Apply again.`
          : "";
      const warnings = res.warnings ?? [];
      showToast(
        warnings.length > 0 ? "warn" : "ok",
        appendLinkMovesSummary([`${baseMsg}${skippedNote}`, ...warnings].join(" "), res.link_moves),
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

  const handleSetTargetVersion = async (targetVersion: string | null) => {
    setBusyAction("target-version");
    try {
      const updated = await api.setTargetGameVersion(targetVersion);
      setStatus(updated);
      await refreshAll();
      showToast(
        "ok",
        updated.target_game_version
          ? `Aiming compatibility checks at Stellaris v${updated.target_game_version}.`
          : `Reset target version to installed Stellaris (${updated.game_version?.mods_compatibility_version ?? "auto"}).`,
      );
    } catch (err) {
      showToast(
        "err",
        err instanceof ApiError ? err.detail : "Failed to update target game version.",
      );
    } finally {
      setBusyAction(null);
    }
  };

  const handleLaunch = async (mode: "steam" | "direct", force?: boolean) => {
    setBusyAction("launch");
    try {
      await api.launchStellaris(mode, force);
      showToast("ok", `Launched Stellaris (${mode}).`);
    } catch (err) {
      showToast("err", err instanceof ApiError ? err.detail : "Launch failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleFinalizePlayset = async (slug: string) => {
    setBusyAction("finalize");
    try {
      const res = await api.finalizePlayset(slug);
      activePlaysetRef.current = res;
      setActivePlayset(res);
      let nextStatus: StatusResponse | null = null;
      try {
        nextStatus = await api.getStatus();
        setStatus(nextStatus);
      } catch {
        // Keep current status if status refresh fails.
      }
      await fetchFrozenMods();
      if (nextStatus?.indexing?.state !== "indexing") {
        await refreshAll();
      }
      showToast(
        "ok",
        `Finalized "${res.name}" (${res.frozen_count} newly frozen, ${res.reused_count} reused).`,
      );
    } catch (err) {
      await fetchFrozenMods();
      showToast(
        "err",
        err instanceof ApiError ? err.detail : "Failed to finalize playset.",
      );
    } finally {
      setBusyAction(null);
    }
  };

  const handleUnfinalizePlayset = async (slug: string, setLive: boolean) => {
    setBusyAction("finalize");
    try {
      const res = await api.unfinalizePlayset(slug, setLive);
      activePlaysetRef.current = res;
      setActivePlayset(res);
      let nextStatus: StatusResponse | null = null;
      try {
        nextStatus = await api.getStatus();
        setStatus(nextStatus);
      } catch {
        // Keep current status if status refresh fails.
      }
      await fetchFrozenMods();
      if (nextStatus?.indexing?.state !== "indexing") {
        await refreshAll();
      }
      if (!setLive) {
        showToast(
          "ok",
          `Un-finalized "${res.name}". Edits unlocked; existing frozen pins and snapshots remain intact.`,
        );
      } else {
        const kept = res.kept_frozen;
        const keptText =
          kept.length > 0
            ? ` ${kept.length} stayed frozen because no installed copy was found: ${kept
                .slice(0, 5)
                .map((m) => m.name)
                .join(", ")}${kept.length > 5 ? ", …" : ""}.`
            : "";
        showToast(
          "ok",
          `Switched ${res.set_live_count} mod(s) and patch(es) in "${res.name}" to Live.${keptText} Apply to Paradox to use them in the game.`,
        );
      }
    } catch (err) {
      showToast(
        "err",
        err instanceof ApiError ? err.detail : "Failed to un-finalize playset.",
      );
    } finally {
      setBusyAction(null);
    }
  };

  useEffect(() => {
    if (powerState !== "restarting") return;
    let cancelled = false;
    const deadline = Date.now() + 30_000;
    let pollTimer: number | undefined;

    const check = async () => {
      if (cancelled) return;
      if (Date.now() >= deadline) {
        setPowerState("restart_timeout");
        return;
      }
      try {
        const nextStatus = await api.getStatus();
        if (cancelled) return;
        const previousId = restartingFromInstanceIdRef.current;
        if (nextStatus.instance_id && nextStatus.instance_id !== previousId) {
          window.location.reload();
          return;
        }
        pollTimer = window.setTimeout(() => void check(), 500);
      } catch {
        if (!cancelled) {
          pollTimer = window.setTimeout(() => void check(), 500);
        }
      }
    };

    const startTimer = window.setTimeout(() => void check(), 600);
    return () => {
      cancelled = true;
      window.clearTimeout(startTimer);
      if (pollTimer !== undefined) window.clearTimeout(pollTimer);
    };
  }, [powerState]);

  const handleApplyUpdate = async () => {
    if (!confirmLeaveActiveTab()) return;
    setBusyAction("update");
    setPowerState("updating");
    try {
      const res = await api.applySystemUpdate();
      if (res.status === "restarting") {
        restartingFromInstanceIdRef.current = res.instance_id ?? null;
        updateOldCommitRef.current = res.old_commit;
        setPowerState("restarting");
      } else if (res.status === "already_up_to_date") {
        updateOldCommitRef.current = null;
        setPowerState("idle");
        showToast("ok", "Codex: Stellaris is already up to date.");
      } else {
        updateOldCommitRef.current = null;
        setPowerState("idle");
        showToast(
          "ok",
          `Updated Codex: Stellaris from ${res.old_commit} to ${res.new_commit}. Please restart Codex: Stellaris to apply the update.`,
        );
      }
    } catch (err) {
      setPowerState("idle");
      const base =
        err instanceof ApiError ? err.detail : "Failed to update Codex: Stellaris.";
      const withCommit =
        err instanceof ApiError && err.oldCommit
          ? `${base} (previous commit: ${err.oldCommit})`
          : base;
      showToast("err", withCommit);
    } finally {
      setBusyAction(null);
    }
  };

  const handleRestartServer = async () => {
    if (!confirmLeaveActiveTab()) return;
    setBusyAction("restart");
    try {
      const res = await api.restartServer();
      restartingFromInstanceIdRef.current = res.instance_id ?? null;
      setPowerState("restarting");
    } catch (err) {
      showToast("err", err instanceof ApiError ? err.detail : "Failed to restart Codex: Stellaris.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleShutdownServer = async () => {
    if (!window.confirm("Shut down Codex: Stellaris? Any unsaved changes will be lost.")) return;
    setBusyAction("shutdown");
    try {
      await api.shutdownServer();
      setPowerState("shutting_down");
    } catch (err) {
      showToast("err", err instanceof ApiError ? err.detail : "Failed to shut down Codex: Stellaris.");
    } finally {
      setBusyAction(null);
    }
  };

  const updateSeqRef = useRef(0);

  const handleUpdateItems = useCallback(
    async (
      items: PlaysetItemDto[],
      options?: {
        optimistic?: boolean;
        requireBaselineOk?: boolean;
        draggedRegistryId?: string;
        explicitlyEnabledPatchIds?: string[];
        deferAutoDisableToast?: boolean;
        deferLinkMoveToast?: boolean;
      },
    ): Promise<DisableModResult> => {
      const prevPlayset = activePlaysetRef.current;
      if (!prevPlayset) {
        return { ok: false, error: "No active playset." };
      }
      const seq = ++updateSeqRef.current;
      const explicitOverrideIds = options?.explicitlyEnabledPatchIds ?? [];
      const explicitOverrideSet = new Set(explicitOverrideIds);
      const explicitReEnabled = new Set<string>(explicitOverrideIds);
      if (!options?.explicitlyEnabledPatchIds) {
        for (const item of items) {
          if (
            item.type === "mod" &&
            item.enabled &&
            item.registry_id &&
            isTrackedPatchId(item.registry_id) &&
            !serverConfirmedEnabledPatchIdsRef.current.has(item.registry_id) &&
            !pendingAutoDisabledPatchIdsRef.current.has(item.registry_id)
          ) {
            explicitReEnabled.add(item.registry_id);
          }
        }
      }
      const shouldForceDisabled = (regId: string) =>
        pendingDisabledIdsRef.current.has(regId) ||
        (pendingAutoDisabledPatchIdsRef.current.has(regId) && !explicitOverrideSet.has(regId));
      const nextItems =
        pendingDisabledIdsRef.current.size > 0 || pendingAutoDisabledPatchIdsRef.current.size > 0
          ? items.map((item) =>
              item.type === "mod" && item.registry_id && shouldForceDisabled(item.registry_id)
                ? { ...item, enabled: false }
                : item,
            )
          : items;
      // Optimistically update local order for snappy drag/toggle unless caller opts out
      if (options?.optimistic !== false) {
        const optimisticPlayset = { ...prevPlayset, items: nextItems };
        activePlaysetRef.current = optimisticPlayset;
        setActivePlayset(optimisticPlayset);
      }
      try {
        const explicitlyEnabledPatchIds = Array.from(explicitReEnabled);
        const payload: {
          items: PlaysetItemDto[];
          explicitly_enabled_patch_ids?: string[];
        } = { items: nextItems };
        if (explicitlyEnabledPatchIds.length > 0) {
          payload.explicitly_enabled_patch_ids = explicitlyEnabledPatchIds;
        }
        const res = await api.updatePlayset(prevPlayset.slug, payload);
        const autoDisabled = res.auto_disabled_patches ?? [];
        if (autoDisabled.length > 0) {
          for (const p of autoDisabled) {
            pendingAutoDisabledPatchIdsRef.current.add(p.registry_id);
          }
        }
        if (seq !== updateSeqRef.current) {
          return { ok: false, error: "Update was superseded by a newer change." };
        }
        const refreshed = await refreshAll();
        if (!refreshed.ok) {
          return { ok: false, error: refreshed.error };
        }
        if (res.link_warnings && res.link_warnings.length > 0) {
          surfaceModRecordWarnings(res.link_warnings);
        }
        const autoWarn =
          autoDisabled.length > 0 && !options?.deferAutoDisableToast
            ? formatAutoDisabledPatchesWarning(autoDisabled)
            : "";
        if (res.link_moves && res.link_moves.length > 0 && !options?.deferLinkMoveToast) {
          const directMove = options?.draggedRegistryId
            ? res.link_moves.find((m) => m.registry_id === options.draggedRegistryId)
            : undefined;
          if (directMove) {
            const linkCount = modRecordsRef.current[directMove.registry_id]?.load_after.length ?? 0;
            const baseText = `Kept ${directMove.mod_name} below ${directMove.anchor_mod_name} (linked)`;
            const text = autoWarn ? `${baseText} ${autoWarn}` : baseText;
            const kind = autoWarn ? "warn" : "ok";
            if (linkCount === 1) {
              showToast(kind, text, {
                label: "Remove link",
                onClick: async () => {
                  try {
                    const delRes = await api.deleteModLink(
                      directMove.registry_id,
                      directMove.anchor_registry_id,
                    );
                    handleModRecordsChanged(delRes);
                    showToast(
                      "ok",
                      `Removed link: ${directMove.mod_name} after ${directMove.anchor_mod_name}. Drag again to reorder.`,
                    );
                  } catch (err) {
                    showToast(
                      "err",
                      err instanceof ApiError ? err.detail : "Failed to remove link.",
                    );
                  }
                },
              });
            } else {
              showToast(kind, text, {
                label: "Manage links",
                onClick: () => setInspectedModId(directMove.registry_id),
              });
            }
          } else {
            const baseText = formatLinkMovesSummary(res.link_moves);
            showToast(autoWarn ? "warn" : "ok", autoWarn ? `${baseText} ${autoWarn}` : baseText);
          }
        } else if (autoWarn) {
          showToast("warn", autoWarn);
        }
        if (options?.requireBaselineOk && !refreshed.baselineOk) {
          return {
            ok: false,
            error: "Failed to refresh baseline health.",
            autoDisabledPatches: autoDisabled,
          };
        }
        return {
          ok: true,
          autoDisabledPatches: autoDisabled,
          linkMoves: res.link_moves ?? [],
        };
      } catch (err) {
        const msg = err instanceof ApiError ? err.detail : "Failed to save load order.";
        showToast("err", msg);
        if (seq === updateSeqRef.current) {
          activePlaysetRef.current = prevPlayset;
          setActivePlayset(prevPlayset);
          await refreshAll();
        }
        return { ok: false, error: msg };
      }
    },
    [handleModRecordsChanged, isTrackedPatchId, refreshAll, showToast, surfaceModRecordWarnings],
  );

  const enabledModIds = useMemo(() => {
    const ids = new Set<string>();
    for (const item of activePlayset?.items ?? []) {
      if (item.type === "mod" && item.enabled && item.registry_id) {
        ids.add(item.registry_id);
      }
    }
    return ids;
  }, [activePlayset?.items]);

  const handleDisableMod = useCallback(
    async (registryId: string): Promise<DisableModResult> => {
      const current = activePlaysetRef.current;
      if (!current) {
        return { ok: false, error: "No active playset is loaded." };
      }
      if (pendingDisabledIdsRef.current.has(registryId)) {
        return { ok: false, error: "Disable is already in progress for this mod." };
      }
      const isEnabled = current.items.some(
        (item) => item.type === "mod" && item.registry_id === registryId && item.enabled,
      );
      if (!isEnabled) {
        return {
          ok: false,
          error: `Mod "${registryId}" is not currently enabled in the active playset.`,
        };
      }

      const nextItems = current.items.map((item) =>
        item.type === "mod" && item.registry_id === registryId && item.enabled
          ? { ...item, enabled: false }
          : item,
      );

      pendingDisabledIdsRef.current.add(registryId);
      let res: DisableModResult;
      try {
        res = await handleUpdateItems(nextItems, {
          optimistic: false,
          requireBaselineOk: true,
          deferAutoDisableToast: true,
        });
      } finally {
        pendingDisabledIdsRef.current.delete(registryId);
      }

      if (!res.ok) {
        return res;
      }

      const targetSlug = current.slug;
      if (activePlaysetRef.current?.slug !== targetSlug) {
        return { ok: true, autoDisabledPatches: res.autoDisabledPatches };
      }
      const stillEnabled = activePlaysetRef.current.items.some(
        (item) => item.type === "mod" && item.registry_id === registryId && item.enabled,
      );
      if (stillEnabled) {
        return {
          ok: false,
          error: "Mod remained enabled due to a concurrent update.",
        };
      }

      setConflictActionToken((n) => n + 1);
      const modName = mods.find((m) => m.registry_id === registryId)?.name ?? registryId;
      const autoDisabled = res.autoDisabledPatches ?? [];
      const autoDisabledIds = autoDisabled.map((p) => p.registry_id);
      const autoDisabledIdSet = new Set(autoDisabledIds);
      const toastKind = autoDisabled.length > 0 ? "warn" : "ok";
      const toastText =
        autoDisabled.length > 0
          ? `Disabled "${modName}" in "${current.name}". ${formatAutoDisabledPatchesWarning(autoDisabled)}`
          : `Disabled "${modName}" in "${current.name}".`;
      showToast(toastKind, toastText, {
        label: "Undo",
        onClick: async () => {
          if (pendingDisabledIdsRef.current.has(registryId)) {
            showToast("err", `Disable for "${modName}" is still in progress.`);
            return;
          }
          const latest = activePlaysetRef.current;
          if (!latest || latest.slug !== targetSlug) {
            showToast("err", "Cannot undo: active playset has changed.");
            return;
          }
          const restoredItems = latest.items.map((item) =>
            item.type === "mod" &&
            item.registry_id &&
            (item.registry_id === registryId || autoDisabledIdSet.has(item.registry_id))
              ? { ...item, enabled: true }
              : item,
          );
          await handleUpdateItems(restoredItems, {
            explicitlyEnabledPatchIds: autoDisabledIds,
          });
        },
      });

      return { ok: true, autoDisabledPatches: autoDisabled };
    },
    [handleUpdateItems, mods, showToast],
  );

  const handleEnableMods = useCallback(
    async (registryIds: string[]): Promise<boolean> => {
      if (pendingEnableRef.current) {
        return false;
      }
      const current = activePlaysetRef.current;
      if (!current) {
        showToast("err", "No active playset is loaded.");
        return false;
      }

      const existingItemByRegId = new Map<string, PlaysetItemDto>();
      for (const item of current.items) {
        if (item.type === "mod" && item.registry_id) {
          existingItemByRegId.set(item.registry_id, item);
        }
      }

      const seen = new Set<string>();
      const targetIds: string[] = [];
      const flippedIds = new Set<string>();
      const appendedIds = new Set<string>();
      for (const regId of registryIds) {
        if (!regId || seen.has(regId)) continue;
        seen.add(regId);
        const existing = existingItemByRegId.get(regId);
        if (existing?.enabled) continue;
        targetIds.push(regId);
        if (existing) {
          flippedIds.add(regId);
        } else {
          appendedIds.add(regId);
        }
      }

      if (targetIds.length === 0) {
        return false;
      }

      const nextItems: PlaysetItemDto[] = current.items.map((item) =>
        item.type === "mod" && item.registry_id && flippedIds.has(item.registry_id)
          ? { ...item, enabled: true }
          : item,
      );
      for (const regId of targetIds) {
        if (appendedIds.has(regId)) {
          nextItems.push({
            type: "mod",
            registry_id: regId,
            enabled: true,
            note: "",
            id: null,
            title: null,
            collapsed: false,
            color: null,
          });
        }
      }

      pendingEnableRef.current = true;
      setBusyAction("enable-triage");
      let res: DisableModResult;
      try {
        res = await handleUpdateItems(nextItems, {
          optimistic: false,
          deferAutoDisableToast: true,
          deferLinkMoveToast: true,
        });
      } finally {
        pendingEnableRef.current = false;
        setBusyAction(null);
      }

      if (!res.ok) {
        showToast("err", res.error);
        return false;
      }

      const targetSlug = current.slug;
      if (activePlaysetRef.current?.slug !== targetSlug) {
        return true;
      }

      const enabledNow = new Set(
        activePlaysetRef.current.items
          .filter((item) => item.type === "mod" && item.enabled && item.registry_id)
          .map((item) => item.registry_id as string),
      );
      const enabledTargetIds = targetIds.filter((id) => enabledNow.has(id));
      if (enabledTargetIds.length === 0) {
        showToast("err", "Selected mod(s) remained disabled due to a concurrent update.");
        return false;
      }

      const actualFlippedIds = new Set(enabledTargetIds.filter((id) => flippedIds.has(id)));
      const actualAppendedIds = new Set(enabledTargetIds.filter((id) => appendedIds.has(id)));

      const autoDisabled = res.autoDisabledPatches ?? [];
      const autoDisabledIds = autoDisabled.map((p) => p.registry_id);
      const autoDisabledIdSet = new Set(autoDisabledIds);
      const prefix =
        enabledTargetIds.length === 1
          ? `Enabled "${mods.find((m) => m.registry_id === enabledTargetIds[0])?.name ?? enabledTargetIds[0]}" in "${current.name}".`
          : `Enabled ${enabledTargetIds.length} mods in "${current.name}".`;
      const parts = [prefix];
      const linkSummary = formatLinkMovesSummary(res.linkMoves);
      if (linkSummary) parts.push(linkSummary);
      const autoWarn = formatAutoDisabledPatchesWarning(autoDisabled);
      if (autoWarn) parts.push(autoWarn);
      const toastKind = autoDisabled.length > 0 ? "warn" : "ok";

      showToast(toastKind, parts.join(" "), {
        label: "Undo",
        onClick: async () => {
          const latest = activePlaysetRef.current;
          if (!latest || latest.slug !== targetSlug) {
            showToast("err", "Cannot undo: active playset has changed.");
            return;
          }
          const restoredItems: PlaysetItemDto[] = [];
          for (const item of latest.items) {
            if (item.type === "mod" && item.registry_id) {
              if (actualAppendedIds.has(item.registry_id)) {
                continue;
              }
              if (actualFlippedIds.has(item.registry_id)) {
                restoredItems.push({ ...item, enabled: false });
                continue;
              }
              if (autoDisabledIdSet.has(item.registry_id)) {
                restoredItems.push({ ...item, enabled: true });
                continue;
              }
            }
            restoredItems.push(item);
          }
          await handleUpdateItems(restoredItems, {
            explicitlyEnabledPatchIds: autoDisabledIds,
          });
        },
      });

      return true;
    },
    [handleUpdateItems, mods, showToast],
  );

  const handleApplySimulatedOrder = async (simulatedEnabledOrder: string[]): Promise<boolean> => {
    if (!activePlayset) return false;
    const simSet = new Set(simulatedEnabledOrder);
    const existingByRegId = new Map<string, PlaysetItemDto>();
    for (const item of activePlayset.items) {
      if (item.type === "mod" && item.registry_id) {
        existingByRegId.set(item.registry_id, item);
      }
    }

    const toEnabledItem = (regId: string): PlaysetItemDto => {
      const prev = existingByRegId.get(regId);
      return {
        type: "mod",
        registry_id: regId,
        enabled: true,
        note: prev?.note ?? "",
        id: null,
        title: null,
        collapsed: false,
        color: null,
        frozen_ref: prev?.frozen_ref ?? null,
      };
    };

    const nextItems: PlaysetItemDto[] = [];
    let simCursor = 0;
    for (const item of activePlayset.items) {
      if (item.type === "separator") {
        nextItems.push(item);
        continue;
      }
      const regId = item.registry_id;
      if (!regId) continue;
      if (simSet.has(regId)) {
        if (simCursor < simulatedEnabledOrder.length) {
          nextItems.push(toEnabledItem(simulatedEnabledOrder[simCursor]));
          simCursor += 1;
        }
      } else {
        nextItems.push({ ...item, enabled: false });
      }
    }
    while (simCursor < simulatedEnabledOrder.length) {
      nextItems.push(toEnabledItem(simulatedEnabledOrder[simCursor]));
      simCursor += 1;
    }

    const res = await handleUpdateItems(nextItems, { deferAutoDisableToast: true });
    if (res.ok) {
      const baseMsg = `Applied simulated load order (${simulatedEnabledOrder.length} enabled mods) to "${activePlayset.name}".`;
      const autoDisabled = res.autoDisabledPatches ?? [];
      if (autoDisabled.length > 0) {
        showToast("warn", `${baseMsg} ${formatAutoDisabledPatchesWarning(autoDisabled)}`);
      } else {
        showToast("ok", baseMsg);
      }
    }
    return res.ok;
  };

  const handleRefreshSteam = async () => {
    setBusyAction("steam");
    try {
      const res = await api.refreshSteam();
      await refreshAll();
      void fetchModSuggestions();
      showToast("ok", `Refreshed Steam metadata for ${res.refreshed_count} mod(s).`);
    } catch (err) {
      showToast("err", err instanceof ApiError ? err.detail : "Steam refresh failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleSyncWorkshop = async () => {
    setBusyAction("sync-workshop");
    try {
      const res = await api.syncWorkshop();
      if (res.synced_at) {
        lastNotifiedWorkshopSyncRef.current = res.synced_at;
        rememberAnnouncedWorkshopSync(res.synced_at);
      }
      const autoDisabled = res.auto_disabled_patches ?? [];
      const shouldWarnAutoDisable = Boolean(
        res.auto_disable_at &&
          res.auto_disable_at !== lastNotifiedAutoDisableAtRef.current &&
          autoDisabled.length > 0,
      );
      if (shouldWarnAutoDisable && res.auto_disable_at) {
        lastNotifiedAutoDisableAtRef.current = res.auto_disable_at;
        rememberAnnouncedAutoDisableAt(res.auto_disable_at);
      }
      await refreshAll();
      void fetchModSuggestions();
      const parts: string[] = [];
      if (res.created.length > 0) parts.push(`+${res.created.length} new`);
      if (res.updated.length > 0) parts.push(`${res.updated.length} updated`);
      if (res.pruned.length > 0) parts.push(`${res.pruned.length} pruned`);
      const warnSuffix =
        res.warnings.length > 0 ? ` (${res.warnings.length} warning(s))` : "";
      const baseMsg =
        parts.length > 0
          ? `Synced Workshop: ${parts.join(", ")} (${res.unchanged_count} unchanged).${warnSuffix}`
          : `Workshop up to date (${res.unchanged_count} mod(s)).${warnSuffix}`;
      if (shouldWarnAutoDisable) {
        showToast("warn", `${baseMsg} ${formatAutoDisabledPatchesWarning(autoDisabled)}`);
      } else {
        showToast("ok", baseMsg);
      }
    } catch (err) {
      showToast("err", err instanceof ApiError ? err.detail : "Workshop sync failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleChangeFrozenRef = useCallback(
    async (registryId: string, frozenRef: string | null) => {
      const current = activePlaysetRef.current;
      if (!current) return;
      const nextItems = current.items.map((item) =>
        item.type === "mod" && item.registry_id === registryId
          ? { ...item, frozen_ref: frozenRef }
          : item,
      );
      await handleUpdateItems(nextItems);
    },
    [handleUpdateItems],
  );

  const inspectedFallbackMod = useMemo(
    () => (inspectedModId ? mods.find((m) => m.registry_id === inspectedModId) ?? null : null),
    [mods, inspectedModId],
  );

  const pendingPatchCount = useMemo(
    () => patches.filter((p) => !p.deployed || p.needs_deploy).length,
    [patches],
  );

  const baselineErrors = baselineReport?.summary.errors ?? 0;
  const baselineWarnings = baselineReport?.summary.warnings ?? 0;
  const baselineIssueCount = baselineErrors + baselineWarnings;

  const { unreviewed: unreviewedConflicts, title: conflictsTitle } = conflictCounts(status);

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <TopBar
        status={status}
        paradoxStatus={paradoxStatus ?? undefined}
        playsets={playsets}
        activeSlug={status?.active_playset_slug ?? null}
        activePlayset={activePlayset}
        busyAction={busyAction}
        uiMode={effectiveUiMode}
        modeChromeReady={modeChromeReady}
        onSetUiMode={handleSetUiMode}
        onSelectPlayset={(slug) => void handleSelectPlayset(slug)}
        onCreatePlayset={handleCreatePlayset}
        onDeletePlayset={handleDeletePlayset}
        onExportPlayset={handleExportPlayset}
        onReindex={handleReindex}
        onApplyToParadox={(slug) => handleApplyToParadox(slug)}
        onLaunch={handleLaunch}
        onFinalizePlayset={handleFinalizePlayset}
        onUnfinalizePlayset={handleUnfinalizePlayset}
        onFrozenModsChanged={() => void fetchFrozenMods()}
        onOpenResume={() => setResumeOpen(true)}
        onSetTargetVersion={handleSetTargetVersion}
        onApplyUpdate={handleApplyUpdate}
        onRestart={handleRestartServer}
        onShutdown={handleShutdownServer}
      />

      <main className="mx-auto max-w-[1600px] space-y-4 px-4 py-4">
        {/* Toast notifications */}
        {toasts.map((toast) => (
          <div
            key={toast.text}
            role="status"
            aria-live="polite"
            className={`flex items-center justify-between gap-3 rounded-lg border px-4 py-2.5 text-xs ${
              toast.kind === "ok"
                ? "border-emerald-500/40 bg-emerald-950/50 text-emerald-200"
                : toast.kind === "warn"
                  ? "border-amber-500/40 bg-amber-950/50 text-amber-200"
                  : "border-rose-500/40 bg-rose-950/50 text-rose-200"
            }`}
          >
            <div className="flex items-center gap-2">
              {toast.kind === "ok" ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-400" />
              ) : toast.kind === "warn" ? (
                <AlertTriangle className="h-4 w-4 text-amber-400" />
              ) : (
                <AlertCircle className="h-4 w-4 text-rose-400" />
              )}
              <span>{toast.text}</span>
            </div>
            <div className="flex items-center gap-2">
              {toast.action && (
                <button
                  type="button"
                  onClick={() => {
                    dismissToast(toast);
                    void toast.action?.onClick();
                  }}
                  className="whitespace-nowrap rounded border border-current/40 bg-slate-900/60 px-2.5 py-1 text-[11px] font-semibold hover:bg-slate-900"
                >
                  {toast.action.label}
                </button>
              )}
              <button
                type="button"
                aria-label="Dismiss notification"
                onClick={() => dismissToast(toast)}
                className="rounded p-0.5 hover:bg-slate-800/70"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        ))}

        {/* Navigation Tabs */}
        {modeChromeReady && (
          <div className="flex items-center justify-between gap-2 border-b border-slate-800">
            <nav className="flex gap-1" role="tablist" aria-label="Workspace sections">
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "load-order"}
                onClick={() => handleSelectTab("load-order")}
                className={`inline-flex items-center gap-2 border-b-2 px-4 py-2.5 text-xs font-semibold transition ${
                  activeTab === "load-order"
                    ? "border-cyan-400 text-cyan-300"
                    : "border-transparent text-slate-400 hover:text-slate-200"
                }`}
              >
                <Layers className="h-3.5 w-3.5" />
                Load Order
              </button>

              {!simpleMode && (
                <>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeTab === "conflicts"}
                    onClick={() => handleSelectTab("conflicts")}
                    className={`inline-flex items-center gap-2 border-b-2 px-4 py-2.5 text-xs font-semibold transition ${
                      activeTab === "conflicts"
                        ? "border-cyan-400 text-cyan-300"
                        : "border-transparent text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    <Swords className="h-3.5 w-3.5" />
                    Conflicts &amp; Overrides
                    {status && (
                      <span
                        title={conflictsTitle}
                        className="rounded-full bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-amber-300"
                      >
                        {unreviewedConflicts}
                      </span>
                    )}
                  </button>

                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeTab === "patches"}
                    onClick={() => handleSelectTab("patches")}
                    className={`inline-flex items-center gap-2 border-b-2 px-4 py-2.5 text-xs font-semibold transition ${
                      activeTab === "patches"
                        ? "border-cyan-400 text-cyan-300"
                        : "border-transparent text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    <Wrench className="h-3.5 w-3.5" />
                    Patch Builder
                    <span className="rounded-full bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-cyan-300">
                      {patches.length}
                    </span>
                    {pendingPatchCount > 0 && (
                      <span
                        title={`${pendingPatchCount} patch(es) not deployed or with unpublished changes`}
                        className="rounded-full border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 font-mono text-[10px] text-amber-300"
                      >
                        {pendingPatchCount} pending
                      </span>
                    )}
                  </button>

                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeTab === "validate"}
                    onClick={() => handleSelectTab("validate")}
                    className={`inline-flex items-center gap-2 border-b-2 px-4 py-2.5 text-xs font-semibold transition ${
                      activeTab === "validate"
                        ? "border-cyan-400 text-cyan-300"
                        : "border-transparent text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    <ShieldCheck className="h-3.5 w-3.5" />
                    Validate
                    {baselineIssueCount > 0 && (
                      <span
                        title={`${baselineErrors} error(s), ${baselineWarnings} warning(s)`}
                        className={`rounded-full border px-1.5 py-0.5 font-mono text-[10px] ${
                          baselineErrors > 0
                            ? "border-rose-500/40 bg-rose-500/15 text-rose-300"
                            : "border-amber-500/40 bg-amber-500/15 text-amber-300"
                        }`}
                      >
                        {baselineIssueCount}
                      </span>
                    )}
                  </button>

                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeTab === "catalog"}
                    onClick={() => handleSelectTab("catalog")}
                    className={`inline-flex items-center gap-2 border-b-2 px-4 py-2.5 text-xs font-semibold transition ${
                      activeTab === "catalog"
                        ? "border-cyan-400 text-cyan-300"
                        : "border-transparent text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    <BookOpen className="h-3.5 w-3.5" />
                    Catalog
                  </button>
                </>
              )}
            </nav>

            {!simpleMode && (
              <div className="flex items-center gap-3">
                {returnTab !== null && (
                  <button
                    type="button"
                    onClick={returnToOriginTab}
                    className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-cyan-500/40 bg-cyan-500/10 px-2.5 py-1 text-[11px] font-semibold text-cyan-200 transition hover:bg-cyan-500/20"
                  >
                    <ArrowLeft className="h-3.5 w-3.5" />
                    Back to {TAB_LABELS[returnTab]}
                  </button>
                )}
                {status && (
                  <div className="hidden text-[11px] text-slate-400 sm:block">
                    Indexed{" "}
                    <span className="font-mono text-slate-200">{status.file_count}</span> files /{" "}
                    <span className="font-mono text-slate-200">{status.object_count}</span> objects
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {/* Active View */}
        {activeTab === "load-order" ? (
          <LoadOrderView
            playset={activePlayset}
            mods={mods}
            busyAction={busyAction}
            playsets={playsets}
            paradoxStatus={paradoxStatus}
            modRecords={modRecords}
            modSuggestions={modSuggestions}
            onModRecordsChanged={handleModRecordsChanged}
            onRefreshAll={refreshAllVoid}
            onUpdateItems={async (items, options) => {
              await handleUpdateItems(items, options);
            }}
            onOpenImport={(mode) => {
              setImportMode(mode);
              setImportOpen(true);
            }}
            onRefreshSteam={handleRefreshSteam}
            onSyncWorkshop={handleSyncWorkshop}
            onInspectMod={(regId) => setInspectedModId(regId)}
            onViewConflicts={(regId) => {
              setConflictModFilter(regId);
              jumpToTab("conflicts");
            }}
            onPlaysetChanged={async (message) => {
              await refreshAll();
              if (message) showToast("ok", message);
            }}
            onNotify={showToast}
            simpleMode={simpleMode}
            finalized={activePlayset?.finalized === true}
            frozenVersionsByKey={frozenVersionsByKey}
            frozenModsLoaded={frozenModsLoaded}
            onChangeFrozenRef={handleChangeFrozenRef}
            onSetAllLive={
              activePlayset ? () => handleUnfinalizePlayset(activePlayset.slug, true) : undefined
            }
            onCheckAgainstSave={() => {
              setSaveCheckRegistryId(null);
              setSaveCheckOpen(true);
            }}
          />
        ) : activeTab === "conflicts" ? (
          <ConflictsView
            mods={mods}
            modFilter={conflictModFilter}
            onModFilterChange={setConflictModFilter}
            onSelectConflict={(conflict) => setSelectedConflict(conflict)}
            refreshToken={conflictRefreshToken}
            actionCompletedToken={conflictActionToken}
            onFilterCleared={returnTab !== null ? returnToOriginTab : undefined}
            activePlaysetSlug={status?.active_playset_slug ?? activePlayset?.slug ?? null}
            onTriageChanged={refreshTriageStatus}
            onReordered={refreshAllVoid}
            onToast={showToast}
          />
        ) : activeTab === "patches" ? (
          <PatchBuilderView
            patches={patches}
            allMods={mods}
            enabledModIds={enabledModIds}
            activePlaysetSlug={activePlayset?.slug ?? null}
            playsets={playsets}
            paradoxStatus={paradoxStatus}
            onRefresh={handlePatchBuilderRefresh}
            onToast={showToast}
            onDirtyChange={setPatchEditorDirty}
          />
        ) : activeTab === "catalog" ? (
          <CatalogView
            mods={mods}
            onInspectEntity={(target) => setInspectedEntity(target)}
            refreshToken={conflictRefreshToken}
          />
        ) : (
          <ValidateView
            activePlayset={activePlayset}
            mods={mods}
            baselineReport={baselineReport}
            baselineLoading={baselineLoading}
            baselineShowIgnored={baselineIncludeIgnored}
            onToggleBaselineShowIgnored={handleToggleBaselineIncludeIgnored}
            busyAction={busyAction}
            onRefreshBaseline={() => void refreshBaseline()}
            onInspectMod={(regId) => setInspectedModId(regId)}
            onJumpToConflicts={(regId) => {
              setConflictModFilter(regId ?? null);
              jumpToTab("conflicts");
            }}
            onJumpToPatchBuilder={() => jumpToTab("patches")}
            onRefreshSteam={handleRefreshSteam}
            onApplySimulatedOrder={handleApplySimulatedOrder}
            enabledModIds={enabledModIds}
            onDisableMod={handleDisableMod}
            onEnableMods={handleEnableMods}
            subTab={validateSubTab}
            onSubTabChange={setValidateSubTab}
            whatIf={whatIf}
            onWhatIfChange={setWhatIf}
            indexEpoch={readyEpoch + syncReindexEpoch}
          />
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

      <CampaignResumeModal
        open={resumeOpen}
        paradoxStatus={paradoxStatus}
        onClose={() => setResumeOpen(false)}
        onChanged={refreshAllVoid}
        onToast={showToast}
      />

      <ModInspectorDrawer
        registryId={inspectedModId}
        fallbackMod={inspectedFallbackMod}
        allMods={mods}
        patches={patches}
        finalized={activePlayset?.finalized === true}
        modRecord={inspectedModId ? (modRecords[inspectedModId] ?? null) : null}
        modSuggestions={inspectedModId ? (modSuggestions[inspectedModId] ?? null) : null}
        onModRecordsChanged={handleModRecordsChanged}
        onRefreshAll={refreshAllVoid}
        onForked={handleModForked}
        onClose={() => setInspectedModId(null)}
        onViewConflicts={(regId) => {
          if (jumpToTab("conflicts")) {
            setInspectedModId(null);
            setConflictModFilter(regId);
          }
        }}
        onNotify={showToast}
        simpleMode={simpleMode}
        enabledModIds={enabledModIds}
        busy={busyAction !== null}
        onCheckAgainstSave={(regId) => {
          setSaveCheckRegistryId(regId);
          setSaveCheckOpen(true);
        }}
      />

      <ConflictDiffDrawer
        conflict={selectedConflict}
        patches={patches}
        onClose={() => setSelectedConflict(null)}
        onResolved={async (msg, opts) => {
          await refreshAll();
          if (!opts?.patchCreatedOnly) {
            setConflictActionToken((n) => n + 1);
          }
          showToast("ok", msg);
        }}
        onAcceptanceChanged={async (accepted) => {
          await refreshTriageStatus();
          setConflictRefreshToken((n) => n + 1);
          if (accepted) {
            setConflictActionToken((n) => n + 1);
          }
        }}
        enabledModIds={enabledModIds}
        onDisableMod={handleDisableMod}
      />

      <EntityInspectorDrawer
        target={inspectedEntity}
        patches={patches}
        onClose={() => setInspectedEntity(null)}
        onSentToPatch={async (msg) => {
          await refreshAll();
          showToast("ok", msg);
        }}
        onPatchesChanged={refreshAllVoid}
        onOpenPatchBuilder={() => jumpToTab("patches")}
        enabledModIds={enabledModIds}
        onDisableMod={handleDisableMod}
      />

      {/* After the drawers: ModalShell gives the keyboard to the last dialog in the page. */}
      <SaveContentCheckModal
        open={saveCheckOpen}
        registryId={saveCheckRegistryId}
        activePlaysetSlug={activePlayset?.slug ?? null}
        onClose={() => setSaveCheckOpen(false)}
        onClearRegistryFilter={() => setSaveCheckRegistryId(null)}
      />

      {launcherQuestion && (
        <LauncherPlaysetDialog
          playsetName={
            playsets.find((p) => p.slug === launcherQuestion.slug)?.name ?? launcherQuestion.slug
          }
          matches={launcherQuestion.matches}
          onChoose={(choice) => void handleApplyToParadox(launcherQuestion.slug, choice)}
          onClose={() => setLauncherQuestion(null)}
        />
      )}

      {powerState !== "idle" && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Codex server status"
          className="fixed inset-0 z-[100] flex items-center justify-center bg-slate-950/90 p-6 backdrop-blur-sm"
        >
          <div className="w-full max-w-md rounded-xl border border-slate-700 bg-slate-900 p-6 text-center shadow-2xl">
            {powerState === "updating" ? (
              <>
                <Loader2 className="mx-auto h-8 w-8 animate-spin text-cyan-400" />
                <h2 className="mt-3 text-base font-semibold text-slate-100">
                  Updating Codex: Stellaris…
                </h2>
                <p className="mt-1.5 text-xs text-slate-400">
                  Fetching and applying the latest commit. Please keep this tab open.
                </p>
              </>
            ) : powerState === "restarting" ? (
              <>
                <Loader2 className="mx-auto h-8 w-8 animate-spin text-cyan-400" />
                <h2 className="mt-3 text-base font-semibold text-slate-100">
                  Restarting Codex: Stellaris…
                </h2>
                <p className="mt-1.5 text-xs text-slate-400">
                  This page will reload automatically once the server is back.
                </p>
              </>
            ) : powerState === "shutting_down" ? (
              <>
                <Power className="mx-auto h-8 w-8 text-rose-400" />
                <h2 className="mt-3 text-base font-semibold text-slate-100">
                  Codex: Stellaris is shutting down
                </h2>
                <p className="mt-1.5 text-xs text-slate-400">
                  You can close this browser tab.
                </p>
              </>
            ) : (
              <>
                <AlertTriangle className="mx-auto h-8 w-8 text-amber-400" />
                <h2 className="mt-3 text-base font-semibold text-slate-100">
                  Restart is taking longer than expected
                </h2>
                <p className="mt-1.5 text-xs text-slate-400">
                  Check that Codex: Stellaris is running, then reload this page.
                </p>
                {updateOldCommitRef.current && (
                  <p className="mt-2 font-mono text-[11px] text-amber-300">
                    Previous commit: {updateOldCommitRef.current} — to roll back, run git reset
                    --hard {updateOldCommitRef.current}.
                  </p>
                )}
                <button
                  type="button"
                  onClick={() => window.location.reload()}
                  className="mt-4 rounded-md bg-cyan-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500"
                >
                  Reload Page
                </button>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
