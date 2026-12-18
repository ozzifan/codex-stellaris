import type { ModSummary } from "../api/types";

const VALID_WORKSHOP_ID = /^[1-9]\d*$/;
const UGC_REGISTRY_RE = /^(?:mod\/)?ugc_([1-9]\d*)\.mod$/i;

function normalizeValidId(raw: string | null | undefined): string | null {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  return VALID_WORKSHOP_ID.test(trimmed) ? trimmed : null;
}

/**
 * Resolve a positive numeric Steam Workshop ID from a mod summary or registry ID.
 * Precedence: mod.remote_file_id -> mod.steam.publishedfileid -> mod/ugc_<id>.mod.
 */
export function resolveSteamWorkshopId(
  registryId: string | null | undefined,
  mod?: Pick<ModSummary, "remote_file_id" | "steam"> | null,
): string | null {
  const fromRemote = normalizeValidId(mod?.remote_file_id);
  if (fromRemote) return fromRemote;

  const fromSteam = normalizeValidId(mod?.steam?.publishedfileid);
  if (fromSteam) return fromSteam;

  if (typeof registryId === "string") {
    const match = registryId.trim().match(UGC_REGISTRY_RE);
    if (match) return match[1];
  }

  return null;
}

/** Build the Steam client protocol URL for a Workshop item page. */
export function steamClientWorkshopUrl(workshopId: string): string {
  return `steam://url/CommunityFilePage/${workshopId}`;
}

/** Build the Steam Community HTTPS URL for a Workshop item page. */
export function steamWebWorkshopUrl(workshopId: string): string {
  return `https://steamcommunity.com/sharedfiles/filedetails/?id=${workshopId}`;
}
