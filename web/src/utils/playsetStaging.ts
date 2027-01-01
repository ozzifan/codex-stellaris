import type {
  ModSummary,
  PlaysetDiffAddedItem,
  PlaysetDiffMovedItem,
  PlaysetDiffRemovedItem,
  PlaysetDiffResponse,
  PlaysetDiffToggledItem,
  PlaysetItemDto,
  PlaysetSummary,
} from "../api/types";

export const CODEX_PATCH_ID_RE = /^(?:mod\/)?codex_patch_/i;

export type LeftModStatus =
  | "only_left"
  | "added_to_stage"
  | "in_both_reordered"
  | "in_both_same";

export interface StageModEntry {
  registry_id: string;
  enabled?: boolean;
  note?: string;
  frozen_ref?: string | null;
}

export type StageDropTarget =
  | { kind: "before" | "after"; itemIndex: number }
  | { kind: "section"; separatorIndex: number }
  | { kind: "end" };

export interface LeftRowAnnotation {
  leftPos: number;
  stagedPos: number | null;
  status: LeftModStatus;
  enabledInLeft: boolean;
  enabledInStage: boolean | null;
  toggledVsStage: boolean;
  installed: boolean;
}

export interface RightRowAnnotation {
  stagedPos: number;
  basePos: number | null;
  added: boolean;
  moved: boolean;
  toggled: boolean;
  changed: boolean;
  installed: boolean;
}

export interface StageDeltaSummary {
  totalMods: number;
  enabledMods: number;
  added: number;
  moved: number;
  toggled: number;
  removed: number;
  separatorChanged: boolean;
  isDirty: boolean;
  notInstalledStagedCount: number;
}

export interface StageComparison {
  leftByRegId: Map<string, LeftRowAnnotation>;
  rightByRegId: Map<string, RightRowAnnotation>;
  leftCounts: {
    all: number;
    onlyLeft: number;
    reordered: number;
    addedToStage: number;
  };
  stageDelta: StageDeltaSummary;
  diffSummary: PlaysetDiffResponse;
}

let separatorSeq = 0;

function nextGeneratedSeparatorId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `sep-${crypto.randomUUID()}`;
  }
  separatorSeq += 1;
  return `sep-${Date.now().toString(36)}-${separatorSeq}`;
}

export function makeModItemDto(
  registryId: string,
  enabled = true,
  note = "",
  frozenRef: string | null = null,
): PlaysetItemDto {
  return {
    type: "mod",
    registry_id: registryId.trim(),
    enabled: Boolean(enabled),
    note: typeof note === "string" ? note : "",
    id: null,
    title: null,
    collapsed: false,
    color: null,
    frozen_ref: frozenRef,
  };
}

export function makeSeparatorItemDto(
  title: string,
  id?: string | null,
  color?: string | null,
  collapsed = false,
): PlaysetItemDto {
  const cleanId = typeof id === "string" && id.trim().length > 0 ? id.trim() : null;
  return {
    type: "separator",
    registry_id: null,
    enabled: true,
    note: "",
    id: cleanId ?? nextGeneratedSeparatorId(),
    title: typeof title === "string" ? title : "",
    collapsed: Boolean(collapsed),
    color: typeof color === "string" ? color : null,
  };
}

export function sanitizeStageItems(items: PlaysetItemDto[]): PlaysetItemDto[] {
  const reservedSepIds = new Set<string>();
  for (const item of items) {
    if (item.type === "separator" && typeof item.id === "string" && item.id.trim().length > 0) {
      reservedSepIds.add(item.id.trim());
    }
  }

  const seenModIds = new Set<string>();
  const seenSepIds = new Set<string>();
  const sanitized: PlaysetItemDto[] = [];
  let autoSepCounter = 0;

  const allocUniqueSepId = (): string => {
    while (true) {
      autoSepCounter += 1;
      const candidate = `sep-${autoSepCounter}`;
      if (!reservedSepIds.has(candidate) && !seenSepIds.has(candidate)) {
        seenSepIds.add(candidate);
        return candidate;
      }
    }
  };

  for (const item of items) {
    if (item.type === "separator") {
      const rawId = typeof item.id === "string" ? item.id.trim() : "";
      let resolvedId: string;
      if (rawId.length > 0 && !seenSepIds.has(rawId)) {
        seenSepIds.add(rawId);
        resolvedId = rawId;
      } else {
        resolvedId = allocUniqueSepId();
      }
      sanitized.push(
        makeSeparatorItemDto(
          typeof item.title === "string" ? item.title : "",
          resolvedId,
          typeof item.color === "string" ? item.color : null,
          Boolean(item.collapsed),
        ),
      );
      continue;
    }

    if (typeof item.registry_id !== "string") continue;
    const regId = item.registry_id.trim();
    if (!regId || seenModIds.has(regId)) continue;
    seenModIds.add(regId);
    sanitized.push(
      makeModItemDto(
        regId,
        typeof item.enabled === "boolean" ? item.enabled : Boolean(item.enabled ?? true),
        typeof item.note === "string" ? item.note : "",
        item.frozen_ref ?? null,
      ),
    );
  }

  return sanitized;
}

