# Phase 2 Plan: Error-Log Path-Extraction Fixes, Pin Guards & Lock-Free Endpoints

**Spec:** `docs/specs/2027-01-01-power-menu-updates-and-followups-design.md` (§6.1–§6.4, §3, §7)  
**Phase:** 2 of 3 (`error-log-followups`)  
**Base HEAD:** Phase 1 committed (`ab65179` on `feat/power-menu-updates-and-followups`)  
**Goal:** Fix malformed `in file: " file: common/...` attribution and unquoted drive-letter spaced Windows paths, add running-process and staleness guards to `POST /api/validate/error-log/pin`, move cold `error.log` parsing outside `state._lock` on all error-log endpoints and `GET /api/validate/baseline` (plus baseline ignore/unignore; pre-existing `workspace.list_patches()` inside `_audit_baseline_locked` is out of scope for Phase 2), and skip duplicate pre-parse process checks on Apply/Resume.

---

## Step 1: Fix `_ERROR_LOG_FILE_RE` & Per-Marker Left-to-Right Path Extraction
- **File:** `stellaris_codex/validate/baseline.py`
  - Change `_ERROR_LOG_FILE_RE` (line 45) from:
    ```python
    _ERROR_LOG_FILE_RE = re.compile(r'\bfile:\s*(?:"([^"]+)"|([^\s,;]+))', re.IGNORECASE)
    ```
    to:
    ```python
    _ERROR_LOG_FILE_RE = re.compile(r'\bfile:\s*(?:"([^"]+)"|([^"\s,;]+))', re.IGNORECASE)
    ```
    This preserves the group 1 / group 2 contract for downstream library consumers while preventing an unclosed quote (`in file: " file: common/...`) from capturing a lone `"` as the file path.
  - Update `extract_error_log_path(line)` (lines 94–107) to iterate `_ERROR_LOG_FILE_RE.finditer(line)` and take the first match whose `(match.group(1) or match.group(2) or "").strip()` is non-empty (skipping a quoted group 1 that itself contains `file:` case-insensitively, so a stray opening quote spanning to a later `"` does not swallow the real `file:` marker); only if no `file:` marker yields a non-empty path, fall back to `_ERROR_LOG_BARE_PATH_RE.search(line)`.
  - Do **not** modify `parse_error_log_cached`'s signature.
- **File:** `stellaris_codex/validate/error_log.py`
  - Add a module-level regex `_FILE_MARKER_RE = re.compile(r"\bfile:\s*", re.IGNORECASE)` and a module-level spaced absolute Windows drive-letter regex anchored at the current marker start (`\G` equivalent via `pattern.match(text, marker_end)`):
    ```python
    _QUOTED_PATH_RE = re.compile(r'"([^"]+)"')
    _DRIVE_SPACED_PATH_RE = re.compile(
        rf'([a-zA-Z]:[\\/][^"\r\n]*?\.(?:{_BARE_EXTS}))(?=\s|$|[,:;])',
        re.IGNORECASE,
    )
    _UNQUOTED_PATH_RE = re.compile(r'([^"\s,;]+)')
    ```
    (Import `_BARE_EXTS` from `stellaris_codex.validate.baseline`.)
  - Update `extract_raw_path_and_line(text)` (lines 171–205) to evaluate `file:` markers **left-to-right per marker**:
    1. For each `marker` in `_FILE_MARKER_RE.finditer(text)`:
       - First try `_QUOTED_PATH_RE.match(text, marker.end())`; if matched, `group(1).strip()` is non-empty, and `"file:" not in group(1).lower()`, use it and set `end_pos = m.end()`.
       - Else try `_DRIVE_SPACED_PATH_RE.match(text, marker.end())`; if matched, `group(1).strip()` is non-empty, and `any(ch.isspace() for ch in group(1))` (so unquoted drive paths without spaces fall through to `_UNQUOTED_PATH_RE`, preserving existing suffixes and baseline hashes), use it and set `end_pos = m.end()`.
       - Else try `_UNQUOTED_PATH_RE.match(text, marker.end())`; if matched and `group(1).strip()` is non-empty, use it and set `end_pos = m.end()`.
       - Stop at the first marker that yields a non-empty path.
    2. If no `file:` marker yields a non-empty path, fall back to `_ERROR_LOG_BARE_PATH_RE.search(text)` with `used_bare = True`.
  - Unquoted UNC paths with spaces (e.g. `\\server\share\...`) are intentionally out of scope.
  - Because the spaced-path regex requires `[a-zA-Z]:[\\/]` at the marker start (and whitespace inside the match), multi-file `inline_script` lines such as `file: common/buildings/x.txt:701(inline_script) common/inline_scripts/.../toggled_code.txt` continue to capture `common/buildings/x.txt:701(inline_script)`.

