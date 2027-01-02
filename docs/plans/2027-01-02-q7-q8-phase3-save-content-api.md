# Q7 + Q8 Phase 3 Implementation Plan: Lock-Free `GET /api/saves/content-usage` API

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans or superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Wire `SaveTokenCache` and per-session DLC vanilla ID caching onto `CodexState`, define Pydantic response models in `stellaris_codex/api/schemas.py`, and expose the strictly read-only, lock-free `GET /api/saves/content-usage` endpoint in `stellaris_codex/api/routers/saves.py` with complete error handling and a second-thread `RLock` discipline test.

**Architecture:** Snapshot `user_dir`, `game_dir`, `active_playset`, `playsets`, `world_index`, `descriptors`, `compat_version`, `frozen_root`, and `campaign_records` briefly under `state._lock`, then release `state._lock` before scanning DLC folders (cached once per `game_dir` on `CodexState`), calling `scan_recent_campaigns(user_dir, limit=25)`, selecting or validating the target save, streaming `gamestate` via `state.save_token_cache.get_or_scan(sav_path)`, and running `compute_playset_save_usage()`.

**Tech Stack:** Python 3.11+, FastAPI, Pydantic, pytest, ruff.

**Spec:** `docs/specs/2027-01-02-playset-warnings-and-save-content-check-design.md`

## Global Constraints

- Work on branch `feat/playset-warnings-and-save-content-check`; never commit or push to `main`.
- Python 3.11+ compatible.
- Never hold `state._lock` during DLC folder scanning, `scan_recent_campaigns()`, `extract_save_tokens()`, or `SaveTokenCache.get_or_scan()`.
- Error codes:
  - `400` if only one of `campaign_dir` / `save_filename` is supplied or `validate_save_path()` fails.
  - `404` if the requested `.sav` file does not exist or is deleted mid-request.
  - `422` for bad zip, corrupt deflate payload, missing/empty `gamestate`, or uncompressed `gamestate` exceeding `MAX_GAMESTATE_BYTES` (never cached).
  - `user_dir is None` → HTTP 200 with `selected_save: null`, `selection_reason: "none"`, `available_saves: []`, `mods: []`, `caveat`, and a warning.
  - `503` while indexing is inherited from the app readiness gate.
- Apply `registry_id` filtering strictly after full playset ownership attribution.
- Never run `web/` lint/test/build concurrently with `pytest`.
- The real-save per-category smoke check is a Phase 4 deliverable.

---

### Task 1: `CodexState` caches, Pydantic schemas & `GET /api/saves/content-usage`

**Files:**
- Modify: `stellaris_codex/api/state.py` (add `self.save_token_cache = SaveTokenCache(max_entries=4)` and `self._dlc_vanilla_ids_cache: tuple[Path | None, dict[str, frozenset[str]], list[str]] | None = None` + `get_dlc_vanilla_ids_for(game_dir)` helper called outside `state._lock`)
- Modify: `stellaris_codex/api/schemas.py` (add `SaveContentMatchItem`, `SaveContentCategoryGroup`, `SaveContentModResult`, `SaveContentAvailableSave`, `SaveContentUsageResponse`)
- Modify: `stellaris_codex/api/routers/saves.py` (add `@router.get("/api/saves/content-usage", response_model=SaveContentUsageResponse)`)
- Test: `tests/test_save_content_api.py`

**Interfaces:**
- Consumes from `stellaris_codex/playsets/save_content.py`: `SAVE_CONTENT_CAVEAT`, `SaveTokenCache`, `collect_dlc_vanilla_ids`, `compute_playset_save_usage`, `find_disabled_save_mods`, `select_default_save`.
- Consumes from `stellaris_codex/playsets/saves.py`: `read_save_meta`, `scan_recent_campaigns`, `validate_save_path`.
- Produces: `GET /api/saves/content-usage?campaign_dir=...&save_filename=...&registry_id=...` returning `SaveContentUsageResponse`:
  - `available_saves`: `list[SaveContentAvailableSave]` (`campaign_dir`, `save_filename`, `empire_name`, `in_game_date`, `game_version`, `mtime_epoch`, `linked_to_playset`)
  - `selected_save`: `SaveContentAvailableSave | None`
  - `selection_reason`: `Literal["linked_campaign", "most_recent", "explicit", "none"]`
  - `cache_hit`: `bool`, `token_count`: `int`, `scan_ms`: `int`
  - `caveat`: `str` (`SAVE_CONTENT_CAVEAT`)
  - `mods`: `list[SaveContentModResult]` (`registry_id`, `name`, `primary_match_count`, `shared_match_count`, `ship_design_match_count`, `primary_categories`, `shared_categories`, `ship_design_categories`, `checked_id_count`, `unchecked_id_count`)
  - `warnings`: `list[str]`