function isCodexPatchItem(item: PlaysetItemDto): boolean {
  return (
    item.type === "mod" &&
    typeof item.registry_id === "string" &&
    CODEX_PATCH_ID_RE.test(item.registry_id.trim())
  );
}

export function findDefaultTailInsertIndex(stagedItems: PlaysetItemDto[]): number {
  let lastRegularModIdx = -1;
  for (let i = 0; i < stagedItems.length; i += 1) {
    const item = stagedItems[i];
    if (
      item.type === "mod" &&
      typeof item.registry_id === "string" &&
      item.registry_id.trim().length > 0 &&
      !isCodexPatchItem(item)
    ) {
      lastRegularModIdx = i;
    }
  }

  let firstTrailingPatchIdx = -1;
  for (let i = lastRegularModIdx + 1; i < stagedItems.length; i += 1) {
    if (isCodexPatchItem(stagedItems[i])) {
      firstTrailingPatchIdx = i;
      break;
    }
  }

  if (firstTrailingPatchIdx === -1) {
    return stagedItems.length;
  }

  if (firstTrailingPatchIdx - 1 > lastRegularModIdx) {
    return lastRegularModIdx + 1;
  }

  return firstTrailingPatchIdx;
}

interface IndexedModRecord {
  regId: string;
  pos: number;
  enabled: boolean;
  note: string;
}

function extractModRecords(items: PlaysetItemDto[]): {
  list: IndexedModRecord[];
  byId: Map<string, IndexedModRecord>;
} {
  const list: IndexedModRecord[] = [];
  const byId = new Map<string, IndexedModRecord>();
  let modPos = 0;

  for (const item of items) {
    if (item.type !== "mod" || typeof item.registry_id !== "string") continue;
    const regId = item.registry_id.trim();
    if (!regId) continue;
    modPos += 1;
    if (!byId.has(regId)) {
      const rec: IndexedModRecord = {
        regId,
        pos: modPos,
        enabled: Boolean(item.enabled),
        note: typeof item.note === "string" ? item.note : "",
      };
      list.push(rec);
      byId.set(regId, rec);
    }
  }

  return { list, byId };
}

/**
 * Compute O(n log n) Longest Increasing Subsequence indices over `values`,
 * breaking ties deterministically toward earlier indices.
 */
function computeLisIndexSet(values: number[]): Set<number> {
  const n = values.length;
  if (n === 0) return new Set();

  // Traverse right-to-left maintaining the maximum head value per subsequence length.
  // `headsVal` stays strictly decreasing (`headsVal[0] > headsVal[1] > ...`).
  const headsVal: number[] = [];
  const headsIdx: number[] = [];
  const nextIdx = new Array<number>(n).fill(-1);

  for (let i = n - 1; i >= 0; i -= 1) {
    const v = values[i];
    let lo = 0;
    let hi = headsVal.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (headsVal[mid] > v) {
        lo = mid + 1;
      } else {
        hi = mid;
      }
    }

    if (lo > 0) {
      nextIdx[i] = headsIdx[lo - 1];
    }
    if (lo === headsVal.length) {
      headsVal.push(v);
      headsIdx.push(i);
    } else {
      headsVal[lo] = v;
      headsIdx[lo] = i;
    }
  }

  const result = new Set<number>();
  let cur = headsIdx[headsIdx.length - 1];
  while (cur !== -1) {
    result.add(cur);
    cur = nextIdx[cur];
  }
  return result;
}

