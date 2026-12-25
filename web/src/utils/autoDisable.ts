import type { AutoDisabledPatchDto } from "../api/types";

export function formatAutoDisabledPatchesWarning(patches: AutoDisabledPatchDto[]): string {
  if (patches.length === 0) return "";
  if (patches.length === 1) {
    const p = patches[0];
    if (p.active_source_names.length > 0) {
      return `Disabled patch "${p.name}" (missing: ${p.missing_source_names.join(", ")}). Warning: it still has active dependencies (${p.active_source_names.join(", ")}).`;
    }
    return `Disabled patch "${p.name}" (missing source mod: ${p.missing_source_names.join(", ")}).`;
  }
  const head = patches
    .slice(0, 2)
    .map((p) => `"${p.name}"`)
    .join(", ");
  const rest = patches.length - 2;
  const label = rest > 0 ? `${head}, and ${rest} more` : head;
  const base = `Disabled ${patches.length} patches (${label}) due to missing source mods.`;
  if (patches.some((p) => p.active_source_names.length > 0)) {
    return `${base} Warning: some still have active dependencies.`;
  }
  return base;
}