- [ ] **Step 1: Write failing API tests in `tests/test_save_content_api.py`**
  1. `test_content_usage_default_linked_save_and_cache_reuse`: Default picks linked campaign save (via `resolve_campaign_match()`); changing playset order/enabled mods and re-calling returns `cache_hit=True` for the same save.
  2. `test_content_usage_registry_id_filter_parity_and_unknown_id`: Filtering by a valid enabled non-patch `registry_id` returns the exact same counts as the full playset view (including when IDs are shared with another mod); unknown, disabled, or Codex-patch `registry_id` returns `200` with `mods: []` and `caveat`.
  3. `test_content_usage_disabled_save_mods_warning`: When `selected_save.mod_names` contains a mod not enabled in the active playset, `warnings` reports the disabled mod count.
  4. `test_content_usage_no_saves_and_unset_user_dir`: Empty `save games/` returns `200`, `selected_save=None`, `selection_reason="none"`, `available_saves=[]`, `mods=[]`, and `caveat`; `user_dir=None` returns the same empty shape with a warning.
  5. `test_content_usage_error_codes`: Lone `campaign_dir` or lone `save_filename` → `400`; `campaign_dir="../x"` → `400`; missing save file → `404`; corrupt zip / missing `gamestate` / empty `gamestate` / oversized `gamestate` → `422` and `len(state.save_token_cache) == 0`.
  6. `test_content_usage_does_not_hold_state_lock_during_scan`: Monkeypatch `stellaris_codex.playsets.save_content.extract_save_tokens` to spawn a second `threading.Thread` that asserts `state._lock.acquire(blocking=False)` succeeds (and releases it immediately) during the scan! (Because `state._lock` is a re-entrant `threading.RLock`, checking on the same thread would never fail.)

- [ ] **Step 2: Run tests to verify failure**
  - Run: `python -m pytest tests/test_save_content_api.py -v`
  - Expected: FAIL (`404 Not Found`).

- [ ] **Step 3: Implement**
  - In `stellaris_codex/api/state.py`: initialize `self.save_token_cache = SaveTokenCache(max_entries=4)` and `self._dlc_vanilla_ids_cache: tuple[Path | None, dict[str, frozenset[str]], list[str]] | None = None`. Add lock-free `get_dlc_vanilla_ids_for(self, game_dir: Path | None)` that caches by `game_dir` (storing the tuple atomically on miss, computing outside `self._lock`).
  - In `stellaris_codex/api/schemas.py`: add the 5 Pydantic response models matching the response shape above.
  - In `stellaris_codex/api/routers/saves.py`: add `@router.get("/api/saves/content-usage", response_model=SaveContentUsageResponse)`:
    - Reject lone `campaign_dir` / `save_filename` immediately with `400`.
    - Briefly acquire `state._lock` to snapshot `user_dir`, `game_dir`, `active_playset_slug`, `playsets`, `world_index`, `descriptors`, `compat_version`, `frozen_root`, `campaign_records`, and `save_token_cache` reference.
    - Release `state._lock` for all remaining work.
    - If `user_dir is None`, return empty response with `SAVE_CONTENT_CAVEAT` and warning.
    - Call `scan_recent_campaigns(user_dir, limit=25)`.
    - Call `select_default_save(...)` to get default save, `selection_reason`, and `linked_map`.
    - If explicit `campaign_dir` & `save_filename` provided: validate via `validate_save_path()` (`400` on `ValueError`), check existence (`404`), call `read_save_meta()` (`422` if unreadable/invalid meta), set `selection_reason="explicit"`.
    - If no save selected: return empty `mods=[]`, `available_saves`, `caveat`, `warnings`.
    - Call `save_token_cache.get_or_scan(sav_path)` (map `FileNotFoundError` → `404`, `ValueError` → `422`).
    - Call `state.get_dlc_vanilla_ids_for(game_dir)` (outside `state._lock`), append any DLC warnings.
    - Call `find_disabled_save_mods(selected_meta.mod_names, enabled_mod_names)` and append a warning when non-empty.
    - Call `compute_playset_save_usage(..., dlc_vanilla_ids=dlc_ids, compat_version=compat_version, registry_id_filter=registry_id)` and serialize to `SaveContentUsageResponse`.

- [ ] **Step 4: Run full project test suite & lint**
  - Run: `python -m pytest -q && ruff check stellaris_codex tests`
  - Expected: All tests PASS, ruff clean.

- [ ] **Step 5: Commit**
  - `git add stellaris_codex/api/state.py stellaris_codex/api/schemas.py stellaris_codex/api/routers/saves.py tests/test_save_content_api.py`
  - `git commit -m "feat(q8): add lock-free GET /api/saves/content-usage endpoint"`
