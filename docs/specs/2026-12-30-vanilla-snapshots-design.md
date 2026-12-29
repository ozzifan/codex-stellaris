# Vanilla Version Snapshot Capture — Design Specification

**Date:** 2026-12-30  
**Feature Slug:** `vanilla-snapshots`  
**Workflow Kind:** `feature`  
**Parent Project:** Codex: Stellaris (`stellaris_codex`)

---

## 1. Goal, Users & Constraints

Once Steam updates *Stellaris*, the previous version's vanilla files in `<game_dir>` are overwritten on disk. Without a saved copy of the prior game build, **Codex: Stellaris** cannot tell which vanilla files or Clausewitz objects changed between versions, cannot diff **Old Vanilla → New Vanilla** beside a player's mods, and cannot run script-documentation checks offline against an older release.

This feature adds automatic, compact (~20 MB per version), self-contained vanilla snapshots captured in the background whenever Codex sees an unarchived *Stellaris* build:

1. **Zero-effort automatic background capture:** After vanilla indexing finishes on startup or **Re-index**, a background daemon thread checks the installed game version from `launcher-settings.json`. If no snapshot exists yet for that build, Codex archives it atomically to `<data_root>/vanilla_snapshots/<snapshot_id>.zip` without blocking startup, UI readiness, or `CodexState._lock`.
2. **Keep all versions by default + view & prune in `Backups` modal:** Codex retains every captured game version indefinitely (no automatic pruning cap yet). A new **Vanilla game snapshots** section inside the existing **Backups** modal (`BackupsModal.tsx`, available in both **Simple** and **Advanced** mode) lists captured versions with capture date, `script_documentation` status, and file size, and lets users manually delete older versions while protecting the currently installed game version.
3. **Drop-in compatibility with existing script checks:** The archive layout (`manifest.json` with root `"game_version"`, `game/<relpath>`, and optional `script_documentation/{effects,triggers,scopes}.log`) matches what `stellaris_codex/validate/script_docs.py` (`load_script_docs(snapshot_zip=...)`) and `stellaris_codex/validate/script_check.py` (`_iter_zip_game_txt_files`, `_resolve_installed_version`) already consume.

### Non-Goals & Guardrails
- **No modifications to game, user, or Workshop files:** Strictly read-only against `<game_dir>` and `<user_dir>`. Writes only under `<data_root>/vanilla_snapshots/`.
- **Read-only mode (`--check`, `--validate`, `read_only=True`):** Never runs automatic capture or writes to `<data_root>/vanilla_snapshots/`.
- **Manual launcher backups stay small:** `backups.make_backup` (`stellaris_codex/backups.py:436-445`) intentionally continues copying only `playsets/` and `_CODEX_FILES` (`mod_records.json`, `campaign_records.json`), **not** `vanilla_snapshots/`.
- **No automatic pruning cap yet:** All captured game versions are kept until manually deleted (a user-configurable retention limit can be added later alongside a settings tab).
- **Zero bytes read from large binary assets:** Reading ~33 GB of `.dds`, `.wav`, `.mesh`, audio, and archive binaries on startup is unacceptable. Only text/script/UI/GFX/CSV/shader and English localisation files are read, hashed, and compressed (~80 MB uncompressed / ~20 MB zipped); binary VFS files record `(display_path, size)` from `stat()` alone.

---

## 2. Approaches Considered

| Approach | Summary | Trade-offs |
|---|---|---|
| **1. Self-contained `.zip` per game build (`<data_root>/vanilla_snapshots/<snapshot_id>.zip`) + precomputed `index.json` + `Backups` modal list/prune (Selected)** | Archive vanilla text/UI/English `.yml` files under `game/`, precomputed file SHA-256 + object `normalized_hash`es + binary `(display_path, size)` in `index.json`, `manifest.json`, and non-stale `script_documentation/{effects,triggers,scopes}.log`. Delete older versions directly inside the existing **Backups** modal. | ~20 MB per version; drop-in compatible with `load_script_docs(snapshot_zip=...)` and `script_check.py`; preserves full vanilla text for future **Old Vanilla → New Vanilla** line diffs; trivial single-file delete; zero bytes read from ~33 GB of textures/audio. |
| **2. Hash-only JSON snapshots (~2 MB, no source text)** | Store only file SHA-256s, binary sizes, and Clausewitz object hashes in JSON without archiving `game/` text files. | ~10× smaller and slightly faster to write, but cannot show **Old Vanilla → New Vanilla** line diffs after a game update and cannot feed `script_check(snapshot_zip=...)`. Rejected. |
| **3. Content-addressed loose blob store across versions** | Deduplicate unchanged text files across minor hotfixes (`4.6.2` → `4.6.3`) in a shared blob directory with reference-counted pruning. | Saves ~15 MB per minor hotfix, but creates thousands of small files on Windows/NTFS, requires reference-counting GC on delete, and breaks single-file `.zip` compatibility with `script_docs.py` / `script_check.py`. Rejected. |

