# Inline Disable Mod Buttons & Return-to-Origin Navigation — Design Spec

**Date:** 2026-12-22  
**Feature Slug:** `inline-disable-mod-buttons`  
**Workflow Kind:** `feature`

## Problem & Motivation

1. When triaging issues in the **Validate → Baseline Health** tab or inspecting a conflict in **Inspect / Patch** drawers, users currently have to note the offending mod name, switch back to the **Load Order** tab, search for the mod, and disable it there. Adding direct **Disable** buttons right on eligible Validate finding cards and on each mod layer in the Inspect/Patch drawers lets users resolve errors (such as missing descriptors or outdated mods) and resolve conflicts by load order in one click.
2. When a user jumps to another tab via an action button (e.g., clicking **View Conflicts** on a Validate card), the app switches tabs to **Conflicts & Overrides** and leaves the user there after they deal with the conflict—interrupting their Validate workflow. Remembering the originating tab lets them return seamlessly to where they started.

## Non-Goals

- No new backend endpoints — reuse the existing playset update flow (`PUT /api/playsets/{slug}`).
- No deletion of `.mod` files, Workshop unsubscribes, or automatic writing to Paradox Launcher (`dlc_load.json` / `launcher-v2.sqlite`). Disabling only flips `enabled: false` in the active Codex playset (matching Load Order tab behavior).
- No changes to Vanilla (`L0`) layers, which cannot be disabled.

## Architecture & Shared Helpers

### `web/src/App.tsx`

Define a typed result for inline disable actions:

```ts
export type DisableModResult = { ok: true } | { ok: false; error: string };
```

1. **Track fresh playset state for safe Undo:**
   - Keep `const activePlaysetRef = useRef<PlaysetDetail | null>(activePlayset);` synced on every render/update.
2. **Harden `handleUpdateItems`:**
   - Signature: `handleUpdateItems(items: PlaysetItemDto[], options?: { optimistic?: boolean }): Promise<boolean>` (defaults to `{ optimistic: true }` to keep Load Order drag/toggle snappy).
   - Capture `const prevPlayset = activePlayset;` before any optimistic update.
   - When `options?.optimistic !== false`, call `setActivePlayset({ ...activePlayset, items })`.
   - Have `refreshAll()` return `Promise<boolean>` (`true` on success, `false` when it catches an error after showing its error toast).
   - After `await api.updatePlayset(...)` succeeds, if `seq === updateSeqRef.current`, await `const refreshed = await refreshAll()` and return `refreshed` (so callers know if the follow-up refresh failed instead of closing a drawer over stale data).
   - In `catch`, immediately restore `setActivePlayset(prevPlayset)` before awaiting `refreshAll()`, so rollback works even if `refreshAll()` also fails. Return `false`.
3. **Add `handleDisableMod(registryId: string): Promise<DisableModResult>`:**
   - Guard against missing `activePlayset` or an already-disabled / absent `registryId`: show an error toast (for page-level surfaces) and return `{ ok: false, error: "..." }`.
   - Flip `enabled: false` on matching `type === "mod"` item(s) while preserving separators, ordering, and all other entries (including orphaned entries such as `missing_descriptor` where no `.mod` file exists on disk).
   - Call `handleUpdateItems(nextItems, { optimistic: false })` so the clicked **Disable** button stays mounted with its spinner until the `PUT` and follow-up `refreshAll()` succeed.
   - On failure (`!ok`), return `{ ok: false, error: message }` without closing any open drawer.
   - On success:
     - Bump `conflictActionToken` (`setConflictActionToken((n) => n + 1)`) so `ConflictsView` checks whether the active filter is now cleared.
     - Capture `const targetSlug = activePlayset.slug;` and show a toast with the existing `toast.action` **Undo** button.
     - When **Undo** is clicked, read `const current = activePlaysetRef.current;`:
       - If `!current || current.slug !== targetSlug`, no-op (and show a brief info/error toast that the active playset changed) so Undo never overwrites a different playset.
       - Otherwise flip **only** `enabled: true` on matching `registry_id` inside `current.items` (preserving any intervening reorders or toggles made after the disable) and call `handleUpdateItems(restoredItems)`.
     - Return `{ ok: true }`.