interface SeparatorSnapshot {
  id: string;
  title: string;
  collapsed: boolean;
  color: string | null;
  precedingSharedMods: number;
}

function snapshotSeparators(
  items: PlaysetItemDto[],
  sharedModIds: ReadonlySet<string>,
): SeparatorSnapshot[] {
  const snaps: SeparatorSnapshot[] = [];
  const seenModIds = new Set<string>();
  let precedingShared = 0;

  for (const item of items) {
    if (item.type === "separator") {
      snaps.push({
        id: typeof item.id === "string" ? item.id.trim() : "",
        title: typeof item.title === "string" ? item.title : "",
        collapsed: Boolean(item.collapsed),
        color: typeof item.color === "string" ? item.color : null,
        precedingSharedMods: precedingShared,
      });
    } else if (item.type === "mod" && typeof item.registry_id === "string") {
      const regId = item.registry_id.trim();
      if (regId && !seenModIds.has(regId)) {
        seenModIds.add(regId);
        if (sharedModIds.has(regId)) {
          precedingShared += 1;
        }
      }
    }
  }

  return snaps;
}

function detectSeparatorChanges(
  baseItems: PlaysetItemDto[],
  stagedItems: PlaysetItemDto[],
  sharedBaseStageIds: ReadonlySet<string>,
): boolean {
  const baseSnaps = snapshotSeparators(sanitizeStageItems(baseItems), sharedBaseStageIds);
  const stagedSnaps = snapshotSeparators(sanitizeStageItems(stagedItems), sharedBaseStageIds);
  if (baseSnaps.length !== stagedSnaps.length) return true;

  for (let i = 0; i < baseSnaps.length; i += 1) {
    const a = baseSnaps[i];
    const b = stagedSnaps[i];
    if (
      a.id !== b.id ||
      a.title !== b.title ||
      a.collapsed !== b.collapsed ||
      a.color !== b.color ||
      a.precedingSharedMods !== b.precedingSharedMods
    ) {
      return true;
    }
  }

  return false;
}

