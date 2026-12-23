# Phase 3: Mod Records API Router, Playset/Patch/Validate Wiring & Pairwise Outcome

**Goal:** Expose the dedicated `/api/mod-records*` REST endpoints (with server-computed `check_again`, `check_again_count`, `in_cycle`, reverse `load_before` links, and uniform 3-group `pair_outcome`), wire `ModRecordStore` and `calculate_link_enforcement` into all playset, patch, and validate routes, sync spec row 7 item 3 with Phase 2's clamp + pre/post enforcement, update the pinned route-table test, and add end-to-end API integration tests.

**Base Commit:** `5103ad4` (`feat: integrate load-after links into sorter, what-if, deploy, baseline, and CLI`)

---

## Files to Create / Modify

1. **`docs/specs/2026-12-23-mod-records-and-load-after-links-design.md`**
   - Already synced §4.3 row 7 item 3 to describe clamping `move_requirements_up` to just below the lowest enabled target and running `enforce_links` both before and after the strategy loop.

2. **`stellaris_codex/api/schemas.py`**
   - Add Pydantic request models:
     - `CreateModLinkRequest(registry_id: str, target_registry_id: str)`
     - `MarkModLinkCheckedRequest(registry_id: str, target_registry_id: str)`
     - `UpdateModNotesRequest(registry_id: str, notes: str)`
   - Declare optional `link_moves: list[dict[str, Any]] = Field(default_factory=list)` and `link_warnings: list[str] = Field(default_factory=list)` on `ApplyPlaysetResponse`.