4. **Compute `enabledModIds`:**
   - Derive `enabledModIds = useMemo(...)` from `activePlayset.items` (`item.type === "mod" && item.enabled && item.registry_id`) and pass it alongside `handleDisableMod` to:
     - `ValidateView` → `BaselineAuditPanel`
     - `ConflictDiffDrawer`
     - `EntityInspectorDrawer`
   - Inside `ValidateView`, reuse the same set rather than recomputing separately.

## UI Changes

### 1. Validate Cards (`web/src/components/validate/BaselineAuditPanel.tsx`)

- Add optional props: `enabledModIds?: Set<string>` and `onDisableMod?: (registryId: string) => Promise<DisableModResult>`.
- **Eligibility allow-list (`DISABLE_ELIGIBLE_CODES`):**
  - Never show **Disable** on `category === "patches"` (`patch_needs_deploy`, `patch_not_in_playset`, `patch_source_changed` — the mod is the user's own Codex patch), `category === "dependencies"` (`missing_dependency`, `dependency_name_mismatch`, `disabled_dependency`, `late_dependency`), or `unregistered_local_mod`.
  - Allow **Disable** only for actionable mod-level findings:
    - Files: `missing_descriptor`, `missing_mod_files`
    - Conflicts: `dead_mod`, `replace_path_clobber`, `vanilla_wins_fios`
    - Versions: `major_version_older`, `minor_version_older`, `version_invalid`, `version_newer`
    - Launcher: `workshop_delisted`, `duplicate_workshop_id`, `duplicate_mod_name`
    - Logs: `engine_log_errors`
- **Uniform placement (single-mod and multi-mod):**
  - Use one `disabling: boolean` flag for the panel so all Disable buttons lock while a disable request is in flight.
  - On eligible finding cards, for each `regId` in `finding.registry_ids` where `enabledModIds?.has(regId)`:
    - Render a compact inline **Disable** button right beside that mod's chip in the bottom `registry_ids` row (with `title={`Disable "${mod?.name ?? regId}" in active playset`}`).
    - Show a spinner inside the button while `disabling` is `true` and disable all Disable buttons until the request settles.
  - Show inline error feedback in the panel's existing error banner (`ignoreError` / shared `actionError`) if `onDisableMod` returns `{ ok: false, error }`.
  - Styling: compact rose-tinted outline button (`border-rose-500/35 bg-rose-500/10 text-rose-200 hover:bg-rose-500/20`) using a `Ban` or `PowerOff` icon from `lucide-react` (verify export exists in the installed `lucide-react` version).

### 2. Conflict Inspect / Patch Drawer (`web/src/components/ConflictDiffDrawer.tsx`)

- Add optional props: `enabledModIds?: Set<string>` and `onDisableMod?: (registryId: string) => Promise<DisableModResult>`.
- Track a single `disabling: boolean` state per drawer. While `disabling` is `true`, disable:
  - All **Disable** buttons in the Layer Provenance Timeline.
  - **Take Left**, **Take Right**, **Manual Merge / Edit**, **Create** (inline patch), and **Accept Resolution**.
- In the **Layer Provenance Timeline** list, for each entry where `entry.layer_index > 0 && entry.registry_id && enabledModIds?.has(entry.registry_id)`:
  - Render a compact **Disable** button next to `Set Left` / `Set Right` (with `title={`Disable "${entry.mod_name}" in active playset`}`).
  - Never render for Vanilla (`layer_index === 0`).
  - On `{ ok: false, error }`, display the error **inline** inside the drawer's existing error slot (`resolveIssue`, keyed to `conflictKey`) and keep the drawer open so the user can retry—never rely solely on a `<main>` toast hidden behind the `z-40` backdrop.
  - On `{ ok: true }`, call `onClose()` so the user never acts on stale `layer_index` or `conflict_id` data after the backend re-resolves the playset. (The **Undo** toast remains visible in `App.tsx`.)

### 3. Entity Inspector Drawer (`web/src/components/EntityInspectorDrawer.tsx`)

- Add optional props: `enabledModIds?: Set<string>` and `onDisableMod?: (registryId: string) => Promise<DisableModResult>`.
- Track a single `disabling: boolean` state per drawer. While `disabling` is `true`, disable all **Disable** buttons and the **Send to Patch** controls.
- In the **Layer Provenance** list, for each entry where `entry.layer_index > 0 && entry.registry_id && enabledModIds?.has(entry.registry_id)`:
  - Render a compact **Disable** button with `e.stopPropagation()` so clicking it does not alter `selectedLayer`.
  - Never render for Vanilla (`layer_index === 0`).
  - On `{ ok: false, error }`, display the error **inline** inside the drawer's existing `sendError` slot and keep the drawer open (never rely solely on a `<main>` toast hidden behind the `z-50` backdrop).
  - On `{ ok: true }`, close the drawer so the user does not see stale layer provenance; the **Undo** toast remains visible in `App.tsx`.

### 4. Return-to-Origin Tab Memory (`web/src/App.tsx` & `web/src/views/ConflictsView.tsx`)

Remember the tab a user jumped from so cross-tab troubleshooting returns smoothly instead of stranding them on **Conflicts & Overrides** or **Patch Builder**.

- **Preserve Validate sub-tab:**
  - Lift `validateSubTab` (`"baseline" | "triage" | "whatif" | "script-impact" | "script-docs"`, default `"baseline"`) from `ValidateView` into `MainApp` and pass `subTab` + `onSubTabChange` props. Jumping from **Script Impact** (or any Validate sub-tab) to **Conflicts** and returning restores the exact sub-tab.
- **Origin tab state in `MainApp`:**
  - Add `const [returnTab, setReturnTab] = useState<ActiveTab | null>(null);`.
  - Add `jumpToTab(target: ActiveTab)`: if `activeTab !== target`, set `returnTab = activeTab` and `activeTab = target`.
  - Use it for all five cross-tab action jumps:
    - `ValidateView` → `onJumpToConflicts` (`"conflicts"`)
    - `ValidateView` → `onJumpToPatchBuilder` (`"patches"`)
    - `LoadOrderView` → `onViewConflicts` (`"conflicts"`)
    - `ModInspectorDrawer` → `onViewConflicts` (`"conflicts"`)
    - `EntityInspectorDrawer` → `onOpenPatchBuilder` (`"patches"`)
  - Add `returnToOriginTab()`: restores `activeTab = returnTab` and clears `returnTab = null`.
  - Clicking a top-level tab manually in the navigation bar clears `returnTab = null` **only when the clicked tab differs from `activeTab`** (clicking the current tab does not drop the Back button).
- **UI affordance:** When `returnTab !== null`, render a compact **`← Back to {Tab Label}`** button in the tab bar (alongside the indexed stats) so the user can return in one click at any time.
- **Auto-return on filter completion (owned by `ConflictsView`):**
  - Pass two new optional props to `ConflictsView`:
    - `actionCompletedToken?: number` (bumped in `MainApp` when drawer `onResolved`, drawer `onAcceptanceChanged`, or `handleDisableMod` succeeds).
    - `onFilterCleared?: () => void` (wired to `returnToOriginTab` when `returnTab !== null`).
  - Inside `ConflictsView`, track `const pendingReturnCheckRef = useRef(false);`:
    - Set `pendingReturnCheckRef.current = true` when `ConflictsView`'s own row/bulk accept handlers succeed OR when `actionCompletedToken` increments (ignoring its initial value).
    - Clear `pendingReturnCheckRef.current = false` when the user manually changes any filter (scope, tier, rule, category, mod, winner/loser, search, hideIdentical, hidePatched, includeAccepted) so a manual filter that yields 0 rows never auto-returns.
    - Never set or evaluate the flag inside `.catch` (a failed list fetch resets `total` to `0` and must never trigger auto-return).
    - After a list fetch resolves **without error**: if `pendingReturnCheckRef.current` is `true`, immediately clear it to `false` and check whether all conflicts for the active filter are dealt with:
      - `res.total === 0`, **OR**
      - `res.total === res.items.length && res.items.length > 0 && res.items.every((item) => (item.patched_by?.length ?? 0) > 0)` (handles Resolve-to-Patch under the default `hidePatched = false`, where patched rows stay visible with a `Patched` badge).
      - If either holds, call `onFilterCleared?.()`.

## Error Handling & Edge Cases

- **`missing_descriptor` findings:** `modNameMap.get(regId)` may be `undefined`, so tooltips and toast messages fall back to `registryId` itself.
- **Already-disabled or missing entry:** `handleDisableMod` returns `{ ok: false, error }` without writing an unchanged playset.
- **API failure or follow-up refresh failure:** `handleUpdateItems` restores `prevPlayset` immediately and returns `false` if either `PUT` or `refreshAll()` fails; drawers render the error inline in their existing error slot and remain open for retry.
- **Stale Undo protection:** Undo reads `activePlaysetRef.current`, checks slug match, and flips only that single `registry_id` so intervening reorders/toggles are preserved.
- **Concurrent clicks:** Single `disabling` boolean per surface locks Disable buttons (and drawer resolve/accept/send controls) while the request is in flight.

## Verification & Tests

1. **`BaselineAuditPanel` tests:**
   - Eligible finding with 1 enabled mod (including an entry missing from `modNameMap`, e.g., `missing_descriptor`) renders a uniform per-chip **Disable** button and calls `onDisableMod(registryId)`.
   - Eligible finding with multiple enabled mods renders per-chip **Disable** buttons for each enabled mod.
   - Non-eligible findings (`patch_needs_deploy`, `missing_dependency`) render **no** Disable button.
   - Disabled / non-playset mods render **no** Disable button.
   - Returns `{ ok: false, error }` renders the error inline in the panel banner.
2. **`ConflictDiffDrawer` tests:**
   - Vanilla (`L0`) row never renders **Disable**.
   - Mod layers render **Disable**, call `onDisableMod(entry.registry_id)`, and close the drawer on `{ ok: true }`.
   - Returning `{ ok: false, error }` renders the error inline and keeps the drawer open.
   - While disabling is in flight, **Take Left**, **Take Right**, **Manual Merge / Edit**, **Accept Resolution**, and sibling **Disable** buttons are all disabled.
3. **`EntityInspectorDrawer` tests:**
   - Vanilla (`L0`) never renders **Disable**.
   - Clicking **Disable** calls `onDisableMod(entry.registry_id)` without triggering row selection (`stopPropagation`), locks **Send to Patch** while in flight, displays `{ ok: false, error }` inline, and closes on `{ ok: true }`.
4. **`Return-to-Origin` navigation tests (`App.test.tsx` / `ConflictTriage.test.tsx`):**
   - Jumping from **Validate** (including from **Script Impact** sub-tab) via `View Conflicts` sets `returnTab = "validate"`, preserves `validateSubTab`, and shows `← Back to Validate`.
   - Clicking `← Back to Validate` switches back to **Validate** on the preserved sub-tab and clears the button.
   - Clicking the **already-active** tab keeps `returnTab`; clicking a **different** top-level tab clears `returnTab`.
   - No auto-return on initial empty load, on manual filter yielding 0 rows, or on a failed post-action fetch.
   - Staying on **Conflicts & Overrides** when remaining unpatched conflicts > 0 after an action.
   - Auto-returning when row/bulk Accept, drawer Accept, Disable, or Resolve-to-Patch (with every row on the complete page carrying `patched_by`) clears the active filter.
5. **`App.test.tsx` (Disable / Undo / Rollback):**
   - Disabling a mod sends `api.updatePlayset` with that item set to `enabled: false` and leaves other items/separators untouched.
   - Undo after a later reorder or toggle preserves the later edit and re-enables only the disabled mod.
   - Undo no-ops when the active playset slug has changed.
   - Failed `PUT` restores the pre-call `activePlayset` immediately and returns `{ ok: false, error }`.
   - Failed follow-up `refreshAll()` returns `{ ok: false, error }` so drawers do not close over stale data.
6. **Build, repo & CI checks:**
   - Run `npm test`, `npm run lint`, and `npm run build` in `web/`.
   - Commit the rebuilt `stellaris_codex/static/` bundle (CI asserts `git diff --exit-code stellaris_codex/static`).
   - Add an entry under `## [Unreleased]` in `CHANGELOG.md` and check whether `README.md` needs a note.
7. **Live smoke checks (cannot be verified in jsdom):**
   - `PUT /api/playsets/{slug}` latency on a large playset (holds `state._lock` during re-resolve).
   - Toast vs. drawer backdrop stacking and visibility.
   - End-to-end verification that disabling a mod removes its Validate finding and shrinks the Conflicts list.
