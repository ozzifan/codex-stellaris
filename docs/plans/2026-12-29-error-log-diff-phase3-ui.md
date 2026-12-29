# Phase 3 Plan: Error Log Validate Sub-Tab, Baseline Health Jump Link, Tests, Docs & Static Bundle

**Date:** 2026-12-29  
**Feature Spec:** `docs/specs/2026-12-29-error-log-diff-design.md`  
**Phase:** 3 of 3 (`error-log-ui`)  
**Prerequisites:** Phase 1 (`d1c9157`), Phase 2 (`d428e00`)

---

## Goal

Build the **`Error Log`** sub-tab inside **Validate** (`Advanced` mode only; **Simple** mode stays untouched), connect **`Baseline Health`** `engine_log_errors` cards to it via **`View in Error Log`** (with **`← Back to Baseline Health`** return navigation and auto-enabling `Show Unchanged` for `0 new` mods), add frontend unit tests + two tiny Phase 2 backend test/cache-order polish fixes, update `README.md`, `ARCHITECTURE.md`, and `CHANGELOG.md`, and commit the freshly rebuilt `stellaris_codex/static/` bundle.

---

## Files to Create / Modify

1. **Modify** `web/src/api/types.ts`
2. **Modify** `web/src/api/client.ts`
3. **Create** `web/src/components/validate/ErrorLogPanel.tsx`
4. **Modify** `web/src/components/validate/BaselineAuditPanel.tsx`
5. **Modify** `web/src/views/ValidateView.tsx`
6. **Create** `web/src/__tests__/ErrorLogPanel.test.tsx` (and check Simple-mode hiding in existing tests if applicable)
7. **Minor Phase 2 polish:** `stellaris_codex/api/routers/validate.py` and `tests/test_error_log_diff.py`
8. **Modify docs:** `README.md`, `ARCHITECTURE.md`, `CHANGELOG.md`
9. **Rebuild & commit:** `stellaris_codex/static/`

---

## Step-by-Step Implementation

### Step 1: Tiny Phase 2 Polish

1. `stellaris_codex/api/routers/validate.py`: inside `pin_error_log_baseline`, assign `state.error_log_cache = new_cache` **after** `state.error_baseline_store.save_pinned(...)` succeeds so state is not mutated on a failed pin write.
2. `tests/test_error_log_diff.py`: add a direct `POST /api/saves/resume` assertion (mocking `subprocess.Popen`) verifying `last_run` capture runs before `dlc_load.json` is written.

### Step 2: Frontend Types & API Client

1. **`web/src/api/types.ts`:**
   - Add `ErrorLogCompareMode = "auto" | "last_run" | "pinned" | "all"`.
   - Add `ErrorLogSummaryMeta`:
     ```ts
     export interface ErrorLogSummaryMeta {
       log_available: boolean;
       compare_mode: "last_run" | "pinned" | "all";
       has_baseline: boolean;
       active_new_unique: number;
       active_total_unique: number;
     }
     ```
   - Add optional `error_log_summary?: ErrorLogSummaryMeta | null;` on `BaselineReport` (`web/src/api/types.ts:583-595`).
   - Add `ErrorLogBaselineMeta`, `ErrorLogBaselines`, `ErrorLogWarningItem`, `ErrorLogSummary`, `ErrorLogNoiseCounts`, `ErrorLogEntryItem`, `ErrorLogModGroup`, `ErrorLogKnockOnItem`, `ErrorLogOverriddenItem`, `ErrorLogReportResponse` matching the backend Pydantic schemas in `stellaris_codex/api/schemas.py`.
2. **`web/src/api/client.ts`:**
   - Add:
     - `getErrorLogReport(compare: ErrorLogCompareMode = "auto"): Promise<ErrorLogReportResponse>` (`GET /api/validate/error-log?compare=...`)
     - `pinErrorLogBaseline(): Promise<ErrorLogReportResponse>` (`POST /api/validate/error-log/pin`)
     - `clearErrorLogPin(): Promise<ErrorLogReportResponse>` (`DELETE /api/validate/error-log/pin`)

### Step 3: Create `web/src/components/validate/ErrorLogPanel.tsx`

Props:
- `report: ErrorLogReportResponse | null`
- `loading: boolean`
- `error: string | null`
- `compareMode: ErrorLogCompareMode`
- `onCompareModeChange: (mode: ErrorLogCompareMode) => void`
- `pinning: boolean`
- `onPinCurrentLog: () => void`
- `onClearPin: () => void`
- `onRefresh: () => void`
- `modNameMap: Map<string, ModSummary>`
- `enabledModIds?: Set<string>`
- `onInspectMod: (registryId: string) => void`
- `onDisableMod?: (registryId: string) => Promise<DisableModResult>`
- `showUnchanged: boolean`
- `onToggleShowUnchanged: (next: boolean) => void`
- `focusedModId: string | null`
- `onClearFocusedMod: () => void`
- `cameFromBaseline: boolean`
- `onBackToBaseline: () => void`

