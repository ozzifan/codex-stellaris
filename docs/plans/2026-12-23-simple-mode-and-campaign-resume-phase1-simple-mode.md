# Phase 1 Implementation Plan: Simple / Advanced Mode Toggle & Wording Cleanup

**Date:** 2026-12-23  
**Phase:** 1 of 3 (`simple-advanced-mode`)  
**Parent Spec:** `docs/specs/2026-12-23-simple-mode-and-campaign-resume-design.md`

---

## Goal

Implement the **Simple / Advanced** mode toggle in Codex: Stellaris with:
- A patch-aware, one-time-persisted first-launch default (Advanced if `patches.length > 0` after a successful `listPatches`, otherwise Simple) with no flash before resolution and graceful fallback to in-memory Advanced mode if `listPatches` fails persistently.
- A unified unsaved-edit discard guard covering all three edit forms (including slug/rule/target-filename fields) in `PatchBuilderView` on normal tab changes, `jumpToTab` / `returnToOriginTab`, and `Advanced → Simple` switches.
- Full Simple Mode clutter and conflict-wording cleanup across `TopBar`, `App`, `LoadOrderView`, `ModContextMenu`, `ModInspectorDrawer`, `CompareSourcePane`, `FixDependenciesModal` (skipping `simulate_whatif` via `include_whatif: false`), `formatPairOutcomeToast`, `IndexingProgressCard`, and `stellaris_codex/api/state.py`.
- Updated and new unit/component tests, plus rebuilt and committed `stellaris_codex/static/` so the served bundle matches `web/` and CI passes at the end of Phase 1.

> Note: Keep Phase 2 (`saves.py`, `campaign_records.json`, `/api/saves/*`) and Phase 3 (`CampaignResumeModal`, final docs) out of this phase so the diff stays tightly scoped.

---

## Tasks

### Task 1: Neutralize Startup Progress Copy & Add `include_whatif` Preview Flag (Backend)

**Files:**
- `stellaris_codex/api/state.py`
- `stellaris_codex/api/schemas.py`
- `stellaris_codex/api/routers/playsets.py`
- `web/src/api/client.ts`
- `tests/test_api.py`

**Changes:**
1. In `stellaris_codex/api/state.py` (~line 666):
   - Change `self.progress.current_layer_name = "Resolving VFS & object conflicts"` to `"Finalizing mod index"`.
   - Change the stderr log line `"Resolving VFS & object conflicts..."` to `"Finalizing mod index..."`.
2. In `stellaris_codex/api/schemas.py`:
   - Add `include_whatif: bool = True` to `FixDependenciesRequest`.
3. In `stellaris_codex/api/routers/playsets.py` (~line 561):
   - Guard the `simulate_whatif` block with `if req.include_whatif and valid == state.active_slug and plan.moves:` so `include_whatif=False` skips the simulation and returns `whatif_summary: None, simulated_enabled_order: None`.
4. In `web/src/api/client.ts`:
   - Extend `previewFixDependencies(slug, strategy, includeWhatIf = true)` to send `include_whatif: includeWhatIf` in the POST body.
5. In `tests/test_api.py`:
   - Reuse the `main-ps` active playset fixture (~lines 1745–1759) that has `len(moves) == 1`; monkeypatch `stellaris_codex.api.routers.playsets.simulate_whatif` to raise `AssertionError("should not run")`; POST `{"strategy": "minimal", "include_whatif": false}`; assert HTTP 200, `len(moves) == 1`, `whatif_summary is None`, and `simulated_enabled_order is None`.
   - Next to the existing `current_layer_name` checks (~lines 1343–1349), assert the `resolving`-phase label is `"Finalizing mod index"` (no `"conflicts"` wording).

---

### Task 2: Neutralize `IndexingProgressCard` & Simplify `formatPairOutcomeToast`

**Files:**
- `web/src/components/IndexingProgressCard.tsx`
- `web/src/utils/modRecords.ts`

**Changes:**
1. In `IndexingProgressCard.tsx`:
   - Subtitle: `"Building mod index"` (error: `"Unable to build mod index"`).
   - `PHASE_LABELS.resolving`: `"Finalizing mod index..."`.
   - While `phase === "resolving"`, display `"Finalizing mod index"` instead of a raw `current_layer_name` if it contains `"conflicts"`.
