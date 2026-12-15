# Stellaris Codex — Sub-project 3: Validator, Health Audit & What-If Sandbox

**Date:** 2026-12-14
**Status:** Implemented (v0.1)
**License Target:** MIT (open-source public release after testing)
**Credits:** Authored by Gemini; external review by GLM.

## 1. Overview & Scope

**Sub-project 3** adds read-only load-order validation, disabled-mod risk triage, and What-If simulation to Stellaris Codex, building on Sub-projects 1 and 2 (`2026-12-13-stellaris-codex-core-design.md`, `2026-12-14-stellaris-codex-patch-builder-design.md`).

Its three core capabilities:
1. **Baseline Health Audit:** Audits the active playset for dependency errors, missing/shadowed mods, `replace_path` clobbers, silent `vanilla_wins` FIOS losses, major/minor version mismatches, unpublished Codex patches, and unregistered local mods.
2. **Disabled-Mod Triage Scorecard:** On-demand, cached scoring of disabled and unlisted installed mods into `Blocked`, `Conflict`, `Caution`, and `Clean` risk tiers, including `.mod` major/minor version checks and cached Steam Workshop confirmation signals.
3. **Read-Only What-If Sandbox:** Simulates adding, disabling, or reordering mods using the real `resolve_world_index` engine and diffs conflicts + audit findings without touching any saved playset or Paradox files.

**Scope boundary:** Sub-project 3 covers read-only validation, triage, What-If simulation, `--validate` CLI, and `ValidateView.tsx`. Encyclopedia/Catalog browsing remains Sub-project 4.

---

## 2. Shared Finding & Version Signal Models (`stellaris_codex/validate/rules.py`)

- **`Severity`:** `"error" | "warning" | "info"`
- **`RiskTier`:** `"Blocked" | "Conflict" | "Caution" | "Clean"`
- **`AuditFinding`:**
  ```python
  @dataclass(frozen=True)
  class AuditFinding:
      finding_id: str          # sha256(f"{code}:{'|'.join(sorted(registry_ids))}")[:16]
      code: str
      severity: Severity
      category: str            # "dependencies" | "files" | "conflicts" | "versions" | "patches" | "launcher" | "logs"
      title: str
      detail: str
      registry_ids: tuple[str, ...]
      suggested_action: str = ""
  ```
- **Version & Workshop Confirmation Signals (`analyze_version_signals`):**
  - Extracts major/minor integers from `launcher-settings.json` `modsCompatibilityVersion` (e.g. `(4, 5)`) and extracts the release codename token from `launcher-settings.json` `version` (e.g. `"Cygnus"` from `"Cygnus v4.5.4 (1b4f)"`, ignoring generic words).
  - Classifies `.mod` `supported_version` into unified `version_detail` values: `"major_older"` (e.g. `v3.14.*` on `4.5`), `"minor_older"` (e.g. `v4.4.*` on `4.5`), `"compatible"`, `"newer"`, `"invalid"`, or `"unknown"`.
  - Inspects cached Steam Workshop metadata (`steam_meta.json`, populated by **Refresh Steam**, zero HTML scraping) when available (`stellaris_codex/playsets/steam_api.py` is updated to persist `"result": item.get("result")` in `steam_meta.json`, defaulting to `1` for older cached entries lacking `"result"`):
    - `confirmed_for_game: bool` + `confirmed_snippet: str`: `True` if cached Steam `description` mentions `(?<![0-9.])<major>\.<minor>(?![0-9])` (preventing `3.4.5` from matching `4.5`) OR the game codename (e.g. `\bCygnus\b`).
    - `author_warning: bool` + `warning_snippet: str`: `True` only on strong, unambiguous deprecation signals — (a) `OBSOLETE`, `DISCONTINUED`, `ABANDONED`, or `DO NOT USE` in the mod **title**, OR (b) explicit mod-status phrases in description (`this mod is (obsolete|discontinued|abandoned|broken)`, `no longer (maintained|supported|updated)`, `deprecated\s*[-—:]\s*use`).
    - `steam_delisted: bool`: `True` if cached Steam API metadata returned `result == 9` (item removed/hidden from Workshop).
    - `steam_updated_at: int | None`: cached `time_updated` Unix timestamp.

---

## 3. Baseline Health Audit (`stellaris_codex/validate/baseline.py`)

`audit_baseline(...) -> BaselineReport` runs strictly read-only over the active `Playset`, `WorldIndex`, `descriptor_map`, `PatchWorkspace`, `steam_meta`, and `launcher-v2.sqlite` (`mods` table) in `< 100ms`:

