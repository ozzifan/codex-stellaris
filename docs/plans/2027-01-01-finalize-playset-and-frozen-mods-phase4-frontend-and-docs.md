# Phase 4 Plan: TopBar Finalize Toggle, Load Order Frozen Picker, Frozen Mods Manager & Docs

**Spec:** `docs/specs/2027-01-01-finalize-playset-and-frozen-mods-design.md` (§2, §5.1, §5.6, §6)  
**Phase:** 4 of 4 (`frontend-and-docs`)  
**Base HEAD:** Phase 3 committed on `feat/finalize-playset-and-frozen-mods`  
**Goal:** Add `frozen_ref` / `finalized*` DTOs and preserve pins in `toEnabledItem` and `makeModItemDto`, add the TopBar Finalize/Un-finalize toggle + dry-run confirmation dialog + game-version drift banner, add per-mod frozen-version pickers and missing-snapshot indicators on Load Order rows, lock mutating Load Order controls while finalized (keeping notes, separators, and rename editable), add the **Frozen Mods** tab inside `BackupsModal`, surface the Steam launch guard `409` clearly, add Vitest tests, rebuild `stellaris_codex/static/`, and update `CHANGELOG.md`, `README.md`, and `ARCHITECTURE.md`.

---

## Step 1: API Types, Client Methods & Pin Preservation (`web/src/api/types.ts`, `web/src/api/client.ts`, `web/src/utils/playsetStaging.ts`, `web/src/App.tsx`)
- **File:** `web/src/api/types.ts`
  - Add `frozen_ref?: string | null` to `PlaysetItemDto` (line 100).
  - Add `finalized?: boolean`, `finalized_at?: string | null`, `finalized_game_version?: string | null` to `PlaysetDetail` and `PlaysetSnapshotDto` (do **not** add them to `PlaysetSummary`, since `GET /api/playsets` does not send them).
  - Add `frozen_snapshot_warnings?: string[]`, `frozen_root_notice?: string | null`, `game_version_drift_warning?: string | null`, `last_apply_skipped_frozen?: string[]` to `StatusResponse`.
  - Add DTOs matching `stellaris_codex/api/schemas.py`:
    - `FrozenModVersionDto` (using exact server field name `references: string[]`, **not** `referenced_by`)
    - `FrozenModsListResponse`
    - `FinalizeDryRunResponse` (`mods_to_freeze: number`, `already_frozen: number`, `estimated_bytes: number`, `missing_mods: string[]`)
    - `FinalizePlaysetResponse`
  - Add optional `finalized_playsets_keeping_frozen?: string[]` to patch deploy/undeploy response types.
- **File:** `web/src/api/client.ts`
  - Add client methods:
    - `getFrozenMods(): Promise<FrozenModsListResponse>` -> `GET /api/frozen-mods`
    - `setFrozenModsLocation(path: string | null): Promise<...>` -> `PUT /api/frozen-mods/location`
    - `openFrozenModsFolder(): Promise<...>` -> `POST /api/frozen-mods/open`
    - `deleteFrozenMod(storeKey: string, digest: string): Promise<...>` -> `DELETE /api/frozen-mods/{storeKey}/{digest}`
    - `previewFinalizePlayset(slug: string): Promise<FinalizeDryRunResponse>` -> `POST /api/playsets/{slug}/finalize?dry_run=true`
    - `finalizePlayset(slug: string): Promise<FinalizePlaysetResponse>` -> `POST /api/playsets/{slug}/finalize`
    - `unfinalizePlayset(slug: string): Promise<PlaysetDetail>` -> `POST /api/playsets/{slug}/unfinalize`
- **File:** `web/src/utils/playsetStaging.ts` (lines 20–24, 86–101, 171–177, 623–627, 667–673, 707, 773–778, 831–835)
  - Update `makeModItemDto(registryId, enabled = true, note = "", frozenRef: string | null = null)` to carry `frozen_ref: frozenRef`.
  - Forward `item.frozen_ref ?? null` at **all** call sites (`:171-177`, `:623-627`, `:667-673`, `:707`), add `frozen_ref?: string | null` to `StageModEntry`, and populate it in `stageMissingMods` (`:773-778`) and `stageSingleLeftMod` (`:831-835`) so compare/merge staging never clears existing pins.
