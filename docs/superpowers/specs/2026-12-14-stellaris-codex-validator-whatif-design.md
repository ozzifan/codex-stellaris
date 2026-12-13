# Stellaris Codex — Sub-project 3: Validator, Health Audit & What-If Sandbox

**Date:** 2026-12-14
**Status:** Draft for review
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
      category: str            # "dependencies" | "files" | "conflicts" | "versions" | "patches" | "launcher"
      title: str
      detail: str
      registry_ids: tuple[str, ...]
      suggested_action: str = ""
  ```
- **Version & Workshop Confirmation Signals (`analyze_version_signals`):**
  - Extracts major/minor integers from `launcher-settings.json` `modsCompatibilityVersion` (e.g. `(4, 5)`) and extracts the release codename token from `launcher-settings.json` `version` (e.g. `"Cygnus"` from `"Cygnus v4.5.4 (1b4f)"`, ignoring generic words).
  - Classifies `.mod` `supported_version` into granular `version_detail`:
    - `"major_older"` (e.g. `v3.14.*` on `4.5`, where `major < game_major`)
    - `"minor_older"` (e.g. `v4.4.*` on `4.5`, where `major == game_major` and `minor < game_minor`)
    - `"compatible"` / `"newer"` / `"invalid"` / `"unknown"`
  - Inspects cached Steam Workshop metadata (`steam_meta.json`, populated by **Refresh Steam**, zero HTML scraping) when available:
    - `confirmed_for_game: bool` + `confirmed_snippet: str`: `True` if cached Steam `description` mentions the active `modsCompatibilityVersion` (e.g. `\b4\.5\b`) or game codename (e.g. `\bCygnus\b`).
    - `author_warning: bool` + `warning_snippet: str`: `True` if cached Steam `description` contains strong deprecation terms (`discontinued`, `abandoned`, `obsolete`, `broken`, `do not use`).
    - `steam_updated_at: int | None`: cached `time_updated` Unix timestamp.

---

## 3. Baseline Health Audit (`stellaris_codex/validate/baseline.py`)

`audit_baseline(...) -> BaselineReport` runs strictly read-only over the active `Playset`, `WorldIndex`, `descriptor_map`, `PatchWorkspace`, `steam_meta`, and `launcher-v2.sqlite` (`mods` table) in `< 100ms`:

| Code | Severity | Condition |
| :--- | :--- | :--- |
| `missing_descriptor` | `error` | Enabled playset item's `registry_id` has no `.mod` descriptor on disk |
| `missing_mod_files` | `error` | Active mod's `path` directory or `archive` `.zip` does not exist on disk |
| `missing_dependency` | `error` | Active mod's `.mod` `dependencies` names a mod not installed locally |
| `disabled_dependency` | `error` | Required dependency is installed locally but disabled/absent in active playset |
| `late_dependency` | `warning` | Required dependency is enabled **after** the dependent mod in load order |
| `duplicate_workshop_id` | `warning` | Two active mods share the same `remote_file_id` |
| `duplicate_mod_name` | `warning` | Two active mods share the exact same normalized display name |
| `dead_mod` | `warning` | Active mod had `>= 1` files in its manifest, but 0 surviving active files in `WorldIndex` (100% shadowed/suppressed) |
| `replace_path_clobber` | `warning` | Active mod lost `>= 1` files to a later mod's `replace_path` |
| `vanilla_wins_fios` | `warning` | Active mod has `>= 1` `FIOS` overrides silently beaten by Vanilla (`scope == "vanilla_wins"`) |
| `major_version_older` | `warning` | Active mod targets an older major Stellaris release (e.g. `3.x` on `4.x`) |
| `minor_version_older` | `warning` | Active mod targets an older minor release within the same major version |
| `version_invalid` | `warning` | Active mod has malformed/wildcard-major `supported_version` (`v4.*`) |
| `version_newer` | `info` | Active mod targets a newer version than installed (`v4.6.*` on `4.5`) |
| `patch_needs_deploy` | `info` | A Codex patch in `codex_patches/` has commits newer than its deployed copy |
| `patch_not_in_playset` | `info` | A deployed `codex_patch_<slug>.mod` is disabled or absent from active playset |
| `unregistered_local_mod` | `info` | An active local mod has no row in `launcher-v2.sqlite` `mods` yet |

- **Note on `.mod` `dependencies` matching:** Paradox descriptors list dependency mod names (not `registry_id`s); matching normalizes whitespace and case against installed/active descriptor names, and strips surrounding quotes.
- **`BaselineReport`:**
  - `summary`: `{ errors, warnings, infos, total_findings, health_score }` where `health_score = max(0, 100 - 15 * errors - 3 * warnings)`.
  - `counts_by_code`: `dict[str, int]`
  - `findings`: ordered by severity (`error` -> `warning` -> `info`) then `code`.

---

## 4. Disabled-Mod Triage Scorecard (`stellaris_codex/validate/candidates.py`)

`scan_candidates(...) -> CandidatesReport` evaluates every installed `ModDescriptor` that is **not enabled** in the active playset (disabled items + installed mods not yet in the playset):

1. **On-Demand Cached Manifests:** Normal server startup does NOT index disabled mods. When `POST /api/validate/candidates/scan` or `python run.py --validate` runs, Codex builds/loads cached `LayerManifest`s in `.stellariscodex_cache/` (`build_or_load_layer_manifest`, honoring `state._lock` for cache safety).
2. **O(1) Hash-Set Intersection Scoring:**
   - Builds lookup sets from the active `WorldIndex`:
     - `active_mod_files`: `{ relpath: (layer_index, mod_name) }` for Tier 1 active files owned by mods (`layer_index > 0`).
     - `vanilla_files`: `{ relpath }` for active Vanilla files.
     - `active_mod_objects`: `{ (group_cat, object_id): (layer_index, mod_name, rule) }` excluding non-destructive `MERGE` and `DUPL` folders.
     - `vanilla_objects`: `{ (group_cat, object_id) }` excluding `MERGE` and `DUPL`.
   - Intersects each candidate's `LayerManifest` against those sets and checks `replace_path` directory overlap, `.mod` `dependencies`, target file existence, `version_detail`, and cached Steam confirmation signals.
3. **Deterministic Risk Tiers (`Blocked` > `Conflict` > `Caution` > `Clean`):**
   - **`Blocked`:** Target `path`/`archive` missing on disk, OR requires an uninstalled dependency, OR `version_detail == "major_version_older"` (e.g. `3.x` on `4.x`).
   - **`Conflict`:** `>= 1` active-mod Tier 1 file collision or Tier 2 destructive object collision, OR `replace_path` clobbers `>= 1` active-mod files, OR requires a dependency that is installed locally but disabled.
   - **`Caution`:** Zero active-mod conflicts, but `>= 1` Vanilla override, OR `version_detail in ("minor_version_older", "invalid")`, OR `author_warning == True`, OR `parse_warnings` non-empty.
   - **`Clean`:** Zero conflicts, zero Vanilla overrides, satisfied dependencies, compatible/newer version, no author warning.
4. **`CandidateScore` fields:** `registry_id`, `name`, `risk_tier`, `reasons: list[str]`, `mod_file_conflicts`, `mod_object_conflicts`, `vanilla_overrides`, `missing_dependencies`, `disabled_dependencies`, `supported_version`, `version_detail`, `confirmed_for_game`, `confirmed_snippet`, `author_warning`, `warning_snippet`, `steam_updated_at`, `is_outdated`, `in_playset`.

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
  3. Runs `audit_baseline` on both baseline and simulated states, and diffs conflicts by `conflict_id` (excluding `additive_merge` and `duplicate_ok` from destructive conflict delta counts).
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
  - Runs `audit_baseline()` + `scan_candidates()` read-only against the active playset, prints baseline errors/warnings/health score and disabled-mod risk tier counts (`Blocked` / `Conflict` / `Caution` / `Clean`), and exits `0` without modifying any playset or Paradox file.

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
  - Baseline audit: missing/disabled/late dependencies, missing mod files, duplicate Workshop ID & name, dead/100%-shadowed mod, `replace_path` clobber, `vanilla_wins` FIOS warning, `major_version_older` vs `minor_version_older` vs `newer` vs `invalid`, `patch_needs_deploy`, `patch_not_in_playset`, and `unregistered_local_mod`.
  - Candidate triage: `Blocked` / `Conflict` / `Caution` / `Clean` classification, `MERGE`/`DUPL` excluded from destructive conflict counts, `3.14` on `4.5` -> `Blocked` (`major_version_older`), cached Steam `confirmed_for_game` + `author_warning` snippets.
  - What-If sandbox: add mod (`top` / `bottom` / `index`), disable mod, reorder mod, verify `new_conflicts`, `resolved_conflicts`, `winner_changed`, `audit_delta`, AND assert active playset + `state.world_index` remain completely unchanged.
- `tests/test_api.py` (extended): `/api/validate/baseline`, `/api/validate/candidates`, `/api/validate/candidates/scan`, `/api/validate/whatif`, and `python run.py --validate` CLI test.
- **Frontend & Docs:** `cd web && npx tsc --noEmit && npm run build` into `stellaris_codex/static/`, `pytest -v`, `python run.py --validate` read-only smoke test, and `README.md` update.