export function computeStageComparison(params: {
  leftItems: PlaysetItemDto[];
  baseRightItems: PlaysetItemDto[];
  stagedRightItems: PlaysetItemDto[];
  modsById: ReadonlyMap<string, ModSummary>;
  leftLabel?: string;
  rightLabel?: string;
}): StageComparison {
  const {
    leftItems,
    baseRightItems,
    stagedRightItems,
    modsById,
    leftLabel = "Left",
    rightLabel = "Right",
  } = params;

  const leftMods = extractModRecords(leftItems);
  const baseMods = extractModRecords(baseRightItems);
  const stagedMods = extractModRecords(stagedRightItems);

  // 1. LIS across pre-existing shared mods (present in Left, Base Right, and Staged Right, in Left order)
  // Excluding newly staged (!inBase) mods from the LIS prevents appending missing mods at the tail
  // from pushing untouched pre-existing shared mods into "Order Differs".
  const sharedLeftStage: Array<{ regId: string; stagedPos: number }> = [];
  for (const lMod of leftMods.list) {
    const sMod = stagedMods.byId.get(lMod.regId);
    if (sMod && baseMods.byId.has(lMod.regId)) {
      sharedLeftStage.push({ regId: lMod.regId, stagedPos: sMod.pos });
    }
  }
  const leftStageLisIdx = computeLisIndexSet(sharedLeftStage.map((m) => m.stagedPos));
  const leftStageInLis = new Set<string>();
  for (const idx of leftStageLisIdx) {
    leftStageInLis.add(sharedLeftStage[idx].regId);
  }

  const leftByRegId = new Map<string, LeftRowAnnotation>();
  let onlyLeftCount = 0;
  let reorderedCount = 0;
  let addedToStageCount = 0;

  for (const lMod of leftMods.list) {
    const sMod = stagedMods.byId.get(lMod.regId);
    const inBase = baseMods.byId.has(lMod.regId);
    let status: LeftModStatus;

    if (!sMod) {
      status = "only_left";
      onlyLeftCount += 1;
    } else if (!inBase) {
      status = "added_to_stage";
      addedToStageCount += 1;
    } else if (leftStageInLis.has(lMod.regId)) {
      status = "in_both_same";
    } else {
      status = "in_both_reordered";
      reorderedCount += 1;
    }

    leftByRegId.set(lMod.regId, {
      leftPos: lMod.pos,
      stagedPos: sMod ? sMod.pos : null,
      status,
      enabledInLeft: lMod.enabled,
      enabledInStage: sMod ? sMod.enabled : null,
      toggledVsStage: sMod ? lMod.enabled !== sMod.enabled : false,
      installed: modsById.has(lMod.regId),
    });
  }

  // 2. Staged Right vs. Base Right delta & annotations
  const sharedBaseStage: Array<{ regId: string; basePos: number }> = [];
  const sharedBaseStageIds = new Set<string>();
  for (const sMod of stagedMods.list) {
    const bMod = baseMods.byId.get(sMod.regId);
    if (bMod) {
      sharedBaseStage.push({ regId: sMod.regId, basePos: bMod.pos });
      sharedBaseStageIds.add(sMod.regId);
    }
  }
  const baseStageLisIdx = computeLisIndexSet(sharedBaseStage.map((m) => m.basePos));
  const baseStageInLis = new Set<string>();
  for (const idx of baseStageLisIdx) {
    baseStageInLis.add(sharedBaseStage[idx].regId);
  }

  const rightByRegId = new Map<string, RightRowAnnotation>();
  let enabledMods = 0;
  let stageAdded = 0;
  let stageMoved = 0;
  let stageToggled = 0;
  let notInstalledStagedCount = 0;
  let noteChanged = false;

  for (const sMod of stagedMods.list) {
    if (sMod.enabled) enabledMods += 1;
    const installed = modsById.has(sMod.regId);
    if (!installed) notInstalledStagedCount += 1;

    const bMod = baseMods.byId.get(sMod.regId);
    const added = !bMod;
    const moved = Boolean(bMod && !baseStageInLis.has(sMod.regId));
    const toggled = Boolean(bMod && sMod.enabled !== bMod.enabled);
    if (bMod && sMod.note !== bMod.note) {
      noteChanged = true;
    }

    if (added) stageAdded += 1;
    if (moved) stageMoved += 1;
    if (toggled) stageToggled += 1;

    rightByRegId.set(sMod.regId, {
      stagedPos: sMod.pos,
      basePos: bMod ? bMod.pos : null,
      added,
      moved,
      toggled,
      changed: added || moved || toggled,
      installed,
    });
  }

  let stageRemoved = 0;
  for (const bMod of baseMods.list) {
    if (!stagedMods.byId.has(bMod.regId)) {
      stageRemoved += 1;
    }
  }

  const separatorChanged = detectSeparatorChanges(
    baseRightItems,
    stagedRightItems,
    sharedBaseStageIds,
  );
  const isDirty =
    stageAdded > 0 ||
    stageMoved > 0 ||
    stageToggled > 0 ||
    stageRemoved > 0 ||
    separatorChanged ||
    noteChanged;

  const stageDelta: StageDeltaSummary = {
    totalMods: stagedMods.list.length,
    enabledMods,
    added: stageAdded,
    moved: stageMoved,
    toggled: stageToggled,
    removed: stageRemoved,
    separatorChanged,
    isDirty,
    notInstalledStagedCount,
  };

  // 3. Classic 1-based rank diffSummary (parity with stellaris_codex/playsets/diff.py)
  const modName = (regId: string): string => modsById.get(regId)?.name ?? regId;
  const diffAdded: PlaysetDiffAddedItem[] = [];
  const diffRemoved: PlaysetDiffRemovedItem[] = [];
  const diffToggled: PlaysetDiffToggledItem[] = [];
  const diffMoved: PlaysetDiffMovedItem[] = [];
  let unchangedCount = 0;

  for (const sMod of stagedMods.list) {
    const lMod = leftMods.byId.get(sMod.regId);
    const name = modName(sMod.regId);
    if (!lMod) {
      diffAdded.push({
        registry_id: sMod.regId,
        mod_name: name,
        right_pos: sMod.pos,
        enabled: sMod.enabled,
      });
      continue;
    }

    if (lMod.enabled !== sMod.enabled) {
      diffToggled.push({
        registry_id: sMod.regId,
        mod_name: name,
        left_enabled: lMod.enabled,
        right_enabled: sMod.enabled,
        left_pos: lMod.pos,
        right_pos: sMod.pos,
      });
    }
    if (lMod.pos !== sMod.pos) {
      diffMoved.push({
        registry_id: sMod.regId,
        mod_name: name,
        left_pos: lMod.pos,
        right_pos: sMod.pos,
        delta: sMod.pos - lMod.pos,
      });
    }
    if (lMod.enabled === sMod.enabled && lMod.pos === sMod.pos) {
      unchangedCount += 1;
    }
  }

  for (const lMod of leftMods.list) {
    if (!stagedMods.byId.has(lMod.regId)) {
      diffRemoved.push({
        registry_id: lMod.regId,
        mod_name: modName(lMod.regId),
        left_pos: lMod.pos,
        enabled: lMod.enabled,
      });
    }
  }

  const diffSummary: PlaysetDiffResponse = {
    left_label: leftLabel,
    right_label: rightLabel,
    added: diffAdded,
    removed: diffRemoved,
    toggled: diffToggled,
    moved: diffMoved,
    unchanged_count: unchangedCount,
    summary: {
      added: diffAdded.length,
      removed: diffRemoved.length,
      toggled: diffToggled.length,
      moved: diffMoved.length,
      unchanged: unchangedCount,
    },
  };

  return {
    leftByRegId,
    rightByRegId,
    leftCounts: {
      all: leftMods.list.length,
      onlyLeft: onlyLeftCount,
      reordered: reorderedCount,
      addedToStage: addedToStageCount,
    },
    stageDelta,
    diffSummary,
  };
}

