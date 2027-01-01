# Phase 3 Plan: Frozen Mods, Finalize/Unfinalize, Apply/Resume & Steam Launch Guard API Routes

**Spec:** `docs/specs/2027-01-01-finalize-playset-and-frozen-mods-design.md` (§2, §3, §5.1, §5.3, §5.4, §5.5, §6)  
**Phase:** 3 of 4 (`api-routes`)  
**Base HEAD:** Phase 2 committed on `feat/finalize-playset-and-frozen-mods`  
**Goal:** Expose the `/api/frozen-mods/*` and `/api/playsets/{slug}/{finalize,unfinalize}` routes, map `PlaysetFinalizedError` to HTTP 409 globally in `create_app`, wire `existing_items` / inline-hook skips / pre-snapshot guards / effective descriptors across `api/routers/playsets.py`, wire frozen descriptor materialization + missing-snapshot 409 + persisted skipped-frozen Steam launch guard into `apply_playset_to_paradox` / `Apply` / `Resume` / `POST /api/launch`, and update `tests/test_api.py` route table.

---

## Step 1: Global Error Mapping & Schemas (`api/app.py`, `api/schemas.py`, `api/routers/frozen_mods.py`)
- **File:** `stellaris_codex/api/app.py`
  - Add `@app.exception_handler(PlaysetFinalizedError)` returning `JSONResponse({"detail": str(exc)}, status_code=409)` beside `DamagedPlaysetFileError` (lines 78–80).
- **File:** `stellaris_codex/api/schemas.py`
  - Add `FrozenModsLocationRequest(path: str | None = None)`.
  - Add response/info schemas as needed for `GET /api/frozen-mods` and `POST /api/playsets/{slug}/finalize`.
- **File:** `stellaris_codex/api/routers/frozen_mods.py` (new router, registered in `api/app.py`):
  - Module-level `_frozen_op_lock = threading.Lock()` for single-flight finalize/delete/location changes (`HTTP 409` on contention).
  - **`GET /api/frozen-mods`:**
    - Resolve `(store_root, notice) = resolve_frozen_root(state.data_root)`.
    - Compute `ref_report` via `collect_frozen_references(state.data_root, user_dir=state.paths.user_dir)` (if unreadable, return `references_error` warning string rather than failing GET!).
    - Call `list_frozen_versions(store_root, ref_report=ref_report, sweep=not state.read_only)`.
    - Return `{location, default_location, is_custom, notice, total_uncompressed_bytes, total_unique_bytes, versions: [...], blocked_apply, references_error}`.
  - **`PUT /api/frozen-mods/location`:**
    - Reject `state.read_only` (`403`).
    - Acquire `_frozen_op_lock` non-blockingly (`409` if busy).
    - Resolve current `store_root`; if `store_has_snapshots(store_root)`, refuse with `HTTP 409` (`"Cannot change the frozen mods folder while it contains snapshots."`).
    - If `req.path` is `None` or blank, clear setting back to default; else validate via `check_frozen_location_rules(...)` (mapping `FrozenModLocationError` / `BackupLocationError` / `ValueError` -> `400`).
    - Save via `save_frozen_settings`.
  - **`POST /api/frozen-mods/open`:**
    - Enforce localhost-only check (`_require_loopback_client(request)`), matching `/api/backups/open`.
    - Open `resolve_frozen_root(state.data_root)[0]` (creating directory if missing).
  - **`DELETE /api/frozen-mods/{store_key}/{digest}`:**
    - Reject `state.read_only` (`403`).
    - Validate `store_key` and `digest` via `validate_store_key` / `validate_digest` (`400` on invalid).
    - Acquire `_frozen_op_lock` non-blockingly (`409` if busy).
    - Check `blocked_apply = resolve_paradox_status_fn()().get("blocked_apply", False)`.
    - Call `delete_frozen_version(store_root, store_key, digest, user_dir=state.paths.user_dir, data_root=state.data_root, blocked_apply=blocked_apply)`.
    - Map `FrozenModReferencedError` / `FrozenModError` -> `HTTP 409`.
  - **`POST /api/playsets/{slug}/finalize`:**
    - Query param `dry_run: bool = False`.
    - Reject `state.read_only` (`403`).
    - Snapshot playset, `live_descriptors = dict(state.descriptor_map)`, `installed_gv = state.paths.game_version`, `user_dir = state.paths.user_dir`, and `(store_root, _)` under `state._lock`.
    - Identify enabled Workshop (`mod/ugc_<wid>.mod`) and enabled Codex patch (`mod/codex_patch_<slug>.mod`) items:
      - Items that already have `frozen_ref`: check snapshot `meta.json` exists under `store_root` (even if live mod is deleted!); if missing, add to `missing_mods`; else count in `already_frozen`.
      - Items without `frozen_ref`: check live descriptor & target path/archive exist on disk; if missing, add to `missing_mods`; else add to `to_freeze` and accumulate `estimated_bytes`.
    - If `dry_run`: return `{mods_to_freeze, already_frozen, estimated_bytes, missing_mods}`.
    - If `missing_mods`: raise `HTTPException(status_code=409, detail={"reason": "Cannot finalize playset: some enabled mods or patches are missing on disk.", "missing_mods": missing_mods})`.
    - Acquire `_frozen_op_lock` non-blockingly (`409` if busy).
    - Outside `state._lock`: freeze each item in `to_freeze` via `freeze_version(...)` (mapping `FrozenModChangedError` / `FrozenModError` -> `HTTP 409`). Keep every existing `frozen_ref` pin unchanged!
    - Under `state._lock` (TOCTOU guard): re-read `current_ps = state.store.get_playset(valid)`; if `_finalized_mod_signature(current_ps.items) != _finalized_mod_signature(snapshotted_ps.items)`, return `HTTP 409` (`"Playset changed while finalizing. Please retry — completed snapshots will be reused."`).
    - Apply computed `frozen_ref` pins onto `current_ps.items`, set `current_ps.finalized = True`, `current_ps.finalized_at = _utc_now_iso()`, `current_ps.finalized_game_version = (installed_gv.raw_version or installed_gv.version) if installed_gv else None`, `current_ps.updated_at = current_ps.finalized_at`.
    - Save via `state.store.save_playset(current_ps, create_auto_snapshot=True, allow_finalized_mutation=True)`.
    - If `valid == state.active_slug`, trigger `state.start_background_reindex(full=False)` so `world_index` reflects any frozen differences.
    - Return updated playset summary/dict + freeze stats (`reused_count`, `frozen_count`, `hardlinked_files`, `copied_files`).
  - **`POST /api/playsets/{slug}/unfinalize`:**
    - Reject `state.read_only` (`403`).
    - Under `state._lock`: load playset, set `finalized = False` (**keeping all `frozen_ref` pins and snapshots intact**), update `updated_at`, save via `state.store.save_playset(ps, create_auto_snapshot=True, allow_finalized_mutation=True)`, and return the updated playset payload.

