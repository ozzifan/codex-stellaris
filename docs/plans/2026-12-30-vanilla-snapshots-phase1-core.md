# Phase 1 Plan: Vanilla Snapshot Archive Module, Cache Wrapper, `.gitignore` & Unit Tests

**Date:** 2026-12-30  
**Feature Spec:** `docs/specs/2026-12-30-vanilla-snapshots-design.md`  
**Phase:** 1 of 2 (`vanilla-snapshots-core`)

---

## Goal

Implement the pure-Python `stellaris_codex/vanilla_snapshots.py` module, export `parse_manifest_file_objects` from `stellaris_codex/index/cache.py`, add `/vanilla_snapshots/` to `.gitignore`, and write comprehensive unit tests in `tests/test_vanilla_snapshots.py` (including upgraded-zip compatibility round-trips with `script_docs.py` and `script_check.py`).

---

## Files to Create / Modify

1. **Modify** `.gitignore` — add `/vanilla_snapshots/`
2. **Modify** `stellaris_codex/index/cache.py` — export public wrapper `parse_manifest_file_objects(raw: bytes, relpath: str)`
3. **Create** `stellaris_codex/vanilla_snapshots.py`
4. **Create** `tests/test_vanilla_snapshots.py`

---

## Step-by-Step Implementation

### Step 1: Update `.gitignore`
Add `/vanilla_snapshots/` alongside `/backups/`, `/.stellariscodex_cache/`, `/playsets/`, and `/codex_patches/` so starting Codex from a repository clone never stages copyrighted *Stellaris* game text.

### Step 2: Export `parse_manifest_file_objects` in `stellaris_codex/index/cache.py`
Right below `_parse_file_objects` (`cache.py:181`), add:
```python
def parse_manifest_file_objects(
    raw: bytes, relpath: str
) -> tuple[tuple[ObjectDef, ...], list[str]]:
    """Public wrapper around `_parse_file_objects` for offline/snapshot callers."""
    return _parse_file_objects(raw, relpath)
```

### Step 3: Create `stellaris_codex/vanilla_snapshots.py`
Pure Python module (zero FastAPI or `stellaris_codex.api` imports).

**Constants:**
- `VANILLA_SNAPSHOTS_DIRNAME = "vanilla_snapshots"`
- `SNAPSHOT_FORMAT_VERSION = 1`
- `STALE_PARTIAL_SECONDS = 3600.0`
- `RECENT_MODIFICATION_SECONDS = 120.0`
- `MANIFEST_MEMBER = "manifest.json"`
- `INDEX_MEMBER = "index.json"`
- `_SNAPSHOT_ID_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)+(?:-[a-z0-9][a-z0-9_-]*)?\Z")`
- `_VERSION_WITH_BUILD_RE = re.compile(r"v?(\d+(?:\.\d+)+)\s*\(([A-Za-z0-9_-]+)\)")`
- `_VERSION_ONLY_RE = re.compile(r"v?(\d+(?:\.\d+)+)")`
- `_NON_ENGLISH_LOCA_SUFFIX_RE = re.compile(r"_l_([a-z0-9_]+)\.yml$", re.IGNORECASE)`
- `_NON_VFS_GAME_TOP_DIRS` (exact 16-entry frozenset from spec §3.2)
- `SNAPSHOT_TEXT_EXTENSIONS` (exact 13-entry frozenset from spec §3.2)
- `_SKIP_DIR_NAMES = frozenset({"__macosx", "__pycache__"})`
- `_SKIP_FILENAMES = frozenset({"thumbs.db", "desktop.ini"})`
- `SnapshotStatus = Literal["created", "upgraded_script_docs", "up_to_date", "awaiting_script_docs", "already_in_progress", "skipped_disabled", "skipped_no_game_dir", "skipped_unparseable_version", "skipped_game_running", "aborted_version_changed", "aborted_recent_modification", "failed"]`
- `@dataclass(frozen=True) class SnapshotCaptureResult: status: SnapshotStatus; snapshot_id: str | None = None; warnings: tuple[str, ...] = ()`