function cloneStageItem(item: PlaysetItemDto): PlaysetItemDto {
  if (item.type === "separator") {
    return makeSeparatorItemDto(
      typeof item.title === "string" ? item.title : "",
      item.id,
      typeof item.color === "string" ? item.color : null,
      Boolean(item.collapsed),
    );
  }
  return makeModItemDto(
    typeof item.registry_id === "string" ? item.registry_id : "",
    typeof item.enabled === "boolean" ? item.enabled : Boolean(item.enabled ?? true),
    typeof item.note === "string" ? item.note : "",
    item.frozen_ref ?? null,
  );
}

export function insertOrMoveModsIntoStage(
  stagedItems: PlaysetItemDto[],
  modsToPlace: StageModEntry[],
  dropTarget: StageDropTarget,
): PlaysetItemDto[] {
  const uniqueEntries: StageModEntry[] = [];
  const toPlaceIds = new Set<string>();

  for (const entry of modsToPlace) {
    if (typeof entry.registry_id !== "string") continue;
    const regId = entry.registry_id.trim();
    if (!regId || toPlaceIds.has(regId)) continue;
    toPlaceIds.add(regId);
    uniqueEntries.push({
      registry_id: regId,
      enabled: entry.enabled,
      note: entry.note,
      frozen_ref: entry.frozen_ref ?? null,
    });
  }

  if (uniqueEntries.length === 0) {
    return stagedItems.map(cloneStageItem);
  }

  const existingModById = new Map<string, PlaysetItemDto>();
  for (const item of stagedItems) {
    if (item.type === "mod" && typeof item.registry_id === "string") {
      const regId = item.registry_id.trim();
      if (regId && !existingModById.has(regId)) {
        existingModById.set(regId, item);
      }
    }
  }

  const placedDtos: PlaysetItemDto[] = uniqueEntries.map((entry) => {
    const existing = existingModById.get(entry.registry_id);
    if (existing) {
      return makeModItemDto(
        entry.registry_id,
        existing.enabled,
        typeof existing.note === "string" ? existing.note : "",
        existing.frozen_ref ?? null,
      );
    }
    return makeModItemDto(
      entry.registry_id,
      entry.enabled ?? true,
      entry.note ?? "",
      entry.frozen_ref ?? null,
    );
  });

  const rawBoundaryIdx =
    dropTarget.kind === "before"
      ? Math.max(0, Math.min(dropTarget.itemIndex, stagedItems.length))
      : dropTarget.kind === "after"
        ? Math.max(0, Math.min(dropTarget.itemIndex + 1, stagedItems.length))
        : -1;

  const remaining: PlaysetItemDto[] = [];
  const seenRemainingMods = new Set<string>();
  let removedBeforeBoundary = 0;
  let remSeparatorIdx = -1;

  for (let i = 0; i < stagedItems.length; i += 1) {
    const item = stagedItems[i];
    if (item.type === "separator") {
      if (dropTarget.kind === "section" && i === dropTarget.separatorIndex) {
        remSeparatorIdx = remaining.length;
      }
      remaining.push(cloneStageItem(item));
      continue;
    }

    const regId = typeof item.registry_id === "string" ? item.registry_id.trim() : "";
    if (!regId || toPlaceIds.has(regId) || seenRemainingMods.has(regId)) {
      if (rawBoundaryIdx !== -1 && i < rawBoundaryIdx) {
        removedBeforeBoundary += 1;
      }
      continue;
    }

    seenRemainingMods.add(regId);
    remaining.push(makeModItemDto(regId, item.enabled, item.note, item.frozen_ref ?? null));
  }

  let insertIdx: number;
  if (dropTarget.kind === "before" || dropTarget.kind === "after") {
    insertIdx = Math.max(0, Math.min(rawBoundaryIdx - removedBeforeBoundary, remaining.length));
  } else if (dropTarget.kind === "section" && remSeparatorIdx !== -1) {
    let nextSepIdx = -1;
    for (let i = remSeparatorIdx + 1; i < remaining.length; i += 1) {
      if (remaining[i].type === "separator") {
        nextSepIdx = i;
        break;
      }
    }
    const sectionEndIdx = nextSepIdx !== -1 ? nextSepIdx : remaining.length;
    const tailIdx = findDefaultTailInsertIndex(remaining);
    insertIdx = Math.max(remSeparatorIdx + 1, Math.min(sectionEndIdx, tailIdx));
  } else {
    insertIdx = findDefaultTailInsertIndex(remaining);
  }

  const next = [...remaining];
  next.splice(insertIdx, 0, ...placedDtos);
  return next;
}

