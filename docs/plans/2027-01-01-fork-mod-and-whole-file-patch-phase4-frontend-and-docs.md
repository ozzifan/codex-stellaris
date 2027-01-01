# Phase 4 Plan: Finalize Progress Bar, Update Launcher Flow, `ForkModModal`, `WholeFilePatchModal`, Static Rebuild & Docs

**Spec:** `docs/specs/2027-01-01-fork-mod-and-whole-file-patch-design.md` (§3, §5)  
**Phase:** 4 of 4 (`frontend-and-docs`)  
**Base HEAD:** Phase 3 (`e985bd3`) on `feat/fork-mod-and-whole-file-patch`  
**Goal:** Add DTOs and client methods for all Q4b endpoints, render the live Finalize progress bar inside the open Finalize dialog (clamping determinate % and showing indeterminate when `active === false`), reframe the Launch menu (`Direct Executable` first, `Update Launcher` with confirm dialog sending `force: true`), add `ForkModModal` + `"Upstream updated"` badge + **Mark checked** in `ModInspectorDrawer` and `LoadOrderView`, add `WholeFilePatchModal` wired from both `ModInspectorDrawer` and `PatchBuilderView`, add Vitest tests, rebuild `stellaris_codex/static/`, and update `CHANGELOG.md` and `README.md`.

---

## Step 1: API Types & Client Methods (`web/src/api/types.ts`, `web/src/api/client.ts`)
- **File:** `web/src/api/types.ts`
  - Add `FinalizeProgressDto`:
    `{ active: boolean; slug: string | null; done_mods: number; total_mods: number; done_bytes: number; total_bytes: number; current_mod: string | null }`
  - Extend `ModRecordDto` with optional upstream fields:
    `upstream_workshop_id?: string | null; upstream_registry_id?: string | null; upstream_updated?: number | null; forked_at?: string | null; upstream_update_available?: boolean; upstream_current_updated?: number | null;`
  - Add `ForkModRequest`, `ForkModResponse`, `ModFileItemDto`, `ModFilesResponse`, `CreatePatchEntryFromModRequest`, `CreatePatchEntryFromModResponse`.
- **File:** `web/src/api/client.ts`
  - Add `getFinalizeProgress(): Promise<FinalizeProgressDto>` → `GET /api/frozen-mods/progress`
  - Update `launchGame(mode: "steam" | "direct", force?: boolean)` → `POST /api/launch` sending `{ mode, ...(force ? { force: true } : {}) }`
  - Add `forkMod(req: ForkModRequest): Promise<ForkModResponse>` → `POST /api/mods/fork`
  - Add `markUpstreamChecked(registryId: string): Promise<ModRecordsResponse>` → `POST /api/mod-records/${encodeURIComponent(registryId)}/upstream-checked`
  - Add `getModFiles(registryId: string, search?: string, limit?: number): Promise<ModFilesResponse>` → `GET /api/mods/files?...`
  - Add `createPatchEntryFromMod(slug: string, req: CreatePatchEntryFromModRequest): Promise<CreatePatchEntryFromModResponse>` → `POST /api/patches/${encodeURIComponent(slug)}/entries/from-mod`

## Step 2: Finalize Progress Bar & Launch Menu Reframe (`web/src/components/TopBar.tsx`, `web/src/App.tsx`)
- **File:** `web/src/components/TopBar.tsx`
  - **Finalize progress bar (inside the open Finalize dialog, lines 1070–1103):**
    - While `busyAction === "finalize"` and `finalizeDialogOpen`, poll `api.getFinalizeProgress()` every `500 ms` (cleaning up on unmount or when busy ends). Ignore poll errors silently (keep last displayed value, no toast).
    - When `progress?.active` and `progress.total_bytes > 0`: render a determinate bar (clamped to `0–100%` in case a same-size hash mismatch double-counts bytes) with label `Freezing ${done_mods}/${total_mods} · ${formatBytes(done_bytes)} / ${formatBytes(total_bytes)}` and truncated `current_mod` below.
    - When `busyAction === "finalize"` and `!progress?.active` (before start, after reset, or on poll error): render an **indeterminate** shimmering bar labeled `"Preparing snapshot…"`.
  - **Launch menu reframe (lines 619–639):**
    - Put **`Direct Executable`** (`EXE`) **first** (top/default).
    - Replace **`Launch via Steam`** with **`Update Launcher`** (`Launcher`).
    - When `status?.last_apply_skipped_frozen?.length > 0`, clicking **`Update Launcher`** opens a confirmation dialog (*"Opens Paradox Launcher to register the new frozen mods. Close it without clicking Play, then click Apply to Paradox again."*). Confirming calls `onLaunch("steam", true)`.
- **File:** `web/src/App.tsx`
  - Update `handleLaunch(mode, force?)` to pass `force` to `api.launchGame(mode, force)`.
  - Pass `onForkMod` / `onRefreshAfterFork` and `onOpenWholeFilePatch` callbacks as needed.

