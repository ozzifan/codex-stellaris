/** Merge rules whose folders the backend refuses to patch one object at a time. */
export const NON_PATCHABLE_RULES: ReadonlySet<string> = new Set([
  "MERGE",
  "DUPL",
  "REPLACE_PATH",
  "FIOS_TRUNCATE",
]);

/** Folders where hitting a duplicate object ID stops the engine from reading the rest of the file. */
export const TRUNCATION_FOLDERS: readonly string[] = ["common/solar_system_initializers"];

/** Matches backend `rules.TRUNCATION_ADVICE` verbatim. */
export const TRUNCATION_BLOCK_REASON =
  "The game stops reading a file at the first system that an earlier file already defines, " +
  "so a new file here can remove other systems. To restore lost systems without changing any " +
  "winner, copy them into a file whose name sorts last " +
  "(e.g. common/solar_system_initializers/~zz_restore.txt). To change which version wins, " +
  "use full-file overrides under the original paths: put the version you want in the " +
  "earliest file that defines the system, and remove that system from every later file.";

export function isTruncationFolder(categoryOrPath: string | null | undefined): boolean {
  const norm = (categoryOrPath ?? "").replace(/\\/g, "/").replace(/^\/+|\/+$/g, "").toLowerCase();
  if (!norm) return false;
  return TRUNCATION_FOLDERS.some((folder) => norm === folder || norm.startsWith(`${folder}/`));
}

export function isTruncationPatchTarget(
  rule: string | null | undefined,
  category: string | null | undefined,
): boolean {
  return (rule ?? "").trim().toUpperCase() === "FIOS_TRUNCATE" || isTruncationFolder(category);
}

export function isNonPatchableObjectTarget(
  rule: string | null | undefined,
  category: string | null | undefined,
): boolean {
  return (
    NON_PATCHABLE_RULES.has((rule ?? "").trim().toUpperCase()) || isTruncationFolder(category)
  );
}

/** Whether a registry ID belongs to an internal Codex: Stellaris patch mod. */
export function isCodexPatch(registryId: string): boolean {
  return registryId.startsWith("mod/codex_patch_") && registryId.endsWith(".mod");
}