function resolvePinnedSectionTarget(
  stagedItems: PlaysetItemDto[],
  targetSeparatorId: string | null,
): StageDropTarget | null {
  if (!targetSeparatorId) return null;
  const trimmed = targetSeparatorId.trim();
  if (!trimmed) return null;
  const sepIdx = stagedItems.findIndex(
    (item) => item.type === "separator" && item.id?.trim() === trimmed,
  );
  if (sepIdx === -1) return null;
  return { kind: "section", separatorIndex: sepIdx };
}

export function stageMissingMods(params: {
  leftItems: PlaysetItemDto[];
  stagedItems: PlaysetItemDto[];
  selectedRegistryIds: ReadonlySet<string>;
  targetSeparatorId: string | null;
}): PlaysetItemDto[] {
  const { leftItems, stagedItems, selectedRegistryIds, targetSeparatorId } = params;

  const stagedModIds = new Set<string>();
  for (const item of stagedItems) {
    if (item.type === "mod" && typeof item.registry_id === "string") {
      const regId = item.registry_id.trim();
      if (regId) stagedModIds.add(regId);
    }
  }

  const modsToPlace: StageModEntry[] = [];
  const seen = new Set<string>();
  for (const item of leftItems) {
    if (item.type !== "mod" || typeof item.registry_id !== "string") continue;
    const regId = item.registry_id.trim();
    if (!regId || seen.has(regId)) continue;
    seen.add(regId);

    const isSelected = selectedRegistryIds.has(regId) || selectedRegistryIds.has(item.registry_id);
    if (isSelected && !stagedModIds.has(regId)) {
      modsToPlace.push({
        registry_id: regId,
        enabled: item.enabled,
        note: typeof item.note === "string" ? item.note : "",
        frozen_ref: item.frozen_ref ?? null,
      });
    }
  }

  if (modsToPlace.length === 0) {
    return stagedItems.map(cloneStageItem);
  }

  const regularMods = modsToPlace.filter((m) => !CODEX_PATCH_ID_RE.test(m.registry_id));
  const patchMods = modsToPlace.filter((m) => CODEX_PATCH_ID_RE.test(m.registry_id));

  let current = stagedItems.map(cloneStageItem);
  if (regularMods.length > 0) {
    const dropTarget = resolvePinnedSectionTarget(current, targetSeparatorId) ?? {
      kind: "end",
    };
    current = insertOrMoveModsIntoStage(current, regularMods, dropTarget);
  }
  if (patchMods.length > 0) {
    current = insertOrMoveModsIntoStage(current, patchMods, { kind: "end" });
  }
  return current;
}

