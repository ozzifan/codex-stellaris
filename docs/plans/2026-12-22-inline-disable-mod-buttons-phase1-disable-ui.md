# Phase 1: Inline Disable Mod Helpers & UI Surfaces

**Goal:** Add the shared `DisableModResult` type, harden `handleUpdateItems` / `refreshAll` in `web/src/App.tsx`, implement `handleDisableMod` with race-safe Undo, and add inline **Disable** buttons to `BaselineAuditPanel`, `ConflictDiffDrawer`, and `EntityInspectorDrawer` with full unit test coverage.

**Spec:** `docs/specs/2026-12-22-inline-disable-mod-buttons-design.md` (Architecture & Shared Helpers, UI Changes §1–§3, Error Handling & Edge Cases, Verification & Tests §1–§3 & §5).

## Scope & Files

- `web/src/api/types.ts` — add `export type DisableModResult = { ok: true } | { ok: false; error: string };`.
- `web/src/App.tsx`:
  - Add `activePlaysetRef` kept in sync with `activePlayset` on every render/update, and `pendingDisabledIdsRef = useRef<Set<string>>(new Set())` to track in-flight non-optimistic disables so other writers / Undo cannot silently re-enable a mod whose disable `PUT` is still in flight.
  - Change `refreshAll()` to return `Promise<{ ok: true } | { ok: false; error: string; baselineOk: boolean }>` (or return `DisableModResult` + track `baselineOk` via `baselineRes !== null`). Treat `baselineRes === null` as a failed follow-up refresh for `handleDisableMod` (`{ ok: false, error: "Failed to refresh baseline health." }`) so a Validate card does not falsely report success when the finding stays stale.
  - Harden `handleUpdateItems(items, options?: { optimistic?: boolean }): Promise<DisableModResult>`:
    - Capture `prevPlayset = activePlayset` before any optimistic state write.
    - When `pendingDisabledIdsRef.current.size > 0`, apply `enabled: false` to any matching `registry_id` before sending `items` to `api.updatePlayset` (unless `options?.allowPendingOverride` is set) so concurrent writes do not clobber an in-flight disable.
    - Only apply optimistic `setActivePlayset({ ...activePlayset, items: nextItems })` (and update `activePlaysetRef.current`) when `options?.optimistic !== false`.
    - After `api.updatePlayset(...)` resolves:
      - If `seq !== updateSeqRef.current`, return `{ ok: false, error: "Update was superseded by a newer change." }` (Wait — only return ok if this writer's change is still reflected, otherwise let callers avoid closing over stale state!).
      - If `seq === updateSeqRef.current`, await `refreshAll()` and return `{ ok: true }` only if `refreshAll()` succeeded (for non-optimistic disable, also require `baselineOk`); otherwise return `{ ok: false, error: refreshErr }`.
    - In `catch`, compute `msg = err instanceof ApiError ? err.detail : "Failed to save load order."`. Show error toast, and **only if `seq === updateSeqRef.current`** restore `setActivePlayset(prevPlayset)` (and `activePlaysetRef.current = prevPlayset`) immediately before awaiting `refreshAll()`. Return `{ ok: false, error: msg }`.
  - Add `enabledModIds = useMemo(...)` containing every `item.registry_id` in `activePlayset.items` where `item.type === "mod" && item.enabled && item.registry_id`.
  - Add `handleDisableMod(registryId: string): Promise<DisableModResult>`:
    - Read `current = activePlaysetRef.current`. Guard missing `current` or non-enabled `registryId` and return `{ ok: false, error }`.
    - Flip `enabled: false` on matching `type === "mod"` item(s) in `current.items`, preserving separators, order, and orphaned entries (e.g., `missing_descriptor`).
    - Add `registryId` to `pendingDisabledIdsRef.current` inside a `try ... finally` that deletes it when settled.
    - Call `handleUpdateItems(nextItems, { optimistic: false })` so the clicked button stays mounted with its spinner until `PUT` + `refreshAll()` finish.
    - Wait: if a caller superseded `handleUpdateItems` while this disable was in flight, check `activePlaysetRef.current` after settle — if the mod is still enabled, return `{ ok: false, error: ... }` instead of falsely reporting success.
    - On `{ ok: false, error }`, return that exact `{ ok: false, error }` without closing any open drawer.
    - On `{ ok: true }`, capture `targetSlug = current.slug`, show a toast with an **Undo** action that:
      - Checks `if (pendingDisabledIdsRef.current.has(registryId))` → no-ops with a brief toast ("Disable is still in progress.") so Undo cannot race an in-flight disable.
      - Reads `latest = activePlaysetRef.current`; if `!latest || latest.slug !== targetSlug`, no-ops with a brief toast.
      - Otherwise flips **only** `enabled: true` on matching `registry_id` inside `latest.items` and calls `handleUpdateItems(restoredItems)`.
      - Return `{ ok: true }`.
  - Pass `enabledModIds` and `onDisableMod={handleDisableMod}` to `ValidateView`, `ConflictDiffDrawer`, and `EntityInspectorDrawer`.
- `web/src/views/ValidateView.tsx`:
  - Accept optional `enabledModIds?: Set<string>` and `onDisableMod?: (registryId: string) => Promise<DisableModResult>`.
  - Forward both to `BaselineAuditPanel` (reusing `enabledModIds` if present).
- `web/src/components/validate/BaselineAuditPanel.tsx`:
  - Accept optional `enabledModIds?: Set<string>` and `onDisableMod?: (registryId: string) => Promise<DisableModResult>`.
  - Add `DISABLE_ELIGIBLE_CODES` allow-list:
    - `missing_descriptor`, `missing_mod_files`
    - `dead_mod`, `replace_path_clobber`, `vanilla_wins_fios`
    - `major_version_older`, `minor_version_older`, `version_invalid`, `version_newer`
    - `workshop_delisted`, `duplicate_workshop_id`, `duplicate_mod_name`
    - `engine_log_errors`
    (Explicitly excludes `patches`, `dependencies`, and `unregistered_local_mod`.)
  - Track a single `disabling: boolean` flag for the panel. While `disabling` is `true`, disable **every** Disable button in the panel and swap in a `Loader2` spinner on the active button (or all Disable buttons if keeping a single boolean with `disabled={disabling}`).
  - Render a uniform inline **Disable** button beside every enabled mod chip in the bottom `registry_ids` row on eligible findings (`border-rose-500/35 bg-rose-500/10 text-rose-200 hover:bg-rose-500/20`, `PowerOff` or `Ban` icon from `lucide-react`).
  - Surface `{ ok: false, error }` inline in the existing `ignoreError` / alert banner.
- `web/src/components/ConflictDiffDrawer.tsx`:
  - Accept optional `enabledModIds?: Set<string>` and `onDisableMod?: (registryId: string) => Promise<DisableModResult>`.
  - Track a single `disabling: boolean` state per drawer; while `true`, disable all **Disable** buttons plus **Take Left**, **Take Right**, **Manual Merge / Edit**, **Create** (inline patch), and **Accept Resolution**.
  - Render a compact **Disable** button next to `Set Left` / `Set Right` on timeline rows where `entry.layer_index > 0 && entry.registry_id && enabledModIds?.has(entry.registry_id)`. Never render on Vanilla (`layer_index === 0`).
  - Capture `const reqKey = conflictKey;` before awaiting `onDisableMod(entry.registry_id)`:
    - Always reset `disabling` in `finally` (only when still on the same request / unconditionally safe since drawer clears/re-opens cleanly).
    - If `activeConflictKeyRef.current !== reqKey`, ignore the stale result (do not close a newly opened drawer or write an error onto another conflict).
    - On `{ ok: false, error }`, display the error inline in `resolveIssue` (keyed to `reqKey`) and keep the drawer open.
    - On `{ ok: true }`, call `onClose()`.
- `web/src/components/EntityInspectorDrawer.tsx`:
  - Accept optional `enabledModIds?: Set<string>` and `onDisableMod?: (registryId: string) => Promise<DisableModResult>`.
  - Maintain an `activeTargetKeyRef` (e.g. `${target.category}:${target.object_id}` or `""` when closed) synced on render/effect.
  - Track a single `disabling: boolean` state per drawer; while `true`, disable all **Disable** buttons and **Send to Patch** controls.
  - Render a compact **Disable** button with `e.stopPropagation()` on provenance rows where `entry.layer_index > 0 && entry.registry_id && enabledModIds?.has(entry.registry_id)`. Never render on Vanilla (`layer_index === 0`).
  - Capture `const reqKey = activeTargetKeyRef.current;` before awaiting `onDisableMod(entry.registry_id)`:
    - Reset `disabling` in `finally`.
    - If `activeTargetKeyRef.current !== reqKey`, ignore the stale result.
    - On `{ ok: false, error }`, display the error inline in `sendError` and keep the drawer open.
    - On `{ ok: true }`, call `onClose()`.

## Out of Scope for Phase 1

- `returnTab` / `jumpToTab` / `returnToOriginTab` / `← Back to {Tab}` button, lifted `validateSubTab`, and `ConflictsView` auto-return (`actionCompletedToken` / `onFilterCleared`) — handled in Phase 2.
- The `conflictActionToken` bump inside `handleDisableMod`'s success path — lands in Phase 2 alongside `ConflictsView` wiring.
- Rebuilding `stellaris_codex/static/`, updating `CHANGELOG.md`, and checking `README.md` — handled at the end of Phase 2.

## Tests

1. `BaselineAuditPanel` tests:
   - Single enabled mod (including an entry missing from `modNameMap`, e.g. `missing_descriptor`) renders an inline per-chip **Disable** button and calls `onDisableMod(registryId)`.
   - Multiple enabled mods render per-chip **Disable** buttons for each enabled mod.
   - `patch_needs_deploy` and `missing_dependency` render **no** Disable button.
   - Disabled / non-playset mods render **no** Disable button.
   - In-flight `disabling` locks every Disable button and shows a spinner.
   - `{ ok: false, error }` displays the exact error string in the inline error alert.
2. `ConflictDiffDrawer` tests:
   - Vanilla (`L0`) row never renders **Disable**.
   - Mod layers render **Disable**, call `onDisableMod(entry.registry_id)`, and close on `{ ok: true }`.
   - `{ ok: false, error }` renders the exact `ApiError.detail` error string inline and keeps drawer open.
   - While disabling is in flight, **Take Left**, **Take Right**, **Manual Merge / Edit**, **Create** (inline patch), **Accept Resolution**, and sibling **Disable** buttons are all disabled.
   - Rerendering with a different `conflict` while disable is in flight ignores the stale result (does not close the new drawer or leak the error).
3. `EntityInspectorDrawer` tests:
   - Vanilla (`L0`) never renders **Disable**.
   - Clicking **Disable** calls `onDisableMod(entry.registry_id)` without triggering row selection (`stopPropagation`), locks **Send to Patch** while in flight, shows the exact `{ ok: false, error }` string inline, and closes on `{ ok: true }`.
   - Rerendering with a different `target` while disable is in flight ignores the stale result.
4. `App.test.tsx` tests:
   - Disabling sends `api.updatePlayset` with only that item set to `enabled: false`, keeping other items and separators intact.
   - Already-disabled / absent `registryId` guard returns `{ ok: false, error }` with no `PUT`.
   - Undo after a later reorder or toggle preserves the later edit and re-enables only the disabled mod.
   - Undo during an in-flight disable no-ops / does not re-enable the mod.
   - Undo no-ops when the active playset slug has changed.
   - Optimistic rollback: drive a failed `PUT` through an optimistic update (Load Order toggle or Undo) with follow-up `refreshAll()` pending/failing, and assert `prevPlayset` is restored immediately before refetch resolves.
   - Superseded failure: a failing earlier `PUT` does not overwrite state after a newer `PUT` succeeds.
   - Failed follow-up `refreshAll()` (or `baselineRes === null` for `handleDisableMod`) returns `{ ok: false, error }` so drawers do not close over stale data.

## Verification

Run inside `web/`:
- `npm test`
- `npm run lint`
- `npm run build`
