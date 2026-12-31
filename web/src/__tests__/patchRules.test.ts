import { describe, expect, it } from "vitest";
import { RULE_OPTIONS } from "../components/conflicts/ConflictFilterBar";
import {
  NON_PATCHABLE_RULES,
  TRUNCATION_BLOCK_REASON,
  TRUNCATION_FOLDERS,
  isNonPatchableObjectTarget,
  isTruncationFolder,
  isTruncationPatchTarget,
} from "../utils/patchRules";

describe("patchRules truncation helpers", () => {
  it("includes FIOS_TRUNCATE in NON_PATCHABLE_RULES and TRUNCATION_FOLDERS", () => {
    expect(NON_PATCHABLE_RULES.has("FIOS_TRUNCATE")).toBe(true);
    expect(TRUNCATION_FOLDERS).toContain("common/solar_system_initializers");
    expect(TRUNCATION_BLOCK_REASON).toContain("~zz_restore.txt");
  });

  it("matches truncation folders case-insensitively with normalized slashes", () => {
    expect(isTruncationFolder("common/solar_system_initializers")).toBe(true);
    expect(isTruncationFolder("/common\\Solar_System_Initializers/")).toBe(true);
    expect(isTruncationFolder("common/solar_system_initializers/00_a.txt")).toBe(true);
    expect(isTruncationFolder("common/solar_system_initializers_extra")).toBe(false);
    expect(isTruncationFolder("common/buildings")).toBe(false);
    expect(isTruncationFolder(null)).toBe(false);
  });

  it("classifies truncation and non-patchable object targets", () => {
    expect(isTruncationPatchTarget("FIOS_TRUNCATE", "common/buildings")).toBe(true);
    expect(isTruncationPatchTarget("FIOS", "common/solar_system_initializers")).toBe(true);
    expect(isTruncationPatchTarget("FIOS", "events")).toBe(false);

    expect(isNonPatchableObjectTarget("FIOS_TRUNCATE", "common/buildings")).toBe(true);
    expect(isNonPatchableObjectTarget("FIOS", "common/solar_system_initializers")).toBe(true);
    expect(isNonPatchableObjectTarget("MERGE", "common/on_actions")).toBe(true);
    expect(isNonPatchableObjectTarget("LIOS", "common/buildings")).toBe(false);
  });

  it("includes FIOS_TRUNCATE in ConflictFilterBar RULE_OPTIONS", () => {
    expect(RULE_OPTIONS).toContainEqual({
      value: "FIOS_TRUNCATE",
      label: "FIOS_TRUNCATE (Truncating)",
    });
  });
});
