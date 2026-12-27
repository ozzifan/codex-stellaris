/** Merge rules whose folders the backend refuses to patch one object at a time. */
export const NON_PATCHABLE_RULES: ReadonlySet<string> = new Set(["MERGE", "DUPL", "REPLACE_PATH"]);
