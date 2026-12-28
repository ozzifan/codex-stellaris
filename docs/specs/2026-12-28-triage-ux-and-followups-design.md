# Disabled-Mod Triage UX, Workshop Orphan Pruning, `planet_classes` Identity, & PR #45 Follow-Ups — Design Specification

**Date:** 2026-12-28  
**Feature Slug:** `triage-ux-and-followups`  
**Workflow Kind:** `feature`  
**Parent Project:** Codex: Stellaris (`stellaris_codex`)

---

## 1. Goal & Scope

Address the queued follow-up improvements and bug fixes in one coherent pass across four areas:

1. **Workshop Sync Orphan Pruning & Triage Freshness:** Ensure unsubscribed Steam Workshop mods whose files are gone on disk are pruned reliably (not stranded under **Blocked: "Mod files missing on disk"**) by excluding historical `WorkshopItemDetails` entries from `acf_known_ids`, and ensure **Disabled-Mod Triage** refreshes cleanly after a TopBar **Re-index** (with request-sequence guarding so stale in-flight scans cannot overwrite fresh state).
2. **Disabled-Mod Triage UX:** Make entire candidate cards clickable to open the Mod Inspector drawer (matching **Load Order** rows), and provide direct **Enable** controls (both per-card **Enable** and toolbar **Enable Selected (N)**) with an in-context **Undo** toast, combined link-move / auto-disable feedback, and `"Enabling…"` busy state, without detouring through **What-If Sandbox** or **Load Order**.
3. **`common/planet_classes` `random_list` Object Identity:** Identify `random_list` blocks inside `common/planet_classes` by their `name` field while keeping block-name identity for all other blocks in that folder, and bump `CACHE_VERSION` from `8` to `9`.
4. **PR #45 Review Minor Cleanups:** Resolve the nine small backend/frontend polish items left from PR #45 review.

**Touched areas:** Python backend (`stellaris_codex/`), React/TypeScript frontend (`web/`), rebuilt `stellaris_codex/static/`, unit tests (Python + Vitest), and documentation (`CHANGELOG.md`, `README.md`, `SECURITY.md`, `ARCHITECTURE.md`).

---

## 2. Approaches Considered

| Area | Selected Approach | Alternative Rejected |
|---|---|---|
| **Workshop orphan pruning** | Exclude `WorkshopItemDetails` from `acf_known_ids` (keep `WorkshopItemsInstalled`, plus dict-shaped `NeedsDownload`/`NeedsUpdate`), while keeping `(workshop_dir / wid).exists()`, `_targets_within_workshop`, and mandatory backup-before-unlink. | Removing the ACF check entirely — rejected because we still want `WorkshopItemsInstalled` and any dict-shaped `NeedsDownload`/`NeedsUpdate` blocks to protect subscribed items whose folder is absent. Also rejected changing `.exists()` to an empty-dir check: `candidates.py:126-127` checks `desc.path.is_dir()`, so an empty folder is not what causes **Blocked: "Mod files missing on disk"**. |
| **Enabling mods from Triage** | Reuse `App.tsx`'s `handleUpdateItems` via a new `onEnableMods(registryIds: string[])` callback: flip `enabled: true` in place for mods already in the playset, append unlisted mods at the bottom (with `color: null`), defer auto-disable and link-move toasts so one combined toast with an in-context **Undo** action is shown, and pass `busyAction`. | Adding a separate backend `/api/playsets/{slug}/enable-mods` endpoint — rejected because `PUT /api/playsets/{slug}` already enforces uniqueness, snapshots, and link enforcement. |
| **`planet_classes` `random_list` identity** | Add a separate `BLOCK_TYPE_IDENTITY_FIELDS: dict[str, dict[str, str]]` table checked only when `template_spec is None`, keeping `TEMPLATE_IDENTITY_FIELDS` unchanged for folder-wide template folders. | Overloading `TEMPLATE_IDENTITY_FIELDS` with a third tuple element or special-casing `planet_classes` inline — rejected because a small declarative table is cleaner, extensible, and leaves all existing template-identity tests intact. |

---

## 3. Detailed Design

### 3.1 Workshop Sync Orphan Pruning & Triage Freshness

#### 3.1.1 Backend (`stellaris_codex/formats/workshop_sync.py`)

This supersedes the 2026-12-18 Workshop sync design decision (`docs/specs/2026-12-18-steam-context-menu-and-workshop-sync-design.md:28`) that kept `WorkshopItemDetails` in `acf_known_ids`.

