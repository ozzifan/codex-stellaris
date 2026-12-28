# Phase 2: Frontend UX, PR #45 Frontend Cleanups, Static Bundle, & Documentation

**Spec:** `docs/specs/2026-12-28-triage-ux-and-followups-design.md`  
**Phase:** 2 of 2  
**Base:** Phase 1 committed on `feat/triage-ux-and-followups` (`a58d1aa`).  
**Scope:** React/TypeScript frontend (`web/`), Vitest tests, rebuilt `stellaris_codex/static/`, and documentation (`CHANGELOG.md`, `README.md`, `SECURITY.md`, `ARCHITECTURE.md`).

---

## Step 1: Extend `DisableModResult` & `handleUpdateItems`, and add `handleEnableMods` with Undo

**File:** `web/src/api/types.ts:1129-1131`
- Check the existing `LinkMoveDto` (or inline type of `res.link_moves` from `UpdatePlaysetResponse`) and extend `DisableModResult`:
  ```ts
  export type DisableModResult =
    | { ok: true; autoDisabledPatches?: AutoDisabledPatchDto[]; linkMoves?: LinkMoveDto[] }
    | { ok: false; error: string; autoDisabledPatches?: AutoDisabledPatchDto[]; linkMoves?: LinkMoveDto[] };
  ```

**File:** `web/src/App.tsx`
- In `handleUpdateItems` (`:965-1109`):
  - Add `deferLinkMoveToast?: boolean` to `options` alongside `deferAutoDisableToast?: boolean`.
  - When `options?.deferLinkMoveToast` is `true`, skip calling `showToast` for `res.link_moves`.
  - Include `linkMoves: res.link_moves ?? []` on the returned `{ ok: true, autoDisabledPatches: autoDisabled, linkMoves: res.link_moves ?? [] }` object.
- Add `handleEnableMods(registryIds: string[]): Promise<boolean>` and pass it as `onEnableMods={handleEnableMods}` to `<ValidateView>`:
  - Read `current = activePlaysetRef.current`; if `null`, call `showToast("err", "No active playset is loaded.")` and return `false`.
  - Deduplicate `registryIds` preserving order, and filter out IDs already present with `enabled === true` in `current.items` (return `false` without saving if none remain).
  - Track `flippedIds: Set<string>` (already in `current.items` with `enabled === false`) and `appendedIds: Set<string>` (unlisted, to be appended).
  - Build `nextItems`:
    - Flip `enabled: true` in place for `flippedIds`.
    - Append `{ type: "mod", registry_id: regId, enabled: true, note: "", id: null, title: null, collapsed: false, color: null }` at the end for each `regId` in `appendedIds`.
  - Wrap save in `setBusyAction("enable-triage")` / `finally { setBusyAction(null); }`.
  - Call `handleUpdateItems(nextItems, { optimistic: false, deferAutoDisableToast: true, deferLinkMoveToast: true })`.
  - If `!res.ok`, return `false`.
  - On success, compose **one** toast:
    - Prefix: `Enabled "${modName}" in "${current.name}".` for 1 mod, or `Enabled ${targetIds.length} mods in "${current.name}".` for multiple.
    - Append `formatLinkMovesSummary(res.linkMoves)` if `res.linkMoves?.length`.
    - Append `formatAutoDisabledPatchesWarning(autoDisabled)` if `autoDisabled.length > 0` (toast kind `"warn"`, otherwise `"ok"`).
  - Attach an in-context **Undo** `ToastAction`:
    - Verify `activePlaysetRef.current?.slug === targetSlug`; else `showToast("err", "Cannot undo: active playset has changed.")`.
    - Revert **only** this enable's changes: remove items whose `registry_id` is in `appendedIds`, flip `enabled: false` for items in `flippedIds`, and re-enable any `autoDisabled` patch IDs with `explicitlyEnabledPatchIds`.
  - Return `true`.

---

## Step 2: Disabled-Mod Triage UX — Clickable Cards, Direct Enable, Refresh & Sequence Guard