2. In `web/src/utils/modRecords.ts`:
   - Update signature to:
     ```ts
     export function formatPairOutcomeToast(
       modName: string,
       targetName: string,
       outcome: PairOutcomeDto,
       options?: { simpleMode?: boolean },
     ): string
     ```
   - When `options?.simpleMode` is `true`, return `` `${modName} now always loads after ${targetName}.` `` immediately (omitting win/loss counts and `"(need a patch)"`).

---

### Task 3: `uiMode` State, Patch-Aware First-Launch Default, & Unsaved-Edit Guard

**Files:**
- `web/src/views/PatchBuilderView.tsx`
- `web/src/App.tsx`

**Changes:**
1. In `PatchBuilderView.tsx`:
   - Add optional prop `onDirtyChange?: (dirty: boolean) => void`.
   - Compute:
     ```ts
     const hasUnsavedWork =
       editorDirty ||
       (showAddEntryForm &&
         Boolean(
           customKey.trim() ||
             customContent.trim() ||
             customTargetFilename.trim() ||
             customRule ||
             customCategory.trim() !== "common/buildings",
         )) ||
       (showNewPatchForm &&
         Boolean(newPatchName.trim() || newPatchSlug.trim() || newPatchDesc.trim()));
     ```
   - Use an effect to call `onDirtyChange?.(hasUnsavedWork)` whenever `hasUnsavedWork` changes, and call `onDirtyChange?.(false)` on unmount cleanup.
2. In `App.tsx`:
   - Export `type UiMode = "simple" | "advanced";`.
   - Constant `UI_MODE_KEY = "codex.uiMode"` with `try/catch` helpers `readStoredUiMode(): UiMode | null` and `writeStoredUiMode(mode: UiMode): void`.
   - Use a single nullable state for stored/resolved mode, plus a failure flag for persistent `/api/patches` errors:
     - `const [uiMode, setUiMode] = useState<UiMode | null>(() => readStoredUiMode());`
     - `const [patchesLoadFailed, setPatchesLoadFailed] = useState(false);`
     - `const [patchEditorDirty, setPatchEditorDirty] = useState(false);`
   - Update `refreshAll()` to return `patchesOk: boolean` and `patchesError: string | null` (instead of silently swallowing `api.listPatches()` failures into `patches: []`).
   - On `refreshAll()`:
     - When `patchesOk` is `true`: set `patchesLoadFailed(false)`. If `uiMode === null`, resolve `const next: UiMode = patchesRes.patches.length > 0 ? "advanced" : "simple"`, call `setUiMode(next)` and `writeStoredUiMode(next)`.
     - When `patchesOk` is `false`: do **not** persist `"simple"`. Set `patchesLoadFailed(true)` and surface `showToast("err", ...)` so the user knows why patches are unavailable, while keeping `uiMode` as `null` so the next successful `refreshAll()` retries resolution.
   - Derive rendering mode cleanly:
     - `const modeChromeReady = uiMode !== null || patchesLoadFailed;`
     - `const effectiveUiMode: UiMode | null = uiMode ?? (patchesLoadFailed ? "advanced" : null);`
     - `const simpleMode = effectiveUiMode === "simple";`
     - While `!modeChromeReady` (initial `listPatches` still in flight), defer mode-dependent chrome (tabs, conflict pills, mode toggle, and `TopBar` mode-specific subtitle/button label) so patch users see no Simple Mode flash. Once `patchesLoadFailed` is true, render Advanced chrome and the toggle in memory so the workspace is never stranded with zero tabs or toggle.
   - Centralize `confirmLeaveActiveTab`:
     ```ts
     const confirmLeaveActiveTab = useCallback(() => {
       if (activeTab === "patches" && patchEditorDirty) {
         return window.confirm("You have unsaved changes to this entry. Discard them?");
       }
       return true;
     }, [activeTab, patchEditorDirty]);
     ```
   - Call `confirmLeaveActiveTab()` in `handleSelectTab`, `jumpToTab`, `returnToOriginTab`, and `handleSetUiMode("simple")`.
   - In `handleSetUiMode(next: UiMode)`:
     - If `next === effectiveUiMode`, return.
     - If `next === "simple"` and `!confirmLeaveActiveTab()`, return.
     - Call `setUiMode(next)`, `setPatchesLoadFailed(false)`, `writeStoredUiMode(next)`.
     - When `next === "simple"`, set `activeTab` to `"load-order"`, `returnTab` to `null`, and explicitly close drawers (`setSelectedConflict(null)`, `setInspectedEntity(null)`, `setInspectedModId(null)`).
   - When `modeChromeReady` and `!simpleMode`: render all 5 tabs, `Back to <Tab>`, and `Indexed X files / Y objects`. When `modeChromeReady` and `simpleMode`: render only the `Load Order` tab header.
   - Pass `uiMode={effectiveUiMode}`, `modeChromeReady={modeChromeReady}`, and `onSetUiMode={handleSetUiMode}` to `TopBar`; pass `simpleMode` to `LoadOrderView` and `ModInspectorDrawer`; pass `onDirtyChange={setPatchEditorDirty}` to `PatchBuilderView`.

