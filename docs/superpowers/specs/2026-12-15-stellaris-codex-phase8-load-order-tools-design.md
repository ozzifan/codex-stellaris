# Sub-project 8: Load-Order Safety & Productivity — Design Specification

**Date:** 2026-12-15
**Status:** Finalized after external review by GLM
**Parent Project:** Stellaris Codex (`E:\Projects\Stellaris Codex`)
**Roadmap Context:** Phase 8 of the Phases 5–8 roadmap

---

## Goal

Give playset authors a fast safety net and dependency automation without requiring Git in `playsets/` (**Approach A: Lightweight JSON snapshot ring-buffer + fixpoint minimal-movement dependency fixer**):

1. **Playset Snapshots, Undo / Toggle & Compare Playsets:** Automatic pre-edit snapshots (up to 25 per playset, with 10s auto-coalescing), manual named snapshots, reversible Undo/Restore, and side-by-side comparison of any two playsets or snapshots.
2. **One-Click "Fix Late Dependencies" (with What-If Preview):** Fixpoint minimal-movement topological reordering using the exact same `match_dependency_name` matcher and late rule (`baseline.py:181`) as Baseline Validation, previewed with What-If conflict deltas before applying.

---

## 1. Playset Snapshots & Diff

### 1.1 JSON Snapshot Ring-Buffer (`stellaris_codex/playsets/store.py`)
Snapshots live under `playsets/.snapshots/<slug>/<snapshot_id>.json` (keeping `playsets/*.json` listing unaffected).
- **Security:** Validate `<snapshot_id>` against `^[a-z0-9][a-z0-9_-]*\Z` (`_SNAPSHOT_ID_RE`, via `validate_snapshot_id`) in addition to `validate_slug(slug)`. Route handlers validate `left`, `right`, `left_snapshot`, and `right_snapshot` explicitly before calling the store.
- **Snapshot Record (`PlaysetSnapshot`):** `snapshot_id`, `slug`, `name`, `created_at` (ISO UTC), `reason` (`"auto_edit"`, `"manual"`, `"pre_restore"`, `"pre_fix_deps"`), `label`, `mod_count`, `enabled_count`, and full `items` list.
- **Automatic Pre-Edit Snapshot (`save_playset(..., create_auto_snapshot: bool = True)`):**
  - Enabled by default (`create_auto_snapshot: bool = True`) for all normal edits, imports, deploys, and undeploys; suppressed (`False`) only by `restore_snapshot` and `fix-dependencies/apply` (which write `"pre_restore"` / `"pre_fix_deps"` snapshots explicitly).
  - Before overwriting an existing `playsets/<slug>.json`, compare `items` + `name` against the existing file on disk. Only write a snapshot when content actually changed (no no-op snapshots).
  - **Auto-edit coalescing:** If the most recent snapshot is `"auto_edit"` and was created within `10` seconds of the new edit, overwrite that latest `"auto_edit"` snapshot in place rather than pushing out older meaningful states during rapid micro-edits.
  - **Ring-buffer pruning (`MAX_SNAPSHOTS_PER_PLAYSET = 25`):** Prune the oldest non-`"manual"` snapshots first, and only prune oldest `"manual"` snapshots if manual count itself exceeds 25.
- **Reversible Restore (`restore_snapshot`):**
  - Snapshots the current playset (`name` + `items`) with `reason="pre_restore"` before restoring both `name` and `items` from the target snapshot (so clicking **Undo / Toggle Last** toggles cleanly between the two states; History modal lets you jump to any older snapshot).
- **Cleanup (`delete_playset`):** Removes `playsets/.snapshots/<slug>/` cleanly if present.

### 1.2 Playset & Snapshot Diff (`stellaris_codex/playsets/diff.py`)
`diff_playsets(left, right, descriptors=None, left_label=..., right_label=...)` compares `type == "mod"` items by `registry_id` (1-based mod positions matching `LoadOrderView`):
- `added`: mods in `right` absent in `left` (`right_pos`, `enabled`, `mod_name`).
- `removed`: mods in `left` absent in `right` (`left_pos`, `enabled`, `mod_name`).
- `toggled`: mods in both whose `enabled` state changed (`left_enabled`, `right_enabled`, `left_pos`, `right_pos`).
- `moved`: mods in both whose 1-based mod position changed (`left_pos`, `right_pos`, `delta = right_pos - left_pos`).
- `unchanged_count` + `summary` counts.

---

## 2. Fixpoint Minimal-Movement Dependency Fixer (`stellaris_codex/playsets/sorter.py`)

Reuses `match_dependency_name` from `stellaris_codex/validate/rules.py` and matches `baseline.py:181`'s exact late rule: a resolved dependency is late if and only if **every** active matching mod has a larger layer index than the dependent (`min(match_indices) > dependent_index`).

### Algorithm (`plan_dependency_fix(playset, descriptors, strategy="minimal")`)
1. Collect **enabled** mod items (`item.type == "mod" and item.enabled`) and resolve dependencies via `match_dependency_name(dep_name, enabled_names)`.
2. Detect dependency cycles cleanly via DFS / Kahn's algorithm; record cycle paths in `cycles: list[list[str]]` and exclude cyclic edges from movement so the solver never loops.
3. **Fixpoint iteration (up to `len(enabled) + 1` passes until convergence):**
   - `strategy="move_dependents_down"`: Each pass moves late dependents immediately **after** their latest required dependency (`max(min_match_item_indices) + 1`) and re-evaluates until `remaining_late_count == 0` (on acyclic graphs). Preserves separators, disabled mods, and deployed `codex_patch_*` mods at the bottom.
   - `strategy="move_requirements_up"`: Each pass moves required base mods immediately **before** their earliest dependent (`min(dependent_item_indices)`) and re-evaluates until convergence. (For example, 1 base mod sitting below 5 compatibility patches moves in **1 move** instead of moving 5+ patches down.)
   - `strategy="minimal"` (default): Evaluates both fixpoint strategies and chooses whichever produces fewer `moves` (ties prefer `move_requirements_up` when strictly fewer or equal moves, deterministic).
