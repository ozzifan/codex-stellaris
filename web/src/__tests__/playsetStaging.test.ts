import { describe, expect, it, vi } from "vitest";
import type { ModSummary, PlaysetItemDto, PlaysetSummary } from "../api/types";
import {
  alignSharedModToLeftNeighbor,
  CODEX_PATCH_ID_RE,
  computeStageComparison,
  findDefaultTailInsertIndex,
  insertOrMoveModsIntoStage,
  makeModItemDto,
  makeSeparatorItemDto,
  pickSmartDefaultLeftSlug,
  sanitizeStageItems,
  stageMissingMods,
  stageSingleLeftMod,
  suggestMergedPlaysetName,
} from "../utils/playsetStaging";

function makeModSummary(registryId: string, name?: string): ModSummary {
  return {
    registry_id: registryId,
    name: name ?? `Mod ${registryId}`,
    supported_version: "4.3.*",
    version_status: "compatible",
    remote_file_id: null,
    tags: [],
    picture: null,
    version: "1.0.0",
    path: `mod/${registryId}`,
    archive: null,
    is_archive: false,
    replace_path: [],
    dependencies: [],
    parse_warnings: [],
    steam: null,
    is_outdated: false,
    win_count: 0,
    loss_count: 0,
  };
}

function buildModsMap(ids: string[]): Map<string, ModSummary> {
  return new Map(ids.map((id) => [id, makeModSummary(id)]));
}

