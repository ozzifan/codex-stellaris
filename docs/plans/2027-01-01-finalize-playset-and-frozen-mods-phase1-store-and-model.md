# Phase 1 Plan: Frozen Mod Store, Data Model & `PlaysetStore` Finalized Lock

**Spec:** `docs/specs/2027-01-01-finalize-playset-and-frozen-mods-design.md` (§2, §3, §5.1, §5.2, §5.3 descriptor scan exclusion, §6)  
**Phase:** 1 of 4 (`store-and-model`)  
**Base HEAD:** `53355cd` (`origin/main`) on `feat/finalize-playset-and-frozen-mods`  
**Goal:** Add the `frozen_ref` / `finalized*` model fields and explicit serialization (including the `PlaysetStore.save_playset` lock and pre-snapshot lock checks), build the standalone `stellaris_codex/frozen_mods.py` store (with hard-link dedup, Windows `\\?\` long-path support, single-pass post-copy integrity check, crash-safe `.partial` cleanup reusing `backups.py` helpers, fail-closed 5-source reference counting, descriptor rendering reusing `formats/workshop_sync.py`, and paired deletion), exclude `codex_frozen_*.mod` from `discover_descriptors`, and note in the backup README that `frozen_mods/` is excluded from backups.

---

## Step 1: Data Model Fields (`stellaris_codex/model/types.py`)
- **`PlaysetItem`:** add `frozen_ref: str | None = None`.
- **`Playset`:** add:
  - `finalized: bool = False`
  - `finalized_at: str | None = None`
  - `finalized_game_version: str | None = None`

## Step 2: Descriptor Scan Exclusion (`stellaris_codex/formats/descriptor.py`)
- Add constant `FROZEN_DESCRIPTOR_PREFIX = "codex_frozen_"`.
- In `discover_descriptors()` (lines 279–290), skip any `*.mod` file whose lowercase name starts with `codex_frozen_` so frozen descriptors never appear as duplicate mods.

## Step 3: Import-Free Validation Module (`stellaris_codex/frozen_refs.py`) & Frozen Mod Store (`stellaris_codex/frozen_mods.py`)
Create `stellaris_codex/frozen_refs.py` (stdlib-only, zero internal imports — prevents circular imports between `playsets/store.py`, `backups.py`, and `frozen_mods.py`):
- **Constants & regexes:**
  - `WORKSHOP_STORE_KEY_RE = re.compile(r"^[1-9]\d*\Z")`
  - `PATCH_STORE_KEY_RE = re.compile(r"^patch_[a-z0-9][a-z0-9_-]*\Z")`
  - `DIGEST_RE = re.compile(r"^[0-9a-f]{12}\Z")`
  - `FROZEN_WORKSHOP_DESC_RE = re.compile(r"^codex_frozen_([1-9]\d*)_([0-9a-f]{12})\.mod\Z")`
  - `FROZEN_PATCH_DESC_RE = re.compile(r"^codex_frozen_patch_([a-z0-9][a-z0-9_-]*)_([0-9a-f]{12})\.mod\Z")`
- **Pure helpers:**
  - `validate_store_key(store_key: str) -> tuple[Literal["workshop", "patch"], str]` (raises `ValueError` if neither regex matches).
  - `validate_digest(digest: str) -> str` (raises `ValueError` if not `DIGEST_RE`).
  - `validate_frozen_ref(frozen_ref: str) -> tuple[str, str]` (splits on `/`, validates both halves, returns `(store_key, digest)`).
  - `expected_store_key_for_registry_id(registry_id: str) -> str | None`: `mod/ugc_<wid>.mod` -> `<wid>`, `mod/codex_patch_<slug>.mod` -> `patch_<slug>`, else `None`.
  - `frozen_descriptor_filename(store_key: str, digest: str) -> str`: `<wid>` -> `codex_frozen_<wid>_<digest>.mod`, `patch_<slug>` -> `codex_frozen_patch_<slug>_<digest>.mod`.
  - `parse_frozen_descriptor_id(registry_id: str) -> tuple[str, str] | None`: accepts `"mod/codex_frozen_..."` (case-insensitive `mod/` prefix), returns `(base_registry_id, frozen_ref)` or `None`.

Create `stellaris_codex/frozen_mods.py` (pure, server-free module with zero FastAPI imports; imports pure validators from `frozen_refs.py`):
- **Constants & regexes:**
  - `FROZEN_MODS_DIRNAME = "frozen_mods"`
  - `FROZEN_SETTINGS_FILENAME = "frozen_mods_settings.json"`
  - `STAGING_PARTIAL_RE = re.compile(r"^staging-[0-9a-f]{32}\.partial\Z")`
  - `STALE_PARTIAL_SECONDS = 3600.0`
- **Exceptions:**
  - `FrozenModError(Exception)`
  - `FrozenModChangedError(FrozenModError)` (source changed during copy)
  - `FrozenModLocationError(ValueError)` (invalid/non-empty location change)
  - `FrozenModReferencedError(FrozenModError)` (delete blocked by references or unreadable reference source)
- **Dataclasses:**
  - `FrozenModVersion`: `store_key`, `kind` (`"workshop" | "patch"`), `digest`, `frozen_ref`, `mod_name`, `mod_version`, `supported_version`, `captured_at`, `is_archive`, `archive_name`, `file_count`, `total_bytes`, `unique_bytes` (unique-inode accounting or uncompressed label), `descriptor`, `snapshot_dir`, `exists_on_disk`.
  - `FreezeResult`: `version: FrozenModVersion`, `reused: bool`, `hardlinked_files: int`, `copied_files: int`.
  - `FrozenReferenceReport`: `references: dict[str, list[str]]` (maps `frozen_ref` -> sorted list of human-readable sources like `"playset:my-campaign"`, `"snapshot:my-campaign/..."`, `"recycle-bin:..."`, `"campaign:..."`, `"dlc_load.json"`).
- **Windows long-path helper (`_long_path(path: Path) -> str`):**
  - On `sys.platform == "win32"`, convert resolved absolute paths to `\\?\<drive>\...` (or `\\?\UNC\server\share\...` for UNC paths) when not already prefixed; on other platforms return `str(path)`.
- **Validation & naming helpers:**
  - `validate_store_key(store_key: str) -> tuple[Literal["workshop", "patch"], str]` (raises `ValueError` if neither regex matches).
  - `validate_digest(digest: str) -> str` (raises `ValueError` if not `DIGEST_RE`).
  - `validate_frozen_ref(frozen_ref: str) -> tuple[str, str]` (splits on `/`, validates both halves, returns `(store_key, digest)`).
  - `expected_store_key_for_registry_id(registry_id: str) -> str | None`:
    - `mod/ugc_<wid>.mod` -> `<wid>`
    - `mod/codex_patch_<slug>.mod` -> `patch_<slug>`
    - anything else -> `None`
  - `frozen_descriptor_filename(store_key: str, digest: str) -> str`:
    - Workshop `<wid>` -> `codex_frozen_<wid>_<digest>.mod`
    - Patch `patch_<slug>` -> `codex_frozen_patch_<slug>_<digest>.mod`
  - `parse_frozen_descriptor_id(registry_id: str) -> tuple[str, str] | None`:
    - Accepts `"mod/codex_frozen_..."` (case-insensitive `mod/` prefix).
    - Returns `(base_registry_id, frozen_ref)` or `None`.
- **Settings & location validation:**
  - `default_frozen_root(data_root: Path) -> Path` -> `Path(data_root) / FROZEN_MODS_DIRNAME`.
  - `frozen_settings_path(data_root: Path) -> Path` -> `Path(data_root) / FROZEN_SETTINGS_FILENAME`.
  - `load_frozen_settings(data_root: Path) -> Path | None` / `save_frozen_settings(data_root: Path, location: Path | None) -> Path`.
  - `resolve_frozen_root(data_root: Path) -> tuple[Path, str | None]`: returns `(store_root, notice)` (falling back to default with a clear notice if a saved custom folder is missing/unusable).
  - `check_frozen_location_rules(candidate: Path, *, data_root: Path, game_dir: Path | None, user_dir: Path | None, workshop_dir: Path | None) -> Path`:
    - Call `backups.check_location_rules` directly (reusing its `user_dir`, `playsets`, `.stellariscodex_cache`, `workshop_store_dir`, and writability checks) and add explicit rejections for `workshop_dir` and `game_dir`.
  - `store_has_snapshots(store_root: Path) -> bool` (used to refuse location changes with `409` while non-empty).
- **Descriptor rendering (extract shared writer in `formats/workshop_sync.py`):**
  - Extract `_format_mod_descriptor(parsed, desired_name, *, desired_path, desired_archive, remote_file_id: str | None = None) -> str` in `stellaris_codex/formats/workshop_sync.py`, and have `_format_ugc_descriptor` call it with `remote_file_id=wid`.
  - For Workshop mods: build from **live `<user_dir>/mod/ugc_<wid>.mod`** when it exists (preserving user hand-edits such as `replace_path` / `supported_version`), falling back to the Workshop `descriptor.mod`; keep `name`, `version`, `tags`, `dependencies`, `picture`, `supported_version`, every `replace_path`, and `remote_file_id`; point `path` or `archive` at the plain POSIX snapshot `content/` directory/file (never `\\?\`).
  - For Codex patches: build from live `<user_dir>/mod/codex_patch_<slug>.mod`; keep the same fields **omitting `remote_file_id`** (`remote_file_id=None`); point `path` at the plain POSIX snapshot `content/` directory.
  - Store the rendered descriptor text in `meta.json["descriptor"]`.
- **Single-pass fingerprinting, hard-link dedup, & crash-safe `.partial` handling:**
  - Public entry point:
    ```python
    def freeze_version(
        source_path: Path,
        *,
        kind: Literal["workshop", "patch"],
        store_key: str,
        base_descriptor: ModDescriptor,
        store_root: Path,
        user_dir: Path | None = None,
        known_digest: str | None = None,
    ) -> FreezeResult:
    ```
  - Validate `store_key` matches `kind`; raise `FrozenModError` if `source_path` does not exist.
  - **Immediate zero-copy reuse:** When `known_digest` is provided (validated via `validate_digest`) and `<store_root>/<store_key>/<known_digest>/meta.json` exists, return `FreezeResult(existing, reused=True, hardlinked_files=0, copied_files=0)` **before** creating any `.partial` folder.
  - Sweep stale `staging-*.partial` folders (older than 1 h, matching `STAGING_PARTIAL_RE`) and incomplete `<digest12>/` folders lacking `meta.json` before copying.
  - Claim `<store_root>/<store_key>/staging-<uuid4().hex>.partial/content/` via exclusive mkdir.
  - Record pre-copy source stat signature `dict[str, tuple[int, int]]` (`relpath -> (size, mtime_ns)`) across source files (using `_long_path`).
  - Copy into `.partial/content/`, checking the newest existing snapshot of `<store_key>`'s `files.json` on the same filesystem:
    - For matching `(relpath, size, sha256)`, attempt `os.link(existing_file, dst_file)` and fall back to `shutil.copy2` on `OSError` (including `EXDEV`).
    - Hash each copied file ONCE while copying to compute `files.json` (`{relpath: [size, sha256]}`) and `digest12` (first 12 hex chars of SHA-256 over sorted `(relpath, size, sha256)`).
  - Re-stat source after copying: if the stat signature differs from pre-copy, delete `.partial` and raise `FrozenModChangedError`.
  - If `<store_root>/<store_key>/<digest12>/meta.json` already exists, delete `.partial` and return `FreezeResult(existing, reused=True, ...)`.
  - Verify every entry in `files.json` exists in `.partial/content` with the expected size right before writing `files.json` and `meta.json` (protects against a concurrent sweep removing files during a >1 h copy).
  - Write `files.json` and `meta.json` (including rendered `descriptor` with plain POSIX path to `<store_key>/<digest12>/content`), then plain `os.rename(partial, final_dir)` (never appending `-N`); treat `FileExistsError` (when `final_dir/meta.json` exists) as reused. On any error, clean up `.partial`.
- **Listing & unique-inode disk usage:**
  - `list_frozen_versions(store_root: Path, *, ref_report: FrozenReferenceReport | None = None, sweep: bool = True) -> tuple[list[FrozenModVersion], int, int]`:
    - When `sweep=True` (Phase 3 passes `sweep=False` in read-only mode), sweeps stale `staging-*.partial` and incomplete `<digest12>/` folders first.
    - Returns `(versions, total_uncompressed_bytes, total_unique_bytes)` where `total_unique_bytes` deduplicates by `(st_dev, st_ino)` across files on the same filesystem (and falls back cleanly when inode is 0).
- **Fail-closed 5-source reference counting (`collect_frozen_references`):**
  - Sources:
    1. All `playsets/*.json` directly on disk (do **not** use `list_playsets()`, which skips unreadable files)
    2. All `playsets/.snapshots/<slug>/*.json`
    3. All `recycle-bin/*/playsets/**/*.json` (both playsets and `.snapshots/` inside recycle entries) in **both** the configured backup folder and the default backup folder; fail closed if a custom backup folder is set and `resolve_backup_dir` returns a notice
    4. `campaign_records.json` via `CampaignRecordStore.load()` (fail closed if `data.corrupt_path is not None`, `data.has_newer_schema`, or `data.warnings` reports malformed records), then read `last_applied.frozen_refs` and `campaigns[*].frozen_refs` directly from the raw JSON so this source works even before Phase 2 adds the dataclass field
    5. `<user_dir>/dlc_load.json` (if present) via `parse_frozen_descriptor_id`
  - If **any** file in sources 1–5 exists on disk and cannot be read/parsed as expected JSON, **or** contains a malformed `frozen_ref` failing `validate_frozen_ref`, raise `FrozenModReferencedError` naming that exact file path.
- **Deleting unreferenced versions (`delete_frozen_version`):**
  - Parameters: `store_root`, `store_key`, `digest`, `user_dir`, `data_root`, `blocked_apply: bool`.
  - Validate `store_key` and `digest` regexes before touching disk.
  - Refuse with `FrozenModError` (mapped to `409` in Phase 3) if `blocked_apply` is `True`.
  - Call `collect_frozen_references(...)` (fail closed on unreadable source); refuse with `FrozenModReferencedError` if `f"{store_key}/{digest}"` is referenced.
  - Order removal safely: **(1)** remove matching `<user_dir>/mod/<frozen_descriptor_filename>` (if `user_dir` is set and file exists), **(2)** unlink `meta.json`, **(3)** `shutil.rmtree` the snapshot directory, **(4)** remove the parent `<store_key>/` dir if empty. A crash never leaves an orphaned `codex_frozen_*.mod` pointing at a folder without `meta.json`.
- **Materializing & loading descriptors (always re-pointing to current store root):**
  - `_repoint_frozen_descriptor(raw_text: str, store_root: Path, store_key: str, digest: str, *, is_archive: bool, archive_name: str | None) -> str`: parses the stored descriptor and rewrites `path` or `archive` to the **current** plain POSIX resolved path under `<store_root>/<store_key>/<digest>/content` (never `\\?\`).
  - `materialize_frozen_descriptor(user_dir, store_root, store_key, digest) -> str`: re-points the stored descriptor, writes it to `<user_dir>/mod/<frozen_descriptor_filename>` atomically, and returns `"mod/<filename>"`.
  - `load_frozen_descriptor(store_root, store_key, digest, base_registry_id, *, compat_version=None) -> ModDescriptor`: re-points the stored descriptor and parses it via `parse_descriptor_text(..., registry_id=base_registry_id, compat_version=compat_version, check_targets_on_disk=True)`.

## Step 4: `PlaysetStore` Serialization, Snapshot Fields & Finalized Lock (`stellaris_codex/playsets/store.py`)
- Add `PlaysetFinalizedError(Exception)` exception (subclass `Exception`, **not** `ValueError`, so `_patch_http_errors` won't convert it to HTTP 400 before the app-level HTTP 409 handler in Phase 3 sees it).
- Update `PlaysetSnapshot`: add `finalized: bool = False`, `finalized_at: str | None = None`, `finalized_game_version: str | None = None`.
- Update `_item_from_dict`: copy `frozen_ref = raw.get("frozen_ref")` (only if `isinstance(..., str)` and non-empty, else `None`).
- Update `_playset_from_dict`: copy `finalized = bool(raw.get("finalized", False))`, `finalized_at` (`str | None`), `finalized_game_version` (`str | None`).
- Update `_snapshot_from_dict` (lines 106–122) and `_write_snapshot` (lines 407–431): read and write `finalized`, `finalized_at`, `finalized_game_version`, and preserve `frozen_ref` on every copied item.
- Update `parse_and_validate_playset_items`:
  - Accept optional `existing_items: Sequence[PlaysetItem] | None = None` so when the `"frozen_ref"` key is **absent** from an incoming mod item dict, the existing item's `frozen_ref` is preserved; only an explicit `null` clears it.
  - Validate any non-`None` `frozen_ref` with `validate_frozen_ref` AND cross-check its `store_key` against `expected_store_key_for_registry_id(registry_id)` (raising `ValueError` on mismatch or non-Workshop/non-patch mod).
- Helper `_finalized_mod_signature(items: Sequence[PlaysetItem]) -> tuple[tuple[str, bool, str | None], ...]`:
  - Filters to `item.type == "mod"` (ignoring separators and notes) and returns `(item.registry_id, item.enabled, item.frozen_ref)` in order.
- Update `PlaysetStore.save_playset(self, playset: Playset, create_auto_snapshot: bool = True, *, allow_finalized_mutation: bool = False)`:
  - When `path.is_file()` and `existing.finalized` and `not allow_finalized_mutation`:
    - If `playset.finalized != existing.finalized` or `_finalized_mod_signature(playset.items) != _finalized_mod_signature(existing.items)`: raise `PlaysetFinalizedError(f"Playset '{playset.slug}' is finalized. Un-finalize it before editing its mods, load order, or frozen versions.")`.
  - Include `frozen_ref` change in `_items_equal` so auto-snapshots trigger when a pin changes.
- Update `restore_snapshot` (lines 493–508):
  - Load `current` playset **first**; if `current.finalized` and `_finalized_mod_signature(snap.items) != _finalized_mod_signature(current.items)`, raise `PlaysetFinalizedError` **before** creating the `pre_restore` snapshot.
  - Restore `items` (with their `frozen_ref` pins) while **keeping `current.finalized`, `current.finalized_at`, and `current.finalized_game_version`** unchanged.

## Step 5: Backup README Note (`stellaris_codex/backups.py`)
- In `_README_TEMPLATE` (around lines 378–393), add one clear line noting that full backups exclude `frozen_mods/` (frozen mod snapshots are stored separately under `<data_root>/frozen_mods/` or the configured frozen mods folder).

## Step 6: Tests & Verification
- **New:** `tests/test_frozen_mods.py` covering:
  - Digest calculation for loose directory, `.zip` archive, and deployed Codex patch folder (`patch_<slug>/<digest12>`).
  - Zero-copy reuse when `known_digest` matches an existing snapshot: asserts `reused=True` AND **no `.partial` folder was created**.
  - Hard-link dedup across two versions of the same mod (verifying shared inode on same FS) and cross-drive `OSError` fallback to `shutil.copy2`.
  - Post-copy source stat-signature change aborting with `FrozenModChangedError` and cleaning up `.partial`.
  - Crash-left `staging-*.partial` cleanup and incomplete `<digest12>/` (missing `meta.json`) skipped/removed; `sweep=False` leaves them untouched.
  - Descriptor writer reusing `workshop_sync`: preserves `name`, `version`, `tags`, `dependencies`, `picture`, `supported_version`, every `replace_path`, keeps `remote_file_id` for Workshop mods **only** (omitted for patches), builds from live `ugc_<wid>.mod` when present (fallback to Workshop `descriptor.mod`), and stores rendered text in `meta.json`.
  - `materialize_frozen_descriptor` -> `parse_descriptor_file` round-trip and `load_frozen_descriptor` re-pointing `path`/`archive` to a moved `store_root` (never emitting `\\?\`).
  - `parse_frozen_descriptor_id` round-trip for both Workshop and patch descriptors.
  - `discover_descriptors` skipping `codex_frozen_*.mod`.
  - `collect_frozen_references` covering all 5 sources (playsets, Undo snapshots, configured + default recycle bin including snapshot-only recycle entry, raw `campaign_records.json` `last_applied.frozen_refs`/`campaigns[*].frozen_refs`, `dlc_load.json`) **and failing closed** with `FrozenModReferencedError` naming the unreadable file for any corrupt source (including `CampaignRecordsData.corrupt_path`, `has_newer_schema`, unreachable custom backup folder, and malformed `frozen_ref`).
  - `delete_frozen_version` refusing when `blocked_apply=True`, refusing when referenced, and removing descriptor first, then `meta.json`, then snapshot dir when allowed.
  - Settings round-trip (`save_frozen_settings`/`load_frozen_settings`), `resolve_frozen_root` fallback with notice on unusable folder, `check_frozen_location_rules` rejecting `user_dir`, `workshop_dir`, `game_dir`, `playsets`, `.stellariscodex_cache`, and `workshop_store_dir`, plus `store_has_snapshots` check.
  - Unique-inode size accounting: assert `unique_bytes == total_bytes - shared_bytes` for two hard-linked versions and `unique_bytes == total_bytes` when unlinked.
  - Windows long-path (`\\?\`) helper test (and real >260-char relative path copy test on `win32`).
- **Updated:** `tests/test_playset_store.py` (or create it if absent — check before editing) covering:
  - Round-trip for `_item_from_dict`, `_playset_from_dict`, `_snapshot_from_dict`, `_write_snapshot`, `parse_and_validate_playset_items` (including `store_key` cross-check and preserve-on-absent vs. clear-on-`null`).
  - `PlaysetStore.save_playset` lock: rejects add/remove/reorder/`enabled`/`frozen_ref`/`finalized` changes **writing nothing and creating no `auto_edit` snapshot**, allows notes/separators/rename, and bypassed only by `allow_finalized_mutation=True`.
  - `restore_snapshot` rejects modifying a finalized playset **before** creating `pre_restore`, and on an unfinalized playset restores items + pins while keeping current `finalized`, `finalized_at`, and `finalized_game_version`.
- **Run:**
  - Focused first pass: `python -m pytest -q tests/test_frozen_mods.py tests/test_playset_store.py tests/test_backups.py`
  - Required gate: `ruff check stellaris_codex tests` and full `python -m pytest -q`
