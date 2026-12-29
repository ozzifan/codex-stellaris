# Phase 2 Plan: Automatic Capture, API Endpoints, Playset Lifecycle & CLI Wiring

**Date:** 2026-12-29  
**Feature Spec:** `docs/specs/2026-12-29-error-log-diff-design.md`  
**Phase:** 2 of 3 (`error-log-api`)  
**Prerequisite:** Phase 1 (`d1c9157`) — `stellaris_codex/validate/error_log.py` and `stellaris_codex/validate/baseline.py`

---

## Goal

Wire the Phase 1 `error_log` engine and `ErrorBaselineStore` into `CodexState`, add lock-free best-effort automatic `last_run` baseline capture on **Apply to Paradox**, **Launch**, and **Resume** (`POST /api/saves/resume`), expose `GET /api/validate/error-log` plus `POST`/`DELETE /api/validate/error-log/pin`, update `GET /api/validate/baseline` and `--validate` to pass active baselines (with `load_order_mismatch` guard), and integrate `.error_baselines/<slug>.json` into playset deletion and recycle-bin backup. Also clean up the two small polish notes from Phase 1 (`error_log.py:382,407` stale comment/multi-mod merge guard and `baseline.py:413,441-442` summary counter alignment).

---

## Files to Create / Modify

1. **Modify** `stellaris_codex/api/state.py`
2. **Create** `stellaris_codex/api/error_log_capture.py` (shared capture helper & report builder)
3. **Modify** `stellaris_codex/api/schemas.py`
4. **Modify** `stellaris_codex/api/routers/validate.py`
5. **Modify** `stellaris_codex/api/routers/playsets.py`
6. **Modify** `stellaris_codex/api/routers/saves.py`
7. **Modify** `stellaris_codex/api/routers/system.py`
8. **Modify** `stellaris_codex/backups.py`
9. **Modify** `stellaris_codex/cli.py`
10. **Minor polish** `stellaris_codex/validate/error_log.py` and `stellaris_codex/validate/baseline.py`
11. **Modify** `tests/test_error_log_diff.py` (add Phase 2 API, capture, delete/recycle, tiebreaker, and CLI tests)
12. **Modify** `tests/test_api.py` (add 3 new routes to `expected_api_routes`, update route count 83 → 86)
13. **Modify** `tests/test_cli.py` (add `error_baseline_store` stub on `FakeState`)

---

## Step-by-Step Implementation

### Step 1: Minor Phase 1 Polish

1. `stellaris_codex/validate/error_log.py`: update the comment at line ~382 to match merge behavior, and avoid discarding a non-`None` `explicit_source_registry_id` when merging entries with two distinct explicit sources at line ~407 (key merge on `(sig_hash, explicit_source_registry_id)` when both sides are non-`None`, while still collapsing an explicit path with a relative path of the same `sig_hash`). Also ensure `build_baseline_slot` and `diff_error_log_report` sum `occurrences` per `signature_hash` in `exact_map` and count unique `signature_hash`es so multi-source collisions never double-count.
2. `stellaris_codex/validate/baseline.py`: increment `active_total_unique` inside the same `if layer is not None:` branch as `active_new_unique` (`baseline.py:413,441-442`) so the two summary counters always share the same denominator.

### Step 2: Add `ErrorBaselineStore` to `CodexState` (`stellaris_codex/api/state.py`)

- Import `ErrorBaselineStore` from `stellaris_codex.validate.error_log`.
- Right after `self.triage_store = PlaysetTriageStore(self.playsets_dir, read_only=self.read_only)` (`state.py:104`), add:
  ```python
  self.error_baseline_store = ErrorBaselineStore(self.playsets_dir, read_only=self.read_only)
  ```
- Do **not** add `.error_baselines` to `_sweep_stale_tmp_files` (leftover `.tmp` files are inert because the store reads only exact `<slug>.json`).

### Step 3: Create `stellaris_codex/api/error_log_capture.py`

Pure helper module coordinating lock-free capture, baseline selection, and report building for the API and CLI:

1. **`resolve_active_baseline(store, playset, user_dir) -> tuple[ErrorBaselineSlot | None, Literal["last_run", "pinned"] | None]`:**
   - If `playset is None`, return `(None, None)`.
   - Load `record = store.load(playset.slug)`.
   - Derive `load_order_mismatch` directly via `any(w.code == "load_order_mismatch" for w in compute_staleness_warnings(user_dir, error_log_mtime, playset, {}, None, ()))` (single source of truth for the `0.001` mtime tolerance).
   - If `load_order_mismatch`, return `(None, None)` so `Baseline Health` falls back to no baseline when the current log comes from another load order.
   - Otherwise pick `pinned` if present (`"pinned"`), else `last_run` if present (`"last_run"`), else `(None, None)`.