| Code | Severity | Condition |
| :--- | :--- | :--- |
| `missing_descriptor` | `error` | Enabled playset item's `registry_id` has no `.mod` descriptor on disk |
| `missing_mod_files` | `error` | Active mod's `path` directory or `archive` `.zip` does not exist on disk |
| `missing_dependency` | `info` | Active mod's `.mod` `dependencies` names a mod not installed locally (optional load-order hint per Stellaris Wiki: *"if they exist"*) |
| `dependency_name_mismatch` | `info` | Dependency name had no exact match, but matched an installed mod via version-suffix normalization or token Jaccard overlap (`>= 0.65`) |
| `disabled_dependency` | `info` | Optional load-order target in `.mod` `dependencies` is installed locally but disabled/absent in active playset |
| `late_dependency` | `warning` | Required load-order target in `.mod` `dependencies` is active **after** the dependent mod in load order |
| `duplicate_workshop_id` | `warning` | Two active mods share the same `remote_file_id` |
| `duplicate_mod_name` | `warning` | Two active mods share the exact same normalized display name |
| `dead_mod` | `warning` | Active mod had `>= 1` files in its manifest, but 0 surviving active files in `WorldIndex` (100% shadowed/suppressed) |
| `replace_path_clobber` | `warning` | Active mod lost `>= 1` files to a later mod's `replace_path` |
| `vanilla_wins_fios` | `warning` | Active mod has `>= 1` `FIOS` overrides silently beaten by Vanilla (`c.scope == "vanilla_wins" and c.rule == "FIOS"`, excluding `LOCA_ORDINARY`/`LIOS`) |
| `major_version_older` | `warning` | Active mod targets an older major Stellaris release (e.g. `3.x` on `4.x`) |
| `minor_version_older` | `warning` | Active mod targets an older minor release within the same major version |
| `version_invalid` | `warning` | Active mod has malformed/wildcard-major `supported_version` (`v4.*`) |
| `version_newer` | `info` | Active mod targets a newer version than installed (`v4.6.*` on `4.5`) |
| `engine_log_errors` | `info` | Read-only scan of `user_dir/logs/error.log` (cached by `(size, mtime_ns)`, category `"logs"`, skipped during What-If via `include_error_log=False`) attributing `file: <relpath>` / `file: "<relpath>"` errors via `WorldIndex` to active mods while filtering out benign `game_singleobjectdatabase.h:170` (`Object with key: ... already exists, using the one at`) lines |
| `workshop_delisted` | `info` | Cached Steam metadata shows `result == 9` (item delisted/unavailable on Workshop) |
| `patch_needs_deploy` | `info` | A Codex patch in `codex_patches/` has commits newer than its deployed copy |
| `patch_not_in_playset` | `info` | A deployed `codex_patch_<slug>.mod` is disabled or absent from active playset |
| `unregistered_local_mod` | `info` | An active local mod has no row in `launcher-v2.sqlite` `mods` yet (read via SQLite `?mode=ro` URI with graceful fallback if missing/locked) |

- **Dependency matching:** Paradox `.mod` `dependencies` list mod names (not `registry_id`s), often with stale version suffixes (e.g. `"Ethics and Civics Classic 4.6"`). Matching first normalizes case/whitespace, then strips trailing version/bracket tags (`4.6`, `(4.5)`, `[4.4+]`, `v3.14`), and finally falls back to token Jaccard overlap (`>= 0.65`) against installed mod names (emitting `dependency_name_mismatch` instead of a false `missing_dependency` error).
- **`BaselineReport`:**
  - `summary`: `{ errors, warnings, infos, total_findings, health_score }` where `health_score = max(0, 100 - min(60, 15 * errors) - min(40, 2 * warnings))`.
  - `counts_by_code`: `dict[str, int]`
  - `findings`: ordered by severity (`error` -> `warning` -> `info`) then `code`.

---

## 4. Disabled-Mod Triage Scorecard (`stellaris_codex/validate/candidates.py`)

`scan_candidates(...) -> CandidatesReport` evaluates every installed `ModDescriptor` that is **not enabled** in the active playset (disabled items + installed mods not yet in the playset):

1. **On-Demand Cached Manifests & Non-Blocking Lock:** Normal server startup does NOT index disabled mods. When `POST /api/validate/candidates/scan` or `python run.py --validate` runs, Codex snapshots active lookup maps under `state._lock`, builds/loads cached `LayerManifest`s in `.stellariscodex_cache/` **outside** `state._lock` (using PID/thread-unique temp files in `stellaris_codex/index/cache.py` `_save_manifest` so concurrent writes never race on `.json.tmp`), and caches the resulting `CandidatesReport`. Cached `CandidatesReport` is automatically invalidated whenever `reindex()`, playset save, playset activation, or `POST /api/steam/refresh` runs.
2. **O(1) Hash-Set Intersection Scoring (Gameplay vs. Asset Separation):**
   - Ignores non-game metadata/tooling files (`descriptor.mod`, `thumbnail.*`, `thumbnails/`, `readme*`, `license*`, `changelog*`, `description.md`, `.idea/`, `.cwtools/`, `.ds_store`) from conflict counts.
   - Separates **gameplay collisions** (`common/`, `events/`, `interface/`, `localisation/replace/`) into `mod_file_conflicts` + `mod_object_conflicts` from **non-gameplay asset/localisation collisions** (`gfx/`, `sound/`, `music/`, `flags/`, `map/`, `prescripted_countries/`, `localisation/english/`) into `asset_conflicts`, excluding `MERGE` and `DUPL` folders from destructive object counts.
   - Applies the same normalized dependency matcher as Baseline Audit (`missing_dependencies`, `disabled_dependencies`).
