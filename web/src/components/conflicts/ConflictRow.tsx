import { ArrowUpDown, Check, FileSearch, RotateCcw } from "lucide-react";
import type {
  ConflictRecordDto,
  ConflictScope,
  ProvenanceEntryDto,
} from "../../api/types";
import { isNonPatchableObjectTarget } from "../../utils/patchRules";
import { EXPECTED_HINT } from "./ConflictFilterBar";

function scopeBadge(scope: ConflictScope): { label: string; cls: string } {
  switch (scope) {
    case "mod_conflict":
      return {
        label: "Mod Conflict",
        cls: "border-amber-500/40 bg-amber-500/15 text-amber-300",
      };
    case "vanilla_override":
      return {
        label: "Vanilla Override",
        cls: "border-sky-500/40 bg-sky-500/15 text-sky-300",
      };
    case "vanilla_wins":
      return {
        label: "Vanilla Wins",
        cls: "border-rose-500/40 bg-rose-500/15 text-rose-300",
      };
    case "additive_merge":
      return {
        label: "Additive Merge",
        cls: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
      };
    case "duplicate_ok":
      return {
        label: "Duplicate OK",
        cls: "border-slate-600 bg-slate-800 text-slate-300",
      };
  }
}

function rulePillClass(rule: string): string {
  switch (rule.toUpperCase()) {
    case "LIOS":
    case "LOCA_REPLACE":
      return "border-violet-500/40 bg-violet-500/15 text-violet-300";
    case "FIOS":
    case "LOCA_ORDINARY":
      return "border-cyan-500/40 bg-cyan-500/15 text-cyan-300";
    case "FIOS_TRUNCATE":
      return "border-rose-500/40 bg-rose-500/15 text-rose-300";
    case "LOAD_ORDER":
      return "border-amber-500/40 bg-amber-500/15 text-amber-300";
    case "REPLACE_PATH":
      return "border-rose-500/40 bg-rose-500/15 text-rose-300";
    case "MERGE":
      return "border-emerald-500/40 bg-emerald-500/15 text-emerald-300";
    default:
      return "border-slate-600 bg-slate-800 text-slate-300";
  }
}

function isEligibleReorderMod(entry: ProvenanceEntryDto | undefined): entry is ProvenanceEntryDto {
  if (!entry) return false;
  if (entry.layer_index <= 0) return false;
  const reg = entry.registry_id.toLowerCase();
  if (!reg || reg === "vanilla") return false;
  if (reg.startsWith("mod/codex_patch_") || reg.startsWith("codex_patch_")) return false;
  return true;
}

interface ConflictRowProps {
  conflict: ConflictRecordDto;
  selected: boolean;
  busy: boolean;
  activePlaysetSlug?: string | null;
  onToggleSelect: (conflictId: string) => void;
  onToggleAccept: (conflict: ConflictRecordDto) => void;
  onOpenReorder: (
    conflict: ConflictRecordDto,
    winner: ProvenanceEntryDto,
    eligibleLosers: ProvenanceEntryDto[],
  ) => void;
  onSelectConflict: (conflict: ConflictRecordDto) => void;
}

