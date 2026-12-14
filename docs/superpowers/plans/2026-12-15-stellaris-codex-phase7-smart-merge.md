# Phase 7 Implementation Plan: Field-Level 3-Way Smart Merge

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Work inside a dedicated worktree `.worktrees/phase7-smart-merge` on branch `feat/phase7-smart-merge`.

**Goal:** Implement backend 3-way/2-way Clausewitz depth-1 field merging (`stellaris_codex/patch/smart_merge.py`), expose `GET /api/conflicts/{conflict_id}/merge-preview` and dual-mod `extra_source_layers` `@var` preservation, and upgrade `ManualMergeModal.tsx` with a **Smart Field Merge** tab + **Raw Clausewitz Editor** fallback.

**Spec:** [2026-12-15-stellaris-codex-phase7-smart-merge-design.md](../specs/2026-12-15-stellaris-codex-phase7-smart-merge-design.md)

---

### Task 1: Tokenizer Offsets & Core Smart Merger (`formats/clausewitz.py`, `patch/smart_merge.py`, `tests/test_smart_merge.py`)
**Files:**
- Modify: `stellaris_codex/formats/clausewitz.py` (add `start: int = 0, end: int = 0` character offsets to `_Token`)
- Create: `stellaris_codex/patch/smart_merge.py`
- Create: `tests/test_smart_merge.py`

**Steps:**
1. Write failing unit tests in `tests/test_smart_merge.py` covering:
   - 3-way auto-merge (`auto_left`, `auto_right`, `agreed`, `removed_left` defaulting to `"right"`, `removed_right` defaulting to `"omit"`, `conflict` with `both_warning` on modify-vs-modify block).
   - `auto_both` union rule for repeatable keys where both sides only added new occurrences while keeping all Base occurrences intact (with Base -> Right additions -> Left non-duplicate additions ordering).
   - Shared header/footer lines (`ship_section_template = { prerequisites = { ... } }` and `}next = {`) sliced cleanly via `_Token.start`/`_Token.end`.
   - Comment/whitespace-only differences treated as `agreed`.
   - `required = True` on `id` in `events*` objects.
   - `assemble_merged_block(...)` deterministic ordering and re-parse invariant (`extract_clausewitz_objects` returns 1 object with the same `object_id`).
   - `supported=False` for `MERGE`/`DUPL`/`REPLACE_PATH`, `common/defines`, `common/scripted_variables`, `localisation/*`, Tier-1 `file`, and unbalanced braces.
2. Run `pytest tests/test_smart_merge.py -v` to confirm failure.
3. Add `start: int = 0, end: int = 0` character offsets to `_Token` in `stellaris_codex/formats/clausewitz.py` (without changing `_hash_tokens` or `CACHE_VERSION`).
4. Implement `stellaris_codex/patch/smart_merge.py` (`MergeField`, `MergePreview`, `build_merge_preview`, `assemble_merged_block`, `detect_var_collisions`).
5. Run `pytest tests/test_smart_merge.py -v` and `pytest -v`.
6. Commit (`feat(patch): add 3-way Clausewitz field-level smart merger`).

---

### Task 2: REST API & Dual-Mod `@var` Preservation (`api/schemas.py`, `api/routers/conflicts.py`, `api/routers/patches.py`, `tests/test_api.py`)
**Files:**
- Modify: `stellaris_codex/api/schemas.py`
- Modify: `stellaris_codex/api/routers/conflicts.py`
- Modify: `stellaris_codex/api/routers/patches.py`
- Modify: `tests/test_api.py`

**Steps:**
1. Update `tests/test_api.py`:
   - Update `test_api_route_table_order_and_operation_ids` to `49` `/api/*` routes and `49` unique OpenAPI `operationId`s (adding `("GET", "/api/conflicts/{conflict_id}/merge-preview")`).
   - Add `test_conflict_merge_preview_and_dual_layer_var_resolution` covering 3-way preview (with Vanilla base), 2-way preview, `common/defines` / `MERGE` `supported=False` fallback, `@var` collision warning, invalid layer `400`, and `POST /api/patches/{slug}/resolve-conflict` with `extra_source_layers` preserving `@vars` from both mods.
