# Phase 3 Plan: Validate Script Docs Panel, Static Bundle & Documentation

**Date:** 2026-12-21
**Spec:** `docs/specs/2026-12-21-script-doc-check-design.md` (§5, §6)
**Scope:** Frontend API types & client methods, `ScriptDocPanel.tsx`, **Script Docs** sub-tab in `ValidateView.tsx`, Vitest tests (`web/src/__tests__/ScriptDocPanel.test.tsx`), rebuilt `stellaris_codex/static/`, and documentation/notice updates (`CHANGELOG.md`, `README.md`, `ARCHITECTURE.md`, `NOTICE.md`, `THIRD_PARTY_NOTICES.md`).

---

## Files Created / Modified

1. **Modify** `web/src/api/types.ts` (add `ScriptDocCtx`, `ScriptDocProblem`, `ScriptDocFindingDto`, `ScriptDocReportDto`)
2. **Modify** `web/src/api/client.ts` (add `fetchScriptDocs()` and `scanScriptDocs()`)
3. **Create** `web/src/components/validate/ScriptDocPanel.tsx`
4. **Modify** `web/src/views/ValidateView.tsx` (add `"script-docs"` sub-tab rendering `ScriptDocPanel`)
5. **Create** `web/src/__tests__/ScriptDocPanel.test.tsx`
6. **Rebuild** `stellaris_codex/static/` via `npm run build --prefix web`
7. **Modify** `CHANGELOG.md`, `README.md`, `ARCHITECTURE.md`, `NOTICE.md`, `THIRD_PARTY_NOTICES.md`

*(Guardrails: `validate/baseline.py`, `patch/materializer.py`, and `index/rules.py` are not modified.)*

---

## Task 1: Frontend API Types & Client (`web/src/api/types.ts`, `web/src/api/client.ts`)

1. Add `ScriptDocCtx`, `ScriptDocProblem`, `ScriptDocFindingDto`, and `ScriptDocReportDto` in `web/src/api/types.ts` matching `ScriptDocFinding` and `ScriptDocReport`.
2. Add `fetchScriptDocs()` (`GET /api/validate/script-docs`) and `scanScriptDocs()` (`POST /api/validate/script-docs/scan`) to `api` (and named exports) in `web/src/api/client.ts`.

---

## Task 2: `ScriptDocPanel.tsx` & `ValidateView.tsx` Sub-Tab

1. **Create `web/src/components/validate/ScriptDocPanel.tsx`:**
   - Props: `{ activePlaysetSlug?: string | null; onInspectMod?: (registryId: string) => void }`.
   - Mirrors `ScriptImpactPanel`'s async race protection (`loadSeqRef`, `scanSeqRef`, `reportEpochRef`, `activePlaysetSlug` reset effect invalidating in-flight scans when the active playset changes).
   - **Always-visible scope disclaimer banner:**
     *"Checks effect and trigger names only — does not check scopes, values, or changed behaviour."*
   - **Environment alerts (shown on both unscanned and scanned reports, with a **Re-check** button calling `loadCached()`):**
     - `!report.vanilla_available`: callout stating the Stellaris game directory is not configured or unreadable.
     - `!report.docs_available`: callout instructing the user to launch Stellaris once so it generates `logs/script_documentation/`.
     - `report.docs_stale`: amber warning banner stating `logs/script_documentation/` is older than the installed Stellaris executable and should be refreshed by launching the game once.
   - **Controls & Summary:**
     - Primary button labeled **Scan Script Docs** (disabled only while `scanning` or when `!vanilla_available`, so users who launch Stellaris to generate logs can click **Scan Script Docs** or **Re-check** directly without leaving the tab).
     - Error banner displayed on failed GET or POST (always clearing `scanning`/`loading`).
     - Summary KPI pills: `Unknown`, `Wrong Kind`, `BOM`, `Uncertain` (plus scanned mod/file/skipped counts and truncation badge when `truncated`).
     - Filters: mod dropdown (`all` + unique `mod_name`s), kind dropdown (`all` + 6 problem kinds), **Show Uncertain** checkbox defaulting to **unchecked (`false`)**, and search input filtering by `name`, `file`, or `mod_name`.
   - **Findings table:**
     - Columns: `Mod` (clickable to `onInspectMod` if `registry_id` present), `File:Line`, `Name` (monospace), `Context` (`effect` / `trigger`), `Kind` badge, and `Uncertain` badge when `f.uncertain` is true.
