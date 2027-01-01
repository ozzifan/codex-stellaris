# Finalize Playset & Deduplicated Frozen Mod Store (`Q4a`) — Design Specification

**Date:** 2027-01-01  
**Feature Slug:** `finalize-playset-and-frozen-mods`  
**Workflow Kind:** `feature`  
**Parent Project:** Codex: Stellaris (`stellaris_codex`)  
**Roadmap Item:** `Q4a` (split from `Q4`; `Q4b` covers Fork Single Mod + Whole-File Patch UI)

---

## 1. Intent & Why

Steam forces Workshop mod updates automatically, and redeploying a Codex patch updates its live folder in `<user_dir>/mod`—both can break active campaigns and invalidate compatibility patches built against the mod versions a campaign started with. Players need a simple way to **finalize** a playset when starting a new campaign so its enabled Workshop mods, enabled Codex patches, and recorded Stellaris version stay frozen until the campaign concludes, while still letting them:
- keep incorporating Workshop updates and patch redeploys freely while tuning an unfinalized playset;
- toggle a playset back to unfinalized mid-campaign if edits are genuinely needed (unlocking edits without silently jumping untouched mods onto newer Steam versions);
- pick a previously frozen version of any individual mod or Codex patch directly from its Load Order row;
- automatically restore those frozen versions when resuming/restoring an old campaign save; and
- deduplicate identical mod/patch versions across campaigns so disk usage stays manageable.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
1. **Per-mod-version frozen store (`<data_root>/frozen_mods/`):**
   - Stores immutable snapshots of Workshop mods under `<frozen_root>/<workshop_id>/<digest12>/` and enabled Codex patches under `<frozen_root>/patch_<slug>/<digest12>/` (each with `meta.json`, `files.json`, and `content/`).
   - Default location is `<data_root>/frozen_mods/` — so Windows installer builds keep snapshots under `%LOCALAPPDATA%\StellarisCodex\frozen_mods\` and CLI/source installs keep them inside the run/repo folder (`--data-root` / `cwd`).
   - Optionally configurable via `frozen_mods_settings.json` (same pattern as `backup_settings.json`), strictly rejecting paths inside `<user_dir>`, `<workshop_dir>`, or `<game_dir>`.
   - **Deduplication:** Reuses an existing `<store_key>/<digest12>/` directory immediately with zero extra copy when two campaigns freeze the exact same content. For a *new* version of the same key on the same filesystem, hard-links unchanged files (matching relative path, size, and SHA-256) from the most recent existing snapshot of that key, falling back to a full copy across drives or filesystems.
   - **Post-copy integrity check (single-pass):** Hash the copied `content/` directory once (needed for `files.json`) and compare a `(relpath, size, mtime_ns)` stat signature of the source before and after the copy; if the source changed mid-copy (e.g., Steam auto-update), clean up `.partial` and abort with `HTTP 409`. Reuse dry-run digests when available.
2. **Playset Finalize / Un-finalize toggle & storage-level lock:**
   - Adds `finalized: bool = False`, `finalized_at: str | None = None`, and `finalized_game_version: str | None = None` to `Playset` and `PlaysetSnapshot`.
   - Adds optional `frozen_ref: str | None = None` to `PlaysetItem`:
     - Workshop mod: `"<workshop_id>/<digest12>"` (`^[1-9]\d*/[0-9a-f]{12}$`)
     - Codex patch: `"patch_<slug>/<digest12>"` (`^patch_[a-z0-9][a-z0-9_-]*/[0-9a-f]{12}$`)
   - **Identity preserved:** `PlaysetItem.registry_id` stays `"mod/ugc_<wid>.mod"` or `"mod/codex_patch_<slug>.mod"` so notes, `"always load after"` links, conflict acceptances, and triage ignores remain attached seamlessly across Live ↔ Frozen switches.
   - **Lock enforced in `PlaysetStore.save_playset`:** When a saved playset has `finalized=True`, `save_playset` rejects any change to the mod set (added/removed), order, `enabled`, or `frozen_ref` (`HTTP 409` / lock error). Notes, separators, and renaming remain editable. Only explicit `finalize` and `unfinalize` bypass this lock. This covers every mutation path: `PUT /api/playsets/{slug}`, Undo snapshot restore, Fix Dependencies, conflict reorder, patch deploy/undeploy, and campaign restore.
   - **Automatic hooks skipped on finalized playsets:** `enforce_links_and_save()`, `auto_disable_patches_with_missing_sources()`, `_maybe_auto_disable_missing_dep_patches()` (`api/state.py:549-594`, returning early when `ps.finalized` so `reconcile_missing_dep_overrides` does not run either), AND the inline `calculate_link_enforcement` / `auto_disable_patches_with_missing_sources` calls in `PUT /api/playsets/{slug}` (`playsets.py:406-437`) skip mutating finalized playsets so saving a note, separator, or rename on a finalized playset never triggers the lock.
   - **Pre-snapshot lock checks:** Check `finalized` **before** creating `pre_restore`, `pre_fix_deps`, and `pre_reorder_conflict` Undo snapshots (and before running the conflict reorder preview) so rejected calls never leave stray snapshots (`playsets/store.py:493-508`, `api/routers/playsets.py:838-846, :1353-1361`).
   - **Re-finalize & missing-mod rules:** Finalizing aborts (`HTTP 409`) if any enabled Workshop mod or enabled Codex patch is missing on disk. Re-finalizing keeps existing `frozen_ref` pins and freezes only enabled items that lack a `frozen_ref`. A pinned item counts as missing only if its snapshot directory is missing on disk—even if the live mod/patch folder is gone.
   - **Un-finalize behavior:** Unlocks edits while **keeping every item's `frozen_ref` pinned** and keeping snapshots in the store.
   - **Game-version drift notice:** Since Codex cannot prevent Steam from updating `stellaris.exe`, finalizing records the **installed** build from `state.paths.game_version` (not `effective_game_version()`, which can be a target-version override). If the installed Stellaris version later differs from `finalized_game_version`, Codex displays a clear warning with Steam Beta rollback steps.
3. **Freezing enabled Codex patches (live deployed folder):**
   - Snapshots the **deployed folder in `<user_dir>/mod/`** (not the patch workspace).
   - Materializes descriptor `codex_frozen_patch_<slug>_<digest12>.mod`.
   - Deploying a patch still updates the live copy, but **must not** change a finalized playset or any existing pin; notify the user that finalized playset(s) keep their frozen version.
   - Undeploying a patch removes only the live copy; it **must not** remove the item from a finalized playset or delete its frozen snapshot.
   - **Deleting a patch (`DELETE /api/patches/{slug}`):** Refuse with `HTTP 409` naming any finalized playsets or campaign records that pin that patch.
   - **Global error mapping:** Map `PlaysetFinalizedError` to `HTTP 409` once in `create_app`, beside `DamagedPlaysetFileError` (`api/app.py:78-80`).
4. **Paradox Launcher, `dlc_load.json`, & Steam launch guard:**
   - During **Apply to Paradox** / **Restore & Launch**, materialize descriptors in `<user_dir>/mod/`:
     - Workshop mod: `codex_frozen_<wid>_<digest12>.mod`
     - Codex patch: `codex_frozen_patch_<slug>_<digest12>.mod`
   - Write those `codex_frozen_*.mod` IDs into `dlc_load.json` and look them up in `launcher-v2.sqlite`. Do **not** insert unregistered rows directly into `launcher-v2.sqlite`'s `mods` table (skip unregistered frozen items with a notice).
   - **Steam launch guard:** Because Codex's Steam launch mode opens `steam://rungameid` (starting Paradox Launcher, where a scan adds new descriptors to `mods` but not to the launcher playset), if the last Apply skipped any frozen item, **refuse Steam launch** with: `"Open the Paradox launcher once, close it, then Apply again."` This guard state **must be persisted** (e.g., in `campaign_records.json` or a small state JSON under `<data_root>`) so restarting Codex does not clear it. Direct executable launch and Campaign Resume remain allowed.
   - **Descriptor scan exclusion:** All descriptor scans skip `codex_frozen_*.mod` so they are never indexed as duplicate mods with the same Workshop ID or patch slug.
   - **Unapplied-change & import mapping:** `has_unapplied_changes` and imports from `dlc_load.json` or `launcher-v2.sqlite` map `codex_frozen_*` IDs back to their base `registry_id` and `frozen_ref` pin so frozen playsets do not falsely report unapplied changes.
   - `workshop_sync.py` ignores non-`ugc_` descriptors, so Steam Workshop sync never touches or prunes frozen descriptors.
