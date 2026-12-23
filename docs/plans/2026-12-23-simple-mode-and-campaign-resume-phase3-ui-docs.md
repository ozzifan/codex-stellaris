# Phase 3 Implementation Plan: Campaign Resume UI, Docs, Bundle Rebuild, & Live Verification

**Date:** 2026-12-23  
**Phase:** 3 of 3 (`campaign-resume-ui-docs-bundle`)  
**Parent Spec:** `docs/specs/2026-12-23-simple-mode-and-campaign-resume-design.md`  
**Base Commit:** `2eae6e7`

---

## Goal

Finish the **Simple / Advanced Mode & Campaign Resume Picker** feature on `feat/simple-mode-and-campaign-resume`:
- Wire the `/api/saves/*` endpoints into `web/src/api/types.ts` and `web/src/api/client.ts`.
- Add the **`Resume`** button to `TopBar` (visible in both Simple and Advanced modes) and build `CampaignResumeModal` (`ModalShell`, `max-w-2xl`) with diff pills, `probably renamed` notes, missing/ambiguous/version warnings, explicit confirmation before `Restore & Launch` when `mod_count === 0` / missing / ambiguous, in-flight button locking, and refresh on partial `/resume` failure.
- Land two tiny carry-over polish fixes noticed in earlier task reviews:
  - `web/src/App.tsx`: in `ModInspectorDrawer`'s `onViewConflicts`, abort without closing the drawer if `jumpToTab("conflicts")` is canceled by the unsaved-edit prompt.
  - `stellaris_codex/api/routers/saves.py`: move `state._save_active_slug(new_ps.slug)` inside the rollback `try:` block so rollback also covers `active_slug` persistence failures.
- Add comprehensive frontend tests in `web/src/__tests__/CampaignResumeModal.test.tsx` (and a small check in `App.test.tsx`).
- Update `CHANGELOG.md`, `README.md`, `ARCHITECTURE.md`, and `SECURITY.md`.
- Rebuild and commit `stellaris_codex/static/` via `npm run build` and run the full test + lint suite (`pytest`, `ruff check`, `npm test`, `npm run lint`, `npm run build`).
- Run one live Stellaris 4.6.2 `-continuelastsave` confirmation check (backing up real `continue_game.json` first and restoring it afterward).

---

## Tasks

### Task 1: Carry-Over Polish Fixes & Frontend API Types / Client

