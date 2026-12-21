# Phase 2: Return-to-Origin Tab Memory, Static Bundle & Changelog

**Goal:** Add Return-to-Origin tab memory across cross-tab jumps (with preserved Validate sub-tab and a `← Back to {Tab}` button), auto-return from **Conflicts & Overrides** once all conflicts for the active filter are dealt with, add full navigation/auto-return test coverage, rebuild and commit `stellaris_codex/static/`, and update `CHANGELOG.md` (checking `README.md`).

**Spec:** `docs/specs/2026-12-22-inline-disable-mod-buttons-design.md` (UI Changes §4, Verification & Tests §4, §6, §7).

**Base HEAD:** `ea40d97` (Phase 1 complete: `6a0fee2` + `ea40d97`, 143/143 web tests passing).

## Scope & Files

- `web/src/views/ValidateView.tsx`:
  - Export `ValidateSubTab` (`"baseline" | "triage" | "whatif" | "script-impact" | "script-docs"`).
  - Accept optional controlled props `subTab?: ValidateSubTab` and `onSubTabChange?: (tab: ValidateSubTab) => void`, falling back to local state if omitted (keeps standalone tests simple).
- `web/src/App.tsx`:
  - Add `const [validateSubTab, setValidateSubTab] = useState<ValidateSubTab>("baseline");` and pass `subTab={validateSubTab}` / `onSubTabChange={setValidateSubTab}` to `ValidateView`.
  - Add `const [returnTab, setReturnTab] = useState<ActiveTab | null>(null);`.
  - Add `TAB_LABELS: Record<ActiveTab, string>` (`"load-order": "Load Order"`, `"conflicts": "Conflicts & Overrides"`, `"patches": "Patch Builder"`, `"validate": "Validate"`, `"catalog": "Catalog"`).
  - Add `jumpToTab(target: ActiveTab)`: if `activeTab !== target`, call `setReturnTab(activeTab)` and `setActiveTab(target)`.
  - Add `returnToOriginTab()`: if `returnTab !== null`, call `setActiveTab(returnTab)` and `setReturnTab(null)`.
  - Add `handleSelectTab(tab: ActiveTab)`: if `tab !== activeTab`, call `setActiveTab(tab)` and `setReturnTab(null)`. Use it on all five top-level tab buttons so clicking the already-active tab preserves `returnTab`.
  - Wire `jumpToTab` at all five cross-tab jump sites:
    - `LoadOrderView` → `onViewConflicts` (`jumpToTab("conflicts")`)
    - `ValidateView` → `onJumpToConflicts` (`jumpToTab("conflicts")`)
    - `ValidateView` → `onJumpToPatchBuilder` (`jumpToTab("patches")`)
    - `ModInspectorDrawer` → `onViewConflicts` (`jumpToTab("conflicts")`)
    - `EntityInspectorDrawer` → `onOpenPatchBuilder` (`jumpToTab("patches")`)
  - In the top tab bar (right side), render a compact **`← Back to {TAB_LABELS[returnTab]}`** button (`ArrowLeft` icon from `lucide-react`) calling `returnToOriginTab()` whenever `returnTab !== null`. Place it as a **sibling** of the `{status && (<div className="hidden ... sm:block">...</div>)}` summary container so it stays visible on narrow viewports and regardless of `status`.
  - Add `const [conflictActionToken, setConflictActionToken] = useState(0);`:
    - Bump `setConflictActionToken((n) => n + 1)` **only** inside:
      - `handleDisableMod` success path (after both `activePlaysetRef.current?.slug !== targetSlug` and `stillEnabled` guards pass)
      - `ConflictDiffDrawer` → `onResolved(msg, opts)` when `!opts?.patchCreatedOnly` (in `ConflictDiffDrawer.tsx`, `handleCreateInlinePatch` passes `{ patchCreatedOnly: true }` so merely creating an inline patch never triggers auto-return)
      - `ConflictDiffDrawer` → `onAcceptanceChanged(accepted)` when `accepted === true` (in `ConflictDiffDrawer.tsx`, pass `!wasAccepted` so un-accepting never triggers auto-return)
  - Pass `actionCompletedToken={conflictActionToken}` and `onFilterCleared={returnTab !== null ? returnToOriginTab : undefined}` to `ConflictsView`.