UI & Behavior:
1. **Return pill:** When `cameFromBaseline` is `true`, render a **`← Back to Baseline Health`** button at the top bar.
2. **Top Control Bar:**
   - Segmented Compare Mode toggle:
     - `Last Run` (shows short timestamp + `game_version` + `unique_signatures` when `baselines.last_run` exists; disabled with tooltip `"Apply and launch Stellaris once to capture a Last Run baseline"` when `null`),
     - `Pinned Baseline` (disabled when `baselines.pinned` is `null`),
     - `Show All`.
   - Pin actions:
     - **`Pin Current Log`** (or **`Update Pin`** when `baselines.pinned` exists), disabled when `!report?.log_available || pinning`.
     - **`Clear Pin`** shown only when `baselines.pinned` exists.
   - Short-session hint: when `compare_mode === "last_run"` and `baselines.last_run` has `unique_signatures < Math.floor(totalActiveUnique * 0.25)` (with `totalActiveUnique >= 8`), show a subtle info note recommending pinning a full-play session baseline.
   - Search box (`"Filter by mod, file path, or error text…"`), **`Show Unchanged ({N})`** toggle (hidden in `Show All` mode; defaults to `false`), and **`Refresh`** button.
3. **Staleness Warnings Banner:** Amber alert block listing every item in `report.staleness_warnings` whenever non-empty.
4. **Fuzzy Match & Truncation Notes:**
   - If `report.summary.active_fuzzy_matched_unique > 0`, show a subtle info badge: `"{N} matched by digits-collapsed fallback"`.
   - If `report.summary.truncated_signatures > 0`, show a note: `"{N} more unique entries omitted (20,000 cap)"`.
5. **Empty / Clean States:**
   - Loading spinner (initial fetch).
   - Error banner if `error` is set.
   - `!report.log_available`: informative card explaining `<user_dir>/logs/error.log` was not found and suggesting launching *Stellaris* once.
   - `compare_mode !== "all"` and `active_new_unique === 0 && knock_on_new_unique === 0`: emerald clean card (`"No new errors since <Last Run / Pinned Baseline>"`, noting how many unchanged baseline errors and noise lines were hidden, with one-click **`Show Unchanged`** button).
6. **Three Result Sections (200-entry DOM cap per mod/section with inline `Show all N entries` expander):**
   1. **Active Mod Errors:** Expandable cards per mod (`mod_groups` filtered by search and `new_unique > 0 || showUnchanged || group.registry_id === focusedModId`). Displays mod name (opens Mod Inspector drawer), load-order `#`, `{new_unique} new` + `({unchanged_unique} unchanged)` chips, and inline **`Inspect`** + **`Disable`** buttons (`onDisableMod` with `enabledModIds` check). Inside each card: compact monospace rows with `relpath:first_line` (or `(no file path)`), `New` badge (when `showUnchanged`), `Fuzzy` badge (when `matched_via_fuzzy`), multi-line-preserving error message (`whitespace-pre-wrap break-words`), and `×{occurrences}` count badge.
      - When `focusedModId` matches a card, auto-expand it and scroll it into view via a ref effect (calling `onClearFocusedMod` only when the user clicks Back or clears search/nav).
   2. **Vanilla / Unattributed Knock-On Errors:** Collapsible section (auto-expanded when `knock_on_new_unique > 0`, collapsed otherwise) listing vanilla-file and pathless engine errors.
   3. **Already Overridden by Winning Mod / Patch:** Collapsible section (**collapsed by default**) with helper subtitle (`"Parse-time errors logged while reading files or blocks already replaced by a winning mod or patch"`), showing both source mod and `"Overridden by <Winning Mod>"` chip (plus `overridden_object_id` when `override_reason === "tier2_object"`).
7. **Footer Meta Bar:** Shows `error.log` last-modified timestamp, `session_game_version`, and `"Filtered noise: X duplicate-object notices, Y descriptor lines, Z saved empire designs"`.

### Step 4: Wire `BaselineAuditPanel.tsx` & `ValidateView.tsx`

1. **`web/src/components/validate/BaselineAuditPanel.tsx`:**
   - Add optional prop `onJumpToErrorLog?: (registryId: string) => void`.
   - On `AuditFinding` cards with `finding.code === "engine_log_errors"` and `finding.registry_ids.length > 0` and `onJumpToErrorLog` provided, render a **`View in Error Log`** button (styled consistently with `Open Patch Builder` / `View Conflicts`).