2. **`build_slot_from_log_file(...) -> tuple[ErrorBaselineSlot, ErrorLogCache]`:**
   - Shared helper used by both `capture_last_run_error_baseline` and `POST /api/validate/error-log/pin`: parses `error.log` via `parse_error_log_cached`, strips disk roots with `build_disk_roots` + `aggregate_with_disk_roots`, resolves `read_session_game_version`, and returns `(build_baseline_slot(...), new_cache)`.
3. **`capture_last_run_error_baseline(state: CodexState) -> str | None`:**
   - Wrap the **entire** function body in `try / except Exception as exc: logger.warning("Failed to capture last_run error.log baseline: %s", exc); return None`.
   - **Step A (brief lock snapshot — no process scan yet):**
     - Acquire `state._lock`: read `read_only`, `user_dir`, `game_dir`, `active_slug`, `descriptors = dict(state.descriptor_map)`, `cache = state.error_log_cache`, `effective_gv = state.effective_game_version()`.
     - Also read `last_applied` from `state.campaign_store.load().last_applied` (defensively).
     - Return `None` immediately if `read_only` or `user_dir is None`.
   - **Step B (outside `state._lock` — cheap stat/mtime checks first, then process guard, then parse):**
     - Stat `error_log_path = user_dir / "logs" / "error.log"` and `dlc_load_path = user_dir / "dlc_load.json"`. If `error.log` is not a regular file, return `None`.
     - If `dlc_load_path.is_file()` and `err_st.st_mtime < dlc_st.st_mtime`, return `None` (prevents double-Apply from overwriting `last_run`).
     - Read `dlc_load.json["enabled_mods"]` defensively (on `OSError` / `ValueError` / `TypeError`, return `None`).
     - Match ownership:
       - If `last_applied is not None` and `(state.playsets_dir / f"{last_applied.playset_slug}.json").is_file()` and `dlc_enabled == last_applied.enabled_mod_ids`:
         `owner_slug = last_applied.playset_slug`, `owner_enabled = list(last_applied.enabled_mod_ids)`.
       - Else if `active_slug is not None`:
         Load active playset from `state.store.get_playset(active_slug)`, extract its ordered enabled `registry_id`s; if equal to `dlc_enabled`, set `owner_slug = active_slug`, `owner_enabled = list(dlc_enabled)`. Else return `None`.
       - Else return `None`.
     - Check dedup: load `existing = state.error_baseline_store.load(owner_slug)`. If `existing.last_run` has `log_mtime_ns == err_st.st_mtime_ns and log_size == err_st.st_size`, return `None`.
     - Only **now** check `resolve_paradox_status_fn()().get("blocked_apply")` (before reading `error.log`); if `True`, return `None`. *(Avoids an extra process scan when no `error.log` exists.)*
     - Build `(slot, new_cache)` via `build_slot_from_log_file(...)` outside `state._lock`.
   - **Step C (brief lock commit):**
     - Acquire `state._lock`.
     - Re-check `not state.read_only` and `not resolve_paradox_status_fn()().get("blocked_apply")`.
     - Re-stat `error.log` and `dlc_load.json`; if either `(st_mtime_ns, st_size)` changed or `dlc_load.json` disappeared/appeared differently, return `None`.
     - Re-check `existing.last_run` dedup on `(err_st.st_mtime_ns, err_st.st_size)`.
     - Update `state.error_log_cache = new_cache`, call `state.error_baseline_store.save_last_run(owner_slug, slot)`, and return `owner_slug`.
