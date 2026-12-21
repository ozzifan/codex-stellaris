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
  - In the top tab bar (right side, beside the `Indexed X files / Y objects` summary), when `returnTab !== null`, render a compact **`← Back to {TAB_LABELS[returnTab]}`** button (`ArrowLeft` icon from `lucide-react`) calling `returnToOriginTab()`.
  - Add `const [conflictActionToken, setConflictActionToken] = useState(0);`:
    - Bump `setConflictActionToken((n) => n + 1)` inside:
      - `handleDisableMod` success path (after both `activePlaysetRef.current?.slug !== targetSlug` and `stillEnabled` guards pass)
      - `ConflictDiffDrawer` → `onResolved` (when a conflict is resolved into a patch, not when merely creating an inline patch — or bump only on conflict resolution)
      - `ConflictDiffDrawer` → `onAcceptanceChanged`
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
  - Inside the list fetch `.then((res) => ...)`:
    - Never set or evaluate `pendingReturnCheckRef` inside `.catch(...)`.
    - When `res.total > 0 && offset >= res.total` redirects to a different page, wait for the redirected page fetch rather than evaluating early.
    - When committing results (`setItems(res.items); setTotal(res.total); ...`), if `pendingReturnCheckRef.current` is `true`:
      - Reset `pendingReturnCheckRef.current = false`.
      - Compute `allDealtWith = res.total === 0 || (res.total === res.items.length && res.items.length > 0 && res.items.every((item) => (item.patched_by?.length ?? 0) > 0))`.
      - If `allDealtWith`, call `onFilterCleared?.()`.
- Static bundle & docs:
  - Run `npm run build` in `web/` to regenerate `stellaris_codex/static/` and commit the updated bundle.
  - Add a concise bullet under `## [Unreleased]` in `CHANGELOG.md`.
  - Check `README.md` to confirm whether any existing user-facing docs need a brief note; update only if inaccurate or missing something material.

## Tests

1. **`web/src/__tests__/ConflictTriage.test.tsx` (ConflictsView auto-return):**
   - No auto-return on initial empty load (`total === 0`).
   - No auto-return when a manual filter edit yields `total === 0`.
   - No auto-return when a post-action list fetch fails (error resets `total` to `0`).
   - Row accept, bulk accept selected, and accept-all-filtered trigger `onFilterCleared` when refreshed `total === 0`, and stay put when `total > 0` (with unpatched rows remaining).
   - `actionCompletedToken` increment triggers `onFilterCleared` when `total === res.items.length && res.items.length > 0` and every item has a non-empty `patched_by` array (resolve-to-patch under default `hidePatched = false`), and does NOT trigger when any row lacks `patched_by` or when `res.items.length < res.total`.
   - Unaccepting a row does NOT trigger `onFilterCleared`.
2. **`web/src/__tests__/App.test.tsx` (Return-to-Origin & remaining guards):**
   - Jumping from **Validate** (including **Script Impact** sub-tab) via **View Conflicts** sets `returnTab = "validate"`, preserves `validateSubTab`, and displays `← Back to Validate`.
   - Clicking `← Back to Validate` restores **Validate** on **Script Impact** and clears the Back button.
   - Clicking the **already-active** tab keeps `← Back to Validate`; clicking a **different** top-level tab clears it.
   - Completing a conflict action when remaining unpatched conflicts > 0 stays on **Conflicts & Overrides** and keeps `← Back to Validate`.
   - Completing a conflict action (including Disable from `ConflictDiffDrawer`) when filtered conflicts clear automatically returns to **Validate** and clears `← Back to Validate`.
   - Add the two remaining unit-test gaps from Phase 1: Undo during an in-flight disable no-ops cleanly; already-disabled/absent guard sends no `PUT` (if reachable via UI/mock).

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