**File:** `web/src/views/ValidateView.tsx`
- Accept optional prop `onEnableMods?: (registryIds: string[]) => Promise<boolean>`.
- Add `candidatesReqSeqRef = useRef(0)` bumped at the start of both `loadCachedCandidates` and `handleScanCandidates`; ignore any response whose sequence number is no longer current.
- Track `candidatesScannedRef = useRef(false)` (updated whenever `candidatesReport` is set) so the `indexEpoch` effect knows whether the previous report was scanned without adding `candidatesReport` to dependencies.
- Update the candidates reload `useEffect` (`:231-233`) to also depend on `indexEpoch`:
  - On `activePlayset?.slug` change, call `loadCachedCandidates()`.
  - On `indexEpoch` change (TopBar **Re-index** while **Validate** is open), if `candidatesScannedRef.current` is `true`, call `handleScanCandidates()`; otherwise call `loadCachedCandidates()`.
- Add `isMissingOnDisk(c: CandidateScore): boolean` returning `c.reasons.includes("Mod files missing on disk")`.
- Track `enablingTriage` (`boolean`) and `enablingIds` (`Set<string>` or `null` for bulk) state.
- **Toolbar "Enable Selected (N)" button:** shown in the Disabled-Mod Triage action bar whenever `enableableSelectedIds.length > 0` (checked candidates not missing on disk); disabled while `enablingTriage || !activePlayset || !onEnableMods`; label `"Enabling…"` when active.
- **Candidate cards (`:700-740`):**
  - Whole card `<div>`: `tabIndex={0}`, `onClick={() => onInspectMod(c.registry_id)}`, `onKeyDown` (`Enter` when `e.target === e.currentTarget`), `group cursor-pointer`, focus ring, hover highlight matching `LoadOrderView.tsx`.
  - What-If checkbox `<label>`: `onClick={(e) => e.stopPropagation()}` and `aria-label={\`Select ${c.name} for What-If simulation\`}` on `<input>`.
  - Mod title `<button type="button">`: `e.stopPropagation(); onInspectMod(c.registry_id)`, `cursor-pointer ... group-hover:text-cyan-300 hover:underline`.
  - Per-card **Enable** button on the right side: `e.stopPropagation(); void handleEnableCandidateIds([c.registry_id]);`, disabled when `!activePlayset || !onEnableMods || enablingTriage || isMissingOnDisk(c)` (tooltip `"Mod files are missing on disk"` or `"No active playset"`). Shows `"Enabling…"` while enabling.
- **Post-enable cleanup:** When `onEnableMods(ids)` resolves `true`, delete those IDs from `selectedAddMods` and refresh candidates (re-scan if previously scanned, else reload cached). On `false`, keep `selectedAddMods` intact; always clear `enablingTriage` in `finally`.

---

## Step 3: PR #45 Frontend Cleanups

1. **`web/src/views/PatchBuilderView.tsx` (`handleResaveWithCurrentRule`, `:626-646`):**
   - Only include `target_filename: editorTargetFilename.trim()` in the `api.updatePatchEntry` payload when `editorTargetFilename.trim() !== (entry.target_filename ?? "").trim()`; otherwise omit `target_filename` so the backend recomputes the rule-appropriate filename.
2. **`web/src/App.tsx` (`paths.errors` warning deduplication, `:454-466`):**
   - Add `shownPathWarningsRef = useRef<Set<string>>(new Set())`.
   - On each run, construct `nextShown = new Set<string>(currentErrors)`, only toast strings not in `shownPathWarningsRef.current`, and assign `shownPathWarningsRef.current = nextShown` so dismissed warnings are not re-shown when another appears, while resolved-and-recurring errors are announced again.
3. **`web/src/components/LauncherPlaysetDialog.tsx` (`:38-60`):**
   - Singular copy when `matches.length === 1` (`"Use the existing launcher playset?"`, `"The Paradox Launcher already has a playset named ..."`, `"Leaves the existing one alone."`).
   - Plural copy when `matches.length > 1` (`"Use an existing launcher playset?"`, `"The Paradox Launcher already has ${matches.length} playsets named ..."`, `"Leaves the existing ones alone."`).
4. **`web/src/components/TopBar.tsx` (`:35-36`):**
   - Update JSDoc on `onCreatePlayset` to `/** Resolves to an error message when no playset was created, else null. */`.

---

## Step 4: Frontend Unit Tests

