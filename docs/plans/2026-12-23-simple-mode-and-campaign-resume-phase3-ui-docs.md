# Phase 3 Implementation Plan: Campaign Resume UI, Docs, Bundle Rebuild, & Live Verification

**Date:** 2026-12-23  
**Phase:** 3 of 3 (`campaign-resume-ui-docs-bundle`)  
**Parent Spec:** `docs/specs/2026-12-23-simple-mode-and-campaign-resume-design.md`  
**Base Commit:** `2eae6e7`

---

## Goal

Finish the **Simple / Advanced Mode & Campaign Resume Picker** feature on `feat/simple-mode-and-campaign-resume`:
- Fix `continue_game.json` `title` format (`save games/<campaign_dir>/<save_stem>`) in `saves.py` and `routers/saves.py` to match real Stellaris 4.6.2 and spec §4.2, plus complete the reuse-branch and Step-1 rollback handling in `routers/saves.py`.
- Wire the `/api/saves/*` endpoints into `web/src/api/types.ts` and `web/src/api/client.ts`.
- Add the **`Resume`** button to `TopBar` (visible in both Simple and Advanced modes) and build `CampaignResumeModal` (`ModalShell`, `max-w-2xl`, `closeDisabled={inFlight}`, nullable `paradoxStatus`, `reload()` retry & refresh, `appendLinkMovesSummary` toast, confirm gate for empty/missing/ambiguous saves).
- Fix `App.tsx` so canceling the unsaved-edit prompt from `ModInspectorDrawer`'s `View Mod Conflicts` keeps the drawer open.
- Add comprehensive frontend tests (`CampaignResumeModal.test.tsx` + `App.test.tsx`), update `CHANGELOG.md`, `README.md`, `ARCHITECTURE.md`, and `SECURITY.md`, rebuild & commit `stellaris_codex/static/`, and run the full test + lint suite.

---

## Tasks

### Task 1: Backend Rollback & `continue_game.json` Title Fix + Frontend API Types/Client

**Files:**
- `stellaris_codex/playsets/saves.py`
- `stellaris_codex/api/routers/saves.py`
- `tests/test_saves.py`
- `tests/test_saves_api.py`
- `web/src/App.tsx` (`jumpToTab` returns `boolean`)
- `web/src/api/types.ts`
- `web/src/api/client.ts`

**Changes:**
1. **`stellaris_codex/playsets/saves.py` (`write_continue_game`):**
   - Write `"title": f"save games/{save_meta.campaign_dir}/{save_meta.save_stem}"` (forward slashes, no `.sav`), matching real Stellaris 4.6.2 `continue_game.json` and spec §4.2.
   - Add helper `is_continue_target_match(continue_title: str | None, meta: SaveMeta) -> bool` that normalizes backslashes to forward slashes and compares case-insensitively against `f"save games/{meta.campaign_dir}/{meta.save_stem}"` (checking both `campaign_dir` and `save_stem`).
2. **`stellaris_codex/api/routers/saves.py`:**
   - In `GET /api/saves/campaigns`: use `is_continue_target_match(continue_title, meta)`.
   - In `_restore_campaign_locked`:
     - On the **reuse branch** (`existing_ps` updated in place): snapshot `prev_items = list(existing_ps.items)` and `prev_active_slug = state.active_slug` before mutating, and wrap save/activate/`enforce_links_and_save` in a `try/except` that restores `prev_items`, re-saves `existing_ps`, and restores `prev_active_slug` before re-raising.
     - On the **create branch**: move `state._save_active_slug(new_ps.slug)` inside the existing rollback `try:` block.
   - In `POST /api/saves/resume`: move Step 1 (`_restore_campaign_locked`) **inside** the unified `try/except` handler (using `restored_ps = None` before Step 1 so a Step 1 failure reports accurately that no launch/apply occurred, while Steps 2–4 report `restored_ps.name` and exact partial state).
3. **`tests/test_saves.py` & `tests/test_saves_api.py`:**
   - Assert `write_continue_game` writes `"save games/<campaign_dir>/<save_stem>"` and `is_continue_target` matches only the matching `(campaign_dir, save_stem)` (not a different campaign with the same `autosave_2201.01.01` stem!).
   - Add tests for reuse-branch rollback when `enforce_links_and_save` fails, and create-branch rollback when `_save_active_slug` fails.
4. **`web/src/App.tsx`:**
   - Have `jumpToTab(target)` return `boolean` (`false` if declined by `confirmLeaveActiveTab()`).
   - In `ModInspectorDrawer`'s `onViewConflicts`, only call `setInspectedModId(null)` when `jumpToTab("conflicts")` returns `true`.
5. **`web/src/api/types.ts` & `web/src/api/client.ts`:**
   - Add DTOs: `CampaignMatchKind`, `RenamedModMatchDto`, `DiffVsCurrentDto`, `CampaignSaveSummaryDto`, `CampaignSavesListResponse`, `RestoreCampaignResponse`, `ResumeCampaignResponse`.
   - Add client methods: `listCampaignSaves(limit = 8)`, `restoreCampaignSave(campaignDir, saveFilename)`, `resumeCampaignSave(campaignDir, saveFilename)`.

---

### Task 2: `CampaignResumeModal` & `TopBar` `Resume` Button

