# Phase 2: Snapshot Reason, Sorter, What-If, Deploy & Baseline Audit Integration

**Goal:** Wire the Phase 1 pure helpers (`enforce_links`, `calculate_link_enforcement`, `build_link_reachability`) into the core backend modules—`store.py`, `sorter.py`, `whatif.py`, `baseline.py`, `deploy.py`, and `cli.py`—while keeping all new parameters optional (`default=None`) so downstream library callers remain backward-compatible.

**Base Commit:** `6246616` (`feat: add ModRecordStore, cross-process locking, and pure link enforcement`)

---

## Files to Modify

1. **`stellaris_codex/playsets/store.py`**
   - Add `"pre_enforce_links"` to `SnapshotReason = Literal["auto_edit", "manual", "pre_restore", "pre_fix_deps", "pre_reorder_conflict", "pre_enforce_links"]`.
   - Do not alter `restore_snapshot` behavior (restores return the exact stored order).

2. **`stellaris_codex/playsets/sorter.py`**
   - Extend `plan_dependency_fix(playset, descriptors, strategy="minimal", *, acyclic_links: Mapping[str, Sequence[str]] | None = None) -> DependencyFixPlan`.
   - Also accept `acyclic_links: Mapping[str, Sequence[str]] | None = None` in `_run_strategy(...)`.
   - Scope links to enabled mods in the playset **before** reachability and enforcement:
     ```python
     enabled_set = set(enabled_order)
     scoped_links = {
         mod_id: tuple(t for t in targets if t in enabled_set)
         for mod_id, targets in (acyclic_links or {}).items()
         if mod_id in enabled_set
     }
     scoped_links = {m: ts for m, ts in scoped_links.items() if ts}
     reachable = build_link_reachability(scoped_links)
     ```
     (Filtering to `enabled_set` prevents chains through disabled/absent mods from suppressing real late dependencies, and `acyclic_links or {}` handles `None` cleanly.)
   - **Rule 1 — Links override contradicting `.mod` dependencies:**
     - For each `.mod` dependency `(dependent_id -> matched_ids)`, drop any `req_rid` where `dependent_id in reachable.get(req_rid, ())`.
     - If no `matched_ids` remain, drop the dependency entirely **before** computing `all_deps`, `_find_sccs`, `acyclic_deps`, `initial_late_count`, or `remaining_late_count`.
   - **Rule 2 — Pin only unlinked-in-playset patches:**
     - Define `_is_pinned_patch(rid) = _is_codex_patch(rid) and rid not in scoped_links` (a patch linked only to disabled/missing targets stays pinned to the bottom, matching `deploy_patch`).
     - Set `non_patch_limit = sum(1 for rid in order if not _is_pinned_patch(rid))`.
   - **Rule 3 — Enforce before and after strategy loop, and clamp `move_requirements_up`:**
     - At the start of `_run_strategy` (after pinning unlinked patches), run `enforce_links` on the current order so strategies always compare from a link-valid baseline (avoiding suboptimal `minimal` choices on un-enforced playsets). Record any initial link-enforcement moves in `meta_by_reg`.
     - In `move_requirements_up`, instead of blanket-skipping a linked requirement, **clamp** `target_idx`: if `req_rid` has enabled targets in `scoped_links`, compute `floor_idx = max(pos[t] for t in scoped_links[req_rid]) + 1`, and set `target_idx = max(target_idx, floor_idx)`. Skip only when `target_idx >= cur_idx`. (Thus `[T, D, R]` with `D` depends on `R` and `R -> T` moves `R` right below `T` to `[T, R, D]`, while `[D, R, X, T]` never pulls `R` above `T`.)
     - After the fixpoint loop, rebuild `reordered_items = _rebuild_items(original_items, order)`, then run `reordered_items, link_raw_moves = enforce_links(reordered_items, scoped_links)`.
     - Derive final `order` from enabled mods in `reordered_items`.
     - For any `(mod_id, anchor_id)` in `link_raw_moves` (both pre- and post-loop), record/update `meta_by_reg[mod_id]` with `anchor_id`, `match_kind="exact"` (preserving existing `match_kind` if already set by a `.mod` dependency), and append `f"Always load after {_mod_name(anchor_id, descriptors)}"` to `dependencies` (deduped).
     - **Then** compute `from_positions`, `to_positions`, `moves` (filtering `from_pos == to_pos`), and `remaining_late = _count_late(order, all_deps)`.
   - Keep `plan_dependency_fix` 100% pure / non-mutating.

3. **`stellaris_codex/validate/baseline.py`**
   - Add keyword-only optional parameter `acyclic_links: Mapping[str, Sequence[str]] | None = None` to `audit_baseline(...)` and `_check_dependencies(...)`.
   - Keep `_ERROR_LOG_FILE_RE` and `_is_benign_error_log_line` completely untouched (library guardrail).
   - In `_check_dependencies`, build `scoped_links` filtered to `active_layer_by_reg` keys (both source and targets) and compute `reachable = build_link_reachability(scoped_links)` when `acyclic_links` is provided.
   - Before classifying `disabled_targets` / `late_targets`, filter overridden IDs out of `matched_ids`:
     ```python
     matched_ids = [tid for tid in matched_ids if reg_id not in reachable.get(tid, ())]
     if not matched_ids:
         continue
     ```
     Then fall through to the existing `mismatch_targets` / `disabled_targets` / `late_targets` logic.