export function ConflictRow({
  conflict: c,
  selected,
  busy,
  activePlaysetSlug,
  onToggleSelect,
  onToggleAccept,
  onOpenReorder,
  onSelectConflict,
}: ConflictRowProps) {
  const sBadge = scopeBadge(c.scope);
  const isAccepted = Boolean(c.accepted);
  const winner =
    c.timeline.find((e) => e.layer_index === c.winner_layer && e.status === "winner") ??
    c.timeline.find((e) => e.layer_index === c.winner_layer) ??
    c.timeline.find((e) => e.status === "winner");

  const losers = c.timeline.filter(
    (e) => e.status !== "truncated" && c.losing_layers.includes(e.layer_index),
  );
  const loserNames = losers.map((l) => l.mod_name);
  const loserSummary =
    loserNames.length === 0
      ? "—"
      : loserNames.length <= 2
        ? loserNames.join(", ")
        : `${loserNames.slice(0, 2).join(", ")} +${loserNames.length - 2} more`;

  const eligibleLosers: ProvenanceEntryDto[] = [];
  if (isEligibleReorderMod(winner)) {
    const seenRegs = new Set<string>();
    for (const entry of losers) {
      if (
        isEligibleReorderMod(entry) &&
        entry.registry_id !== winner.registry_id &&
        !seenRegs.has(entry.registry_id)
      ) {
        seenRegs.add(entry.registry_id);
        eligibleLosers.push(entry);
      }
    }
  }

  const canFlipOrder =
    Boolean(activePlaysetSlug) &&
    c.tier === "file" &&
    c.rule.toUpperCase() === "LOAD_ORDER" &&
    isEligibleReorderMod(winner) &&
    eligibleLosers.length > 0;

  const inspectLabel =
    !c.identical && !(c.tier === "object" && isNonPatchableObjectTarget(c.rule, c.category))
      ? "Inspect / Patch"
      : "Inspect Diff";

  const hasBadges = isAccepted || c.expected || Boolean(c.patched_by && c.patched_by.length > 0);

  return (
    <tr
      onClick={() => onSelectConflict(c)}
      className={`cursor-pointer transition hover:bg-slate-800/50 ${
        isAccepted ? "opacity-70" : ""
      }`}
    >
      <td
        className="w-9 px-3 py-2.5 align-top"
        onClick={(e) => e.stopPropagation()}
      >
        <input
          type="checkbox"
          aria-label={`Select conflict ${c.key}`}
          checked={selected}
          onChange={() => onToggleSelect(c.conflict_id)}
          className="mt-0.5 h-3.5 w-3.5 rounded border-slate-600 bg-slate-950 text-cyan-500 focus:ring-cyan-500"
        />
      </td>

      <td className="max-w-xs px-3 py-2.5 align-top">
        <div className="truncate font-mono font-medium text-slate-100" title={c.key}>
          {c.key}
        </div>
        <div className="mt-0.5 truncate font-mono text-[11px] text-slate-400">
          {c.category}
        </div>
        {hasBadges && (
          <div className="mt-1 flex flex-wrap gap-1">
            {isAccepted && (
              <span className="rounded border border-emerald-500/40 bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300">
                Accepted
              </span>
            )}
            {c.expected && (
              <span
                title={EXPECTED_HINT}
                className="rounded border border-sky-500/40 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-medium text-sky-300"
              >
                Expected
              </span>
            )}
            {c.patched_by?.map((p) => (
              <span
                key={`${p.slug}-${p.entry_id}`}
                className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${
                  p.deployed
                    ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                    : "border-cyan-500/40 bg-cyan-500/15 text-cyan-300"
                }`}
              >
                Patched ({p.name})
              </span>
            ))}
          </div>
        )}
      </td>

      <td className="whitespace-nowrap px-3 py-2.5 align-top">
        <div className="flex items-center gap-1.5">
          <span className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${sBadge.cls}`}>
            {sBadge.label}
          </span>
          <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
            {c.tier}
          </span>
        </div>
      </td>

      <td className="max-w-[200px] px-3 py-2.5 align-top">
        <div className="truncate font-medium text-emerald-300" title={winner?.mod_name}>
          {winner ? winner.mod_name : `Layer ${c.winner_layer}`}
        </div>
        {winner && (
          <div className="mt-0.5 font-mono text-[10px] text-slate-500">
            {winner.layer_index === 0 ? "Vanilla (L0)" : `L${winner.layer_index}`}
          </div>
        )}
      </td>

      <td className="max-w-[220px] px-3 py-2.5 align-top">
        <div className="truncate text-slate-300" title={loserNames.join(", ")}>
          {loserSummary}
        </div>
        {losers.length > 0 && (
          <div className="mt-0.5 text-[10px] text-slate-500">
            {losers.length} layer{losers.length === 1 ? "" : "s"}
          </div>
        )}
      </td>

      <td className="max-w-sm px-3 py-2.5 align-top">
        <div className="flex items-start gap-2">
          <span
            title={c.resolution_reason}
            className={`shrink-0 rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${rulePillClass(c.rule)}`}
          >
            {c.rule}
          </span>
          <span
            className="line-clamp-2 text-[11px] text-slate-400"
            title={c.resolution_reason}
          >
            {c.resolution_reason}
          </span>
        </div>
      </td>

      <td
        className="whitespace-nowrap px-4 py-2.5 text-right align-top"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="inline-flex flex-wrap items-center justify-end gap-1.5">
          <button
            type="button"
            disabled={busy}
            onClick={() => onToggleAccept(c)}
            className={`inline-flex items-center gap-1 rounded border px-2 py-1 text-[11px] font-medium transition disabled:opacity-40 ${
              isAccepted
                ? "border-amber-500/40 bg-amber-500/10 text-amber-200 hover:bg-amber-500/20"
                : "border-emerald-500/40 bg-emerald-500/10 text-emerald-200 hover:bg-emerald-500/20"
            }`}
          >
            {isAccepted ? (
              <>
                <RotateCcw className="h-3 w-3" />
                Unaccept
              </>
            ) : (
              <>
                <Check className="h-3 w-3" />
                Accept
              </>
            )}
          </button>

          {canFlipOrder && winner && (
            <button
              type="button"
              disabled={busy}
              onClick={() => onOpenReorder(c, winner, eligibleLosers)}
              className="inline-flex items-center gap-1 rounded border border-amber-500/40 bg-amber-500/15 px-2 py-1 text-[11px] font-medium text-amber-200 hover:bg-amber-500/25 disabled:opacity-40"
            >
              <ArrowUpDown className="h-3 w-3" />
              Flip Order…
            </button>
          )}

          <button
            type="button"
            onClick={() => onSelectConflict(c)}
            className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700"
          >
            <FileSearch className="h-3 w-3 text-cyan-400" />
            {inspectLabel}
          </button>
        </div>
      </td>
    </tr>
  );
}
