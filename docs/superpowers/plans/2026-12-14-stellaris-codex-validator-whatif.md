# Stellaris Codex (Sub-project 3: Validator, Health Audit & What-If Sandbox) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a strictly read-only **Baseline Health Audit**, on-demand cached **Disabled-Mod Triage Scorecard**, **What-If Simulator** (using the real `resolve_world_index` engine), `--validate [--strict]` CLI mode, and **ValidateView** React UI.

**Architecture:** `stellaris_codex/validate/` provides four focused modules: `rules.py` (shared dataclasses, normalized dependency matcher, `version_detail` & Steam confirmation signals), `baseline.py` (18 audit checks including cached `logs/error.log` mod attribution & `?mode=ro` SQLite check), `candidates.py` (lock-free manifest building with PID/thread-safe cache writes + O(1) gameplay vs. asset intersection scoring), and `whatif.py` (clones enabled order in memory, runs `resolve_world_index` + `audit_baseline(..., include_error_log=False)`, and diffs conflicts + findings).

**Tech Stack:** Python 3.11+, `fastapi>=0.115`, `uvicorn>=0.30`, `httpx>=0.27`, `pytest>=8.0`; Node 20+, Vite, React, TypeScript, Tailwind CSS.

**Spec:** `docs/superpowers/specs/2026-12-14-stellaris-codex-validator-whatif-design.md`

## Global Constraints

- Strictly read-only across `audit_baseline`, `scan_candidates`, `simulate_whatif`, and `--validate` (never mutate `PlaysetStore`, `state.world_index`, `codex_patches/`, or Paradox files; `Apply Simulation to Playset` in UI is an explicit user action via `PUT /api/playsets/{slug}`).
- `.mod` `dependencies` are optional load-order hints per Stellaris Wiki (*"if they exist"*): `missing_dependency`, `dependency_name_mismatch`, and `disabled_dependency` are `info` (never `error` or `Blocked`), while `late_dependency` is `warning`.
- Open `launcher-v2.sqlite` read-only (`file:<path>?mode=ro`, `uri=True`) during audit with graceful fallback if missing/locked.
- `cache.py` `_save_manifest` uses a PID/thread-unique temp filename (`f"{cache_file.stem}.{os.getpid()}.{threading.get_ident()}.tmp"`), and candidate manifest building runs outside `state._lock`.
- `CandidatesReport` cache is invalidated on `reindex()`, playset save, playset activation, and `POST /api/steam/refresh`.

## Review Focus

1. **Optional `.mod` `dependencies` normalization:** Strip trailing version/bracket tags (`4.6`, `(4.5)`, `[4.4+]`) and match with Jaccard `>= 0.65` (`dependency_name_mismatch` `info`), never flooring `health_score` or marking `Blocked`. *(Pinned in Task 1 & Task 2: `test_dependency_normalization_and_optional_semantics`)*
2. **`vanilla_wins_fios` precision:** Only emit `vanilla_wins_fios` for `c.scope == "vanilla_wins" and c.rule == "FIOS"`, never for `LOCA_ORDINARY` or `LIOS`. *(Pinned in Task 2: `test_vanilla_wins_fios_excludes_loca_and_lios`)*
3. **`error.log` caching, benign filtering, and What-If isolation:** Cache `error.log` by `(size, mtime_ns)`, filter `game_singleobjectdatabase.h:170` (`Object with key: ... already exists, using the one at`), parse quoted `file: "..."` paths, and skip via `include_error_log=False` in `simulate_whatif`. *(Pinned in Task 2 & Task 3: `test_error_log_cache_benign_filter_and_whatif_isolation`)*
4. **Metadata exclusion, gameplay vs `asset_conflicts`, and `cache.py` temp safety:** Ignore `thumbnail.png`, `descriptor.mod`, `.idea/`, `.cwtools/`, `readme*`; separate gameplay collisions (`common/`, `events/`, `interface/`, `localisation/replace/`) from `asset_conflicts` (`gfx/`, `sound/`, `music/`, `flags/`, `map/`, `prescripted_countries/`, `localisation/english/`); verify `_save_manifest` uses PID/thread-unique temp files. *(Pinned in Task 1 & Task 3: `test_cache_unique_tmp_and_candidate_metadata_separation`)*
5. **Strict What-If read-only guarantee, Steam `result == 9` persistence, & cache invalidation:** Verify `simulate_whatif` never mutates `PlaysetStore` or `state.world_index`, `steam_api.py` persists `result`, and `POST /api/steam/refresh` invalidates cached `CandidatesReport`. *(Pinned in Task 1, Task 3, & Task 4)*

---

## File Structure

