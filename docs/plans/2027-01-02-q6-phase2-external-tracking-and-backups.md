# Q6 Phase 2: External Patch Sidecar Store, Multi-Source Auto-Disable & Backups

**Date:** 2027-01-02  
**Base Commit:** `bbaba43` (`feat/patch-source-pinning`)  
**Spec:** `docs/specs/2027-01-02-patch-source-pinning-and-upstream-diff-design.md` (§3.4 multi-source policy, §3.5)  
**Scope:** Pure-Python sidecar store, `.gitignore`, multi-source auto-disable & override support for external tracked mods, optional backup inclusion, and unit tests (no FastAPI routes, no UI).

---

## Goal

Implement Option A tracking for truly external local mods (outside `codex_patches/`) without ever writing into external mod folders, reusing `check_entry_staleness()` and `compute_upstream_diff()` from Phase 1, extending missing-source auto-disable to support tracked external mods under the owner's **`DISABLE`** policy, and backing up optional external tracking state in `backups.py`.

---

## Files to Create / Modify

1. **`.gitignore`** (modify)
   - Add `/tracked_patches.json`, `/tracked_patches.json.corrupt-*`, and `/tracked_patches/` next to `/knowledge/` and `/frozen_mods/`.

2. **`stellaris_codex/patch/external_tracking.py`** (create)
   - Pure-Python module (no FastAPI or `stellaris_codex.api` imports).
   - Constants:
     - `TRACKED_PATCHES_FILE = "tracked_patches.json"`
     - `TRACKED_PATCHES_DIR = "tracked_patches"`
     - `FORMAT_VERSION = 1`
   - Exceptions:
     - `ExternalTrackingStoreError(RuntimeError)` — raised when `tracked_patches.json` exists but is corrupt/unparseable or has `format_version > 1` (error message names the file and explains recovery: rename it manually or trigger an explicit reset that quarantines it).
   - Dataclasses:
     - `TrackedExternalEntry`:
       - `entry_id: str`
       - `tier: Literal["file", "object"]`
       - `category: str`
       - `key: str`
       - `rule: str`
       - `source_registry_id: str`
       - `source_relpath: str`
       - `source_hash: str`
       - `source_pinned_at: str`
       - `source_pin_origin: Literal["manual_live", "caller", "new_in_patch"]`
       - `source_is_binary: bool = False`
       - `source_text_omitted: bool = False`
       - `source_frozen_ref: str = ""`
       - `to_patch_entry() -> PatchEntry` — converts cleanly so `check_entry_staleness()` and `compute_upstream_diff()` run verbatim.
     - `TrackedExternalPatch`:
       - `track_id: str` (validated with `validate_slug`)
       - `registry_id: str` (e.g. `"mod/my_local_patch.mod"`)
       - `name: str`
       - `created_at: str`
       - `updated_at: str`
       - `entries: list[TrackedExternalEntry]`
   - `ExternalPatchStore(data_root: Path, *, read_only: bool = False)`:
     - **Never creates** `tracked_patches.json` or `tracked_patches/` eagerly in `__init__`.
     - Validates `track_id` with `validate_slug` and `entry_id` with `validate_entry_id` before any path construction.
     - `list_patches() -> list[TrackedExternalPatch]` — returns `[]` if file does not exist; raises `ExternalTrackingStoreError` on **any** schema violation anywhere in the file (unparseable JSON, non-object root, missing/non-integer/`< 1`/`> 1` `format_version`, bad `tier` or `source_pin_origin`, missing `entry_id`, etc.). Never drops invalid records silently.
     - `get_patch(track_id) -> TrackedExternalPatch` — raises `FileNotFoundError` if missing, `ExternalTrackingStoreError` if corrupt / newer version.
     - `get_patch_by_registry_id(registry_id) -> TrackedExternalPatch | None`.
     - `read_upstream_text(track_id, entry_id) -> str | None` — reads `<data_root>/tracked_patches/<track_id>/<entry_id>.txt`, decodes `utf-8-sig` (`errors="replace"`), normalizes `\r\n` → `\n`, returns `None` if absent.
     - `upsert_patch(track_id, registry_id, name, entries, upstream_texts=None) -> TrackedExternalPatch`:
       - Refuses with `PermissionError` if `self.read_only`.
       - Refuses with `ExternalTrackingStoreError` if existing `tracked_patches.json` is corrupt or `format_version != 1` (**never** overwrites it).
       - Enforces unique `registry_id` across patches (raises `ValueError` if another `track_id` already tracks that `registry_id`).
       - Refreshes `source_pinned_at = now` whenever an entry's incoming `source_pinned_at` is empty or equals its previously stored `source_pinned_at`.
       - **Write order with rollback:** snapshots all touched `<data_root>/tracked_patches/<track_id>/<entry_id>.txt` files before writing; writes all text files **first** (skipping binaries and texts `> MAX_UPSTREAM_TEXT_BYTES`, setting `source_text_omitted = True`; unlinking stale text files for binary/omitted/`new_in_patch` entries), then atomically writes `tracked_patches.json` **last**. If the registry write raises, restores all snapshotted text files.
     - `pin_entries(track_id, entries, upstream_texts=None) -> TrackedExternalPatch`:
       - Refuses with `PermissionError` if `self.read_only`.
       - Adds or updates pinned entries on an existing tracked patch; rejects changes to an existing entry's identity fields (`category`, `key`, `rule`, `source_relpath`) with `ValueError` so pinning never changes `source_relpath`.
       - Always refreshes `source_pinned_at = now` when incoming `source_pinned_at` is empty or equals the previously stored `source_pinned_at`, and updates `updated_at`.
       - Uses the same snapshotted text-first, registry-last write order with rollback.
     - `delete_patch(track_id) -> None`:
       - Refuses with `PermissionError` if `self.read_only`.
       - **Delete order:** atomically removes the entry from `tracked_patches.json` **first**, then removes `<data_root>/tracked_patches/<track_id>/` (`shutil.rmtree(..., ignore_errors=True)`).
     - `quarantine_corrupt_store() -> Path`:
       - Refuses with `PermissionError` if `self.read_only`.
       - Explicit recovery helper that renames unreadable `tracked_patches.json` to `tracked_patches.json.corrupt-<stamp>`.
     - *Concurrency note:* `ExternalPatchStore` is not internally locked; Phase 3 routes must hold `state._lock` around all four mutating methods (`upsert_patch`, `pin_entries`, `delete_patch`, `quarantine_corrupt_store`).

