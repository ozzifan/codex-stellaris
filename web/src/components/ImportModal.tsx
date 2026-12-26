import { useEffect, useState } from "react";
import { ModalShell } from "./ModalShell";
import { AlertCircle, CheckCircle2, FileJson, FolderInput, Globe, X } from "lucide-react";
import { api, ApiError } from "../api/client";
import type { ParadoxPlaysetsResponse } from "../api/types";

export type ImportMode = "paradox" | "collection" | "json";

interface ImportModalProps {
  open: boolean;
  initialMode: ImportMode;
  onClose: () => void;
  onImported: (message: string) => Promise<void>;
}

export function ImportModal({
  open,
  initialMode,
  onClose,
  onImported,
}: ImportModalProps) {
  const [mode, setMode] = useState<ImportMode>(initialMode);
  const [paradoxData, setParadoxData] = useState<ParadoxPlaysetsResponse | null>(null);
  const [paradoxSource, setParadoxSource] = useState<"sqlite" | "dlc_load">("sqlite");
  const [selectedPlaysetId, setSelectedPlaysetId] = useState<string>("");
  const [customName, setCustomName] = useState<string>("");
  const [activateAfter, setActivateAfter] = useState<boolean>(true);

  const [collectionInput, setCollectionInput] = useState<string>("");
  const [jsonText, setJsonText] = useState<string>("");

  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [importNotes, setImportNotes] = useState<string[] | null>(null);

  useEffect(() => {
    if (!open) return;
    setMode(initialMode);
    setErrorMsg(null);
    setImportNotes(null);
    setCustomName("");
  }, [open, initialMode]);

  useEffect(() => {
    if (!open || mode !== "paradox") return;
    let cancelled = false;
    api
      .getParadoxPlaysets()
      .then((res) => {
        if (cancelled) return;
        setParadoxData(res);
        if (res.sqlite_playsets.length > 0) {
          const active = res.sqlite_playsets.find((p) => p.is_active) ?? res.sqlite_playsets[0];
          setSelectedPlaysetId(active.id);
          setParadoxSource("sqlite");
        } else if (res.dlc_load_available) {
          setParadoxSource("dlc_load");
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setErrorMsg(err instanceof Error ? err.message : "Failed to inspect Paradox playsets.");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [open, mode]);

  if (!open) return null;

  const handleJsonFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const text = await file.text();
      setJsonText(text);
      setErrorMsg(null);
    } catch {
      setErrorMsg("Could not read selected JSON file.");
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setErrorMsg(null);
    setImportNotes(null);

    try {
      if (mode === "paradox") {
        const ps = await api.importParadoxPlayset({
          source: paradoxSource,
          playset_id: paradoxSource === "sqlite" && selectedPlaysetId ? selectedPlaysetId : undefined,
          name: customName.trim() || undefined,
          activate: activateAfter,
        });
        await onImported(`Imported Paradox playset "${ps.name}".`);
        onClose();
      } else if (mode === "collection") {
        if (!collectionInput.trim()) {
          setErrorMsg("Enter a Steam Workshop collection URL or numeric ID.");
          setSubmitting(false);
          return;
        }
        const res = await api.importCollection({
          collection: collectionInput.trim(),
          name: customName.trim() || undefined,
          activate: activateAfter,
        });
        await onImported(`Imported Steam collection "${res.playset.name}".`);
        if (res.missing_ids.length > 0 || res.warnings.length > 0) {
          const notes: string[] = [];
          if (res.missing_ids.length > 0) {
            notes.push(
              `${res.missing_ids.length} workshop mod(s) are not installed locally: ${res.missing_ids.join(", ")}`,
            );
          }
          notes.push(...res.warnings);
          setImportNotes(notes);
        } else {
          onClose();
        }
      } else {
        let parsed: Record<string, unknown>;
        try {
          parsed = JSON.parse(jsonText) as Record<string, unknown>;
        } catch {
          setErrorMsg("Invalid JSON syntax. Paste a valid Paradox or Irony playset JSON.");
          setSubmitting(false);
          return;
        }
        const typedName = customName.trim();
        const ps = await api.importJsonPlayset({
          data: typedName ? { ...parsed, name: typedName } : parsed,
          activate: activateAfter,
        });
        await onImported(`Imported JSON playset "${ps.name}".`);
        onClose();
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMsg(err.detail);
      } else {
        setErrorMsg(err instanceof Error ? err.message : "Import failed.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <ModalShell
      ariaLabel="Import Playset"
      onClose={onClose}
      closeDisabled={submitting}
      backdropClassName="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
      panelClassName="w-full max-w-xl rounded-xl border border-slate-700 bg-slate-900 shadow-2xl"
    >
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
          <h2 className="text-sm font-semibold text-slate-100">Import Playset</h2>
          <button
            aria-label="Close"
            type="button"
            onClick={onClose}
            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Mode tabs */}
        <div className="flex border-b border-slate-800 px-5 pt-2">
          <button
            type="button"
            onClick={() => {
              setMode("paradox");
              setErrorMsg(null);
            }}
            className={`inline-flex items-center gap-1.5 border-b-2 px-3 py-2 text-xs font-medium ${
              mode === "paradox"
                ? "border-cyan-400 text-cyan-300"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <FolderInput className="h-3.5 w-3.5" />
            From Paradox Launcher
          </button>
          <button
            type="button"
            onClick={() => {
              setMode("collection");
              setErrorMsg(null);
            }}
            className={`inline-flex items-center gap-1.5 border-b-2 px-3 py-2 text-xs font-medium ${
              mode === "collection"
                ? "border-cyan-400 text-cyan-300"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <Globe className="h-3.5 w-3.5" />
            Steam Collection
          </button>
          <button
            type="button"
            onClick={() => {
              setMode("json");
              setErrorMsg(null);
            }}
            className={`inline-flex items-center gap-1.5 border-b-2 px-3 py-2 text-xs font-medium ${
              mode === "json"
                ? "border-cyan-400 text-cyan-300"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <FileJson className="h-3.5 w-3.5" />
            Paradox / Irony JSON
          </button>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4 p-5">
          {errorMsg && (
            <div className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-950/50 p-3 text-xs text-rose-200">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
              <span>{errorMsg}</span>
            </div>
          )}

          {importNotes && (
            <div className="space-y-1.5 rounded-lg border border-amber-500/40 bg-amber-950/40 p-3 text-xs text-amber-200">
              <div className="flex items-center gap-1.5 font-semibold text-amber-300">
                <CheckCircle2 className="h-4 w-4" />
                Collection imported with notes:
              </div>
              <ul className="list-disc space-y-1 pl-5">
                {importNotes.map((n, idx) => (
                  <li key={idx}>{n}</li>
                ))}
              </ul>
            </div>
          )}

          {mode === "paradox" && (
            <div className="space-y-3">
              <div className="flex gap-3">
                <label className="flex flex-1 cursor-pointer items-center gap-2 rounded-lg border border-slate-700 bg-slate-950 p-3 text-xs">
                  <input
                    type="radio"
                    name="paradoxSource"
                    checked={paradoxSource === "sqlite"}
                    onChange={() => setParadoxSource("sqlite")}
                    className="accent-cyan-500"
                  />
                  <div>
                    <div className="font-medium text-slate-100">launcher-v2.sqlite</div>
                    <div className="text-[11px] text-slate-400">
                      {paradoxData?.sqlite_playsets.length ?? 0} playset(s) found
                    </div>
                  </div>
                </label>

                <label className="flex flex-1 cursor-pointer items-center gap-2 rounded-lg border border-slate-700 bg-slate-950 p-3 text-xs">
                  <input
                    type="radio"
                    name="paradoxSource"
                    checked={paradoxSource === "dlc_load"}
                    onChange={() => setParadoxSource("dlc_load")}
                    disabled={!paradoxData?.dlc_load_available}
                    className="accent-cyan-500"
                  />
                  <div>
                    <div className="font-medium text-slate-100">dlc_load.json</div>
                    <div className="text-[11px] text-slate-400">
                      {paradoxData?.dlc_load_available ? "Available" : "Not found"}
                    </div>
                  </div>
                </label>
              </div>

              {paradoxSource === "sqlite" && (
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-300">
                    SQLite Playset
                  </label>
                  <select
                    aria-label="Launcher playset" value={selectedPlaysetId}
                    onChange={(e) => setSelectedPlaysetId(e.target.value)}
                    className="w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                  >
                    {(paradoxData?.sqlite_playsets ?? []).length === 0 ? (
                      <option value="">No SQLite playsets available</option>
                    ) : (
                      paradoxData?.sqlite_playsets.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name} ({p.mod_count} mods){p.is_active ? " [Active]" : ""}
                        </option>
                      ))
                    )}
                  </select>
                </div>
              )}
            </div>
          )}

          {mode === "collection" && (
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-300">
                Steam Workshop Collection URL or ID
              </label>
              <input
                type="text"
                value={collectionInput}
                onChange={(e) => setCollectionInput(e.target.value)}
                placeholder="https://steamcommunity.com/sharedfiles/filedetails/?id=..."
                className="w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
              />
            </div>
          )}

          {mode === "json" && (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <label className="text-xs font-medium text-slate-300">
                  Paste JSON or Load File
                </label>
                <label className="cursor-pointer rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-[11px] text-slate-200 hover:bg-slate-700">
                  Choose .json file
                  <input
                    type="file"
                    accept=".json,application/json"
                    onChange={(e) => void handleJsonFile(e)}
                    className="hidden"
                  />
                </label>
              </div>
              <textarea
                rows={7}
                aria-label="Playset JSON" value={jsonText}
                onChange={(e) => setJsonText(e.target.value)}
                placeholder='{"game": "stellaris", "name": "My Playset", "mods": [...]}'
                className="w-full rounded-md border border-slate-700 bg-slate-950 p-3 font-mono text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
              />
            </div>
          )}

          <div>
            <label className="mb-1 block text-xs font-medium text-slate-300">
              Playset Name (optional)
            </label>
            <input
              type="text"
              aria-label="Playset name" value={customName}
              onChange={(e) => setCustomName(e.target.value)}
              placeholder="Leave blank to use source name"
              className="w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
            />
          </div>

          <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-300">
            <input
              type="checkbox"
              checked={activateAfter}
              onChange={(e) => setActivateAfter(e.target.checked)}
              className="accent-cyan-500"
            />
            Activate playset immediately after import
          </label>

          <div className="flex justify-end gap-2 border-t border-slate-800 pt-3">
            <button
              type="button"
              onClick={onClose}
              className="rounded-md border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-700"
            >
              {importNotes ? "Done" : "Cancel"}
            </button>
            {!importNotes && (
              <button
                type="submit"
                disabled={submitting}
                className="rounded-md bg-cyan-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
              >
                {submitting ? "Importing..." : "Import"}
              </button>
            )}
          </div>
        </form>
    </ModalShell>
  );
}