- **File:** `web/src/App.tsx` (lines 1491–1503)
  - In `toEnabledItem`, preserve `frozen_ref: prev?.frozen_ref ?? null` so applying simulated load orders never drops existing pins.
  - Fetch `api.getFrozenMods()` once on ready (tracking `frozenModsLoaded: boolean` so `"Snapshot missing"` never flashes before the first load or on error), and refresh after Finalize (both success and failure), Un-finalize, delete (via `onFrozenModsChanged` callback passed through `TopBar` to `BackupsModal`), and reindex.
  - Add handlers `handleFinalizePlayset(slug)` and `handleUnfinalizePlayset(slug)`:
    - Wrap `handleFinalizePlayset` in `setBusyAction("finalize")` / `finally { setBusyAction(null) }`.
    - On `finalizePlayset` success, immediately update `activePlayset` from the finalize response (avoiding a `503` while background reindex runs!), refresh `status` and `frozen-mods` (both exempt from readiness gate), and call `refreshAll()` **only** if `nextStatus.indexing?.state !== "indexing"`. On failure, still refresh `frozen-mods` so any completed snapshots appear.
  - Pass `activePlayset` (for `finalized*` pill/tooltip) and `onFrozenModsChanged` to `<TopBar ... />`.
  - Add handler `handleChangeFrozenRef(registryId, frozenRef)` updating that item's `frozen_ref` via existing `handleUpdateItems` (explicit `null` clears the pin; string sets it).
  - When `POST /api/launch` (`mode === "steam"`) returns `409`, display the server's message (`"Open the Paradox launcher once, close it, then Apply again."`) in an error toast.
- **File:** `web/src/views/PatchBuilderView.tsx` (lines 539–584)
  - In `handleDeploy` and `handleUndeploy`, if `res.finalized_playsets_keeping_frozen?.length`, show a toast notice naming the finalized playset(s) keeping their frozen version (mapping slugs to names when available).

## Step 2: TopBar Finalize Toggle, Dry-Run Dialog & Drift Banner (`web/src/components/TopBar.tsx`)
- Right next to the playset selector, render a compact toggle pill when `activeSlug` is selected:
  - **Finalized** (`activePlayset?.finalized === true`): green dot/border pill `"Finalized"` (tooltip shows `finalized_at` and `finalized_game_version`). Clicking opens an Un-finalize confirmation dialog explaining that edits will be unlocked while all existing `frozen_ref` pins and snapshots stay intact.
  - **Unfinalized**: amber/slate outline pill `"Finalize"`. Clicking opens the Finalize confirmation dialog, immediately calling `api.previewFinalizePlayset(activeSlug)` (`dry_run=true`) to show:
    - `"N mods and patches to freeze"`,
    - `"N already pinned"`,
    - estimated disk size to copy,
    - any missing mods blocking Finalize (disabling the confirm button when `missing_mods.length > 0` or preview failed), and
    - the installed Stellaris version that will be recorded.
- Add a subtle amber banner below the header when `status?.game_version_drift_warning` is non-empty, displaying the warning and brief Steam Beta rollback steps (`Steam → Library → Right-click Stellaris → Properties → Betas`).
- Add a subtle warning banner when `status?.frozen_snapshot_warnings?.length` is non-empty.

## Step 3: Load Order Row Frozen-Version Picker & Finalized Lock (`web/src/views/LoadOrderView.tsx`, `web/src/components/ModContextMenu.tsx`)
- Pass `finalized`, `frozenVersionsByKey`, `frozenModsLoaded`, and `onChangeFrozenRef` props to `LoadOrderView`.
- When `finalized` is `true`:
  - Disable inline reorder buttons/drag-and-drop, enable/disable checkboxes, mod add/remove controls, and the frozen-version picker with tooltip `"Un-finalize playset to edit"`.
  - Pass `finalized` to `ModContextMenu` (`web/src/components/ModContextMenu.tsx:74-83`) and disable toggle, move to top/bottom, send-to-section, pick-section, and remove with the same tooltip.
  - Keep **separators** (add, rename, recolor, collapse, delete) and inspector mod notes editable!
- For any Workshop mod (`mod/ugc_<wid>.mod`) or Codex patch (`mod/codex_patch_<slug>.mod`) that either has snapshots in `frozenVersionsByKey` OR has a non-`null` `frozen_ref`:
  - When `!mod` (live copy deleted) and `item.frozen_ref` matches a `FrozenModVersionDto`, display `mod_name` and `mod_version` from that snapshot and suppress the rose `"Not Installed"` badge.
  - Render a compact `<select>` pill on the row:
    - `"Live Workshop"` / `"Live Patch"` (`value=""` -> `onChangeFrozenRef(rid, null)`)
    - `"Frozen · <version> · <date> (<size>, <ref_count> refs)"` for each snapshot of that key
  - Only when `frozenModsLoaded` is `true` and `item.frozen_ref` is missing from `frozenVersionsByKey`, render a rose `"Snapshot missing"` pill alongside the option to switch back to Live.