5. **Per-mod frozen version picker on Load Order rows:**
   - When a Workshop mod or Codex patch has one or more snapshots in the store (or is pinned), its Load Order row displays a compact dropdown allowing the user to switch (when unfinalized) between **Live Workshop / Live Patch** and any available **Frozen** version (showing capture date, version string, size, and reference count).
6. **Campaign Resume / Restore integration:**
   - Store `frozen_refs` (mapping `registry_id -> frozen_ref`) inside `CampaignRecord` and pass them into `_build_recorded_order_items` so restored playsets load the exact pinned frozen versions instead of live mods.
   - Never overwrite a finalized campaign playset.
   - If any referenced snapshot is missing on disk during Resume, refuse with `HTTP 409` naming the missing item(s).
7. **Frozen Mods manager (in Backups modal):**
   - Adds a **Frozen Mods** section/tab inside `BackupsModal` showing store location, total disk size, every frozen version with capture date, version, size, and reference sources, plus explicit delete for unreferenced versions.
   - **"Unreferenced" check** covers ALL of: active playsets, Undo snapshots (`playsets/.snapshots/`), playset recycle bin (resolved via `load_settings`/`resolve_backup_dir`), campaign records (`campaign_records.json`), and current `dlc_load.json`. Full backups exclude `frozen_mods/` (note this in the backup README at `backups.py:378-393`).
   - **In-place edit warning & sizes:** Next to **Open folder**, warn that editing a frozen file in place affects hard-linked snapshots of that mod; compute total disk usage per unique inode (or label per-version sizes as uncompressed).
   - **Running-process guard on delete:** If Stellaris or Paradox Launcher is running (`blocked_apply`), refuse the entire delete with `HTTP 409` so Codex never deletes a snapshot while leaving its `codex_frozen_*.mod` descriptor behind. When idle and unreferenced, delete both the snapshot directory and its matching `<user_dir>/mod/codex_frozen_*.mod` descriptor.