4. **`stellaris_codex/validate/whatif.py`**
   - Add `link_moves: list[dict[str, Any]] = field(default_factory=list)` to `WhatIfReport`.
   - Add keyword-only optional parameter `acyclic_links: Mapping[str, Sequence[str]] | None = None` to `simulate_whatif(...)`.
   - After applying `disable_mods`, `reorder_moves`, and `add_mods` to `sim_order`:
     - If `acyclic_links` is non-empty, build temporary enabled `PlaysetItem`s from `sim_order`, run `calculate_link_enforcement(tmp_items, acyclic_links, descriptors)`, update `sim_order` to the enforced order, and serialize `link_moves` via `asdict(m)` into `WhatIfReport.link_moves`.
   - Forward `acyclic_links=acyclic_links` to **both** `audit_baseline` calls (`base_audit` and `sim_audit`).
   - Keep `simulate_whatif` 100% pure / non-mutating.

5. **`stellaris_codex/patch/deploy.py`**
   - Add optional keyword-only parameters `acyclic_links: Mapping[str, Sequence[str]] | None = None` and `descriptors: Mapping[str, ModDescriptor] | None = None` to `deploy_patch(...)`.
   - Inside the active-playset update block (after deploying the mod files and `.mod` descriptor):
     - **If `registry_id` is NOT yet in `playset.items`:**
       - Check enabled targets from `(acyclic_links or {}).get(registry_id, ())` that appear as enabled mods in `playset.items`.
       - If any exist, insert `PlaysetItem(type="mod", registry_id=registry_id, enabled=True)` immediately after the lowest enabled target (`lowest_target_idx + 1`).
       - Otherwise append at the bottom as before.
     - **If `registry_id` IS already in `playset.items`:** set `item.enabled = True` in place.
     - Run `enforced_items, link_moves = calculate_link_enforcement(playset.items, acyclic_links, descriptors)`.
     - Assign `playset.items = enforced_items` and save via `playset_store.save_playset(playset)`.
   - Include `"link_moves": [asdict(m) for m in link_moves]` in the returned dict (empty list when no active playset or no moves).

6. **`stellaris_codex/cli.py`**
   - In `--validate`, load `acyclic_links, link_warnings = state.load_acyclic_links_safe()` (fail-open) and pass `acyclic_links=acyclic_links` to `audit_baseline(...)`. Print any `link_warnings` if present.

7. **Small cleanup carried from Phase 1 review**
   - `tests/test_mod_records.py`: remove the dead `or True` line in the server-free test; replace the self-loop zero-displacement test with `[M, T, L, Z]` and links `M -> T`, `T -> Z`, `L -> T` → `[Z, T, L, M]` (`T` at 2→2 and `L` at 3→3 are filtered, only `M` reported).
   - `stellaris_codex/playsets/mod_records.py`: optionally keep as-is unless extracting `_quarantine_under_lock` cleanly reduces duplication without changing behavior.

8. **Tests**
   - **`tests/test_playset_tools.py`**:
     - `acyclic_links=None` regression check (existing behavior unchanged).
     - Unlinked patches pin to bottom; patches linked only to disabled/missing targets stay pinned; patches linked to enabled targets stay near base mods.
     - Contradicting `.mod` dependencies dropped before counting/sorting (`initial_late_count == 0`, `remaining_late_count == 0`), including two-hop link chain and a `.mod` cycle broken by a link (`plan.cycles == []`).
     - Chain through a disabled mod does **not** suppress a real late dependency.
     - `move_requirements_up` clamps linked requirement below its lowest enabled target (`[T, D, R]` with `D` depends on `R`, `R -> T` → `[T, R, D]`), while `[D, R, X, T]` enforces before strategy selection and reaches `[X, T, R, D]`.
     - Mod moved by both strategy and enforcement keeps combined dependency reasons; zero-net-displacement link move is excluded; `minimal` tie-break counts link moves.
     - Control run without links verifies the assertions are non-vacuous.
   - **`tests/test_validate.py`**:
     - `audit_baseline`: link-overridden `.mod` dependency suppressed (direct and two-hop chain); two installed copies where one is enabled+overridden and one is disabled still suppresses the overridden copy; chain through a disabled mod does **not** suppress a real late dependency; control run without links still fires `late_dependency`.
     - `simulate_whatif`: adding a linked patch at `"top"` enforces it below target and reports `link_moves` relative to simulated order; disabling the only enabled target prevents enforcement move; verifies `audit_delta` reflects link-suppressed baseline findings (plus spy verifying both `audit_baseline` calls receive `acyclic_links`); never mutates disk/playset.
   - **`tests/test_patch_deploy.py`**:
     - First deploy of linked patch inserts immediately after lowest enabled target; unlinked patch or patch linked only to disabled/missing targets appends at bottom; re-deploy below target keeps position; re-deploy above target moves below and reports `link_moves`; another mod linked after the deployed patch moves and is reported; `descriptors=None` falls back to `registry_id`.
   - **`tests/test_cli.py`**:
     - Add `load_acyclic_links_safe` to `FakeState` in `test_cli_check_and_validate_stay_synchronous`, including a case returning one warning and asserting it is printed.

---

## Verification

1. Run `pytest tests/test_playset_tools.py tests/test_validate.py tests/test_patch_deploy.py tests/test_cli.py tests/test_mod_records.py -v`.
2. Run `ruff check stellaris_codex/playsets/store.py stellaris_codex/playsets/sorter.py stellaris_codex/playsets/mod_records.py stellaris_codex/validate/baseline.py stellaris_codex/validate/whatif.py stellaris_codex/patch/deploy.py stellaris_codex/cli.py tests/test_playset_tools.py tests/test_validate.py tests/test_patch_deploy.py tests/test_cli.py tests/test_mod_records.py`.