---

### Task 4: Thread `simpleMode` Through UI Components

**Files:**
- `web/src/components/TopBar.tsx`
- `web/src/views/LoadOrderView.tsx`
- `web/src/components/ModContextMenu.tsx`
- `web/src/components/ModInspectorDrawer.tsx`
- `web/src/components/PlaysetCompareModal.tsx`
- `web/src/components/compare/CompareSourcePane.tsx`
- `web/src/components/FixDependenciesModal.tsx`

**Changes:**
1. **`TopBar.tsx`:**
   - Accept `uiMode?: UiMode | null`, `modeChromeReady?: boolean`, and `onSetUiMode?: (mode: UiMode) => void`.
   - Derive `const resolved = modeChromeReady !== false && uiMode !== null;` and `const simpleMode = resolved && uiMode === "simple";`.
   - Render the compact segmented **`Simple | Advanced`** toggle (`role="group" aria-label="Interface mode"` with `aria-pressed` buttons) when `resolved`.
   - When `!resolved`: render neutral subtitle (`Codex: Stellaris`) or omit the mode-specific subtitle/label flip, hide conflict pills, and omit the mode-specific Re-index label until resolved (preventing a flash from `Load Order Manager` / `Refresh mods` to Advanced wording).
   - When `simpleMode`: subtitle reads `Load Order Manager`, hide `Mod Conflicts` and `Vanilla Overrides` pills, and label the Re-index button **`Refresh mods`**.
   - When Advanced (`resolved && !simpleMode`): subtitle reads `VFS Load Order & Conflict Analyzer`, show conflict pills, and label the button **`Re-index`**.
2. **`LoadOrderView.tsx`:**
   - Accept `simpleMode?: boolean`.
   - Hide the `Has Conflicts` quick-filter button in Simple Mode, and add an effect resetting `quickFilter` to `"all"` if `simpleMode && quickFilter === "conflicts"`.
   - Hide row `+win / -loss` badges and `replace_path (N)` badge in Simple Mode.
   - Pass `hideViewConflicts={Boolean(simpleMode)}` to `ModContextMenu` (leaving `canViewConflicts` unchanged).
   - Pass `{ simpleMode }` to `formatPairOutcomeToast(...)` (append `res.warning` only; link-move handling unchanged).
   - Pass `simpleMode` to `FixDependenciesModal` and `PlaysetCompareModal`.
3. **`ModContextMenu.tsx`:**
   - Add `hideViewConflicts?: boolean`. When `true`, render nothing for the `View Mod Conflicts` menu item. When `false`/omitted, keep existing `canViewConflicts` behavior unchanged.
4. **`ModInspectorDrawer.tsx`:**
   - Accept `simpleMode?: boolean`.
   - Hide `View Mod Conflicts (N)` button, `Conflicts` row inside Descriptor Metadata, and `replace_path Directives` section when `simpleMode`.
   - Pass `{ simpleMode }` to both `formatPairOutcomeToast(...)` calls (~lines 224 and 275; append `res.warning` only).
