# Phase 2 Plan: Fork Engine, `POST /api/mods/fork`, Upstream Tracking & Active Fork Stand-Ins

**Spec:** `docs/specs/2027-01-01-fork-mod-and-whole-file-patch-design.md` (§2.3)  
**Phase:** 2 of 4 (`fork-engine-and-standins`)  
**Base HEAD:** Phase 1 (`bce5be2`) on `feat/fork-mod-and-whole-file-patch`  
**Goal:** Implement the standalone single-mod fork engine (`stellaris_codex/mod_fork.py`), startup stale `.codex_fork_*.partial` sweep, `POST /api/mods/fork` (with atomic-ish commit under `state._lock`, accepted-conflict fingerprint preservation, `pre_fork` snapshot, `enabled`/`note` preservation, and `load_after` link copying keeping originals intact), `POST /api/mod-records/{registry_id:path}/upstream-checked`, upstream update badges and Steam refresh/sync ID lists, and wire `active_fork_upstream_map` into all four staleness/auto-disable call sites, baseline dependency checks, and expected-conflict labels.

---

## Step 1: Standalone Fork Engine (`stellaris_codex/mod_fork.py`)
- Create `stellaris_codex/mod_fork.py` (zero FastAPI imports):
  - Reuse `STALE_PARTIAL_SECONDS` (`3600.0`), `_long_path`, `_collect_source_files`, `_copy_and_hash_lp`, `_stat_signature`, `_rmtree_lp` from `frozen_mods.py`; `_format_mod_descriptor` from `formats/workshop_sync.py`; `parse_descriptor_text` from `formats/descriptor.py`; `_validate_safe_relpath` from `patch/materializer.py`; `validate_slug` from `playsets/store.py`; `slugify_name`, `rename_with_retry`, `atomic_write_text` from `utils.py`.
  - **Slug rules (`resolve_fork_slug`):**
    - Fallback when `slugify_name` produces empty or generic `"codex-item"`: `f"fork-{workshop_id}"`.
    - Validate requested or derived slug with `validate_slug` (`^[a-z0-9][a-z0-9_-]*$`) and cap length at `64`.
    - Reject prefixes `ugc_`, `codex_patch_`, `codex_frozen_` and Windows reserved device names (`con`, `prn`, `aux`, `nul`, `com1`–`com9`, `lpt1`–`lpt9`, case-insensitive, with or without extension) with `ForkValidationError`.
    - Reject existing `<user_dir>/mod/<slug>` or `<user_dir>/mod/<slug>.mod` with `ForkConflictError`, explicitly naming when `<slug>/` exists without a `.mod` descriptor.
  - **Stale staging sweep (`sweep_stale_fork_partials(mod_dir, *, now=None)`):**
    - Remove `.codex_fork_*.partial` directories older than `STALE_PARTIAL_SECONDS` (ignoring symlinks).
  - **Descriptor reader (`read_source_descriptor_text`):**
    - Live loose Workshop mod: read `<source>/descriptor.mod` when present, else `<user_dir>/mod/ugc_<wid>.mod`.
    - Archive mod (`.zip` / `.bin`): read `descriptor.mod` from **inside the archive** (matching `formats/workshop_sync.py`).
    - Frozen snapshot (loose or archive): read `descriptor.mod` from snapshot `content/` (or inside `content/<archive>`).
  - **Free-space check:** Compare total source size (uncompressed sum of zip members for archives) against `shutil.disk_usage(user_dir / "mod").free` and raise `ForkValidationError` if insufficient.
  - **True-copy staging (`stage_fork_folder`):**
    - Never hard-link; always stream-copy via `_copy_and_hash_lp` (loose) or extract via `zipfile.ZipFile` (`.zip` / `.bin`).
    - For zip extraction: validate every entry path with `_validate_safe_relpath` **and** reject symlink entries (`stat.S_ISLNK(info.external_attr >> 16)`).
    - Verify source stat signature unchanged for live sources.
    - Render `<partial>/descriptor.mod` via `_format_mod_descriptor(..., remote_file_id=None)` preserving `name` (defaulting to `"<Name> (Fork)"`), `version`, `tags`, `dependencies`, `picture`, `supported_version`, and every `replace_path`.
    - On any error during staging, delete `.partial` and re-raise.
  - **Commit helpers:**
    - `commit_fork_folder(partial_dir, target_dir)` via `rename_with_retry`.
    - `write_fork_descriptor(user_dir, slug, rendered_descriptor, target_dir)` writing `<user_dir>/mod/<slug>.mod` with plain POSIX `path=` and **no** `remote_file_id` and **no** `\\?\` prefix.
  - **Fresh ACF timestamp helper:** Parse `appworkshop_281990.acf` fresh via existing `formats/vdf.py` helpers for live fork `upstream_updated` (preferring ACF `installed_time`, then `latest_time`, then Steam `time_updated`). For frozen forks, parse snapshot `captured_at` UTC ISO timestamp into epoch seconds.

## Step 2: Startup Sweep (`stellaris_codex/api/state.py`)
- In `_sweep_stale_tmp_files()` (lines 193–207), also call `sweep_stale_fork_partials(self.paths.user_dir / "mod")` when `self.paths.user_dir is not None` and `not self.read_only`.

## Step 3: `POST /api/mods/fork` (`stellaris_codex/api/schemas.py`, `stellaris_codex/api/routers/playsets.py`)
- Add `ForkModRequest` (`registry_id: str`, `custom_name: str | None = None`, `slug: str | None = None`, `swap_in_active_playset: bool = True`).
- Implement `POST /api/mods/fork`:
  1. Pre-flight outside `state._lock`: refuse `403` if `state.read_only`, `409` if Paradox/Stellaris running, `400`/`404` if not a Workshop mod or missing on disk (or `409` if pinned snapshot is invalid/missing). Resolve slug, check free space, sweep stale `.codex_fork_*.partial`.
  2. Stage copy outside `state._lock` (true copy, reading `descriptor.mod` from source/archive/snapshot `content/`). Record `source_frozen_ref` and `source_kind` (`"live"` / `"frozen"`).
  3. Acquire `state._lock`:
     - Recheck Paradox/Stellaris running status first: if running now, remove `.partial` and return `409`.
     - Recheck active playset swap eligibility (requested, upstream present, not `finalized`, `frozen_ref` unchanged). If not eligible, set `swapped_in_playset = False` and explicit `swap_skipped_reason`.
     - Commit rename (`.partial` → `<slug>`) and write `<slug>.mod`. From this point on, **always return HTTP `200`** with `failed_step` (`"descriptor"`, `"records"`, or `"swap"`) if a later step fails.
     - Under `mod_records.json.lock`: write the fork's own record (`upstream_workshop_id`, `upstream_registry_id`, `upstream_updated`, `forked_at`), copy `notes`, `load_after`, and `dismissed` (skipping self-link), and **copy** (never move) other mods' `load_after` links targeting `upstream_registry_id` to also target `mod/<slug>.mod` (cycle-safe via existing cycle detection, respecting `MAX_LINKS_PER_MOD`, returning `copied_links_count`, `skipped_cycle_copies`, `skipped_limit_copies`).
     - When eligible to swap:
       - Recompute accepted-conflict fingerprints in `playsets/.triage/<active_slug>.json` with `mod/<slug>.mod` substituted for `upstream_registry_id` and add them (keeping old ones for Undo).
       - Call `state.store.create_snapshot(active_slug, reason="pre_fork", label=f"Before forking {source_desc.name}")`.
       - Replace `upstream_registry_id` with `mod/<slug>.mod` at the exact same index preserving `enabled` and `note`, clearing `frozen_ref`.
       - Call `state.store.save_playset(ps, create_auto_snapshot=False)`.
  4. Trigger `state.start_background_reindex()`; if it returns `False`, append a warning that the fork will appear after the current reindex finishes.
  5. Return `{ registry_id, slug, name, path, upstream_workshop_id, source_kind, swapped_in_playset, swap_skipped_reason, failed_step, copied_links_count, skipped_cycle_copies, skipped_limit_copies, warnings, active_playset, launcher_notice }`.

## Step 4: Upstream Update Badges, Mark Checked & Steam Refresh IDs (`stellaris_codex/api/routers/mod_records.py`, `stellaris_codex/api/routers/playsets.py`)
- In `_build_records_payload` (`api/routers/mod_records.py`):
  - For any record with `upstream_workshop_id` and `upstream_updated is not None`, compute `upstream_current_updated` as the max of available Steam `time_updated`, ACF `latest_time`, and ACF `installed_time`.
  - Include `upstream_workshop_id`, `upstream_registry_id`, `upstream_updated`, `forked_at`, `upstream_update_available` (`bool`), and `upstream_current_updated` on each mod record DTO.
- Add `POST /api/mod-records/{registry_id:path}/upstream-checked`:
  - Refuse `403` when `state.read_only`.
  - Return `404` if record has no `upstream_workshop_id`.
  - Compute the same max timestamp (parsing ACF fresh). Return `409` if no current timestamp is known.
  - Update `upstream_updated` and return updated `ModRecordsResponse`.
- In `POST /api/steam/refresh` and `POST /api/steam/sync-workshop` (`api/routers/playsets.py`):
  - Merge all `upstream_workshop_id` values from `state.record_store` into the Workshop ID list passed to `fetch_published_file_details`.

## Step 5: Active Fork Stand-In Across All 4 Call Sites + Dependencies + Expected Conflicts
- Pass `fork_upstream_map = active_fork_upstream_map(playset, records)` into:
  1. `stellaris_codex/patch/staleness.py`: update `auto_disable_patches_with_missing_sources`, `reconcile_missing_dep_overrides`, and `check_entry_staleness` (exact `entry.source_registry_id` first, then fall back to fork's layer for steps 4–6 and hash the fork's copy).
  2. Call site 1: `stellaris_codex/api/state.py` (`_maybe_auto_disable_missing_dep_patches`).
  3. Call site 2: `stellaris_codex/api/routers/playsets.py:467, 475` (`update_playset`).
  4. Call site 3: `stellaris_codex/api/routers/patches.py:129` (`get_patch`).
  5. Call site 4: `stellaris_codex/validate/baseline.py:556` (`audit_baseline` patch staleness check).
- In `stellaris_codex/validate/baseline.py` (`_check_dependencies`): treat an enabled fork as satisfying dependencies referencing its upstream's `registry_id` or display name.
- In `stellaris_codex/api/routers/conflicts.py:109-132` (`_declared_dependency_layers`): let an active fork also match its upstream's display name (without `"(Fork)"`) so expected-conflict labels are preserved.

## Step 6: Tests & Verification
- Add `tests/test_mod_fork.py` covering:
  - Loose mod (`descriptor.mod` over stale `ugc_<id>.mod`), `.zip`/`.bin` archive extraction with drifted `replace_path`, path traversal & `ZipInfo` symlink rejection.
  - Frozen snapshot fork (true copy, never hard-linked, `captured_at` timestamp).
  - Fresh ACF installed time vs. newer Steam `time_updated`, `upstream-checked` (`200` and `409`).
  - Copying (not moving) other mods' `load_after` links so a second playset keeps its link order; cycle/limit skips.
  - Upstream-sourced patch stays enabled across all 4 call sites and hashes the fork's layer.
  - Accepted-conflict fingerprints preserved after swap (old ones kept for Undo).
  - Baseline dependency check & expected-conflict label stand-in (including last-in-load-order tie-break for two forks).
  - `/api/steam/refresh` and `/api/steam/sync-workshop` include `upstream_workshop_id`.
  - Slug rules, `fork-<wid>` fallback, folder-without-descriptor `409`, free-space check, startup stale sweep.
  - Finalized / upstream-absent / `frozen_ref`-drift return `200` with `swapped_in_playset=False` and `swap_skipped_reason`; post-rename failure returns `200` with `failed_step` and keeps record; `enabled` & `note` preserved; `pre_fork` snapshot with no duplicate `auto_edit`; running process `409`; `read_only` `403`.
- Update `tests/test_api.py` route count (`+2`: `POST /api/mods/fork`, `POST /api/mod-records/{registry_id:path}/upstream-checked`).
- Run `ruff check stellaris_codex tests` and `python -m pytest -q`.