- **`_load_acf_known_ids` (`workshop_sync.py:313-342`):**
  - Remove `"WorkshopItemDetails"` from the iterated ACF sections, keeping only:
    ```python
    for section in ("WorkshopItemsInstalled", "NeedsDownload", "NeedsUpdate"):
    ```
  - Note: each section is included only when `isinstance(block, dict)`, matching the existing parser guard (`workshop_sync.py:338-341`).
  - **Why:** Steam can delete a mod's files on disk and remove its ID from `WorkshopItemsInstalled` while keeping a historical metadata entry in `WorkshopItemDetails`. Treating `WorkshopItemDetails` as "still installed" prevented `_prune_orphan_descriptors` from removing the orphaned `ugc_<id>.mod`, leaving it stranded in Disabled-Mod Triage as **Blocked: "Mod files missing on disk"**.
- **`_prune_orphan_descriptors` (`workshop_sync.py:345-387`):**
  - **Keep** `(workshop_dir / wid).exists()` unchanged.
  - Preserve every existing safety guardrail:
    - Never prune if `wid in valid_wids`, `wid in acf_known_ids` (`WorkshopItemsInstalled`, plus dict-shaped `NeedsDownload` / `NeedsUpdate`), or `(workshop_dir / wid).exists()`.
    - Never prune if `not _targets_within_workshop(existing, workshop_dir)`.
    - Always call `backup.save(mod_file)` before `mod_file.unlink()`, skipping unlink with a warning if backup fails.
  - Update the documentation statements that describe ACF pruning (`README.md:17`, `SECURITY.md:9`, `ARCHITECTURE.md:16`) so they accurately reflect that pruning checks `WorkshopItemsInstalled` (plus `NeedsDownload`/`NeedsUpdate` when present as blocks) and absence of the Workshop folder on disk, and record a `### Changed` entry in `CHANGELOG.md`.

#### 3.1.2 Frontend (`web/src/views/ValidateView.tsx`)

- Add a request-sequence ref `candidatesReqSeqRef = useRef(0)` bumped at the start of both `loadCachedCandidates` and `handleScanCandidates`; ignore responses whose sequence number is no longer current. This prevents an in-flight pre-reindex scan response (which `validate.py:171-173` always returns unconditionally to its caller even when superseded) from overwriting newer state.
- Update the cached-candidates effect (`ValidateView.tsx:231-233`) to also depend on `indexEpoch`:
  - **Trigger scope:** `indexEpoch` (`readyEpoch` in `App.tsx`) increments for **Re-index** runs triggered through the TopBar gate while **Validate** is open. (**Sync Workshop** and playset saves do not bump `readyEpoch`; **Sync Workshop** refreshes Triage when `ValidateView` remounts on tab switch.)
  - When `indexEpoch` changes, if `candidatesReport?.scanned` was `true`, trigger a fresh `handleScanCandidates()` (matching `handleRefreshSteamAndTriage` at `ValidateView.tsx:248-255`) so the user does not unexpectedly lose their scanned view to the `"ready to scan"` empty state; otherwise call `loadCachedCandidates()`.

---

### 3.2 Disabled-Mod Triage UX (`web/src/views/ValidateView.tsx`, `web/src/App.tsx`, `web/src/api/types.ts`)

#### 3.2.1 Whole-Card Click-to-Inspect

- On each candidate card `<div>` in Disabled-Mod Triage (`ValidateView.tsx:700-740`):
  - Add `tabIndex={0}`, `onClick={() => onInspectMod(c.registry_id)}`, and `onKeyDown` (when `e.key === "Enter" && e.target === e.currentTarget`, call `e.preventDefault(); onInspectMod(c.registry_id)`).
  - Add `group cursor-pointer`, focus ring (`focus:outline-none focus:ring-1 focus:ring-inset focus:ring-cyan-400/70`), and hover styling (`hover:border-slate-600 hover:bg-slate-800/70` when unchecked; `hover:bg-cyan-950/35` when checked), matching `LoadOrderView.tsx`.
- On the What-If checkbox `<label>`:
  - Add `onClick={(e) => e.stopPropagation()}` so toggling selection does not open the Mod Inspector drawer.
  - Add `aria-label={`Select ${c.name} for What-If simulation`}` on the `<input type="checkbox">`.
- On the mod title `<button type="button">`:
  - Call `e.stopPropagation(); onInspectMod(c.registry_id)` so clicking the title does not double-fire `onInspectMod`.
  - Style with `cursor-pointer text-left text-sm font-semibold text-slate-100 group-hover:text-cyan-300 hover:underline`.