export function stageSingleLeftMod(params: {
  leftItems: PlaysetItemDto[];
  stagedItems: PlaysetItemDto[];
  registryId: string;
  targetSeparatorId: string | null;
}): PlaysetItemDto[] {
  const { leftItems, stagedItems, registryId, targetSeparatorId } = params;
  const regId = registryId.trim();
  if (!regId) {
    return stagedItems.map(cloneStageItem);
  }

  const stagedIndexByModId = new Map<string, number>();
  stagedItems.forEach((item, idx) => {
    if (item.type === "mod" && typeof item.registry_id === "string") {
      const id = item.registry_id.trim();
      if (id && !stagedIndexByModId.has(id)) {
        stagedIndexByModId.set(id, idx);
      }
    }
  });

  if (stagedIndexByModId.has(regId)) {
    return stagedItems.map(cloneStageItem);
  }

  const leftModIndex = leftItems.findIndex(
    (item) => item.type === "mod" && item.registry_id?.trim() === regId,
  );
  const leftItem = leftModIndex !== -1 ? leftItems[leftModIndex] : null;
  const entry: StageModEntry = {
    registry_id: regId,
    enabled: leftItem ? leftItem.enabled : true,
    note: leftItem && typeof leftItem.note === "string" ? leftItem.note : "",
    frozen_ref: leftItem?.frozen_ref ?? null,
  };

  // Codex patch mods always stage at the tail ({ kind: "end" }) even when a section is pinned
  if (CODEX_PATCH_ID_RE.test(regId)) {
    return insertOrMoveModsIntoStage(stagedItems, [entry], { kind: "end" });
  }

  const pinnedTarget = resolvePinnedSectionTarget(stagedItems, targetSeparatorId);
  if (pinnedTarget) {
    return insertOrMoveModsIntoStage(stagedItems, [entry], pinnedTarget);
  }

  const tailIdx = findDefaultTailInsertIndex(stagedItems);
  for (let i = leftModIndex - 1; i >= 0; i -= 1) {
    const cand = leftItems[i];
    if (cand.type !== "mod" || typeof cand.registry_id !== "string") continue;
    const candId = cand.registry_id.trim();
    if (!candId || CODEX_PATCH_ID_RE.test(candId)) continue;
    const neighborIdx = stagedIndexByModId.get(candId);
    if (neighborIdx !== undefined) {
      if (neighborIdx + 1 > tailIdx) {
        return insertOrMoveModsIntoStage(stagedItems, [entry], { kind: "end" });
      }
      return insertOrMoveModsIntoStage(stagedItems, [entry], {
        kind: "after",
        itemIndex: neighborIdx,
      });
    }
  }

  return insertOrMoveModsIntoStage(stagedItems, [entry], { kind: "end" });
}

