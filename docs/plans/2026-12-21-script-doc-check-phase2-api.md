# Phase 2 Plan: CodexState Epoch Caching & Validate REST Endpoints

**Date:** 2026-12-21
**Spec:** `docs/specs/2026-12-21-script-doc-check-design.md` (§4, §6)
**Scope:** Wire `ScriptDocReport` epoch caching into `CodexState`, expose `GET /api/validate/script-docs` and `POST /api/validate/script-docs/scan` in `stellaris_codex/api/routers/validate.py`, and add API integration tests in `tests/test_api.py`.

---

## Files Modified

1. **Modify** `stellaris_codex/api/state.py`
2. **Modify** `stellaris_codex/api/routers/validate.py`
3. **Modify** `tests/test_api.py`

*(Guardrails: `validate/baseline.py`, `patch/materializer.py`, and `index/rules.py` are not modified.)*

---

## Task 1: `CodexState` Epoch Caching (`stellaris_codex/api/state.py`)

1. Import `ScriptDocReport` from `stellaris_codex.validate.script_check`.
2. On `CodexState.__init__`:
   - `self.script_doc_report: ScriptDocReport | None = None`
   - `self._script_doc_epoch: int = 0`
3. Add helper method mirroring `invalidate_script_impact()`:
   ```python
   def invalidate_script_docs(self) -> None:
       self.script_doc_report = None
       self._script_doc_epoch += 1
   ```
4. Call `self.invalidate_script_docs()` inside `resolve_active()` right next to `self.invalidate_script_impact()`, after `world_index` is updated.

---

## Task 2: Validate REST Endpoints (`stellaris_codex/api/routers/validate.py`)

Import `read_game_version` from `stellaris_codex.env`, `analyze_playset_script_docs`, `make_unscanned_report` from `stellaris_codex.validate.script_check`, and `load_script_docs` from `stellaris_codex.validate.script_docs`.

Helper `_display_version_str(state: CodexState) -> str | None`:
- Converts `eff = state.effective_game_version()` (`GameVersionInfo | None`) into a `str | None` via `(eff.raw_version or eff.version or None) if eff is not None else None`.

1. **`GET /api/validate/script-docs` (`validate_script_docs_cached`):**
   - Under `state._lock`, snapshot `cached = state.script_doc_report`, `playset_slug = state.active_slug`, `game_dir = state.paths.game_dir`, `user_dir = state.paths.user_dir`, `display_version = _display_version_str(state)`, `fallback_installed = (state.paths.game_version.raw_version or state.paths.game_version.version or None) if state.paths.game_version else None`.
   - Outside `state._lock`, probe live disk status:
     - `vanilla_ok = game_dir is not None and game_dir.is_dir()`
     - `live_docs = load_script_docs(user_dir=user_dir, game_dir=game_dir)`
     - `docs_ok = live_docs is not None`
     - `docs_stale = bool(live_docs.is_stale) if live_docs is not None else False`
     - `docs_source = live_docs.source_label if live_docs is not None else None`
     - `live_ver = read_game_version(game_dir) if vanilla_ok and game_dir is not None else None`
     - `installed_version = (live_ver.raw_version or live_ver.version or None) if live_ver is not None else fallback_installed`
   - If `cached is not None`: return `asdict(cached)` with `docs_available`, `docs_stale`, `docs_source`, `vanilla_available`, and `installed_game_version` updated to the live values.
   - Otherwise: return `asdict(make_unscanned_report(...))` so GET and POST share one identical `ScriptDocReport` response schema.

2. **`POST /api/validate/script-docs/scan` (`validate_script_docs_scan`):**
   - Under `state._lock`, snapshot `scan_epoch = state._script_doc_epoch`, `world_index = state.world_index`, `playset_slug = state.active_slug`, `game_dir = state.paths.game_dir`, `user_dir = state.paths.user_dir`, `cache_dir = state.cache_dir`, `read_only = state.read_only`, `display_version = _display_version_str(state)`.
   - Run `analyze_playset_script_docs(..., installed_game_version=None)` **outside `state._lock`** so `launcher-settings.json` is read fresh from `game_dir` at scan time.
   - Under `state._lock`, if `state._script_doc_epoch == scan_epoch`: set `state.script_doc_report = report if report.scanned else None`.
   - Return `asdict(report)` (HTTP 200 even when `vanilla_available=False` or `docs_available=False`, with `scanned=False`).

---

## Task 3: API Integration Tests (`tests/test_api.py`)

1. Update `test_api_route_table_order_and_operation_ids` for the +2 new routes (`GET /api/validate/script-docs`, `POST /api/validate/script-docs/scan`) and +2 unique `operationId`s.
2. Add `test_validate_script_docs_scan_cache_live_stale_and_invalidation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch)`:
   - Before scan: `GET /api/validate/script-docs` returns full `ScriptDocReport` shape with `scanned=False`, `docs_available=False`, `vanilla_available=True`, and `isinstance(body["game_version"], str)`.
   - Add `effects.log`/`triggers.log` + `stellaris.exe` with explicit `os.utime` (`effects.log` 1000, `stellaris.exe` 2000) -> `GET` reflects `docs_available=True`, `docs_stale=True`.
   - `POST /api/validate/script-docs/scan` returns `scanned=True`, `docs_stale=True`, `isinstance(body["game_version"], str)`, exact key-set parity with unscanned GET, expected finding for an active mod with an unknown effect, and creates a `script-doc-context-*.json` cache file.
   - Refresh `effects.log` mtime via `os.utime(..., (3000, 3000))` -> `GET` returns cached findings with exact key-set parity and live `docs_stale=False`.
   - **Read-only positive/negative check:** set `app.state.codex.read_only = True`, invalidate script docs, remove existing cache files, rescan -> assert `scanned=True` and no new `script-doc-context-*.json` cache file is written.
   - **Mid-scan epoch change:** monkeypatch `validate_router.analyze_playset_script_docs` to call `app.state.codex.resolve_active()` before returning -> assert POST returns `scanned=True`, and the following GET returns `scanned=False` (not cached).
   - Switch/modify active playset -> `resolve_active()` invalidates cache so `GET` returns `scanned=False`.
3. Add `test_validate_script_docs_missing_game_and_user_dir(tmp_path: Path)`:
   - Construct `create_app(paths=StellarisPaths(game_dir=None, user_dir=None, workshop_dir=None, appworkshop_acf=None), data_root=tmp_path / "data")`.
   - Both `GET /api/validate/script-docs` and `POST /api/validate/script-docs/scan` return HTTP 200 with `scanned=False`, `vanilla_available=False`, `docs_available=False` (no 500).

---

## Verification Commands

```bash
ruff check stellaris_codex tests
pytest tests/test_api.py -k "script_docs or route_table" -v
pytest -q
```
