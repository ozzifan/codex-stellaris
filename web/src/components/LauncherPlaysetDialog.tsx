import type { LauncherPlaysetMatch } from "../api/types";
import { ModalShell } from "./ModalShell";

interface LauncherPlaysetDialogProps {
  playsetName: string;
  matches: LauncherPlaysetMatch[];
  /** Receives the id of the launcher playset to use, or "new". */
  onChoose: (choice: string) => void;
  onClose: () => void;
}

const CHOICE_CLASS =
  "block w-full rounded-lg border border-slate-700 bg-slate-950/60 px-3 py-2.5 text-left hover:border-cyan-500/50 hover:bg-slate-800";

function describe({ mod_count, created_on }: LauncherPlaysetMatch): string {
  const mods = `${mod_count} ${mod_count === 1 ? "mod" : "mods"}`;
  const created = created_on ? new Date(created_on) : null;
  return created && !Number.isNaN(created.getTime())
    ? `${mods}, created ${created.toLocaleDateString(undefined, { dateStyle: "medium" })}`
    : mods;
}

export function LauncherPlaysetDialog({
  playsetName,
  matches,
  onChoose,
  onClose,
}: LauncherPlaysetDialogProps) {
  const isPlural = matches.length > 1;
  const title = isPlural
    ? "Use an existing launcher playset?"
    : "Use the existing launcher playset?";

  return (
    <ModalShell
      ariaLabel={title}
      onClose={onClose}
      panelClassName="flex max-h-[88vh] w-full max-w-lg flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl"
    >
      <div className="space-y-3 overflow-y-auto p-5 text-xs text-slate-300">
        <h2 className="text-sm font-semibold text-slate-100">{title}</h2>
        <p>
          {isPlural
            ? `The Paradox Launcher already has ${matches.length} playsets named "${playsetName}". Codex does not know whether it created them.`
            : `The Paradox Launcher already has a playset named "${playsetName}". Codex does not know whether it created it.`}
        </p>
        {matches.map((match) => (
          <button
            key={match.id}
            type="button"
            onClick={() => onChoose(match.id)}
            className={CHOICE_CLASS}
          >
            <span className="block font-medium text-slate-100">Use existing: {describe(match)}</span>
            <span className="mt-0.5 block text-[11px] text-slate-400">
              Replaces its mod list with this playset. A backup is made first.
            </span>
          </button>
        ))}
        <button type="button" onClick={() => onChoose("new")} className={CHOICE_CLASS}>
          <span className="block font-medium text-slate-100">Create a separate playset</span>
          <span className="mt-0.5 block text-[11px] text-slate-400">
            {isPlural
              ? `Leaves the existing ones alone. The launcher will list ${matches.length + 1} playsets with this name.`
              : "Leaves the existing one alone. The launcher will list two playsets with this name."}
          </span>
        </button>
      </div>
      <div className="flex justify-end border-t border-slate-800 px-5 py-3">
        {/* Focused first, so that a stray Enter changes nothing. */}
        <button
          type="button"
          autoFocus
          onClick={onClose}
          className="rounded-md border border-slate-700 px-3 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-800"
        >
          Cancel
        </button>
      </div>
    </ModalShell>
  );
}