## Step 2: `api/routers/playsets.py` Updates
- **`PUT /api/playsets/{slug}` (lines 396–445):**
  - Pass `existing_items=ps.items` to `parse_and_validate_playset_items(req.items, existing_items=ps.items)` so absent `frozen_ref` keys keep existing pins and only explicit `null` clears them.
  - When `ps.finalized` is `True`: **skip** `calculate_link_enforcement`, `auto_disable_patches_with_missing_sources`, and `reconcile_missing_dep_overrides` (so editing notes, separators, or renaming a finalized playset never triggers the lock!). Let `state.store.save_playset(ps)` enforce the lock if mod set/order/`enabled`/`frozen_ref` changed.
  - When unfinalized, pass `effective_descriptors` from `state.effective_descriptors_for_playset(ps)` to `auto_disable_patches_with_missing_sources` / `reconcile_missing_dep_overrides`.
- **Pre-snapshot lock checks:**
  - In `fix-dependencies/apply` (around line 838) and `reorder-relative` / conflict-reorder preview & apply (around line 1353): reject `PlaysetFinalizedError` (`409`) **before** creating `pre_fix_deps` / `pre_reorder_conflict` snapshots and before running the two-resolution reorder preview.
- **Effective descriptors for previews/audits:**
  - Update `_resolve_playset_world_index` (lines 889–944) to accept `layer_cache_key` and use `state.effective_descriptors_for_playset(ps)` so reorder preview, What-If (`line 776, 1090-1098`), and baseline audit (`line 1205-1216`) evaluate pinned mods accurately (even when live copies are deleted).
- **Apply to Paradox (`POST /api/playsets/{slug}/apply`, lines 655–695):**
  - **Missing-snapshot guard:** Before writing anything to `<user_dir>/mod/` or Paradox files, verify every enabled item with `frozen_ref` has an existing snapshot `meta.json` under `store_root`; if any are missing, raise `HTTPException(status_code=409, detail=...)` naming the missing items and write nothing.
  - **Materialize descriptors:** For every enabled item with `frozen_ref`, materialize `<user_dir>/mod/<frozen_descriptor_filename>` via `materialize_frozen_descriptor(...)` and pass a mapping `frozen_descriptor_ids: dict[str, str]` (`base_registry_id -> "mod/codex_frozen_..."`) to `apply_playset_to_paradox(...)` (in `paradox_sync.py`, `_extract_ordered_mods` substitutes those IDs into `dlc_load.json` and SQLite lookup).
  - **Persist Steam launch guard:** Compute `skipped_frozen` (any frozen descriptor IDs present in `apply_result["skipped_unregistered_mods"]`), and call `save_skipped_frozen_items(state.data_root, skipped_frozen)`.
  - **Record pins in `LastAppliedRecord`:** Populate `mod_names` from `effective_descriptors_for_playset(ps)` and set `frozen_refs={item.registry_id: item.frozen_ref for item in ps.items if item.type == "mod" and item.enabled and item.registry_id and item.frozen_ref}`.
  - Skip `enforce_links_and_save` on finalized playsets during Apply.

