# Game Update Report — Phase 4: Game Update UI Panel, Diff Modal, Script Docs Focus Link & Docs

**Date:** 2027-01-02  
**Base Commit:** `a5d30b1` (`feat/game-update-report`)  
**Spec:** `docs/specs/2027-01-01-game-update-report-design.md` (§3.5, §5.2, §5.3, §5.4)  
**Scope:** Frontend API types/client, `ScriptDocPanel.tsx` focus filter, `GameUpdatePanel.tsx` + overlap diff modal, `ValidateView.tsx` wiring, Vitest tests, rebuilt `stellaris_codex/static/`, and documentation updates (`CHANGELOG.md`, `ARCHITECTURE.md`, `README.md`).

---

## Goal

Ship the unified **Game Update** sub-tab under **Validate** (`ValidateView.tsx`) matching the Phase 3 backend contract:
- Explicit factual-signals-only disclaimer (never render `"Probably fine"`, `"Safe"`, `"Compatible"`, or `"Up to date"`).
- Snapshot selectors (`From (Old Vanilla)` / `To (New Vanilla)`) with `<2` snapshots info state, distinct uncaptured current-version warning, non-current `To` warning, reversed version (`old > new`) warning, and polling while `vanilla_snapshot_capturing === true`.
- Rule pack toggles (disabling **Run Game Update Scan** if zero packs are selected) and warning tooltips for packs with skipped rules.
- Per-mod rollup table joining all 4 signals (`Vanilla Overlap`, `Migration Rules`, `Script Docs`, `Error Log`), with search/signal filters, `Show overridden hits` toggle (off by default), `"showing N of M"` truncation banners, `"N+"` when `script_docs_truncated`, `error_log_compare_mode` label, expandable overlap/migration details, and 3-state `logged` badges (`Silent (unlogged)` strictly for `logged === false`, `Logged` for `true`, muted `Unknown` for `null`).
- Deep links to `script-docs` (via new `focusedModId` + back-link props on `ScriptDocPanel.tsx`) and `error-log` (via existing `setFocusedErrorModId`).
- On-demand Overlap Diff Modal (`ModalShell`) showing `Old Vanilla → New Vanilla` and `New Vanilla → Mod` unified diffs, both `vanilla_relpath` and `mod_relpath` when they differ, copyable paths, `object_slice_fallback` notice, and truncation notices for `old_vanilla_truncated`, `new_vanilla_truncated`, `mod_truncated`, and `diff_truncated`.

---

## Files to Create / Modify

1. **`web/src/api/types.ts`** (modify)
   - Add TypeScript interfaces matching the Phase 3 backend JSON exactly:
     - `GameUpdateSnapshotSummary`
     - `GameUpdateRulePackSummary`
     - `GameUpdateOverlapItem`
     - `GameUpdateOverlapReport`
     - `GameUpdateMigrationFinding`
     - `GameUpdateMigrationReport`
     - `GameUpdateCachedReport`
     - `GameUpdateModRollupRow`
     - `GameUpdateResponse`
     - `GameUpdateScanRequest`
     - `GameUpdateDiffResponse`

2. **`web/src/api/client.ts`** (modify)
   - Add API methods using `requestJson()`:
     - `getGameUpdate(): Promise<GameUpdateResponse>` (`GET /api/validate/game-update`)
     - `scanGameUpdate(req: GameUpdateScanRequest): Promise<GameUpdateResponse>` (`POST /api/validate/game-update/scan`)
     - `getGameUpdateDiff(params: { old_snapshot_id: string; new_snapshot_id: string; vanilla_relpath: string; mod_relpath: string; mod_registry_id: string; object_id?: string | null }): Promise<GameUpdateDiffResponse>` (`GET /api/validate/game-update/diff`)