3. **Deterministic Risk Tiers (`Blocked` > `Conflict` > `Caution` > `Clean`):**
   - **`Blocked`:** Target `path`/`archive` missing on disk, OR `version_detail == "major_older"` (e.g. `3.x` on `4.x`).
   - **`Conflict`:** `>= 1` **gameplay-folder** destructive file or object collision (`mod_file_conflicts + mod_object_conflicts > 0`) with active mods, OR `replace_path` clobbers active mods.
   - **`Caution`:** Zero gameplay-folder active-mod conflicts, but `asset_conflicts > 0`, OR `>= 1` Vanilla override, OR `version_detail in ("minor_older", "invalid")`, OR `author_warning`, OR `steam_delisted`, OR `disabled_dependencies` non-empty, OR `parse_warnings` non-empty.
   - **`Clean`:** None of the above.
4. **Sorting & `CandidateScore` Fields:** Sorted by `(tier_rank, -(mod_object_conflicts + mod_file_conflicts), -asset_conflicts, name)`. `CandidateScore` includes `registry_id`, `name`, `risk_tier`, `reasons: list[str]`, `mod_file_conflicts`, `mod_object_conflicts`, `asset_conflicts`, `vanilla_overrides`, `missing_dependencies`, `disabled_dependencies`, `supported_version`, `version_detail`, `confirmed_for_game`, `confirmed_snippet`, `author_warning`, `warning_snippet`, `steam_delisted`, `steam_updated_at`, `is_outdated` (local Workshop download older than Steam/`appworkshop_281990.acf` latest, matching `GET /api/mods`), and `in_playset`.

---

## 5. Read-Only What-If Sandbox (`stellaris_codex/validate/whatif.py`)

`simulate_whatif(...) -> WhatIfReport` is **strictly read-only**: it clones the active enabled mod sequence in memory, never writes to `PlaysetStore` or Paradox files, and never mutates `state.world_index`.

- **`WhatIfRequest`:**
  ```json
  {
    "add_mods": [{ "registry_id": "mod/ugc_123.mod", "placement": "bottom", "target_index": null }],
    "disable_mods": ["mod/ugc_456.mod"],
    "reorder_moves": [{ "registry_id": "mod/ugc_789.mod", "target_index": 0 }]
  }
  ```
  - `placement`: `"bottom"` (highest load-order priority), `"top"` (index `0`), or `"index"` (`target_index` clamped to `[0, len]`).