- **`web/src/__tests__/Views.test.tsx`:**
  - Clicking anywhere on a Disabled-Mod Triage card or pressing Enter calls `onInspectMod`; clicking the title calls it once; toggling the checkbox does not call `onInspectMod`.
  - Per-card **Enable** calls `onEnableMods([id])` without calling `onInspectMod`; disabled when `"Mod files missing on disk"`.
  - Checking multiple mods reveals **Enable Selected (N)**; clicking calls `onEnableMods(ids)` once, shows `"Enabling…"` while pending, clears enabled IDs from What-If selection on success, and refreshes triage.
  - When `onEnableMods` resolves `false`, selection is kept and `enablingTriage` is cleared.
  - Changing `indexEpoch` reloads cached candidates (or re-scans when already scanned), and a superseded in-flight scan response is ignored.
- **`web/src/__tests__/App.test.tsx`:**
  - `handleEnableMods` enables disabled in-playset mods in place, appends unlisted mods at bottom with `color: null`, and saves via `PUT /api/playsets/{slug}`.
  - `handleEnableMods` with no active playset or all IDs already enabled returns `false` without saving.
  - `handleEnableMods` shows one combined toast with link-move summary, auto-disable warning, and working **Undo** action (disabling flipped IDs and removing appended IDs).
  - Dismissed `paths.errors` warnings are not re-shown when a new warning is added, and **are** re-shown if the warning disappears and later returns.
  - `LauncherPlaysetDialog` plural copy when `matches.length > 1` vs singular when `matches.length === 1` (in `App.test.tsx` or a new `LauncherPlaysetDialog.test.tsx`).
- **`web/src/__tests__/PatchBuilderView.test.tsx`:**
  - `handleResaveWithCurrentRule` omits `target_filename` when unedited and forwards `editorTargetFilename.trim()` when explicitly edited.

---

## Step 5: Documentation & Bundle Rebuild

- **`CHANGELOG.md` (`## [Unreleased]`):**
  - `### Added`: Disabled-Mod Triage clickable cards, per-card **Enable**, toolbar **Enable Selected (N)** with in-context **Undo** toast and combined link-move/auto-disable feedback, and Triage refresh on TopBar Re-index with request-sequence guard.
  - `### Changed`: Workshop orphan pruning no longer keeps `WorkshopItemDetails`-only entries absent from `WorkshopItemsInstalled` / `NeedsDownload` / `NeedsUpdate` and absent on disk; `common/planet_classes` `random_list` blocks are now identified by `name` (with `CACHE_VERSION = 9` rebuilding the layer cache on next start and changing conflict IDs/triage fingerprints for previously collapsed `random_list` entries).
  - `### Fixed`: PR #45 follow-up cleanups (single SQLite open in `find_launcher_playset`, duplicate `tech_id` HTTP 400, CRLF normalization before file-tier duplicate check, `write_cache=not state.read_only` forwarding, single-line tech insertion blank line, `handleResaveWithCurrentRule` explicit filename edit, `paths.errors` dismissed warning handling, `LauncherPlaysetDialog` pluralization, `TopBar` JSDoc).
- **`README.md`:**
  - `:17`: Update Workshop orphan pruning sentence to reflect `WorkshopItemsInstalled` (plus `NeedsDownload`/`NeedsUpdate` when present as blocks) and absence of the Workshop folder on disk.
  - `:68`: Note Validate tab saves inline **Enable** as well as **Disable** changes to the active playset.
  - `:71`: Document clickable Disabled-Mod Triage cards and per-card **Enable** / **Enable Selected** controls.
- **`SECURITY.md:9`** & **`ARCHITECTURE.md:16`:** Update ACF pruning wording to match `README.md:17`.

---

## Step 6: Verification & Commit

Run sequentially (never run `pytest` concurrently with `npm`):
1. `ruff check stellaris_codex tests`
2. `python -m pytest -q`
3. `rtk bypass npm run lint --prefix web`
4. `npm test --prefix web`
5. `rtk bypass npm run build --prefix web` (also type-checks and rebuilds `stellaris_codex/static/`)
6. Commit all Phase 2 changes (including rebuilt `stellaris_codex/static/`) cleanly on `feat/triage-ux-and-followups`. Never push or open a PR.