## Step 4: Frozen Mods Tab in `BackupsModal.tsx` (`web/src/components/BackupsModal.tsx`)
- Add a clean tab bar at the top of `BackupsModal`: **Backups** | **Frozen Mods**.
- The **Frozen Mods** tab displays:
  - Store location input + **Save** (disabled with note when store contains snapshots) + **Open folder** button, plus a subtle amber note right next to **Open folder** warning that editing a frozen file in place affects hard-linked snapshots of that mod.
  - Notice banner if `data.notice` (saved custom folder unavailable) or `data.references_error` is set.
  - Summary line showing snapshot count, **unique disk usage** (`total_unique_bytes`), and **uncompressed total** (`total_uncompressed_bytes`).
  - Table/list of frozen versions showing mod/patch name, kind badge (`Workshop` / `Patch`), version, capture date, size, and reference sources (playsets, Undo snapshots, recycle bin, campaign records, `dlc_load.json`).
  - **Delete** button disabled whenever `references.length > 0`, `blocked_apply === true`, `readOnly === true` (reusing `BackupsModal`'s `data?.read_only ?? false`), or `references_error` is non-empty (with clear tooltip explaining why). Also disable the location input and **Save** button when `readOnly === true`.
  - Accept optional `onFrozenModsChanged?: () => void` prop (wired from `App` through `TopBar`) and call it after deleting a snapshot.

## Step 5: Frontend Tests (`web/src/__tests__/`)
- Update `web/src/__tests__/App.test.tsx` (and `Views.test.tsx` / `BackupsModal.test.tsx` mocks) with the new client methods (`getFrozenMods`, `setFrozenModsLocation`, `openFrozenModsFolder`, `deleteFrozenMod`, `previewFinalizePlayset`, `finalizePlayset`, `unfinalizePlayset`).
- Add focused tests covering:
  - **`web/src/__tests__/client.test.ts`:** test all 7 new API methods (including `?dry_run=true` on `previewFinalizePlayset` and path-segment encoding on `deleteFrozenMod`).
  - **`web/src/__tests__/playsetStaging.test.ts`:** test a pinned item through `sanitizeStageItems` and `insertOrMoveModsIntoStage` keeping `frozen_ref` intact.
  - **`web/src/__tests__/PatchBuilderView.test.tsx`:** assert deploy/undeploy displays a toast notice when `finalized_playsets_keeping_frozen` is non-empty.
  - TopBar Finalize dialog (driven from `PlaysetDetail`, **not** `PlaysetSummary`): `dry_run=true` preview shows counts & disk size, disables confirm on `missing_mods` or preview error, handles `503`/`409` TOCTOU/`500` on confirm, calls `finalizePlayset` and updates `activePlayset` without calling `/api/playsets` while indexing; Un-finalize dialog calls `unfinalizePlayset`; game-version drift banner renders when `game_version_drift_warning` is set.
  - Load Order row frozen-version picker: switches Live ↔ Frozen (explicit `null` clears), reverts cleanly when PUT fails, shows `"Snapshot missing"` pill only when `frozenModsLoaded === true`, renders `mod_name`/`mod_version` and hides `"Not Installed"` when `!mod` and pinned, disables inline reorder/checkbox/picker AND `ModContextMenu` items when `finalized === true` while keeping separator add/rename editable.
  - `toEnabledItem` preserves `frozen_ref`.
  - `BackupsModal` **Frozen Mods** tab: renders unique vs uncompressed sizes, hard-link warning next to **Open folder**, `notice` banner, disables **Delete** when `references.length > 0`, `blocked_apply`, `readOnly`, or `references_error`, calls `deleteFrozenMod` + `onFrozenModsChanged` when unreferenced and idle, handles `409` location change when store is non-empty.
  - Steam launch `409` error toast regression test renders `"Open the Paradox launcher once, close it, then Apply again."`.

## Step 6: Docs & Static Rebuild
- **`CHANGELOG.md`** (`[Unreleased]`): document `Q4a` under `### Added`, `### Changed`, and `### Fixed` (Finalize/Un-finalize toggle, storage-level lock, frozen mod/patch store with hard-link dedup, per-mod picker, Campaign Resume pin preservation, Steam launch guard, drift warning, Frozen Mods tab in Backups modal, and new files/folders).
- **`README.md`**: document the Finalize workflow, `frozen_mods/`, `frozen_mods_settings.json`, `frozen_launch_guard.json`, `codex_frozen_*.mod`, Steam launch guard + launcher scan workflow, hard-link edit warning, and Steam Beta rollback steps.
- **`ARCHITECTURE.md`**: add `frozen_refs.py`, `frozen_mods.py`, `api/routers/frozen_mods.py`, and the 6 new endpoints; note `layer_cache_key` and `resolve_descriptors_for_playset`.
- **Sequential frontend checks & rebuild** (not while pytest runs):
  - `rtk bypass npm run lint --prefix web`
  - `npm test --prefix web`
  - `npm run build --prefix web`
  - Commit rebuilt `stellaris_codex/static/`.

## Step 7: Final Verification
- `ruff check stellaris_codex tests`
- `python -m pytest -q`
- Confirm `git status` is clean on `feat/finalize-playset-and-frozen-mods`.
