# Q7 + Q8 Phase 4 Implementation Plan: Frontend Warnings, `SaveContentCheckModal`, Docs & Bundle

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans or superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Surface Q7's refined active-playset warnings (`major_older` vs quiet `minor_older`, amber `"Unavailable on Workshop"`, plain update date, `author_warning` info notice, neutral `"Mentions <confirmed_match>"`, updated `"Outdated"` quick filter) in `LoadOrderView` and `ModInspectorDrawer`, build `SaveContentCheckModal` (wired to both `LoadOrderView` and `ModInspectorDrawer`, kept mounted with a persistent `reqSeqRef`, rendered after `ModInspectorDrawer` in `App.tsx`, with no auto-prompt on mod toggle), run the read-only real-save per-category smoke check on a copied `.sav`, update docs, and commit the rebuilt `stellaris_codex/static/` bundle.

**Architecture:** Keep `SaveContentCheckModal` mounted in `App.tsx` (following the `CampaignResumeModal` pattern: `open`, `registryId`, `activePlaysetSlug`, `onClose` props; rendered after `ModInspectorDrawer` so `ModalShell`'s Escape/Tab focus ownership goes to the modal). Add shared `isCodexPatch` helper in `web/src/utils/patchRules.ts`. Reuse `ModalShell`, `api.listCampaignSaves(25)` (for dropdown fallback on scan error, mapping `matched_playset_slug === activePlaysetSlug` to `linked_to_playset`), and `api.getSaveContentUsage(params?)`.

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
- Run `web\node_modules\.bin\tsc.cmd --noEmit -p web/tsconfig.json`, `rtk bypass npm run lint --prefix web`, and `npm test --prefix web` sequentially before committing Tasks 2, 3, and 4; rebuild `stellaris_codex/static/` with `npm run build --prefix web` in Task 4.

---

### Task 1: API types, client & `isCodexPatch` helper

**Files:**
- Modify: `web/src/api/types.ts` (add optional Q7 fields on `ModSummary`: `version_detail?: VersionDetail`, `steam_delisted?: boolean`, `author_warning?: boolean`, `warning_snippet?: string`, `confirmed_for_game?: boolean`, `confirmed_match?: string`, `confirmed_snippet?: string`, `steam_updated_at?: number | null`; add `SaveContentMatchItem`, `SaveContentCategoryGroup`, `SaveContentModResult`, `SaveContentAvailableSave`, `SaveContentUsageResponse`)
- Modify: `web/src/api/client.ts` (add `getSaveContentUsage(params?: { campaign_dir?: string; save_filename?: string; registry_id?: string }): Promise<SaveContentUsageResponse>`)
- Create: `web/src/utils/patchRules.ts` (`export function isCodexPatch(registryId: string): boolean { return registryId.startsWith("mod/codex_patch_") && registryId.endsWith(".mod"); }`)

- [ ] **Step 1: Add Q7/Q8 types, `getSaveContentUsage()`, and `isCodexPatch()`**
- [ ] **Step 2: Type-check**
  - Run: `web\node_modules\.bin\tsc.cmd --noEmit -p web/tsconfig.json`
- [ ] **Step 3: Commit**
  - `git add web/src/api/types.ts web/src/api/client.ts web/src/utils/patchRules.ts`
  - `git commit -m "feat(q7+q8): add API types, client helper, and isCodexPatch utility"`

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
  - Do **not** render a green `"Confirmed"` badge.
  - Add `"Check against save"` button in the Load Order toolbar (visible in **both** Simple and Advanced modes, `disabled={!playset || busyAction !== null}`) calling `onCheckAgainstSave?.()`.
- Modify: `web/src/components/ModInspectorDrawer.tsx`
  - Add optional props `enabledModIds?: ReadonlySet<string>`, `busy?: boolean`, and `onCheckAgainstSave?: (registryId: string) => void`.
  - Import `isCodexPatch` from `../utils/patchRules`.
  - Show the same refined `version_detail` badge, prominent amber `Unavailable on Workshop` badge + tooltip, `Author notice` info callout with `warning_snippet`, and neutral `"Mentions <confirmed_match>"` (or `"Mentions current version"`) note with `confirmed_snippet` when present.
  - Replace the existing `<dt>Updated</dt>` row in the Steam Workshop Info section with the plain formatted update date (no duplicate row).
  - Show `"Check against save"` action button for enabled non-patch mods (`enabledModIds?.has(registryId) && !isCodexPatch(registryId)`), disabled when `busy` is `true`.
- Verify `web/src/components/validate/BaselineAuditPanel.tsx` does **not** include `"author_warning"` in `DISABLE_ELIGIBLE_CODES`.

- [ ] **Step 1: Update `LoadOrderView.tsx` and `ModInspectorDrawer.tsx`**
- [ ] **Step 2: Run type-check, lint, and tests sequentially**
  - `web\node_modules\.bin\tsc.cmd --noEmit -p web/tsconfig.json`
  - `rtk bypass npm run lint --prefix web`
  - `npm test --prefix web`
- [ ] **Step 3: Commit**
  - `git add web/src/views/LoadOrderView.tsx web/src/components/ModInspectorDrawer.tsx`
  - `git commit -m "feat(q7): surface version detail, Unavailable on Workshop, update date, and save check triggers"`

---

### Task 3: Q8 UI — `SaveContentCheckModal` & `App.tsx` wiring

**Files:**
- Create: `web/src/components/SaveContentCheckModal.tsx`
- Modify: `web/src/App.tsx` (keep `<SaveContentCheckModal open={...} registryId={...} activePlaysetSlug={...} onClose={...} onClearRegistryFilter={...} />` mounted **after** `<ModInspectorDrawer />` in DOM order; pass `enabledModIds`, `busy`, and `onCheckAgainstSave` to `ModInspectorDrawer` and `LoadOrderView`)

**Component Requirements (`SaveContentCheckModal.tsx`):**
- Always mounted, returns `null` when `!open` (so `reqSeqRef` survives close/reopen, matching `CampaignResumeModal`). Increment `reqSeqRef.current` whenever the modal closes so any pre-close in-flight response is discarded.
- Rendered inside `ModalShell`.
- **Loading state:** Spinner + `"Scanning save gamestate…"` while a request is in flight. Never display a different save's `mods` under a newly selected save label while scanning.
- **Request-counter guard:** Out-of-order responses from save switches or close/reopen are discarded via `reqSeqRef.current`.
- **Save selector dropdown & error state:**
  - Lists `available_saves` (empire name, in-game date, game version, `"Linked"` badge).
  - On scan error:
    - If switching saves failed after a prior successful scan, revert the dropdown selection to the last successfully scanned save (and keep its results visible with an error banner for the failed switch).
    - If the initial scan failed (no prior `available_saves`), call `api.listCampaignSaves(25)` and map `c.matched_playset_slug === activePlaysetSlug` to `linked_to_playset` so the dropdown stays populated.
    - Show a **"Try again"** button in the error state that re-issues the failed scan request (and fallback if still empty).
- **Always-visible guardrail banner** (shown even when `mods` has zero matches or `selected_save` is `null`): displays `caveat` (or fallback constant stating only the listed object types are checked — flags, variables, modifiers, technologies, and other folders are not checked; zero matches does not mean safe to remove).
- **Warnings list:** Renders `warnings` (e.g. disabled mods listed in the save, DLC warnings, unmatched `registry_id`).
- **Playset filter & zero-match toggle (playset view):**
  - Text filter matching mod name or any matched object ID (primary, shared, or ship designs).
  - `"Show mods with 0 matches"` checkbox/toggle (**off by default**). Hide a mod only when `primary_match_count === 0 && shared_match_count === 0 && ship_design_match_count === 0` — **mods with only shared matches or only ship-design matches stay visible**.
  - Single-mod view (when scoped via `registryId` from `ModInspectorDrawer`) always displays the requested mod (even at 0 matches with toggle off) and includes a `"Show all mods in playset"` button.
- **Per-mod card:**
  - Mod name + primary exclusive count badge + muted shared count badge (if any) + muted ship-designs count badge (if any).
  - **Primary matches:** Visible by default with monospace ID chips and inline `also in patch: <names>` notes when `also_in_patches.length > 0`.
  - **"Also defined by other mods" (`shared_categories`):** Kept separate from the primary exclusive count, showing each ID with `Also defined by: <names>` (and `also in patch: <names>` if present).
  - **"Ship designs" (`Ship Sizes` & `Ship Components`):** Separate collapsible section that **starts collapsed by default** (showing e.g. `Ship designs (N) ▸`). Render `Also defined by: <names>` and `also in patch: <names>` on ship-design chips when non-empty.
- **Empty save state:** Friendly message when `selected_save === null`.

- [ ] **Step 1: Create `web/src/components/SaveContentCheckModal.tsx` and wire into `web/src/App.tsx`**
- [ ] **Step 2: Run type-check, lint, and tests sequentially**
  - `web\node_modules\.bin\tsc.cmd --noEmit -p web/tsconfig.json`
  - `rtk bypass npm run lint --prefix web`
  - `npm test --prefix web`
- [ ] **Step 3: Commit**
  - `git add web/src/components/SaveContentCheckModal.tsx web/src/App.tsx`
  - `git commit -m "feat(q8): add SaveContentCheckModal and wire into App, LoadOrderView, and ModInspectorDrawer"`

---

### Task 4: Vitest Tests, Read-Only Copied-Save Smoke Check, Docs & Static Bundle Rebuild

**Files:**
- Create: `web/src/__tests__/Q7Q8WarningsAndSaveCheck.test.tsx`
- Modify: `CHANGELOG.md`, `ARCHITECTURE.md`, `README.md`
- Rebuild: `stellaris_codex/static/`

- [ ] **Step 1: Write comprehensive Vitest tests in `web/src/__tests__/Q7Q8WarningsAndSaveCheck.test.tsx`**
  - Include `getSaveContentUsage: vi.fn()` in the local `client` mock factory.
  - Q7 `LoadOrderView`:
    - `major_older` (prominent) vs `minor_older` (quiet, no `"Outdated"` text).
    - `"Outdated"` quick filter matches `major_older`, `older` without `version_detail`, and `is_outdated`, while **excluding** quiet `minor_older`.
    - Amber `"Unavailable on Workshop"` with removed/hidden/unlisted tooltip; plain update date without `"abandoned"`; never renders `confirmed_for_game` as confirmation badge; `author_warning` info pill with snippet tooltip.
  - Q7 `ModInspectorDrawer`:
    - Replaces existing `Updated` row (only one date row), renders amber `"Unavailable on Workshop"`, `author_warning` snippet, neutral `"Mentions <confirmed_match>"` text with snippet.
    - Shows `"Check against save"` for enabled non-patch mods, hides it for disabled mods and enabled Codex patches (`mod/codex_patch_*.mod`).
  - Q7 `BaselineAuditPanel`: does NOT render a Disable button for `author_warning`.
  - Q8 `SaveContentCheckModal`:
    - Loading state (`"Scanning save gamestate…"`).
    - `"not checked"` caveat banner even on zero matches or `selected_save: null`.
    - Warnings list renders disabled-mods warning and `Linked` badge renders on linked saves.
    - Name/ID filter; `"Show mods with 0 matches"` hides only all-zero mods while keeping shared-only and ship-design-only mods visible.
    - Visible matched IDs with `also in patch:` and `Also defined by:` labels (including on shared ship-design chips inside `"Ship designs"`).
    - `"Ship designs"` starts collapsed and expands on click.
    - Single-mod view shows requested mod even at 0 matches, `"Show all mods in playset"` re-requests without `registry_id`, and `mods == []` + warning renders cleanly.
    - Error handling: initial scan error triggers `listCampaignSaves(25)` fallback and `"Try again"` button; later switch error preserves dropdown (reverts to last successful save) and keeps results consistent.
    - Out-of-order save switch discarded; close-mid-scan → reopen discards the pre-close response.
  - Q8 no-auto-prompt (through `App`): toggling a mod off in `LoadOrderView` does **not** call `api.getSaveContentUsage` and does not open a save-check dialog.
  - `App.tsx` / `ModalShell` order: `SaveContentCheckModal` opens over `ModInspectorDrawer` and closes cleanly on Escape without closing the drawer behind it.

- [ ] **Step 2: Run full frontend checks sequentially**
  1. `rtk bypass npm run lint --prefix web`
  2. `web\node_modules\.bin\tsc.cmd --noEmit -p web/tsconfig.json`
  3. `npm test --prefix web`
  4. `npm run build --prefix web`

- [ ] **Step 3: Run read-only real-save per-category smoke check on a COPIED `.sav`**
  - Copy one real `.sav` from the user's `save games/` folder into a temporary directory (never open or write the original user folder directly).
  - Run a read-only `python -c` script using `extract_save_tokens()` and collecting all defined IDs across vanilla layer 0, DLC, and mod layers per category (without excluding vanilla/DLC), printing `len(defined & tokens)` per category and counting `"id"\s*=` occurrences in raw `gamestate` for `defined - tokens` to catch quoted-key-only categories. Delete the temp copy afterward.

- [ ] **Step 4: Update `CHANGELOG.md`, `ARCHITECTURE.md`, and `README.md`**
  - Add Q7 Load Order/Inspector refinements and Q8 Save-Game Content Usage Check entries under `## [Unreleased]` in `CHANGELOG.md`.
  - Update `ARCHITECTURE.md` with `playsets/save_content.py` and `GET /api/saves/content-usage`.
  - Update `README.md` (`playsets/` layout line to include `save_content.py`, plus note that `.sav` files are opened strictly read-only and never modified).

- [ ] **Step 5: Run lint check**
  - Run: `ruff check stellaris_codex tests` (and `python -m pytest -q` only if any Python files changed; never concurrently with `npm`).

- [ ] **Step 6: Commit**
  - `git add web/ stellaris_codex/static/ CHANGELOG.md ARCHITECTURE.md README.md`
  - `git commit -m "feat(q7+q8): add tests, docs, and rebuilt static bundle"`