**Key functions:**
1. `vanilla_snapshots_dir(data_root: Path) -> Path` → `Path(data_root) / VANILLA_SNAPSHOTS_DIRNAME`.
2. `_iso_utc(ts: float | None = None) -> str` → UTC timestamp formatted `"%Y-%m-%dT%H:%M:%SZ"`.
3. `derive_build_id(info: GameVersionInfo | None) -> str | None`: returns `_VERSION_WITH_BUILD_RE.search(info.version).group(2).lower()` when matched, else `None`.
4. `derive_snapshot_id(info: GameVersionInfo | None) -> str | None`:
   - Primary match on `info.version` with `_VERSION_WITH_BUILD_RE` → `f"{ver}-{build.lower()}"`.
   - Fallback match on `info.raw_version or info.version` with `_VERSION_ONLY_RE` → `ver`.
   - Validate against `_SNAPSHOT_ID_RE`; return `None` if invalid or unmatched.
5. `validate_snapshot_key(snapshot_id: str) -> str`:
   - Raises `ValueError` unless `isinstance(snapshot_id, str)` and `_SNAPSHOT_ID_RE.match(snapshot_id)`.
4. `is_english_vanilla_localisation(norm_relpath: str) -> bool`:
   - Keep `.yml` files under `localisation/english/**`, under `localisation/replace/**` (when no non-English `_l_<other>.yml` suffix), and root `localisation/*_l_english.yml`.
   - Skip non-English language subfolders and any `*_l_<lang>.yml` where `<lang> != "english"`.
5. `classify_game_relpath(norm_relpath: str) -> Literal["skip", "text", "binary"]`:
   - Root files (`"/" not in norm_relpath`): `"text"` only for `launcher-settings.json`, else `"skip"`.
   - Any segment starting with `"."` or in `_SKIP_DIR_NAMES`, or filename in `_SKIP_FILENAMES` → `"skip"`.
   - Top-level dir in `_NON_VFS_GAME_TOP_DIRS` → `"skip"`.
   - Under `localisation/`: if `.yml` and not `is_english_vanilla_localisation(norm_relpath)` → `"skip"`.
   - Suffix in `SNAPSHOT_TEXT_EXTENSIONS` → `"text"`, else `"binary"`.
6. `_replace_with_retry(src: Path, dst: Path, *, attempts: int = 5, delay: float = 0.05) -> None` and `_unlink_with_retry(path: Path, *, attempts: int = 5, delay: float = 0.05) -> None`:
   - Small bounded retry loop on `PermissionError` to tolerate transient Windows sharing locks.
7. `_cleanup_stale_partials(snapshots_dir: Path, *, now: float | None = None) -> None`:
   - Remove `*.partial` files older than `STALE_PARTIAL_SECONDS`.
8. `_check_fresh_script_docs(user_dir: Path | None, game_dir: Path) -> tuple[bool, float | None, str | None, dict[str, bytes]]`:
   - Calls `_game_binary_mtime(game_dir)` (imported from `stellaris_codex.validate.script_docs`); if `None` or `user_dir is None`, returns `(False, None, None, {})`.
   - Stats `<user_dir>/logs/script_documentation/effects.log` and `triggers.log` directly; verifies both exist and `min(effects_mtime, triggers_mtime) >= game_binary_mtime`.
   - Verifies `load_script_docs(user_dir=user_dir, game_dir=game_dir) is not None` and reads raw bytes for `effects.log`, `triggers.log`, and optional `scopes.log` (never `modifiers.log`).
   - Returns `(True, game_binary_mtime, _iso_utc(min_doc_mtime), members)` (reading docs only after confirming `min(effects_mtime, triggers_mtime)` did not change during the read).