3. **`web/src/components/validate/ScriptDocPanel.tsx`** (modify)
   - Add optional focus/back-link props matching `ErrorLogPanel`:
     - `focusedModId?: string | null`
     - `onClearFocusedMod?: () => void`
     - `backLabel?: string | null`
     - `onBack?: () => void`
   - When `focusedModId` is set, filter displayed `findings` to `f.registry_id === focusedModId` and render a compact filter chip with a Clear button (and Back button when `onBack` is provided).

4. **`web/src/components/validate/GameUpdatePanel.tsx`** (create)
   - Props:
     - `activePlaysetSlug?: string | null`
     - `activePlaysetKey?: string | null` (e.g. `activePlayset?.updated_at ?? null`)
     - `refreshToken?: number` (`indexEpoch`)
     - `onInspectMod: (registryId: string) => void`
     - `onJumpToScriptDocs: (registryId: string) => void`
     - `onJumpToErrorLog: (registryId: string) => void`
   - State & lifecycle:
     - Loads `api.getGameUpdate()` on mount and whenever `activePlaysetSlug`, `activePlaysetKey`, or `refreshToken` changes.
     - Polls `api.getGameUpdate()` every `3000ms` (with unmount cleanup) while `data?.vanilla_snapshot_capturing === true`.
     - Initializes selected `oldSnapshotId`, `newSnapshotId`, and `selectedPackIds` from response defaults (preserving user choices while still valid).
     - Clicking **Run Game Update Scan** calls `api.scanGameUpdate(...)` (disabled when scanning, indexing, or `selectedPackIds.length === 0`).
   - Layout & components:
     - **Disclaimer banner:** *"Shows concrete vanilla file changes, known migration patterns, script checks, and log errors. Zero matches here does not guarantee a mod is compatible with this game version."*
     - **Snapshot & Rule Pack controls:**
       - `From (Old Vanilla)` and `To (New Vanilla)` `<select>` dropdowns.
       - Calm info callout when `snapshots.length < 2`: *"Codex automatically captures vanilla snapshots on startup or re-index while Stellaris is closed. Migration Rules, Script Docs, and Error Log still work right now."*
       - Distinct notice when `current_snapshot_id` is non-null and not present in `snapshots`: *"No snapshot of installed version {current_snapshot_id} yet — Codex captures it when it starts or re-indexes while Stellaris is closed."*
       - Warning badge when `snapshots.length >= 2 && newSnapshotId && current_snapshot_id && newSnapshotId !== current_snapshot_id` (and when `snapshot_warnings` / `overlap.warnings` are non-empty).
       - Rule pack checkboxes showing `pack_id`, `source`, `rule_count`, and a warning tooltip/icon when `warnings.length > 0`.
       - Last-scan metadata chip displaying `old_snapshot_id → new_snapshot_id` and `pack_ids` when `scanned === true`.
     - **Truncation notices:** Show `"Showing X of Y overlaps"` when `overlap.truncated === true` and `"Showing X of Y migration findings"` when `migration.truncated === true`.
     - **Filters:** Search box, signal filter (`All with signals`, `Vanilla Overlap`, `Migration Rules`, `Silent Rules Only`, `Script Docs`, `Error Log`), and `Show overridden hits` checkbox (default `false`).
     - **Per-Mod Rollup Table:**
       - Columns: **Mod** (button → `onInspectMod`), **Vanilla Overlap** (active count + muted overridden count when shown), **Migration Rules** (Confirmed / Lead / Silent pills; `Silent` counts strictly `logged === false`), **Script Docs** (`Not scanned`, or total count with `+` suffix when `script_docs_truncated`, clickable → `onJumpToScriptDocs`), **Error Log** (labeled with `error_log_compare_mode`, showing `new_unique` / `total`, clickable → `onJumpToErrorLog`).
       - Expandable row showing:
         1. **Changed Vanilla Overlaps:** `modified`/`removed`/`added` pill, `Active`/`Overridden` pill (`overridden_by`), `vanilla_relpath` (and `mod_relpath` when different), `object_id`, and **Inspect Diff** button.
         2. **Migration Rule Hits:** `rule_id`, `confirmed`/`lead` badge, 3-state `logged` badge (`Silent (unlogged)` for `false`, `Logged` for `true`, muted `Unknown` for `null`), `Active`/`Overridden` pill, `relpath:line`, `snippet`, `new_recipe`, and expandable `when` / `evidence` / `source`.
     - **Overlap Diff Modal (`ModalShell`):**
       - Calls `api.getGameUpdateDiff(...)` when **Inspect Diff** is clicked.
       - Shows `vanilla_relpath` (and `mod_relpath` when distinct), copyable path buttons, optional `object_slice_fallback` notice, truncation notices (`old_vanilla_truncated`, `new_vanilla_truncated`, `mod_truncated`, `diff_truncated`), and tabbed/stacked unified diff views for **Old Vanilla → New Vanilla** and **New Vanilla → Mod**.