4. Record `DependencyMove` entries using **1-based mod positions** (`from_pos`, `to_pos`, matching `LoadOrderView` numbering), `anchor_registry_id`, `anchor_mod_name`, `direction` (`"up"` | `"down"`), `match_kind: Literal["exact", "normalized", "jaccard"]` (flagging fuzzy matches), and `dependencies`.
5. **What-If Reorder Conversion (`build_whatif_reorders`):** Convert `baseline_enabled_order` → `plan_enabled_order` into sequential 0-based `WhatIfReorder(registry_id, target_index)` moves by simulating each move on the working list so sequential indices match `whatif.py:113-118` (`report.simulated_enabled_order == plan_enabled_order`).

---

## 3. REST API (`api/schemas.py`, `api/routers/playsets.py`)

Register `GET /api/playsets/compare` **before** `GET /api/playsets/{slug}`! Validate all slugs and snapshot IDs (`_validate_slug_or_400`, `_validate_snapshot_id_or_400`).

1. **`GET /api/playsets/compare`**:
   - Query params: `left: str`, `right: str`, `left_snapshot: str | None = None`, `right_snapshot: str | None = None`.
   - Loads each side from `store.get_snapshot(...)` (if snapshot ID given) or `store.get_playset(...)` and returns `diff_playsets(...)`.
2. **`GET /api/playsets/{slug}/snapshots`**: returns `{"slug": slug, "snapshots": [...]}` (newest first).
3. **`POST /api/playsets/{slug}/snapshots`**: body `CreateSnapshotRequest(label: str = "")` → saves `"manual"` snapshot.
4. **`POST /api/playsets/{slug}/snapshots/{snapshot_id}/restore`**: restores snapshot (`name` + `items`, saving `"pre_restore"` snapshot first), calls `state.resolve_active()` if `slug == state.active_slug`, returns `{"restored_snapshot_id": ..., "playset": ...}`.
5. **`POST /api/playsets/{slug}/fix-dependencies/preview`**: accepts `FixDependenciesRequest(strategy="minimal")`, computes `DependencyFixPlan`; if `slug == state.active_slug` and `plan.moves` is non-empty, runs `simulate_whatif(...)` with `build_whatif_reorders(...)` to attach `whatif_summary` (`new_conflicts_count`, `resolved_conflicts_count`, `winner_changed_count`).
6. **`POST /api/playsets/{slug}/fix-dependencies/apply`**: accepts `FixDependenciesRequest(strategy="minimal")`, computes `DependencyFixPlan`; if `plan.moves` is empty, returns unchanged; otherwise saves `"pre_fix_deps"` snapshot, updates `ps.items = plan.reordered_items`, calls `save_playset(ps, create_auto_snapshot=False)`, and calls `state.resolve_active()` if active.

Update `test_api_route_table_order_and_operation_ids` in `tests/test_api.py` (`49 -> 55` `/api/*` routes, `55` unique OpenAPI `operationId`s, asserting `/api/playsets/compare` precedes `/api/playsets/{slug}`).

---

## 4. Web UI (`web/src/components/` & `LoadOrderView.tsx`)

Keep `LoadOrderView.tsx` clean by extracting three focused modals:
1. **`PlaysetHistoryModal.tsx`**: lists snapshots (`reason` badge, timestamp, label, `enabled/mod` counts), supports creating a named snapshot (`"Before testing ACOT"`), 1-click **Restore**, and **Compare vs Current**.
2. **`PlaysetCompareModal.tsx`**: choose Left vs. Right playset (or snapshot), view summary counts and filtered tabs (`Added`, `Removed`, `Toggled`, `Moved`) with `#from → #to` 1-based position deltas.
3. **`FixDependenciesModal.tsx`**: strategy selector (`Minimal (Auto)`, `Move Requirements Up`, `Move Dependents Down`), proposed moves (`Mod X: #111 → #9 (before/after Dep Y)` with fuzzy `jaccard`/`normalized` badges), cycle warnings, What-If conflict delta preview (`Resolved`, `New Conflicts`, `Winner Changed`), and **Apply Fix** button.
4. **`LoadOrderView.tsx` toolbar**: adds compact **Undo / Toggle Last**, **History**, **Compare**, and **Fix Late Deps** buttons.

---

## 5. Verification Criteria

- `tests/test_playset_tools.py`: snapshot ring-buffer pruning (preserving manual over auto), 10s auto-coalescing, no-op suppression, reversible `pre_restore` (restoring both `name` and `items`), `delete_playset` cleanup, `diff_playsets`, and `plan_dependency_fix` (1 base mod below 5 patches = 1 move, multi-pass fixpoint reaching `remaining_late_count == 0`, cycle detection, deployed patch staying last, `match_kind`, and `build_whatif_reorders` equivalence).
- `tests/test_api.py`: compare (including traversal rejection), snapshot list/create/restore, fix-dependencies preview (including What-If `simulated_enabled_order == plan_enabled_order`) & apply (with `pre_fix_deps` snapshot), and `55`-route + `55`-`operationId` inventory.
- `web/src/__tests__/Views.test.tsx`: Vitest smoke tests for `PlaysetHistoryModal`, `PlaysetCompareModal`, and `FixDependenciesModal`.
- Full verification: `pytest -v`, `cd web && npm test && npx tsc --noEmit && npm run build`, and `python run.py --check`.