## Step 2: Add `already_checked_idle` Seam to `capture_last_run_error_baseline`
- **File:** `stellaris_codex/api/error_log_capture.py`
  - Update signature:
    ```python
    def capture_last_run_error_baseline(
        state: CodexState,
        *,
        already_checked_idle: bool = False,
    ) -> str | None:
    ```
  - When `already_checked_idle` is `True`, skip the pre-parse `resolve_paradox_status_fn()().get("blocked_apply")` check (around line 191), while **always** keeping the post-parse commit-time TOCTOU re-check under `state._lock` (around line 206).
- **File:** `stellaris_codex/api/routers/playsets.py` (line 606)
  - Pass `already_checked_idle=True` from `apply_playset` (it checked `blocked_apply` on line 600).
- **File:** `stellaris_codex/api/routers/saves.py` (line 518)
  - Pass `already_checked_idle=True` from `resume_campaign` (it checked `blocked_apply` on line 512).
- **Leave** `post_launch` in `stellaris_codex/api/routers/system.py` (lines 119, 134) at default `False`.

## Step 3: Lock-Free `build_error_log_report` & `warm_error_log_cache` Helpers
- **File:** `stellaris_codex/api/error_log_capture.py`
  - Add a module-level `_parse_lock = threading.Lock()` used around cold `parse_error_log_cached` calls in `warm_error_log_cache` and `build_error_log_report` (not `state._lock`) so simultaneous Validate-tab loads serialize the parse instead of double-parsing the same log.
  - Add `warm_error_log_cache(state: CodexState) -> None`:
    1. Under `state._lock`: snapshot `user_dir = state.paths.user_dir` and `cache = state.error_log_cache`.
    2. Outside `state._lock`: if `user_dir is None`, return; compute `error_log_path = user_dir / "logs" / "error.log"`; if not `is_file()`, return; under `_parse_lock`, re-read `state.error_log_cache` briefly if helpful or run `parse_error_log_cached(error_log_path, cache=cache)` so concurrent callers hit the warm cache.
    3. Under `state._lock`: store `state.error_log_cache = out_cache`.
  - Replace `build_error_log_report_locked` (delete it once all three callers in `validate.py` move over) with `build_error_log_report(state: CodexState, *, compare: Literal["auto", "last_run", "pinned", "all"] = "auto") -> dict[str, Any]`:
    1. **Snapshot under `state._lock`:** `playset = state.get_active_playset()`, `user_dir = state.paths.user_dir`, `game_dir = state.paths.game_dir`, `world_index = state.world_index`, `descriptors = dict(state.descriptor_map)`, `compat_version = state._compat_version()`, `effective_gv = state.effective_game_version()`, `error_log_cache = state.error_log_cache`, `error_baseline_store = state.error_baseline_store`, `workspace = state.workspace`.
    2. **Compute outside `state._lock`:** handle `playset is None`, load baseline record, resolve `effective_compare` / `baseline_slot` (raising `HTTPException(404)` as before), handle missing `error.log`, run `parse_error_log_cached` (with the existing fallback retry when `not out_cache.raw_groups and relpath_counts`), `build_disk_roots`, `aggregate_with_disk_roots`, `classify_error_log_entries`, `workspace.list_patches()`, `compute_staleness_warnings`, `baseline_truncated` warning, `read_session_game_version`, and `diff_error_log_report`.
    3. **Commit under `state._lock`:** if `error.log` was parsed, set `state.error_log_cache = out_cache`.

