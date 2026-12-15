# Sub-project 8: Load-Order Safety & Productivity — Design Specification

**Date:** 2026-12-15
**Status:** Draft (awaiting user approval)
**Parent Project:** Stellaris Codex (`E:\Projects\Stellaris Codex`)
**Roadmap Context:** Phase 8 of the Phases 5–8 roadmap

---

## Goal

Give playset authors a fast safety net and dependency automation without requiring Git in `playsets/` (**Approach A: Lightweight JSON snapshot ring-buffer + minimal-movement dependency fixer**):

1. **Playset Snapshots, 1-Click Undo & Compare Playsets:** Automatic pre-edit snapshots (up to 25 per playset), manual named snapshots, reversible 1-click Undo / Restore, and side-by-side comparison of any two playsets or snapshots.
2. **One-Click "Fix Late Dependencies" (with What-If Preview):** Minimal-movement topological reordering using the exact same `match_dependency_name` matcher as Baseline Validation, previewed with What-If conflict deltas before applying.

---

## 1. Playset Snapshots & Diff

### 1.1 JSON Snapshot Ring-Buffer (`stellaris_codex/playsets/store.py`)
Snapshots live under `playsets/.snapshots/<slug>/<snapshot_id>.json` (keeping `playsets/*.json` listing unaffected).
- **Security:** Validate `<snapshot_id>` against `^[a-z0-9][a-z0-9_-]*\Z` (`_SNAPSHOT_ID_RE`) in addition to `validate_slug(slug)`.
- **Snapshot Record (`PlaysetSnapshot`):** `snapshot_id`, `slug`, `created_at` (ISO UTC), `reason` (`"auto_edit"`, `"manual"`, `"pre_restore"`, `"pre_fix_deps"`), `label`, `mod_count`, `enabled_count`, and full `items` list.
- **Automatic Pre-Edit Snapshot (`save_playset`):**
  - Before overwriting an existing `playsets/<slug>.json`, compare `items` + `name` against the existing file on disk. Only write a snapshot when content actually changed (no duplicate no-op snapshots), unless suppressed by `create_auto_snapshot: bool = False`.
  - **Ring-buffer pruning (`MAX_SNAPSHOTS_PER_PLAYSET = 25`):** When count exceeds 25, prune the oldest non-`"manual"` snapshots first, and only prune oldest `"manual"` snapshots if manual count itself exceeds 25.
- **Reversible Restore (`restore_snapshot`):**
  - Snapshots the current playset with `reason="pre_restore"` before writing the restored `items` (so clicking **Undo** twice toggles back cleanly).
- **Cleanup (`delete_playset`):** Removes `playsets/.snapshots/<slug>/` cleanly if present.

### 1.2 Playset & Snapshot Diff (`stellaris_codex/playsets/diff.py`)
`diff_playsets(left, right, descriptors=None, left_label=..., right_label=...)` compares `type == "mod"` items by `registry_id` (assigning 1-based positions among `type == "mod"` items):
- `added`: mods present in `right` and absent in `left` (`right_pos`, `enabled`, `mod_name`).
- `removed`: mods present in `left` and absent in `right` (`left_pos`, `enabled`, `mod_name`).
- `toggled`: mods present in both whose `enabled` state changed (`left_enabled`, `right_enabled`, `left_pos`, `right_pos`).
- `moved`: mods present in both whose 1-based position changed (`left_pos`, `right_pos`, `delta = right_pos - left_pos`).
- `unchanged_count` + `summary` counts.

---

## 2. Minimal-Movement Dependency Fixer (`stellaris_codex/playsets/sorter.py`)

Reuses `match_dependency_name` from `stellaris_codex/validate/rules.py` so `audit_baseline` and `plan_dependency_fix` agree 100%.