#### 3.2.2 Direct Enable (Per-Card & Bulk Toolbar)

- **`web/src/api/types.ts`:** Extend `DisableModResult` (lines 1129-1131) with optional `linkMoves?: LinkMoveDto[]` (or matching type from `res.link_moves`).
- **`App.tsx`:**
  - In `handleUpdateItems` (lines 965-1109):
    - Accept `deferLinkMoveToast?: boolean` in `options` alongside `deferAutoDisableToast?: boolean`.
    - When `deferLinkMoveToast` is `true`, skip calling `showToast` for `res.link_moves`.
    - Include `linkMoves: res.link_moves ?? []` on the returned `{ ok: true, ... }` object.
  - Add `handleEnableMods(registryIds: string[]): Promise<boolean>` and pass it to `ValidateView` as `onEnableMods`:
    - Reads `current = activePlaysetRef.current`; if `null`, shows an error toast (`"No active playset is loaded."`) and returns `false`.
    - Deduplicates `registryIds` (preserving order) and filters out any IDs already present with `enabled === true` in `current.items` (returns `false` if none remain).
    - Records which target IDs were already present in `current.items` (disabled) vs. unlisted (to be appended).
    - Builds `nextItems`:
      - For each target ID already in `current.items` (disabled), flips `enabled: true` in place.
      - For each target ID not yet in `current.items` (unlisted), appends:
        ```ts
        {
          type: "mod",
          registry_id: regId,
          enabled: true,
          note: "",
          id: null,
          title: null,
          collapsed: false,
          color: null,
        }
        ```
        at the end (highest priority, preserving the one-entry-per-`registry_id` playset invariant).
    - Sets `setBusyAction("enable-triage")` in a `try`/`finally` block while saving.
    - Calls `handleUpdateItems(nextItems, { optimistic: false, deferAutoDisableToast: true, deferLinkMoveToast: true })`.
    - On failure (`!res.ok`), returns `false` (leaving `handleUpdateItems`'s error toast visible).
    - On success:
      - Composes **one** toast combining:
        - Prefix: `Enabled "${modName}" in "${current.name}".` (for 1 mod) or `Enabled ${enabledIds.length} mods in "${current.name}".` (for multiple).
        - `formatLinkMovesSummary(res.linkMoves)` if `res.linkMoves` is non-empty.
        - `formatAutoDisabledPatchesWarning(autoDisabled)` if `autoDisabled` is non-empty (sets toast kind to `"warn"` instead of `"ok"`).
      - Attaches an in-context **Undo** `ToastAction` (mirroring `handleDisableMod` at `App.tsx:1186-1209`):
        - Checks that `activePlaysetRef.current?.slug === targetSlug`; otherwise shows an error toast `"Cannot undo: active playset has changed."`.
        - Reverts **only** the IDs changed by this enable: sets previously-disabled IDs back to `enabled: false`, removes appended unlisted IDs from `items`, and re-enables any `autoDisabled` patch IDs with `explicitlyEnabledPatchIds`.
      - Returns `true`.
- **`ValidateView.tsx`:**
  - Accept optional prop `onEnableMods?: (registryIds: string[]) => Promise<boolean>`.
  - Helper `isMissingOnDisk(c: CandidateScore): boolean` checking `c.reasons.includes("Mod files missing on disk")`.
  - Track `enablingTriage` state (true while `onEnableMods` promise is pending).
  - **Per-card Enable button:** Rendered on the right side of each candidate card (`onClick={(e) => { e.stopPropagation(); void handleEnableCandidateIds([c.registry_id]); }}`). Shows `"Enabling…"` while the request is in flight for that card (or disabled during any active enable). Disabled when `!activePlayset`, `!onEnableMods`, `enablingTriage`, or `isMissingOnDisk(c)` (with tooltip `"Mod files are missing on disk"` when missing, or `"No active playset"` when no playset is active).
  - **Toolbar "Enable Selected (N)" button:** Shown in the Disabled-Mod Triage action bar whenever `enableableSelectedIds.length > 0` (checked candidates that are not missing on disk). Shows `"Enabling…"` and is disabled while `enablingTriage` or `!activePlayset`. Clicking enables all `enableableSelectedIds` in a single `onEnableMods(ids)` call.
  - **Post-enable cleanup:** When `onEnableMods(ids)` resolves `true`, remove the enabled IDs from `selectedAddMods` (What-If queue) so they are no longer queued for addition, and refresh `candidatesReport` (re-scan if `candidatesReport?.scanned` was true, otherwise reload cached). When it resolves `false`, keep `selectedAddMods` intact and always clear `enablingTriage` in `finally`.

---

### 3.3 `common/planet_classes` `random_list` Object Identity

- **`stellaris_codex/formats/clausewitz.py`:**
  - Add a declarative per-block-type identity table alongside `TEMPLATE_IDENTITY_FIELDS`:
    ```python
    BLOCK_TYPE_IDENTITY_FIELDS: dict[str, dict[str, str]] = {
        "common/planet_classes": {"random_list": "name"},
    }
    ```
  - In `extract_clausewitz_objects`:
    - Resolve `block_type_identities: dict[str, str] | None` by prefix match against `BLOCK_TYPE_IDENTITY_FIELDS` (`norm_rel.startswith(f"{folder}/")`).
    - In the top-level `{ ... }` block branch (when `template_spec is None`):
      - If `block_type_identities is not None and key in block_type_identities`:
        - Extract `ident = _extract_direct_child_value(tokens, i + 2, rbrace_idx if closed else n, block_type_identities[key], ignore_case=True)`.
        - If `ident` is non-empty, append `ObjectDef(object_id=ident, kind=key, start_line=tok.line, end_line=end_line, normalized_hash=_hash_tokens(tokens, i, stmt_end))`.
        - Otherwise increment `missing_id_count` and record `first_skipped_line` (same skip-note warning format as `TEMPLATE_IDENTITY_FIELDS`).
      - All other blocks in `common/planet_classes` (e.g. `pc_continental = { ... }`) continue falling through to the standard `object_id=key, kind="entry"` path.
- **`stellaris_codex/index/cache.py`:**
  - Bump `CACHE_VERSION` from `8` to `9` because parser output for `common/planet_classes` changes.

---

### 3.4 PR #45 Review Minor Cleanups

1. **Single SQLite connection in `find_launcher_playset` (`stellaris_codex/playsets/paradox_sync.py:176-206`):**
   - Extract `_query_sqlite_playsets(con: sqlite3.Connection) -> list[dict[str, Any]]` used by both `list_sqlite_playsets` and `find_launcher_playset`.
   - `find_launcher_playset` opens `launcher-v2.sqlite` once, runs `_check_sqlite_schema(con)`, resolves `_live_playsets(con)`, and if no linked ID matches, reads `mod_count` / `created_on` from `_query_sqlite_playsets(con)` on the same connection.
2. **Reject duplicate `tech_id` in `TechLayoutRequest.edits` (`stellaris_codex/api/routers/patches.py:430-465`):**
   - Before building `adj` or `entries_to_upsert`, check for duplicate `edit.tech_id` values in `req.edits` and raise `HTTPException(status_code=400, detail=f"Duplicate tech_id '{edit.tech_id}' in edits.")`.
3. **Normalize CRLF before file-tier duplicate-path check (`stellaris_codex/patch/materializer.py:532-535`):**
   - For `entry.tier == "file"`, normalize `normalized = entry.content.replace("\r\n", "\n")` before `whole_files.setdefault(relpath, normalized) != normalized`, so two identical file-tier entries differing only by `\r\n` vs `\n` do not falsely raise HTTP 409.
4. **Forward `write_cache=not state.read_only` everywhere (`stellaris_codex/api/routers/validate.py`, `stellaris_codex/validate/whatif.py`, `stellaris_codex/api/routers/playsets.py`):**
   - In `validate_candidates_scan` (`validate.py:148-154`), snapshot `write_cache = not state.read_only` under `state._lock` and pass `write_cache=write_cache` to `build_or_load_layer_manifest`.
   - Add `write_cache: bool = True` parameter to `simulate_whatif(...)` (`whatif.py:174-184`) and forward it to `build_or_load_layer_manifest`.
   - In `validate_whatif` (`validate.py:214-244`), snapshot `write_cache = not state.read_only` once under `state._lock` and pass it to **all three** sites: archive `build_or_load_layer_manifest` (`:214-219`), dir `build_or_load_layer_manifest` (`:222-227`), and `simulate_whatif` (`:231-244`).
   - In `preview_fix_dependencies` (`playsets.py:722-734`), snapshot `write_cache = not state.read_only` under `state._lock` and pass it to `simulate_whatif`.
5. **Avoid extra blank line when inserting both `tier` and `prerequisites` into a single-line tech block (`stellaris_codex/catalog/tech_tree.py:430-465`):**
   - Collect new top-level insertions (lines to insert at `top_insert_pos`) into a list `top_inserts: list[str]` in order (`tier`, then `prerequisites`).
   - Emit a single edit at `(top_insert_pos, top_insert_pos)` with `f"{top_insert_prefix}{''.join(f'{indent}{line}{nl}' for line in top_inserts)}"`, so `top_insert_prefix` (`nl` for single-line blocks) is prepended once rather than between `tier` and `prerequisites`.
6. **Preserve explicit filename edits in `handleResaveWithCurrentRule` (`web/src/views/PatchBuilderView.tsx:207, 626-646`):**
   - Note: omitting `target_filename` when the user has **not** modified `editorTargetFilename` is intentional because `update_patch_entry` (`patches.py:317-332`) recomputes `target_filename` for the new `liveRule` when `req.target_filename is None`.
   - Only pass `target_filename: editorTargetFilename.trim()` when `editorTargetFilename.trim()` differs from `(entry.target_filename ?? "").trim()`; otherwise omit `target_filename` so the backend recomputes the rule-appropriate filename.
7. **Do not re-show already-dismissed `paths.errors` warnings (`web/src/App.tsx:454-466`):**
   - Track already-announced path warning strings in a `shownPathWarningsRef = useRef<Set<string>>(new Set())`.
   - On each run, construct `nextShown = new Set<string>(currentErrors)` and only toast strings in `currentErrors` that were not already in `shownPathWarningsRef.current`; then set `shownPathWarningsRef.current = nextShown`. That way dismissed warnings are not re-toasted when a new warning appears, while an error that goes away and later recurs **is** announced again.
8. **Pluralize copy when `matches.length > 1` in `LauncherPlaysetDialog` (`web/src/components/LauncherPlaysetDialog.tsx:38-60`):**
   - Use singular wording (`"The Paradox Launcher already has a playset named ..."`, `"Leaves the existing one alone."`, `"Use the existing launcher playset?"`) when `matches.length === 1`, and plural wording (`"The Paradox Launcher already has ${matches.length} playsets named ..."`, `"Leaves the existing ones alone."`, `"Use an existing launcher playset?"`) when `matches.length > 1`.
9. **Fix stale JSDoc on `TopBarProps.onCreatePlayset` (`web/src/components/TopBar.tsx:35-36`):**
   - Update `/** Resolves to false when no playset was created. */` to `/** Resolves to an error message when no playset was created, else null. */`.

---

## 4. Goals, Non-Goals, & Anti-Goals

- **Goals:**
  - Prune orphaned Workshop descriptors stranded by stale `WorkshopItemDetails` without risking live or subscribed Workshop mods.
  - Keep Disabled-Mod Triage fresh across TopBar Re-index (without stale in-flight scan races), clickable anywhere on the card, and directly enableable (single or bulk) with an in-context **Undo** toast, combined link-move / auto-disable feedback, and `"Enabling…"` busy state.
  - Identify `common/planet_classes` `random_list` blocks by `name` with `CACHE_VERSION = 9`.
  - Clean up all nine PR #45 minor items cleanly with targeted tests.
- **Non-Goals:**
  - Changing Paradox Launcher files from Disabled-Mod Triage (enabling a mod only updates the Codex playset; **Apply to Paradox** remains the sole path that writes launcher files).
  - Adding an "Unsubscribe" or "Delete mod files from disk" action in Codex.
  - Re-architecting `TEMPLATE_IDENTITY_FIELDS` for existing template folders.
- **Anti-Goals:**
  - Never prune a `ugc_<id>.mod` whose Workshop folder exists on disk (`(workshop_dir / wid).exists()`), whose ID is in `WorkshopItemsInstalled` (or a dict-shaped `NeedsDownload` / `NeedsUpdate` block), or without a successful backup first.
  - Never trigger `onInspectMod` when clicking the What-If checkbox or the **Enable** button on a triage card.
  - Never write layer cache files during `validate_candidates_scan`, `validate_whatif`, `simulate_whatif`, or `preview_fix_dependencies` when `state.read_only` is `True`.

---

## 5. Verification Plan

- **Python unit tests (`pytest`):**
  - `tests/test_workshop_sync.py`:
    - Update `test_prune_...` (`:329-417`): `ugc_1003.mod` (missing from `workshop_dir`, absent from `WorkshopItemsInstalled`/`NeedsDownload`/`NeedsUpdate`, present only in `WorkshopItemDetails`) **is now pruned** alongside `ugc_1001.mod`.
    - Keep `test_present_but_invalid_workshop_folder_is_not_pruned` (`:598-615`) passing unchanged (since `.exists()` is kept).
    - Verify `ugc_1004.mod` (`NeedsDownload`) and `ugc_1005.mod` (`NeedsUpdate`) remain preserved when present as dict blocks.
  - `tests/test_planet_classes_identity.py` (or in `tests/test_template_identity.py`):
    - Parser test: `random_list` blocks in `common/planet_classes/*.txt` are identified by `name` (`kind="random_list"`), normal planet class blocks (`pc_continental`) keep their block name (`kind="entry"`), and a `random_list` missing `name` emits a `1 missing identity` warning.
    - Resolver test: a mod `random_list` with the same `name` as vanilla resolves as an override, while a mod `random_list` with a different `name` does not conflict.
  - Targeted tests for PR #45 cleanups:
    - `find_launcher_playset` returns expected matches with a single SQLite open.
    - `POST /api/patches/{slug}/tech-layout` returns HTTP 400 on duplicate `tech_id`.
    - `materialize_patch_tree` accepts two identical file-tier entries differing only in CRLF vs LF.
    - `validate_candidates_scan`, `validate_whatif` (both add-mod manifest calls and `simulate_whatif`), and `preview_fix_dependencies` do not write cache files when `read_only=True` / `write_cache=False`.
    - `rewrite_tech_block` inserting both `tier` and `prerequisites` into a single-line block emits no extra blank line between them.
- **Frontend unit tests (`npm test --prefix web`):**
  - `web/src/__tests__/Views.test.tsx`:
    - Clicking anywhere on a Disabled-Mod Triage card or pressing Enter calls `onInspectMod`; clicking the title calls it once; toggling the checkbox does not call `onInspectMod`.
    - Clicking per-card **Enable** calls `onEnableMods([id])` without calling `onInspectMod`; **Enable** is disabled when `"Mod files missing on disk"`.
    - Checking multiple mods reveals **Enable Selected (N)**, clicking calls `onEnableMods(ids)` once, shows `"Enabling…"` while pending, clears enabled IDs from What-If selection on success, and refreshes triage.
    - When `onEnableMods` resolves `false`, selection is kept and `enablingTriage` is cleared.
    - Changing `indexEpoch` reloads cached candidates (or re-scans when already scanned), and a superseded in-flight scan response is ignored.
  - `web/src/__tests__/App.test.tsx`:
    - `handleEnableMods` enables disabled in-playset mods in place, appends unlisted mods at bottom with `color: null`, and saves via `PUT /api/playsets/{slug}`.
    - `handleEnableMods` with no active playset or with all IDs already enabled returns `false` without saving.
    - `handleEnableMods` shows one combined toast with link-move summary, auto-disable warning, and working **Undo** action (disabling flipped IDs and removing appended IDs).
    - Dismissed `paths.errors` warnings are not re-shown when a new warning is added, and **are** re-shown if the warning disappears and later returns.
  - `web/src/__tests__/LauncherPlaysetDialog.test.tsx` (or `App.test.tsx`):
    - Plural copy renders when `matches.length > 1`, singular when `matches.length === 1`.
  - `web/src/__tests__/PatchBuilderView.test.tsx`:
    - `handleResaveWithCurrentRule` omits `target_filename` when unedited and forwards `editorTargetFilename.trim()` when explicitly edited.
- **Required checks (per `CLAUDE.md`):**
  - `ruff check stellaris_codex tests`
  - `python -m pytest -q`
  - `npm run lint --prefix web`, `npm test --prefix web`, `npm run build --prefix web` (sequentially, not concurrently with `pytest`), committing rebuilt `stellaris_codex/static/`.
- **Documentation:**
  - `CHANGELOG.md`: add user-facing entries under `## [Unreleased]` (`### Changed` for Workshop orphan pruning no longer keeping `WorkshopItemDetails`-only entries, plus `### Added` / `### Fixed` for Triage UX, `planet_classes`, and cleanups).
  - `README.md`: update line 17 (Workshop orphan pruning), line 68 (Validate tab saves inline **Enable** changes as well as **Disable**), and line 71 (Disabled-Mod Triage clickable cards + per-card **Enable** and **Enable Selected**).
  - `SECURITY.md:9` and `ARCHITECTURE.md:16`: update ACF pruning description to match the new `WorkshopItemsInstalled` (+ dict-shaped `NeedsDownload`/`NeedsUpdate`) rule.