5. **`PlaysetCompareModal.tsx` & `CompareSourcePane.tsx`:**
   - Thread `simpleMode?: boolean` and hide the per-mod `{conflictTotal} conflict(s)` badge in `CompareSourcePane` when `simpleMode`.
6. **`FixDependenciesModal.tsx`:**
   - Accept `simpleMode?: boolean`.
   - Pass `!simpleMode` as `includeWhatIf` to `api.previewFixDependencies(...)`.
   - Rely on the existing `preview.whatif_summary &&` gate so the **`What-If Conflict Delta`** row is automatically hidden when `include_whatif=false`.

---

### Task 5: Tests, Verification, & Bundle Rebuild

**Files:**
- `web/src/__tests__/App.test.tsx`
- `web/src/__tests__/Views.test.tsx`
- `web/src/__tests__/ModRecords.test.tsx`
- `stellaris_codex/static/` (rebuilt via `npm run build`)

**Tests to add/update:**
1. Add a shared helper in `App.test.tsx` that seeds `window.localStorage.setItem("codex.uiMode", "advanced")`, and call it in **both** `beforeEach` blocks (~lines 202 and 1434) for existing tests that expect Advanced tabs with empty `localStorage`.
2. Update `web/src/__tests__/Views.test.tsx:1068` to assert `expect(api.previewFixDependencies).toHaveBeenCalledWith("default", "move_dependents_down", true);`, and add a Simple Mode case asserting `false` and no `"What-If Conflict Delta"` row.
3. Default mode & resolution tests in `App.test.tsx`:
   - Deferred `listPatches` promise: tabs, toggle, and mode-specific wording are absent while pending, then appear once resolved.
   - Empty `localStorage` + `listPatches` returns `[]` → resolves to `"simple"` and stores `"simple"`.
   - Empty `localStorage` + `listPatches` returns 1+ patch → resolves to `"advanced"` and stores `"advanced"`.
   - Reject-then-resolve: failed `listPatches` does **not** persist `"simple"`, shows Advanced chrome + toggle + error toast; subsequent successful refresh resolves and persists properly.
   - Persistent `listPatches` rejection: all 5 tabs and mode toggle remain usable, `codex.uiMode` stays unset.
   - Throwing `Storage.prototype.setItem` does not break mode toggling or startup.
   - Stored value is never overridden when `patches.length` changes later.
4. Unsaved-edit discard guard tests:
   - Dirty `PatchBuilderView` entry editor prompts `"You have unsaved changes to this entry. Discard them?"` on normal tab change, `Advanced → Simple`, `jumpToTab` (e.g. Manage links → View Mod Conflicts), and `returnToOriginTab` (`Back to ...`); cancel preserves edits, confirm completes switch.
   - Dirty **Add Custom Entry** (including `customRule` / `customTargetFilename`) and **New Patch** (including `newPatchSlug`) forms also trigger the discard prompt.
5. Simple Mode surface & wording tests:
   - Hides the 4 tabs, `Mod Conflicts`/`Vanilla Overrides` pills, **`Has Conflicts`** quick-filter button (resets to `All` when switching), `+win/-loss` & `replace_path` badges/sections, `CompareSourcePane` conflict badge, and `View Mod Conflicts` menu item (not rendered at all, not merely disabled).
   - Keeps `Re-index` button labeled `Refresh mods` in Simple Mode.
   - `formatPairOutcomeToast("A", "B", { both_enabled: true, total: 3, a_wins: 2, b_wins_needs_patch: 1, other_wins: 0, winners_changed: 1 }, { simpleMode: true })` returns `"A now always loads after B."` and omits Advanced conflict wording.
   - `IndexingProgressCard` renders neutral copy (`"Building mod index"`, `"Finalizing mod index..."`).

**Verification & Bundle Commit:**
- `cd web && npm test`
- `cd web && npm run lint`
- `cd web && npm run build` (commit rebuilt `stellaris_codex/static/`)
- `pytest tests/test_api.py`
- `ruff check stellaris_codex tests`