### Algorithm (`plan_dependency_fix(playset, descriptors)`)
1. Inspect **enabled** mod items (`item.type == "mod" and item.enabled`) in their current order. Build enabled-mod name lookup for `match_dependency_name(dep_name, enabled_names)`.
2. Construct directed edges `(required_mod -> dependent_mod)` for each resolved dependency (`required_mod != dependent_mod`).
3. Detect dependency cycles using DFS / Kahn's algorithm. Any strongly coupled/cyclic edges are recorded in `cycles: list[list[str]]` and skipped during movement so the fixer never loops.
4. **Minimal-movement pass:** Iterate in topological/position order over late dependents (mods currently positioned **earlier / smaller index** than one or more of their resolved dependencies):
   - Move only the out-of-order dependent item cleanly to immediately **after** its latest required dependency (`target_item_index = max_dep_item_index + 1`, preserving separators, disabled mods, and all other mods' relative positions).
5. Return `DependencyFixPlan`:
   - `moves`: list of `DependencyMove(registry_id, mod_name, from_pos, to_pos, after_registry_id, after_mod_name, dependencies)`
   - `cycles`: list of cycle paths
   - `reordered_items`: full `list[PlaysetItem]` ready to save
   - `remaining_late_count`: count of remaining late dependencies (0 when acyclic).

---

## 3. REST API (`api/schemas.py`, `api/routers/playsets.py`)

Register `GET /api/playsets/compare` **before** `GET /api/playsets/{slug}`!

1. **`GET /api/playsets/compare`**:
   - Query params: `left: str`, `right: str`, `left_snapshot: str | None = None`, `right_snapshot: str | None = None`.
   - Loads each side from `store.get_snapshot(...)` (if snapshot ID given) or `store.get_playset(...)` and returns `diff_playsets(...)`.
2. **`GET /api/playsets/{slug}/snapshots`**: returns `{"slug": slug, "snapshots": [...]}` (newest first).
3. **`POST /api/playsets/{slug}/snapshots`**: body `CreateSnapshotRequest(label: str = "")` → saves `"manual"` snapshot.
4. **`POST /api/playsets/{slug}/snapshots/{snapshot_id}/restore`**: restores snapshot (saving `"pre_restore"` snapshot first), calls `state.resolve_active()` if `slug == state.active_slug`, returns `{"restored_snapshot_id": ..., "playset": ...}`.
5. **`POST /api/playsets/{slug}/fix-dependencies/preview`**: computes `DependencyFixPlan`; if `slug == state.active_slug` and `plan.moves` is non-empty, computes `WhatIfReorder` moves and runs `simulate_whatif(...)` (read-only) to attach `whatif_summary` (`new_conflicts_count`, `resolved_conflicts_count`, `winner_changed_count`).
6. **`POST /api/playsets/{slug}/fix-dependencies/apply`**: computes `DependencyFixPlan`; if `plan.moves` is empty, returns unchanged; otherwise saves `"pre_fix_deps"` snapshot, updates `ps.items = plan.reordered_items` (suppressing duplicate `"auto_edit"` snapshot), saves playset, and calls `state.resolve_active()` if active.

Update `test_api_route_table_order_and_operation_ids` in `tests/test_api.py` (`49 -> 55` `/api/*` routes, `55` unique OpenAPI `operationId`s, asserting `/api/playsets/compare` precedes `/api/playsets/{slug}`).

---

## 4. Web UI (`web/src/components/` & `LoadOrderView.tsx`)

Keep `LoadOrderView.tsx` clean by extracting three focused modals:
1. **`PlaysetHistoryModal.tsx`**: lists snapshots (`reason` badge, timestamp, label, `enabled/mod` counts), supports creating a named snapshot (`"Before testing ACOT"`), 1-click **Restore**, and **Compare vs Current**.
2. **`PlaysetCompareModal.tsx`**: choose Left vs. Right playset (or snapshot), view summary counts and filtered tabs (`Added`, `Removed`, `Toggled`, `Moved`) with `#from → #to` position deltas.
3. **`FixDependenciesModal.tsx`**: shows proposed minimal-movement moves (`Mod X: #12 → #45 (after Dep Y)`), any detected cycles, optional What-If conflict delta preview (`Resolved`, `New Conflicts`, `Winner Changed`), and **Apply Fix** button.
4. **`LoadOrderView.tsx` toolbar**: adds compact **Undo** (1-click restore of latest snapshot), **History**, **Compare**, and **Fix Late Deps** buttons.

---

## 5. Verification Criteria

- `tests/test_playset_tools.py`: snapshot ring-buffer pruning (preserving manual snapshots over auto), no-op suppression, reversible `pre_restore`, `delete_playset` cleanup, `diff_playsets`, and `plan_dependency_fix` (minimal movement, separator/disabled preservation, cycle detection, `remaining_late_count == 0`).
- `tests/test_api.py`: compare, snapshot list/create/restore, fix-dependencies preview (including What-If summary) & apply (with `pre_fix_deps` snapshot), and `55`-route / `55`-`operationId` inventory.
- `web/src/__tests__/Views.test.tsx`: Vitest smoke tests for `PlaysetHistoryModal`, `PlaysetCompareModal`, and `FixDependenciesModal`.
- Full verification: `pytest -v`, `cd web && npm test && npx tsc --noEmit && npm run build`, and `python run.py --check`.