2. Run `pytest tests/test_api.py -v` to confirm failure.
3. Implement in `stellaris_codex/api/schemas.py`:
   - `MergeFieldDto`, `MergePreviewResponse`, and `extra_source_layers: list[int] = Field(default_factory=list)` on `ResolveConflictRequest`.
4. Implement `GET /api/conflicts/{conflict_id}/merge-preview` in `stellaris_codex/api/routers/conflicts.py` and extend `resolve_conflict` in `stellaris_codex/api/routers/patches.py` to merge `@var`s from `extra_source_layers` + `source_layer`.
5. Run `pytest tests/test_api.py -v` and `pytest -v`.
6. Commit (`feat(api): add /api/conflicts/{id}/merge-preview and extra_source_layers @var merging`).

---

### Task 3: Tabbed `ManualMergeModal.tsx` & Static Rebuild (`web/src/`)
**Files:**
- Modify: `web/src/api/types.ts`
- Modify: `web/src/api/client.ts`
- Modify: `web/src/components/ManualMergeModal.tsx`
- Rebuild: `stellaris_codex/static/`

**Steps:**
1. Add `MergeFieldStatus`, `MergeChoice`, `MergeFieldDto`, `MergePreviewResponse`, `extra_source_layers?: number[]` on `ResolveConflictRequest`, and `api.getConflictMergePreview(conflictId, leftLayer, rightLayer)` to `web/src/api/{types,client}.ts`.
2. Upgrade `web/src/components/ManualMergeModal.tsx`:
   - Fetches `api.getConflictMergePreview(...)` when opened; defaults to **Smart Field Merge** when `supported === true` and **Raw Clausewitz Editor** when `supported === false` (displaying `reason`).
   - Summary strip (`3-Way (Base: Vanilla)` / `2-Way`, Conflicts / Auto-Merged / Agreed counts, 3+ mod notice, `var_warnings` alert).
   - Filter pills (`Conflicts`, `Changed`, `All`) + bulk actions (`Auto-Merge Defaults`, `Pick All Left`, `Pick All Right`).
   - Per-field cards with status badge, `Left`/`Right`/`Both` (with `both_warning` badge if present)/`Base`/`Omit` (disabled when `required`) buttons, and snippet previews.
   - Live Clausewitz assembly, seamless switching to/from Raw tab, and saving with `extra_source_layers` when Smart Merge is active.
3. Run `cd web && npx tsc --noEmit && npm run build && npm test` (removing `web/tsconfig.tsbuildinfo` if created).
4. Commit (`feat(web): add 3-way Smart Field Merge UI to ManualMergeModal`).

---

### Task 4: Vitest Smoke Tests, README & Final Verification
**Files:**
- Modify: `web/src/__tests__/Views.test.tsx`
- Modify: `README.md`

**Steps:**
1. Add smoke tests in `web/src/__tests__/Views.test.tsx` covering `ManualMergeModal`:
   - 3-way Smart Field Merge rendering (`auto_both`, `required` Omit disabled, switching a field choice, switching to Raw tab, saving with `extra_source_layers`).
   - `supported=false` falling back cleanly to Raw Clausewitz Editor.
2. Document **Field-Level 3-Way Smart Merge** under Patch Builder in `README.md` (and `smart_merge.py` in the Architecture tree).
3. Run full verification:
   - `cd web && npm test && npx tsc --noEmit && npm run build`
   - `pytest -v`
   - `python run.py --check --data-root "E:\Projects\Stellaris Codex"`
   - Check `git status --short` is clean.
4. Commit (`test(web): add ManualMergeModal smart merge smoke tests and update README`).