## Step 4: Pin Guards & Lock-Free Routes in `validate.py` and `schemas.py`
- **File:** `stellaris_codex/api/schemas.py`
  - Add `PinErrorLogRequest(BaseModel)`: `force: bool = False`.
- **File:** `stellaris_codex/api/routers/validate.py`
  - Update imports: replace `build_error_log_report_locked` with `build_error_log_report`, `warm_error_log_cache`, `_stat_file_sig`, and `PinErrorLogRequest`.
  - **Pre-warm `error_log_cache` outside `state._lock`:**
    - Call `warm_error_log_cache(state)` before `with state._lock:` in:
      - `GET /api/validate/baseline` (line 105)
      - `POST /api/validate/ignore` (line 510, when `req.source == "baseline"`)
      - `POST /api/validate/unignore` (line 577, when `req.source == "baseline"`)
  - **`GET /api/validate/error-log` (line 125):** call `build_error_log_report(state, compare=compare)` directly without holding `state._lock`.
  - **`POST /api/validate/error-log/pin` (line 134):** accept optional `req: PinErrorLogRequest | None = None` (`force = bool(req.force) if req is not None else False`). Implement the 3-phase flow:
    1. **Snapshot under `state._lock`:**
       - Reject `state.read_only` (`403`).
       - `ps = state.get_active_playset()`; reject `None` (`404`).
       - `user_dir = state.paths.user_dir`; reject `None` (`404`).
       - Snapshot `slug = ps.slug`, `enabled_ids = _enabled_mod_ids(ps)`, `descriptors = dict(state.descriptor_map)`, `game_dir = state.paths.game_dir`, `error_log_cache = state.error_log_cache`, `effective_gv = state.effective_game_version()`, `fallback_gv`, `error_baseline_store = state.error_baseline_store`.
    2. **Validate & parse outside `state._lock`:**
       - **Hard block (`409`):** if `resolve_paradox_status_fn()().get("blocked_apply")` is `True`, raise `HTTPException(status_code=409, detail="Cannot pin error.log baseline while Stellaris or Paradox Launcher is running.")` — even if `force=True`.
       - Stat `error_log_path = user_dir / "logs" / "error.log"` (`err_sig = _stat_file_sig(error_log_path)`); if missing (`None` or not `is_file()`), raise `404`.
       - Stat `dlc_load_path = user_dir / "dlc_load.json"` (`dlc_sig = _stat_file_sig(dlc_load_path)`).
       - **Soft staleness guard (`409` unless `force=True`):** run `compute_staleness_warnings(user_dir, err_sig[2], ps, descriptors, None, ())` **before** parsing `error.log` (passing `patches=None` so `workspace.list_patches()` is never called here and avoiding a full parse when the soft block fires). Collect any warnings whose `code` is in `{"dlc_load_newer", "load_order_mismatch"}`. If non-empty and `not force`, return `JSONResponse(status_code=409, content={"detail": {"code": "stale_error_log", "reason": "<joined warning messages>", "warning_codes": [...]}})`.
       - Call `build_slot_from_log_file(...)` with snapshotted values.
    3. **Brief commit under `state._lock`:**
       - Re-verify `not state.read_only` (`403`).
       - Re-verify `not resolve_paradox_status_fn()().get("blocked_apply")` (`409`).
       - Re-verify `current_ps = state.get_active_playset()` is not `None`, `current_ps.slug == slug`, and `_enabled_mod_ids(current_ps) == enabled_ids`; else raise `HTTPException(status_code=409, detail="Active playset changed while pinning error.log baseline. Please retry.")`.
       - Re-stat `error_log_path` and `dlc_load_path`; if either signature changed from `(err_sig, dlc_sig)`, raise `HTTPException(status_code=409, detail="error.log or dlc_load.json changed while pinning. Please retry.")`.
       - Set `state.error_log_cache = new_cache` and call `state.error_baseline_store.save_pinned(slug, slot)` (preserving existing `PermissionError` -> `403`, `ErrorBaselineSchemaError` -> `409`, `OSError` -> `500` mapping).
    4. Return `build_error_log_report(state, compare="pinned")` outside `state._lock`.
  - **`DELETE /api/validate/error-log/pin` (line 180):** perform the `read_only` check, active playset check, and `clear_pinned` under `state._lock`, then release `state._lock` and return `build_error_log_report(state, compare="auto")`.

