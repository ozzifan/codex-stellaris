# Q7 + Q8 Phase 4 Implementation Plan: Frontend Warnings, `SaveContentCheckModal`, Docs & Bundle

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans or superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Surface Q7's refined active-playset warnings (`major_older` vs quiet `minor_older`, amber `"Unavailable on Workshop"`, plain update date, `author_warning` info notice, neutral `"Mentions <confirmed_match>"`, updated `"Outdated"` quick filter) in `LoadOrderView` and `ModInspectorDrawer`, build `SaveContentCheckModal` (wired to both `LoadOrderView` and `ModInspectorDrawer`, mounted after `ModInspectorDrawer` in `App.tsx`, with no auto-prompt on mod toggle), run the real-save per-category smoke check, update docs, and commit the rebuilt `stellaris_codex/static/` bundle.

**Architecture:** Lift `SaveContentCheckModal` state into `App.tsx` (rendered after `ModInspectorDrawer` so `ModalShell`'s Escape/Tab focus ownership goes to the modal). Reuse existing `ModalShell`, `api.listCampaignSaves(25)` (for dropdown fallback on scan error, mapping `matched_playset_slug === activePlaysetSlug` to `linked_to_playset`), and the new `api.getSaveContentUsage(params?)`.

**Tech Stack:** React 18, TypeScript, Tailwind CSS, Lucide icons, Vitest, Testing Library, ESLint, Vite.

**Spec:** `docs/specs/2027-01-02-playset-warnings-and-save-content-check-design.md`

## Global Constraints

- Work on branch `feat/playset-warnings-and-save-content-check`; never commit or push to `main`.
- Never label any mod `"Abandoned"`, `"Probably fine"`, or `"Safe to remove"`.
- Label `steam_delisted` (`result=9`) as amber **"Unavailable on Workshop"** with tooltip *"Steam Workshop returned result=9 — item may be removed, hidden, or unlisted."*
- Never render `confirmed_for_game` as a green confirmation badge; at most `"Mentions <confirmed_match>"` (or `"Mentions current version"` when `confirmed_match` is empty) with `confirmed_snippet`.
- Do **not** add `"author_warning"` to `DISABLE_ELIGIBLE_CODES` in `BaselineAuditPanel.tsx`.
- In `ModInspectorDrawer.tsx`, replace the existing `<dt>Updated</dt>` row instead of adding a duplicate date row.
- Mount `SaveContentCheckModal` **after** `ModInspectorDrawer` in DOM order inside `App.tsx`.
- Never trigger a save scan automatically when toggling a mod on/off in `LoadOrderView`.
- Never run `web/` lint/test/build concurrently with `pytest`.
- Run `rtk bypass npm run lint --prefix web`, `web\node_modules\.bin\tsc.cmd --noEmit -p web/tsconfig.json`, `npm test --prefix web`, and `npm run build --prefix web` sequentially and commit rebuilt `stellaris_codex/static/`.

---

### Task 1: API types & client for Q7 fields and `GET /api/saves/content-usage`

**Files:**
- Modify: `web/src/api/types.ts` (add optional Q7 fields on `ModSummary`: `version_detail?: VersionDetail`, `steam_delisted?: boolean`, `author_warning?: boolean`, `warning_snippet?: string`, `confirmed_for_game?: boolean`, `confirmed_match?: string`, `confirmed_snippet?: string`, `steam_updated_at?: number | null`; add `SaveContentMatchItem`, `SaveContentCategoryGroup`, `SaveContentModResult`, `SaveContentAvailableSave`, `SaveContentUsageResponse`)
- Modify: `web/src/api/client.ts` (add `getSaveContentUsage(params?: { campaign_dir?: string; save_filename?: string; registry_id?: string }): Promise<SaveContentUsageResponse>`)

- [ ] **Step 1: Add Q7 fields to `ModSummary` and Q8 DTO interfaces in `web/src/api/types.ts`**
- [ ] **Step 2: Add `getSaveContentUsage()` to `web/src/api/client.ts`**
- [ ] **Step 3: Type-check**
  - Run: `web\node_modules\.bin\tsc.cmd --noEmit -p web/tsconfig.json`
  - Expected: Clean.
- [ ] **Step 4: Commit**
  - `git add web/src/api/types.ts web/src/api/client.ts`
  - `git commit -m "feat(q7+q8): add API types and client helper for version signals and save content usage"`

---

### Task 2: Q7 UI — `LoadOrderView`, `ModInspectorDrawer`, `BaselineAuditPanel` verification & `"Check against save"` triggers

**Files:**
- Modify: `web/src/views/LoadOrderView.tsx`
  - Refine `renderVersionBadge(status, supportedVersion, versionDetail)`:
    - `major_older`: prominent amber/rose warning pill (`Major Outdated ({ver})`) with tooltip.
    - `minor_older`: quiet muted slate pill (`{ver}`) with tooltip `"Targets an older minor version ({ver})"` — no `"Outdated"` text.
    - Keep `compatible`, `newer`, `invalid`, `unknown` pills clear.
  - Update `"Outdated"` quick filter to match `mod.version_detail === "major_older" || (mod.version_detail == null && mod.version_status === "older") || Boolean(mod.is_outdated)`.
  - Render amber **"Unavailable on Workshop"** badge when `mod.steam_delisted` is `true` (tooltip: *"Steam Workshop returned result=9 — item may be removed, hidden, or unlisted."*).
  - Render quiet plain date label (`Updated Mar 14, 2023` or locale short date, full timestamp tooltip) when `mod.steam_updated_at ?? mod.steam?.time_updated` is present — never use `"abandoned"`.
  - Render quiet `Author notice` info pill when `mod.author_warning` is `true` with `mod.warning_snippet` tooltip.
  - Do **not** render a green `"Confirmed"` badge; if `mod.confirmed_for_game` is `true`, render nothing loud on the row (or a subtle neutral tooltip / `"Mentions <confirmed_match>"` note in the inspector).
  - Add `"Check against save"` button in the Load Order toolbar (visible in **both** Simple and Advanced modes, disabled only when no active playset) calling `onCheckAgainstSave?.()`.
- Modify: `web/src/components/ModInspectorDrawer.tsx`
  - Add optional props `enabledModIds?: ReadonlySet<string>` and `onCheckAgainstSave?: (registryId: string) => void`.
  - Show the same refined `version_detail` badge, prominent amber `Unavailable on Workshop` badge + tooltip, `Author notice` info callout with `warning_snippet`, and neutral `"Mentions <confirmed_match>"` (or `"Mentions current version"`) note with `confirmed_snippet` when present.
  - Replace the existing `<dt>Updated</dt>` row in the Steam Workshop Info section with the plain formatted update date (no duplicate row).
  - Show `"Check against save"` action button for enabled non-patch mods (`enabledModIds?.has(registryId) && !isCodexPatch(registryId)`).
- Verify `web/src/components/validate/BaselineAuditPanel.tsx` does **not** include `"author_warning"` in `DISABLE_ELIGIBLE_CODES`.

- [ ] **Step 1: Update `LoadOrderView.tsx` and `ModInspectorDrawer.tsx`**
- [ ] **Step 2: Commit**
  - `git add web/src/views/LoadOrderView.tsx web/src/components/ModInspectorDrawer.tsx`
  - `git commit -m "feat(q7): surface version detail, Unavailable on Workshop, update date, and save check triggers"`

---

### Task 3: Q8 UI — `SaveContentCheckModal` & `App.tsx` wiring

**Files:**
- Create: `web/src/components/SaveContentCheckModal.tsx`
- Modify: `web/src/App.tsx` (lift `saveCheckState`, pass `enabledModIds` and `onCheckAgainstSave` to `ModInspectorDrawer` and `LoadOrderView`, render `<SaveContentCheckModal />` **after** `<ModInspectorDrawer />` in DOM order)

**Component Requirements (`SaveContentCheckModal.tsx`):**
- Rendered inside `ModalShell`.
- **Loading state:** Spinner + `"Scanning save gamestate…"` while a request is in flight.
- **Request-counter guard:** Changing the save dropdown while a scan is in flight discards stale out-of-order responses.
- **Save selector dropdown:** Lists `available_saves` (empire name, in-game date, game version, `"Linked"` badge). On scan error, keep the previously loaded `available_saves` list — or fall back to `api.listCampaignSaves(25)` mapping `c.matched_playset_slug === activePlaysetSlug` to `linked_to_playset` — so the dropdown never empties.
- **Always-visible guardrail banner** (shown even when `mods` has zero matches or `selected_save` is `null`): displays the exact `caveat` (or fallback constant stating only the listed object types are checked — flags, variables, modifiers, technologies, and other folders are not checked; zero matches does not mean safe to remove).
- **Warnings list:** Renders `warnings` (e.g. disabled mods listed in the save, DLC warnings, unmatched `registry_id`).
- **Playset filter & zero-match toggle (playset view):**
  - Text filter matching mod name or any matched object ID (primary, shared, or ship designs).
  - `"Show mods with 0 matches"` checkbox/toggle (**off by default**). Hide a mod only when `primary_match_count === 0 && shared_match_count === 0 && ship_design_match_count === 0` — **mods with only shared matches or only ship-design matches stay visible**.
  - Single-mod view (when scoped via `registry_id` from `ModInspectorDrawer`) always displays the requested mod and includes a `"Show all mods in playset"` button.
- **Per-mod card:**
  - Mod name + primary exclusive count badge + muted shared count badge (if any) + muted ship-designs count badge (if any).
  - **Primary matches:** Visible by default with monospace ID chips and inline `also in patch: <names>` notes when `also_in_patches.length > 0`.
  - **"Also defined by other mods" (`shared_categories`):** Kept separate from the primary exclusive count, showing each ID with `Also defined by: <names>` (and `also in patch: <names>` if present).
  - **"Ship designs" (`Ship Sizes` & `Ship Components`):** Separate collapsible section that **starts collapsed by default** (showing e.g. `Ship designs (N) ▸`).
- **Empty save state:** Friendly message when `selected_save === null`.

- [ ] **Step 1: Create `web/src/components/SaveContentCheckModal.tsx` and wire into `web/src/App.tsx`**
- [ ] **Step 2: Commit**
  - `git add web/src/components/SaveContentCheckModal.tsx web/src/App.tsx`
  - `git commit -m "feat(q8): add SaveContentCheckModal and wire into App, LoadOrderView, and ModInspectorDrawer"`

---

### Task 4: Vitest Tests, Real-Save Smoke Check, Docs & Static Bundle Rebuild

**Files:**
- Create: `web/src/__tests__/Q7Q8WarningsAndSaveCheck.test.tsx`
- Modify: `CHANGELOG.md`, `ARCHITECTURE.md`, `README.md`
- Rebuild: `stellaris_codex/static/`

- [ ] **Step 1: Write comprehensive Vitest tests in `web/src/__tests__/Q7Q8WarningsAndSaveCheck.test.tsx`**
  - Q7 `LoadOrderView`: `major_older` (prominent) vs `minor_older` (quiet, no `"Outdated"`), `"Outdated"` quick filter excludes quiet `minor_older`, amber `"Unavailable on Workshop"` with removed/hidden/unlisted tooltip, plain update date without `"abandoned"`, never renders `confirmed_for_game` as confirmation badge, `author_warning` info pill with snippet tooltip.
  - Q7 `ModInspectorDrawer`: replaces existing `Updated` row (only one date row), renders amber `"Unavailable on Workshop"`, `author_warning` snippet, neutral `"Mentions <confirmed_match>"` text with snippet, and shows `"Check against save"` only for enabled non-patch mods.
  - Q7 `BaselineAuditPanel`: does NOT render a Disable button for `author_warning`.
  - Q8 `SaveContentCheckModal`: loading state (`"Scanning save gamestate…"`), `"not checked"` caveat banner even on zero matches or `selected_save: null`, name/ID filter, `"Show mods with 0 matches"` hides only all-zero mods while keeping shared-only and ship-design-only mods visible, visible matched IDs with `also in patch:` and `Also defined by:` labels, `"Ship designs"` collapsed by default and expands on click, stale out-of-order save switch discarded, dropdown persists / falls back to `listCampaignSaves(25)` on scan error.
  - Q8 no-auto-prompt: toggling a mod off in `LoadOrderView` does **not** call `api.getSaveContentUsage`.
  - `App.tsx` / `ModalShell` order: `SaveContentCheckModal` opens over `ModInspectorDrawer` and closes cleanly on Escape without closing the drawer behind it.

- [ ] **Step 2: Run full frontend checks sequentially**
  1. `rtk bypass npm run lint --prefix web`
  2. `web\node_modules\.bin\tsc.cmd --noEmit -p web/tsconfig.json`
  3. `npm test --prefix web`
  4. `npm run build --prefix web`

- [ ] **Step 3: Run real-save per-category smoke check (read-only)**
  - Against a real `.sav` in the user's `save games/` folder (read-only, never modifying any save or launcher file), invoke `extract_save_tokens()` and `compute_playset_save_usage()` via `python -c` and record which of the 25 listed categories occur as values vs. zero hits in the summary.

- [ ] **Step 4: Update `CHANGELOG.md`, `ARCHITECTURE.md`, and `README.md`**
  - Add Q7 Load Order/Inspector refinements and Q8 Save-Game Content Usage Check entries under `## [Unreleased]` in `CHANGELOG.md`, update `ARCHITECTURE.md` with `playsets/save_content.py` and `GET /api/saves/content-usage`, and add a short feature line in `README.md`.

- [ ] **Step 5: Run backend tests & lint check**
  - Run: `ruff check stellaris_codex tests` (and `python -m pytest -q` only if any Python files changed; never concurrently with `npm`).

- [ ] **Step 6: Commit**
  - `git add web/ stellaris_codex/static/ CHANGELOG.md ARCHITECTURE.md README.md`
  - `git commit -m "feat(q7+q8): add tests, docs, and rebuilt static bundle"`
