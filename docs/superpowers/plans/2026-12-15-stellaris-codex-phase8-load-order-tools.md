# Phase 8 Implementation Plan: Load-Order Safety & Productivity

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Work inside a dedicated worktree `.worktrees/phase8-load-order-tools` on branch `feat/phase8-load-order-tools`.

**Goal:** Add lightweight JSON playset snapshots with Undo/Restore, Playset/Snapshot comparison (`playsets/diff.py`), and a fixpoint minimal-movement Dependency Auto-Fixer (`playsets/sorter.py`) with What-If preview, exposed via REST API and focused Load Order modals.

**Spec:** [2026-12-15-stellaris-codex-phase8-load-order-tools-design.md](../specs/2026-12-15-stellaris-codex-phase8-load-order-tools-design.md)

---

### Task 1: Snapshots, Diff & Fixpoint Dependency Sorter (`playsets/{store,diff,sorter}.py` + `tests/test_playset_tools.py`)
**Files:**
- Modify: `stellaris_codex/playsets/store.py`
- Create: `stellaris_codex/playsets/diff.py`
- Create: `stellaris_codex/playsets/sorter.py`
- Create: `tests/test_playset_tools.py`

**Steps:**
1. Write failing unit tests in `tests/test_playset_tools.py` covering:
   - `PlaysetStore` snapshots: `create_auto_snapshot=True` default, no-op deduplication, 10-second `"auto_edit"` coalescing, ring-buffer max 25 pruning oldest non-manual before manual, `restore_snapshot` restoring both `name` and `items` while saving `"pre_restore"`, `validate_snapshot_id` traversal rejection, and `delete_playset` cleaning `.snapshots/<slug>/`.
   - `diff_playsets`: `added`, `removed`, `toggled`, `moved` (1-based positions & delta), and `unchanged_count`.
   - `plan_dependency_fix`:
     - Exact `baseline.py` late rule (`min(match_indices) > dependent_index`),
     - 1 base mod below 5 patches (`strategy="minimal"` chooses `move_requirements_up` in 1 move; `remaining_late_count == 0`),
     - Multi-pass fixpoint convergence for `move_dependents_down` where moving a dependent makes a 3rd mod late,
     - Separator/disabled preservation and deployed `codex_patch_*` staying last,
     - Cycle detection (`cycles` non-empty, no infinite loop),
     - `match_kind` propagation (`exact`, `normalized`, `jaccard`),
     - `build_whatif_reorders` producing exact target enabled order when applied sequentially.
2. Run `pytest tests/test_playset_tools.py -v` to confirm failure.
3. Implement:
   - `stellaris_codex/playsets/store.py`: `PlaysetSnapshot`, `validate_snapshot_id`, `MAX_SNAPSHOTS_PER_PLAYSET = 25`, `save_playset(..., create_auto_snapshot: bool = True)`, `list_snapshots`, `get_snapshot`, `create_snapshot`, `restore_snapshot`, and `.snapshots/<slug>` cleanup in `delete_playset`.
   - `stellaris_codex/playsets/diff.py`: `diff_playsets(...)`.
   - `stellaris_codex/playsets/sorter.py`: `DependencyMove`, `DependencyFixPlan`, `plan_dependency_fix(...)`, `build_whatif_reorders(...)`.
4. Run `pytest tests/test_playset_tools.py -v` and `pytest -v`.
5. Commit (`feat(playsets): add snapshots, diff_playsets, and fixpoint dependency sorter`).

---

### Task 2: REST API Endpoints (`api/schemas.py`, `api/deps.py`, `api/routers/playsets.py`, `tests/test_api.py`)
**Files:**
- Modify: `stellaris_codex/api/schemas.py`
- Modify: `stellaris_codex/api/deps.py` (add `_validate_snapshot_id_or_400`)
- Modify: `stellaris_codex/api/routers/playsets.py`
- Modify: `tests/test_api.py`

**Steps:**
1. Update `tests/test_api.py`:
   - Update `test_api_route_table_order_and_operation_ids` to expect `55` `/api/*` routes and `55` unique OpenAPI `operationId`s (asserting `GET /api/playsets/compare` precedes `GET /api/playsets/{slug}`).
   - Add `test_playset_snapshots_compare_and_fix_dependencies` covering `GET /api/playsets/compare` (including snapshot IDs & traversal 400), `/snapshots` GET/POST/restore, and `/fix-dependencies/preview` (with What-If `whatif_summary`) + `/fix-dependencies/apply` (saving `pre_fix_deps` snapshot and clearing late dependencies).
2. Run `pytest tests/test_api.py -v` to confirm failure.
3. Implement `CreateSnapshotRequest` and `FixDependenciesRequest` in `api/schemas.py`, `_validate_snapshot_id_or_400` in `api/deps.py`, and the 6 routes in `api/routers/playsets.py` (making sure `apply_playset` / `restore_snapshot` / `fix-dependencies/apply` work cleanly with `create_auto_snapshot` and `resolve_active()`).
4. Run `pytest tests/test_api.py -v` and `pytest -v`.
5. Commit (`feat(api): add playset snapshots, compare, and fix-dependencies endpoints`).

---

### Task 3: Frontend Modals, `LoadOrderView` Toolbar & Static Rebuild (`web/src/`)
**Files:**
- Modify: `web/src/api/types.ts`
- Modify: `web/src/api/client.ts`
- Create: `web/src/components/PlaysetHistoryModal.tsx`
- Create: `web/src/components/PlaysetCompareModal.tsx`
- Create: `web/src/components/FixDependenciesModal.tsx`
- Modify: `web/src/views/LoadOrderView.tsx`
- Modify: `web/src/App.tsx` (pass `playsets`, `onRefreshAll` / `onPlaysetChanged` if not already passed to `LoadOrderView`)
- Rebuild: `stellaris_codex/static/`

**Steps:**
1. Add Snapshot, Diff, and DependencyFix DTOs and client methods (`listPlaysetSnapshots`, `createPlaysetSnapshot`, `restorePlaysetSnapshot`, `comparePlaysets`, `previewFixDependencies`, `applyFixDependencies`) to `web/src/api/{types,client}.ts`.
2. Create `PlaysetHistoryModal.tsx`, `PlaysetCompareModal.tsx`, and `FixDependenciesModal.tsx` matching the dark-slate UI theme.
3. Add **Undo / Toggle Last**, **History**, **Compare**, and **Fix Late Deps** buttons to `web/src/views/LoadOrderView.tsx` and wire the 3 modals.
4. Run `cd web && npx tsc --noEmit && npm run build && npm test` (removing `web/tsconfig.tsbuildinfo` if created).
5. Commit (`feat(web): add PlaysetHistory, Compare, and FixDependencies modals`).

---

### Task 4: Vitest Smoke Tests, README & Final Verification
**Files:**
- Modify: `web/src/__tests__/Views.test.tsx`
- Modify: `README.md`

**Steps:**
1. Add smoke tests in `web/src/__tests__/Views.test.tsx` covering `PlaysetHistoryModal`, `PlaysetCompareModal`, and `FixDependenciesModal`.
2. Document **Playset Snapshots, Undo & Compare** and **One-Click Dependency Auto-Fixer** in `README.md` (and `diff.py` / `sorter.py` in Architecture tree, zero personal paths).
3. Run full verification:
   - `cd web && npm test && npx tsc --noEmit && npm run build`
   - `pytest -v`
   - `python run.py --check --data-root "E:\Projects\Stellaris Codex"`
   - Check `git status --short` is clean.
4. Commit (`test(web): add Phase 8 modal smoke tests and update README`).
