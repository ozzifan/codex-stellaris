# Q6 Phase 4: `PinSourcesModal`, `UpstreamDiffModal`, External Mods UI, `App.tsx` Override Gates & Docs

**Date:** 2027-01-02  
**Base Commit:** `32296ac` (`feat/patch-source-pinning`)  
**Spec:** `docs/specs/2027-01-02-patch-source-pinning-and-upstream-diff-design.md` (§3.6, §4.2, §4.3)  
**Scope:** Frontend API types/client, `PinSourcesModal.tsx`, `UpstreamDiffModal.tsx`, `PatchBuilderView.tsx` (pin button, canonical origin labels, compact Tracked External Mods section), `App.tsx` override gates (`655`, `1234`), Vitest tests, rebuilt `stellaris_codex/static/`, and docs (`CHANGELOG.md`, `ARCHITECTURE.md`, `README.md`).

---

## Goal

Ship the Q6 UI matching the Phase 3 backend contract verbatim:
1. **Pin Sources button & `PinSourcesModal.tsx`** on native patches with untracked entries (plus undo/re-pin for `new_in_patch` entries), honest provenance copy, dependency count (`N` source mods), and exclusion of non-pinnable (`source_not_active`, `source_object_missing`) entries from batch submit.
2. **Canonical origin labels** next to entry sources (`created on`, `pinned on`, `baseline from`, `new in this patch`, appending `from frozen copy` when `source_frozen_ref` is non-empty).
3. **`UpstreamDiffModal.tsx`** showing **Old Upstream → New Upstream** diffs (or `message` for `binary`, `whitespace_or_encoding_only`, `too_large`, `text_omitted`, `no_baseline`, `digest_unavailable`), plus **Re-pin to Current Upstream**.
4. **Compact Tracked External Mods section** in `PatchBuilderView.tsx` (file-tier Track Local Mod modal requiring `≥1` pinned entry, live staleness badges, **View Diff**, **Re-pin**, **Untrack**, and corrupt-sidecar recovery notice + **Reset** button calling `POST /api/external-patches/reset`).
5. **`App.tsx` override gates** at lines `655` and `1234` accepting tracked external mod IDs returned by `GET /api/external-patches` so checkbox re-enable sends `explicitly_enabled_patch_ids`.
6. **Docs:** `CHANGELOG.md` (under `## [Unreleased]`), `ARCHITECTURE.md`, and `README.md`.

---

## Files to Create / Modify

1. **`web/src/api/types.ts`** (modify)
   - Extend `PatchEntryDto` with optional provenance fields:
     - `source_pinned_at?: string`
     - `source_pin_origin?: "" | "creation" | "manual_live" | "caller" | "new_in_patch"`
     - `source_is_binary?: boolean`
     - `source_text_omitted?: boolean`
     - `source_frozen_ref?: string`
   - Add exact interfaces matching Phase 3 routes:
     - `UpstreamDiffResultDto`
     - `SourceSuggestionCandidateDto`
     - `EntrySourceSuggestionDto`
     - `PinSourcesPreviewResponse`
     - `PinSourceItemRequest` / `PinSourcesRequest` / `PinSourcesResponse`
     - `ExternalPatchEntryDto` / `TrackedExternalPatchDto` / `EligibleExternalModDto` / `ExternalPatchesListResponse`
     - `ExternalPatchPinEntryRequest` / `CreateExternalPatchRequest` / `PinExternalPatchRequest` / `ResetExternalPatchesResponse`

2. **`web/src/api/client.ts`** (modify)
   - Add methods using `requestJson()`:
     - `getPinSourcesPreview(slug)` (`GET /api/patches/{slug}/pin-sources/preview`)
     - `pinPatchSources(slug, req)` (`POST /api/patches/{slug}/pin-sources`)
     - `getNativeUpstreamDiff(slug, entryId)` (`GET /api/patches/{slug}/entries/{entry_id}/upstream-diff`)
     - `listExternalPatches()` (`GET /api/external-patches`)
     - `createExternalPatch(req)` (`POST /api/external-patches`)
     - `pinExternalPatch(trackId, req)` (`POST /api/external-patches/{track_id}/pin`)
     - `getExternalUpstreamDiff(trackId, entryId)` (`GET /api/external-patches/{track_id}/entries/{entry_id}/upstream-diff`)
     - `deleteExternalPatch(trackId)` (`DELETE /api/external-patches/{track_id}`)
     - `resetExternalPatches()` (`POST /api/external-patches/reset`)

