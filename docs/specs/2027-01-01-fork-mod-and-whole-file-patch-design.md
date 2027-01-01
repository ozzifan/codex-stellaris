# Design Spec: Fork Single Mod, Whole-File Patch UI, Finalize Progress Bar & Update Launcher (`Q4b`)

**Date:** 2027-01-01  
**Status:** Updated after spec review (checked against `main` `f4f6b9d`, ready for planning)  
**Target Branch:** `feat/fork-mod-and-whole-file-patch` (branched from `main` `f4f6b9d`)  
**Roadmap Item:** `Q4b` (combined spec covering Fork Single Mod, Whole-File Patch UI, Finalize Progress Bar, and the `Direct Executable` / `Update Launcher` menu tweak)

---

## 1. Goals & Non-Goals

### Goals
1. **Finalize progress bar:** While `POST /api/playsets/{slug}/finalize` is running (a 28 GB first-time snapshot can take ~2 minutes outside `state._lock`), show a live progress bar **inside the open Finalize confirmation dialog** (plus an optional compact indicator in `TopBar.tsx`) reporting `done_mods / total_mods`, `done_bytes / total_bytes`, and the current mod name, with chunk-level progress for single-file archives and hash passes.
2. **Fork a single Workshop mod:** Copy one Steam Workshop mod (from the version the playset item uses — live Workshop or pinned frozen snapshot — extracting `.zip`/`.bin` archives to loose files) into `<user_dir>/mod/<local_slug>/` with a matching `<user_dir>/mod/<local_slug>.mod` descriptor that omits `remote_file_id` (so Workshop sync ignores it). When `swap_in_active_playset=True`, the active playset is not finalized, and the upstream mod is in the active playset, swap it in at the exact same load-order position (inheriting `enabled` and `note`, preserving accepted conflicts); otherwise create the fork and skip the swap with a clear `swap_skipped_reason`. Copy the upstream mod's `notes`, `load_after`, and `dismissed` entries in `mod_records.json` onto the new fork, **copy other mods' `load_after` links that target the upstream mod so they also target the fork while keeping the originals** (cycle-safe, respecting `MAX_LINKS_PER_MOD`, reporting counts), let an active fork stand in for its upstream in patch staleness, auto-disable, dependency checks, and expected-conflict labels, and store upstream tracking metadata on the fork record so Codex can flag future upstream author updates.
3. **Whole-file patch UI entry point:** Let users browse/search any installed mod's files (both text and binary, hiding non-mod files such as `descriptor.mod`) from either the **Mod Inspector drawer** or **Patch Builder** and add any file into a Codex patch as a `tier="file"` (`rule="LOAD_ORDER"`) override at its exact original path — unlocking whole-file fixes for `MERGE` (`common/on_actions`), `FIOS_TRUNCATE` (`common/solar_system_initializers`), and other folders without needing a full mod fork.
4. **Reframe Launch menu:** Make **`Direct Executable`** (`EXE`) the top/default option in the **Launch Stellaris** dropdown, and reframe **`Launch via Steam`** as **`Update Launcher`** (`Launcher`) — warning clearly with a confirm dialog when `last_apply_skipped_frozen` is non-empty and allowing the user to proceed via an explicit `LaunchRequest.force` flag.
5. **`.gitignore` cleanup:** Add `/frozen_mods/` and `/frozen_launch_guard.json` to `.gitignore`.

### Non-Goals
- Automatic merging of upstream Workshop updates into an existing fork (we only *flag* that upstream updated; diffing Old Upstream → New Upstream belongs to `Q6`).
- Forking non-Workshop local mods, Codex patches, or mutating a finalized playset without un-finalizing first.
- Deleting or modifying the original Workshop mod folder or its `ugc_<id>.mod` descriptor.
- Freezing local mods (including forks) on Finalize: local mods are not frozen, so a fork stays editable even in a finalized playset.
- Rewriting historical campaign records for a swapped fork (pre-fork saves continue to resolve via `recorded_order`, which is noted in `ForkModModal`).

---

## 2. Backend Design