---

## 3. Architecture & Detailed Design

### 3.1 Module & Snapshot Identity (`stellaris_codex/vanilla_snapshots.py`)

Create a pure Python module `stellaris_codex/vanilla_snapshots.py` (no FastAPI or `stellaris_codex.api` imports).

- **Storage directory:** `<data_root>/vanilla_snapshots/` (`VANILLA_SNAPSHOTS_DIRNAME = "vanilla_snapshots"`). Always lives inside `data_root` (independent of any custom `backup_dir` in `backup_settings.json`, matching `workshop_sync`).
- **Snapshot ID (`snapshot_id`) derivation (`derive_snapshot_id(info: GameVersionInfo | None) -> str | None`):**
  - Primary match on `info.version`: `r"v?(\d+(?:\.\d+)+)\s*\(([A-Za-z0-9_-]+)\)"` -> `f"{ver}-{build.lower()}"` (e.g., `"Corona Borealis v4.6.2 (9281)"` -> `"4.6.2-9281"`, producing `4.6.2-9281.zip`).
  - Fallback match on `info.raw_version or info.version` when no parenthesized build token is present: `r"v?(\d+(?:\.\d+)+)"` -> `f"{ver}"` (e.g., `"4.6.2"`).
  - Strict validation regex: `_SNAPSHOT_ID_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)+(?:-[a-z0-9][a-z0-9_-]*)?\Z")`.
  - Helper `validate_snapshot_key(snapshot_id: str) -> str` raises `ValueError` on path traversal, empty strings, or unparseable keys.

---

### 3.2 File Selection: Non-VFS Denylist, Archived Text Files & Stat-Only Binary Files

Walk `<game_dir>` with `os.scandir` / iterative traversal, skipping any symlink (`is_symlink()`) so scanning never escapes `game_dir`:

- **Root-level files (`"/" not in relpath`):** Include **only** `launcher-settings.json` (archived at `game/launcher-settings.json`). Skip all other root files (`stellaris.exe`, `*.dll`, `*.msi`, etc.).
- **Dotfiles & OS junk:** Skip any path with a segment starting with `"."` or in `{"__macosx", "__pycache__"}`, or filename in `{"thumbs.db", "desktop.ini"}` (case-insensitive).
- **Top-level non-VFS distribution directory denylist (`_NON_VFS_GAME_TOP_DIRS`):**
  ```python
  _NON_VFS_GAME_TOP_DIRS = frozenset({
      "assets",
      "crash_reporter",
      "curated_save_games",
      "dlc",
      "dlc_metadata",
      "ebook",
      "licenses",
      "locales",
      "pdx_launcher",
      "pdx_online_assets",
      "plugins",
      "previewer_assets",
      "soundtrack",
      "tools",
      "tweakergui_assets",
      "wallpaper",
  })
  ```
  *Why a denylist instead of an allowlist:* Any new gameplay VFS folder added by a future *Stellaris* expansion is captured automatically without needing a Codex code update, while multi-GB bonus soundtracks, ebooks, wallpapers, and bundled launcher binaries are excluded.
- **Localisation language filter:** Under `localisation/`, archive and hash **only English** `.yml` files:
  - Keep `.yml` files under `localisation/english/**`, under `localisation/replace/**` (when filename ends with `_l_english.yml` or has no non-English `_l_<other>.yml` suffix), and root `localisation/*_l_english.yml` files.
  - Skip non-English language subfolders (`localisation/braz_por/`, `french/`, `german/`, `japanese/`, `korean/`, `polish/`, `russian/`, `simp_chinese/`, `spanish/`, etc.) and any `*_l_<lang>.yml` file whose `<lang>` is not `english`.