## Step 3: `api/routers/saves.py` & `api/routers/system.py`
- **File:** `stellaris_codex/api/routers/saves.py`
  - Update `_build_recorded_order_items` (lines 87–118) to accept `target_frozen_refs: dict[str, str] | None = None` and apply `frozen_ref=target_frozen_refs.get(rid)` on created mod items.
  - Update `_build_sav_fallback_items` (lines 121–150) to explicitly clear `frozen_ref=None` on copied items.
  - Pass `frozen_root=resolve_frozen_root(state.data_root)[0]` to both `resolve_campaign_match` callers (lines 244, 423).
  - Update `_mod_names_map` to accept optional `descriptors` (defaulting to `state.descriptor_map`) so pinned mods without live copies still resolve their display names.
  - When restoring a campaign onto a finalized playset whose mods/order/pins match (`resolution.match_kind == "recorded_playset"` and matched playset is finalized): activate it without rewriting; if `resolution.adopt_playset_pins`, adopt the playset's pins into `CampaignRecord`. When rebuilding a new campaign playset whose items carry pins, inherit `finalized` state (`finalized=True`, `finalized_at`, `finalized_game_version`).
  - Update both `CampaignRecord(...)` construction sites (lines 362–371, 689–698) to store `frozen_refs`.
  - In `POST /api/saves/resume`: before writing `dlc_load.json` / `launcher-v2.sqlite`, verify every enabled item's `frozen_ref` snapshot exists (refuse `HTTP 409` naming missing items) and materialize `codex_frozen_*.mod` descriptors. Call `save_skipped_frozen_items(state.data_root, skipped_frozen)`.
- **File:** `stellaris_codex/api/routers/system.py`
  - In `POST /api/launch` (`mode == "steam"`, line 118): check `load_skipped_frozen_items(state.data_root)`; if non-empty, raise `HTTPException(status_code=409, detail="Open the Paradox launcher once, close it, then Apply again.")`. Leave `mode == "direct"` allowed.

## Step 4: Tests & Verification
- **New:** `tests/test_frozen_mods_routes.py` covering:
  - `GET /api/frozen-mods` (empty, populated, unique vs uncompressed sizes, `sweep=False` in read-only mode)
  - `PUT /api/frozen-mods/location` (`403` read-only, `409` non-empty store, `400` forbidden dir, success when empty)
  - `DELETE /api/frozen-mods/{store_key}/{digest}` (`400` invalid key/digest, `403` read-only, `409` running game, `409` referenced, `200` removes snapshot + descriptor)
  - `POST /api/playsets/{slug}/finalize` (`dry_run=true`, `409` missing mod, re-finalize keeps existing pins, pinned item valid when live mod deleted, `409` TOCTOU when playset changed mid-copy, `finalized_game_version` uses installed `state.paths.game_version` not target override, background reindex triggered)
  - `POST /api/playsets/{slug}/unfinalize` (unlocks edits while keeping `frozen_ref` pins)
  - `PUT /api/playsets/{slug}`: preserves `frozen_ref` when key absent, clears on explicit `null`, rejects edits while finalized (`409`), succeeds for notes/separators/rename while finalized
  - Pre-snapshot guards: `fix-dependencies/apply` and `reorder-relative` return `409` on finalized playset without creating snapshots
  - Reorder preview & What-If with a pinned mod whose live copy is deleted
  - Apply `409` on missing snapshot (writes nothing); Apply materializes `codex_frozen_*.mod`, writes to `dlc_load.json`, records `LastAppliedRecord.frozen_refs`, persists `skipped_frozen`
  - Steam launch `409` guard surviving a fresh `create_app` (server restart) when `skipped_frozen` is non-empty; direct launch still allowed
  - Resume `409` on missing snapshot; `_build_recorded_order_items` applies pins; `_build_sav_fallback_items` clears `frozen_ref`; pre-Finalize record adopts pins
- **Updated:** `tests/test_api.py` route table count & operationIds for the 6 new routes.
- **Run:**
  - Focused first pass: `python -m pytest -q tests/test_frozen_mods_routes.py tests/test_api.py tests/test_saves_api.py`
  - Required gate: `ruff check stellaris_codex tests` and full `python -m pytest -q`