2. **`web/src/views/ValidateView.tsx`:**
   - Extend `ValidateSubTab` (`ValidateView.tsx:37`) to `"baseline" | "error-log" | "triage" | "whatif" | "script-impact" | "script-docs"`.
   - Add state:
     - `errorLogReport`, `errorLogLoading`, `errorLogError`, `errorLogCompareMode` (`"auto"`), `errorLogPinning`, `errorLogShowUnchanged` (`false`), `focusedErrorModId` (`null`), `cameFromBaseline` (`false`)
     - `errorLogReqSeqRef = useRef(0)` for stale-response guarding.
   - Fetch `api.getErrorLogReport(compareMode)` on `ValidateView` mount, whenever `activePlayset?.slug` or `indexEpoch` changes, when `compareMode` changes, after an inline `Disable` succeeds inside `ErrorLogPanel`, and on manual `Refresh` (which also calls `onRefreshBaseline()`).
   - If the requested explicit `compareMode` (`"last_run"` or `"pinned"`) returns HTTP `404` (e.g., after switching playsets), gracefully fall back to `"auto"`.
   - Insert the **`Error Log`** sub-tab button immediately right of **`Baseline Health`**, with badge driven by `errorLogReport?.summary` (when loaded) or `baselineReport?.error_log_summary`:
     - If baseline exists and `active_new_unique > 0`: amber pill `{N} new`
     - If baseline exists and `active_new_unique === 0`: emerald/neutral pill `0 new`
     - If no baseline and `log_available`: slate pill `{total}`
   - `handleJumpToErrorLog(registryId: string)`:
     - Sets `cameFromBaseline = true`, `focusedErrorModId = registryId`.
     - Checks if the matching `mod_group` in `errorLogReport` has `new_unique === 0`; if so, auto-sets `errorLogShowUnchanged = true` so the target card is visible.
     - Switches `subTab = "error-log"`.
   - Confirm **Simple** mode continues hiding the entire **Validate** tab (no changes needed to `App.tsx` / `TopBar.tsx`, verified by test).

### Step 5: Frontend Tests (`web/src/__tests__/ErrorLogPanel.test.tsx`)

Cover:
- Rendering all three buckets (Active Mod Errors, Knock-On, Already Overridden collapsed by default).
- Compare mode switching (`Last Run` / `Pinned Baseline` / `Show All`) and disabled states when slots are missing.
- `Pin Current Log` / `Update Pin` / `Clear Pin` callbacks.
- `Show Unchanged` toggle and clean emerald state when `0` new errors.
- Staleness warning banner, fuzzy-match badge, and 200-entry DOM cap expander.
- Inline `Disable` button callback.
- `BaselineAuditPanel` `View in Error Log` button + `ValidateView` jump auto-enabling `Show Unchanged` for a `0 new` mod + `← Back to Baseline Health` return navigation.
- Simple mode hides Validate / Error Log tab (sanity check in existing/new test).

### Step 6: Documentation Updates & Rebuilt Static Bundle

1. **`CHANGELOG.md`:** Update/expand `## [Unreleased]` entry to describe the complete **"What Broke" `error.log` diff & attribution** feature (silent auto-capture on Apply/Launch/Resume, optional pinned baseline, `Error Log` sub-tab, `Baseline Health` Option A integration, and `.error_baselines/` sidecars).
2. **`README.md`:**
   - Update **Validate & What-If Sandbox** (note `playsets/.error_baselines/<slug>.json` as a Validate write, document the `Error Log` sub-tab and `Last Run` / `Pinned Baseline` workflow, and note health-score impact when a baseline exists and new errors appear).
   - Update **Where Codex Keeps Its Data** / **Safety Notes** if sidecar folders are enumerated.
3. **`ARCHITECTURE.md`:** Mention `playsets/.error_baselines/<slug>.json` alongside `.triage/` and `validate/error_log.py` under Consumers.
4. Note for maintainers in the final summary (not as a code blocker): the manual live smoke-check checklist on a copied user folder (`docs/review-process.md`) remains available for verifying real Paradox Launcher `dlc_load.json` mtime behavior and real `error.log` formatting.

---

## Verification Commands

Run sequentially (do not run pytest while npm build runs):

```bash
ruff check stellaris_codex tests
python -m pytest -q
npm run lint --prefix web
npm test --prefix web
(cd web && npx tsc --noEmit)
npm run build --prefix web
```

Commit the rebuilt `stellaris_codex/static/` files along with the code, tests, and docs.