3. **Create `stellaris_codex/api/routers/mod_records.py`**
   - Mount prefix-less `APIRouter` after `validate.router` in `stellaris_codex/api/app.py`.
   - Shared helper **`enforce_links_and_save(state: CodexState, ps: Playset, *, label: str, acyclic_links: Mapping[str, Sequence[str]] | None = None, resolve_if_active: bool = True) -> tuple[Playset, list[dict[str, Any]], list[str]]`**:
     - Loads `acyclic_links, link_warnings` via `state.load_acyclic_links_safe()` if `acyclic_links is None` (otherwise uses supplied mapping and `[]`).
     - Runs `enforced_items, link_moves = calculate_link_enforcement(ps.items, acyclic_links, state.descriptor_map)`.
     - If `link_moves` is non-empty: creates a `pre_enforce_links` snapshot (`label=label, playset=ps`), assigns `ps.items = enforced_items`, sets `ps.updated_at = _utc_now_iso()`, saves with `state.store.save_playset(ps, create_auto_snapshot=False)`, and calls `state.resolve_active()` when `resolve_if_active and ps.slug == state.active_slug`.
     - Reused by `activate_playset`, `apply_playset`, and `POST /api/mod-records/links`.
   - Other shared helpers:
     - `_current_steam_updated(state, registry_id, steam_items) -> int | None`: lookup `desc = state.descriptor_map.get(registry_id)`. If `desc is None or not desc.remote_file_id`, return `None`. Else prefer `int(steam_items[wid]["time_updated"])`, falling back to `state.acf_latest_times.get(wid)` then `state.acf_installed_times.get(wid)`.
     - `_build_records_payload(state, loaded: LoadedModRecords, steam_items) -> dict[str, Any]`:
       - Precomputes `check_again`, `mod_updated_changed`, `target_updated_changed`, `in_cycle`, `target_name` for every outgoing `load_after` link.
       - Synthesizes `records[target]` entries for reverse `load_before` links (`dependent`, `dependent_name`, `source`, `check_again`, `in_cycle`) even when `target` has no stored record on disk.
       - Precomputes record-level rollups: `check_again_count` (outgoing `load_after` links with `check_again == True`) and `in_cycle` (`True` if any link in `load_after` or `load_before` has `in_cycle == True`).
       - Returns `{"records": records_dict, "warnings": list(loaded.warnings)}`.
     - `_compute_pair_outcome(world_index, mod_a, mod_b, *, moved: bool, a_wins_before: int | None = None) -> dict[str, Any]`:
       - Uniform shape: `{"both_enabled", "moved", "total", "a_wins", "b_wins_needs_patch", "other_wins", "winners_changed"}`.
       - Checks whether both `mod_a` and `mod_b` are enabled layers (`layer_index > 0`) in `world_index`. If not, returns `both_enabled=False`, `moved=bool(moved)`, and all integer counts `0`.
       - Otherwise filters `world_index.conflicts` to conflicts where both participate (via `timeline` / `winner_layer` / `losing_layers`), `rule not in ("MERGE", "DUPL")`, and `not conflict.identical`.
       - Partitions by resolved winner `registry_id`: `a_wins`, `b_wins_needs_patch`, `other_wins`.
       - `winners_changed = abs(a_wins - a_wins_before) if (moved and a_wins_before is not None) else 0`.
     - **Explicit error mapping (order matters because `LinkCycleError` and `ModRecordsSchemaError` subclass `ValueError`):**
       - Only map `PermissionError` → HTTP 403 **around `state.record_store` calls** (when `state.record_store.read_only` is true or raised directly by `ModRecordStore`). Never swallow a playset-write OS `PermissionError` as a "read-only mode" 403.
       - `LinkCycleError` → HTTP 409 naming the cycle path (using mod display names when available).
       - `ModRecordsUnavailableError` / `ModRecordsSchemaError` → HTTP 503 with clear `detail`.
       - `ValueError` → HTTP 400 (caught *after* `LinkCycleError` and `ModRecordsSchemaError`).
   - Endpoints:
     1. **`GET /api/mod-records`** — reads fresh from `state.record_store.load()` (503 on unavailable/schema error) and returns `_build_records_payload(...)`.
     2. **`POST /api/mod-records/links`** — runs under `state._lock`:
        - `.strip()` both `registry_id` and `target_registry_id`.
        - HTTP 400 if either empty, equal, or `"vanilla"` (case-insensitive).
        - HTTP 404 if either is absent from `state.descriptor_map`.
        - Snapshots current `mod_updated` and `target_updated` from Steam/ACF (`None` for local mods).
        - **Exact side-effect order:**
          1. Count `a_wins_before` across eligible `(A, B)` conflicts in the current `state.world_index` (if active playset has both enabled).
          2. Save link via `state.record_store.add_link(..., source="user", quote="", mod_updated=..., target_updated=...)` (mapping store errors to 403/409/400/503).
          3. If an active playset exists, call `enforce_links_and_save(state, ps, label=f"Before linking {mod_name} after {target_name}", acyclic_links=loaded.acyclic_links)` inside a `try/except OSError`. If step 3's snapshot/playset write fails, **do not return 403/500** for a link that was already saved—return 200 with `playset_updated: false`, `link_moves: []`, and `warning: f"Link saved, but failed to update active playset: {exc}"`.
          4. Compute `pair_outcome` against final `state.world_index`.
        - Returns `{**_build_records_payload(...), "link_moves": [...], "playset_updated": bool, "pair_outcome": pair_outcome, **({"warning": warning} if warning else {})}`.
     3. **`DELETE /api/mod-records/links`** (query params: `registry_id`, `target_registry_id`) — `.strip()`s both, removes link via `state.record_store.remove_link(...)` (does not reorder any playset), returns `{"removed": bool, **_build_records_payload(...)}`.
     4. **`POST /api/mod-records/links/mark-checked`** — `.strip()`s both, looks up current Steam/ACF timestamps, calls `state.record_store.mark_link_checked(...)`. HTTP 404 if link does not exist; otherwise returns `_build_records_payload(...)`.
     5. **`PUT /api/mod-records/notes`** — `.strip()`s `registry_id`. HTTP 400 if empty, `"vanilla"`, or `len(notes) > MAX_NOTES_LENGTH`. HTTP 404 if missing from `state.descriptor_map` **unless** `notes.strip() == ""` (allowing orphaned notes to be cleared). Calls `state.record_store.set_notes(...)` and returns `_build_records_payload(...)`.

4. **`stellaris_codex/api/app.py`**
   - Import `mod_records` router and call `_mount_router(app, mod_records.router)` right after `_mount_router(app, validate.router)`.

