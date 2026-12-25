# Auto-Disable Patches When Tracked Source Mods Are Missing — Design Specification

**Date:** 2026-12-25  
**Feature Slug:** `auto-disable-patches-missing-deps`  
**Workflow Kind:** `feature`  
**Parent Project:** Codex: Stellaris (`stellaris_codex`)

---

## 1. Goal & Scope

Automatically disable an active Codex patch mod in the **active playset** whenever **any** of its tracked non-vanilla source mods is no longer enabled and installed in that playset — whether the user just disabled/removed the mod in Codex or unsubscribed from it on Steam and ran **Re-index** / **Sync Workshop**.

This keeps playsets from silently carrying broken compatibility patches while avoiding the hazards of deleting deployed files on disk (`undeploy_patch`).

**Touchpoints:**
- Backend: new helper (e.g. `auto_disable_patches_with_missing_sources` in `stellaris_codex/patch/staleness.py`), wired into:
  - `PUT /api/playsets/{slug}` (`stellaris_codex/api/routers/playsets.py`, active playset only),
  - `CodexState._reindex_unlocked` (`stellaris_codex/api/state.py`, covering sync/background `/api/reindex`, Sync Workshop's internal reindex, startup, and post-deploy reindex).
  - Schemas in `stellaris_codex/api/schemas.py` (`UpdatePlaysetRequest`, `StatusResponse`, `SyncWorkshopResponse`).
- Frontend: `web/src/api/types.ts`, `web/src/api/client.ts`, `web/src/App.tsx` (new `"warn"` toast kind, explicit re-enable tracking, `auto_disabled_patches` handling in toast Undo, and `auto_disable_seq` dedupe for background re-index).
- Tests, rebuilt `stellaris_codex/static/`, and documentation (`CHANGELOG.md`, `docs/steam-changenotes.md`, `README.md`).

---

## 2. Approaches Considered

| Approach | Summary | Trade-offs |
|---|---|---|
| **1. Auto-disable in active playset on mod removal AND inside `_reindex_unlocked` (Selected)** | Keep deployed files in `user_dir/mod/` untouched; flip the patch's `enabled` flag to `false` in the active playset (relying on the existing `auto_edit` snapshot) whenever any tracked non-vanilla source mod is missing or no longer installed. | Safe across multiple playsets (never breaks another playset that still uses the patch), works even while Stellaris is running, 1-click Undo restores both mod and patch, and catches both interactive disables and Steam unsubscriptions across sync and background re-index. |
| 2. Auto-undeploy (`undeploy_patch`) on Re-index | Delete `user_dir/mod/codex_patch_<slug>/` and `.mod` whenever a patch's source mod is absent from the active playset. | Breaks other playsets that reference the same deployed patch, fails with HTTP 409 when Stellaris/Paradox Launcher is running, and turns a read-only refresh into a destructive disk operation. Rejected. |
| 3. Flag-only warning in Validate / Patch Builder | Leave the patch enabled and rely on `patch_source_changed` findings in Baseline Health Audit. | Already exists today; users still accidentally apply or launch with broken patches active unless they check Validate first. Rejected. |

---

## 3. Detailed Design

### 3.1 Detection Rule

Given the active playset's `items`, `descriptor_map`, `patch_workspace`, and optional `explicitly_enabled_patch_ids` / `steam_cache`:

1. **Empty-environment guard:** If `user_dir is None` or `not descriptor_map`, return immediately with `[]` (never treat an unconfigured or empty descriptor list as "all mods uninstalled").
2. **Active installed mod set:**
   ```python
   active_enabled_registry_ids = {
       item.registry_id
       for item in items
       if item.type == "mod" and item.enabled and item.registry_id in descriptor_map
   }
   ```
   A mod counts as missing if it is disabled in the playset, removed from the playset, **or** its descriptor is no longer present in `descriptor_map` (e.g. unsubscribed and pruned on Sync Workshop).
3. Inspect each **enabled** Codex patch mod in `items` (`item.type == "mod" and item.enabled` whose `registry_id` matches `mod/codex_patch_<slug>.mod`) that is **not** in `explicitly_enabled_patch_ids`:
   - Extract `slug` from `registry_id` and load entries from `patch_workspace.load_entries(slug)`.
   - **Fail-open:** Wrap slug validation and entry loading per patch in `except (GitUnavailableError, OSError, ValueError): logger.warning(...); continue`. Detection must never fail a playset save or re-index. Unreadable/corrupt entry files are left skipped (not treated as missing).
   - Collect unique tracked non-vanilla source mod IDs. **"Tracked"** means any entry with a non-empty `source_registry_id` other than `"vanilla"`, **regardless of `source_hash`** (note: entries missing `source_hash` still carry staleness status `unknown` in `staleness.py`, but their `source_registry_id` is still known):
     ```python
     tracked_sources = {
         e.source_registry_id
         for e in entries
         if e.source_registry_id and e.source_registry_id != "vanilla"
     }
     ```
   - If `tracked_sources` is empty (patches with only vanilla entries, custom entries without `source_registry_id`, or zero readable entries), **do not** auto-disable.
   - Compute:
     - `missing_sources = tracked_sources - active_enabled_registry_ids`
     - `still_active_sources = tracked_sources & active_enabled_registry_ids`
   - If `missing_sources` is non-empty, set `item.enabled = False` and append a report item:
     ```python
     {
         "slug": slug,
         "name": patch_name,
         "registry_id": registry_id,
         "missing_source_ids": sorted(missing_sources),
         "missing_source_names": [...],  # see name resolution below
         "active_source_ids": sorted(still_active_sources),
         "active_source_names": [...],
     }
     ```
4. **Source mod name resolution (for both missing and active IDs):**
   1. If `rid` is in `descriptor_map`, use `descriptor_map[rid].name`.
   2. Otherwise, if `rid` matches `mod/ugc_<id>.mod`, check the cached Steam Workshop metadata (`steam_client._load_cache()["items"].get(wid, {}).get("title")`) so pruned/uninstalled Workshop mods still show a human-readable title.
   3. Fall back to `rid`.

### 3.2 Manual Override Guard (Explicit Intent, Not Full-List Diff)

Because `App.tsx` optimistically updates `activePlaysetRef.current` and sends the full item list on every save (including separator collapses and drags), inferring manual re-enable from a server-side diff of `prev_items` vs `req.items` would falsely treat a stale concurrent echo as an explicit override.

Instead, make intent explicit:

- Add optional `explicitly_enabled_patch_ids: list[str] = Field(default_factory=list)` to `UpdatePlaysetRequest` (`PUT /api/playsets/{slug}`).
- The frontend sends `explicitly_enabled_patch_ids` when the user explicitly toggles a patch checkbox from disabled → enabled (or clicks **Undo** on a disable toast to re-enable auto-disabled patches).
- On the server, skip only patches in `explicitly_enabled_patch_ids` during auto-disable evaluation on that save.
- In `App.tsx`, track `pendingAutoDisabledPatchIdsRef` (analogous to `pendingDisabledIdsRef`) so concurrent optimistic saves do not accidentally drop the disabled state before the server-confirmed response arrives; process `auto_disabled_patches` before early-returning on stale `updateSeqRef`.

### 3.3 Triggers & Snapshot / Read-Only Safeguards

1. **Playset save / inline mod disable (`PUT /api/playsets/{slug}` in `stellaris_codex/api/routers/playsets.py`):**
   - Runs inside `with state._lock:` **only when `req.items is not None` and `valid == state.active_slug`** (never mutates inactive playsets).
   - Runs after `calculate_link_enforcement(...)` and before `state.store.save_playset(ps)`.
   - Reuses `save_playset`'s existing automatic `auto_edit` snapshot (`create_auto_snapshot=True`, the default) so no new `SnapshotReason` literal is required and no duplicate snapshot is created.
   - Always returns `"auto_disabled_patches": [...]` on the wire (`[]` when none). Typed as optional (`auto_disabled_patches?: AutoDisabledPatchDto[]`) in TypeScript so existing test mocks remain compatible.
   - Inline **Disable** buttons in `ValidateView`, `ConflictDiffDrawer`, and `EntityInspectorDrawer` all save via `PUT /api/playsets/{slug}`, so they automatically get this behavior.

2. **Re-index (`CodexState._reindex_unlocked` in `stellaris_codex/api/state.py`):**
   - Hook **once** inside `_reindex_unlocked`, right after `_refresh_descriptors()` and **before** the trailing `resolve_active()` call (avoiding a second redundant full resolve).
   - This single hook covers:
     - `POST /api/reindex` (both synchronous and background `202` mode),
     - `POST /api/steam/sync-workshop` (which calls `_reindex_unlocked` when descriptors change),
     - startup indexing, and
     - post-deploy reindex (after `deploy.py` force-enables the patch; if a source mod is already missing, auto-disable catches it immediately).
   - **Read-only guard:** Skip when `self.read_only` is `True` (used by CLI `--check` / `--validate` runs; note the API server itself does not run read-only, and Sync Workshop already returns HTTP 403 in read-only mode).
   - When one or more patches are disabled:
     - Save the updated active playset using the existing `auto_edit` snapshot (`save_playset(ps)`).
     - Latch the report on `CodexState` with a monotonic sequence counter: `last_auto_disabled_patches` and `auto_disable_seq` (incremented on each non-empty auto-disable event).
     - Expose `auto_disabled_patches` and `auto_disable_seq` on `StatusResponse` (`GET /api/status`, polled during background re-index) and `SyncWorkshopResponse` (`POST /api/steam/sync-workshop`).
   - Also run the check when `sync_workshop` skips re-index? No — if no descriptor was created/updated/pruned, `descriptor_map` did not change.

3. **Never touches Paradox Launcher files or `user_dir/mod/`:**
   - Auto-disable only updates `playsets/<slug>.json`. It never writes `dlc_load.json`, `launcher-v2.sqlite`, or `<user_dir>/mod/codex_patch_*`, so it is safe regardless of whether Stellaris is running and never affects other playsets.

### 3.4 Frontend Toast Feedback & Undo (`web/src/App.tsx`, `web/src/api/types.ts`)

1. **Toast `"warn"` kind:** Extend the toast `kind` union in `App.tsx` from `"ok" | "err"` to `"ok" | "err" | "warn"` with amber styling.
2. **Single-slot toast composition:** Because `App.tsx` has one toast slot where each `showToast` call replaces the previous one:
   - Have `handleUpdateItems` return `{ autoDisabledPatches: AutoDisabledPatchDto[] }` (or similar) so callers (`handleDisableMod`, simulated-order apply, Sync Workshop) compose **one** toast instead of overwriting a warning raised inside `handleUpdateItems`.
   - In `handleDisableMod`, keep the **Undo** button on that single toast, and capture `autoDisabledPatches.map((p) => p.registry_id)` inside the Undo closure so clicking **Undo** re-enables **both** the disabled mod **and** the auto-disabled patch(es) (passing the patch IDs in `explicitly_enabled_patch_ids`).
   - Snapshot-based **Undo / Toggle Last** in Load Order also restores both automatically via the `auto_edit` snapshot.
3. **Background Re-index / Sync Workshop dedupe:**
   - Track the last-seen `auto_disable_seq` in a ref (matching `last_workshop_sync` dedupe in `App.tsx`).
   - Whenever `status.auto_disable_seq` advances with a non-empty `status.auto_disabled_patches`, show the `"warn"` toast once and refresh the active playset so disabled checkboxes reflect immediately in Load Order.
4. **Deterministic message format (truncation limit = 2):**
   - **1 patch, all deps missing:** `Disabled patch "My Patch" (missing source mod: Gigastructures).`
   - **1 patch, combo with remaining active deps (`active_source_names.length > 0`):** `Disabled patch "Combo Patch" (missing: Mod A). Warning: it still has active dependencies (Mod B, Mod C).`
   - **2+ patches:** Name the first **2** patches, followed by `and N more` when more than 2 were disabled (e.g. `Disabled 3 patches ("Patch A", "Patch B", and 1 more) due to missing source mods.`), appending `Warning: some still have active dependencies.` if any item has `active_source_names.length > 0`.

---

## 4. Goals, Non-Goals, & Anti-Goals

- **Goals:** Auto-disable active patches whenever any tracked non-vanilla source mod is missing/uninstalled (on disable/remove or Re-index/Sync Workshop); warn explicitly when a disabled combo patch still has other active dependencies; preserve both toast Undo and snapshot Undo; allow explicit manual re-enable without fighting the user; resolve human-readable names for uninstalled Workshop mods via Steam cache.
- **Non-Goals:** Deleting or undeploying files from `user_dir/mod/`; modifying inactive playsets; auto-re-enabling patches when a mod is later re-enabled; tracking multiple source mods per single `PatchEntry` (uses existing `source_registry_id` per entry); running detection on playset activation paths that bypass PUT/Re-index (e.g. Compare Builder create+activate, imports, campaign restore — Validate still flags those).
- **Anti-Goals:** Never write to playsets in `read_only` mode; never disable all patches when `descriptor_map` is empty or `user_dir` is unset; never auto-disable patches with only vanilla or empty-`source_registry_id` entries; never fail a playset save or re-index if a patch entry file is unreadable or has an invalid slug; never treat stale optimistic client echoes as explicit manual re-enables; never block Re-index when Stellaris is running.

---

## 5. Verification Plan

- **Backend unit & API tests (new `tests/test_auto_disable_patches.py`, plus `tests/test_patch_staleness.py` / `tests/test_api.py` as appropriate):**
  - Disabling a mod via `PUT /api/playsets/{slug}` auto-disables an enabled patch tracking that mod, returns `auto_disabled_patches` with missing mod name, and saves an `auto_edit` snapshot.
  - Combo patch (entries for Mod A + Mod B): disabling Mod A auto-disables the patch and populates `active_source_names` with Mod B.
  - Vanilla-only and empty-`source_registry_id` entries are never auto-disabled; entry with non-empty `source_registry_id` and empty `source_hash` **is** tracked; unreadable/corrupt entry file and patch-shaped invalid slug fail open (save succeeds, patch left enabled).
  - Enabled mod whose descriptor is gone from `descriptor_map` triggers auto-disable on Re-index / Sync Workshop and resolves the missing mod name from the Steam metadata cache when available.
  - Empty `descriptor_map` or `user_dir=None` disables nothing.
  - `explicitly_enabled_patch_ids` allows manual re-enable while a source mod is still missing; a stale full-list echo without `explicitly_enabled_patch_ids` still auto-disables.
  - Inactive playset PUT (`valid != state.active_slug`) is skipped.
  - `CodexState.reindex()` with `read_only=True` skips auto-disable (unit test).
  - Startup / post-deploy / Sync Workshop reindex sets `auto_disabled_patches` and increments `auto_disable_seq` without touching other playsets or `user_dir/mod/`.
- **Frontend tests (`web/src/__tests__/App.test.tsx`):**
  - Composes a single `"warn"` toast for both simple auto-disable and combo-patch active-dependency warning (no overwrite by inline-disable success toast), plus deterministic truncation for 3+ patches (first 2 named + `and 1 more`).
  - Inline Disable → toast **Undo** re-enables both the mod and the auto-disabled patch (passing `explicitly_enabled_patch_ids`).
  - Snapshot-based **Undo / Toggle Last** restores both.
  - Back-to-back saves before the first response lands do not re-enable an auto-disabled patch.
  - Background Re-index completion (`status.auto_disable_seq` advancing) toasts once per sequence number and refreshes the active playset.
- **Checks (per `CLAUDE.md`):**
  - `ruff check stellaris_codex tests`
  - `pytest`
  - `npm run lint --prefix web`, `npm test --prefix web`, `npm run build --prefix web` (rebuilt `stellaris_codex/static/`)
- **Live manual smoke check:**
  - Unsubscribe a patch's source mod in Steam, run **Sync Workshop**, confirm the amber toast names the mod (not raw `mod/ugc_<id>.mod`), confirm the patch checkbox is unchecked, click **Undo / Toggle Last** to restore both, and confirm **Apply to Paradox** reports unapplied changes.
- **Docs:**
  - Update `CHANGELOG.md`, `docs/steam-changenotes.md`, and `README.md` (Patch Builder / Load Order section).