**Files:**
- Create `web/src/components/CampaignResumeModal.tsx`
- Edit `web/src/components/TopBar.tsx`
- Edit `web/src/App.tsx`

**Changes:**
1. **`CampaignResumeModal.tsx`** (`ModalShell`, `max-w-2xl`, `closeDisabled={inFlight}`):
   - Props: `open: boolean`, `paradoxStatus: ParadoxStatus | null`, `onClose: () => void`, `onChanged: () => Promise<void>`, `onToast: (kind: "ok" | "err", text: string) => void`.
   - Factor fetch into `reload()` called on open and from a **Retry** button in the fetch error banner.
   - Display `warnings` from `GET /api/saves/campaigns` when present.
   - Selectable list of recent campaigns (first pre-selected; keyboard/click selectable):
     - Empire name, in-game date, `Continue` pill (`is_continue_target`), `Ironman` pill (`ironman`).
     - Last-played timestamp, game version (amber badge if `version_mismatch`), match badge (`Playset: <name>`, `Saved order → <target_playset_name>`, or `From save (<mod_count> mods) → <target_playset_name>`), and `diff_vs_current` pill (`Matches current` or `+N / -M / reordered`).
     - Selected-campaign warnings: `probably_renamed`, `missing_mod_names`, `ambiguous_mod_names`.
   - Footer actions (both disabled while `inFlight`):
     - **`Restore Playset`** (stays enabled even when `paradoxStatus?.blocked_apply` is `true`):
       - Calls `api.restoreCampaignSave(...)`.
       - Builds toast using `appendLinkMovesSummary(..., res.link_moves)` (plus any warnings / renamed / missing counts).
       - Calls `await onChanged()` in **`finally`** so even on error the UI refreshes; on error also calls `await reload()` and displays the inline error banner (keeping the modal open).
     - **`Restore & Launch`** (disabled when `Boolean(paradoxStatus?.blocked_apply)` or `inFlight`):
       - If selected campaign has `mod_count === 0`, `missing_mod_names.length > 0`, or `ambiguous_mod_names.length > 0`, require explicit `window.confirm(...)` naming the issue before calling `api.resumeCampaignSave(...)`.
       - On success: `await onChanged()`, `onClose()`, toast with playset name and `appendLinkMovesSummary`.
       - On error: `await onChanged()`, `await reload()`, keep modal open with inline error banner.
2. **`TopBar.tsx`:**
   - Accept optional `onOpenResume?: () => void`.
   - Render **`Resume`** button right next to **`Launch Stellaris`** (visible in both Simple and Advanced modes whenever `onOpenResume` is provided).
3. **`App.tsx`:**
   - Add `resumeOpen` state, pass `onOpenResume={() => setResumeOpen(true)}` to `TopBar`, render `<CampaignResumeModal open={resumeOpen} paradoxStatus={paradoxStatus} onClose={() => setResumeOpen(false)} onChanged={refreshAllVoid} onToast={showToast} />`.

---

### Task 3: Frontend Tests (`CampaignResumeModal.test.tsx` & `App.test.tsx`)

**Files:**
- Create `web/src/__tests__/CampaignResumeModal.test.tsx`
- Update `web/src/__tests__/App.test.tsx` (add `listCampaignSaves`, `restoreCampaignSave`, `resumeCampaignSave` to `api` mock; test `Resume` opens modal in both Simple and Advanced modes; test canceling unsaved-edit prompt from `ModInspectorDrawer`'s `View Mod Conflicts` leaves drawer open)

**Coverage in `CampaignResumeModal.test.tsx`:**
- Loading, empty, error state with **Retry** button, and list `warnings` rendering.
- Campaign rows: empire name, date, `Continue` & `Ironman` pills, `version_mismatch`, match badges (`recorded_playset`, `recorded_order`, `sav_fallback`), `diff_vs_current`, `probably_renamed`, `missing_mod_names`, `ambiguous_mod_names`.
- `Restore Playset` success: calls `api.restoreCampaignSave`, calls `onChanged`, closes modal, toast includes `link_moves` summary (`appendLinkMovesSummary`).
- `Restore Playset` failure: calls `onChanged` and `reload()`, shows error banner, re-enables buttons; stays enabled under `blocked_apply`.
- `Restore & Launch` success: calls `api.resumeCampaignSave`, `onChanged` once, `onClose`, toast with playset name.
- `Restore & Launch` confirm gate: cancel aborts without calling API; accept calls `api.resumeCampaignSave` with exact `campaign_dir` and `save_filename`.
- `Restore & Launch` partial failure: calls `onChanged()` and `reload()`, keeps modal open with error banner.
- Deferred-promise in-flight lock: both footer buttons disabled and **Escape leaves modal open** while in flight.

---

### Task 4: Docs, Bundle Rebuild, Full Verification, & Live Launch Notes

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
- **Live check procedure (isolated copy per repo rule):** Run Codex with `--user-dir <copy> --data-root <empty test folder>` to generate `continue_game.json` via `write_continue_game` / `POST /api/saves/resume` (verify format matches real Stellaris 4.6.2). For the optional manual launch test, back up real `continue_game.json`, place the generated file in the real user dir for one `stellaris.exe -continuelastsave` launch, and restore the real file afterward.
