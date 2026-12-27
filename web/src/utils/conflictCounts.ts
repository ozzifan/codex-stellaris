import type { StatusResponse } from "../api/types";

/** The unreviewed conflict count and its tooltip, shown on the tab and in the top bar. */
export function conflictCounts(status: StatusResponse | null): {
  unreviewed: number;
  title: string | undefined;
} {
  if (!status) return { unreviewed: 0, title: undefined };
  const unreviewed = status.unreviewed_mod_conflicts ?? status.mod_conflicts;
  return {
    unreviewed,
    title: `${unreviewed} unreviewed of ${status.non_identical_mod_conflicts ?? status.mod_conflicts} non-identical mod conflicts (${status.accepted_mod_conflicts ?? 0} accepted, ${status.mod_conflicts} total incl. identical)`,
  };
}