describe("playsetStaging utilities", () => {
  describe("makeModItemDto, makeSeparatorItemDto & sanitizeStageItems", () => {
    it("populates all 8 PlaysetItemDto fields, deduplicates mods on first occurrence, and assigns unique separator IDs", () => {
      const modDto = makeModItemDto("mod/ugc_100.mod", false, "keep disabled");
      expect(modDto).toEqual({
        type: "mod",
        registry_id: "mod/ugc_100.mod",
        enabled: false,
        note: "keep disabled",
        id: null,
        title: null,
        collapsed: false,
        color: null,
        frozen_ref: null,
      });
      expect(Object.keys(modDto).sort()).toEqual([
        "collapsed",
        "color",
        "enabled",
        "frozen_ref",
        "id",
        "note",
        "registry_id",
        "title",
        "type",
      ]);

      const sepDto = makeSeparatorItemDto("UI & Graphics", null, "cyan", true);
      expect(sepDto.type).toBe("separator");
      expect(sepDto.registry_id).toBeNull();
      expect(sepDto.enabled).toBe(true);
      expect(sepDto.note).toBe("");
      expect(typeof sepDto.id).toBe("string");
      expect((sepDto.id ?? "").length).toBeGreaterThan(0);
      expect(sepDto.title).toBe("UI & Graphics");
      expect(sepDto.collapsed).toBe(true);
      expect(sepDto.color).toBe("cyan");

      const dirtyItems: PlaysetItemDto[] = [
        {
          type: "separator",
          registry_id: "stale",
          enabled: false,
          note: "stale",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
        {
          type: "separator",
          registry_id: null,
          enabled: true,
          note: "",
          id: "sep-1",
          title: "Core",
          collapsed: false,
          color: "emerald",
        },
        {
          type: "mod",
          registry_id: "mod/a.mod",
          enabled: false,
          note: "first-note",
          id: "junk",
          title: "junk",
          collapsed: true,
          color: "rose",
        },
        {
          type: "separator",
          registry_id: null,
          enabled: true,
          note: "",
          id: "sep-1",
          title: "Duplicate Sep ID",
          collapsed: true,
          color: null,
        },
        {
          type: "separator",
          registry_id: null,
          enabled: true,
          note: "",
          id: "   ",
          title: "Blank Sep ID",
          collapsed: false,
          color: "amber",
        },
        {
          type: "mod",
          registry_id: "mod/a.mod",
          enabled: true,
          note: "duplicate-should-drop",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
        {
          type: "mod",
          registry_id: "mod/b.mod",
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        },
      ];

      const sanitized = sanitizeStageItems(dirtyItems);
      const modItems = sanitized.filter((i) => i.type === "mod");
      const sepItems = sanitized.filter((i) => i.type === "separator");

      expect(modItems).toHaveLength(2);
      expect(modItems[0]).toEqual({
        type: "mod",
        registry_id: "mod/a.mod",
        enabled: false,
        note: "first-note",
        id: null,
        title: null,
        collapsed: false,
        color: null,
        frozen_ref: null,
      });
      expect(modItems[1].registry_id).toBe("mod/b.mod");

      expect(sepItems).toHaveLength(4);
      // Preserves legitimate first occurrence of "sep-1" without collision from earlier blank separator
      expect(sepItems[1].id).toBe("sep-1");
      expect(sepItems[0].title).toBe("");
      expect(sepItems[0].registry_id).toBeNull();
      const sepIds = sepItems.map((s) => s.id);
      expect(sepIds.every((id) => typeof id === "string" && id.trim().length > 0)).toBe(true);
      expect(new Set(sepIds).size).toBe(4);
    });

    it("generates collision-resistant separator IDs across sessions using crypto.randomUUID with timestamp+counter fallback", () => {
      const uuidRe =
        /^sep-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

      const sepA = makeSeparatorItemDto("Section A");
      const sepB = makeSeparatorItemDto("Section B", "   ");
      expect(sepA.id).toMatch(uuidRe);
      expect(sepB.id).toMatch(uuidRe);
      expect(sepA.id).not.toBe(sepB.id);

      // Hydrating a playset with persisted sep-auto-1 and adding a new separator never collides
      const hydrated = sanitizeStageItems([
        makeSeparatorItemDto("Legacy Auto", "sep-auto-1"),
        makeModItemDto("mod/a.mod"),
      ]);
      const addedSep = makeSeparatorItemDto("New Section");
      expect(hydrated[0].id).toBe("sep-auto-1");
      expect(addedSep.id).not.toBe("sep-auto-1");
      expect(new Set([...hydrated.map((i) => i.id), addedSep.id].filter(Boolean)).size).toBe(2);

      // Fallback when crypto.randomUUID is unavailable
      try {
        vi.stubGlobal("crypto", undefined);
        const fb1 = makeSeparatorItemDto("Fallback 1");
        const fb2 = makeSeparatorItemDto("Fallback 2");
        expect(fb1.id).toMatch(/^sep-[a-z0-9]+-\d+$/);
        expect(fb2.id).toMatch(/^sep-[a-z0-9]+-\d+$/);
        expect(fb1.id).not.toBe(fb2.id);
      } finally {
        vi.unstubAllGlobals();
      }
    });
  });

  describe("computeStageComparison", () => {
    it("keeps stageDelta clean when stagedRight equals baseRight and tracks removed, toggled, separator edits/reorders, and uninstalled counts", () => {
      const leftItems = [
        makeModItemDto("mod/left_only_1.mod"),
        makeModItemDto("mod/shared.mod", false),
      ];
      const baseRightItems = [
        makeSeparatorItemDto("Foundation", "sep-foundation", "cyan"),
        makeModItemDto("mod/shared.mod", true),
        makeModItemDto("mod/right_only.mod", true),
        makeSeparatorItemDto("Gameplay", "sep-gameplay", "amber"),
        makeModItemDto("mod/uninstalled_right.mod", true),
      ];
      const modsById = buildModsMap([
        "mod/left_only_1.mod",
        "mod/shared.mod",
        "mod/right_only.mod",
      ]);

      // Clean baseline even though leftItems differs completely
      const cleanComp = computeStageComparison({
        leftItems,
        baseRightItems,
        stagedRightItems: sanitizeStageItems(baseRightItems),
        modsById,
      });
      expect(cleanComp.stageDelta).toEqual({
        totalMods: 3,
        enabledMods: 3,
        added: 0,
        moved: 0,
        toggled: 0,
        removed: 0,
        separatorChanged: false,
        isDirty: false,
        notInstalledStagedCount: 1,
      });
      expect(cleanComp.rightByRegId.get("mod/uninstalled_right.mod")?.installed).toBe(false);
      expect(cleanComp.rightByRegId.get("mod/shared.mod")?.installed).toBe(true);

      // Removing a Right-only mod + toggling shared mod
      const removedAndToggled = [
        makeSeparatorItemDto("Foundation", "sep-foundation", "cyan"),
        makeModItemDto("mod/shared.mod", false),
        makeSeparatorItemDto("Gameplay", "sep-gameplay", "amber"),
        makeModItemDto("mod/uninstalled_right.mod", true),
      ];
      const editedComp = computeStageComparison({
        leftItems,
        baseRightItems,
        stagedRightItems: removedAndToggled,
        modsById,
      });
      expect(editedComp.stageDelta.removed).toBe(1);
      expect(editedComp.stageDelta.toggled).toBe(1);
      expect(editedComp.stageDelta.added).toBe(0);
      expect(editedComp.stageDelta.moved).toBe(0);
      expect(editedComp.stageDelta.isDirty).toBe(true);
      expect(editedComp.rightByRegId.get("mod/shared.mod")?.toggled).toBe(true);
      expect(editedComp.rightByRegId.get("mod/shared.mod")?.changed).toBe(true);

      // Editing a separator title sets separatorChanged & isDirty
      const sepRenamed = baseRightItems.map((item) =>
        item.id === "sep-foundation" ? { ...item, title: "Core Foundation" } : { ...item },
      );
      const sepRenamedComp = computeStageComparison({
        leftItems,
        baseRightItems,
        stagedRightItems: sepRenamed,
        modsById,
      });
      expect(sepRenamedComp.stageDelta.separatorChanged).toBe(true);
      expect(sepRenamedComp.stageDelta.isDirty).toBe(true);

      // Removing a separator sets separatorChanged & isDirty
      const sepRemoved = baseRightItems.filter((item) => item.id !== "sep-gameplay");
      const sepRemovedComp = computeStageComparison({
        leftItems,
        baseRightItems,
        stagedRightItems: sepRemoved,
        modsById,
      });
      expect(sepRemovedComp.stageDelta.separatorChanged).toBe(true);
      expect(sepRemovedComp.stageDelta.isDirty).toBe(true);

      // Reordering a separator across mods (without changing mod order) sets separatorChanged & isDirty
      const sepReordered = [
        makeSeparatorItemDto("Foundation", "sep-foundation", "cyan"),
        makeModItemDto("mod/shared.mod", true),
        makeSeparatorItemDto("Gameplay", "sep-gameplay", "amber"),
        makeModItemDto("mod/right_only.mod", true),
        makeModItemDto("mod/uninstalled_right.mod", true),
      ];
      const sepReorderedComp = computeStageComparison({
        leftItems,
        baseRightItems,
        stagedRightItems: sepReordered,
        modsById,
      });
      expect(sepReorderedComp.stageDelta.moved).toBe(0);
      expect(sepReorderedComp.stageDelta.separatorChanged).toBe(true);
      expect(sepReorderedComp.stageDelta.isDirty).toBe(true);

      // Raw legacy id:null or whitespace/duplicate separator IDs in baseRightItems vs sanitized stagedRightItems stays clean
      const rawLegacyBase: PlaysetItemDto[] = [
        {
          type: "separator",
          registry_id: null,
          enabled: true,
          note: "",
          id: null,
          title: "Legacy Null Sep",
          collapsed: false,
          color: "cyan",
        },
        makeModItemDto("mod/shared.mod", true),
        {
          type: "separator",
          registry_id: null,
          enabled: true,
          note: "",
          id: "  sep-padded  ",
          title: "Padded Sep",
          collapsed: false,
          color: "amber",
        },
        makeModItemDto("mod/right_only.mod", true),
      ];
      const legacyCleanComp = computeStageComparison({
        leftItems,
        baseRightItems: rawLegacyBase,
        stagedRightItems: sanitizeStageItems(rawLegacyBase),
        modsById,
      });
      expect(legacyCleanComp.stageDelta.separatorChanged).toBe(false);
      expect(legacyCleanComp.stageDelta.isDirty).toBe(false);
    });

    it("uses LIS for relative-order detection while preserving 1-based rank parity in diffSummary", () => {
      const sharedIds = Array.from({ length: 20 }, (_, i) => `m${i + 1}`);
      const prependedIds = ["x1", "x2", "x3"];
      const modsById = buildModsMap([...sharedIds, ...prependedIds]);

      const leftItems = sharedIds.map((id) => makeModItemDto(id));
      const stagedWithPrepended = [
        ...prependedIds.map((id) => makeModItemDto(id)),
        ...sharedIds.map((id) => makeModItemDto(id)),
      ];

      const prependedComp = computeStageComparison({
        leftItems,
        baseRightItems: stagedWithPrepended,
        stagedRightItems: stagedWithPrepended,
        modsById,
        leftLabel: "Reference Collection",
        rightLabel: "Staged Active",
      });

      expect(prependedComp.leftCounts).toEqual({
        all: 20,
        onlyLeft: 0,
        reordered: 0,
        addedToStage: 0,
      });
      for (const id of sharedIds) {
        expect(prependedComp.leftByRegId.get(id)?.status).toBe("in_both_same");
      }
      // Classic 1-based rank parity with stellaris_codex/playsets/diff.py
      expect(prependedComp.diffSummary.left_label).toBe("Reference Collection");
      expect(prependedComp.diffSummary.right_label).toBe("Staged Active");
      expect(prependedComp.diffSummary.added).toHaveLength(3);
      expect(prependedComp.diffSummary.moved).toHaveLength(20);
      expect(prependedComp.diffSummary.moved[0]).toMatchObject({
        registry_id: "m1",
        left_pos: 1,
        right_pos: 4,
        delta: 3,
      });

      // Move m15 before m2: only m15 should be flagged "in_both_reordered"
      const reorderedIds = [
        "m1",
        "m15",
        ...sharedIds.filter((id) => id !== "m1" && id !== "m15"),
      ];
      const stagedWithM15Moved = reorderedIds.map((id) => makeModItemDto(id));
      const m15Comp = computeStageComparison({
        leftItems,
        baseRightItems: stagedWithM15Moved,
        stagedRightItems: stagedWithM15Moved,
        modsById,
      });

      expect(m15Comp.leftCounts.reordered).toBe(1);
      expect(m15Comp.leftByRegId.get("m15")?.status).toBe("in_both_reordered");
      for (const id of sharedIds.filter((x) => x !== "m15")) {
        expect(m15Comp.leftByRegId.get(id)?.status).toBe("in_both_same");
      }

      // Newly staged mod from Left gets "added_to_stage" on Left and added: true on Right
      const leftWithExtra = [...leftItems, makeModItemDto("extra_left")];
      const baseWithoutExtra = sharedIds.map((id) => makeModItemDto(id));
      const stagedWithExtra = [...baseWithoutExtra, makeModItemDto("extra_left")];
      const addedStageComp = computeStageComparison({
        leftItems: leftWithExtra,
        baseRightItems: baseWithoutExtra,
        stagedRightItems: stagedWithExtra,
        modsById,
      });
      expect(addedStageComp.leftByRegId.get("extra_left")?.status).toBe("added_to_stage");
      expect(addedStageComp.leftCounts.addedToStage).toBe(1);
      expect(addedStageComp.stageDelta.added).toBe(1);
    });
  });

  describe("findDefaultTailInsertIndex & insertOrMoveModsIntoStage", () => {
    it("matches Codex patch IDs and computes tail insertion index before trailing patches and patch-only separators", () => {
      expect(CODEX_PATCH_ID_RE.test("mod/codex_patch_merged.mod")).toBe(true);
      expect(CODEX_PATCH_ID_RE.test("CODEX_PATCH_ALPHA.mod")).toBe(true);
      expect(CODEX_PATCH_ID_RE.test("mod/ugc_12345.mod")).toBe(false);

      // No trailing patches -> end of list
      const regularOnly = [
        makeSeparatorItemDto("Core", "sep-core"),
        makeModItemDto("mod/m1.mod"),
        makeModItemDto("mod/m2.mod"),
      ];
      expect(findDefaultTailInsertIndex(regularOnly)).toBe(3);

      // Plain trailing Codex patches -> before first trailing patch
      const plainTrailingPatches = [
        makeModItemDto("mod/m1.mod"),
        makeModItemDto("mod/m2.mod"),
        makeModItemDto("mod/codex_patch_a.mod"),
        makeModItemDto("codex_patch_b.mod"),
      ];
      expect(findDefaultTailInsertIndex(plainTrailingPatches)).toBe(2);

      // Trailing "Patches" separator heading only Codex patches -> before the "Patches" separator
      const withPatchesHeader = [
        makeModItemDto("mod/m1.mod"),
        makeModItemDto("mod/m2.mod"),
        makeSeparatorItemDto("Patches", "sep-patches"),
        makeModItemDto("mod/codex_patch_a.mod"),
        makeModItemDto("codex_patch_b.mod"),
      ];
      expect(findDefaultTailInsertIndex(withPatchesHeader)).toBe(2);

      // Trailing empty separator after trailing Codex patches -> before the trailing patches (and before that empty separator)
      const withTrailingEmptySepAfterPatches = [
        makeModItemDto("mod/m1.mod"),
        makeModItemDto("mod/codex_patch_a.mod"),
        makeSeparatorItemDto("Trailing Empty", "sep-empty"),
      ];
      expect(findDefaultTailInsertIndex(withTrailingEmptySepAfterPatches)).toBe(1);
    });

    it("preserves incoming Left order and enabled:false for new mods while repositioning existing Right mods with their Right enabled/note intact", () => {
      const staged: PlaysetItemDto[] = [
        makeSeparatorItemDto("Core", "sep-core"),
        makeModItemDto("mod/r1.mod", true, "r1-note"),
        makeModItemDto("mod/shared.mod", false, "keep-right-note"),
        makeModItemDto("mod/r2.mod", true, ""),
        makeModItemDto("mod/codex_patch_a.mod", true, ""),
      ];

      // Multi-select drop in Left top-to-bottom order at { kind: "end" }
      const next = insertOrMoveModsIntoStage(
        staged,
        [
          { registry_id: "mod/new_disabled.mod", enabled: false, note: "from-left" },
          { registry_id: "mod/shared.mod", enabled: true, note: "left-note-ignored" },
          { registry_id: "mod/new_enabled.mod", enabled: true },
        ],
        { kind: "end" },
      );

      expect(next.filter((i) => i.type === "mod").map((i) => i.registry_id)).toEqual([
        "mod/r1.mod",
        "mod/r2.mod",
        "mod/new_disabled.mod",
        "mod/shared.mod",
        "mod/new_enabled.mod",
        "mod/codex_patch_a.mod",
      ]);

      const newDisabled = next.find((i) => i.registry_id === "mod/new_disabled.mod");
      expect(newDisabled?.enabled).toBe(false);
      expect(newDisabled?.note).toBe("from-left");

      const repositionedShared = next.find((i) => i.registry_id === "mod/shared.mod");
      expect(repositionedShared?.enabled).toBe(false);
      expect(repositionedShared?.note).toBe("keep-right-note");
    });

    it("splices at true stagedItems index for before/after drops (filtered view) and appends properly on section drops", () => {
      // Simulate filtered Right view where only indices 1 (m1) and 4 (m4) were visible
      const staged: PlaysetItemDto[] = [
        makeSeparatorItemDto("Sec A", "sep-a"), // 0
        makeModItemDto("mod/m1.mod"), // 1 (visible)
        makeModItemDto("mod/m2.mod"), // 2 (hidden by filter)
        makeSeparatorItemDto("Sec B", "sep-b"), // 3
        makeModItemDto("mod/m4.mod"), // 4 (visible)
        makeModItemDto("mod/codex_patch_final.mod"), // 5
      ];

      const beforeM4 = insertOrMoveModsIntoStage(
        staged,
        [{ registry_id: "mod/inserted.mod" }],
        { kind: "before", itemIndex: 4 },
      );
      expect(beforeM4.map((i) => i.registry_id ?? i.id)).toEqual([
        "sep-a",
        "mod/m1.mod",
        "mod/m2.mod",
        "sep-b",
        "mod/inserted.mod",
        "mod/m4.mod",
        "mod/codex_patch_final.mod",
      ]);

      // Repositioning m1 (index 1) after m4 (true index 4) accounts for m1's removal before index 4
      const moveM1AfterM4 = insertOrMoveModsIntoStage(
        staged,
        [{ registry_id: "mod/m1.mod" }],
        { kind: "after", itemIndex: 4 },
      );
      expect(moveM1AfterM4.map((i) => i.registry_id ?? i.id)).toEqual([
        "sep-a",
        "mod/m2.mod",
        "sep-b",
        "mod/m4.mod",
        "mod/m1.mod",
        "mod/codex_patch_final.mod",
      ]);

      // Section drop onto Sec A (index 0) appends before Sec B
      const dropSecA = insertOrMoveModsIntoStage(
        staged,
        [{ registry_id: "mod/sec_a_tail.mod" }],
        { kind: "section", separatorIndex: 0 },
      );
      expect(dropSecA.map((i) => i.registry_id ?? i.id)).toEqual([
        "sep-a",
        "mod/m1.mod",
        "mod/m2.mod",
        "mod/sec_a_tail.mod",
        "sep-b",
        "mod/m4.mod",
        "mod/codex_patch_final.mod",
      ]);

      // Section drop onto final section Sec B (index 3) appends before trailing Codex patch
      const dropSecB = insertOrMoveModsIntoStage(
        staged,
        [{ registry_id: "mod/sec_b_tail.mod" }],
        { kind: "section", separatorIndex: 3 },
      );
      expect(dropSecB.map((i) => i.registry_id ?? i.id)).toEqual([
        "sep-a",
        "mod/m1.mod",
        "mod/m2.mod",
        "sep-b",
        "mod/m4.mod",
        "mod/sec_b_tail.mod",
        "mod/codex_patch_final.mod",
      ]);
    });
  });

  describe("non-drag staging actions, smart default Left picker & merged naming", () => {
    it("stageMissingMods stages only only_left mods from a mixed selection, leaving shared mods untouched", () => {
      const leftItems = [
        makeModItemDto("mod/shared_1.mod"),
        makeModItemDto("mod/missing_1.mod", false),
        makeModItemDto("mod/shared_2.mod"),
        makeModItemDto("mod/missing_2.mod", true),
      ];
      const stagedItems = [
        makeSeparatorItemDto("Core", "sep-core"),
        makeModItemDto("mod/shared_1.mod"),
        makeSeparatorItemDto("Addons", "sep-addons"),
        makeModItemDto("mod/shared_2.mod"),
        makeModItemDto("mod/codex_patch_z.mod"),
      ];

      const result = stageMissingMods({
        leftItems,
        stagedItems,
        selectedRegistryIds: new Set([
          "mod/shared_1.mod",
          "mod/missing_1.mod",
          "mod/shared_2.mod",
          "mod/missing_2.mod",
        ]),
        targetSeparatorId: "sep-core",
      });

      expect(result.map((i) => i.registry_id ?? i.id)).toEqual([
        "sep-core",
        "mod/shared_1.mod",
        "mod/missing_1.mod",
        "mod/missing_2.mod",
        "sep-addons",
        "mod/shared_2.mod",
        "mod/codex_patch_z.mod",
      ]);
      expect(result.find((i) => i.registry_id === "mod/missing_1.mod")?.enabled).toBe(false);
    });

    it("stageSingleLeftMod inserts into pinned separator when set, or right after nearest preceding shared Left neighbor when unpinned", () => {
      const leftItems = [
        makeModItemDto("mod/first_missing.mod"),
        makeModItemDto("mod/shared_a.mod"),
        makeModItemDto("mod/skipped_missing.mod"),
        makeModItemDto("mod/target_missing.mod", false),
        makeModItemDto("mod/shared_b.mod"),
      ];
      const stagedItems = [
        makeSeparatorItemDto("Core", "sep-core"),
        makeModItemDto("mod/shared_a.mod"),
        makeSeparatorItemDto("Extra", "sep-extra"),
        makeModItemDto("mod/shared_b.mod"),
        makeModItemDto("mod/codex_patch_1.mod"),
      ];

      // Unpinned: nearest preceding shared Left neighbor of target_missing is shared_a
      const unpinned = stageSingleLeftMod({
        leftItems,
        stagedItems,
        registryId: "mod/target_missing.mod",
        targetSeparatorId: null,
      });
      expect(unpinned.map((i) => i.registry_id ?? i.id)).toEqual([
        "sep-core",
        "mod/shared_a.mod",
        "mod/target_missing.mod",
        "sep-extra",
        "mod/shared_b.mod",
        "mod/codex_patch_1.mod",
      ]);
      expect(unpinned.find((i) => i.registry_id === "mod/target_missing.mod")?.enabled).toBe(
        false,
      );

      // Unpinned with no preceding shared neighbor: falls back to tail before trailing patches
      const unpinnedFirst = stageSingleLeftMod({
        leftItems,
        stagedItems,
        registryId: "mod/first_missing.mod",
        targetSeparatorId: null,
      });
      expect(unpinnedFirst.map((i) => i.registry_id ?? i.id)).toEqual([
        "sep-core",
        "mod/shared_a.mod",
        "sep-extra",
        "mod/shared_b.mod",
        "mod/first_missing.mod",
        "mod/codex_patch_1.mod",
      ]);

      // Pinned to sep-extra: appends to sep-extra (before trailing Codex patch)
      const pinned = stageSingleLeftMod({
        leftItems,
        stagedItems,
        registryId: "mod/target_missing.mod",
        targetSeparatorId: "sep-extra",
      });
      expect(pinned.map((i) => i.registry_id ?? i.id)).toEqual([
        "sep-core",
        "mod/shared_a.mod",
        "sep-extra",
        "mod/shared_b.mod",
        "mod/target_missing.mod",
        "mod/codex_patch_1.mod",
      ]);

      // Codex patch mod without a pinned section always stages at tail ({ kind: "end" }), never mid-list after a preceding neighbor
      const leftWithPatch = [
        makeModItemDto("mod/a.mod"),
        makeModItemDto("mod/b.mod"),
        makeModItemDto("mod/codex_patch_left.mod"),
      ];
      const rightWithMoreMods = [
        makeModItemDto("mod/a.mod"),
        makeModItemDto("mod/b.mod"),
        makeModItemDto("mod/c.mod"),
        makeModItemDto("mod/d.mod"),
        makeModItemDto("mod/codex_patch_right.mod"),
      ];
      const stagedPatch = stageSingleLeftMod({
        leftItems: leftWithPatch,
        stagedItems: rightWithMoreMods,
        registryId: "mod/codex_patch_left.mod",
        targetSeparatorId: null,
      });
      expect(stagedPatch.map((i) => i.registry_id)).toEqual([
        "mod/a.mod",
        "mod/b.mod",
        "mod/c.mod",
        "mod/d.mod",
        "mod/codex_patch_left.mod",
        "mod/codex_patch_right.mod",
      ]);

      // Should Fix #1: "+ Stage" on a regular mod whose preceding Left neighbor is a trailing Codex patch
      // must skip the patch neighbor and never place the regular mod after trailing Codex patches.
      const leftPatchBeforeB = [
        makeModItemDto("mod/a.mod"),
        makeModItemDto("mod/codex_patch_x.mod"),
        makeModItemDto("mod/b.mod"),
      ];
      const rightWithPatchX = [
        makeModItemDto("mod/a.mod"),
        makeModItemDto("mod/c.mod"),
        makeModItemDto("mod/codex_patch_x.mod"),
      ];
      const stagedBAfterA = stageSingleLeftMod({
        leftItems: leftPatchBeforeB,
        stagedItems: rightWithPatchX,
        registryId: "mod/b.mod",
        targetSeparatorId: null,
      });
      expect(stagedBAfterA.map((i) => i.registry_id)).toEqual([
        "mod/a.mod",
        "mod/b.mod",
        "mod/c.mod",
        "mod/codex_patch_x.mod",
      ]);

      // Should Fix #2: Section drop or pinned section when a section contains a trailing Codex patch
      // followed by another trailing separator must insert BEFORE the Codex patch, not after it.
      const sectionWithTrailingPatchAndSep = [
        makeSeparatorItemDto("Section A", "sep-a"),
        makeModItemDto("mod/a1.mod"),
        makeModItemDto("mod/codex_patch_1.mod"),
        makeSeparatorItemDto("Section T", "sep-t"),
      ];
      const droppedOnSecA = insertOrMoveModsIntoStage(
        sectionWithTrailingPatchAndSep,
        [{ registry_id: "mod/new_in_a.mod" }],
        { kind: "section", separatorIndex: 0 },
      );
      expect(droppedOnSecA.map((i) => i.registry_id ?? i.id)).toEqual([
        "sep-a",
        "mod/a1.mod",
        "mod/new_in_a.mod",
        "mod/codex_patch_1.mod",
        "sep-t",
      ]);

      // Minor #5: "+ Stage" on a Codex patch ignores a mid-list pinned section and goes to tail,
      // and "Stage Missing" partitions Codex patches after regular mods rather than interleaving mid-list.
      const midPinnedStage = [
        makeSeparatorItemDto("Core", "sep-core"),
        makeModItemDto("mod/a.mod"),
        makeSeparatorItemDto("Extras", "sep-extra"),
        makeModItemDto("mod/b.mod"),
        makeModItemDto("mod/codex_patch_right.mod"),
      ];
      const patchStagedWhileCorePinned = stageSingleLeftMod({
        leftItems: [makeModItemDto("mod/a.mod"), makeModItemDto("mod/codex_patch_left.mod")],
        stagedItems: midPinnedStage,
        registryId: "mod/codex_patch_left.mod",
        targetSeparatorId: "sep-core",
      });
      expect(patchStagedWhileCorePinned.map((i) => i.registry_id ?? i.id)).toEqual([
        "sep-core",
        "mod/a.mod",
        "sep-extra",
        "mod/b.mod",
        "mod/codex_patch_left.mod",
        "mod/codex_patch_right.mod",
      ]);

      const mixedMissingBatch = stageMissingMods({
        leftItems: [
          makeModItemDto("mod/reg1.mod"),
          makeModItemDto("mod/codex_patch_mid.mod"),
          makeModItemDto("mod/reg2.mod"),
        ],
        stagedItems: midPinnedStage,
        selectedRegistryIds: new Set([
          "mod/reg1.mod",
          "mod/codex_patch_mid.mod",
          "mod/reg2.mod",
        ]),
        targetSeparatorId: "sep-core",
      });
      expect(mixedMissingBatch.map((i) => i.registry_id ?? i.id)).toEqual([
        "sep-core",
        "mod/a.mod",
        "mod/reg1.mod",
        "mod/reg2.mod",
        "sep-extra",
        "mod/b.mod",
        "mod/codex_patch_mid.mod",
        "mod/codex_patch_right.mod",
      ]);

      // Minor #9: Newly staged mods appended at the end do NOT push untouched pre-existing shared mods into "Order Differs"
      const leftWithLeadingMissing = [
        makeModItemDto("mod/x1.mod"),
        makeModItemDto("mod/x2.mod"),
        makeModItemDto("mod/x3.mod"),
        makeModItemDto("mod/x4.mod"),
        makeModItemDto("mod/x5.mod"),
        makeModItemDto("mod/a.mod"),
        makeModItemDto("mod/b.mod"),
      ];
      const baseAB = [makeModItemDto("mod/a.mod"), makeModItemDto("mod/b.mod")];
      const stagedABThenX = [
        ...baseAB,
        makeModItemDto("mod/x1.mod"),
        makeModItemDto("mod/x2.mod"),
        makeModItemDto("mod/x3.mod"),
        makeModItemDto("mod/x4.mod"),
        makeModItemDto("mod/x5.mod"),
      ];
      const cmpUntouchedAB = computeStageComparison({
        leftItems: leftWithLeadingMissing,
        baseRightItems: baseAB,
        stagedRightItems: stagedABThenX,
        modsById: new Map(),
      });
      expect(cmpUntouchedAB.leftCounts.reordered).toBe(0);
      expect(cmpUntouchedAB.leftByRegId.get("mod/a.mod")?.status).toBe("in_both_same");
      expect(cmpUntouchedAB.leftByRegId.get("mod/b.mod")?.status).toBe("in_both_same");
    });

    it("alignSharedModToLeftNeighbor moves an out-of-order shared mod after its preceding shared neighbor or before the first shared neighbor", () => {
      const leftItems = [
        makeModItemDto("mod/m1.mod"),
        makeModItemDto("mod/m2.mod"),
        makeModItemDto("mod/m3.mod"),
      ];

      // m3 is currently at top; nearest preceding shared Left neighbor is m2
      const stagedM3Early = [
        makeModItemDto("mod/m3.mod", false, "keep-m3"),
        makeModItemDto("mod/m1.mod"),
        makeModItemDto("mod/m2.mod"),
      ];
      const alignedM3 = alignSharedModToLeftNeighbor({
        leftItems,
        stagedItems: stagedM3Early,
        registryId: "mod/m3.mod",
      });
      expect(alignedM3.map((i) => i.registry_id)).toEqual([
        "mod/m1.mod",
        "mod/m2.mod",
        "mod/m3.mod",
      ]);
      expect(alignedM3[2].enabled).toBe(false);
      expect(alignedM3[2].note).toBe("keep-m3");

      // m1 is first in Left, currently placed at tail after right_only and m2/m3
      const stagedM1Late = [
        makeModItemDto("mod/right_only.mod"),
        makeModItemDto("mod/m2.mod"),
        makeModItemDto("mod/m3.mod"),
        makeModItemDto("mod/m1.mod", false, "keep-m1"),
      ];
      const alignedM1 = alignSharedModToLeftNeighbor({
        leftItems,
        stagedItems: stagedM1Late,
        registryId: "mod/m1.mod",
      });
      expect(alignedM1.map((i) => i.registry_id)).toEqual([
        "mod/right_only.mod",
        "mod/m1.mod",
        "mod/m2.mod",
        "mod/m3.mod",
      ]);
      expect(alignedM1[1].enabled).toBe(false);
      expect(alignedM1[1].note).toBe("keep-m1");

      // Block-rotated case: Left = [a, b, c, d, e], Right = [c, d, e, a, b]
      // Both 'a' and 'b' are out-of-order relative to LIS [c, d, e]; anchoring only on LIS members
      // guarantees clicking Align on either 'a' or 'b' reduces the flagged count by 1 immediately.
      const leftFive = ["a", "b", "c", "d", "e"].map((id) => makeModItemDto(`mod/${id}.mod`));
      const rightRotated = ["c", "d", "e", "a", "b"].map((id) => makeModItemDto(`mod/${id}.mod`));
      const modsMap = new Map(
        ["a", "b", "c", "d", "e", "left_only", "right_only", "staged_new"].map((id) => [
          `mod/${id}.mod`,
          makeModSummary(`mod/${id}.mod`, id),
        ]),
      );

      const initialCmp = computeStageComparison({
        leftItems: leftFive,
        baseRightItems: rightRotated,
        stagedRightItems: rightRotated,
        modsById: modsMap,
      });
      expect(initialCmp.leftCounts.reordered).toBe(2);

      // Clicking Align on 'b' first must place 'b' before 'c' (first LIS member), dropping reordered to 1
      const afterAlignB = alignSharedModToLeftNeighbor({
        leftItems: leftFive,
        stagedItems: rightRotated,
        registryId: "mod/b.mod",
      });
      expect(afterAlignB.map((i) => i.registry_id)).toEqual([
        "mod/b.mod",
        "mod/c.mod",
        "mod/d.mod",
        "mod/e.mod",
        "mod/a.mod",
      ]);
      const cmpAfterB = computeStageComparison({
        leftItems: leftFive,
        baseRightItems: rightRotated,
        stagedRightItems: afterAlignB,
        modsById: modsMap,
      });
      expect(cmpAfterB.leftCounts.reordered).toBe(1);

      // Clicking Align on 'a' next places 'a' before 'b', dropping reordered to 0
      const afterAlignBA = alignSharedModToLeftNeighbor({
        leftItems: leftFive,
        stagedItems: afterAlignB,
        registryId: "mod/a.mod",
      });
      expect(afterAlignBA.map((i) => i.registry_id)).toEqual([
        "mod/a.mod",
        "mod/b.mod",
        "mod/c.mod",
        "mod/d.mod",
        "mod/e.mod",
      ]);
      expect(
        computeStageComparison({
          leftItems: leftFive,
          baseRightItems: rightRotated,
          stagedRightItems: afterAlignBA,
          modsById: modsMap,
        }).leftCounts.reordered,
      ).toBe(0);

      // Mixed lists with Left-only, Right-only, separators, and out-of-order added_to_stage mods:
      // every single Align click on any flagged mod strictly decreases leftCounts.reordered by at least 1.
      const mixedLeft = [
        makeModItemDto("mod/left_only.mod"),
        makeModItemDto("mod/a.mod"),
        makeModItemDto("mod/staged_new.mod"),
        makeModItemDto("mod/b.mod"),
        makeModItemDto("mod/c.mod"),
        makeModItemDto("mod/d.mod"),
        makeModItemDto("mod/e.mod"),
      ];
      const mixedBaseRight = [
        makeSeparatorItemDto("Section 1", "sep-1"),
        makeModItemDto("mod/c.mod"),
        makeModItemDto("mod/right_only.mod"),
        makeModItemDto("mod/d.mod"),
        makeModItemDto("mod/e.mod"),
        makeModItemDto("mod/a.mod"),
        makeModItemDto("mod/b.mod"),
      ];
      // Stage 'staged_new' at the very bottom (out of Left order) and align every flagged mod to 0
      let curStage = [
        ...mixedBaseRight,
        makeModItemDto("mod/staged_new.mod"),
      ];
      let safety = 0;
      while (safety < 10) {
        const cmp = computeStageComparison({
          leftItems: mixedLeft,
          baseRightItems: mixedBaseRight,
          stagedRightItems: curStage,
          modsById: modsMap,
        });
        const flagged = [...cmp.leftByRegId.entries()].find(
          ([, ann]) => ann.status === "in_both_reordered",
        );
        if (!flagged) break;
        const prevCount = cmp.leftCounts.reordered;
        curStage = alignSharedModToLeftNeighbor({
          leftItems: mixedLeft,
          stagedItems: curStage,
          registryId: flagged[0],
        });
        const nextCmp = computeStageComparison({
          leftItems: mixedLeft,
          baseRightItems: mixedBaseRight,
          stagedRightItems: curStage,
          modsById: modsMap,
        });
        expect(nextCmp.leftCounts.reordered).toBeLessThan(prevCount);
        safety += 1;
      }
      expect(
        computeStageComparison({
          leftItems: mixedLeft,
          baseRightItems: mixedBaseRight,
          stagedRightItems: curStage,
          modsById: modsMap,
        }).leftCounts.reordered,
      ).toBe(0);
    });

    it("pickSmartDefaultLeftSlug skips 0-mod playsets and selects the most recently updated non-empty non-Right playset", () => {
      const playsets: PlaysetSummary[] = [
        {
          slug: "codex-active",
          name: "Codex Active",
          source: "manual",
          updated_at: "2026-12-19T14:00:00Z",
          mod_count: 115,
          enabled_count: 112,
        },
        {
          slug: "4-6-2-new-game",
          name: "4.6.2 New Game",
          source: "paradox",
          updated_at: "2026-12-19T13:55:00Z",
          mod_count: 0,
          enabled_count: 0,
        },
        {
          slug: "older-reference",
          name: "Older Reference",
          source: "steam",
          updated_at: "2026-12-01T08:00:00Z",
          mod_count: 42,
          enabled_count: 42,
        },
        {
          slug: "latest-collection",
          name: "Latest Collection",
          source: "steam",
          updated_at: "2026-12-18T21:30:00Z",
          mod_count: 88,
          enabled_count: 88,
        },
      ];

      expect(pickSmartDefaultLeftSlug(playsets, "codex-active")).toBe("latest-collection");

      // Multiple invalid/empty updated_at timestamps never produce NaN and deterministically fall through to localeCompare
      const invalidTimestampPlaysets: PlaysetSummary[] = [
        {
          slug: "active-pack",
          name: "Active Pack",
          source: "manual",
          updated_at: "",
          mod_count: 10,
          enabled_count: 10,
        },
        {
          slug: "alpha-invalid",
          name: "Alpha Invalid",
          source: "manual",
          updated_at: "not-a-date-a",
          mod_count: 5,
          enabled_count: 5,
        },
        {
          slug: "zeta-invalid",
          name: "Zeta Invalid",
          source: "manual",
          updated_at: "not-a-date-z",
          mod_count: 5,
          enabled_count: 5,
        },
        {
          slug: "blank-ts",
          name: "Blank TS",
          source: "manual",
          updated_at: "",
          mod_count: 5,
          enabled_count: 5,
        },
      ];
      expect(pickSmartDefaultLeftSlug(invalidTimestampPlaysets, "active-pack")).toBe(
        "zeta-invalid",
      );
    });

    it("suggestMergedPlaysetName disambiguates '(Merged)' then '(Merged 2)' and beyond", () => {
      const existing: PlaysetSummary[] = [
        {
          slug: "codex-collection",
          name: "Codex Collection",
          source: "manual",
          updated_at: "2026-12-19T10:00:00Z",
          mod_count: 50,
          enabled_count: 50,
        },
      ];
      expect(suggestMergedPlaysetName("Codex Collection", existing)).toBe(
        "Codex Collection (Merged)",
      );

      const withMerged: PlaysetSummary[] = [
        ...existing,
        {
          slug: "codex-collection-merged",
          name: "Codex Collection (Merged)",
          source: "merge:codex-collection",
          updated_at: "2026-12-19T11:00:00Z",
          mod_count: 55,
          enabled_count: 55,
        },
      ];
      expect(suggestMergedPlaysetName("Codex Collection", withMerged)).toBe(
        "Codex Collection (Merged 2)",
      );

      const withMerged2: PlaysetSummary[] = [
        ...withMerged,
        {
          slug: "codex-collection-merged-2",
          name: "Codex Collection (Merged 2)",
          source: "merge:codex-collection",
          updated_at: "2026-12-19T12:00:00Z",
          mod_count: 60,
          enabled_count: 60,
        },
      ];
      expect(suggestMergedPlaysetName("Codex Collection", withMerged2)).toBe(
        "Codex Collection (Merged 3)",
      );
    });

    it("preserves frozen_ref through sanitizeStageItems and insertOrMoveModsIntoStage", () => {
      const pinned = makeModItemDto("mod/ugc_12345.mod", true, "note", "12345/abcdef012345");
      const other = makeModItemDto("mod/ugc_67890.mod", true, "", null);
      const sanitized = sanitizeStageItems([pinned, other]);
      expect(sanitized[0].frozen_ref).toBe("12345/abcdef012345");
      expect(sanitized[1].frozen_ref).toBeNull();

      const moved = insertOrMoveModsIntoStage(
        sanitized,
        [{ registry_id: "mod/ugc_12345.mod" }],
        { kind: "after", itemIndex: 1 },
      );
      expect(moved.find((i) => i.registry_id === "mod/ugc_12345.mod")?.frozen_ref).toBe(
        "12345/abcdef012345",
      );

      const staged = stageSingleLeftMod({
        leftItems: [makeModItemDto("mod/ugc_11111.mod", true, "pin", "11111/001122334455")],
        stagedItems: sanitized,
        registryId: "mod/ugc_11111.mod",
        targetSeparatorId: null,
      });
      expect(staged.find((i) => i.registry_id === "mod/ugc_11111.mod")?.frozen_ref).toBe(
        "11111/001122334455",
      );
    });
  });
});