- `web/src/views/ConflictsView.tsx`:
  - Accept optional props:
    - `actionCompletedToken?: number`
    - `onFilterCleared?: () => void`
  - Track `const pendingReturnCheckRef = useRef(false);` and `const prevActionTokenRef = useRef(actionCompletedToken ?? 0);`.
  - Set `pendingReturnCheckRef.current = true` when:
    - `actionCompletedToken` increments beyond `prevActionTokenRef.current`
    - `handleToggleRowAccept` succeeds while accepting (`!conflict.accepted`)
    - `handleAcceptSelected` succeeds
    - `handleAcceptAllFiltered` succeeds
  - Clear `pendingReturnCheckRef.current = false` whenever any filter changes manually (`scope`, `tier`, `rule`, `category`, `mod`, `winnerMod`, `loserMod`, `debouncedSearch`, `hideIdentical`, `hidePatched`, `includeAccepted`) — track via a filter signature ref so initial mount and post-action refetches do NOT clear the flag, while any user filter edit does.
  - Inside the list fetch:
    - Inside `.catch(...)`, clear `pendingReturnCheckRef.current = false` and never call `onFilterCleared` (a failed fetch resets `total` to `0` and must not leave a stale flag for an unrelated later refresh).
    - When `res.total > 0 && offset >= res.total` redirects to a different page, wait for the redirected page fetch rather than evaluating early.
    - When committing results (`setItems(res.items); setTotal(res.total); ...`), if `pendingReturnCheckRef.current` is `true`:
      - Reset `pendingReturnCheckRef.current = false`.
      - Compute `allDealtWith = res.total === 0 || (res.total === res.items.length && res.items.length > 0 && res.items.every((item) => Boolean(item.accepted) || (item.patched_by?.length ?? 0) > 0))` (covers Resolve-to-Patch under default `hidePatched = false` and **Show Accepted**).
      - If `allDealtWith`, call `onFilterCleared?.()`.
- Static bundle & docs:
  - Run `npm run build` in `web/` to regenerate `stellaris_codex/static/` and commit the updated bundle.
  - Add an entry under `## [Unreleased]` in `CHANGELOG.md` covering **both** Phase 1 inline Disable buttons (Validate cards & Inspect/Patch drawers) and Phase 2 Return-to-Origin tab navigation & auto-return.
  - Update `README.md` (lines ~55 & ~57) to document inline **Disable** buttons on eligible Validate cards and Inspect/Patch drawers (saving the active playset) plus the **Back to {Tab}** button and auto-return behavior.

## Tests

1. **`web/src/__tests__/ConflictTriage.test.tsx` (ConflictsView auto-return):**
   - No auto-return on initial empty load (`total === 0`).
   - Mounting with a non-zero `actionCompletedToken` and `total === 0` does NOT trigger `onFilterCleared`.
   - No auto-return when a manual filter edit yields `total === 0`.
   - Pending flag + failed post-action fetch clears the flag and does NOT trigger `onFilterCleared`, even after a subsequent unrelated refresh returning `total === 0`.
   - Pending flag + page redirect (`res.total > 0 && offset >= res.total`) waits for the redirected page fetch and evaluates once.
   - Row accept, bulk accept selected, and accept-all-filtered trigger `onFilterCleared` when refreshed `total === 0`, and stay put when `total > 0` (with unpatched/unaccepted rows remaining).
   - `actionCompletedToken` increment triggers `onFilterCleared` when `total === res.items.length && res.items.length > 0` and every item is accepted or has non-empty `patched_by` (covers Resolve-to-Patch and Show Accepted), and does NOT trigger when any row lacks both or when `res.items.length < res.total`.
   - Unaccepting a row does NOT trigger `onFilterCleared`.
2. **`web/src/__tests__/App.test.tsx` (Return-to-Origin & remaining guards):**
   - Extend the `api` mock factory with `acceptConflicts`, `unacceptConflicts`, `getConflictDiff`, `createPatch`, `resolveConflictToPatch`, and `fetchScriptImpact`.
   - Jumping from **Validate** (including **Script Impact** sub-tab with mocked report) via **View Conflicts** sets `returnTab = "validate"`, preserves `validateSubTab`, and displays `← Back to Validate` outside the `hidden sm:block` stats wrapper.
   - Clicking `← Back to Validate` restores **Validate** on **Script Impact** and clears the Back button.
   - Clicking the **already-active** tab keeps `← Back to Validate`; clicking a **different** top-level tab clears it.
   - Completing a conflict action when remaining unpatched conflicts > 0 asserts the action succeeded, `listConflicts` was called again, stays on **Conflicts & Overrides**, and keeps `← Back to Validate`.
   - Completing a conflict action (drawer **Accept Resolution**, quick-resolve **Take Left/Right**, and **Disable** from `ConflictDiffDrawer`) when filtered conflicts clear automatically returns to **Validate** and clears `← Back to Validate`.
   - Inline patch **Create** only (`patchCreatedOnly: true`) does NOT trigger auto-return even when all rows on the page are patched.
   - Remaining Phase 1 guards: Undo during an in-flight disable no-ops cleanly; already-disabled/absent guard sends no `PUT`.

## Verification

Run inside `web/`:
- `npm test`
- `npm run lint`
- `npx tsc --noEmit`
- `npm run build` (regenerates `stellaris_codex/static/`)

Commit the Phase 2 changes and rebuilt `stellaris_codex/static/` bundle cleanly on `feat/inline-disable-mod-buttons` (never `git push`).

## Live Smoke Checks (note for PR/final verification)

- `PUT /api/playsets/{slug}` latency on a large playset (holds `state._lock` during re-resolve).
- Toast vs. drawer backdrop stacking and visibility.
- End-to-end verification that disabling a mod removes its Validate finding and shrinks the Conflicts list.