9. `class VanillaSnapshotStore`:
   - `__init__(self, data_root: Path, *, read_only: bool = False)` — lazy (does **not** create `vanilla_snapshots/` directory); exposes `self.data_root = Path(data_root)`, `self.snapshots_dir = vanilla_snapshots_dir(self.data_root)`, `self.read_only = bool(read_only)`.
   - Locks: `_capture_lock = threading.Lock()` (non-blocking in `ensure_snapshot`), `_io_lock = threading.Lock()` (short hold around `list_vanilla_snapshots`, final `os.replace`, and `delete_snapshot` `unlink`).
   - State: `_capturing: bool = False`, `last_status: str | None = None`, `last_warnings: list[str] = []`.
   - `is_capturing() -> bool`
   - `_is_valid_manifest(manifest: Any, expected_id: str) -> bool`: returns `True` only when `isinstance(manifest, dict)`, `isinstance(manifest.get("captured_at"), str)` and non-empty, `manifest.get("snapshot_id") == expected_id`, and `isinstance(manifest.get("script_docs_included"), bool)`.
   - `list_vanilla_snapshots(*, current_snapshot_id: str | None = None) -> list[dict[str, Any]]`:
     - Returns `[]` if `self.snapshots_dir` does not exist.
     - Under `_io_lock`, iterates `*.zip` files whose stem matches `_SNAPSHOT_ID_RE`, reads only `manifest.json`, validates dict shape via `_is_valid_manifest(manifest, path.stem)`, skips corrupt/invalid zips with a logged warning, sorts newest `(captured_at, snapshot_id)` descending using the file stem as `snapshot_id`.
   - `ensure_snapshot(game_dir: Path | None, user_dir: Path | None = None, *, vanilla_manifest: LayerManifest | None = None, paradox_status_fn: Callable[[], dict[str, Any]] | None = None) -> SnapshotCaptureResult`:
     - Exact check order:
       1. `read_only` → `skipped_disabled`
       2. `game_dir is None or not Path(game_dir).is_dir()` → `skipped_no_game_dir`
       3. `version_before = read_game_version(game_dir)`; `snapshot_id = derive_snapshot_id(version_before)` → `skipped_unparseable_version` if `None`
       4. Non-blocking `_capture_lock.acquire(blocking=False)` → `already_in_progress` if busy
       5. Set `_capturing = True` (cleared in `finally`, releasing `_capture_lock`); if `paradox_status_fn is not None` and `paradox_status_fn().get("stellaris_running")` → `skipped_game_running` (precedes **both** initial capture and upgrade rebuild; `paradox_status_fn is None` means not checked and capture proceeds)
       6. Under `_io_lock`, inspect existing `<snapshot_id>.zip` `manifest.json` using `_is_valid_manifest`:
          - Valid with `script_docs_included is True` → `up_to_date`
          - Valid with `script_docs_included is False` → call `_check_fresh_script_docs(user_dir, game_dir)`; if not fresh → `awaiting_script_docs`, else mark `upgrading = True` preserving original `captured_at`
          - Missing or invalid/corrupt manifest → treat as missing and rebuild (`status = "created"`)
       7. Lazy `self.snapshots_dir.mkdir(parents=True, exist_ok=True)` and `_cleanup_stale_partials(self.snapshots_dir)`.
       8. Walk `game_dir` (iterative `os.scandir`, skipping symlinks), track `newest_mtime`:
          - `"text"`: catch `OSError` **only** around source `stat()`/`read_bytes()` (skip file, increment `skipped_file_count`, append warning); let archive write errors propagate! Compute `sha256`, reuse `vanilla_manifest.files[norm_relpath].objects` when `cache_version == CACHE_VERSION` and `(size, mtime_ns)` match, else `parse_manifest_file_objects(raw, norm_relpath)`, write `game/<display_relpath>` into `<snapshot_id>.<uuid>.zip.partial`.
          - `"binary"`: record `{"display_path": display_relpath, "size": st.st_size}` in `index.json["binary_files"]` without reading bytes.
       9. Mid-update checks before commit:
          - `version_after = read_game_version(game_dir)` != `version_before` → delete `.partial`, return `aborted_version_changed`.
          - `newest_mtime > 0` and `0 <= (time.time() - newest_mtime) < RECENT_MODIFICATION_SECONDS` → delete `.partial`, return `aborted_recent_modification`.
          - Re-run `paradox_status_fn` (if provided): if `stellaris_running` became `True` during the scan, omit `script_documentation/` so half-written logs are never embedded.
       10. Re-check & read `script_documentation/*` (omitting if any doc mtime changed between stat and read), write `index.json`, and write `manifest.json` (`codex_version = stellaris_codex.__version__`, `script_docs_game_binary_mtime`, `skipped_file_count`, `warnings`, no unused `script_docs_mods_known` / `script_docs_enabled_mods`).
       11. Re-open `.partial` with `ZipFile`, verify `manifest.json` and `index.json` parse and `zf.testzip() is None`.
       12. Under `_io_lock`, `_replace_with_retry(partial, target_zip)`. On any unexpected exception, clean up `.partial`, set `self.last_status = "failed"`, and re-raise (or record warning & clear `_capturing` in `finally`).
   - `delete_snapshot(snapshot_id: str) -> None`:
     - Raises `PermissionError` if `read_only`.
     - Validates `snapshot_id = validate_snapshot_key(snapshot_id)`.
     - Raises `RuntimeError("already_capturing")` if `is_capturing()`.
     - Under `_io_lock`, raises `FileNotFoundError` if missing, else `_unlink_with_retry(target)`.

