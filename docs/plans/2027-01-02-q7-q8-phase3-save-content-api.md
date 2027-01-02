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
  - `404` if the requested `.sav` file does not exist or is deleted mid-request (including when `read_save_meta()` returns `None` and `not sav_path.is_file()`).
  - `422` for bad zip, corrupt deflate payload, missing/empty `gamestate`, invalid `meta`, or uncompressed `gamestate` exceeding `MAX_GAMESTATE_BYTES` (never cached).
  - `user_dir is None` → HTTP 200 with `selected_save: null`, `selection_reason: "none"`, `available_saves: []`, `mods: []`, `caveat`, and a warning.
  - `503` while indexing is inherited from the app readiness gate.
- Apply `registry_id` filtering strictly after full playset ownership attribution; append a `warnings` entry when `registry_id` matches no enabled non-patch layer.
- Never run `web/` lint/test/build concurrently with `pytest`.
- Phase 4's real-save per-category smoke check runs `extract_save_tokens()` and `compute_playset_save_usage()` directly against a copied user folder via `python -c`.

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
  2. `test_content_usage_nested_payload_dlc_exclusion_and_single_dlc_scan`: With two non-patch mods sharing an ID, an enabled `mod/codex_patch_*.mod` redefining it, a ship size, and a DLC civic under `<game_dir>/dlc/<pack>/common/governments/civics/`:
     - Assert full nested JSON (`primary_categories`, `shared_categories[].matches[].also_defined_by`, `also_in_patches`, `ship_design_categories`, DLC civic excluded).
     - Assert `registry_id` view returns the exact same counts and nested fields for that mod as the full playset view.
     - Spy on `collect_dlc_vanilla_ids` (in `stellaris_codex.api.state`) and assert called exactly once across two requests.
  3. `test_content_usage_explicit_save_and_unmatched_registry_id_warning`: Request a listed save explicitly with both `campaign_dir` and `save_filename` → assert `selection_reason == "explicit"`, `selected_save` fields, and `available_saves[].linked_to_playset` flags; request an unknown/disabled/patch `registry_id` → `200`, `mods == []`, `caveat`, and a warning stating the mod is not enabled or not a non-patch mod.
  4. `test_content_usage_disabled_save_mods_warning`: When `selected_save.mod_names` contains a mod not enabled in the active playset, `warnings` reports the disabled mod count.
  5. `test_content_usage_no_saves_and_unset_user_dir`: Empty `save games/` returns `200`, `selected_save=None`, `selection_reason="none"`, `available_saves=[]`, `mods=[]`, and `caveat`; `user_dir=None` returns the same empty shape with a warning.
  6. `test_content_usage_error_codes`:
     - Lone `campaign_dir` or lone `save_filename` → `400`.
     - `campaign_dir="../x"` **with** `save_filename="a.sav"` → `400`.
     - Missing explicit save file (and `read_save_meta()` returning `None` after file deletion) → `404`.
     - Corrupt zip (requested explicitly), missing `gamestate`, empty `gamestate`, and oversized `gamestate` (via `monkeypatch.setitem(SaveTokenCache.get_or_scan.__kwdefaults__, "max_bytes", 100)`) → `422` and `len(state.save_token_cache) == 0`.
  7. `test_content_usage_does_not_hold_state_lock`:
     - Monkeypatch `extract_save_tokens` (in `stellaris_codex.playsets.save_content`), `scan_recent_campaigns` (in `stellaris_codex.api.routers.saves`), and `collect_dlc_vanilla_ids` (in `stellaris_codex.api.state`) to each spawn a second `threading.Thread` that calls `acquired = state._lock.acquire(blocking=False)`, releases if acquired, appends `acquired` to a list, joins, and asserts `results == [True]` **on the test thread** after the response.

- [ ] **Step 2: Run tests to verify failure**
  - Run: `python -m pytest tests/test_save_content_api.py -v`
  - Expected: FAIL (`404 Not Found`).

- [ ] **Step 3: Implement**
  - In `stellaris_codex/api/state.py`: initialize `self.save_token_cache = SaveTokenCache(max_entries=4)` and `self._dlc_vanilla_ids_cache: tuple[Path | None, dict[str, frozenset[str]], list[str]] | None = None`. Add lock-free `get_dlc_vanilla_ids_for(self, game_dir: Path | None)` that caches by `game_dir` (storing the tuple atomically on miss, computing outside `self._lock`).
  - In `stellaris_codex/api/schemas.py`: add the 5 Pydantic response models matching the response shape above.
  - In `stellaris_codex/api/routers/saves.py`: add `@router.get("/api/saves/content-usage", response_model=SaveContentUsageResponse)`:
    - Reject lone `campaign_dir` / `save_filename` immediately with `400`.
    - Briefly acquire `state._lock` to snapshot `user_dir`, `game_dir`, `active_playset`, `playsets`, `world_index`, `descriptors`, `compat_version`, `frozen_root`, `campaign_records` (via `state.campaign_store.load()`), and `save_token_cache` reference.
    - Release `state._lock` for all remaining work.
    - If `user_dir is None`, return empty response with `SAVE_CONTENT_CAVEAT` and warning.
    - Start `warnings = list(records_data.warnings)`.
    - Call `scan_recent_campaigns(user_dir, limit=25)`; `warnings.extend(scan_warnings)`.
    - Call `select_default_save(...)` to get default save, `selection_reason`, and `linked_map`.
    - Build `available_saves` from `metas` using `linked_map.get((m.campaign_dir, m.save_filename), False)`.
    - If explicit `campaign_dir` & `save_filename` provided: validate via `validate_save_path()` (`400` on `ValueError`), check `sav_path.is_file()` (`404`), call `read_save_meta()` (if `None`, return `404` if `not sav_path.is_file()` else `422`), set `selection_reason="explicit"`, and compute `selected_linked = linked_map.get((campaign_dir, save_filename), False)`.
    - Else if default save selected: build `sav_path = user_dir / "save games" / selected_meta.campaign_dir / selected_meta.save_filename` (do NOT run `validate_save_path()` on scanner-returned names).
    - If no save selected: return empty `mods=[]`, `available_saves`, `caveat`, `warnings`.
    - Call `save_token_cache.get_or_scan(sav_path)` (map `FileNotFoundError` → `404`, `ValueError` → `422`).
    - Call `state.get_dlc_vanilla_ids_for(game_dir)` (outside `state._lock`), extend `warnings` with any DLC warnings.
    - Derive `enabled_mod_names` from `active_playset`'s enabled items via the descriptor snapshot, call `find_disabled_save_mods(selected_meta.mod_names, enabled_mod_names)`, and append a warning when non-empty.
    - Call `compute_playset_save_usage(..., dlc_vanilla_ids=dlc_ids, compat_version=compat_version, registry_id_filter=registry_id)`.
    - If `registry_id` is non-empty and `usage` is empty, append a `warnings` entry noting that the requested mod is not enabled or not a non-patch mod.
    - Convert dataclasses explicitly into `SaveContentUsageResponse` and return.

- [ ] **Step 4: Run full project test suite & lint**
  - Run: `python -m pytest -q && ruff check stellaris_codex tests`
  - Expected: All tests PASS, ruff clean.

- [ ] **Step 5: Commit**
  - `git add stellaris_codex/api/state.py stellaris_codex/api/schemas.py stellaris_codex/api/routers/saves.py tests/test_save_content_api.py`
  - `git commit -m "feat(q8): add lock-free GET /api/saves/content-usage endpoint"`