- **Execution:**
  1. Applies `disable_mods`, `reorder_moves`, and `add_mods` onto a cloned list of active `registry_id`s.
  2. Loads/caches `LayerManifest`s for any newly added mods, builds `sim_layers: list[VfsLayerInput]`, and runs the real `resolve_world_index(sim_layers, compat_version)`.
  3. Runs `audit_baseline(..., include_error_log=False)` on both baseline and simulated states (skipping static `error.log` so it doesn't contaminate `audit_delta`), and diffs conflicts by `conflict_id` (excluding `additive_merge` and `duplicate_ok` from destructive conflict delta counts).
- **`WhatIfReport`:**
  - `summary`: `{ baseline_mod_conflicts, simulated_mod_conflicts, delta_mod_conflicts, new_conflicts_count, resolved_conflicts_count, winner_changed_count, new_audit_errors, resolved_audit_errors }`
  - `new_conflicts` & `resolved_conflicts`: Conflict summary rows (capped at 200 each; full counts in `summary`).
  - `winner_changed`: `[{ conflict_id, tier, category, key, rule, before_winner, after_winner, resolution_reason }]` (capped at 200).
  - `audit_delta`: `{ new_findings: list[AuditFinding], resolved_findings: list[AuditFinding] }`.
  - `simulated_enabled_order`: `list[str]` (so UI **Apply Simulation to Playset** can construct the exact updated `PlaysetItem` list).

---

## 6. REST API & CLI (`stellaris_codex/api/app.py`, `stellaris_codex/cli.py`)

| Method & Path | Purpose |
| :--- | :--- |
| `GET /api/validate/baseline` | Run `audit_baseline()` on the active playset (`< 100ms`) |
| `GET /api/validate/candidates` | Return last cached `CandidatesReport` (`{ scanned: false, ... }` if not yet scanned) |
| `POST /api/validate/candidates/scan` | Scan/cache disabled & unlisted mods and return scored `CandidatesReport` |
| `POST /api/validate/whatif` | Run read-only `simulate_whatif()` under `state._lock` and return `WhatIfReport` |

- **CLI `--validate` (`stellaris_codex/cli.py`):**
  - Runs `audit_baseline()` + `scan_candidates()` read-only against the active playset, prints baseline errors/warnings/health score and disabled-mod risk tier counts (`Blocked` / `Conflict` / `Caution` / `Clean`), and exits `0` (`1` on unconfigured paths/fatal error, or `2` when `--strict` is passed and `summary.errors > 0`) without modifying any playset or Paradox file.

---

## 7. Web UI (`web/src/views/ValidateView.tsx`)

Added as the fourth top-level tab (**Validate**, alongside **Load Order**, **Conflicts & Overrides**, and **Patch Builder**) with an error/warning count badge when baseline issues exist.

1. **Baseline Health sub-tab:**
   - KPI summary strip (`Health Score`, `Errors`, `Warnings`, `Info`).
   - Severity filter (`All`, `Errors`, `Warnings`, `Info`) and category filter.
   - Finding cards with clickable mod chips (opening `ModInspectorDrawer`) and quick navigation links (`View Conflicts` / `Open Patch Builder`).
2. **Disabled-Mod Triage sub-tab:**
   - **Scan Disabled Mods** button + **Refresh Steam** shortcut (to populate `Confirmed <ver>` / `Author Warning` / `Last Updated`).
   - Filters by Risk Tier (`All`, `Blocked`, `Conflict`, `Caution`, `Clean`), version confirmation (`Confirmed for Game`), and search.
   - Row badges: `Blocked` / `Conflict` / `Caution` / `Clean`, `supported_version` / major gap, `Confirmed <ver>` (hover snippet), `Author Warning` (hover snippet), Steam updated date, conflict counts, and **Select for What-If** checkbox.
3. **What-If Sandbox sub-tab:**
   - Configure simulated changes: selected disabled mods (choose `Bottom`, `Top`, or `Target #`), active mods to simulate disabling, and **Run Simulation**.
   - Delta KPI strip (`Mod Conflicts Before -> After`, `New`, `Resolved`, `Winner Changed`, `Audit Errors Delta`).
   - Tabbed/expandable lists for **New Conflicts**, **Resolved Conflicts**, **Winner Changes**, and **Audit Delta**.
   - Explicit **Apply Simulation to Playset** button (updates only the Codex playset via `PUT /api/playsets/{slug}`, leaving **Apply to Paradox** as a separate click).

---

## 8. Testing & Verification Strategy

- `tests/test_validate.py`:
  - Baseline audit: optional dependency normalization (`dependency_name_mismatch`, `missing_dependency` as `info`, `late_dependency` as `warning`), missing mod files, duplicate Workshop ID & name, dead/100%-shadowed mod, `replace_path` clobber, `vanilla_wins` FIOS warning (excluding `LOCA_ORDINARY`/`LIOS`), `major_older` vs `minor_older` vs `newer` vs `invalid`, `error.log` benign-override filtering + `(size, mtime_ns)` cache, `workshop_delisted` (`result == 9`), `patch_needs_deploy`, `patch_not_in_playset`, and `unregistered_local_mod` (read-only `?mode=ro` SQLite).
  - Candidate triage: `Blocked` / `Conflict` / `Caution` / `Clean` classification, metadata exclusion (`thumbnail.png`), gameplay vs `asset_conflicts` separation, `MERGE`/`DUPL` excluded from destructive conflict counts, `3.14` on `4.5` -> `Blocked` (`major_older`), cached Steam `confirmed_for_game` + `author_warning` + `steam_delisted` (`result == 9`), and `cache.py` unique temp file safety.
  - What-If sandbox: add mod (`top` / `bottom` / `index`), disable mod, reorder mod, verify `new_conflicts`, `resolved_conflicts`, `winner_changed`, `audit_delta` (`include_error_log=False`), AND assert active playset + `state.world_index` remain completely unchanged.
- `tests/test_api.py` (extended): `/api/validate/baseline`, `/api/validate/candidates`, `/api/validate/candidates/scan`, `/api/validate/whatif`, and `python run.py --validate` CLI test.
- **Frontend & Docs:** `cd web && npx tsc --noEmit && npm run build` into `stellaris_codex/static/`, `pytest -v`, `python run.py --validate` read-only smoke test, and `README.md` update.