## Step 3: `ForkModModal` & Upstream Badges (`web/src/components/ForkModModal.tsx`, `web/src/components/ModInspectorDrawer.tsx`, `web/src/views/LoadOrderView.tsx`)
- Create `web/src/components/ForkModModal.tsx`:
  - Inputs: display name (default `"<Mod Name> (Fork)"`), slug preview (`mod/<slug>.mod`), optional custom slug input.
  - Checkbox: `"Swap into active playset at current load-order position"`. When `finalized === true`, set value to `false`, disable it, and show `"Un-finalize playset to swap in a fork — fork will still be created."`
  - Concise notes covering: frozen snapshot true-copy, `notes`/`load_after`/`dismissed` copied + other mods' `load_after` links copied (originals kept for other playsets), local forks not frozen by Finalize, historical campaign `recorded_order` behavior, and original Workshop mod left untouched.
  - On submit: call `api.forkMod(...)`, invoke completion callback with toast summarizing swap / `swap_skipped_reason` / `failed_step`, `copied_links_count`, skipped cycle/limit counts, and `launcher_notice`.
- Update `web/src/components/ModInspectorDrawer.tsx`:
  - For installed Workshop mods (`workshopId` present and not already a fork): add **Fork Locally…** button opening `ForkModModal`.
  - For forked mods (`modRecord?.upstream_update_available === true`): render amber `"Upstream updated"` badge + **Mark checked** button calling `api.markUpstreamChecked(registryId)` and updating `onModRecordsChanged`.
  - For any installed mod: add **Override Whole File…** button opening `WholeFilePatchModal`.
- Update `web/src/views/LoadOrderView.tsx`:
  - When `record?.upstream_update_available === true`, show a compact amber `"Upstream updated"` chip on the mod row.

## Step 4: `WholeFilePatchModal` (`web/src/components/WholeFilePatchModal.tsx`, `web/src/views/PatchBuilderView.tsx`)
- Create `web/src/components/WholeFilePatchModal.tsx`:
  - Source mod selector (pre-filled when opened from `ModInspectorDrawer`), searchable file list backed by `api.getModFiles(registryId, search)`, showing `relpath`, human size, and extension-based `Text` / `Binary` badge.
  - Target patch selector (existing patches or inline create-new patch).
  - No `target_filename` field (always overrides at exact original path).
  - **Add Whole File to Patch** calls `api.createPatchEntryFromMod(slug, { source_registry_id, source_relpath })`. If HTTP `409` returns `code === "entry_exists"`, show an explicit confirm button to retry with `replace: true`.
- Update `web/src/views/PatchBuilderView.tsx`:
  - Add **Add Whole File from Mod…** button in the patch entries toolbar opening `WholeFilePatchModal` pre-targeted to the selected patch.

## Step 5: Frontend Tests (`web/src/__tests__/`)
- Update mocks in `App.test.tsx`, `Views.test.tsx`, `PatchBuilderView.test.tsx`, and `ModRecords.test.tsx` for the new client methods.
- Add focused tests covering:
  - `client.test.ts`: all new client methods (`getFinalizeProgress`, `launchGame("steam", true)`, `forkMod`, `markUpstreamChecked`, `getModFiles`, `createPatchEntryFromMod`).
  - `TopBar`: determinate progress bar inside Finalize dialog while active, indeterminate `"Preparing snapshot…"` while `active === false`, silent poll error keeping last value, polling stops when done; Launch menu shows **`Direct Executable`** first and **`Update Launcher`** second; **`Update Launcher`** confirm dialog sends `force: true` when `last_apply_skipped_frozen` is non-empty.
  - `ForkModModal` & `ModInspectorDrawer`: defaults name/slug, disables and sends `swap_in_active_playset: false` when finalized, shows copied-link count + `launcher_notice`, shows `"Upstream updated"` badge + **Mark checked** calling `markUpstreamChecked`.
  - `WholeFilePatchModal` & `PatchBuilderView`: searches files, selects text/binary file, calls `createPatchEntryFromMod`, prompts and sends `replace: true` on `409` `code === "entry_exists"`.

## Step 6: Docs & Static Rebuild
- **`CHANGELOG.md` (`[Unreleased]`):** Add entries for Finalize progress bar, Fork Single Mod, Whole-File Patch UI, `Direct Executable` / `Update Launcher` reframe, and `.gitignore` updates.
- **`README.md`:** Update the Launch guard paragraph (`Direct Executable` default + `Update Launcher` confirm flow), document `<user_dir>/mod/<local_slug>/` + `<local_slug>.mod` fork files and `mod_records.json` upstream fields, whole-file overrides, and Finalize progress bar.
- Run sequentially (not while pytest runs):
  - `rtk bypass npm run lint --prefix web`
  - `npm test --prefix web`
  - `npm run build --prefix web`
- Commit `web/`, `stellaris_codex/static/`, and docs cleanly on `feat/fork-mod-and-whole-file-patch`.

## Step 7: Final Verification
- `ruff check stellaris_codex tests`
- `python -m pytest -q` (noting any host-Stellaris-running `409`s clearly if Stellaris is still open on the user's machine)
- Confirm `git status -sb` is clean on `feat/fork-mod-and-whole-file-patch`.
