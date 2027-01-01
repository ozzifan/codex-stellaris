# Phase 2 Plan: Indexing, Cache Keys, Patch Isolation, Apply/Resume & Steam Launch Guard

**Spec:** `docs/specs/2027-01-01-finalize-playset-and-frozen-mods-design.md` (§2, §5.2, §5.3, §5.4, §6)  
**Phase:** 2 of 4 (`core-integration`)  
**Base HEAD:** `2221194` (Phase 1 committed on `feat/finalize-playset-and-frozen-mods`)  
**Goal:** Wire frozen-mod resolution into indexing, cache keying, patch deploy/undeploy/staleness/auto-disable, `error_log_capture`, `has_unapplied_changes`/imports, `playsets/saves.py` (`LastAppliedRecord` / `CampaignRecord` pins + `resolve_campaign_match` + `build_campaign_playset_slug_and_name`), and persisted `last_apply_skipped_frozen` Steam-launch guard state.

---

## Step 1: Playset-Aware Descriptor Helper & Cache Keys (`frozen_mods.py`, `index/cache.py`, `api/state.py`)
- **File:** `stellaris_codex/frozen_mods.py`
  - Add `resolve_descriptors_for_playset(playset: Playset | None, live_descriptors: Mapping[str, ModDescriptor], store_root: Path, *, compat_version: str | None = None) -> tuple[dict[str, ModDescriptor], list[str]]`:
    - Start with `resolved = dict(live_descriptors)`.
    - If `playset is None`, return `(resolved, [])`.
    - For each mod item with `item.registry_id` and `item.frozen_ref`:
      - Validate `frozen_ref` via `validate_frozen_ref`.
      - If snapshot `meta.json` exists under `<store_root>/<store_key>/<digest>/`, load via `load_frozen_descriptor(store_root, store_key, digest, item.registry_id, compat_version=compat_version)` and set `resolved[item.registry_id] = frozen_desc` (even when the live mod is absent from `live_descriptors`!).
      - If snapshot is missing, **remove** `item.registry_id` from `resolved` (so indexing/audit/Apply never silently fall back to the live mod!) and record a missing-snapshot warning string.
  - Add `map_dlc_or_launcher_id(registry_id: str) -> tuple[str, str | None]`:
    - Uses `parse_frozen_descriptor_id(registry_id)`: if frozen, returns `(base_registry_id, frozen_ref)`; else returns `(registry_id, None)`.
  - Add persisted Steam-launch guard helper (`<data_root>/frozen_launch_guard.json`):
    - `load_skipped_frozen_items(data_root: Path) -> list[str]` (missing/unreadable returns `[]`, never raises).
    - `save_skipped_frozen_items(data_root: Path, skipped: Sequence[str]) -> None` (atomic JSON write; removes file when `skipped` is empty).
- **File:** `stellaris_codex/index/cache.py`
  - `build_or_load_layer_manifest` already takes `layer_key: str`. Define helper `layer_cache_key(registry_id: str, frozen_ref: str | None) -> str`:
    - Returns `registry_id` when `frozen_ref is None`.
    - Returns `f"{registry_id}@frozen:{frozen_ref}"` when `frozen_ref` is set.
  - Verify `cache_filename(layer_key)` handles `@`/`:` cleanly (it hashes `layer_key` via SHA-256 — double check before editing).
- **File:** `stellaris_codex/api/state.py`
  - In `CodexState`:
    - Add helper `effective_descriptors_for_playset(playset: Playset | None) -> tuple[dict[str, ModDescriptor], list[str]]` using `resolve_frozen_root(self.data_root)` and `resolve_descriptors_for_playset(...)`.
    - Track `self.frozen_snapshot_warnings: list[str]` and `self.frozen_root_notice: str | None`.
    - In `_maybe_auto_disable_missing_dep_patches` (line 549): return `[]` immediately when `ps.finalized` is `True` (before `auto_disable_patches_with_missing_sources` and before `reconcile_missing_dep_overrides`). When unfinalized with pinned items, pass `effective_descriptors` from `effective_descriptors_for_playset(ps)`.
    - In `resolve_active` (lines 750–795):
      - Use `effective_descriptors_for_playset(active_ps)` instead of `self.descriptor_map`.
      - Key `self.mod_manifests` and `build_or_load_layer_manifest(..., layer_key=...)` by `layer_cache_key(item.registry_id, item.frozen_ref)` so switching Live ↔ Frozen (or between two frozen digests) never reuses the wrong manifest.
      - Include `frozen_snapshot_missing` warnings and game-version drift warning (comparing `active_ps.finalized_game_version` against **installed** `self.paths.game_version`, never `effective_game_version()`) in `status_payload()`.
    - In `has_unapplied_changes`: reverse-map `dlc_load.json` IDs via `map_dlc_or_launcher_id` and compare both ordered base `registry_id` list AND `frozen_ref` pin dict against the active playset's enabled mods.
    - Expose `last_apply_skipped_frozen` from `load_skipped_frozen_items(self.data_root)` in `status_payload()`.