export function alignSharedModToLeftNeighbor(params: {
  leftItems: PlaysetItemDto[];
  stagedItems: PlaysetItemDto[];
  registryId: string;
  baseRightItems?: PlaysetItemDto[];
}): PlaysetItemDto[] {
  const { leftItems, stagedItems, registryId, baseRightItems } = params;
  const regId = registryId.trim();
  if (!regId) {
    return stagedItems.map(cloneStageItem);
  }

  const baseModIds: Set<string> | null = baseRightItems
    ? new Set(
        baseRightItems
          .filter((i) => i.type === "mod" && typeof i.registry_id === "string")
          .map((i) => i.registry_id!.trim())
          .filter(Boolean),
      )
    : null;

  const stagedByModId = new Map<string, { itemIndex: number; pos: number }>();
  let modPos = 0;
  stagedItems.forEach((item, idx) => {
    if (item.type === "mod" && typeof item.registry_id === "string") {
      const id = item.registry_id.trim();
      if (!id) return;
      modPos += 1;
      if (!stagedByModId.has(id)) {
        stagedByModId.set(id, { itemIndex: idx, pos: modPos });
      }
    }
  });

  if (!stagedByModId.has(regId)) {
    return stagedItems.map(cloneStageItem);
  }

  // Build shared Left/Stage sequence (filtering to pre-existing baseRightItems mods when provided,
  // matching computeStageComparison's LIS) and anchor strictly on LIS members.
  const shared: Array<{ regId: string; itemIndex: number; pos: number }> = [];
  const seenLeft = new Set<string>();
  let targetSharedIdx = -1;

  for (const lItem of leftItems) {
    if (lItem.type !== "mod" || typeof lItem.registry_id !== "string") continue;
    const id = lItem.registry_id.trim();
    if (!id || seenLeft.has(id)) continue;
    seenLeft.add(id);
    if (baseModIds && !baseModIds.has(id) && id !== regId) continue;
    const stagedInfo = stagedByModId.get(id);
    if (!stagedInfo) continue;
    if (id === regId) {
      targetSharedIdx = shared.length;
    }
    shared.push({ regId: id, itemIndex: stagedInfo.itemIndex, pos: stagedInfo.pos });
  }

  if (targetSharedIdx === -1) {
    return stagedItems.map(cloneStageItem);
  }

  const lisIndexSet = computeLisIndexSet(shared.map((m) => m.pos));
  if (lisIndexSet.has(targetSharedIdx)) {
    return stagedItems.map(cloneStageItem);
  }

  for (let k = targetSharedIdx - 1; k >= 0; k -= 1) {
    if (lisIndexSet.has(k)) {
      return insertOrMoveModsIntoStage(stagedItems, [{ registry_id: regId }], {
        kind: "after",
        itemIndex: shared[k].itemIndex,
      });
    }
  }

  for (let k = targetSharedIdx + 1; k < shared.length; k += 1) {
    if (lisIndexSet.has(k)) {
      return insertOrMoveModsIntoStage(stagedItems, [{ registry_id: regId }], {
        kind: "before",
        itemIndex: shared[k].itemIndex,
      });
    }
  }

  return stagedItems.map(cloneStageItem);
}

function parseUpdatedAtMs(updatedAt: string): number {
  const parsed = Date.parse(updatedAt);
  return Number.isNaN(parsed) ? Number.NEGATIVE_INFINITY : parsed;
}

function sortByNewestUpdatedAt(candidates: PlaysetSummary[]): PlaysetSummary[] {
  return [...candidates].sort((a, b) => {
    const msA = parseUpdatedAtMs(a.updated_at);
    const msB = parseUpdatedAtMs(b.updated_at);
    if (msA !== msB) return msB > msA ? 1 : -1;
    return (b.updated_at ?? "").localeCompare(a.updated_at ?? "");
  });
}

export function pickSmartDefaultLeftSlug(
  playsets: PlaysetSummary[],
  rightSlug: string,
): string {
  if (playsets.length === 0) return rightSlug;

  const others = playsets.filter((p) => p.slug !== rightSlug);
  const nonEmptyOthers = others.filter((p) => p.mod_count > 0);

  if (nonEmptyOthers.length > 0) {
    return sortByNewestUpdatedAt(nonEmptyOthers)[0].slug;
  }

  if (others.length > 0) {
    return sortByNewestUpdatedAt(others)[0].slug;
  }

  return rightSlug || playsets[0].slug;
}

export function suggestMergedPlaysetName(
  rightName: string,
  existingPlaysets: PlaysetSummary[],
): string {
  const existingNamesLower = new Set(
    existingPlaysets.map((p) => p.name.trim().toLowerCase()).filter(Boolean),
  );

  const trimmed = rightName.trim() || "Playset";
  const stripped = trimmed.replace(/\s+\(Merged(?:\s+\d+)?\)$/i, "").trim();
  const base =
    stripped && existingNamesLower.has(trimmed.toLowerCase()) ? stripped : trimmed;

  const firstCandidate = `${base} (Merged)`;
  if (!existingNamesLower.has(firstCandidate.toLowerCase())) {
    return firstCandidate;
  }

  let n = 2;
  while (true) {
    const candidate = `${base} (Merged ${n})`;
    if (!existingNamesLower.has(candidate.toLowerCase())) {
      return candidate;
    }
    n += 1;
  }
}
