# Phase 2 Plan: Indexing, Cache Keys, Patch Isolation, Apply/Resume & Steam Launch Guard

**Spec:** `docs/specs/2027-01-01-finalize-playset-and-frozen-mods-design.md` (§2, §5.2, §5.3, §5.4, §6)  
**Phase:** 2 of 4 (`core-integration`)  
**Base HEAD:** `2221194` (Phase 1 committed on `feat/finalize-playset-and-frozen-mods`)  
**Goal:** Wire frozen-mod resolution into indexing, cache keying, patch deploy/undeploy/delete/staleness/auto-disable, `error_log_capture`, `playsets/paradox_sync.py` (`has_unapplied_changes` and imports), `playsets/saves.py` (`LastAppliedRecord` / `CampaignRecord` pins + `CampaignResolution` + `resolve_campaign_match` + `build_campaign_playset_slug_and_name`), and persisted `last_apply_skipped_frozen` Steam-launch guard state. *(Phase 3 wires the new `/api/frozen-mods/*` & `/finalize`/`/unfinalize` routes, `PUT /api/playsets/{slug}` `existing_items`/inline-hook skip, `Apply`/`Resume` routers + `_build_recorded_order_items`/`_build_sav_fallback_items` + record construction sites, What-If/reorder-preview effective descriptors, `get_patch` `installed_ids`, `system.py` Steam launch guard, and `api/app.py` `PlaysetFinalizedError` mapping.)*

---

## Step 1: Playset-Aware Descriptor Helper, `map_dlc_or_launcher_id`, `paradox_sync.py`, & Cache Keys
- **File:** `stellaris_codex/frozen_refs.py`
  - Add `map_dlc_or_launcher_id(registry_id: str) -> tuple[str, str | None]` beside `parse_frozen_descriptor_id` so low-level `paradox_sync.py` does not import `frozen_mods.py` / `backups` / `workshop_sync`.
- **File:** `stellaris_codex/frozen_mods.py`
  - Add `resolve_descriptors_for_playset(playset: Playset | None, live_descriptors: Mapping[str, ModDescriptor], store_root: Path, *, compat_version: str | None = None) -> tuple[dict[str, ModDescriptor], list[str]]`:
    - Start with `resolved = dict(live_descriptors)`.
    - If `playset is None`, return `(resolved, [])`.
    - For each mod item with `item.registry_id` and `item.frozen_ref`:
      - Validate `frozen_ref` via `validate_frozen_ref` and cross-check `store_key == expected_store_key_for_registry_id(item.registry_id)`.
      - Wrap validation and `load_frozen_descriptor(...)` in `try ... except (ValueError, FrozenModError, OSError)`: on any failure or missing snapshot, **remove** `item.registry_id` from `resolved` (so indexing/audit/Apply never silently fall back to the live mod or crash startup!) and record a clear warning string.
      - On success, set `resolved[item.registry_id] = frozen_desc` (even when the live mod is absent from `live_descriptors`!) and carry through `frozen_desc.parse_warnings`.
  - Add persisted Steam-launch guard helper (`<data_root>/frozen_launch_guard.json`):
    - `load_skipped_frozen_items(data_root: Path) -> list[str]`: return `[]` **only** when the file is absent. If the file exists but cannot be read/parsed, fail closed by returning `["(unreadable frozen launch guard — re-run Apply to clear)"]` so Steam launch stays blocked until Apply rewrites it.
    - `save_skipped_frozen_items(data_root: Path, skipped: Sequence[str]) -> None` (atomic JSON write; removes file when `skipped` is empty).
- **File:** `stellaris_codex/playsets/paradox_sync.py`
  - Update `has_unapplied_changes(playset, user_dir)` (line 373): reverse-map `dlc_load.json` `enabled_mods` via `map_dlc_or_launcher_id` and compare **both** the ordered base `registry_id` list AND each enabled mod's `frozen_ref` pin against `playset`.
  - Update `import_from_dlc_load` / `import_from_sqlite` (lines 282–357): reverse-map `mod/codex_frozen_*` IDs via `map_dlc_or_launcher_id` so imported items keep base `registry_id` and `frozen_ref` instead of storing unreachable `mod/codex_frozen_*` IDs.
  - *(Note: `apply_playset_to_paradox` materialization / writing `codex_frozen_*.mod` IDs / calling `save_skipped_frozen_items` is wired in Phase 3 alongside the Apply/Resume routes.)*