- Backend:
  - `stellaris_codex/index/cache.py` (modify: PID/thread-unique `.tmp` in `_save_manifest`)
  - `stellaris_codex/playsets/steam_api.py` (modify: persist `"result"` in `steam_meta.json`)
  - `stellaris_codex/validate/__init__.py`
  - `stellaris_codex/validate/rules.py` (`Severity`, `RiskTier`, `AuditFinding`, `VersionSignal`, `analyze_version_signals`, `match_dependency_name`, `is_ignored_metadata_path`, `is_gameplay_path`, `is_asset_path`)
  - `stellaris_codex/validate/baseline.py` (`BaselineReport`, `ErrorLogCache`, `audit_baseline`)
  - `stellaris_codex/validate/candidates.py` (`CandidateScore`, `CandidatesReport`, `scan_candidates`)
  - `stellaris_codex/validate/whatif.py` (`WhatIfAddMod`, `WhatIfReorder`, `WhatIfRequest`, `WhatIfReport`, `simulate_whatif`)
  - `stellaris_codex/api/app.py` (modify: `/api/validate/*` routes + `CandidatesReport` cache invalidation)
  - `stellaris_codex/cli.py` (modify: `--validate` & `--strict`)
- Frontend & Docs:
  - `web/src/api/types.ts`, `web/src/api/client.ts`, `web/src/App.tsx` (modify)
  - `web/src/views/ValidateView.tsx` (new: Baseline Health, Disabled-Mod Triage, What-If Sandbox sub-tabs)
  - `stellaris_codex/static/` (rebuilt production bundle)
  - `README.md` (modify: document Sub-project 3 Validator & What-If)
- Tests:
  - `tests/test_steam_api.py` (extend for `result == 9`)
  - `tests/test_validate.py` (new: rules, baseline, error.log, candidates, what-if)
  - `tests/test_api.py` (extend for `/api/validate/*` & `--validate [--strict]`)

---

### Task 1: Cache Temp-File Safety, Steam `result` Persistence & `validate/rules.py`

**Files:**
- Modify: `stellaris_codex/index/cache.py`, `stellaris_codex/playsets/steam_api.py`
- Create: `stellaris_codex/validate/__init__.py`, `stellaris_codex/validate/rules.py`
- Test: `tests/test_steam_api.py`, `tests/test_validate.py`

**Interfaces:**
- Consumes: `ModDescriptor`, `GameVersionInfo`, `classify_supported_version`
- Produces (`stellaris_codex.validate.rules`):
  - `Severity`, `RiskTier`, `AuditFinding`, `VersionSignal`
  - `extract_game_codename(game_version: GameVersionInfo | None) -> str | None`
  - `classify_version_detail(supported_version: str | None, compat_version: str | None) -> Literal["major_older", "minor_older", "compatible", "newer", "invalid", "unknown"]`
  - `analyze_version_signals(desc: ModDescriptor, game_version: GameVersionInfo | None, steam_entry: dict | None) -> VersionSignal`
  - `match_dependency_name(dep_name: str, installed_names: dict[str, list[str]]) -> tuple[Literal["exact", "normalized", "jaccard", "missing"], list[str]]`
  - `is_ignored_metadata_path(relpath: str) -> bool`, `is_gameplay_path(relpath: str) -> bool`, `is_asset_path(relpath: str) -> bool`

- [ ] **Step 1: Write failing tests in `tests/test_steam_api.py` and `tests/test_validate.py`**
  - Verify `steam_api.fetch_published_file_details` persists `"result": 9` in `steam_meta.json`.
  - Verify `_save_manifest` uses PID/thread-unique temp naming (no shared `.json.tmp` collision) and `analyze_version_signals` flags `3.4.5` as NOT confirming `4.5`, flags `[OBSOLETE]` title / `"this mod is abandoned"` as `author_warning`, and skips `"broken down into 9 origins"`.
  - Verify `match_dependency_name` matches `"Ethics and Civics Classic 4.6"` -> `"Ethics and Civics Classic"` (`normalized` / `jaccard`).
- [ ] **Step 2: Run `pytest tests/test_steam_api.py tests/test_validate.py -v` to confirm failure**
- [ ] **Step 3: Implement updates in `cache.py`, `steam_api.py`, `validate/__init__.py`, `validate/rules.py`**
- [ ] **Step 4: Run `pytest tests/test_steam_api.py tests/test_validate.py -v` -> PASS, then commit (`feat(validate): add validate rules, steam result tracking, and thread-safe cache writes`).**

---

### Task 2: Baseline Health Audit & Cached `error.log` Attribution (`baseline.py`)

**Files:**
- Create: `stellaris_codex/validate/baseline.py`
- Test: `tests/test_validate.py`