### 2.1 Finalize Progress Bar (`stellaris_codex/frozen_mods.py`, `stellaris_codex/api/routers/frozen_mods.py`, `stellaris_codex/api/app.py`)
- Add an optional `on_progress: Callable[[int, str], None] | None = None` callback to `freeze_version(...)`, `_copy_and_hash_lp`, and `_sha256_file_lp` (both already loop in 1 MiB chunks) so even a single multi-GB `.zip`/`.bin` archive mod or re-freeze hash pass keeps the bar moving smoothly.
- Maintain a lightweight lock-protected in-memory `_finalize_progress` dict in `stellaris_codex/api/routers/frozen_mods.py`:
  ```json
  {
    "active": true,
    "slug": "main-pack",
    "done_mods": 42,
    "total_mods": 180,
    "done_bytes": 13314398617,
    "total_bytes": 30064771072,
    "current_mod": "Gigastructural Engineering"
  }
  ```
  Reset to `{"active": false, ...}` in a `finally:` block so completion or error always clears it.
- Expose `GET /api/frozen-mods/progress` (read-only).
- **Readiness gate (`stellaris_codex/api/app.py:104`):** `_readiness_gate` matches `/api/frozen-mods` **exactly**, not by prefix. Explicitly add `"/api/frozen-mods/progress"` to the exemption set so polling works while indexing runs.

### 2.2 Launch Guard Override (`stellaris_codex/api/schemas.py`, `stellaris_codex/api/routers/system.py`)
- Add `force: bool = False` to `LaunchRequest` (`stellaris_codex/api/schemas.py:39-40`).
- In `POST /api/launch` (`stellaris_codex/api/routers/system.py:120-125`), enforce the `load_skipped_frozen_items` HTTP `409` guard when `req.mode == "steam" and not req.force`. When `req.force` is `True` (sent only after the user confirms the **Update Launcher** warning dialog), skip the `409` guard and open the launcher URI so the user can register the new frozen mods.

### 2.3 Fork a Single Mod (`stellaris_codex/mod_fork.py`, `stellaris_codex/playsets/mod_records.py`, `stellaris_codex/api/routers/playsets.py`)

#### Data Model & Persistence (`stellaris_codex/playsets/mod_records.py`)
Extend `ModRecordData` with optional fields (backward compatible with existing `mod_records.json` files — default `None`, omitted when `None`):
- `upstream_workshop_id: str | None = None`
- `upstream_registry_id: str | None = None`
- `upstream_updated: int | None = None` (epoch seconds recorded at fork time; see *Version to Fork* below)
- `forked_at: str | None = None` (UTC ISO timestamp)

Keep `SCHEMA_VERSION = 1` because all new fields are optional with `None` defaults.
- **Explicit serialization & parsing:** Both the record parser and writer in `mod_records.py` drop unknown keys, so explicitly read and write all four new fields.
- **Do not drop fork-only records:** Define a helper `_has_record_data(rec: ModRecordData) -> bool` checking `bool(rec.load_after or rec.dismissed or rec.notes or rec.upstream_workshop_id or rec.upstream_registry_id or rec.upstream_updated is not None or rec.forked_at)`. Use it in `_write_records_locked`, `remove_link`, `set_notes`, and `delete_mod_and_inbound_links` so a fork with no notes, links, or dismissed entries never loses its upstream metadata.

#### Version to Fork, Descriptor Source & True Copy
- **Which version to fork:** If the active playset item has a `frozen_ref`, fork **that frozen snapshot** (via `resolve_descriptors_for_playset` / snapshot `content/`) so the fork matches what the playset actually plays (even after un-finalizing keeps pins). Record `source_frozen_ref` before copying. Otherwise fork the **live Workshop mod**.
- **True copy only:** Always make a real independent copy of every file (`shutil.copy2` / `_copy_and_hash_lp`), **never** a hard link, so editing the fork can never mutate a frozen snapshot or Workshop file.
- **Descriptor metadata source:**
  - **Live loose Workshop mod:** Read `descriptor.mod` directly from inside the mod folder when present (falling back to `ugc_<id>.mod` if absent). Workshop sync reports drift in `ugc_<id>.mod` without rewriting it, so `ugc_<id>.mod` can have stale `replace_path` entries.
  - **Archive Workshop mod (`.zip` or `.bin`):** Read `descriptor.mod` from **inside the archive** (matching `formats/workshop_sync.py:186-229`).
  - **Frozen snapshot (loose or archive):** Read `descriptor.mod` from inside the snapshot's `content/` directory (or from inside `content/<archive>` for archive snapshots).