2. **Modify `web/src/views/ValidateView.tsx`:**
   - Extend `ValidateSubTab` union with `"script-docs"`.
   - Add a **Script Docs** sub-tab button next to **Script Impact**.
   - Render `<ScriptDocPanel activePlaysetSlug={activePlayset?.slug ?? null} onInspectMod={onInspectMod} />` when `subTab === "script-docs"`.

---

## Task 3: Frontend Tests (`web/src/__tests__/ScriptDocPanel.test.tsx`)

- Always-visible names-only disclaimer banner.
- `!vanilla_available` callout disables **Scan Script Docs** (`scanScriptDocs` not called); `!docs_available` callout + **Re-check** clears the callout once docs appear; `docs_stale` amber warning banner renders on both unscanned and scanned reports.
- **Scan Script Docs** button calls `api.scanScriptDocs()`, renders KPI counts, truncation badge, and certain findings while hiding uncertain findings (`capitalisation`, `unsure`, `elsewhere`) by default; checking **Show Uncertain** reveals them with the `Uncertain` badge.
- Mod, kind, and search filters narrow findings; clicking a mod calls `onInspectMod(registry_id)`.
- A POST returning `scanned: false` replaces an earlier scanned report on screen.
- Failed GET / POST shows error message and clears `scanning`.
- Switching `activePlaysetSlug` invalidates stale in-flight scan responses and reloads cached status.
- `ValidateView` integration test clicking the **Script Docs** sub-tab renders `ScriptDocPanel`.

---

## Task 4: Rebuild Static Bundle & Documentation / Notices

1. Run `npm run lint --prefix web`, `npm test --prefix web`, `npm run build --prefix web` (updates `stellaris_codex/static/`).
2. **`CHANGELOG.md`:** Create a `### Added` section above `### Fixed` under `## [Unreleased]` with a bullet for the **Script Docs** check and standalone Python library API (`check_mod_script_docs`).
3. **`README.md`:** Document **Script Docs** in the Validate section, update line 54's Validate persistence note to mention the versioned script-doc context cache in `.stellariscodex_cache/`, and list `script_docs.py` and `script_check.py` in the Architecture tree.
4. **`ARCHITECTURE.md`:** Update the `validate/` summary to mention Script Documentation checking.
5. **`NOTICE.md`:** Add **DrukhalManager** under Prior Art & Documentation Acknowledgements.
6. **`THIRD_PARTY_NOTICES.md`:** Add an **Adapted Source Code** section referencing DrukhalManager (`core/src/paradox/script_docs.rs`, `core/src/merge/script_check.rs`, commit `f0957f0`) with the upstream copyright lines (`Copyright (c) 2020 Mario (bcssov), author of Irony Mod Manager`, `Copyright (c) 2026 Dukko`) and the full MIT permission text.
7. Stage `stellaris_codex/static` explicitly with `git add -A stellaris_codex/static` (leaving untracked `Codex - Stellaris.lnk` untouched), commit Phase 3, and verify `git status --porcelain stellaris_codex/static` is empty and `git diff --exit-code stellaris_codex/static` exits 0.

---

## Verification Commands

```bash
ruff check stellaris_codex tests
pytest -q
npm run lint --prefix web
npm test --prefix web
npm run build --prefix web
# after committing rebuilt bundle:
git status --porcelain stellaris_codex/static
git diff --exit-code stellaris_codex/static
```
