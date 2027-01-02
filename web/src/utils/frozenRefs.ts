import type { PlaysetItemDto } from "../api/types";

const UGC_REGISTRY_RE = /^ugc_([1-9]\d*)\.mod$/i;
const PATCH_REGISTRY_RE = /^codex_patch_([a-z0-9][a-z0-9_-]*)\.mod$/;

/** Mirror of `stellaris_codex.frozen_refs.expected_store_key_for_registry_id`. */
export function expectedStoreKeyForRegistryId(
  registryId: string | null | undefined,
): string | null {
  if (typeof registryId !== "string" || registryId.slice(0, 4).toLowerCase() !== "mod/") {
    return null;
  }
  const filename = registryId.slice(4);
  const ugcMatch = UGC_REGISTRY_RE.exec(filename);
  if (ugcMatch) {
    return ugcMatch[1];
  }
  const patchMatch = PATCH_REGISTRY_RE.exec(filename);
  if (patchMatch) {
    return `patch_${patchMatch[1]}`;
  }
  return null;
}

export function isPatchStoreKey(storeKey: string): boolean {
  return storeKey.startsWith("patch_");
}

export function countPinnedMods(items: readonly PlaysetItemDto[] | undefined): number {
  return (items ?? []).filter((item) => item.type === "mod" && item.frozen_ref).length;
}