3. **`web/src/components/patches/PinSourcesModal.tsx`** (create)
   - Uses `ModalShell` (`max-w-3xl`).
   - Loads `api.getPinSourcesPreview(slug)` on open.
   - Displays explicit honest-provenance & auto-disable banner:
     *"Pins today's installed upstream text as your baseline (labeled 'pinned on <today>' — or 'pinned from frozen copy on <today>' when a frozen copy is active). This does not verify the patch was written against today's version. Pinning enables missing-source auto-disable protection: this patch will depend on **N** source mod(s) and will be disabled automatically if any is missing from the active playset."*
   - Grouping & dependency count `N`:
     - Drive grouping and exclusion directly from `untracked[].best_confidence` (not `grouped_by_source`).
     - **Pinnable untracked entries** (`exact_match`, `link_match`, `name_match`, `path_match`, `vanilla`, `ambiguous`, `none`): pre-select nothing for `ambiguous` or `none`; give `none` entries a manual `available_sources` dropdown + `new_in_patch` toggle.
     - **Non-pinnable entries** (`source_not_active` → *"enable this mod to pin"*, `source_object_missing` → *"file or object not found"*), clearly excluded from batch submit (though users can optionally mark them `new_in_patch`).
     - **Marked `new in this patch`** (separate collapsible group so users can undo and re-pin).
     - Compute `N` as distinct non-`"vanilla"` `source_registry_id` across the current selection **plus** already-pinned entries in `patchDetail.entries` that have `source_hash` (pass `patchDetail` into the modal).
   - Send `mark_new_in_patch: true` entries **without** `source_registry_id` (omit key or `null`).
   - Confirm button calls `api.pinPatchSources(slug, { pins })` (disabled when 0 pins selected or busy), then calls `await onRefresh()` and closes the modal (ignore the response's `patch`, since `workspace.get_patch()` lacks `staleness`). Show `ApiError.detail` inline on `400`/`403`/`404`.

4. **`web/src/components/patches/UpstreamDiffModal.tsx`** (create)
   - Uses `ModalShell` (`max-w-3xl`).
   - Supports both native (`loadDiff = () => api.getNativeUpstreamDiff(slug, entryId)`) and external (`loadDiff = () => api.getExternalUpstreamDiff(trackId, entryId)`).
   - Renders header with source mod/path, canonical provenance label (and frozen-copy indicator when `source_frozen_ref` or `current_is_frozen`), and hash change metadata.
   - Renders unified diff (`Old Upstream → New Upstream`) with syntax-colored `+`/`-`/`@@` lines (and truncation notice if `diff_truncated`), or the server `message` when `available === false` or `unified_diff === ""` (covering `binary`, `whitespace_or_encoding_only`, `too_large`, `text_omitted`, `no_baseline`, `digest_unavailable`, `unchanged`, `new_in_patch`).
   - Includes **Re-pin to Current Upstream** button only when `onRepin` is provided and `diff.reason` is one of `null`, `"binary"`, `"whitespace_or_encoding_only"`, `"too_large"`, `"text_omitted"`, or `"no_baseline"` (hidden for `"source_not_in_playset"`, `"source_object_missing"`, `"digest_unavailable"`, `"new_in_patch"`). On Re-pin, call `await onRefresh()` and close/reload cleanly; show `ApiError.detail` on failure.

5. **`web/src/views/PatchBuilderView.tsx`** (modify)
   - Export small helper `formatPinOriginLabel(entry)` implementing the canonical labels:
     - `"creation"` → `created on YYYY-MM-DD` (or `created from frozen copy on YYYY-MM-DD` if `source_frozen_ref`)
     - `"manual_live"` → `pinned on YYYY-MM-DD` (or `pinned from frozen copy on YYYY-MM-DD` if `source_frozen_ref`)
     - `"caller"` → `baseline from YYYY-MM-DD` (or `baseline from frozen copy on YYYY-MM-DD` if `source_frozen_ref`)
     - `"new_in_patch"` → `new in this patch`
   - Show **Pin Sources (`N` untracked)** button in the native patch header when untracked entries exist (or when `new_in_patch` entries exist so users can reopen to undo).
   - Render `formatPinOriginLabel(selectedEntry)` next to the source metadata, and add **View Upstream Diff** button when `selectedEntry.source_hash` or `selectedEntry.source_pin_origin` is set (and not `new_in_patch`).
   - Add a compact, collapsible **Tracked External Mods** section (designed for ~6 mods):
     - Shows `store_error` warning banner + **Reset Sidecar** button (guarded by `window.confirm` naming `tracked_patches.json` and stating all tracked mods will be untracked; on error shows `ApiError.detail` then reloads the list) calling `api.resetExternalPatches()`.
     - Lists each tracked mod (marking uninstalled ones clearly), entry staleness badges, **View Diff**, **Pin more files** (reusing the Track modal in add-files mode, calling `api.pinExternalPatch(trackId, { entries: [{ entry_id, source_registry_id, source_relpath }] })`), **Re-pin** (sending only `{ entries: [{ entry_id, source_registry_id }] }`), and **Untrack**.
     - **Track Local Mod** button opens a compact `ModalShell` (reused for both new tracking and **Pin more files**):
       - Source dropdown built from `allMods` ∩ `enabledModIds` minus `codex_patch_*`, plus a `"vanilla"` option.
       - File picker using existing `api.getModFiles(source, search, 500)` (`WholeFilePatchModal.tsx:104`).
       - Computes deterministic `entry_id` as the first 16 lowercase hex chars of SHA-256 of `file:${source_registry_id}:${relpath}` (via Web Crypto `crypto.subtle.digest` with a pure-JS fallback if unavailable in test/insecure context — matching `patches.py:511`).
       - Submits `api.createExternalPatch(...)` (requiring `≥1` entry) or `api.pinExternalPatch(...)`, then calls `await onRefresh()` (single writer for the tracked-id set — no `onExternalPatchesChanged` callback).

6. **`web/src/App.tsx`** (modify)
   - Maintain `trackedExternalPatchIdsRef = useRef<Set<string>>(new Set())` as a **single writer** inside `runRefresh`:
     - Fetch `api.listExternalPatches()` inside `runRefresh`'s `Promise.all` wrapped with the same ok/err pattern as `listPatches` (`App.tsx:591-597`) so a failed fetch **never** fails the refresh.
     - Assign `trackedExternalPatchIdsRef.current = new Set(extRes.tracked.map((t) => t.registry_id))` right after `Promise.all` and **before** the `confirmedPatches` loop at `App.tsx:649`.
   - Add helper `isTrackedPatchId = (regId: string) => CODEX_PATCH_ID_RE.test(regId) || trackedExternalPatchIdsRef.current.has(regId)`.
   - Use `isTrackedPatchId(item.registry_id)` at both `App.tsx:655` and `App.tsx:1234` so checkbox re-enabling a tracked external mod sends `explicitly_enabled_patch_ids` while an already-enabled tracked mod is NOT re-sent as an override on unrelated saves.
   - Update existing `vi.mock("../api/client")` factories in `App.test.tsx`, `ModRecords.test.tsx`, `PatchBuilderView.test.tsx`, and `Q4bForkAndWholeFile.test.tsx` to stub `listExternalPatches` (default `{ tracked: [], eligible_mods: [] }`) and any new pin/diff/external methods used by `PatchBuilderView`.

7. **Tests**
   - `web/src/__tests__/Q6PinAndUpstreamDiff.test.tsx` (create):
     - `PinSourcesModal`: honest-provenance + dependency-count `N` (including already-pinned entries in `patchDetail.entries`), `source_not_active` / `source_object_missing` excluded from batch submit, `none` entries manual dropdown + `new_in_patch` toggle, `ambiguous` pre-selects nothing, `new_in_patch` undo group, `mark_new_in_patch` omits `source_registry_id`, confirm calls `onRefresh()`, error paths (`400` naming failing IDs, `403`).
     - Canonical origin labels (`created on`, `pinned on`, `from frozen copy`, `baseline from`, `new in this patch`).
     - `UpstreamDiffModal`: renders unified diff + truncation notice, `binary`, `whitespace_or_encoding_only`, `too_large`, `text_omitted`, `no_baseline`, `digest_unavailable`, `unchanged`, `source_not_in_playset`, `source_object_missing` (Re-pin hidden where ineligible), and failed Re-pin error display.
     - Compact **Tracked External Mods** section: lists tracked + uninstalled mods, `store_error` + confirmed **Reset Sidecar**, **Track Local Mod** (deterministic `entry_id`, `≥1` entry, `vanilla` + active mods source list), **Pin more files** on an already-tracked mod, **View Diff**, **Re-pin** body `{ entries: [{ entry_id, source_registry_id }] }`, **Untrack**.
   - `web/src/__tests__/App.test.tsx`: checkbox re-enable of a tracked external mod sends `explicitly_enabled_patch_ids`; already-enabled tracked external mod is NOT re-sent on unrelated save; rejected `listExternalPatches()` leaves refresh intact.
   - `web/src/__tests__/client.test.ts`: URL/verb/body encoding check for the 9 new API client methods.

8. **Docs**
   - `CHANGELOG.md` — add entry under `## [Unreleased]` covering native `upstream/` baselines, `needs_deploy` diff isolation, **Pin sources**, **Upstream Diff**, library API (`SourcePinInput`, `extract_object_hash_and_slice`), external sidecar tracking (`/api/external-patches`, `tracked_patches.json`), and backups/`.gitignore`.
   - `ARCHITECTURE.md` — mention `patch/upstream_diff.py`, `patch/external_tracking.py`, `api/routers/external_patches.py`, `codex_patches/<slug>/upstream/`, and `tracked_patches.json`.
   - `README.md` — document **Pin sources**, **View Upstream Diff**, `codex_patches/<slug>/upstream/`, **Tracked External Mods** (`<data_root>/tracked_patches.json`), and add optional `tracked_patches.json` and `tracked_patches/` to the backup-contents sentence at `README.md:241`.

---

## Verification (Sequential — do NOT run web commands concurrently with pytest)

1. `npm run lint --prefix web`
2. `npm test --prefix web`
3. `npx tsc --noEmit -p web/tsconfig.json`
4. `npm run build --prefix web` (commits rebuilt `stellaris_codex/static/`)
5. `ruff check stellaris_codex tests`
6. `python -m pytest -q`
7. Commit all Phase 4 code/static/test/docs files cleanly on `feat/patch-source-pinning` (do not push).
