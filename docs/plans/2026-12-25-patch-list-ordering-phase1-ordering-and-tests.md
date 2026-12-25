# Patch List Ordering, Pending Count, & Stable Card Positions — Phase 1 Implementation Plan

**Spec:** `docs/specs/2026-12-25-patch-list-ordering-design.md`  
**Phase:** 1 of 1 (`ordering-and-tests`)  
**Scope:** Frontend-only (`web/src/`, rebuilt `stellaris_codex/static/`, docs). No backend or API changes.

---

## Files to Modify

1. `web/src/App.tsx`
2. `web/src/views/PatchBuilderView.tsx`
3. `web/src/__tests__/PatchBuilderView.test.tsx`
4. `web/src/__tests__/ModRecords.test.tsx`
5. `web/src/__tests__/App.test.tsx`
6. `stellaris_codex/static/` (rebuilt via `npm run build --prefix web`)
7. `CHANGELOG.md`
8. `docs/steam-changenotes.md`

---

## Step 1: Update `web/src/App.tsx`

1. At lines `1062-1065`, rename `unpublishedPatchCount` to `pendingPatchCount` and include undeployed patches:
   ```ts
   const pendingPatchCount = useMemo(
     () => patches.filter((p) => !p.deployed || p.needs_deploy).length,
     [patches],
   );
   ```
2. At lines `1205-1212`, update the tab badge to use `pendingPatchCount` with an accurate tooltip:
   ```tsx
   {pendingPatchCount > 0 && (
     <span
       title={`${pendingPatchCount} patch(es) not deployed or with unpublished changes`}
       className="rounded-full border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 font-mono text-[10px] text-amber-300"
     >
       {pendingPatchCount} pending
     </span>
   )}
   ```
3. At lines `1332-1338`, pass the two new required props to `PatchBuilderView`:
   ```tsx
   <PatchBuilderView
     patches={patches}
     enabledModIds={enabledModIds}
     activePlaysetSlug={activePlayset?.slug ?? null}
     paradoxStatus={paradoxStatus}
     onRefresh={refreshAllVoid}
     onToast={showToast}
     onDirtyChange={setPatchEditorDirty}
   />
   ```

---

## Step 2: Group, Sort, Freeze Positions & Auto-Select in `web/src/views/PatchBuilderView.tsx`

1. **Add required props** to `PatchBuilderViewProps` (around line `100`) and destructure in `PatchBuilderView` (line `137`):
   - `enabledModIds: ReadonlySet<string>;`
   - `activePlaysetSlug: string | null;`

2. **Add grouping/sorting helpers** above the component:
   ```ts
   type PatchGroupKey =
     | "not_deployed"
     | "unpublished"
     | "not_in_playset"
     | "deployed";

   const PATCH_GROUP_ORDER: ReadonlyArray<{ key: PatchGroupKey; label: string }> = [
     { key: "not_deployed", label: "Not Deployed" },
     { key: "unpublished", label: "Unpublished Changes" },
     { key: "not_in_playset", label: "Deployed, not in playset" },
     { key: "deployed", label: "Deployed" },
   ];

   function classifyPatchGroup(
     p: PatchSummary,
     enabledModIds: ReadonlySet<string>,
   ): PatchGroupKey {
     if (!p.deployed) return "not_deployed";
     if (p.needs_deploy) return "unpublished";
     if (!enabledModIds.has(p.registry_id)) return "not_in_playset";
     return "deployed";
   }

   function comparePatchesByName(a: PatchSummary, b: PatchSummary): number {
     const byName = a.name.localeCompare(b.name, undefined, { sensitivity: "base" });
     if (byName !== 0) return byName;
     return a.slug.localeCompare(b.slug);
   }
   ```

3. **Maintain pinned order tied to `activePlaysetSlug`:**
   ```ts
   type PinnedOrderState = {
     playsetSlug: string | null;
     entries: Map<string, { group: PatchGroupKey; rank: number }>;
   };
   const pinnedOrderRef = useRef<PinnedOrderState | null>(null);
   ```
   Compute `groupedPatches` and `orderedPatches` in `useMemo([patches, enabledModIds, activePlaysetSlug])`:
   - If `patches.length === 0`: clear `pinnedOrderRef.current = null` and return empty groups/list.
   - If `pinnedOrderRef.current === null || pinnedOrderRef.current.playsetSlug !== activePlaysetSlug`:
     - Build fresh buckets using `classifyPatchGroup(p, enabledModIds)`.
     - Sort each bucket with `comparePatchesByName`.
     - Populate `entries` with sequential `rank` values (`0, 1, 2, ...`) per bucket.
     - Store `{ playsetSlug: activePlaysetSlug, entries }` in `pinnedOrderRef.current`.
   - Else (mounted, same `activePlaysetSlug`):
     - Copy existing entries for slugs still present in `patches` (pruning deleted slugs).
     - For any new slug not yet in `entries`, classify it with `classifyPatchGroup(p, enabledModIds)`, assign it a rank strictly lower than existing cards in that group so it appears at the top of its live group (sorting multiple simultaneous newcomers with `comparePatchesByName`), and store it in `entries`.
     - Do **not** reclassify existing slugs when `deployed`, `needs_deploy`, or `enabledModIds` change — cards stay frozen in their pinned group and rank until unmount or `activePlaysetSlug` changes.
   - Build non-empty `{ key, label, items }[]` in `PATCH_GROUP_ORDER`, sorting each group's items by pinned `rank`, and flatten to `orderedPatches`.