### Step 4: Write Unit Tests (`tests/test_vanilla_snapshots.py`)
Use a fixture helper that back-dates every file written under `game_dir` (including `launcher-settings.json`, which is both scanned and the `_game_binary_mtime` fallback) using `os.utime(..., (old_ts, old_ts))` where `old_ts = time.time() - 600` (so the 120 s recent-modification guard does not reject normal test fixtures; set `effects.log` and `triggers.log` mtimes `>= old_ts` for fresh-docs tests).

Cover:
- `derive_snapshot_id`, `derive_build_id`, & `validate_snapshot_key`: Steam `"Corona Borealis v4.6.2 (9281)"` → `"4.6.2-9281"` / `"9281"`, buildless `"v4.6.2"` → `"4.6.2"` / `None`, `None` / invalid / traversal rejection.
- File filtering: `_NON_VFS_GAME_TOP_DIRS` skipped, root binaries skipped while `game/launcher-settings.json` kept, non-English localisation skipped while `localisation/english/`, `localisation/replace/`, and `localisation/*_l_english.yml` kept, symlinks skipped (with Windows skip guard matching `tests/test_saves.py:240-244`), per-file `OSError` injected via `monkeypatch` on source read (skipped with `skipped_file_count` + warning in `manifest.json`), zero-read binary check (making a `.dds` unreadable via `monkeypatch` asserts no warning and size recorded in `index.json["binary_files"]`), text `.txt`/`.gui`/`.gfx`/`.yml` embedded in `game/` with SHA-256 + Clausewitz/loca `objects` (both reusing `vanilla_manifest` and cold-parsing).
- Compatibility round-trip on an **upgraded** snapshot zip (with `script_documentation/` included): `load_script_docs(snapshot_zip=...)` succeeds, `check_mod_script_docs(..., snapshot_zip=...)` succeeds, and `learn_vanilla_context(game_dir=...)` matches `learn_vanilla_context(snapshot_zip=...)` field-by-field (`anchors`, `allowed`, `seen`, `inline_scripts`, `vanilla_scripted_effects`, `vanilla_scripted_triggers`, all asserted non-empty) on a fixture containing scripted effects and inline scripts.
- `script_documentation` lifecycle:
  - `_check_fresh_script_docs` called directly with `game_binary_mtime is None` returns `False`.
  - First capture with already-fresh docs produces `script_docs_included=True` immediately.
  - `effects.log` fresh with `triggers.log` stale keeps `script_docs_included=False`.
  - Initial capture when missing/stale (`script_docs_included=False`), O(1) skip while still stale (`awaiting_script_docs`), automatic atomic upgrade when fresh `effects.log` + `triggers.log` appear (`modifiers.log` excluded, original `captured_at` preserved, `script_docs_game_binary_mtime` recorded), O(1) skip thereafter (`up_to_date`).
- Safety guards: `read_only=True` no-op (and no lazy `mkdir` on `__init__`), `skipped_no_game_dir`, `skipped_unparseable_version`, `already_in_progress`, `stellaris_running=True` skip (both initial capture and upgrade rebuild), `paradox_status_fn=None` proceeds normally, mid-scan `launcher-settings.json` version change aborts (`aborted_version_changed`) & cleans `.partial`, recent-modification abort (`aborted_recent_modification`) while future mtime is allowed, stale `.partial` cleanup (>3600s), corrupt `.zip` logged & skipped by `list_vanilla_snapshots`, unreadable/incomplete manifest (e.g. missing `captured_at` or mismatched `snapshot_id`) triggers rebuild, and unexpected write exception cleans `.partial`, releases `_capture_lock` (`is_capturing() == False`), and sets `last_status = "failed"`.
- `delete_snapshot`: `read_only` raises `PermissionError`, invalid key raises `ValueError`, active capture raises `RuntimeError("already_capturing")`, missing zip raises `FileNotFoundError`, success unlinks the zip.
- `backups.make_backup` isolation: verify `vanilla_snapshots/` is **not** copied into manual launcher backups.

---

## Verification Commands

```bash
ruff check stellaris_codex tests
python -m pytest -q
```