### Non-Goals
- Forking a single mod into an editable local copy (`Q4b`).
- Whole-file patch UI entry point (`Q4b`).
- Blocking Steam from updating `stellaris.exe` (Codex only records the version, warns on drift, and gives Steam Beta rollback steps).
- Automatic background pruning of frozen mod snapshots (always explicit user action).
- Freezing other local (non-Workshop, non-Codex-patch) mods.
- Modifying `.github/workflows/`.

### Anti-Goals (Failure Modes to Avoid)
- Losing user notes, load-after links, conflict acceptances, or triage ignores when switching between Live and Frozen.
- Silently jumping untouched mods back onto newer Steam Workshop versions when un-finalizing a playset.
- Bypassing the `finalized` lock through non-`PUT` mutation paths (Undo restore, Fix Dependencies, conflict reorder, patch deploy/undeploy, campaign restore).
- Deleting a snapshot still referenced by any playset, Undo snapshot, recycle-bin entry, campaign record, or `dlc_load.json`.
- Deleting a snapshot while leaving its `codex_frozen_*.mod` descriptor behind.
- Allowing Steam launch to open Paradox Launcher with skipped unregistered frozen items.
- Writing half-copied snapshots or accepting a snapshot whose post-copy digest changed because Steam updated the mod mid-copy.
- Indexing `codex_frozen_*.mod` as duplicate mods or falsely reporting `has_unapplied_changes=True` on every applied frozen playset.

---

## 3. Constraints

- **Safety of user files:**
  - Read-only mode blocks Finalize, Un-finalize, switching `frozen_ref`, changing the frozen store location, and deleting frozen snapshots (`HTTP 403`).
  - Running-process guard (`blocked_apply`) blocks **Apply to Paradox**, **Resume**, and **snapshot delete** (`HTTP 409`).
  - Never modify or delete files inside `<workshop_dir>`.