5. **`stellaris_codex/api/routers/playsets.py`**
   - **`update_playset` (`PUT /api/playsets/{slug}`):**
     - Load `acyclic_links, link_warnings = state.load_acyclic_links_safe()` (fail-open).
     - When `req.items is not None`, parse items, run `calculate_link_enforcement`, assign `ps.items = enforced_items`, save once via `state.store.save_playset(ps)` (one `auto_edit` snapshot covers both moves).
     - Return `{**asdict(ps), "link_moves": [asdict(m) for m in link_moves], "link_warnings": link_warnings}`.
   - **`create_playset` (`POST /api/playsets`):**
     - Load `acyclic_links, link_warnings = state.load_acyclic_links_safe()` when `req.items is not None`, run `calculate_link_enforcement`, leave pure clones (`clone_from` with `req.items is None`) untouched.
     - Return `link_moves` and `link_warnings` alongside existing fields.
   - **`activate_playset` (`POST /api/playsets/{slug}/activate`):**
     - Under `state._lock`, load playset and call `enforce_links_and_save(state, ps, label="Before enforcing load-after links", resolve_if_active=False)`.
     - Activate slug (`state._save_active_slug(valid)`), call `state.resolve_active()`, return `{"active_slug": valid, "name": ps.name, "link_moves": link_moves, "link_warnings": link_warnings}`.
   - **`apply_playset` (`POST /api/playsets/{slug}/apply`):**
     - Under `state._lock`, check `resolve_paradox_status_fn()().get("blocked_apply")` **before** enforcing/saving (returning HTTP 409 immediately so a blocked call never mutates disk and respects the project's test monkeypatch hook).
     - Call `enforce_links_and_save(state, ps, label="Before enforcing load-after links", resolve_if_active=True)`.
     - Call `apply_playset_to_paradox(ps, state.paths.user_dir)` (if it subsequently raises 409/422, the enforced playset and snapshot remain saved so the user can see or undo it).
     - Return `{**apply_result, "link_moves": link_moves, "link_warnings": link_warnings}`.
   - **`preview_fix_dependencies` & `apply_fix_dependencies`:**
     - Load `acyclic_links, link_warnings = state.load_acyclic_links_safe()` **once** per call and pass the same `acyclic_links` to `plan_dependency_fix(...)` and (in preview) `simulate_whatif(...)`.
     - Include `"link_warnings": link_warnings` in both responses.
   - **`reorder_playset_relative` (`POST /api/playsets/{slug}/reorder-relative`):**
     - Load `acyclic_links, link_warnings = state.load_acyclic_links_safe()`.
     - Build `requested_items`, then run `sim_items, link_moves = calculate_link_enforcement(requested_items, acyclic_links, state.descriptor_map)`.
     - **Adjacency check for `undone_by_link`:** Find positions of `moved_reg` and `target_reg` in the enabled-mod sequence of `sim_items`. `undone_by_link = True` if `relation == "before"` and `pos(moved_reg) != pos(target_reg) - 1`, OR `relation == "after"` and `pos(moved_reg) != pos(target_reg) + 1`. Build a clear `undone_by_link_detail` naming the enforcing link(s).
     - Pass `acyclic_links=acyclic_links` to **both** `audit_baseline` calls (`base_audit` and `sim_audit`).
     - Include `"link_moves"`, `"link_warnings"`, `"undone_by_link"`, and `"undone_by_link_detail"` in `preview_payload`.
     - On `dry_run=False`, if `undone_by_link` is `True`, return HTTP 409 (`detail={"reason": undone_by_link_detail, "preview": preview_payload}`) and save nothing.

6. **`stellaris_codex/api/routers/patches.py`**
   - **`deploy_patch_endpoint` (`POST /api/patches/{slug}/deploy`):**
     - Under `state._lock`, **before** calling `deploy_patch`, call `loaded_records = state.record_store.load()` (catching `(ModRecordsUnavailableError, ModRecordsSchemaError)` → HTTP 503 with nothing written to disk).
     - Pass `acyclic_links=loaded_records.acyclic_links` and `descriptors=state.descriptor_map` into `deploy_patch(...)`.
     - Return `{**result, "link_warnings": list(loaded_records.warnings)}`.
   - **`delete_patch` (`DELETE /api/patches/{slug}`):**
     - **After** `state.workspace.delete_patch(valid)` succeeds, call `state.record_store.delete_mod_and_inbound_links(f"mod/codex_patch_{valid}.mod")` inside `try/except (OSError, ModRecordsSchemaError)` in **both** the `undeploy=True` and `undeploy=False` branches—never skipping `state._reindex_unlocked(...)` on the `undeploy=True` branch, and attaching `"warning": f"Patch deleted, but failed to clean up mod records: {exc}"` if cleanup fails.

7. **`stellaris_codex/api/routers/validate.py`**
   - **`_audit_baseline_locked`**: load `acyclic_links, _ = state.load_acyclic_links_safe()` and pass `acyclic_links=acyclic_links` to `audit_baseline(...)`.
   - **`validate_whatif` (`POST /api/validate/whatif`)**: load `acyclic_links, _ = state.load_acyclic_links_safe()` and pass `acyclic_links=acyclic_links` to `simulate_whatif(...)`.

8. **Tests (`tests/test_api.py`, `tests/test_mod_records_api.py`, `tests/test_validate.py`, `tests/test_playset_tools.py`)**
   - Update `test_api_route_table_order_and_operation_ids` in `tests/test_api.py` for the 5 newly mounted `/api/mod-records*` routes (in exact mount order after `validate.router`).
   - Create `tests/test_mod_records_api.py` (using local minimal fixture helpers mirroring `_setup_fixture_env` and `_mock_paradox_idle` from `tests/test_api.py`, keeping the file self-contained since `tests/` has no `conftest.py`) covering:
     - `GET /api/mod-records`: precomputed `check_again`, `mod_updated_changed`, `target_updated_changed`, `check_again_count`, `in_cycle`, synthesized reverse `load_before`, 503 on `ModRecordsUnavailableError` / `ModRecordsSchemaError`.
     - Mutating `/api/mod-records*` routes: **403** when `state.record_store.read_only=True`, **503** on `ModRecordsUnavailableError` and `ModRecordsSchemaError` (`{"schema_version": 2}`), and **409** (not 400) on `LinkCycleError`.
     - `POST /api/mod-records/links`: validation (400 empty/equal/vanilla/>200, 404 unknown ID), active playset enforcement with `pre_enforce_links` snapshot and bumped `updated_at`, no-op control (`playset_updated: false`, no snapshot when already valid), partial-failure handling when step 3 playset write raises `OSError`/`PermissionError` (returns 200 with `playset_updated: false` and `warning`), uniform `pair_outcome` (both-enabled with LIOS + FIOS + third-mod + `MERGE`/`DUPL`/`identical` exclusion, and not-both-enabled).
     - `DELETE /api/mod-records/links`, `POST /api/mod-records/links/mark-checked` (404 when missing, clears `check_again`), `PUT /api/mod-records/notes` (400 >10,000, 404 unknown unless clearing to `""`).
     - `PUT /api/playsets/{slug}`: base mod moved below patch drags patch + one `auto_edit` snapshot restores both; direct violation snaps back; unreadable `mod_records.json` fails open with `link_warnings` (never 500).
     - `POST /api/playsets` with `items` enforces identically to `PUT`; pure `clone_from` leaves order untouched.
     - `activate` and `apply`: fix out-of-order playsets with `pre_enforce_links` snapshot, bumped `updated_at`, and `link_moves`; **no-op control** creates no snapshot when already valid; `apply` returns 409 without mutating disk when `resolve_paradox_status_fn` reports `blocked_apply: True`.
     - `reorder-relative`: `dry_run=True` previews without saving; `dry_run=False` returns 409 with `undone_by_link` (adjacency check `[X, T, M, Y]` with `M after X` snapping back under `T`) and saves nothing; **success path** with `undone_by_link: false` and non-empty `link_moves` persists the enforced order rather than `requested_items`.
     - `fix-dependencies/preview` & `/apply`: passes same `acyclic_links` to `plan_dependency_fix` and `simulate_whatif`, asserts behavioral outcomes (linked patch not pinned, `initial_late_count == 0`, applied order), returns `link_warnings`.
     - `POST /api/patches/{slug}/deploy`: 503 before touching disk on store error; inserts linked patch below target and returns `link_moves` + `link_warnings`.
     - `DELETE /api/patches/{slug}` (both `undeploy=false` and `undeploy=true`): cleans up record + inbound links after delete; with `{"schema_version": 2}` returns 200 with `warning` and **still** reindexes (`reg_id not in app.state.codex.mod_manifests` on `undeploy=true`).
     - `POST /api/validate/whatif` (including round-trip save of `simulated_enabled_order` producing zero further shifts) & `GET /api/validate/baseline` (suppresses link-overridden `late_dependency`).
   - Also address the 2 minor notes carried from Phase 2 review:
     - `tests/test_validate.py:2553-2554`: fix the `two_hop` comment to match what the test asserts.
     - `tests/test_playset_tools.py`: add one focused test isolating a `minimal` tie-break decided by link-move count (or assert equal late counts broken by total move count).

---

## Verification

1. Run `pytest tests/test_mod_records_api.py tests/test_api.py tests/test_mod_records.py tests/test_playset_tools.py tests/test_validate.py tests/test_patch_deploy.py -v`.
2. Run `ruff check stellaris_codex/api/routers/mod_records.py stellaris_codex/api/routers/playsets.py stellaris_codex/api/routers/patches.py stellaris_codex/api/routers/validate.py stellaris_codex/api/schemas.py stellaris_codex/api/app.py tests/test_mod_records_api.py tests/test_api.py tests/test_playset_tools.py tests/test_validate.py`.