- **Archived text extensions (`SNAPSHOT_TEXT_EXTENSIONS`):**
  ```python
  SNAPSHOT_TEXT_EXTENSIONS = frozenset({
      ".txt",
      ".yml",
      ".gui",
      ".gfx",
      ".asset",
      ".shader",
      ".fxh",
      ".sfx",
      ".csv",
      ".lua",
      ".json",
      ".xml",
      ".settings",
  })
  ```
  - Read raw bytes once, compute `sha256`, write raw bytes to `game/<display_relpath>` in the zip (`ZIP_DEFLATED`), and record `{display_path, size, sha256, objects}` in `index.json`.
  - **Clausewitz & localisation object reuse:** When an in-memory `vanilla_manifest: LayerManifest | None` (with `vanilla_manifest.cache_version == CACHE_VERSION`) is supplied and `vanilla_manifest.files.get(norm_relpath)` has matching `(size, mtime_ns)`, reuse its parsed `objects` (`object_id`, `kind`, `normalized_hash`) directly without re-parsing. Otherwise call `parse_manifest_file_objects(raw, norm_relpath)` (exported from `stellaris_codex/index/cache.py`, wrapping `_parse_file_objects`).
- **Binary VFS files (all other non-skipped files in VFS folders, e.g. `.dds`, `.mesh`, `.anim`, `.wav`, `.ogg`, `.png`, `.tga`, `.fnt`, `.ttf`, `.otf`):**
  - Do **not** read file bytes and do **not** embed in `game/` (`0` bytes read across textures and audio).
  - Record `{"display_path": display_relpath, "size": st.st_size}` under `binary_files[norm_relpath]` in `index.json` using `stat()` / `DirEntry.stat()`.

---

### 3.3 Zip Archive Layout, `script_documentation` Upgrade Rule & Atomic Write

#### Archive Members (`<data_root>/vanilla_snapshots/<snapshot_id>.zip`)
1. **`manifest.json` (`SNAPSHOT_FORMAT_VERSION = 1`):**
   ```json
   {
     "format_version": 1,
     "codex_version": "0.1.0-beta.9",
     "snapshot_id": "4.6.2-9281",
     "game_version": "Corona Borealis v4.6.2 (9281)",
     "raw_version": "v4.6.2",
     "build_id": "9281",
     "mods_compatibility_version": "4.6",
     "captured_at": "2026-12-30T03:00:00Z",
     "updated_at": "2026-12-30T03:00:00Z",
     "text_file_count": 5240,
     "text_bytes": 78412000,
     "binary_file_count": 38410,
     "binary_bytes": 31450000000,
     "object_count": 41200,
     "script_docs_included": true,
     "script_docs_written_at": "2026-12-29T18:00:00Z",
     "script_docs_mods_known": true,
     "script_docs_enabled_mods": []
   }
   ```
   *(Keeping `"game_version"` at the root of `manifest.json` preserves compatibility with `script_check.py:_resolve_installed_version`.)*
2. **`index.json`:**
   ```json
   {
     "format_version": 1,
     "snapshot_id": "4.6.2-9281",
     "cache_version": 9,
     "text_files": {
       "interface/planet_view.gui": {
         "display_path": "interface/planet_view.gui",
         "size": 94120,
         "sha256": "...",
         "objects": []
       },
       "common/buildings/00_capital_buildings.txt": {
         "display_path": "common/buildings/00_capital_buildings.txt",
         "size": 58210,
         "sha256": "...",
         "objects": [
           {"object_id": "building_capital", "kind": "block", "normalized_hash": "..."}
         ]
       }
     },
     "binary_files": {
       "gfx/interface/icons/buildings/building_capital.dds": {
         "display_path": "gfx/interface/icons/buildings/building_capital.dds",
         "size": 16512
       }
     }
   }
   ```