**Interfaces:**
- Consumes: `Playset`, `WorldIndex`, `ModDescriptor`, `PatchWorkspace`, `GameVersionInfo`, `AuditFinding`, `analyze_version_signals`, `match_dependency_name`
- Produces (`stellaris_codex.validate.baseline`):
  - `ErrorLogCache` dataclass / helper (`parse_error_log_cached(error_log_path: Path, active_files: dict[str, int], layer_names: dict[int, str], cache: ErrorLogCache | None = None) -> tuple[dict[str, int], float | None, ErrorLogCache]`)
  - `BaselineReport` dataclass (`summary`, `counts_by_code`, `findings`, `error_log_mtime`)
  - `audit_baseline(playset: Playset | None, world_index: WorldIndex, descriptors: dict[str, ModDescriptor], steam_items: dict[str, dict], game_version: GameVersionInfo | None, user_dir: Path | None, patch_workspace: PatchWorkspace | None = None, include_error_log: bool = True, error_log_cache: ErrorLogCache | None = None) -> tuple[BaselineReport, ErrorLogCache | None]`

- [ ] **Step 1: Add failing tests in `tests/test_validate.py`**
  - `test_dependency_normalization_and_optional_semantics`: `missing_dependency` and `disabled_dependency` are `info` (never `error`), `dependency_name_mismatch` is `info`, `late_dependency` is `warning`.
  - `test_vanilla_wins_fios_excludes_loca_and_lios`: `LOCA_ORDINARY` / `LIOS` `vanilla_wins` do NOT trigger `vanilla_wins_fios`; `FIOS` `vanilla_wins` DOES.
  - `test_error_log_cache_and_benign_filtering`: filters `game_singleobjectdatabase.h:170` (`Object with key: ... already exists, using the one at`), parses quoted `file: "..."` paths, attributes to active mods, and hits cache on unchanged `(size, mtime_ns)`.
  - `test_baseline_remaining_checks_and_ro_sqlite`: `dead_mod`, `replace_path_clobber`, `duplicate_workshop_id`, `duplicate_mod_name`, `major_older` / `minor_older` / `version_invalid` / `version_newer`, `workshop_delisted`, `patch_needs_deploy`, `patch_not_in_playset`, `unregistered_local_mod` (via `?mode=ro` SQLite), and bounded `health_score`.
- [ ] **Step 2: Run `pytest tests/test_validate.py -v` to confirm failure**
- [ ] **Step 3: Implement `stellaris_codex/validate/baseline.py`**
- [ ] **Step 4: Run `pytest tests/test_validate.py -v` -> PASS, then commit (`feat(validate): add baseline health audit and cached error.log attribution`).**

---

### Task 3: Disabled-Mod Triage Scorecard (`candidates.py`) & Read-Only What-If Engine (`whatif.py`)

**Files:**
- Create: `stellaris_codex/validate/candidates.py`, `stellaris_codex/validate/whatif.py`
- Test: `tests/test_validate.py`

**Interfaces:**
- Consumes: `WorldIndex`, `LayerManifest`, `build_or_load_layer_manifest`, `resolve_world_index`, `audit_baseline`, `Playset`, `ModDescriptor`, `analyze_version_signals`, `match_dependency_name`, `is_ignored_metadata_path`, `is_gameplay_path`, `is_asset_path`
- Produces:
  - `stellaris_codex.validate.candidates`: `CandidateScore`, `CandidatesReport`, `scan_candidates(...) -> CandidatesReport`
  - `stellaris_codex.validate.whatif`: `WhatIfAddMod`, `WhatIfReorder`, `WhatIfRequest`, `WhatIfReport`, `simulate_whatif(...) -> WhatIfReport`

- [ ] **Step 1: Add failing tests in `tests/test_validate.py`**
  - `test_candidate_metadata_separation_and_risk_tiers`: `thumbnail.png` ignored; `gfx/`-only collision -> `Caution` (`asset_conflicts > 0`); `common/buildings/` collision -> `Conflict`; `3.14` on `4.5` -> `Blocked`; missing optional dep -> NOT `Blocked`; `MERGE`/`DUPL` excluded from destructive counts; cached Steam `confirmed_for_game` / `author_warning` / `steam_delisted` surfaced; sorted by `(tier_rank, -(mod_object_conflicts + mod_file_conflicts), -asset_conflicts, name)`.
  - `test_whatif_read_only_deltas_and_error_log_isolation`: add mod (`top` / `bottom` / `index`), disable mod, reorder mod; verify `new_conflicts`, `resolved_conflicts`, `winner_changed`, `audit_delta` (`include_error_log=False`), and assert active `Playset` & `WorldIndex` are untouched.
