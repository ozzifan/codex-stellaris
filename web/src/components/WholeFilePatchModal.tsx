import { useEffect, useMemo, useRef, useState } from "react";
import { Binary, Code2, FilePlus2, Loader2, Search, X } from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  CreatePatchEntryFromModResponse,
  ModFileItemDto,
  ModSummary,
  PatchSummary,
} from "../api/types";
import { formatBytes } from "./BackupsModal";
import { ModalShell } from "./ModalShell";

const NEW_PATCH_VALUE = "__new__";

interface WholeFilePatchModalProps {
  open: boolean;
  allMods: ModSummary[];
  patches: PatchSummary[];
  initialSourceRegistryId?: string | null;
  initialPatchSlug?: string | null;
  onClose: () => void;
  onAdded: (res: CreatePatchEntryFromModResponse) => Promise<void> | void;
  onNotify?: (kind: "ok" | "err" | "warn", text: string) => void;
}

export function WholeFilePatchModal({
  open,
  allMods,
  patches,
  initialSourceRegistryId = null,
  initialPatchSlug = null,
  onClose,
  onAdded,
  onNotify,
}: WholeFilePatchModalProps) {
  const [sourceRegistryId, setSourceRegistryId] = useState("");
  const [fileSearch, setFileSearch] = useState("");
  const [files, setFiles] = useState<ModFileItemDto[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [truncated, setTruncated] = useState(false);
  const [loadingFiles, setLoadingFiles] = useState(false);
  const [filesError, setFilesError] = useState<string | null>(null);
  const [selectedRelpath, setSelectedRelpath] = useState("");

  const [targetPatchSlug, setTargetPatchSlug] = useState("");
  const [newPatchName, setNewPatchName] = useState("");
  const [createdPatches, setCreatedPatches] = useState<Array<{ slug: string; name: string }>>([]);

  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [confirmReplace, setConfirmReplace] = useState<{
    slug: string;
    relpath: string;
    detail: string;
  } | null>(null);

  const wasOpenRef = useRef(false);

  const sortedMods = useMemo(
    () => [...allMods].sort((a, b) => a.name.localeCompare(b.name)),
    [allMods],
  );

  const patchOptions = useMemo(() => {
    const seen = new Set(patches.map((p) => p.slug));
    const extras = createdPatches.filter((p) => !seen.has(p.slug));
    return [
      ...patches.map((p) => ({ slug: p.slug, name: p.name })),
      ...extras,
    ];
  }, [patches, createdPatches]);

  useEffect(() => {
    const justOpened = open && !wasOpenRef.current;
    wasOpenRef.current = open;
    if (!justOpened) return;
    const defaultMod =
      initialSourceRegistryId || sortedMods[0]?.registry_id || "";
    const defaultPatch =
      initialPatchSlug && patches.some((p) => p.slug === initialPatchSlug)
        ? initialPatchSlug
        : patches[0]?.slug ?? NEW_PATCH_VALUE;
    setSourceRegistryId(defaultMod);
    setFileSearch("");
    setSelectedRelpath("");
    setTargetPatchSlug(defaultPatch);
    setNewPatchName("");
    setCreatedPatches([]);
    setSubmitError(null);
    setConfirmReplace(null);
  }, [open, initialSourceRegistryId, initialPatchSlug, sortedMods, patches]);

  useEffect(() => {
    if (!open || !sourceRegistryId) {
      setFiles([]);
      setTotalCount(0);
      setTruncated(false);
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
        setTotalCount(res.total_count);
        setTruncated(res.truncated);
        setSelectedRelpath((prev) =>
          prev && res.files.some((f) => f.relpath === prev) ? prev : "",
        );
      })
      .catch((err) => {
        if (cancelled) return;
        setFiles([]);
        setTotalCount(0);
        setTruncated(false);
        setSelectedRelpath("");
        setFilesError(err instanceof ApiError ? err.detail : "Failed to load mod files.");
      })
      .finally(() => {
        if (!cancelled) setLoadingFiles(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, sourceRegistryId, fileSearch]);

  if (!open) return null;

  const isCreatingNew = targetPatchSlug === NEW_PATCH_VALUE;
  const canSubmit =
    Boolean(sourceRegistryId) &&
    Boolean(selectedRelpath) &&
    (isCreatingNew ? Boolean(newPatchName.trim()) : Boolean(targetPatchSlug)) &&
    !submitting;

  const submitWithSlug = async (slug: string, relpath: string, replace: boolean) => {
    setSubmitting(true);
    setSubmitError(null);
    try {
      const res = await api.createPatchEntryFromMod(slug, {
        source_registry_id: sourceRegistryId,
        source_relpath: relpath,
        ...(replace ? { replace: true } : {}),
      });
      setConfirmReplace(null);
      onNotify?.(
        "ok",
        res.replaced
          ? `Replaced whole-file override "${relpath}" in patch "${slug}".`
          : `Added whole-file override "${relpath}" to patch "${slug}".`,
      );
      await onAdded(res);
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.code === "entry_exists") {
        setConfirmReplace({ slug, relpath, detail: err.detail });
      } else {
        setSubmitError(
          err instanceof ApiError ? err.detail : "Failed to add whole file to patch.",
        );
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canSubmit) return;
    setSubmitError(null);
    setConfirmReplace(null);
    if (isCreatingNew) {
      setSubmitting(true);
      try {
        const created = await api.createPatch({ name: newPatchName.trim() });
        const createdSlug = created.meta.slug;
        setCreatedPatches((prev) =>
          prev.some((p) => p.slug === createdSlug)
            ? prev
            : [...prev, { slug: createdSlug, name: created.meta.name }],
        );
        setTargetPatchSlug(createdSlug);
        await submitWithSlug(createdSlug, selectedRelpath, false);
      } catch (err) {
        setSubmitting(false);
        setSubmitError(
          err instanceof ApiError ? err.detail : "Failed to create patch.",
        );
      }
      return;
    }
    await submitWithSlug(targetPatchSlug, selectedRelpath, false);
  };

  return (
    <ModalShell
      ariaLabel="Add Whole File to Patch"
      onClose={onClose}
      closeDisabled={submitting}
      backdropClassName="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm"
      panelClassName="flex max-h-[85vh] w-full max-w-2xl flex-col rounded-xl border border-slate-700 bg-slate-900 p-5 shadow-2xl"
    >
      <form onSubmit={(e) => void handleSubmit(e)} className="flex min-h-0 flex-1 flex-col gap-4 text-xs">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            <FilePlus2 className="h-4 w-4 text-cyan-400" />
            <div>
              <h2 className="text-sm font-semibold text-slate-100">Override Whole File in Patch</h2>
              <p className="text-[11px] text-slate-400">
                Always overrides at the file&apos;s exact original path.
              </p>
            </div>
          </div>
          <button
            type="button"
            aria-label="Close whole-file patch dialog"
            disabled={submitting}
            onClick={onClose}
            className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-50"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label htmlFor="wf-source-mod" className="mb-1 block text-[11px] font-medium text-slate-300">
              Source mod
            </label>
            <select
              id="wf-source-mod"
              value={sourceRegistryId}
              onChange={(e) => {
                setSourceRegistryId(e.target.value);
                setSelectedRelpath("");
                setConfirmReplace(null);
              }}
              className="w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
            >
              {sortedMods.length === 0 ? (
                <option value="">No mods installed</option>
              ) : (
                sortedMods.map((m) => (
                  <option key={m.registry_id} value={m.registry_id}>
                    {m.name}
                  </option>
                ))
              )}
            </select>
          </div>

          <div>
            <label htmlFor="wf-target-patch" className="mb-1 block text-[11px] font-medium text-slate-300">
              Target patch
            </label>
            <select
              id="wf-target-patch"
              value={targetPatchSlug}
              onChange={(e) => {
                setTargetPatchSlug(e.target.value);
                setConfirmReplace(null);
              }}
              className="w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
            >
              {patchOptions.map((p) => (
                <option key={p.slug} value={p.slug}>
                  {p.name} ({p.slug})
                </option>
              ))}
              <option value={NEW_PATCH_VALUE}>+ Create new patch…</option>
            </select>
          </div>
        </div>

        {isCreatingNew && (
          <div>
            <label htmlFor="wf-new-patch-name" className="mb-1 block text-[11px] font-medium text-slate-300">
              New patch name
            </label>
            <input
              id="wf-new-patch-name"
              type="text"
              value={newPatchName}
              onChange={(e) => setNewPatchName(e.target.value)}
              placeholder="e.g. My Whole-File Fixes"
              className="w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
            />
          </div>
        )}

        <div className="flex min-h-0 flex-1 flex-col gap-2">
          <div className="flex items-center justify-between gap-2">
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
              <input
                type="text"
                aria-label="Search mod files"
                value={fileSearch}
                onChange={(e) => setFileSearch(e.target.value)}
                placeholder="Filter files by path (e.g. common/buildings, gfx/)"
                className="w-full rounded-md border border-slate-700 bg-slate-950 py-1.5 pr-3 pl-8 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
              />
            </div>
            <span className="shrink-0 font-mono text-[10px] text-slate-400">
              {truncated ? `Showing ${files.length} of ${totalCount}` : `${totalCount} files`}
            </span>
          </div>

          <div className="min-h-[200px] flex-1 overflow-y-auto rounded-md border border-slate-800 bg-slate-950/70">
            {loadingFiles ? (
              <div className="flex items-center justify-center gap-2 py-12 text-slate-400">
                <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
                Loading files…
              </div>
            ) : filesError ? (
              <div className="p-4 text-rose-300">{filesError}</div>
            ) : files.length === 0 ? (
              <div className="py-12 text-center text-slate-500">No matching files found.</div>
            ) : (
              <ul className="divide-y divide-slate-800/70">
                {files.map((file) => {
                  const selected = selectedRelpath === file.relpath;
                  return (
                    <li key={file.relpath}>
                      <button
                        type="button"
                        onClick={() => {
                          setSelectedRelpath(file.relpath);
                          setConfirmReplace(null);
                        }}
                        className={`flex w-full items-center justify-between gap-3 px-3 py-2 text-left transition-colors ${
                          selected
                            ? "bg-cyan-500/15 text-cyan-100"
                            : "text-slate-200 hover:bg-slate-800/70"
                        }`}
                      >
                        <span className="min-w-0 flex-1 truncate font-mono text-[11px]">
                          {file.relpath}
                        </span>
                        <span className="flex shrink-0 items-center gap-2">
                          <span
                            className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium ${
                              file.is_text
                                ? "border-sky-500/35 bg-sky-500/10 text-sky-300"
                                : "border-amber-500/35 bg-amber-500/10 text-amber-300"
                            }`}
                          >
                            {file.is_text ? (
                              <Code2 className="h-2.5 w-2.5" />
                            ) : (
                              <Binary className="h-2.5 w-2.5" />
                            )}
                            {file.is_text ? "Text" : "Binary"}
                          </span>
                          <span className="w-16 text-right font-mono text-[10px] text-slate-400">
                            {formatBytes(file.size)}
                          </span>
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </div>

        {confirmReplace && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-amber-500/40 bg-amber-950/30 px-3 py-2 text-[11px] text-amber-200"
          >
            <span>{confirmReplace.detail}</span>
            <button
              type="button"
              disabled={submitting}
              onClick={() =>
                void submitWithSlug(confirmReplace.slug, confirmReplace.relpath, true)
              }
              className="rounded-md bg-amber-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-amber-500 disabled:opacity-50"
            >
              Replace existing entry
            </button>
          </div>
        )}

        {submitError && (
          <div
            role="alert"
            className="rounded-md border border-rose-500/40 bg-rose-950/40 px-3 py-2 text-[11px] text-rose-200"
          >
            {submitError}
          </div>
        )}

        <div className="flex justify-end gap-2">
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            className="rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-700 disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={!canSubmit}
            className="inline-flex items-center gap-1.5 rounded-md bg-cyan-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
          >
            {submitting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            Add Whole File to Patch
          </button>
        </div>
      </form>
    </ModalShell>
  );
}
