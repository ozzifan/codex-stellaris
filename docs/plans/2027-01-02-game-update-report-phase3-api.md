# Game Update Report — Phase 3: `CodexState` Epoch Caching, API Routes & Per-Mod Rollup

**Date:** 2027-01-02  
**Base Commit:** `b257569` (`feat/game-update-report`)  
**Spec:** `docs/specs/2027-01-01-game-update-report-design.md` (§3.4, §5.1)  
**Scope:** Backend state caching, Pydantic schemas, three `/api/validate/game-update*` routes, per-mod rollup joining all four factual signals, route-pin test update, and API tests (no frontend changes yet).

---

## Goal

Wire the Phase 1 (`validate/vanilla_diff.py`) and Phase 2 (`validate/migration_rules.py`) engines into `CodexState` and `stellaris_codex/api/routers/validate.py` with:
- Epoch-safe invalidation inside `CodexState.resolve_active()` (`state.py:912`).
- Three strictly read-only endpoints (safe in `read_only=True`):
  - `GET /api/validate/game-update`
  - `POST /api/validate/game-update/scan`
  - `GET /api/validate/game-update/diff`
- Unified per-mod rollup joining pre-cap Vanilla Overlap counts, pre-cap Migration Rule counts, cached Script Docs counts (grouping `certain`/`uncertain`/`bom` findings with `script_docs_truncated`), and Error Log counts (`compare_mode`, `new_unique`, `total` per mod via `build_error_log_report(state, compare="auto")`).
- Complete error handling (`400` on invalid snapshot keys, equal snapshot IDs, explicit `pack_ids=[]`, unknown `pack_id`; `404` on missing snapshot/member/non-mod layer/unmanifested `mod_relpath`; graceful `available=False` on corrupt/missing snapshots during scan).

---

## Files to Modify / Create

1. **`stellaris_codex/api/state.py`** (modify)
   - Add cache fields next to `script_doc_report` / `_script_doc_epoch` (`state.py:170-174`):
     ```python
     self.game_update_report: dict[str, Any] | None = None
     self._game_update_epoch: int = 0
     ```
   - Add `invalidate_game_update(self) -> None` next to `invalidate_script_docs` (`state.py:565-568`):
     ```python
     def invalidate_game_update(self) -> None:
         self.game_update_report = None
         self._game_update_epoch += 1
     ```
   - Call `self.invalidate_game_update()` inside `resolve_active()` right next to `self.invalidate_script_docs()` (`state.py:912`), after `self.world_index = new_index`.