## Step 2: Patch Deploy, Undeploy & Staleness Isolation (`patch/deploy.py`, `patch/staleness.py`)
- **File:** `stellaris_codex/patch/deploy.py`
  - In `deploy_patch` (lines 192–225): load the active playset **first** (before touching `<user_dir>/mod/`). If `playset is not None and playset.finalized`, still update the live `<user_dir>/mod/codex_patch_<slug>/` copy, **skip** mutating `playset` and `save_playset`, and include `"finalized_playsets_keeping_frozen": [...]` in the returned dict (listing all finalized playsets that contain `registry_id`).
  - In `undeploy_patch` (lines 263–278): load the active playset **first**. If `playset is not None and playset.finalized`, remove only the live `<user_dir>/mod/codex_patch_<slug>/` and `.mod` file; **skip** removing the item from the finalized playset or touching any frozen snapshot. Also report any finalized playsets still pinning the patch.
- **File:** `stellaris_codex/patch/staleness.py`
  - Ensure callers can pass the playset-resolved `descriptors` dict (from `resolve_descriptors_for_playset`) so staleness and missing-source checks for pinned patches compare against pinned mod versions, not live Workshop files. (No signature break if `descriptors` is already accepted as `Mapping[str, ModDescriptor]`.)

## Step 3: Reverse-Mapping in `error_log_capture.py`
- **File:** `stellaris_codex/api/error_log_capture.py` (lines 187–207)
  - Add helper `_parse_dlc_enabled_with_pins(dlc_enabled: list[str]) -> tuple[list[str], dict[str, str]]` using `map_dlc_or_launcher_id`.
  - Compare both base `enabled_mod_ids` AND `frozen_refs` against `last_applied` and `active_ps` so applied frozen playsets still archive `last_run` error-log baselines (and never falsely match a playset with different pins).

## Step 4: Campaign Record Pins, Matching & Finalized-Playset Protection (`playsets/saves.py`)
- Add `frozen_refs: dict[str, str] = field(default_factory=dict)` to **both** `LastAppliedRecord` and `CampaignRecord`.
- Update all named-field parse/write sites in `stellaris_codex/playsets/saves.py`:
  - `_parse_last_applied` (lines 521–544): accept optional `frozen_refs` (dict of `str -> str`, default `{}`).
  - `_parse_campaign_record` (lines 547–574): accept optional `frozen_refs` (default `{}`).
  - `CampaignRecordStore.save` (lines 703–726): write `frozen_refs` for both `last_applied` and each campaign record.
  - Auto-link creation (lines 1067–1077): copy `frozen_refs=dict(src.frozen_refs)`.
- Update `build_campaign_playset_slug_and_name` (lines 800–821):
  - Accept optional `existing_is_finalized: bool = False` (or check `by_slug[existing_binding].finalized`): when the bound campaign playset is finalized, do **not** return its existing slug when rebuilding a non-matching playset — mint a fresh unique slug and name.
- Update `resolve_campaign_match` (lines 823–910):
  - For `"recorded_playset"` (line 876): compare base `enabled_mod_ids` AND pin compatibility: a pin differs **only** when `candidate.frozen_refs` has a pin for that mod that differs from the playset item's `frozen_ref`. If mod IDs match and `candidate.frozen_refs` has no pin for that mod (e.g., pre-Finalize campaign records), reuse the playset and flag `adopt_playset_pins = True` (so Resume can adopt the playset's pins into the record).
  - Resolve `installed_target_ids` / `missing_mod_names` against the playset's pinned descriptors when matching a pinned playset or `candidate.frozen_refs` (not live `descriptor_map` alone).

## Step 5: Tests & Verification
- **New:** `tests/test_frozen_core_integration.py` covering:
  - `resolve_descriptors_for_playset`: pinned item resolves from snapshot even when live mod is deleted; missing snapshot is excluded from resolved map and emits a warning (never falls back to live).
  - `layer_cache_key` distinguishes Live vs. Frozen and two different frozen digests inside `state.mod_manifests` and `index/cache.py`.
  - `_maybe_auto_disable_missing_dep_patches` returns early on finalized playsets (does not alter `items` or `missing_dep_override_patch_ids`).
  - `deploy_patch` and `undeploy_patch` on finalized active playset leave the playset and frozen snapshot untouched and return `finalized_playsets_keeping_frozen`.
  - `error_log_capture` matches `codex_frozen_*` IDs from `dlc_load.json` back to base IDs and compares pins.
  - `LastAppliedRecord.frozen_refs` and `CampaignRecord.frozen_refs` round-trip through `campaign_records.json` and auto-link.
  - `resolve_campaign_match`:
    - pre-Finalize record with no pins reuses finalized playset with matching mod IDs;
    - record with conflicting pin does **not** reuse that playset;
    - `build_campaign_playset_slug_and_name` mints a new slug when existing binding is finalized and doesn't match.
  - `load_skipped_frozen_items` / `save_skipped_frozen_items` persistence round-trip.
- **Run:**
  - Focused first pass: `python -m pytest -q tests/test_frozen_core_integration.py tests/test_error_log_diff.py tests/test_saves_api.py tests/test_auto_disable_patches.py`
  - Required gate: `ruff check stellaris_codex tests` and full `python -m pytest -q`