- **File:** `stellaris_codex/index/cache.py`
  - Add helper `layer_cache_key(registry_id: str, frozen_ref: str | None) -> str`:
    - Returns `registry_id` when `frozen_ref is None`.
    - Returns `f"{registry_id}@frozen:{frozen_ref}"` when `frozen_ref` is set.
  - On `win32`, use `_long_path` helper when reading files inside `build_or_load_layer_manifest` (`root_path.rglob`, `read_bytes`, `ZipFile`) so deep frozen `content/` paths >260 chars are not silently skipped.
- **File:** `stellaris_codex/api/state.py`
  - In `CodexState`:
    - Add helper `effective_descriptors_for_playset(playset: Playset | None) -> tuple[dict[str, ModDescriptor], list[str]]` using `resolve_frozen_root(self.data_root)` and `resolve_descriptors_for_playset(...)`.
    - Track `self.frozen_snapshot_warnings: list[str]` and `self.frozen_root_notice: str | None`.
    - In `_maybe_auto_disable_missing_dep_patches` (line 549): return `[]` immediately when `ps.finalized` is `True` (before `auto_disable_patches_with_missing_sources` and before `reconcile_missing_dep_overrides`). When unfinalized with pinned items, pass `effective_descriptors` from `effective_descriptors_for_playset(ps)`.
    - In `resolve_active` (lines 750–795):
      - Use `effective_descriptors_for_playset(active_ps)` instead of `self.descriptor_map`.
      - Key `self.mod_manifests` and `build_or_load_layer_manifest(..., layer_key=...)` by `layer_cache_key(item.registry_id, item.frozen_ref)` so switching Live ↔ Frozen (or between two frozen digests) never reuses the wrong manifest.
      - Include `frozen_snapshot_missing` warnings and game-version drift warning in `status_payload()`, comparing `active_ps.finalized_game_version` against **installed** `self.paths.game_version.raw_version or self.paths.game_version.version` (no warning when either side is `None` or empty).
    - Expose `last_apply_skipped_frozen` from `load_skipped_frozen_items(self.data_root)` in `status_payload()`.

## Step 2: Patch Deploy, Undeploy, Delete Guard & Staleness Isolation (`patch/deploy.py`, `api/routers/patches.py`)
- **File:** `stellaris_codex/patch/deploy.py`
  - In `deploy_patch` (lines 192–225): load the active playset **first** (before touching `<user_dir>/mod/`). If `playset is not None and playset.finalized`, still update the live `<user_dir>/mod/codex_patch_<slug>/` copy, **skip** mutating `playset` and `save_playset`, and include `"finalized_playsets_keeping_frozen": [...]` in the returned dict (listing all finalized playsets that contain `registry_id`).
  - In `undeploy_patch` (lines 263–278): load the active playset **first**. If `playset is not None and playset.finalized`, remove only the live `<user_dir>/mod/codex_patch_<slug>/` and `.mod` file; **skip** removing the item from the finalized playset or touching any frozen snapshot. Also report any finalized playsets still pinning the patch.
- **File:** `stellaris_codex/api/routers/patches.py`
  - In `DELETE /api/patches/{slug}` (lines 155–196): **before** calling `undeploy_patch` or deleting the patch, refuse with `HTTP 409` naming any finalized playsets or campaign records that pin `mod/codex_patch_<slug>.mod`.
  - In `get_patch` (line 113): derive `installed_ids` from `state.effective_descriptors_for_playset(active_ps)` instead of `state.descriptor_map.keys()` so `check_entry_staleness` sees pinned mod versions.

## Step 3: Reverse-Mapping & Effective Descriptors in `error_log_capture.py`
- **File:** `stellaris_codex/api/error_log_capture.py` (lines 149, 187–207, 264)
  - Add helper `_parse_dlc_enabled_with_pins(dlc_enabled: list[str]) -> tuple[list[str], dict[str, str]]` using `map_dlc_or_launcher_id`.
  - Compare both base `enabled_mod_ids` AND `frozen_refs` against `last_applied` and `active_ps` so applied frozen playsets still archive `last_run` error-log baselines (and never falsely match a playset with different pins).
  - Store **base** `enabled_mod_ids` (not raw `codex_frozen_*` IDs) in `owner_enabled`.
  - Use `state.effective_descriptors_for_playset(active_ps)` (instead of live `state.descriptor_map`) in both `capture_last_run_error_baseline` and `build_error_log_report` so `build_disk_roots` recognizes error-log lines pointing into the frozen store.
  - Skip the live patch-folder / deploy-state checks for patch items that have a `frozen_ref` in `validate/error_log.py` staleness computation.

