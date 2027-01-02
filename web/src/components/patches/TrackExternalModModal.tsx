import { useEffect, useMemo, useState } from "react";
import { Loader2, Plus, Search, X } from "lucide-react";
import { api, ApiError } from "../../api/client";
import type {
  EligibleExternalModDto,
  ExternalPatchPinEntryRequest,
  ModFileItemDto,
  ModSummary,
  TrackedExternalPatchDto,
} from "../../api/types";
import { externalFileEntryId } from "../../utils/sha256";
import { ModalShell } from "../ModalShell";

const CODEX_PATCH_ID_RE = /^mod\/codex_patch_[^/]+\.mod$/i;

export interface TrackExternalModModalProps {
  open: boolean;
  /** When set, modal runs in "Pin more files" mode for this already-tracked mod. */
  existingPatch?: TrackedExternalPatchDto | null;
  eligibleMods: EligibleExternalModDto[];
  allMods: ModSummary[];
  enabledModIds: ReadonlySet<string>;
  onClose: () => void;
  onRefresh: () => Promise<unknown>;
  onSaved: () => Promise<void> | void;
}

export function TrackExternalModModal({
  open,
  existingPatch = null,
  eligibleMods,
  allMods,
  enabledModIds,
  onClose,
  onRefresh,
  onSaved,
}: TrackExternalModModalProps) {
  const isAddMode = existingPatch !== null;
  const [targetRegistryId, setTargetRegistryId] = useState("");
  const [sourceRegistryId, setSourceRegistryId] = useState("");
  const [fileSearch, setFileSearch] = useState("");
  const [files, setFiles] = useState<ModFileItemDto[]>([]);
  const [loadingFiles, setLoadingFiles] = useState(false);
  const [filesError, setFilesError] = useState<string | null>(null);
  const [selectedRelpaths, setSelectedRelpaths] = useState<string[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const sourceOptions = useMemo(() => {
    const activeMods = allMods
      .filter(
        (m) =>
          enabledModIds.has(m.registry_id) &&
          !CODEX_PATCH_ID_RE.test(m.registry_id),
      )
      .sort((a, b) => a.name.localeCompare(b.name))
      .map((m) => ({ registry_id: m.registry_id, name: m.name }));
    return [{ registry_id: "vanilla", name: "Vanilla (Base Game)" }, ...activeMods];
  }, [allMods, enabledModIds]);

  useEffect(() => {
    if (!open) return;
    setTargetRegistryId(existingPatch?.registry_id ?? eligibleMods[0]?.registry_id ?? "");
    setSourceRegistryId(sourceOptions[0]?.registry_id ?? "vanilla");
    setFileSearch("");
    setSelectedRelpaths([]);
    setSubmitError(null);
  }, [open, existingPatch, eligibleMods, sourceOptions]);

  useEffect(() => {
    if (!open || !sourceRegistryId) {
      setFiles([]);
      return;
    }
    let cancelled = false;
    setLoadingFiles(true);
    setFilesError(null);
    api
      .getModFiles(sourceRegistryId, fileSearch.trim() || undefined, 500)
      .then((res) => {
        if (cancelled) return;
        setFiles(res.files);
      })
      .catch((err) => {
        if (cancelled) return;
        setFiles([]);
        setFilesError(err instanceof ApiError ? err.detail : "Failed to load source files.");
      })
      .finally(() => {
        if (!cancelled) setLoadingFiles(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, sourceRegistryId, fileSearch]);

  if (!open) return null;

  const toggleRelpath = (relpath: string) => {
    setSelectedRelpaths((prev) =>
      prev.includes(relpath) ? prev.filter((p) => p !== relpath) : [...prev, relpath],
    );
  };

  const canSubmit =
    !submitting &&
    selectedRelpaths.length > 0 &&
    Boolean(sourceRegistryId) &&
    (isAddMode || Boolean(targetRegistryId));

  const handleSubmit = async () => {
    if (!canSubmit) return;
    setSubmitting(true);
    setSubmitError(null);
    try {
      const entries: ExternalPatchPinEntryRequest[] = await Promise.all(
        selectedRelpaths.map(async (relpath) => {
          const entry_id = await externalFileEntryId(sourceRegistryId, relpath);
          const category = relpath.includes("/")
            ? relpath.slice(0, relpath.lastIndexOf("/")).toLowerCase()
            : "";
          if (isAddMode) {
            return {
              entry_id,
              source_registry_id: sourceRegistryId,
              source_relpath: relpath,
              tier: "file" as const,
              category,
              key: relpath.toLowerCase(),
              rule: "LOAD_ORDER",
            };
          }
          return {
            entry_id,
            tier: "file" as const,
            category,
            key: relpath.toLowerCase(),
            rule: "LOAD_ORDER",
            source_registry_id: sourceRegistryId,
            source_relpath: relpath,
          };
        }),
      );
      if (isAddMode && existingPatch) {
        await api.pinExternalPatch(existingPatch.track_id, { entries });
      } else {
        const mod = eligibleMods.find((m) => m.registry_id === targetRegistryId);
        await api.createExternalPatch({
          registry_id: targetRegistryId,
          name: mod?.name ?? targetRegistryId,
          entries,
        });
      }
      await onSaved();
      await onRefresh();
      onClose();
    } catch (err) {
      setSubmitError(
        err instanceof ApiError ? err.detail : "Failed to save external mod tracking.",
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <ModalShell
      ariaLabel={isAddMode ? "Pin more files" : "Track local mod"}
      onClose={onClose}
      closeDisabled={submitting}
      panelClassName="flex max-h-[85vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl border border-slate-700 bg-slate-900 shadow-2xl"
    >
      <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
        <h2 className="text-sm font-semibold text-slate-100">
          {isAddMode ? `Pin more files — ${existingPatch?.name}` : "Track Local Mod"}
        </h2>
        <button
          type="button"
          aria-label="Close"
          disabled={submitting}
          onClick={onClose}
          className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-200 disabled:opacity-40"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto p-4 text-xs">
        {!isAddMode && (
          <label className="block space-y-1">
            <span className="font-medium text-slate-300">External local mod</span>
            <select
              aria-label="External local mod"
              value={targetRegistryId}
              onChange={(e) => setTargetRegistryId(e.target.value)}
              className="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
            >
              {eligibleMods.length === 0 ? (
                <option value="">No eligible local mods</option>
              ) : (
                eligibleMods.map((m) => (
                  <option key={m.registry_id} value={m.registry_id}>
                    {m.name} ({m.registry_id})
                  </option>
                ))
              )}
            </select>
          </label>
        )}

        <label className="block space-y-1">
          <span className="font-medium text-slate-300">Source mod to pin from</span>
          <select
            aria-label="Source mod"
            value={sourceRegistryId}
            onChange={(e) => {
              setSourceRegistryId(e.target.value);
              setSelectedRelpaths([]);
            }}
            className="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
          >
            {sourceOptions.map((s) => (
              <option key={s.registry_id} value={s.registry_id}>
                {s.name} ({s.registry_id})
              </option>
            ))}
          </select>
        </label>

        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
          <input
            aria-label="Search source files"
            type="text"
            value={fileSearch}
            onChange={(e) => setFileSearch(e.target.value)}
            placeholder="Filter files by path..."
            className="w-full rounded border border-slate-700 bg-slate-950 py-1.5 pr-3 pl-8 text-xs text-slate-100 placeholder-slate-500"
          />
        </div>

        {filesError && (
          <div
            role="alert"
            className="rounded border border-rose-500/40 bg-rose-950/30 px-3 py-2 text-rose-200"
          >
            {filesError}
          </div>
        )}

        {submitError && (
          <div
            role="alert"
            className="rounded border border-rose-500/40 bg-rose-950/30 px-3 py-2 text-rose-200"
          >
            {submitError}
          </div>
        )}

        <div className="max-h-64 overflow-y-auto rounded-lg border border-slate-800 bg-slate-950/60">
          {loadingFiles ? (
            <div className="flex items-center justify-center gap-2 py-8 text-slate-400">
              <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
              Loading files...
            </div>
          ) : files.length === 0 ? (
            <div className="py-8 text-center text-slate-500">No matching files found.</div>
          ) : (
            <div className="divide-y divide-slate-800/70">
              {files.map((f) => {
                const checked = selectedRelpaths.includes(f.relpath);
                return (
                  <label
                    key={f.relpath}
                    className="flex cursor-pointer items-center gap-2 px-3 py-1.5 hover:bg-slate-900/80"
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleRelpath(f.relpath)}
                    />
                    <span className="truncate font-mono text-[11px] text-slate-200">
                      {f.relpath}
                    </span>
                  </label>
                );
              })}
            </div>
          )}
        </div>
      </div>

      <div className="flex items-center justify-between border-t border-slate-800 px-4 py-3 text-xs">
        <span className="text-slate-400">
          {selectedRelpaths.length} file{selectedRelpaths.length === 1 ? "" : "s"} selected
        </span>
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            className="rounded border border-slate-700 bg-slate-800 px-3 py-1.5 font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-40"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={!canSubmit}
            onClick={() => void handleSubmit()}
            className="inline-flex items-center gap-1.5 rounded bg-cyan-600 px-3 py-1.5 font-semibold text-white hover:bg-cyan-500 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {submitting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Plus className="h-3.5 w-3.5" />
            )}
            {isAddMode ? "Pin Selected Files" : "Track Mod"}
          </button>
        </div>
      </div>
    </ModalShell>
  );
}