3. **`game/<display_relpath>`:** Raw bytes of every archived text file (`ZIP_DEFLATED`).
4. **`script_documentation/{effects.log,triggers.log,scopes.log}`** (never `modifiers.log`):
   - Included when `<user_dir>/logs/script_documentation/` passes `load_script_docs(user_dir=user_dir, game_dir=game_dir)` with `docs is not None` **and** `min(effects_mtime, triggers_mtime) >= _game_binary_mtime(game_dir)` (stat both `effects.log` and `triggers.log` directly in `vanilla_snapshots.py`, because `script_docs._load_from_dir` currently checks `effects.log`'s mtime only).
   - `script_docs_enabled_mods`: read from `<user_dir>/dlc_load.json["enabled_mods"]` when `dlc_load.json` exists and `dlc_load.stat().st_mtime <= min_doc_mtime + 0.001` (`script_docs_mods_known = True`); otherwise `script_docs_mods_known = False`, `script_docs_enabled_mods = []`.

#### Fast Listing (No Extra Sidecar File)
- `list_vanilla_snapshots()` reads only `manifest.json` from each `*.zip` in `vanilla_snapshots/` via `ZipFile.read("manifest.json")` (central directory + ~500 bytes, without decompressing `game/` or `index.json`).
- Corrupt or unreadable `.zip` files (or non-matching filenames) are logged as warnings and skipped so listing never crashes.

#### Immediate Capture + Automatic `script_documentation` Upgrade
- If `<snapshot_id>.zip` does **not** exist: build and commit it immediately (even if `script_documentation` is missing or stale, recording `script_docs_included: False`).
- If `<snapshot_id>.zip` **already** exists with `script_docs_included: True`: O(1) fast return (`status = "up_to_date"`), zero `game_dir` scan.
- If `<snapshot_id>.zip` **already** exists with `script_docs_included: False`: check `<user_dir>/logs/script_documentation/` first (fast `stat()` + `load_script_docs` check). If still missing or stale, O(1) fast return (`status = "awaiting_script_docs"`), zero `game_dir` scan. Only once fresh non-stale `effects.log` + `triggers.log` exist does Codex rebuild `<snapshot_id>.zip` atomically (preserving original `captured_at`, updating `updated_at` and `script_docs_*` fields, `status = "upgraded_script_docs"`).

#### Mid-Update & Atomic Write Safety
- Sweep stale `*.partial` files older than `3600` seconds in `vanilla_snapshots/` before writing.
- Check `stellaris_running` via `paradox_status_fn`: if *Stellaris* is running, skip automatic capture (`status = "skipped_game_running"`). (An idle Paradox Launcher does not block reading `<game_dir>`.)
- Read `version_before = read_game_version(game_dir)` before scanning and `version_after = read_game_version(game_dir)` after writing all entries to `<snapshot_id>.<uuid>.zip.partial`. If `version_after != version_before` (e.g., Steam updated *Stellaris* mid-scan), delete `.partial` and abort (`status = "aborted_version_changed"`).
- Re-open `.partial` with `ZipFile` to verify `manifest.json` and `index.json` parse and `zf.testzip() is None`, then commit atomically via `os.replace(partial, target_zip)`. Always remove `.partial` in `finally` on any exception.

---

### 3.4 `CodexState` Integration & Live `game_version` Refresh (`stellaris_codex/api/state.py`, `stellaris_codex/api/routers/system.py`)

- **Refresh `game_version` on Re-index:** At the start of `CodexState._reindex_unlocked` (when `self.paths.game_dir is not None and self.paths.game_dir.is_dir()`), refresh `self.paths = replace(self.paths, game_version=read_game_version(self.paths.game_dir))` *before* `_refresh_descriptors()`, so a long-running tray instance detects a *Stellaris* update on **Re-index**.
- **`VanillaSnapshotStore` on `CodexState`:**
  - Instantiate `self.vanilla_snapshot_store = VanillaSnapshotStore(self.data_root, read_only=self.read_only)` with an internal `threading.Lock()` and `is_capturing()` state flag so capture and `DELETE` serialize cleanly without ever holding `CodexState._lock`.
  - Add optional `auto_snapshot_vanilla: bool | None = None` parameter to `CodexState.__init__` (defaulting to `bool(defer_index and not read_only)`) and pass it through from `create_app`:
    - CLI (`cli.py:390`) and Windows Tray (`tray.py:478`) startups pass `defer_index=True`, `read_only=False` → automatic capture **enabled**.
    - `--check` / `--validate` (`read_only=True`) → **disabled**.
    - Synchronous unit tests (`CodexState(..., defer_index=False)`) → **disabled** by default unless `auto_snapshot_vanilla=True` is explicitly passed (preventing stray background threads from racing with `tmp_path` teardown).
- **Trigger sites:**
  - End of `CodexState._background_reindex_worker`, after `self.reindex(...)` completes and `self._lock` has been released, when `self.auto_snapshot_vanilla` is `True`: calls `self.run_vanilla_snapshot_capture()`.
  - End of synchronous `POST /api/reindex` (`background=False` in `system.py:94`) when `state.auto_snapshot_vanilla` is `True`: spawns `state.start_background_vanilla_snapshot()`.
  - `run_vanilla_snapshot_capture()` briefly reads `(self.paths.game_dir, self.paths.user_dir, self.vanilla_manifest)` under `self._lock`, then calls `self.vanilla_snapshot_store.ensure_snapshot(...)` **completely outside `self._lock`**, logging `INFO` on creation/upgrade and `WARNING` on error (never crashing the server or failing indexing).

---

### 3.5 API & `BackupsModal` Integration

#### `GET /api/backups` (`stellaris_codex/api/routers/backups.py`)
Extend `backups_payload(state)` (and therefore all `BackupsResponse`-returning backup routes that spread `**backups_payload(state)`) with:
```python
"vanilla_snapshots_dir": str(state.vanilla_snapshot_store.snapshots_dir),
"current_vanilla_snapshot_id": current_id,   # from live read_game_version(state.paths.game_dir)
"vanilla_snapshot_capturing": state.vanilla_snapshot_store.is_capturing(),
"vanilla_snapshots": snapshots_list,         # sorted newest captured_at / snapshot_id first
"vanilla_snapshots_size": sum(s["size"] for s in snapshots_list),
```
Each item in `vanilla_snapshots`:
```python
{
    "snapshot_id": str,                      # e.g. "4.6.2-9281"
    "filename": str,                         # e.g. "4.6.2-9281.zip"
    "game_version": str,                     # e.g. "Corona Borealis v4.6.2 (9281)"
    "raw_version": str,                      # e.g. "v4.6.2"
    "build_id": str | None,                  # e.g. "9281"
    "mods_compatibility_version": str,       # e.g. "4.6"
    "captured_at": str,
    "updated_at": str,
    "size": int,                             # zip size in bytes on disk
    "text_file_count": int,
    "binary_file_count": int,
    "object_count": int,
    "script_docs_included": bool,
    "is_current": bool,                      # snapshot_id == current_id
}
```

#### `DELETE /api/backups/vanilla-snapshots/{snapshot_id}`
Handler `delete_vanilla_snapshot_entry` in `stellaris_codex/api/routers/backups.py` (already exempt from `_readiness_gate` via `path.startswith("/api/backups/")` in `app.py:85`):
- `403` if `state.read_only`.
- `400` if `snapshot_id` fails `validate_snapshot_key`.
- `409` if `snapshot_id == current_vanilla_snapshot_id(state.paths.game_dir)` (*"The snapshot for the currently installed Stellaris version is kept automatically and cannot be deleted."*), or if a capture for `snapshot_id` is currently in progress.
- `404` if `<snapshot_id>.zip` does not exist.
- `500` on `OSError`.
- On success, deletes `<snapshot_id>.zip` under the snapshot store lock and returns `backups_payload(state)`.

#### `BackupsModal.tsx` UI (`web/src/components/BackupsModal.tsx`, `web/src/api/types.ts`, `web/src/api/client.ts`)
Add a **`Vanilla game snapshots ({data.vanilla_snapshots.length}, {formatBytes(data.vanilla_snapshots_size)})`** section between **Backups** and **Recycle bin**:
- Show a `Capturing current game version…` indicator pill when `data.vanilla_snapshot_capturing` is `true`.
- Short helper line explaining snapshots are captured automatically in `data.vanilla_snapshots_dir` (~20 MB per game update) for future update comparisons.
- Empty state when `data.vanilla_snapshots.length === 0`.
- Per-snapshot row showing:
  - `s.game_version` (or `s.snapshot_id`),
  - **`Current version`** cyan badge when `s.is_current`,
  - **`Script docs`** emerald badge when `s.script_docs_included`, or **`Script docs pending`** slate badge (with tooltip explaining they are added automatically once *Stellaris* has written fresh `logs/script_documentation/`),
  - `Captured {formatWhen(s.captured_at)} · {formatBytes(s.size)}`,
  - **`Delete`** button: disabled when `readOnly || busy !== null || s.is_current` (with `title="The currently installed game version is kept automatically"` when `s.is_current`). Prompts `window.confirm` before calling `api.deleteVanillaSnapshot(s.snapshot_id)`.

---

## 4. Concurrency, Safety & Error Handling

- **Locking discipline:** `CodexState._lock` is never held during directory scanning, file hashing, zip compression, or zip verification. `VanillaSnapshotStore._lock` serializes concurrent capture and delete operations cleanly.
- **Delete vs. capture race:** `DELETE /api/backups/vanilla-snapshots/{snapshot_id}` uses a non-blocking check or `is_capturing()` check for the target `snapshot_id` and returns `409 Conflict` if a capture of that version is actively writing.
- **Corrupt / partial files:** Incomplete `.partial` files are deleted immediately on error or swept if older than 3600s; corrupt `.zip` files in `vanilla_snapshots/` are logged and skipped during listing.
- **Platform paths:** Relative paths inside `manifest.json`, `index.json`, and `game/` always use lowercase keys for lookup and original-case POSIX forward-slash `display_path` values for archive members and future display.

---

## 5. Testing & Documentation Plan

- **Python unit & API tests (`tests/test_vanilla_snapshots.py`, plus `tests/test_api.py` route count `86` → `87`):**
  - `derive_snapshot_id` & `validate_snapshot_key`: Steam `"Corona Borealis v4.6.2 (9281)"` → `"4.6.2-9281"`, buildless `"v4.6.2"` → `"4.6.2"`, traversal/invalid rejection.
  - File filtering: `_NON_VFS_GAME_TOP_DIRS` skipped, root binaries skipped while `game/launcher-settings.json` kept, non-English localisation skipped while `localisation/english/`, `localisation/replace/`, and `localisation/*_l_english.yml` kept, symlinks skipped, binary `.dds`/`.mesh` recorded in `index.json["binary_files"]` by size without embedding in zip, text `.txt`/`.gui`/`.gfx`/`.yml` embedded in `game/` with SHA-256 + Clausewitz/loca `objects` (both reusing `vanilla_manifest` and cold-parsing).
  - Compatibility round-trip: pass the generated `<snapshot_id>.zip` directly to `load_script_docs(snapshot_zip=...)` and `check_mod_script_docs(..., snapshot_zip=...)` and assert both succeed.
  - `script_documentation` lifecycle: initial capture when missing/stale (`script_docs_included=False`), O(1) skip while still stale, automatic atomic upgrade when fresh `effects.log` + `triggers.log` appear (`modifiers.log` excluded, original `captured_at` preserved), O(1) skip thereafter.
  - Safety guards: `read_only=True` no-op, `stellaris_running=True` skip, mid-scan `launcher-settings.json` version change aborts & cleans `.partial`, stale `.partial` cleanup (>3600s), corrupt `.zip` logged & skipped by `list_vanilla_snapshots`.
  - Live version refresh: `CodexState._reindex_unlocked` refreshes `self.paths.game_version` when `launcher-settings.json` changes, plus `defer_index=True` background capture test.
  - API & backup isolation: `GET /api/backups` lists snapshots; `DELETE /api/backups/vanilla-snapshots/{snapshot_id}` returns `409` on `is_current` or active capture, `403` on `read_only`, `400` on invalid ID, `404` on missing, `200` on older version delete; verify `backups.make_backup` does **not** copy `vanilla_snapshots/`.
- **Frontend tests (`web/src/__tests__/BackupsModal.test.tsx`, plus any other test fixture mocking `getBackups`):**
  - Renders **Vanilla game snapshots** list, `Current version` badge + disabled Delete button on current version, `Script docs` / `Script docs pending` badges, `Capturing current game version…` indicator, and confirmation + `deleteVanillaSnapshot` call on older snapshots.
- **Documentation & static bundle:**
  - Add entry under `## [Unreleased]` in `CHANGELOG.md`.
  - Update `README.md` (**Features**, **Where Codex Keeps Its Data**, module tree) and `ARCHITECTURE.md`.
  - Run `ruff check stellaris_codex tests`, `python -m pytest -q`, `npm run lint --prefix web`, `npm test --prefix web`, `(cd web && npx tsc --noEmit)`, and `npm run build --prefix web` sequentially, and commit rebuilt `stellaris_codex/static/`.