## Step 4: Campaign Record Pins, Matching & Finalized-Playset Protection (`playsets/saves.py`)
- Add `frozen_refs: dict[str, str] = field(default_factory=dict)` to **both** `LastAppliedRecord` and `CampaignRecord`.
- Add `target_frozen_refs: dict[str, str] = field(default_factory=dict)`, `adopt_playset_pins: bool = False`, and `missing_snapshot_refs: list[str] = field(default_factory=list)` to `CampaignResolution`.
- Update all named-field parse/write sites in `stellaris_codex/playsets/saves.py`:
  - `_parse_last_applied` (lines 521–544): accept optional `frozen_refs` (dict of `str -> str`, default `{}`).
  - `_parse_campaign_record` (lines 547–574): accept optional `frozen_refs` (default `{}`).
  - `CampaignRecordStore.save` (lines 703–726): write `frozen_refs` for both `last_applied` and each campaign record.
  - Auto-link creation (lines 1067–1077): copy `frozen_refs=dict(src.frozen_refs)`.
- Update `build_campaign_playset_slug_and_name` (lines 800–821):
  - Read `by_slug[existing_binding].finalized` directly (no extra parameter needed): when the bound campaign playset is finalized, do **not** return its existing slug — mint a fresh unique slug and name.
- Update `resolve_campaign_match` (lines 823–910):
  - Accept optional keyword `frozen_root: Path | None = None` so it can resolve pinned descriptors via `resolve_descriptors_for_playset` (keeping backwards compatibility when `None`).
  - For `"recorded_playset"` (line 876): compare base `enabled_mod_ids` AND pin compatibility: a pin differs **only** when `candidate.frozen_refs` has a pin for that mod that differs from the playset item's `frozen_ref`. If mod IDs match and `candidate.frozen_refs` has no pin for that mod (e.g., pre-Finalize campaign records), reuse the playset and set `adopt_playset_pins=True` with `target_frozen_refs` populated from the playset.
  - Populate `target_frozen_refs` and `missing_snapshot_refs` on `CampaignResolution` using `resolve_descriptors_for_playset`.
  - *(Note: Phase 3 updates the router record-construction sites in `api/routers/playsets.py:683-688`, `api/routers/saves.py:87-125, :244, :321-371, :423, :689-698`, and the What-If / reorder-preview / baseline-audit callers in `api/routers/playsets.py:420-434, :776, :889-944, :1090-1098, :1205-1216`.)*

## Step 5: Tests & Verification
- **New:** `tests/test_frozen_core_integration.py` covering:
  - `resolve_descriptors_for_playset`: pinned item resolves from snapshot even when live mod is deleted; missing snapshot, malformed `frozen_ref`, mismatched `store_key`, and corrupt `meta.json` are excluded from resolved map with a warning (never crashing `resolve_active` or falling back to live).
  - Full `resolve_active` test on one `CodexState` switching Live ↔ Frozen (and two different frozen digests) with differing file content, asserting the resulting layer manifest matches the active pin.
  - `game_version` drift warning (`raw_version or version`, no warning when either is `None`).
  - `_maybe_auto_disable_missing_dep_patches` returns early on finalized playsets (leaves `items` and `missing_dep_override_patch_ids` intact); unfinalized pinned playset uses effective descriptors.
  - `deploy_patch` on finalized active playset updates the **live** folder while leaving the playset and frozen snapshot untouched and returning `finalized_playsets_keeping_frozen`; `undeploy_patch` removes only the live copy; `DELETE /api/patches/{slug}` returns `409` naming finalized playsets or campaign records pinning the patch.
  - `has_unapplied_changes` (matching base IDs + pins, flagging differing pins) and `import_from_dlc_load` / `import_from_sqlite` reverse-mapping `codex_frozen_*` IDs.
  - `error_log_capture` matches `codex_frozen_*` IDs from `dlc_load.json` back to base IDs, stores base `owner_enabled`, attributes lines pointing into the frozen store root, and skips live patch checks when pinned.
  - `LastAppliedRecord.frozen_refs` and `CampaignRecord.frozen_refs` round-trip through `campaign_records.json` and auto-link.
  - `resolve_campaign_match`:
    - pre-Finalize record with no pins reuses finalized playset with matching mod IDs and sets `adopt_playset_pins=True`;
    - record with conflicting pin does **not** reuse that playset;
    - `build_campaign_playset_slug_and_name` mints a new slug when existing binding is finalized.
  - `load_skipped_frozen_items` / `save_skipped_frozen_items` round-trip, plus unreadable guard file failing closed.
- **Run:**
  - Focused first pass: `python -m pytest -q tests/test_frozen_core_integration.py tests/test_error_log_diff.py tests/test_saves_api.py tests/test_auto_disable_patches.py`
  - Required gate: `ruff check stellaris_codex tests` and full `python -m pytest -q`
