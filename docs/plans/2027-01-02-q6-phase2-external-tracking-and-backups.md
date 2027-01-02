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
   - Add `/tracked_patches.json` and `/tracked_patches/` next to `/knowledge/` and `/frozen_mods/`.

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
     - `list_patches() -> list[TrackedExternalPatch]` — returns `[]` if file does not exist; raises `ExternalTrackingStoreError` if corrupt or `format_version > 1`.
     - `get_patch(track_id) -> TrackedExternalPatch` — raises `FileNotFoundError` if missing, `ExternalTrackingStoreError` if corrupt / newer version.
     - `get_patch_by_registry_id(registry_id) -> TrackedExternalPatch | None`.
     - `read_upstream_text(track_id, entry_id) -> str | None` — reads `<data_root>/tracked_patches/<track_id>/<entry_id>.txt`, decodes `utf-8-sig` (`errors="replace"`), normalizes `\r\n` → `\n`, returns `None` if absent.
     - `upsert_patch(track_id, registry_id, name, entries, upstream_texts=None) -> TrackedExternalPatch`:
       - Refuses with `PermissionError` if `self.read_only`.
       - Refuses with `ExternalTrackingStoreError` if existing `tracked_patches.json` is corrupt or `format_version > 1` (**never** overwrites it).
       - **Write order:** writes all `<data_root>/tracked_patches/<track_id>/<entry_id>.txt` files **first** (skipping binaries and texts `> MAX_UPSTREAM_TEXT_BYTES`, setting `source_text_omitted = True`; unlinking stale text files for binary/omitted/`new_in_patch` entries), then atomically writes `tracked_patches.json` **last**.
     - `pin_entries(track_id, entries, upstream_texts=None) -> TrackedExternalPatch`:
       - Adds or updates pinned entries on an existing tracked patch, refreshing `source_pinned_at` (`entry.source_pinned_at or _utc_now_iso()`) and `updated_at`.
       - Uses the same text-first, registry-last write order.
     - `delete_patch(track_id) -> None`:
       - Refuses with `PermissionError` if `self.read_only`.
       - **Delete order:** atomically removes the entry from `tracked_patches.json` **first**, then removes `<data_root>/tracked_patches/<track_id>/` (`shutil.rmtree(..., ignore_errors=True)`).
     - `quarantine_corrupt_store() -> Path`: explicit recovery helper that renames unreadable `tracked_patches.json` to `tracked_patches.json.corrupt-<stamp>`.

3. **`stellaris_codex/patch/staleness.py`** (modify)
   - Extend `auto_disable_patches_with_missing_sources(...)` and `reconcile_missing_dep_overrides(...)` with optional keyword parameter:
     ```python
     external_store: ExternalPatchStore | None = None
     ```
   - For any enabled `PlaysetItem` whose `registry_id` matches a tracked external patch (when `external_store is not None`):
     - Fail open (log warning and skip) if `external_store` raises `ExternalTrackingStoreError` / `OSError`.
     - Exclude `source_pin_origin == "new_in_patch"` entries and `"vanilla"` sources.
     - Apply the exact same **`DISABLE`** rule as native patches: if **any** tracked non-vanilla source mod is missing (not satisfied directly or via `fork_upstream_map`), disable the item (`item.enabled = False`) and append an `AutoDisabledPatch(slug=ext.track_id, name=ext.name, registry_id=ext.registry_id, missing_source_ids=..., missing_source_names=..., active_source_ids=..., active_source_names=...)`.
     - Respect `explicitly_enabled_patch_ids` (`missing_dep_override_patch_ids`) so users can keep an external patch enabled.
     - In `reconcile_missing_dep_overrides(...)`, retain tracked external mod IDs that are still enabled with ≥1 missing source mod.
   - Note: `auto_disable_patches_with_missing_sources` already only operates on the passed `items` list; callers skip finalized playsets (covered by tests here and wired in Phase 3).
   - Also check native patch `tracked_sources` collection in `staleness.py:189-193` and `275-279`: exclude entries with `e.source_pin_origin == "new_in_patch"`.

4. **`stellaris_codex/backups.py`** (modify)
   - Add `"tracked_patches.json"` to optional handling (do **not** append to `missing` when absent, keeping `_CODEX_FILES` strictly for required files OR define `_OPTIONAL_CODEX_FILES = ("tracked_patches.json",)` and copy only when `src.is_file()`).
   - Copy `<data_root>/tracked_patches/` via the existing `_copytree(src, codex_dst / "tracked_patches")` branch only when `src.is_dir()` (do **not** append to `missing` when absent).

5. **`tests/test_external_patch_tracking.py`** (create)
   - `ExternalPatchStore`:
     - Does not create `tracked_patches.json` or `tracked_patches/` on `__init__` or `list_patches()`.
     - Never writes anything into an external mod folder.
     - CRUD round-trip (file + object tiers, `source_frozen_ref`, binary hash-only, 2 MB cap `source_text_omitted`, CRLF read normalization).
     - `validate_slug` / `validate_entry_id` reject path traversal (`../x`, absolute paths).
     - Corrupt `tracked_patches.json` and `format_version > 1` refuse writes and never overwrite; `quarantine_corrupt_store()` renames cleanly.
     - `read_only=True` raises `PermissionError` on mutations.
     - Reuses `check_entry_staleness()` and `compute_upstream_diff()` via `to_patch_entry()`.
   - Multi-source auto-disable (`DISABLE` policy):
     - Multi-source native patch with 1 missing source is disabled, naming the missing mod.
     - Multi-source tracked external patch with 1 missing source is disabled, naming the missing mod.
     - `explicitly_enabled_patch_ids` (`missing_dep_override_patch_ids`) keeps both native and external patches enabled and is preserved by `reconcile_missing_dep_overrides`.
     - Active fork satisfies its upstream source via `fork_upstream_map`.
     - `new_in_patch` entries are excluded from auto-disable checks.

6. **`tests/test_backups.py`** (modify)
   - Add test confirming backups copy optional `tracked_patches.json` + `tracked_patches/` when present, and do **not** report either under `missing` when absent.

---

## Verification

- `python -m pytest tests/test_external_patch_tracking.py tests/test_backups.py tests/test_auto_disable_patches.py -q`
- `ruff check stellaris_codex tests`
- Commit Phase 2 cleanly on `feat/patch-source-pinning` (do not push).