3. **`stellaris_codex/patch/staleness.py`** (modify)
   - Extend `auto_disable_patches_with_missing_sources(...)` and `reconcile_missing_dep_overrides(...)` with optional keyword parameter:
     ```python
     external_store: ExternalPatchStore | None = None
     ```
   - Update early-return guards at `staleness.py:160` and `:247` from `patch_workspace is None` to `(patch_workspace is None and external_store is None)`.
   - For any enabled `PlaysetItem` whose `registry_id` matches a tracked external patch (when `external_store is not None`):
     - In `auto_disable_patches_with_missing_sources()`: fail open (log warning and skip) if `external_store` raises `ExternalTrackingStoreError` / `OSError`.
     - In `reconcile_missing_dep_overrides()`: retain the candidate external ID on `ExternalTrackingStoreError` / `OSError` (mirroring native fail-open override retention at `staleness.py:273-277` so a corrupt sidecar never silently strips user overrides).
     - Exclude `source_pin_origin == "new_in_patch"` entries and `"vanilla"` sources.
     - Apply the exact same **`DISABLE`** rule as native patches: if **any** tracked non-vanilla source mod is missing (not satisfied directly or via `fork_upstream_map`), disable the item (`item.enabled = False`) and append an `AutoDisabledPatch(slug=ext.track_id, name=ext.name, registry_id=ext.registry_id, missing_source_ids=..., missing_source_names=..., active_source_ids=..., active_source_names=...)`.
     - Respect `explicitly_enabled_patch_ids` (`missing_dep_override_patch_ids`) so users can keep an external patch enabled.
   - Note: `auto_disable_patches_with_missing_sources` operates only on the passed `items` list; callers skip finalized playsets (tested directly in Phase 3 routes).
   - Also check native patch `tracked_sources` collection in `staleness.py:193-197` and `278-282`: exclude entries with `e.source_pin_origin == "new_in_patch"`.