4. **`build_error_log_report_locked(state: CodexState, *, compare: Literal["auto", "last_run", "pinned", "all"] = "auto") -> dict[str, Any]`:**
   - Resolves `playset = state.get_active_playset()`, `user_dir`, `game_dir`, `world_index`, `descriptors`, `compat_version`.
   - If `playset is None`, returns an empty unconfigured report (`log_available=False`, `playset_slug=None`, `compare_mode="all"`, empty lists, zeroed summary).
   - Loads `record = state.error_baseline_store.load(playset.slug)`.
   - Resolves effective `compare_mode` and `baseline_slot`:
     - `"auto"` -> `"pinned"` if `record.pinned`, else `"last_run"` if `record.last_run`, else `"all"`.
     - Explicit `"pinned"` / `"last_run"` when `None` -> raise `HTTPException(status_code=404, detail=f"No {compare} baseline recorded for active playset.")`.
     - `"all"` -> `baseline_slot = None`.
   - If `user_dir is None` or `not (user_dir / "logs" / "error.log").is_file()`, calls `diff_error_log_report(log_available=False, ...)` with empty items (never crashes on `user_dir is None`).
   - Otherwise parses via `parse_error_log_cached` (updating `state.error_log_cache`; re-parsing with `cache=None` if legacy `raw_groups == () and relpath_counts`), runs `aggregate_with_disk_roots`, `classify_error_log_entries`, fetches `patches = state.workspace.list_patches()` once (catching `(GitUnavailableError, OSError)`), calls `compute_staleness_warnings`, reads `session_game_version`, and returns `diff_error_log_report(...)`.

### Step 4: Wire Capture Call Sites

1. **`POST /api/playsets/{slug}/apply`** (`stellaris_codex/api/routers/playsets.py`):
   - Call `capture_last_run_error_baseline(state)` right after the pre-lock `blocked_apply` check (`playsets.py:584-588`) and before acquiring `state._lock` to apply.
2. **`POST /api/saves/resume`** (`stellaris_codex/api/routers/saves.py`):
   - Call `capture_last_run_error_baseline(state)` right after the pre-lock `blocked_apply` check (`saves.py:511-515`) and before acquiring `state._lock` for Step 1/Step 2.
3. **`POST /api/launch`** (`stellaris_codex/api/routers/system.py`):
   - Validate `req.mode` and (for `"direct"`) `game_dir` / `exe_path` existence first.
   - Call `capture_last_run_error_baseline(state)` right before `os.startfile` / `webbrowser.open` / `subprocess.Popen`. (Silently skips if `blocked_apply` is true.)

### Step 5: Playset Delete Order & Recycle-Bin Backup

1. **`stellaris_codex/backups.py`:**
   - In `_README_TEMPLATE` (`backups.py:390-393`), update the sidecar sentence to mention `codex/playsets/.error_baselines/<name>.json`.
   - In `recycle_playset` (`backups.py:640-644`), copy `playsets_dir / ".error_baselines" / f"{slug}.json"` into `dst / ".error_baselines" / f"{slug}.json"` when it exists.
2. **`DELETE /api/playsets/{slug}`** (`stellaris_codex/api/routers/playsets.py:495-525`):
   - Delete `state.error_baseline_store.delete_baseline(valid)` **before** `state.triage_store.delete_triage(valid)`.
   - Track `baseline_deleted: bool` returned by `delete_baseline(valid)`.
   - If `delete_baseline` raises `OSError` / `PermissionError`, remove `recycled` (if created) and raise HTTP `403` (when `state.error_baseline_store.read_only`) or HTTP `500`, leaving both triage and `<slug>.json` untouched.
   - If `triage_store.delete_triage` subsequently fails with `OSError`: when `baseline_deleted` is `True`, **keep `recycled`** (it holds the only copy of the deleted baseline) and mention that the error baseline was saved in the recycle bin in the error detail; only remove `recycled` when neither sidecar was deleted.

### Step 6: API Schemas & Validate Routes

1. **`stellaris_codex/api/schemas.py`:**
   - Add Pydantic response models matching spec §3.5.1: `ErrorLogBaselineMeta`, `ErrorLogBaselines`, `ErrorLogWarningItem`, `ErrorLogSummary`, `ErrorLogNoiseCounts`, `ErrorLogEntryItem`, `ErrorLogModGroup`, `ErrorLogKnockOnItem`, `ErrorLogOverriddenItem`, `ErrorLogReportResponse`.
2. **`stellaris_codex/api/routers/validate.py`:**
   - Update `_audit_baseline_locked(state, playset)` to resolve `(baseline_slot, baseline_source)` via `resolve_active_baseline(state.error_baseline_store, playset, state.paths.user_dir)` and pass `error_baseline=baseline_slot`, `error_baseline_source=baseline_source`, and `game_dir=state.paths.game_dir` to `audit_baseline(...)`.
   - Give the three new routes distinct function names (`validate_error_log`, `pin_error_log_baseline`, `clear_error_log_pin`) so OpenAPI `operationId`s stay unique.
   - Add `GET /api/validate/error-log` (`compare: Literal["auto", "last_run", "pinned", "all"] = Query(default="auto")`, `response_model=ErrorLogReportResponse`).
   - Add `POST /api/validate/error-log/pin`:
     - `403` if `state.read_only`.
     - `404` if `active_playset is None` or `user_dir is None` or `error.log` missing.
     - Parses current `error.log` via `state.error_log_cache`, stamps active playset's enabled mod IDs and `read_session_game_version`, saves via `state.error_baseline_store.save_pinned(...)`, returns `build_error_log_report_locked(state, compare="pinned")`.
     - Maps `ErrorBaselineSchemaError` -> HTTP `409`, `OSError` -> HTTP `500`.
   - Add `DELETE /api/validate/error-log/pin`:
     - `403` if `state.read_only`.
     - `404` if `active_playset is None`.
     - Calls `state.error_baseline_store.clear_pinned(ps.slug)`, returns `build_error_log_report_locked(state, compare="auto")`.
     - Maps `ErrorBaselineSchemaError` -> HTTP `409`, `OSError` -> HTTP `500`.