- **Archives:** Extract **both `.zip` and `.bin` archives** (Codex reads both as zip) into loose files inside `<user_dir>/mod/<slug>/` so the user can edit them directly. Validate every zip member path with `_validate_safe_relpath` **and** explicitly reject symlink entries by checking `ZipInfo.external_attr` (`stat.S_ISLNK(info.external_attr >> 16)`), since `_validate_safe_relpath` does not check symlink flags.
- **`upstream_updated` at fork time:**
  - When forking a **live Workshop mod**: parse `appworkshop_281990.acf` **fresh at fork time** (do not rely on cached `state.acf_installed_times`, which may lag behind a Steam update earlier in the session) and record the ACF **installed** time. Fall back to fresh ACF `latest_time` or Steam `time_updated` only if `installed_time` is unavailable.
  - When forking a **frozen snapshot**: parse the snapshot's `captured_at` UTC ISO timestamp into epoch seconds and store that as `upstream_updated` (so any newer Steam version after capture is flagged).

#### Slug Rules, Free-Space Check & Staging Cleanup (`stellaris_codex/mod_fork.py`, `stellaris_codex/api/state.py`)
- Fallback slug when `slugify_name` produces empty or generic `codex-item` (e.g. non-Latin mod names): `f"fork-{workshop_id}"`.
- Validate request-supplied `slug` using `validate_slug` (`playsets/store.py:57`, `^[a-z0-9][a-z0-9_-]*$`) with a maximum length of `64` characters.
- Refuse slugs starting with `ugc_`, `codex_patch_`, or `codex_frozen_`, and refuse Windows reserved device names (`con`, `prn`, `aux`, `nul`, `com1`–`com9`, `lpt1`–`lpt9`, case-insensitive, with or without extension) with HTTP `400`.
- Refuse HTTP `409` if `<user_dir>/mod/<slug>` or `<user_dir>/mod/<slug>.mod` already exists. When `<user_dir>/mod/<slug>` exists **without** `<user_dir>/mod/<slug>.mod` (e.g. interrupted prior fork), state that clearly in the `409` error message.
- **Free-space pre-flight:** Compare total source size (or estimated uncompressed size for archives) against `shutil.disk_usage(user_dir / "mod").free` and refuse with a clear message before copying if free space is insufficient.
- **Stale `.partial` cleanup:** Sweep `.codex_fork_*.partial` folders older than `STALE_PARTIAL_SECONDS = 3600.0` (reusing the constant from `frozen_mods.py:93`) both at the start of each fork **and** at startup next to `_sweep_stale_tmp_files` (`stellaris_codex/api/state.py:193`).

#### Locking, Ordering & Partial-Failure Semantics
1. **Pre-flight checks (outside `state._lock`):**
   - Refuse when `state.read_only` (`403`).
   - Refuse when Stellaris or Paradox Launcher is running (`409`).
   - Refuse when source mod is not a Workshop mod (`remote_file_id` missing) or is missing on disk (`400` / `404`).
   - Run slug validation, exists check, and free-space check.
   - Determine whether swap is eligible (`swap_requested = req.swap_in_active_playset`, upstream present in active playset, and active playset is not `finalized`). **Do not refuse** a fork just because the active playset is finalized or the upstream is absent — create the fork and skip the swap with a clear `swap_skipped_reason`.
2. **Stage copy outside `state._lock`:**
   - Sweep stale `.codex_fork_*.partial` folders.
   - Copy/extract source files into `<user_dir>/mod/.codex_fork_<uuid>.partial/` using `_long_path`, verify source stat signature unchanged (for live sources), and write `<partial>/descriptor.mod` via `_format_mod_descriptor(..., remote_file_id=None)` (keeping `name`, `version`, `tags`, `dependencies`, `picture`, `supported_version`, and every `replace_path`; defaulting `name` to `"<Name> (Fork)"`).
   - On any failure during staging, delete `.partial` and raise.