- **Concurrency:** Hashing, copying, re-hashing, and hard-linking run outside `state._lock`. Use a single-flight lock for finalize/delete operations (`HTTP 409` on contention).
- **Cross-platform paths:** Work cleanly on Windows (including NTFS hard-links, long paths via a `\\?\` prefix helper for deep store paths on Windows, and cross-drive fallback) and Linux (`os.link` fallback to `shutil.copy2`).
- **Playset invariants:** All existing rules remain intact (no duplicate `registry_id`, slug validation, Undo snapshots preserve `finalized`, `finalized_at`, `finalized_game_version`, and `frozen_ref`).

---

## 4. Approaches Considered

| Approach | Summary | Trade-offs | Decision |
|---|---|---|---|
| **Approach 1 (Selected)** | Per-mod-version store (`<frozen_root>/<key>/<digest12>/`) with hard-link dedup, keeping `registry_id` intact and adding `frozen_ref` on `PlaysetItem`. Materialize `codex_frozen_*.mod` descriptors on Apply/Resume; write to `dlc_load.json` and skip unregistered rows in `launcher-v2.sqlite` with a Steam-launch guard. | Real directories/archives ready for Stellaris; instant zero-copy reuse across campaigns; preserves all per-mod records and triage; safe across Paradox Launcher versions (no undocumented SQLite inserts). Requires explicit launcher scan once before pressing Play in Paradox Launcher. | **Picked by maintainer** |
| **Approach 1b (Rejected)** | Same store, but insert rows directly into `launcher-v2.sqlite`'s `mods` table. | Keeps Launcher UI immediately in sync, but couples Codex to undocumented Launcher columns and constraints across versions. | Rejected |
| **Approach 2 (Rejected)** | Global SHA-256 content-addressed blob store + per-playset materialization on launch. | Saves space only on identical files across *different* mods, while requiring a rebuild/materialize step and GC manifest because Stellaris needs real mod directories/archives on disk. | Rejected |

---

## 5. Detailed Design

### 5.1 Data Model & Explicit Serialization (`model/types.py`, `playsets/store.py`, `playsets/saves.py`)
- **`PlaysetItem`:** add `frozen_ref: str | None = None` (`^[1-9]\d*/[0-9a-f]{12}$` or `^patch_[a-z0-9][a-z0-9_-]*/[0-9a-f]{12}$`).
- **`Playset`:** add:
  - `finalized: bool = False`
  - `finalized_at: str | None = None` (UTC ISO-8601)
  - `finalized_game_version: str | None = None` (installed build `raw_version` or `version` from `state.paths.game_version` at finalize time)
- **`PlaysetSnapshot`:** add `finalized: bool = False`, `finalized_at: str | None = None`, `finalized_game_version: str | None = None`.
- **Explicit serialization updates in `playsets/store.py`:** Undo does **not** carry new fields automatically. Update all named-field sites:
  - `_item_from_dict`: copy `frozen_ref`
  - `_playset_from_dict`: copy `finalized`, `finalized_at`, `finalized_game_version`
  - `_snapshot_from_dict` and `_write_snapshot` (`store.py:106-122, :407-431`): read/write `finalized`, `finalized_at`, `finalized_game_version`
  - `parse_and_validate_playset_items`: validate `frozen_ref` regex **and cross-check `store_key` against `registry_id`** (so mod A cannot be pinned to mod B's snapshot); on `PUT`, keep the existing pin when the `frozen_ref` key is **absent** and clear it only on explicit `null`
  - `restore_snapshot`: restore the items and their `frozen_ref` pins, while **keeping the current playset's `finalized`, `finalized_at`, and `finalized_game_version`** (so Undo can never finalize an unlocked playset without running Finalize's checks, and still respects the lock when the current saved playset is finalized).
- **Client DTOs:** Add `frozen_ref` and `finalized*` to playset, item, and snapshot DTOs in `web/src/api/types.ts` and preserve `frozen_ref` in `toEnabledItem` (`App.tsx:1491-1503`) and `makeModItemDto` (`playsetStaging.ts:86-101`).
- **Storage-level lock in `PlaysetStore.save_playset`:**
  - Add keyword-only `allow_finalized_mutation: bool = False` (used only by `finalize` and `unfinalize`).
  - When the existing on-disk playset has `finalized=True` and `not allow_finalized_mutation`, compare old vs. new mod items (ignoring separators and notes): if any mod was added, removed, reordered, toggled (`enabled`), or had its `frozen_ref` changed — or if `finalized` changed — raise `PlaysetFinalizedError` (mapped to `HTTP 409`).
- **Backward compatibility:** Existing `playsets/<slug>.json`, snapshots, and `campaign_records.json` missing the new fields load cleanly with defaults.

### 5.2 Frozen Mod Store (`stellaris_codex/frozen_mods.py`)
- **Settings file:** `<data_root>/frozen_mods_settings.json` (`{"location": "<path>"}`, optional; absent means default `<data_root>/frozen_mods/`). Reject paths inside `<user_dir>`, `<workshop_dir>`, `<game_dir>`, `<data_root>/playsets`, `.stellariscodex_cache`, and `backups/workshop_sync` (matching `backups.check_location_rules` at `backups.py:167-191`). Refuse changing location with `HTTP 409` while the store is non-empty.
- **Directory layout:**
  ```text
  <frozen_root>/
    <store_key>/           # <workshop_id> OR patch_<slug>
      <digest12>/
        meta.json          # {store_key, kind: "workshop"|"patch", workshop_id, patch_slug, digest, mod_name, mod_version, supported_version, captured_at, is_archive, archive_name, file_count, total_bytes, descriptor}
        files.json         # sorted {relpath: [size, sha256]}
        content/           # copied files (descriptor.mod + loose files OR archive .zip)
  ```
- **Descriptor filename & writer helpers:**
  - Workshop: `codex_frozen_<wid>_<digest12>.mod`
  - Patch: `codex_frozen_patch_<slug>_<digest12>.mod`
  - Regex `parse_frozen_descriptor_id(registry_id) -> tuple[str, str] | None` returning `(base_registry_id, frozen_ref)` for reverse-mapping in `has_unapplied_changes`, `error_log_capture`, and imports from `dlc_load.json` / `launcher-v2.sqlite`.
  - **Descriptor content & source:** Build the frozen descriptor from the **live `<user_dir>/mod/ugc_<wid>.mod`** (preserving any user hand-edits such as fixed `replace_path` or `supported_version`), falling back to Workshop `descriptor.mod` if the live file is missing; for patches, use the live `<user_dir>/mod/codex_patch_<slug>.mod`. Store the rendered descriptor text in `meta.json` (`descriptor` field) and have indexing, Apply, and Resume read that stored text. Reuse the descriptor writer in `formats/workshop_sync.py`. Keep `name`, `version`, `tags`, `dependencies`, `picture`, `supported_version`, and every `replace_path`; point `path` or `archive` at the snapshot inside `content/`; keep `remote_file_id` for Workshop mods **only** (omit for Codex patches).
- **Fingerprinting, crash-safe `.partial` cleanup, & single-pass integrity check:**
  - Reuse `_claim_folder`, `_finish_folder`, and `cleanup_partials` from `backups.py:293-349`: claim `<frozen_root>/<store_key>/<digest12>.partial/` via exclusive mkdir, sweep `.partial` folders older than 1 h before each copy and listing, delete `meta.json` first on removal, and treat any `<digest12>/` lacking `meta.json` as incomplete garbage.
  - Record a `(relpath, size, mtime_ns)` stat signature of the source before copying.
  - Copy into `.partial/`, hard-linking matching `(relpath, size, sha256)` files from the newest existing snapshot of `<store_key>` on the same filesystem (`os.link` with `shutil.copy2` fallback).
  - Hash the copied `content/` directory once (building `files.json` and `digest12`), then re-stat the source: if the source stat signature changed during copying (e.g., Steam auto-update), delete `.partial` and raise `FrozenModChangedError` (`HTTP 409`).
  - If `<frozen_root>/<store_key>/<digest12>/meta.json` already exists, delete `.partial` and reuse immediately (`reused=True`).
  - Otherwise write `files.json` and `meta.json`, then atomically rename `.partial` -> `<digest12>`. Clean up `.partial` on any error.
- **Reference counting (`collect_frozen_references`) — fail closed:**
  - Collect every `frozen_ref` referenced by:
    1. All active/saved playsets (`playsets/*.json`)
    2. All Undo snapshots (`playsets/.snapshots/*`)
    3. All playset recycle-bin entries (resolved via `load_settings`/`resolve_backup_dir`)
    4. All campaign records (`campaign_records.json` — fail closed if `CampaignRecordStore.load()` sets `corrupt_path` or `has_newer_schema`)
    5. Current `<user_dir>/dlc_load.json` (via `parse_frozen_descriptor_id`)
  - Do **not** rely on `list_playsets()` (which skips unreadable files at `store.py:283`). If **any** of the five sources exists on disk but cannot be read or parsed, **fail closed**: refuse deletion with `HTTP 409` naming the unreadable file.
  - Full backups exclude `frozen_mods/`; add a note in the backup README (`backups.py:378-393`).
- **Deleting unreferenced versions (`delete_frozen_version`):**
  - Refuse with `HTTP 403` in read-only mode.
  - Refuse with `HTTP 409` if `blocked_apply` (Stellaris or Paradox Launcher running) — never delete a snapshot and leave its descriptor.
  - Refuse with `HTTP 409` if referenced in any of the 5 sources above.
  - Delete the matching `<user_dir>/mod/codex_frozen_*.mod` descriptor (if present) and remove `<frozen_root>/<store_key>/<digest12>/` (plus empty parent `<store_key>/`).

### 5.3 Descriptor Scanning, Indexing, Patch Hooks & Unapplied-Change Mapping
- **Descriptor scans:** Skip any `codex_frozen_*.mod` file in `<user_dir>/mod/` so frozen descriptors never appear as duplicate mods.
- **Playset-aware descriptor helper (`resolve_descriptors_for_playset`):**
  - Add one shared helper that returns the descriptor map for a given playset, substituting each pinned item's snapshot descriptor (loaded from `<frozen_root>/<store_key>/<digest12>/`) under its base `registry_id` (`mod/ugc_<wid>.mod` or `mod/codex_patch_<slug>.mod`) even when the live mod is missing from `descriptor_map`.
  - Use this helper consistently for indexing (`state.resolve_active` at `state.py:757`), campaign matching (`resolve_campaign_match` at `playsets/saves.py:863`), What-If / Fix Dependencies preview (`api/routers/playsets.py:776`, `validate/whatif.py:143, :212`), baseline audit (`api/routers/playsets.py:1202-1223`), missing-source checks, staleness checks, and dependency checks.
- **Index cache keying (Live vs. Frozen):**
  - Include `frozen_ref` in both `state.mod_manifests` and the disk cache key (`index/cache.py:213`, plus `playsets.py:935-944`), so switching an item between Live and Frozen (or between two frozen digests) never reuses the wrong version's cached manifest.
- **Indexing:** Using `resolve_descriptors_for_playset`, index each pinned item's `content/` directory under its base `registry_id`. If the snapshot is missing on disk, emit a `frozen_snapshot_missing` warning.
- **Game-version drift warning:** If `playset.finalized` is `True` and `playset.finalized_game_version` differs from installed Stellaris, emit a status/baseline warning with Steam Beta rollback steps.
- **Patch deploy / undeploy / delete / staleness / missing-source:**
  - `deploy_patch` (`patch/deploy.py`) loads the active playset **first**: it updates only the live `<user_dir>/mod/codex_patch_<slug>/` copy and skips mutating the playset when `finalized`, returning a notice that finalized playset(s) keep their frozen version (never relying on `save_playset` failing after `<user_dir>/mod/` was already modified).
  - `undeploy_patch` similarly loads the active playset **first** and removes only the live copy without mutating a finalized playset or deleting its frozen snapshot.
  - `DELETE /api/patches/{slug}` refuses with `HTTP 409` naming any finalized playsets or campaign records that pin the patch.
  - Missing-source checks (`auto_disable_patches_with_missing_sources` and `_maybe_auto_disable_missing_dep_patches` at `api/state.py:549-594`) skip finalized playsets.
  - Patch staleness checks compare pinned patches against the pinned mod versions (`frozen_ref`), not live Workshop files.
- **Apply to Paradox & Steam launch guard:**
  - **Missing-snapshot guard on Apply:** If any enabled item's `frozen_ref` snapshot is missing on disk during **Apply to Paradox**, refuse with `HTTP 409`, name the missing item(s), and write nothing. Never fall back to the live mod.
  - Materialize needed `codex_frozen_*.mod` descriptors into `<user_dir>/mod/` during Apply/Resume.
  - Write `codex_frozen_*.mod` IDs into `dlc_load.json` and look them up in `launcher-v2.sqlite` (`skipped_unregistered_mods`).
  - **Persisted Steam launch guard:** Persist `last_apply_skipped_frozen: list[str]` under `<data_root>` (so restarting Codex does not clear it). If non-empty, `POST /api/launch` with `mode == "steam"` refuses (`HTTP 409`) with: `"Open the Paradox launcher once, close it, then Apply again."` Direct executable launch (`mode == "direct"`) and Campaign Resume remain allowed.
- **`has_unapplied_changes`, `error_log_capture`, & imports:**
  - Map `codex_frozen_*` IDs from `dlc_load.json` and `launcher-v2.sqlite` back to `(base_registry_id, frozen_ref)` in `has_unapplied_changes`, imports, **and** `error_log_capture.py:192, 201` (comparing pins as well as base IDs so frozen playsets still record error-log baselines).

### 5.4 Campaign Resume / Restore Integration (`playsets/saves.py`, `api/routers/saves.py`)
- Add `frozen_refs: dict[str, str] = field(default_factory=dict)` to **both** `LastAppliedRecord` (so auto-link at `playsets/saves.py:1070` carries pins) and `CampaignRecord`. Update all campaign record parse/write and construction sites: `playsets/saves.py:521-544, :547-574, :703-726`, `api/routers/playsets.py:683-688`, and `api/routers/saves.py:362-371, :689-698`.
- Update `resolve_campaign_match` (`playsets/saves.py:863`) to use `resolve_descriptors_for_playset`. For `"recorded_playset"` (`playsets/saves.py:876`), a pin differs **only when the record has a pin for that mod and it is not the playset's**; if mod IDs match and the record has no pin (e.g., pre-Finalize campaign records), reuse the playset and adopt its pins into the record. If pins actually differ, do **not** reuse that playset; rebuild from the record (inheriting `finalized`, `finalized_at`, and `finalized_game_version` when the rebuilt items are pinned).
- Update `_build_recorded_order_items` (`api/routers/saves.py:87`) to apply each item's recorded `frozen_ref`.
- Update `_build_sav_fallback_items` (`api/routers/saves.py:121`) to clear `frozen_ref = None` on copied items (a `.sav` fallback has no record of pins).
- **Handling a finalized campaign playset:** If the target campaign playset is finalized: if mods, order, and pins match exactly, activate it; otherwise create a new playset with a new slug (update `build_campaign_playset_slug_and_name` at `playsets/saves.py:801` so it does not return the finalized playset's existing slug).
- During `POST /api/saves/resume`, materialize needed `codex_frozen_*.mod` descriptors before writing `dlc_load.json` / `launcher-v2.sqlite`. If any referenced snapshot is missing on disk, refuse with `HTTP 409` naming the missing item(s).

### 5.5 API Routes
New router `stellaris_codex/api/routers/frozen_mods.py` (read-only `403` and CSRF guard on mutations):
- `GET /api/frozen-mods` — lists all frozen versions, total size, store location, and detailed reference sources.
- `PUT /api/frozen-mods/location` — updates `frozen_mods_settings.json` (validates path is outside `<user_dir>`, `<workshop_dir>`, `<game_dir>`, `<data_root>/playsets`, `.stellariscodex_cache`, and `backups/workshop_sync`, writable, and refuses with `HTTP 409` while the store is non-empty).
- `POST /api/frozen-mods/open` — opens the frozen mods folder (localhost-only, matching `/api/backups/open`).
- `DELETE /api/frozen-mods/{store_key}/{digest}` — validates `store_key` and `digest` against the exact store regexes before touching disk, then deletes an unreferenced frozen snapshot and its descriptor (`409` if running or referenced).
- `POST /api/playsets/{slug}/finalize` — supports `dry_run=true` (`{mods_to_freeze, already_frozen, estimated_bytes, missing_mods}`); on real run, aborts `409` if any enabled Workshop/patch item is missing (remembering pinned items only need their snapshot to exist), freezes only enabled items lacking `frozen_ref` outside `state._lock`, re-checks the source stat signature (`409` on mid-copy change), then **re-reads the playset under `state._lock`** before the final save and returns `409` (`"playset changed during finalize"`) if mod items changed during the copy (completed snapshots are reused on retry); otherwise sets `finalized=True`, `finalized_at`, `finalized_game_version` (from `state.paths.game_version`), saves via `save_playset(..., allow_finalized_mutation=True)`, and triggers background re-index if content changed.
- `POST /api/playsets/{slug}/unfinalize` — sets `finalized=False` via `save_playset(..., allow_finalized_mutation=True)` while keeping all `frozen_ref` pins and snapshots intact.

### 5.6 Frontend UI (`web/src/`)
1. **TopBar Finalize toggle (`TopBar.tsx`):** Green `"Finalized"` / amber `"Finalize"` pill next to playset selector. Finalize opens a confirm dialog populated from `dry_run=true` (showing mods to freeze, already cached, disk size, and any missing mods blocking Finalize). Un-finalize confirms unlocking edits while keeping pins. When finalized, disable mutating reorder/enable/disable/picker controls with tooltip `"Un-finalize playset to edit"`. Show drift banner when `finalized_game_version` differs from installed Stellaris, with Steam Beta rollback steps.
2. **Load Order row frozen-version picker (`LoadOrderView.tsx`):** For Workshop mods and Codex patches with snapshots in the store (or pinned), show a compact dropdown pill (`Live Workshop` / `Live Patch` vs `Frozen · <version> · <date>` with size & ref count, or rose `Snapshot missing` pill).
3. **Frozen Mods tab in `BackupsModal.tsx`:** Store location (with **Change…** and **Open folder**), total disk usage, list of frozen versions with reference sources, and **Delete** (disabled when referenced or while Stellaris/Launcher is running).
4. **Steam launch error toast:** Surface the `409` message (`"Open the Paradox launcher once, close it, then Apply again."`) clearly when Steam launch is refused.

---

## 6. Verification & Documentation

- **Backend tests (`pytest`):**
  - `tests/test_frozen_mods.py`: digest calculation (loose dir, `.zip` archive, deployed Codex patch folder), zero-copy dedup, hard-link dedup + cross-drive fallback, post-copy re-hash mismatch abort + `.partial` cleanup, descriptor naming/escaping (reusing `workshop_sync` writer, keeping `name`/`version`/`tags`/`dependencies`/`picture`/`supported_version`/`replace_path`, `remote_file_id` for Workshop only) and `parse_frozen_descriptor_id`, descriptor scan skipping `codex_frozen_*.mod`, `collect_frozen_references` covering all 5 sources (playsets, Undo snapshots, recycle bin, campaign records, `dlc_load.json`) **and failing closed (`409` naming unreadable file) on any corrupt/unreadable source**, `delete_frozen_version` `409` when referenced or when `blocked_apply=True`, descriptor removed atomically with snapshot, and `location` validation.
  - `tests/test_frozen_mods_routes.py`: `dry_run=true` estimate, `finalize` abort on missing mod, re-finalize preserves existing pins, pinned item stays valid (and resolves via `resolve_descriptors_for_playset`) when live mod is deleted, `unfinalize` preserves `frozen_ref`, index cache keys distinguish Live vs. Frozen (and two frozen digests), `PlaysetStore.save_playset` lock enforced across PUT/Undo/Fix-Deps/conflict-reorder/patch-deploy/patch-undeploy/campaign-restore (allowing notes/separators/rename), saving a note via `PUT` on a finalized playset succeeds without inline link enforcement or auto-disable triggering the lock, automatic link enforcement & patch auto-disable skipped on finalized playsets, patch deploy/undeploy notice and isolation, staleness/missing-source comparing against pinned mod versions, Apply `409` on missing snapshot (never falling back to live, writing nothing), `has_unapplied_changes` + `error_log_capture` (matching pins as well as base IDs) + import reverse-mapping `codex_frozen_*`, **persisted** Steam launch `409` guard surviving server restart when Apply skipped frozen items (direct launch & resume still allowed), `LastAppliedRecord.frozen_refs` + `CampaignRecord.frozen_refs` + `_build_recorded_order_items` restoring pins, `"recorded_playset"` not reusing when pins differ, `_build_sav_fallback_items` clearing `frozen_ref`, finalized campaign playset activated when matching or new slug created when differing, and Resume `409` on missing snapshot.
  - `tests/test_playset_store.py`: explicit round-trip tests for `_item_from_dict`, `_playset_from_dict`, `parse_and_validate_playset_items`, `PlaysetSnapshot`, and `restore_snapshot` (confirming Undo restores items/pins while keeping the current `finalized`, `finalized_at`, and `finalized_game_version`).
- **Frontend tests (`vitest`):**
  - TopBar Finalize / Un-finalize dialog, missing-mod block, and drift banner.
  - Load Order row frozen-version picker switching Live ↔ Frozen (and disabled while finalized) + missing-snapshot warning.
  - BackupsModal Frozen Mods tab listing, reference sources, delete disabled when referenced/running, and location update.
- **Manual pre-release test (Windows):** Finalize a playset → Apply to Paradox → open and close Paradox Launcher → Apply again → press Play in the launcher → confirm the frozen mods load.
- **Docs:** `CHANGELOG.md`, `README.md` (`frozen_mods/`, `frozen_mods_settings.json`, `codex_frozen_*.mod`, Finalize workflow, Steam launch guard, Steam Beta rollback steps), and `ARCHITECTURE.md`.
- **Rebuild:** `stellaris_codex/static/` after frontend changes.

---

## 7. Left to the Builder

- Exact Pydantic / TypeScript DTO names and Tailwind styling.
- Whether `finalize` triggers an immediate synchronous vs. background re-index when frozen files differ from live.
- Whether `BackupsModal` uses a tab bar (`Backups` | `Frozen Mods`) or a collapsible section.