### Step 7: CLI `--validate` Integration (`stellaris_codex/cli.py`)

- In `_run_cli` (`--validate` branch around `cli.py:280-291`), resolve `(baseline_slot, baseline_source)` via `resolve_active_baseline(state.error_baseline_store, active_ps, state.paths.user_dir)` and pass `error_baseline=baseline_slot`, `error_baseline_source=baseline_source`, and `game_dir=state.paths.game_dir` to `audit_baseline(...)`.

### Step 8: Phase 2 Tests (`tests/test_error_log_diff.py`)

Add tests covering:
- `GET /api/validate/error-log`: `compare=auto` priority (`pinned` -> `last_run` -> `all`), explicit `404` when requested slot is missing, `log_available=False` (both missing log and `user_dir=None`), literal spec response keys, multi-mod absolute-path collision (no double-counting in `build_baseline_slot` / `diff_error_log_report`), and deterministic sort tiebreakers.
- `POST /api/validate/error-log/pin` & `DELETE /api/validate/error-log/pin`: happy path, `403` in `read_only=True`, `404` when `error.log` missing, `409` on newer `schema_version`, `500` on `OSError`.
- `GET /api/validate/baseline`: includes `error_log_summary`, promotes new-error mod card to `warning` with health-score delta, falls back to no baseline when `load_order_mismatch` is true.
- Automatic `last_run` capture:
  - `POST /api/playsets/{slug}/apply`: captures prior run's `error.log` under `last_applied.playset_slug`; double-Apply (`error.log.mtime < dlc_load.mtime`) does not overwrite; mismatched `dlc_load.json` skips capture; corrupt `dlc_load.json` does not abort Apply; same `(mtime_ns, size)` skips re-save.
  - `POST /api/launch`: running-process guard (`blocked_apply=True`) skips capture silently; `read_only=True` skips capture silently; succeeds and captures when idle (mocking `subprocess.Popen` / `os.startfile` / `webbrowser.open`).
  - `POST /api/saves/resume`: captures prior run before writing `dlc_load.json` (mocking `subprocess.Popen`).
  - Commit-time safety & non-blocking: changing `error.log`/`dlc_load.json` or flipping `blocked_apply` inside a patched `parse_error_log_cached` aborts commit without writing or mutating `state.error_log_cache`; verify `state._lock` is not held during parsing; verify `save_last_run` raising `OSError` / `ErrorBaselineSchemaError` never aborts Apply, Launch, or Resume (HTTP 200).
- `DELETE /api/playsets/{slug}`: deletes `.error_baselines/<slug>.json` before triage; if baseline delete raises `OSError`, recycle copy is removed and triage + playset JSON remain intact; if baseline delete succeeds and triage delete raises `OSError`, `recycled` is kept and detail mentions the recycle bin; successful delete copies `.error_baselines/<slug>.json` into the recycle bin.
- CLI `--validate`: runs against a real `CodexState(read_only=True)` with a seeded sidecar, asserts printed `WARNING engine_log_errors: New engine log errors in ...` and health score, and verifies `.error_baselines/` is untouched.
- Update `tests/test_api.py` (`expected_api_routes` 83 → 86) and `tests/test_cli.py` (`FakeState.error_baseline_store`).

### Step 9: Documentation Handoff

- `backups.py` `_README_TEMPLATE` is updated in Step 5.1. Full `README.md`, `ARCHITECTURE.md`, and `CHANGELOG.md` updates for the complete feature, plus the live smoke-check checklist on a copied user folder, are carried in Phase 3 alongside the UI so the public docs stay consistent with the shipped tab.

---

## Verification Commands

```bash
ruff check stellaris_codex tests
python -m pytest -q
```