3. **Commit under `state._lock`:**
   - Re-acquire `state._lock`, reload the active playset, and **recheck** Stellaris / Paradox Launcher running status first. If running now, delete `.partial` and return `409` (nothing created).
   - Recheck swap eligibility: if the active playset became `finalized`, or the upstream item is no longer present, or the upstream item's `frozen_ref` changed during the copy, mark `swapped_in_playset = False` with an explicit `swap_skipped_reason` (still keep creating the fork).
   - Rename `.partial` → `<user_dir>/mod/<slug>` with `rename_with_retry`, then atomically write `<user_dir>/mod/<slug>.mod` pointing `path="<user_dir>/mod/<slug>"` (plain POSIX path, **no** `\\?\` prefix, **no** `remote_file_id`).
   - **Once the fork folder exists, always return HTTP `200`** with `swapped_in_playset`, `failed_step` (`"descriptor"`, `"records"`, or `"swap"` if a post-rename step fails), and `warnings`. Never fail with a bare 4xx/5xx leaving an untracked fork that cannot be retried.
4. **Mod records migration & copying `load_after` links (`mod_records.json`):**
   - Under `mod_records.json.lock`:
     - Always write the fork's own record first (`upstream_workshop_id`, `upstream_registry_id`, `upstream_updated`, `forked_at`), copying `notes`, `load_after`, and `dismissed` from `upstream_registry_id` (skipping any self-link).
     - **Copy (do NOT move)** other mods' `load_after` links that target `upstream_registry_id`: add a second link targeting `mod/<slug>.mod` **while keeping the original link to `upstream_registry_id`** (so every other playset still using the upstream mod retains its ordering, undoing the swap remains safe, and `swap_in_active_playset=false` never breaks other playsets). `enforce_links` already ignores targets not in the active playset.
     - Check each copied link for cycles (skip and record in `skipped_cycle_copies`) and respect `MAX_LINKS_PER_MOD` (skip and record in `skipped_limit_copies`).
     - Report `copied_links_count`, `skipped_cycle_copies`, and `skipped_limit_copies`.
5. **Accepted-conflict fingerprint preservation & playset swap (when eligible):**
   - Before swapping, inspect `playsets/.triage/<active_slug>.json` accepted conflicts: for every accepted entry referencing `upstream_registry_id`, recompute its fingerprint with `mod/<slug>.mod` substituted and add the new accepted entry (**keeping the old entries** so Undo continues to match).
   - Call `state.store.create_snapshot(active_slug, reason="pre_fork", label=f"Before forking {source_desc.name}")`, replace `upstream_registry_id` with `mod/<slug>.mod` at the **exact same index** while **preserving `enabled` and `note`** and clearing `frozen_ref`, then call `state.store.save_playset(ps, create_auto_snapshot=False)`.
6. **Reindex:** Call `start_background_reindex()`; if it returns `False` (a reindex is already running), append a warning to `warnings` noting that the fork will appear after the current reindex finishes.

#### API Endpoints
- **`POST /api/mods/fork`**
  - Body: `{ registry_id: str, custom_name?: str, slug?: str, swap_in_active_playset?: bool = true }`
  - Response: `{ registry_id: "mod/<slug>.mod", slug, name, path, upstream_workshop_id, source_kind: "live" | "frozen", swapped_in_playset, swap_skipped_reason?, failed_step?, copied_links_count, skipped_cycle_copies, skipped_limit_copies, warnings: string[], active_playset?, launcher_notice }`
  - `launcher_notice` states: `"Open the Paradox Launcher once, close it, then click Apply to Paradox again so the launcher registers this new fork."`
- **`POST /api/mod-records/{registry_id:path}/upstream-checked`** (Mark checked)
  - Computes the same maximum current timestamp used for the `"Upstream updated"` badge (`max` of available Steam `time_updated`, fresh ACF `latest_time`, and fresh ACF `installed_time`). Returns `409` if no current timestamp is known, `403` when `read_only`, and `404` if the record has no `upstream_workshop_id`. Returns the updated `ModRecordsResponse`.

#### Upstream Tracking & Refresh Integration
- In `_build_records_payload` (`stellaris_codex/api/routers/mod_records.py`):
  - For any record with `upstream_workshop_id` and `upstream_updated is not None`, compute `upstream_current_updated` as the max of available Steam `time_updated`, ACF `latest_time`, and ACF `installed_time` for `upstream_workshop_id`.
  - Expose `upstream_workshop_id`, `upstream_registry_id`, `upstream_updated`, `forked_at`, `upstream_update_available: bool`, and `upstream_current_updated: int | None` on `ModRecordDto`.
- **Steam refresh & sync ID lists:** Add every `upstream_workshop_id` from `mod_records.json` to the Workshop ID lists in **both** `/api/steam/refresh` and `/api/steam/sync-workshop` (so unsubscribing from the upstream mod does not stop update checks).

#### Active Fork Stand-In Across Codex Subsystems
Build one shared helper `active_fork_upstream_map(playset, records) -> dict[str, str]` mapping `upstream_registry_id -> fork_registry_id` for enabled forks in the playset. If **two** enabled forks share the same `upstream_registry_id`, pick the one appearing **last in load order** (matching Stellaris's winning layer order).
1. **Patch staleness & auto-disable (`stellaris_codex/patch/staleness.py`, `stellaris_codex/api/state.py`, `stellaris_codex/api/routers/playsets.py`, `stellaris_codex/api/routers/patches.py`, `stellaris_codex/validate/baseline.py`):**
   - Pass the stand-in map from **all four call sites** (`api/state.py`, `api/routers/playsets.py:467,475`, `api/routers/patches.py:129`, and `validate/baseline.py:556`).
   - Treat a tracked source `upstream_registry_id` as present when an enabled fork has it as `upstream_registry_id` in `auto_disable_patches_with_missing_sources`, `reconcile_missing_dep_overrides`, and `check_entry_staleness`.
   - In `check_entry_staleness` (`patch/staleness.py:300-308`), check exact `entry.source_registry_id` first; if absent, fall back to the fork's layer for steps 4–6 and hash the fork's copy.
2. **Baseline dependency checks (`stellaris_codex/validate/baseline.py`):**
   - In `_check_dependencies`, let an enabled fork stand in for its `upstream_registry_id` so the audit does not advise enabling the disabled upstream beside its fork.
3. **Expected-conflict labels (`stellaris_codex/api/routers/conflicts.py:109-256`):**
   - Let an active fork stand in for its upstream's name/ID when matching declared dependencies so expected-conflict labels are not lost because the fork's display name ends with `"(Fork)"`.

### 2.4 Whole-File Patch Backend (`stellaris_codex/api/routers/playsets.py`, `stellaris_codex/api/routers/patches.py`)
1. **List files inside any mod:**
   - Add `GET /api/mods/files?registry_id=<id>&search=<q>&limit=500`.
   - Resolve the mod from `effective_descriptors_for_playset(active_ps)`. If the item is pinned and its snapshot is missing/invalid, **return HTTP `409`** with the frozen warning (never fall back to live `state.descriptor_map`). For non-pinned mods, look up `state.descriptor_map`.
   - When the mod is an enabled layer in `state.world_index`, serve the file list from `state.mod_manifests[...].files` (already indexed for loose and zip, non-mod files skipped). Walk disk / zip only otherwise.
   - Hide any path where `is_non_mod_relpath(relpath)` is `True` (e.g. `descriptor.mod`, `.codex_managed`).
   - Determine `is_text` **by file extension** (fast; never reads every file just to list a mod).
   - Returns `{ registry_id, total_count, truncated, files: [{ relpath, size, is_text }] }`.
2. **Create a whole-file patch entry (text or binary):**
   - Add `POST /api/patches/{slug}/entries/from-mod`.
   - Body: `{ source_registry_id: str, source_relpath: str, replace: bool = false }` (no `target_filename` override — a whole-file override only works at its exact original path; putting it under another name in `MERGE`/`DUPL` runs it twice, and in `solar_system_initializers` it can remove systems).
   - Validate `source_relpath` with `_validate_safe_relpath` and reject (`400`) when `is_non_mod_relpath(source_relpath)` is `True`.
   - Reject missing/invalid pinned snapshots with `409` (no live fallback).
   - Always force `tier = "file"`, `rule = "LOAD_ORDER"`, and `target_filename = source_relpath`.
   - **Size caps:** Refuse HTTP `400` if a text file exceeds `32 MB` or a binary file exceeds `256 MB`.
   - **Entry ID:** Use the existing workspace formula `sha256(f"file:{category}:{key}".encode("utf-8")).hexdigest()[:16]` where `category` is the normalized parent folder and `key` is the lowercase normalized `source_relpath` (compatible with `patch/workspace.py`'s `^[a-z0-9][a-z0-9_-]*$` validation and filenames).
   - **Duplicate detection:** Check resolved `relpath` across **all existing `tier="file"` entries** in the patch (regardless of how they were created). If one exists and `replace` is `False`, return HTTP `409` with structured JSON `{ detail: "...", code: "entry_exists", existing_entry_id: "..." }`. If `replace` is `True`, replace that entry's content/blob.
   - **Source tracking:** Set `source_mod`, `source_registry_id`, `source_relpath`, and `source_hash` (SHA-256 of the raw source bytes) **only when the source mod is an enabled layer of the active playset**. If the source mod is disabled/unlisted, leave `source_registry_id` and `source_hash` empty (like manual entries) so auto-disable never switches off the patch.
   - **Encoding:** Read raw bytes. Try strict UTF-8 decode (`errors="strict"`). If valid UTF-8, store as `content_kind = "text"` with decoded `content` (matching `build_patch_entry`; **no** CP1252 fallback). If not valid UTF-8, store byte-for-byte in `blobs/<entry_id>.bin` with `content_kind = "binary"`.
   - Refuse `403` when `state.read_only`.

### 2.5 `.gitignore`
- Add `/frozen_mods/` and `/frozen_launch_guard.json` to `.gitignore`.

---

## 3. Frontend Design (`web/src/`)

### 3.1 Finalize Progress Bar (`web/src/components/TopBar.tsx`, `web/src/api/client.ts`, `web/src/api/types.ts`)
- Add `getFinalizeProgress()` → `GET /api/frozen-mods/progress` and `FinalizeProgressDto`.
- While `busyAction === "finalize"`, poll `api.getFinalizeProgress()` every `500 ms` (cleaning up the interval on unmount or completion). Poll errors (e.g. transient `503`) keep the last displayed value and raise no toast.
- Render the live progress bar **inside the open Finalize confirmation dialog** (so it is never hidden behind the modal's `z-50` backdrop):
  - When `progress?.active` is `true` and `progress.total_bytes > 0`: determinate bar with percentage and label `Freezing 42/180 · 12.4 / 28.0 GB` (plus `current_mod` truncated below).
  - When `busyAction === "finalize"` but `progress?.active` is `false` (before start, after reset, or on poll failure): **indeterminate** shimmering bar labeled `"Preparing snapshot…"` — never `0%` or `100%`.

### 3.2 Launch Menu Reframe (`web/src/components/TopBar.tsx`, `web/src/App.tsx`, `web/src/api/client.ts`)
- Reorder and relabel the **Launch Stellaris** dropdown:
  1. **`Direct Executable`** (`EXE`, top/default) — starts `stellaris.exe` directly from `dlc_load.json` (already contains all mods, patches, and frozen snapshots).
  2. **`Update Launcher`** (`Launcher`, replacing **`Launch via Steam`**) — opens Paradox Launcher so it can scan new `.mod` descriptors into `launcher-v2.sqlite`.
- Update `api.launchGame(mode, force?)` to pass `force: true` when confirmed.
- When `status?.last_apply_skipped_frozen?.length > 0`, clicking **`Update Launcher`** opens a short confirmation dialog (*"Opens Paradox Launcher to register the new frozen mods. Close it without clicking Play, then click Apply to Paradox again."*) and on confirm sends `POST /api/launch` with `{ mode: "steam", force: true }`.

### 3.3 Fork Single Mod UI (`web/src/components/ModInspectorDrawer.tsx`, `web/src/components/ForkModModal.tsx`, `web/src/App.tsx`)
- In **Mod Inspector drawer**, for any installed Workshop mod (`workshopId` present, not already a fork): add a **Fork Locally…** button.
- Clicking opens `ForkModModal` showing:
  - Display name input (defaults to `"<Mod Name> (Fork)"`).
  - Slug preview (`mod/<slug>.mod`).
  - Checkbox: `"Swap into active playset at current load-order position"` (when active playset is `finalized`, set value to **`false`**, disable it, and show `"Un-finalize playset to swap in a fork — fork will still be created."`).
  - Clear notes explaining:
    - If the playset item is pinned to a frozen snapshot, that snapshot version is forked (as a true independent copy, never hard-linked).
    - `notes`, `load_after`, and `dismissed` are copied to the fork, and other mods' `load_after` links targeting the upstream mod are **copied** (originals kept for other playsets).
    - Local forks are not frozen by Finalize and stay editable.
    - Historical campaign records continue to match the original Workshop ID via `recorded_order`.
    - The original Workshop mod stays untouched.
- On submit: call `api.forkMod(...)` (sending `swap_in_active_playset: false` when finalized), show toast summarizing the swap (or `swap_skipped_reason` / `failed_step`), `copied_links_count`, any skipped cycle/limit copies, and the `launcher_notice`. Refresh mod records and active playset.
- When a forked mod's `upstream_update_available` is `true`, show a subtle amber `"Upstream updated"` badge in **Mod Inspector** and **Load Order** rows, with a **Mark checked** button calling `POST /api/mod-records/{registry_id}/upstream-checked`.

### 3.4 Whole-File Patch UI (`web/src/components/WholeFilePatchModal.tsx`, `web/src/components/ModInspectorDrawer.tsx`, `web/src/views/PatchBuilderView.tsx`)
- Create one reusable `WholeFilePatchModal`:
  - **Source mod selector** (pre-filled when opened from Mod Inspector).
  - **Searchable file list** backed by `GET /api/mods/files` showing `relpath`, human size, and extension-based `Text` / `Binary` badge (non-mod files hidden).
  - **Target patch selector** (existing patch or inline create-new patch).
  - No `target_filename` input (always overrides at the exact original path).
  - **Add Whole File to Patch** button calling `POST /api/patches/{slug}/entries/from-mod`; if HTTP `409` returns `code === "entry_exists"`, show an explicit confirmation to retry with `replace: true`.
- Wire two entry points:
  - **Mod Inspector drawer:** **Override Whole File…** button (works for any installed mod, including Workshop, local, and frozen).
  - **Patch Builder view:** **Add Whole File from Mod…** button in the patch entries toolbar.

---

## 4. Safety & Edge Cases

- **No silent overwrites:** `POST /api/mods/fork` refuses if `<user_dir>/mod/<slug>` or `<slug>.mod` already exists (naming folder-without-descriptor orphans). `POST /api/patches/{slug}/entries/from-mod` checks resolved `relpath` across all `tier="file"` entries and refuses `409` (`code: "entry_exists"`) unless `replace: true`.
- **Atomic-ish fork commit:** Copy/extract happens outside `state._lock`; rechecks (running process, finalized, `frozen_ref` drift), rename, descriptor write, fork record write, and swap happen under `state._lock`. Once the fork folder exists, return `200` with `failed_step` on any post-rename error so the fork is always tracked and never stranded.
- **No symlink/path traversal escapes:** Archive extraction validates `_validate_safe_relpath` plus `ZipInfo` symlink mode bits; `GET /api/mods/files` and `POST /api/patches/{slug}/entries/from-mod` reject traversal and `is_non_mod_relpath`.
- **Fail-closed frozen snapshots:** `GET /api/mods/files` and `from-mod` return `409` for broken/missing pinned snapshots instead of falling back to live Workshop files.
- **Size & disk-space limits:** Fork pre-flight checks free space via `shutil.disk_usage`; `from-mod` caps text at `32 MB` and binary at `256 MB`.
- **Cycle- and limit-safe link copying:** Copying other mods' `load_after` links skips any edge that would introduce a cycle or exceed `MAX_LINKS_PER_MOD`, keeps all original links intact, and reports counts cleanly.
- **Read-only mode & process guard:** Mutating endpoints return `403` when `state.read_only` is `True`; `POST /api/mods/fork` refuses `409` while Stellaris or Paradox Launcher is running.

---

## 5. Testing & Documentation Plan

### Documentation (`CHANGELOG.md`, `README.md`)
- **`CHANGELOG.md` (`[Unreleased]`):** Add entries for all five goals (Finalize progress bar, Fork Single Mod, Whole-File Patch UI, `Direct Executable` / `Update Launcher` menu reframe, and `.gitignore` updates).
- **`README.md`:** Update the Launch guard paragraph (reflecting **`Direct Executable`** as default and **`Update Launcher`** confirm flow), document `<user_dir>/mod/<local_slug>/` + `<local_slug>.mod` fork files and new `mod_records.json` upstream fields, whole-file overrides, and the Finalize progress bar.

### Backend (`pytest`)
- **Finalize progress:** callback receives chunk-level byte/mod counts (including single-file archive and hash pass); `GET /api/frozen-mods/progress` reports `active=True` mid-run, resets to `active=False` on completion/error, and is exempt from `_readiness_gate` while indexing.
- **Launch override:** `POST /api/launch` with `mode="steam"` still returns `409` when `last_apply_skipped_frozen` is non-empty, and succeeds when `force=True`.
- **Fork single mod:**
  - Loose Workshop mod (reading `descriptor.mod` from folder over stale `ugc_<id>.mod`) & `.zip`/`.bin` archive mod with drifted `replace_path` (extracted to loose files, rejecting traversal and `ZipInfo` symlink entries).
  - Forks the frozen snapshot (reading snapshot `content/` descriptor, true copy, never hard-linked) when pinned, recording `upstream_updated` from `captured_at`.
  - Parses ACF fresh at fork time and records **installed** time; newer Steam version not yet downloaded shows `upstream_update_available = true`; `POST /api/mod-records/{id}/upstream-checked` writes the max timestamp and clears it (`409` if no timestamp known).
  - Copies `notes`, `load_after`, `dismissed`; **copies** (does not move) other mods' `load_after` links so **a second playset with the upstream keeps its link order**; skips and reports cycle/limit edges.
  - **Upstream fields survive writes** (`_write_records_locked`, `remove_link`, `set_notes`, `delete_mod_and_inbound_links`) when the fork has no notes, links, or dismissed entries.
  - **Patch sourced from upstream stays enabled** across all 4 call sites (`auto_disable_patches_with_missing_sources`, `reconcile_missing_dep_overrides`, `check_entry_staleness` hashing the fork's layer).
  - Accepted conflict fingerprints remain accepted after swap (old fingerprints kept for Undo).
  - Baseline dependency check and expected-conflict label recognize an active fork (with deterministic last-in-load-order tie-break for two forks of one upstream).
  - `/api/steam/refresh` and `/api/steam/sync-workshop` include `upstream_workshop_id`.
  - Slug validation (`validate_slug`, length `<= 64`, rejecting `ugc_*`, `codex_patch_*`, `codex_frozen_*`, Windows device names; non-Latin fallback `fork-<wid>`); folder-without-descriptor `409` message.
  - Finalized playset / upstream not in playset / finalized recheck failing after copy / `frozen_ref` drift during copy all return `200` with `swapped_in_playset: false` and `swap_skipped_reason`.
  - Post-rename failure returns `200` with `failed_step` and keeps the fork's record; `enabled` and `note` preserved on swap; `pre_fork` snapshot created without duplicate `auto_edit`.
  - Free-space check refuses oversized fork; stale `.codex_fork_*.partial` swept at startup and before fork; running process returns `409` and `read_only` returns `403`.
- **Whole-file patch backend:**
  - `GET /api/mods/files` serves indexed layers from `mod_manifests`, walks disk otherwise, hides `is_non_mod_relpath`, uses extension-based `is_text`, returns `409` for invalid pinned snapshots.
  - `POST /api/patches/{slug}/entries/from-mod` uses `sha256("file:{category}:{key}")[:16]`, tracks `source_registry_id`/`source_hash` **only when enabled in active playset**, enforces `32 MB`/`256 MB` caps, stores invalid UTF-8 as binary (`blobs/<entry_id>.bin`, no CP1252 fallback), rejects `is_non_mod_relpath`, detects same-relpath collisions across all `tier="file"` entries (including conflict-derived ones), and returns `409` (`code: "entry_exists"`) unless `replace: true`.

### Frontend (`vitest`)
- `TopBar` polls `getFinalizeProgress()` while `busyAction === "finalize"`, renders determinate bar inside the **Finalize dialog**, renders indeterminate state when `active === false` while busy, keeps last value on poll error without toast, and stops polling when done.
- `TopBar` Launch menu shows **`Direct Executable`** first and **`Update Launcher`** second; clicking **`Update Launcher`** when `last_apply_skipped_frozen` is non-empty shows the confirmation dialog and sends `force: true` on confirm.
- `ForkModModal` defaults name/slug, sends `swap_in_active_playset: false` (disabled) when finalized, notes local fork / campaign behavior, submits `forkMod`, and displays copied-link count + `launcher_notice` toast.
- `WholeFilePatchModal` searches files, selects text or binary file, calls `createPatchEntryFromMod`, and prompts before sending `replace: true` on `409` `code === "entry_exists"`.
- `ModInspectorDrawer` shows **Fork Locally…** for Workshop mods, `"Upstream updated"` badge + **Mark checked** for forks with newer upstream, and **Override Whole File…** button.

### Live-Smoke Checklist (before release)
- Paradox Launcher registers `mod/<slug>.mod` and Stellaris loads the fork with its `replace_path` intact.
- **Update Launcher** confirm → close launcher → **Apply to Paradox** clears `last_apply_skipped_frozen`.
- Finalize progress bar smoothness on a real multi-GB mod and rename retry under Windows antivirus.
- Real Workshop `.bin` archive extraction with long paths (checking for symlinks or case duplicates).
- Compare Steam Web API `time_updated` against ACF `timeupdated` for the same mod version.