## Step 5: Tests & Verification (`tests/test_error_log_diff.py`, `tests/test_validate.py`)
Update existing tests:
- `tests/test_error_log_diff.py` lines 97–101: update asserted `_ERROR_LOG_FILE_RE.pattern` to `r'\bfile:\s*(?:"([^"]+)"|([^"\s,;]+))'` (keeping the test name).
- `tests/test_validate.py` lines 500–504: update asserted `_ERROR_LOG_FILE_RE.pattern` to `r'\bfile:\s*(?:"([^"]+)"|([^"\s,;]+))'` (keeping the test name).
- `tests/test_error_log_diff.py` (`test_error_log_api_compare_pin_and_errors`, lines 971–1083): stub `stellaris_codex.api.app.get_paradox_process_status` so the test is not machine-dependent when Stellaris or Paradox Launcher is running.

Add focused tests covering every Phase 2 requirement:
1. `in file: " file: common/scripted_effects/foo.txt` extracts `common/scripted_effects/foo.txt` in **both** `extract_error_log_path` (`baseline.py`) and `extract_raw_path_and_line` (`error_log.py`); empty/whitespace quoted `file: " "` skips to the next valid `file:` marker; and a stray opening quote followed by a later `"` after `file:` (e.g., `in file: " file: common/a.txt msg "foo"`) still extracts `common/a.txt`.
2. Unquoted absolute drive-letter spaced Windows path `file: C:/Program Files (x86)/Steam/steamapps/common/Stellaris/gfx/a.dds line: 12` extracts the full path and line number; an unquoted drive-letter path **without** spaces preserves its `:701(inline_script)` suffix.
3. Per-marker left-to-right priority: an entry with an earlier relative `file: common/a.txt` and a later spaced `file: C:/Program Files (x86)/b.dds` keeps `common/a.txt`.
4. Regression test: `file: common/buildings/x.txt:701(inline_script) common/inline_scripts/jobs/toggled_code.txt` still extracts `common/buildings/x.txt:701(inline_script)`.
5. Pre-fix baseline hash-resurface test: a baseline slot containing an entry hashed under the old bogus path `"` treats the newly attributed `common/...` entry as new until re-pinned.
6. `POST /api/validate/error-log/pin` returns `409` when `blocked_apply=True` even with `{"force": true}`.
7. `POST /api/validate/error-log/pin` returns `409` with `detail.code == "stale_error_log"` and `warning_codes` on `dlc_load_newer` and `load_order_mismatch` (without calling `workspace.list_patches()` or `build_slot_from_log_file()`), and returns `200` when `{"force": true}` is sent.
8. `POST /api/validate/error-log/pin` returns `409` when `error.log` or `dlc_load.json` changes mid-pin, when active playset `enabled_mod_ids` changes mid-pin, or when `blocked_apply` becomes `True` only at commit time (asserting nothing was saved).
9. `capture_last_run_error_baseline(state, already_checked_idle=True)` skips the pre-parse `blocked_apply` check while still calling it during commit under `state._lock`.
10. Lock-free verification: `GET /api/validate/error-log`, `POST /api/validate/error-log/pin`, and `DELETE /api/validate/error-log/pin` do not hold `state._lock` during `parse_error_log_cached` (assert `not state._lock.locked()` or acquire from a probe), and `GET /api/validate/baseline` pre-warms `state.error_log_cache` outside `state._lock`.

Docs handoff note: Phase 3 owns documenting Phase 2's user-facing changes in `CHANGELOG.md` and `README.md` (pin `409` while the game is running, stale-log `409` + `force` override, and the one-time re-pin note for entries previously stored under path `"`).

Run:
- `python -m pytest -q tests/test_error_log_diff.py tests/test_validate.py`
- `ruff check stellaris_codex tests`
- Full `python -m pytest -q` before advancing Phase 2.
