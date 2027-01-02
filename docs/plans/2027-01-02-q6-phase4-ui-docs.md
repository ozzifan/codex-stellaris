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
   - Groups entries into:
     - **Pinnable untracked entries** (grouped by suggested source mod with a per-group source dropdown applying to the whole group or per-entry override, plus a toggle to mark an entry `new_in_patch`).
     - **Non-pinnable entries** (`source_not_active` → *"enable this mod to pin"*, `source_object_missing` → *"file or object not found"*), clearly excluded from batch submit (though users can optionally mark them `new_in_patch`).
     - **Marked `new in this patch`** (separate collapsible group so users can undo and re-pin).
   - Confirm button calls `api.pinPatchSources(slug, { pins })` (disabled when 0 pins selected or busy) and passes updated patch detail back to parent.

4. **`web/src/components/patches/UpstreamDiffModal.tsx`** (create)
   - Uses `ModalShell` (`max-w-3xl`).
   - Supports both native (`loadDiff = () => api.getNativeUpstreamDiff(slug, entryId)`) and external (`loadDiff = () => api.getExternalUpstreamDiff(trackId, entryId)`).
   - Renders header with source mod/path, canonical provenance label (and frozen-copy indicator when `source_frozen_ref` or `current_is_frozen`), and hash change metadata.
   - Renders unified diff (`Old Upstream → New Upstream`) with syntax-colored `+`/`-`/`@@` lines (and truncation notice if `diff_truncated`), or the server `message` when `available === false` or `unified_diff === ""` (covering `binary`, `whitespace_or_encoding_only`, `too_large`, `text_omitted`, `no_baseline`, `digest_unavailable`, `unchanged`, `new_in_patch`).
   - Includes **Re-pin to Current Upstream** button (when `onRepin` is provided and entry is not `new_in_patch`).

5. **`web/src/views/PatchBuilderView.tsx`** (modify)
   - Export small helper `formatPinOriginLabel(entry)` implementing the canonical labels:
     - `"creation"` → `created on YYYY-MM-DD` (or `created from frozen copy on YYYY-MM-DD` if `source_frozen_ref`)
     - `"manual_live"` → `pinned on YYYY-MM-DD` (or `pinned from frozen copy on YYYY-MM-DD` if `source_frozen_ref`)
     - `"caller"` → `baseline from YYYY-MM-DD` (or `baseline from frozen copy on YYYY-MM-DD` if `source_frozen_ref`)
     - `"new_in_patch"` → `new in this patch`
   - Show **Pin Sources (`N` untracked)** button in the native patch header when untracked entries exist (or when `new_in_patch` entries exist so users can reopen to undo).
   - Render `formatPinOriginLabel(selectedEntry)` next to the source metadata, and add **View Upstream Diff** button when `selectedEntry.source_hash` or `selectedEntry.source_pin_origin` is set (and not `new_in_patch`).
   - Add a compact, collapsible **Tracked External Mods** section (designed for ~6 mods):
     - Shows `store_error` warning banner + **Reset Sidecar** button (`api.resetExternalPatches()`) if `store_error` is non-null.
     - Lists each tracked mod (marking uninstalled ones clearly), entry staleness badges, **View Diff**, **Re-pin** (resending only `entry_id` + `source_registry_id`), and **Untrack**.
     - **Track Local Mod** button opens a compact `ModalShell` picking an eligible untracked local mod and adding `≥1` file-tier source entry `(source_registry_id, source_relpath)` (submitting `api.createExternalPatch(...)`).
     - Calls optional callback `onExternalPatchesChanged?.(registryIds)` whenever the tracked list loads or mutates so `App.tsx` updates its override gate set.

6. **`web/src/App.tsx`** (modify)
   - Maintain `trackedExternalPatchIdsRef = useRef<Set<string>>(new Set())` (populated from `api.listExternalPatches()` on initial/refresh load and updated via `PatchBuilderView`'s `onExternalPatchesChanged`).
   - Add helper `isTrackedPatchId = (regId: string) => CODEX_PATCH_ID_RE.test(regId) || trackedExternalPatchIdsRef.current.has(regId)`.
   - Use `isTrackedPatchId(item.registry_id)` at both `App.tsx:655` and `App.tsx:1234` so checkbox re-enabling a tracked external mod sends `explicitly_enabled_patch_ids`.

7. **Tests**
   - `web/src/__tests__/Q6PinAndUpstreamDiff.test.tsx` (create):
     - `PinSourcesModal`: honest-provenance + dependency-count copy, `source_not_active` / `source_object_missing` excluded from batch submit, `new_in_patch` undo group, confirm submits expected payload.
     - Canonical origin labels (`created on`, `pinned on`, `from frozen copy`, `baseline from`, `new in this patch`).
     - `UpstreamDiffModal`: renders unified diff + truncation notice, `binary`, `whitespace_or_encoding_only`, `too_large`, `text_omitted`, `no_baseline`, and **Re-pin** button.
     - Compact **Tracked External Mods** section: lists tracked + uninstalled mods, `store_error` + **Reset Sidecar**, **Track Local Mod** requires `≥1` entry, **View Diff**, **Re-pin**, **Untrack**.
     - `App.tsx` override gate: checkbox re-enable of a tracked external mod includes its `registry_id` in `explicitly_enabled_patch_ids`.

8. **Docs**
   - `CHANGELOG.md` — add entry under `## [Unreleased]` covering native `upstream/` baselines, `needs_deploy` diff isolation, **Pin sources**, **Upstream Diff**, library API (`SourcePinInput`, `extract_object_hash_and_slice`), external sidecar tracking (`/api/external-patches`, `tracked_patches.json`), and backups/`.gitignore`.
   - `ARCHITECTURE.md` — mention `patch/upstream_diff.py`, `patch/external_tracking.py`, `api/routers/external_patches.py`, `codex_patches/<slug>/upstream/`, and `tracked_patches.json`.
   - `README.md` — document **Pin sources**, **View Upstream Diff**, `codex_patches/<slug>/upstream/`, and **Tracked External Mods** (`<data_root>/tracked_patches.json`).

---

## Verification (Sequential — do NOT run web commands concurrently with pytest)

1. `npm run lint --prefix web`
2. `npm test --prefix web`
3. `npx tsc --noEmit -p web/tsconfig.json`
4. `npm run build --prefix web` (commits rebuilt `stellaris_codex/static/`)
5. `ruff check stellaris_codex tests`
6. `python -m pytest -q`
7. Commit all Phase 4 code/static/test/docs files cleanly on `feat/patch-source-pinning` (do not push).