2. **`stellaris_codex/api/schemas.py`** (modify)
   - Add Pydantic request model:
     - `GameUpdateScanRequest(BaseModel)`:
       - `old_snapshot_id: str | None = None`
       - `new_snapshot_id: str | None = None`
       - `pack_ids: list[str] | None = None`
   - (Keep response shapes typed with clean helper dataclasses/dicts consistent with `validate.py`'s existing `validate_baseline` / `scan_script_docs` endpoints, or define Pydantic response models if helpful — keeping OpenAPI schema clean and unique `operationId`s.)

3. **`stellaris_codex/api/routers/validate.py`** (modify)
   - Reuse `_current_vanilla_snapshot_id` and `_is_vanilla_snapshot_capturing` from `stellaris_codex.api.routers.backups` (`backups.py:40-49`) — guarding `state.paths is None or state.paths.game_dir is None or not state.paths.game_dir.is_dir()` so `game_dir=None` never returns HTTP 500.
   - Helper `_snapshot_defaults_and_warnings(snapshots, current_id)`:
     - `default_new_snapshot_id`: first snapshot with `is_current == True`, else `snapshots[0]["snapshot_id"]` if any, else `None`.
     - `default_new_is_current`: `bool` (`True` iff `default_new_snapshot_id is not None and default_new_snapshot_id == current_id`).
     - `default_old_snapshot_id`: first snapshot in `snapshots` with `snapshot_id != default_new_snapshot_id`, else `None`.
     - `snapshot_warnings`: non-blocking warning if both defaults exist and `parse_snapshot_version_tuple(old) > parse_snapshot_version_tuple(new)`.
   - Helper `_serialize_pack_summary(pack: RulePackInfo) -> dict[str, Any]`:
     - `pack_id`, `source`, `rule_count`, `confirmed_count`, `lead_count`, `warnings`.
   - Helper `_build_game_update_payload(state, *, cached_report, snapshots, current_id, packs)`:
     - Builds live `mod_rollup: list[dict[str, Any]]`:
       - Collects all active mod layers (`layer.layer_index > 0`) from `state.world_index.layers` into `{registry_id: mod_name}`.
       - Reads pre-cap `overlap.per_mod_counts` and `migration.per_mod_counts` from `cached_report` (when `scanned`).
       - Groups `state.script_doc_report.findings` by `registry_id` (when `state.script_doc_report is not None and state.script_doc_report.scanned`): counts `certain` (`not f.uncertain and f.kind != "bom"`), `uncertain` (`f.uncertain`), `bom` (`f.kind == "bom"`), and `total`; also records `script_docs_scanned` and `script_docs_truncated`.
       - Calls `build_error_log_report(state, compare="auto")` (from `stellaris_codex.api.error_log_capture`) outside `state._lock`, reading `compare_mode` and per-mod `new_unique` / `total` from `mod_groups` (defensively reading keys present in `ErrorLogModGroup`).
       - Produces one rollup row per active mod (or any mod appearing in any signal):
         - `registry_id`, `mod_name`
         - `overlap_active`, `overlap_overridden`
         - `migration_active`, `migration_overridden`, `migration_confirmed`, `migration_lead`, `migration_silent`, `migration_active_confirmed`, `migration_active_lead`, `migration_active_silent`
         - `script_docs_total`, `script_docs_certain`, `script_docs_uncertain`, `script_docs_bom`
         - `error_log_new_unique`, `error_log_total`
       - Sorts deterministically by total active signals desc, then `mod_name.casefold()`.
     - Returns:
       - `scanned`: `bool`
       - `playset_slug`: `str | None`
       - `current_snapshot_id`: `str | None`
       - `vanilla_snapshot_capturing`: `bool`
       - `vanilla_snapshot_status`: `str | None`
       - `snapshots`: `list[dict[str, Any]]`
       - `default_old_snapshot_id`: `str | None`
       - `default_new_snapshot_id`: `str | None`
       - `default_new_is_current`: `bool`
       - `snapshot_warnings`: `list[str]`
       - `rule_packs`: `list[dict[str, Any]]`
       - `script_docs_scanned`: `bool`
       - `script_docs_truncated`: `bool`
       - `error_log_available`: `bool`
       - `error_log_compare_mode`: `str`
       - `report`: `dict[str, Any] | None` (cached report with `playset_slug`, `old_snapshot_id`, `new_snapshot_id`, `pack_ids`, `overlap`, `migration`)
       - `mod_rollup`: `list[dict[str, Any]]`
   - **Routes:**
     1. `GET /api/validate/game-update`:
        - Read-only; snapshots state briefly under `state._lock`, lists snapshots and discovers rule packs outside lock, calls `_build_game_update_payload(...)`.
     2. `POST /api/validate/game-update/scan`:
        - Phase 1 (under `state._lock`): snapshot `world_index`, `active_slug`, `data_root`, `vanilla_snapshot_store`, `compat_version`, `current_id`, and `_game_update_epoch`.
        - Phase 2 (outside `state._lock`):
          - Discover packs via `discover_rule_packs(data_root)`.
          - Validate `req.pack_ids`:
            - If `req.pack_ids is None`: select all discovered packs with `pack.rule_count > 0`.
            - Else if `len(req.pack_ids) == 0`: raise HTTP `400` (`"Select at least one rule pack."`).
            - Else verify every requested ID exists in discovered packs (unknown ID → HTTP `400`); deduplicate preserving order.
          - Resolve snapshots:
            - `snapshots = store.list_vanilla_snapshots(current_snapshot_id=current_id)`
            - Compute `default_old`, `default_new` from `_snapshot_defaults_and_warnings`.
            - `resolved_old = req.old_snapshot_id if req.old_snapshot_id is not None else default_old`
            - `resolved_new = req.new_snapshot_id if req.new_snapshot_id is not None else default_new`
            - If `resolved_old is not None`: validate via `validate_snapshot_key` (HTTP `400` on `ValueError`).
            - If `resolved_new is not None`: validate via `validate_snapshot_key` (HTTP `400` on `ValueError`).
            - If `resolved_old is not None and resolved_new is not None and resolved_old == resolved_new`: raise HTTP `400` (`"Old and new snapshot IDs must differ."`).
          - Run `analyze_vanilla_overlap(...)` if both `resolved_old` and `resolved_new` are present; else produce `VanillaOverlapReport(available=False, reason="Need at least two vanilla snapshots to compare game versions.", ...)` (still serializing cleanly).
          - Run `analyze_migration_rules(world_index, selected_packs, compat_version=compat_version)`.
          - Serialize `report = { "playset_slug": active_slug, "old_snapshot_id": resolved_old, "new_snapshot_id": resolved_new, "pack_ids": [p.pack_id for p in selected_packs], "generated_at": _utc_now_iso(), "overlap": asdict(overlap_report), "migration": asdict(migration_report) }`.
        - Phase 3 (under `state._lock`): if `state._game_update_epoch == scan_epoch`, assign `state.game_update_report = report`.
        - Return `_build_game_update_payload(...)`.
        - Explicitly works in `read_only=True` mode (no `403` guard).
     3. `GET /api/validate/game-update/diff`:
        - Query params: `old_snapshot_id: str`, `new_snapshot_id: str`, `vanilla_relpath: str`, `mod_relpath: str`, `mod_registry_id: str`, `object_id: str | None = None`.
        - Snapshot `world_index` and `vanilla_snapshot_store` under `state._lock`.
        - Call `load_overlap_diff(...)` outside `state._lock`:
          - `ValueError` (invalid snapshot key) → HTTP `400`.
          - `FileNotFoundError` (missing snapshot zip, missing member, non-mod layer `layer_index == 0`, or unmanifested `mod_relpath`) → HTTP `404`.
        - Return `asdict(result)`.

4. **`tests/test_api.py`** (modify)
   - Update `expected_api_routes` and both pinned counts (`101` → `104` at `tests/test_api.py:1161-1162` and `1179`) to include:
     - `("GET", "/api/validate/game-update")`
     - `("GET", "/api/validate/game-update/diff")`
     - `("POST", "/api/validate/game-update/scan")`
   - (Match the exact route ordering emitted by FastAPI.)

5. **`tests/test_game_update_routes.py`** (create)
   - Tests:
     - `GET /api/validate/game-update` with `game_dir=None` returns `200` (no 500) with `current_snapshot_id=None`.
     - `GET` with 0/1 snapshot returns `scanned=False`, correct `default_*`, and uncaptured current-version metadata (`current_snapshot_id`, `vanilla_snapshot_capturing`, `vanilla_snapshot_status`).
     - `GET` with 2 snapshots in reversed capture/version order emits a `snapshot_warnings` entry.
     - `POST /api/validate/game-update/scan` happy path with 2 snapshots + bundled/user rule pack + `mod_rollup` joining all 4 signals (`overlap`, `migration`, `script_docs` with `script_docs_truncated`, `error_log` with `compare_mode`).
     - `POST /scan` with `<2` snapshots still runs migration scan and returns `overlap.available=False`.
     - `POST /scan` with a corrupt snapshot zip returns `200` with `overlap.available=False` and still runs migration scan.
     - `POST /scan` validation errors: `pack_ids=[]` → `400`, unknown `pack_id` → `400`, equal `old_snapshot_id == new_snapshot_id` → `400`, invalid snapshot key → `400`.
     - `POST /scan` works with `CodexState(read_only=True)`.
     - Epoch invalidation: switching playsets (calling `resolve_active()`) clears `state.game_update_report` and increments `state._game_update_epoch`.
     - `GET /api/validate/game-update/diff` happy path, invalid snapshot key → `400`, missing snapshot → `404`, non-mod layer (`layer_index == 0`) → `404`, path-traversal `mod_relpath` (`../secret.txt`) → `404`.

---

## Verification

- `python -m pytest tests/test_game_update_routes.py tests/test_api.py -q`
- `ruff check stellaris_codex tests`
- `python -m pytest -q`
- Commit Phase 3 cleanly on `feat/game-update-report` (do not push).
