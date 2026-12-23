import type { LinkMoveDto, PairOutcomeDto } from "../api/types";

export function formatLinkMovesSummary(linkMoves: LinkMoveDto[] | undefined): string {
  if (!linkMoves || linkMoves.length === 0) return "";
  const first = linkMoves[0];
  if (linkMoves.length === 1) {
    return `Moved ${first.mod_name} below ${first.anchor_mod_name} (linked)`;
  }
  const extra = linkMoves.length - 1;
  return `Moved ${first.mod_name} below ${first.anchor_mod_name} (+${extra} more linked)`;
}

export function appendLinkMovesSummary(
  baseMessage: string,
  linkMoves: LinkMoveDto[] | undefined,
): string {
  const summary = formatLinkMovesSummary(linkMoves);
  return summary ? `${baseMessage} ${summary}` : baseMessage;
}

export function formatPairOutcomeToast(
  modName: string,
  targetName: string,
  outcome: PairOutcomeDto,
  options?: { simpleMode?: boolean },
): string {
  if (options?.simpleMode) {
    return `${modName} now always loads after ${targetName}.`;
  }
  if (!outcome.both_enabled) {
    return `${modName} now always loads after ${targetName}.`;
  }
  if (outcome.total === 0) {
    return `${modName} now always loads after ${targetName} (no conflicts between them).`;
  }
  let msg = `${modName} now wins ${outcome.a_wins} of ${outcome.total} conflict(s) with ${targetName}.`;
  if (outcome.b_wins_needs_patch > 0) {
    msg += ` ${outcome.b_wins_needs_patch} decided by file name or first-wins rule (need a patch).`;
  }
  if (outcome.other_wins > 0) {
    msg += ` ${outcome.other_wins} won by another mod.`;
  }
  if (outcome.winners_changed === 0) {
    msg += " Link changed no conflict winners.";
  }
  return msg;
}