- [ ] **Step 2: Run `pytest tests/test_validate.py -v` to confirm failure**
- [ ] **Step 3: Implement `candidates.py` and `whatif.py`**
- [ ] **Step 4: Run `pytest tests/test_validate.py -v` -> PASS, then commit (`feat(validate): add disabled-mod triage scorecard and read-only What-If engine`).**

---

### Task 4: FastAPI `/api/validate/*` Endpoints, Cache Invalidation & CLI `--validate [--strict]`

**Files:**
- Modify: `stellaris_codex/api/app.py`, `stellaris_codex/cli.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `audit_baseline`, `scan_candidates`, `simulate_whatif`, `WhatIfRequest`, `ErrorLogCache`
- Produces:
  - `app.py`: `GET /api/validate/baseline`, `GET /api/validate/candidates`, `POST /api/validate/candidates/scan` (snapshots active maps under `self._lock`, builds manifests outside `self._lock`, stores `self.candidates_report` under `self._lock`), `POST /api/validate/whatif`, and cache invalidation of `self.candidates_report = None` on `reindex`, playset save/activate, and `POST /api/steam/refresh`.
  - `cli.py`: `--validate` and `--strict` flags (`0` clean, `1` unconfigured paths/fatal error, `2` `--strict` with `errors > 0`).

- [ ] **Step 1: Add failing tests in `tests/test_api.py`**
  - `test_validate_endpoints_and_steam_refresh_invalidation`: `/api/validate/baseline`, `/api/validate/candidates` (`scanned=False` -> `scan` -> `scanned=True`), `POST /api/steam/refresh` resets `scanned=False`, `POST /api/validate/whatif` returns deltas without modifying active playset.
  - `test_cli_validate_and_strict_exit_codes`: `--validate` exits `0`; `--validate --strict` exits `2` when an `error` finding (e.g. `missing_mod_files`) is present.
- [ ] **Step 2: Run `pytest tests/test_api.py -v` to confirm failure**
- [ ] **Step 3: Update `stellaris_codex/api/app.py` and `stellaris_codex/cli.py`**
- [ ] **Step 4: Run `pytest -v` -> PASS, then commit (`feat(api): add /api/validate endpoints and --validate CLI mode`).**

---

### Task 5: Web UI (`ValidateView.tsx`), Compiled Static Bundle & `README.md` + Full Verification

**Files:**
- Modify: `web/src/api/types.ts`, `web/src/api/client.ts`, `web/src/App.tsx`
- Create: `web/src/views/ValidateView.tsx`
- Generate: `stellaris_codex/static/`
- Modify: `README.md`

**Interfaces:**
- Consumes: `/api/validate/baseline`, `/api/validate/candidates`, `/api/validate/candidates/scan`, `/api/validate/whatif`, `PUT /api/playsets/{slug}`
- Produces: Complete `ValidateView` (Baseline Health, Disabled-Mod Triage, What-If Sandbox + Apply Simulation to Playset), compiled `stellaris_codex/static/`, and updated `README.md`.

- [ ] **Step 1: Update `web/src/api/types.ts` and `web/src/api/client.ts`** with TypeScript interfaces & fetch wrappers for all `/api/validate/*` routes.
- [ ] **Step 2: Create `web/src/views/ValidateView.tsx` and wire **Validate** tab + badge into `web/src/App.tsx`**
  - Baseline Health sub-tab (KPI strip, severity/category filters, clickable mod chips -> `ModInspectorDrawer`, quick links to Conflicts / Patch Builder).
  - Disabled-Mod Triage sub-tab (`Scan Disabled Mods` + `Refresh Steam` buttons, Risk Tier filters, `Confirmed <ver>` / `Author Warning` / `Delisted` / `Stale` badges, `Select for What-If` checkboxes).
  - What-If Sandbox sub-tab (placement `bottom`/`top`/`index`, disable active mods, `Run Simulation`, delta KPI strip, New/Resolved/Winner-Changed/Audit Delta lists, explicit `Apply Simulation to Playset` button).
- [ ] **Step 3: Update `README.md` with Sub-project 3 documentation** (`--validate [--strict]`, Baseline Health + `error.log`, Disabled-Mod Triage, Read-Only What-If Sandbox).
- [ ] **Step 4: Run full verification:**
  1. `cd web && npx tsc --noEmit && npm run build` (delete `web/tsconfig.tsbuildinfo` if generated)
  2. `pytest -v`
  3. `python run.py --validate` (read-only smoke test against local Stellaris install; verify exit `0` and zero Paradox file modifications)
  4. `git status --short` (confirm clean after committing)
- [ ] **Step 5: Commit (`feat(web): add ValidateView, What-If Sandbox UI, static bundle, and README docs`).**