4. **Update auto-select effect** (lines `210-220`) to use `orderedPatches`:
   ```ts
   useEffect(() => {
     if (orderedPatches.length === 0) {
       setSelectedSlug(null);
       setPatchDetail(null);
       return;
     }
     if (!selectedSlug || !orderedPatches.some((p) => p.slug === selectedSlug)) {
       setSelectedSlug(orderedPatches[0].slug);
     }
   }, [orderedPatches, selectedSlug]);
   ```

5. **Render grouped sidebar with real heading elements** (replacing the flat `patches.map(...)` at lines `669-769`):
   - Iterate `groupedPatches` (which contains only non-empty groups).
   - For each group, render a compact `<h3>` heading containing `${group.label} (${group.items.length})`, e.g.:
     ```tsx
     <div key={group.key} className="space-y-2">
       <h3 className="px-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
         {group.label} ({group.items.length})
       </h3>
       {group.items.map((p) => { /* existing card JSX unchanged */ })}
     </div>
     ```
   - Keep each card's existing badges and action buttons unchanged so status updates reflect immediately in place.

---

## Step 3: Update Existing Tests & Add New Tests

1. **`web/src/__tests__/PatchBuilderView.test.tsx`:**
   - Update `renderView` (line `88`) to accept optional `enabledModIds = new Set<string>()` and `activePlaysetSlug: string | null = "default"`, pass both to `<PatchBuilderView>`, and return `{ ...renderResult, onRefresh, onToast }` (exposing `rerender` and `unmount`).
   - Add tests verifying:
     - **Group ordering & alphabetical sort:** Given patches across all 4 groups in scrambled order, headings render in order `Not Deployed (n)` → `Unpublished Changes (n)` → `Deployed, not in playset (n)` → `Deployed (n)` via `getByRole("heading", ...)`, alphabetical by `name` within each group, and empty groups are omitted.
     - **Auto-select:** First patch in the sorted list (not raw `patches[0]`) is selected automatically on load.
     - **Frozen order & headings after Deploy:** Rerendering with a deployed patch flipping `deployed: true, needs_deploy: false` **and** a new `enabledModIds` `Set` adding its `registry_id` (same `activePlaysetSlug`) keeps card order and heading counts unchanged while mounted, then remounting re-sorts it into its new group.
     - **Frozen order after Save & Commit:** Flipping `needs_deploy: true` on a deployed patch (and verifying Undeploy dropping `registry_id` from `enabledModIds` with the same `activePlaysetSlug`) keeps cards in their pinned group with updated badges visible until remount.
     - **New patch insertion:** Adding two brand-new undeployed patches at once inserts both above existing cards in `Not Deployed`, sorted alphabetically among themselves, without scrambling existing pinned cards.
     - **Deleting the selected card:** Removing the currently selected card prunes it from the pinned list, decrements its group heading count (or omits the heading when empty), and falls back auto-selection to `orderedPatches[0].slug`.
     - **Playset load / switch rebuilds pin:** Changing `activePlaysetSlug` from `null` to `"main"` (initial load race) and from `"main"` to `"alt"` rebuilds the pin using the new `enabledModIds`.

2. **`web/src/__tests__/ModRecords.test.tsx`:**
   - Update the `<PatchBuilderView>` render at lines `673-692` to pass `enabledModIds={new Set()}` and `activePlaysetSlug="default"`.

3. **`web/src/__tests__/App.test.tsx`:**
   - Check any assertions affected by `SAMPLE_PATCH` (`App.test.tsx:1353-1365`, which has `deployed: false, needs_deploy: false`) now contributing `1 pending`.
   - Add/update a test confirming the `Patch Builder` tab's pending chip counts both `!p.deployed` and `p.needs_deploy` patches.

---

## Step 4: Docs & Build

1. **`CHANGELOG.md`:** Add an entry under `## [Unreleased]` → `### Changed` (or `### Fixed`) describing the grouped Patch Builder sidebar order, undeployed count in the `pending` chip, and stable card positions until tab reopen or playset switch.
2. **`docs/steam-changenotes.md`:** Add a matching plain-ASCII Steam bullet under `## [Unreleased]`.
3. Note in the PR description that `README.md` is not affected.
4. Rebuild `stellaris_codex/static/` with `npm run build --prefix web` (must be committed cleanly with no diff on rebuild).

---

## Step 5: Verification

Run all checks required by `CLAUDE.md`:
- `npm run lint --prefix web`
- `npm test --prefix web`
- `npm run build --prefix web`
- `ruff check stellaris_codex tests`
- `pytest`

**Live layout smoke check (~1280 px viewport):**
- Open **Patch Builder**, click **Deploy** and then **Undeploy** on a patch card, and confirm the action button row (`Deploy`/`Redeploy`, `Undeploy`, `Delete`) does not wrap and no neighboring card shifts vertically. If no browser is available in the run environment, explicitly note that it was not run in the PR description/report so final acceptance verifies it.