4. **`stellaris_codex/backups.py`** (modify)
   - Add `"tracked_patches.json"` to optional handling (do **not** append to `missing` when absent, keeping `_CODEX_FILES` strictly for required files OR define `_OPTIONAL_CODEX_FILES = ("tracked_patches.json",)` and copy only when `src.is_file()`).
   - Copy `<data_root>/tracked_patches/` via the existing `_copytree(src, codex_dst / "tracked_patches")` branch only when `src.is_dir()` (do **not** append to `missing` when absent).

5. **`tests/test_external_patch_tracking.py`** (create)
   - `ExternalPatchStore`:
     - Does not create `tracked_patches.json` or `tracked_patches/` on `__init__` or `list_patches()`.
     - CRUD round-trip (file + object tiers, `source_frozen_ref`, binary hash-only, 2 MB cap `source_text_omitted`, CRLF read normalization).
     - Re-pinning with the previously stored `source_pinned_at` refreshes `source_pinned_at` to a new timestamp (both `upsert_patch` and `pin_entries`).
     - `pin_entries` rejects changes to identity fields (`category`, `key`, `rule`, `source_relpath`); `upsert_patch` rejects duplicate `registry_id` across different `track_id`s.
     - Rollback restores snapshotted text files when writing `tracked_patches.json` raises.
     - `validate_slug` / `validate_entry_id` reject path traversal (`../x`, absolute paths).
     - Corrupt `tracked_patches.json`, missing/invalid/`> 1` `format_version`, and malformed entry records raise `ExternalTrackingStoreError` and refuse writes without overwriting; `quarantine_corrupt_store()` renames cleanly.
     - `read_only=True` raises `PermissionError` on all four mutating methods (`upsert_patch`, `pin_entries`, `delete_patch`, `quarantine_corrupt_store`).
     - Reuses `check_entry_staleness()` and `compute_upstream_diff()` via `to_patch_entry()`.
   - Multi-source auto-disable (`DISABLE` policy):
     - Works when `patch_workspace=None` and `external_store` is provided.
     - Multi-source native patch with 1 missing source is disabled, naming the missing mod.
     - Multi-source tracked external patch with 1 missing source is disabled, naming the missing mod.
     - Corrupt sidecar retains external IDs in `reconcile_missing_dep_overrides()` and skips auto-disable cleanly.
     - `explicitly_enabled_patch_ids` (`missing_dep_override_patch_ids`) keeps both native and external patches enabled and is preserved by `reconcile_missing_dep_overrides`.
     - Active fork satisfies its upstream source via `fork_upstream_map`.
     - `new_in_patch` entries are excluded from auto-disable checks (native fixture explicitly sets both `source_registry_id` and `source_pin_origin="new_in_patch"`).

6. **`tests/test_backups.py`** (modify)
   - Add test confirming backups copy optional `tracked_patches.json` + `tracked_patches/` when present, and do **not** report either under `missing` when absent.

---

## Verification

- `python -m pytest tests/test_external_patch_tracking.py tests/test_backups.py tests/test_auto_disable_patches.py -q`
- `ruff check stellaris_codex tests`
- `python -m pytest -q`
- Commit Phase 2 cleanly on `feat/patch-source-pinning` (do not push).
