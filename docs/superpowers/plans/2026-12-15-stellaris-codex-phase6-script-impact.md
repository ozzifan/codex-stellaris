# Phase 6 Implementation Plan: Script Breakage & Reference Impact Analyzer

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Work inside a dedicated worktree `.worktrees/phase6-script-impact` on branch `feat/phase6-script-impact`.

**Goal:** Build an on-demand, epoch-cached static script breakage and reference impact analyzer (`stellaris_codex/validate/script_impact.py`), expose it via `/api/validate/script-impact*`, and surface it in a **Script Impact** sub-tab under **Validate**.

**Spec:** [2026-12-15-stellaris-codex-phase6-script-impact-design.md](../specs/2026-12-15-stellaris-codex-phase6-script-impact-design.md)

---

### Task 1: Core Static Analyzer (`validate/script_impact.py` & `tests/test_script_impact.py`)
**Files:**
- Create: `stellaris_codex/validate/script_impact.py`
- Create: `tests/test_script_impact.py`

**Steps:**
1. Write failing unit tests in `tests/test_script_impact.py` covering:
   - `missing_reference` (`error`): reachable `inline_script = foo/bar` and `inline_script = { script = foo/baz }` under `common/inline_scripts/`, skipping unreachable orphan inline scripts; missing tech IDs in `prerequisites = { OR = { tech_missing } tech_ok }`, `has_technology = tech_missing`, and `give_technology = { tech = tech_missing }` (skipping `OR`/`AND`/`NOR`/`NOT`, `$PARAM$`, `@var`, `yes`/`no`).
   - `broken_reference` (`error`): Tier-1 shadowed file defining `my_tech` / `my_effect` absent from `winning_objects`, still called by surviving scripts (and suppressing duplicate `missing_reference` for the same mod's `my_tech`).
   - `dropped_producer` (`warning`): both Tier-1 whole-file replacement and Tier-2 object override where Mod A's losing block sets `set_country_flag`, `set_variable`, or chained `*_event` omitted directly in Mod B's winning block, while Mod A's surviving scripts consume it (`has_country_flag`, scalar `is_variable_set`, `check_variable`). Includes tests for `affected_layer != winning_layer` (never reporting `Mod A vs Mod A`) and multi-file deterministic strongest-loser selection.
   - `overridden_dependency` (`info`) + pre-cap `override_groups` + `summary` computed before the 500-finding cap, vanilla-originated filtering (`layer == 0`), `common/inline_scripts` exclusion from object candidates, and `.zip` archive mod layer reading.
2. Run `pytest tests/test_script_impact.py -v` to confirm failure.
3. Implement `stellaris_codex/validate/script_impact.py`:
   - Reuses `_tokenize_clausewitz`, `_find_matching_rbrace` from `stellaris_codex.formats.clausewitz`, `_CLAUSEWITZ_ROOTS` from `stellaris_codex.index.cache`, and `_basename_bytes`, `read_layer_bytes`, `read_layer_lines` from `stellaris_codex.index.resolver`.
   - Caches decoded file text per `(layer_index, relpath)` in-memory during a single scan.
   - Implements BFS reachability for `common/inline_scripts/`, all 4 detectors, deterministic `finding_id`, pre-cap `summary` and `override_groups`, and `500`-finding truncation.
4. Run `pytest tests/test_script_impact.py -v` and `pytest -v`.
5. Commit on `feat/phase6-script-impact` (`feat(validate): add static Script Impact breakage analyzer`).

---

### Task 2: State Caching & REST API (`api/state.py`, `api/routers/validate.py`, `tests/test_api.py`)
**Files:**
- Modify: `stellaris_codex/api/state.py`
- Modify: `stellaris_codex/api/routers/validate.py`
- Modify: `tests/test_api.py`

**Steps:**
1. Update `tests/test_api.py`:
   - Update `test_api_route_table_order_and_operation_ids` to expect `48` `/api/*` routes and `48` unique OpenAPI `operationId`s (adding `("GET", "/api/validate/script-impact")` and `("POST", "/api/validate/script-impact/scan")`).
   - Add `test_validate_script_impact_scan_cache_and_invalidation` covering uncached `GET`, `POST /scan`, cached `GET`, and epoch invalidation on playset change.
2. Run `pytest tests/test_api.py -v` to confirm failure.
3. Implement in `stellaris_codex/api/state.py`:
   - Add `self.script_impact_report: ScriptImpactReport | None = None`, `self._script_impact_epoch: int = 0`, and `invalidate_script_impact()` called inside `resolve_active()`.
4. Implement in `stellaris_codex/api/routers/validate.py`:
   - `GET /api/validate/script-impact` returning cached report or un-scanned empty payload.
   - `POST /api/validate/script-impact/scan` snapshotting `world_index`, `playset_slug`, and `_script_impact_epoch` under `state._lock`, running `analyze_script_impact(...)` outside `state._lock`, caching if epoch still matches, and returning `asdict(report)`.
5. Run `pytest tests/test_api.py -v` and `pytest -v`.
6. Commit (`feat(api): add /api/validate/script-impact endpoints and epoch cache`).

---

### Task 3: Frontend `ScriptImpactPanel` & `ValidateView` Integration (`web/`)
**Files:**
- Modify: `web/src/api/types.ts`
- Modify: `web/src/api/client.ts`
- Create: `web/src/components/ScriptImpactPanel.tsx`
- Modify: `web/src/views/ValidateView.tsx`
- Rebuild: `stellaris_codex/static/`

**Steps:**
1. Add `ScriptCallSiteDto`, `ScriptImpactFindingDto`, `OverrideImpactGroupDto`, and `ScriptImpactReportDto` to `web/src/api/types.ts`, and `fetchScriptImpact()` / `scanScriptImpact()` to `web/src/api/client.ts`.
2. Create `web/src/components/ScriptImpactPanel.tsx`:
   - Summary KPI cards (`Missing Refs`, `Broken Self-Refs`, `Dropped Flags/Vars`, `Overridden Deps`), **Scan Script Impact** button, auto-fetch cached report on mount.
   - Severity, affected mod, winning mod, and search filters.
   - Collapsible **Override Impact Summary** (`override_groups`) showing grouped `affected_mod -> winning_mod` overrides separately from errors/warnings.
   - Expandable call-site rows (`relpath:line` + snippet), **Inspect Mod** (`onInspectMod`), and **View Conflicts** (`onJumpToConflicts(affected_registry_id)`).
3. Wire `"script-impact"` (`Script Impact`) as the 4th sub-tab inside `web/src/views/ValidateView.tsx`.
4. Run `cd web && npx tsc --noEmit && npm run build` (and remove `web/tsconfig.tsbuildinfo` if created).
5. Commit (`feat(web): add ScriptImpactPanel and Validate Script Impact sub-tab`).

---

### Task 4: Vitest Smoke Tests, README & Final Verification
**Files:**
- Modify: `web/src/__tests__/Views.test.tsx`
- Modify: `README.md`

**Steps:**
1. Add smoke tests in `web/src/__tests__/Views.test.tsx` for `ScriptImpactPanel` (un-scanned prompt + Scan trigger, grouped `override_groups`, severity filtering, expandable `relpath:line` call sites, and `onJumpToConflicts` / `onInspectMod` callbacks).
2. Document **Script Impact** under the Validate section in `README.md`.
3. Run full verification:
   - `cd web && npm test && npx tsc --noEmit && npm run build`
   - `pytest -v`
   - `python run.py --check --data-root "E:\Projects\Stellaris Codex"`
   - Check `git status --short` is clean.
4. Commit (`test(web): add ScriptImpactPanel Vitest smoke tests and update README`).