**Files:**
- `stellaris_codex/api/routers/saves.py` (move `state._save_active_slug(new_ps.slug)` inside rollback `try:`)
- `web/src/App.tsx` (change `jumpToTab` to return `boolean` or check `confirmLeaveActiveTab()` before clearing `inspectedModId` in `ModInspectorDrawer`'s `onViewConflicts`)
- `web/src/api/types.ts`
- `web/src/api/client.ts`

**Changes:**
1. In `stellaris_codex/api/routers/saves.py` (~line 316): move `state._save_active_slug(new_ps.slug)` inside the rollback `try:` block.
2. In `web/src/App.tsx`: have `jumpToTab(target)` return `boolean` (`false` if declined by `confirmLeaveActiveTab()`), and in `ModInspectorDrawer`'s `onViewConflicts`, only clear `inspectedModId` when `jumpToTab("conflicts")` returns `true`.
3. In `web/src/api/types.ts`: add TypeScript DTOs matching `stellaris_codex/api/schemas.py`:
   - `CampaignMatchKind = "recorded_playset" | "recorded_order" | "exact_playset_match" | "sav_fallback"`
   - `RenamedModMatchDto`
   - `DiffVsCurrentDto`
   - `CampaignSaveSummaryDto`
   - `CampaignSavesListResponse`
   - `RestoreCampaignResponse`
   - `ResumeCampaignResponse`
4. In `web/src/api/client.ts`: add:
   - `listCampaignSaves(limit = 8): Promise<CampaignSavesListResponse>` → `GET /api/saves/campaigns?limit=...`
   - `restoreCampaignSave(campaignDir: string, saveFilename: string): Promise<RestoreCampaignResponse>` → `POST /api/saves/restore`
   - `resumeCampaignSave(campaignDir: string, saveFilename: string): Promise<ResumeCampaignResponse>` → `POST /api/saves/resume`

---

### Task 2: `CampaignResumeModal` & `TopBar` `Resume` Button

**Files:**
- Create `web/src/components/CampaignResumeModal.tsx`
- Edit `web/src/components/TopBar.tsx`
- Edit `web/src/App.tsx`

**Changes:**
1. **`CampaignResumeModal.tsx`** (built on `ModalShell`, `max-w-2xl`):
   - Props: `open: boolean`, `paradoxStatus: ParadoxStatus`, `onClose: () => void`, `onChanged: () => Promise<void>`, `onToast: (kind: "ok" | "err", text: string) => void`.
   - Fetches `api.listCampaignSaves(8)` on open (with loading spinner, error banner, `warnings` display, and empty state when no campaigns are found).
   - Selectable list of recent campaigns (first pre-selected; keyboard/click selectable):
     - Primary row: empire name, in-game date, `Continue` pill (`is_continue_target`), `Ironman` pill (`ironman`).
     - Secondary row: last-played timestamp, game version (amber badge if `version_mismatch`), match badge (`Playset: <name>` for `recorded_playset` / `exact_playset_match`, `Saved order → <target_playset_name>` for `recorded_order`, `From save (<mod_count> mods) → <target_playset_name>` for `sav_fallback`), and `diff_vs_current` pill (`Matches current` in emerald, or `+N / -M / reordered` in amber/slate).
     - Warnings for selected campaign (compact, clear):
       - `probably_renamed` (`"StopSpam 4.5" → "StopSpam 4.6" (probably renamed)`)
       - `missing_mod_names` (uninstalled mods)
       - `ambiguous_mod_names` (duplicate mod names)
   - Footer actions (both disabled while any restore/resume request is in flight):
     - **`Restore Playset`**: calls `api.restoreCampaignSave(...)`, calls `await onChanged()`, closes modal, and shows toast (summarizing restored playset name, any warnings, probably-renamed count, or missing count).
     - **`Restore & Launch`**:
       - If the selected campaign has `mod_count === 0`, `missing_mod_names.length > 0`, or `ambiguous_mod_names.length > 0`, require explicit confirmation (`window.confirm` naming the exact issue) before calling `api.resumeCampaignSave(...)`.
       - On click (after confirmation if required), calls `api.resumeCampaignSave(...)`, calls `await onChanged()` **even on error** so any partial playset switch is immediately reflected in the app, closes modal on success with toast, or keeps modal open showing the inline error banner on failure.
       - Disabled with inline notice when `paradoxStatus.blocked_apply` is `true`.
2. **`TopBar.tsx`:**
   - Accept optional `onOpenResume?: () => void`.
   - Render a **`Resume`** button right next to **`Launch Stellaris`** (visible in both Simple and Advanced modes whenever `onOpenResume` is provided).
3. **`App.tsx`:**
   - Add `const [resumeOpen, setResumeOpen] = useState(false);`.
   - Pass `onOpenResume={() => setResumeOpen(true)}` to `TopBar`.
   - Render `<CampaignResumeModal ... />` wired to `paradoxStatus`, `refreshAllVoid`, and `showToast`.

---

### Task 3: Frontend Tests (`CampaignResumeModal.test.tsx` & `App.test.tsx`)

**Files:**
- Create `web/src/__tests__/CampaignResumeModal.test.tsx`
- Update `web/src/__tests__/App.test.tsx` (small test verifying `Resume` button opens modal in both Simple and Advanced modes and that canceling the unsaved-edit prompt from `ModInspectorDrawer`'s `View Mod Conflicts` leaves the drawer open)

**Coverage in `CampaignResumeModal.test.tsx`:**
- Loading, empty, and error states from `api.listCampaignSaves`.
- Renders empire name, date, `Continue` & `Ironman` pills, `version_mismatch` badge, match badges (`recorded_playset`, `recorded_order`, `sav_fallback`), `diff_vs_current` pills (`Matches current` vs `+N / -M / reordered`), `probably_renamed`, `missing_mod_names`, and `ambiguous_mod_names`.
- `Restore Playset` calls `api.restoreCampaignSave`, refreshes state, closes modal, and shows toast.
- `Restore & Launch` prompts confirmation on `mod_count === 0`, non-empty `missing_mod_names`, or non-empty `ambiguous_mod_names` (canceling aborts without calling API).
- `Restore & Launch` disables both footer buttons while in flight, is disabled when `paradoxStatus.blocked_apply` is `true`, calls `onChanged()` even when `api.resumeCampaignSave` rejects (partial Apply failure), and shows the inline error banner.

---

### Task 4: Docs, Bundle Rebuild, Full Verification, & Live Launch Check

**Files:**
- `CHANGELOG.md` — add `[Unreleased]` entries for Simple / Advanced Mode Toggle and Campaign Resume Picker.
- `README.md` — document Simple / Advanced Mode, Campaign Resume Picker, and `campaign_records.json` in the data-root files list.
- `ARCHITECTURE.md` — add `stellaris_codex/playsets/saves.py` and `stellaris_codex/api/routers/saves.py`.
- `SECURITY.md` — list `<user_dir>/continue_game.json` alongside `dlc_load.json` and `launcher-v2.sqlite`.
- `stellaris_codex/static/` — rebuilt and committed via `cd web && npm run build`.

**Verification:**
- `cd web && npm test && npm run lint && npm run build`
- `pytest` (full suite)
- `ruff check stellaris_codex tests`
- `git diff --exit-code stellaris_codex/static` (after committing bundle)
- **Live check note:** Verify `stellaris.exe -continuelastsave` loads the save named in `continue_game.json` once on the host (backing up real `continue_game.json` before and restoring it after).
