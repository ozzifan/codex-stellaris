# Phase 4 Plan: Patch Builder Staleness Badges, Static Bundle & Documentation

**Date:** 2026-12-21
**Base commit:** `690a62c` on `feat/log-paths-stale-patches-folder-rules`
**Spec:** `docs/specs/2026-12-21-log-paths-stale-patches-folder-rules-design.md` (§4.4, §5, §6)
**Scope:** Render staleness badges and the user-clicked **Re-save with current rule** action in Patch Builder, add frontend tests, rebuild and commit `stellaris_codex/static/`, and update `CHANGELOG.md` and `README.md`.

---

## Files Modified

1. `web/src/api/types.ts` — add `EntryStalenessDto` and `StalenessStatus` types; add optional `source_registry_id?: string`, `source_hash?: string`, and `staleness?: EntryStalenessDto | null` on `PatchEntryDto`; add optional `rule?: string | null` on `UpdatePatchEntryRequest` (if typed there).
2. `web/src/views/PatchBuilderView.tsx` — render staleness badges in the entry list and a banner/detail strip in the entry editor header; add the **Re-save with current rule** button for non-blocked `rule_changed` entries; keep refetching `loadPatchDetail(selectedSlug)` after every mutation so `staleness` stays fresh.
3. `web/src/__tests__/PatchBuilderView.test.tsx` — test rendering of every staleness badge state and the **Re-save with current rule** click calling `PUT /api/patches/{slug}/entries/{entry_id}` with `{ rule: live_rule }`.
4. `stellaris_codex/static/` — rebuilt via `npm run build --prefix web` and committed.
5. `CHANGELOG.md` — add entries for stale patch tracking (`source_registry_id`, `source_hash`), Patch Builder badges / **Re-save with current rule**, and the `patch_source_changed` Baseline Health Audit finding.
6. `README.md` — document the `patch_source_changed` Baseline Health Audit finding and Patch Builder staleness badges (note: README's existing FIOS/LIOS summary does not list `common/event_chains` or `common/start_screen_messages`, so that list does not require changes).

**Guardrails:**
- Never rewrite patch entries automatically — **Re-save with current rule** runs only on explicit user click.
- Keep `loadPatchDetail(selectedSlug)` after every entry mutation in `PatchBuilderView.tsx` (mutation responses do not compute `staleness`).
- Rebuild `stellaris_codex/static/` with `npm run build --prefix web` and commit the updated bundle in the same commit as the frontend changes.
- In the PR description (when opened), explicitly list every changed folder rule: `common/event_chains` (`FIOS` → `LIOS`) and `common/start_screen_messages` (`FIOS` → `DUPL`), plus confirmation that `common/scripted_loc` remains `FIOS`, and list the upgrade effects: existing `common/event_chains` object entries show **Rule changed** and need Re-save plus redeploy; existing `common/start_screen_messages` object entries are flagged and cannot be re-saved (use a full-file override); accepted `common/event_chains` conflicts whose winner flips reappear as unreviewed.

---

## Task 1: TypeScript types (`web/src/api/types.ts`)

1. Add beside `PatchEntryDto`:

   ```ts
   export type StalenessStatus =
     | "rule_changed"
     | "source_not_installed"
     | "source_not_in_playset"
     | "source_object_missing"
     | "source_changed"
     | "unknown";

   export interface EntryStalenessDto {
     status: StalenessStatus;
     detail: string;
     live_rule?: string | null;
     current_hash?: string | null;
   }
   ```

2. Extend `PatchEntryDto` with optional fields:

   ```ts
   source_registry_id?: string;
   source_hash?: string;
   staleness?: EntryStalenessDto | null;
   ```

3. Extend `UpdatePatchEntryRequest` in `web/src/api/types.ts` with `rule?: string | null;`.

---

## Task 2: Staleness badges & Re-save action (`web/src/views/PatchBuilderView.tsx`)

1. Add a small constant set matching the backend's blocked rules:

   ```ts
   const BLOCKED_OBJECT_RULES = new Set(["MERGE", "DUPL", "REPLACE_PATH"]);
   ```

2. Add a pure helper `stalenessBadgeMeta(staleness: EntryStalenessDto)` returning `{ label: string; className: string; isBlockedRule: boolean; isMuted: boolean }`:
   - `rule_changed` with non-blocked `live_rule`: **Rule changed** (amber badge, `isBlockedRule: false`).
   - `rule_changed` with blocked `live_rule` (in `BLOCKED_OBJECT_RULES`): **Folder no longer accepts object patches** (rose badge, `isBlockedRule: true`).
   - `source_changed`: **Source changed** (amber badge).
   - `source_object_missing`: **Source no longer defines this object** (amber/rose badge).
   - `source_not_in_playset`: **Source mod not in playset** (amber badge).
   - `source_not_installed`: **Source mod not installed** (rose badge).
   - `unknown`: **Source not tracked** (muted slate label, `isMuted: true`).

3. In the entry list button (`filteredEntries.map((entry) => ...)`):
   - When `entry.staleness` is non-null, render the compact badge underneath the tier/category row (or beside the rule badge) using `stalenessBadgeMeta(entry.staleness)`.

4. In the entry editor header (when `selectedEntry.staleness` is non-null):
   - Render a subtle callout strip showing the badge label and `selectedEntry.staleness.detail`.
   - When `status === "rule_changed"` and `live_rule` is present and **not** in `BLOCKED_OBJECT_RULES`:
     - Show a **Re-save with current rule** button that calls `handleResaveWithCurrentRule(selectedEntry, live_rule)`.
   - When `status === "rule_changed"` and `live_rule` **is** in `BLOCKED_OBJECT_RULES`:
     - Show the note: `"replace this entry with a full-file override"`. Do **not** show the re-save button.

5. Add `handleResaveWithCurrentRule(entry: PatchEntryDto, liveRule: string)`:
   - Guard on `selectedSlug`. Set `setBusyAction("resave-rule")` inside `try / finally`, and disable the button whenever `busyAction !== null`.
   - Sends `api.updatePatchEntry(selectedSlug, entry.entry_id, { rule: liveRule, content: entry.content_kind === "binary" ? undefined : editorContent })` (no `target_filename` so the server recomputes it while preserving any unsaved editor edits).
   - Only **after** the PUT succeeds: clear `editorDirty`, await `onRefresh()` and `loadPatchDetail(selectedSlug)` (preserving the existing refetch pattern so both `target_filename` and `staleness` update immediately), and show an OK toast. On failure, leave `editorDirty`, the badge, and the editor untouched and show an error toast via `ApiError`.

---

## Task 3: Frontend tests (`web/src/__tests__/PatchBuilderView.test.tsx`)

1. Inspect `web/src/__tests__/PatchBuilderView.test.tsx` (create it matching existing view test conventions if it does not yet exist).
2. Add `vi.mocked(api.updatePatchEntry).mockReset()` in `afterEach` so call assertions stay isolated across tests.
3. Add tests covering:
   - Each staleness status renders its exact label (using `getAllByText` where both the list badge and editor strip show the label):
     - `rule_changed` (non-blocked, e.g., `live_rule: "LIOS"`): **Rule changed** + **Re-save with current rule** button.
     - `rule_changed` (blocked, e.g., `live_rule: "DUPL"`): **Folder no longer accepts object patches** + note `"replace this entry with a full-file override"`, and **no** re-save button.
     - `source_changed`: **Source changed**.
     - `source_object_missing`: **Source no longer defines this object**.
     - `source_not_in_playset`: **Source mod not in playset**.
     - `source_not_installed`: **Source mod not installed**.
     - `unknown`: **Source not tracked**.
   - Clicking **Re-save with current rule** with unsaved edits in the editor sends `{ rule: "LIOS", content: <edited text> }` (no `target_filename`), then mock `getPatch` to return the updated entry with a new `updated_at`, a `~zz_...` filename, and `staleness: null`; assert the **Rule changed** badge and button disappear, the Target filename input shows the new filename, and `getPatch` was called again.
   - Legacy re-save transition: same click where the refreshed entry has empty source fields and `staleness: { status: "unknown", detail: "Source not tracked." }`; assert **Rule changed** and the button disappear and **Source not tracked** appears.
   - Rejection path: `updatePatchEntry` rejects with `new ApiError(409, "Cannot choose filename")`; assert error toast is called, the **Rule changed** badge stays visible, and the editor text is untouched.
   - An entry with `staleness: null` renders no staleness badge.

---

## Task 4: Static bundle & docs (`stellaris_codex/static/`, `CHANGELOG.md`, `README.md`)

1. Update `CHANGELOG.md` under `## [Unreleased]` → `### Added`:
   - Bullet describing **Stale Patch Entry Tracking & Baseline Audit Finding** (`source_registry_id`, `source_hash` on `PatchEntry`, `GET /api/patches/{slug}` `staleness`, `PUT /api/patches/{slug}/entries/{entry_id}` optional `rule` / **Re-save with current rule**, Patch Builder staleness badges, and the `patch_source_changed` Baseline Health Audit warning — noting legacy entries without hashes are reported as `unknown` / **Source not tracked**).
2. Update `README.md` with concise mentions of:
   - Patch Builder staleness badges and **Re-save with current rule**.
   - The `patch_source_changed` Baseline Health Audit warning.
3. Run `npm run lint --prefix web && npm test --prefix web && npm run build --prefix web` (note: if ESLint output is wrapped by a hook, use `rtk bypass`).
4. Commit all changes including rebuilt `stellaris_codex/static/` cleanly on `feat/log-paths-stale-patches-folder-rules`.

---

## Verification

```bash
npm run lint --prefix web
npm test --prefix web
npm run build --prefix web
ruff check stellaris_codex tests
pytest -q
git diff --exit-code stellaris_codex/static   # run AFTER committing rebuilt static bundle
```

Commit cleanly on `feat/log-paths-stale-patches-folder-rules`.