5. **`web/src/views/ValidateView.tsx`** (modify)
   - Add `"game-update"` to `ValidateSubTab` (`ValidateView.tsx:42-48`).
   - Add the **Game Update** sub-tab button in the Validate tab bar.
   - Add `focusedScriptDocModId` / `scriptDocBackTarget` state (mirroring `focusedErrorModId` / `cameFromBaseline`) and `handleJumpToScriptDocsFromGameUpdate(registryId)` + `handleJumpToErrorLogFromGameUpdate(registryId)`.
   - Wire `<GameUpdatePanel />` when `subTab === "game-update"`, passing `activePlaysetSlug={activePlayset?.slug ?? null}`, `activePlaysetKey={activePlayset?.updated_at ?? null}`, `refreshToken={indexEpoch}`, `onInspectMod`, `onJumpToScriptDocs`, `onJumpToErrorLog`.
   - Pass `focusedModId={focusedScriptDocModId}`, `onClearFocusedMod`, `backLabel`, and `onBack` to `<ScriptDocPanel />`.

6. **`web/src/__tests__/GameUpdatePanel.test.tsx`** (create)
   - Tests:
     - Renders `<2` snapshots info state and disclaimer banner; asserts text does **not** contain `"Probably fine"` or `"Safe"`.
     - Renders distinct uncaptured current-version warning when `current_snapshot_id` is absent from `snapshots`.
     - Runs scan on button click; disables button when zero rule packs are checked.
     - Displays truncation banners (`"Showing ... of ..."`) and `"N+"` when `script_docs_truncated === true`.
     - Toggles `Show overridden hits` (hides overridden hits by default, shows when toggled).
     - Strict 3-state `logged` badges (`Silent (unlogged)` for `false`, `Logged` for `true`, `Unknown` for `null`).
     - Opens Overlap Diff Modal, displays both paths for cross-file override, `object_slice_fallback`, and truncation notices.
     - Deep links call `onJumpToScriptDocs(registryId)` and `onJumpToErrorLog(registryId)`.
     - Polls while `vanilla_snapshot_capturing === true` and stops when `false`.

7. **Docs & Repo Hygiene**
   - `CHANGELOG.md`: add entry under `## [Unreleased]` for Game Update Report, bundled `4.6.json` migration knowledge pack, `<data_root>/knowledge/` user packs, and `/knowledge/` in `.gitignore`.
   - `ARCHITECTURE.md`: mention `validate/vanilla_diff.py`, `validate/migration_rules.py`, `stellaris_codex/knowledge/`, and `GameUpdatePanel.tsx`.
   - `README.md`: document the Game Update sub-tab, bundled 4.6 migration rules, and optional `<data_root>/knowledge/*.json` user packs.

---

## Verification (Sequential — do NOT run concurrently with pytest)

1. `npm run lint --prefix web`
2. `npm test --prefix web`
3. `npx tsc --noEmit -p web/tsconfig.json`
4. `npm run build --prefix web` (commits rebuilt `stellaris_codex/static/`)
5. `ruff check stellaris_codex tests`
6. `python -m pytest -q`
7. Commit all Phase 4 files cleanly on `feat/game-update-report` (do not push).
