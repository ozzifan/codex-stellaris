# Stellaris Codex — Sub-project 1: Core Engine, Load Order Manager & Conflict Inspector

**Date:** 2026-12-13
**Status:** Implemented (v0.1)
**License Target:** MIT (open-source public release after testing)
**Credits:** Authored by Gemini; external review by GLM.

## 1. Overview & Phased Roadmap

**Stellaris Codex** is a local, load-order-aware mod manager and Clausewitz conflict inspector for *Stellaris*, designed as a sibling project to *BG3 Mod Codex*. Unlike BG3 Mod Codex (which sits beside Mod Organizer 2), Stellaris Codex owns playset and load-order management directly, models Stellaris's file-level and FIOS/LIOS object-level override rules accurately, and prepares the foundation for out-of-order conflict patching.

The full project is decomposed into four incremental sub-projects:

1. **Sub-project 1 (This Spec): Core Engine, Load Order Manager & Conflict Inspector**
   Cross-platform Stellaris & Workshop discovery, named playsets with MO2-style section separators, Paradox Launcher (`dlc_load.json` + `launcher-v2.sqlite`) sync with backups and running-process guards, cached Steam Workshop metadata & collection import, incremental cached Clausewitz `.txt`/`.yml` parsing, exact Tier 1 (file) + Tier 2 (FIOS/LIOS/MERGE object) conflict resolution, and the FastAPI + React web UI.
2. **Sub-project 2: Multi-Patch Mod Builder & Deployer**
   Create and manage one or more Git-backed local patch mods, cherry-pick or merge conflicting blocks/files out of load order with automatic FIOS/LIOS filename generation so the patch wins in Stellaris, and deploy `.mod` descriptors + mod folders into the active playset.
3. **Sub-project 3: Validator, Health Audit & What-If Sandbox**
   Baseline load-order health audit (version mismatches, missing/late dependencies, `replace_path` clobbers, dead/duplicate descriptors) and read-only What-If simulation for testing mod additions or reorders.
4. **Sub-project 4: Stellaris Encyclopedia / Catalog**
   Resolved English browsing for Technologies, Civics, Traditions, Buildings, Traits, Ship Components, and related game entities.

**Scope of this spec:** Sub-project 1 only. Patch generation, baseline health audits, What-If sandboxing, and encyclopedia browsing are explicitly deferred to Sub-projects 2–4.

---

## 2. Public Release, Licensing & Documentation

Stellaris Codex is structured from day one for clean MIT open-source release:

- **`LICENSE`**: Standard MIT License.
- **`NOTICE.md`**:
  - States that *Stellaris* and the Clausewitz engine are copyright Paradox Interactive AB, and that Stellaris Codex is an unofficial, non-affiliated fan tool.
  - Acknowledges *Irony Mod Manager* and the *Stellaris Wiki* Modding documentation as prior art for Stellaris per-folder FIOS/LIOS override semantics.
  - Acknowledges Gemini as author and GLM as external reviewer.
- **`config.example.json`**: Template configuration showing optional `game_dir`, `user_dir`, and `workshop_dir` keys; real `config.json` is gitignored.
- **`README.md`**: Primary user and contributor documentation covering:
  - Installation (`pip install -e .`, `pip install -e ".[dev]"`, optional `web/` Node build) and startup (`python run.py`).
  - All CLI flags (`--check`, `--rebuild`, `--no-open`, `--host`, `--port`, `--game-dir`, `--user-dir`, `--workshop-dir`) and environment variables.
  - `config.json` and cross-platform path discovery precedence.
  - **How Stellaris Overrides Work:** Plain-English explanation of load order (file-path overwrites + `replace_path`) vs. per-folder ASCII filename sorting (**FIOS** vs. **LIOS** vs. **Additive Merge**), and when reordering fixes a conflict vs. when a patch mod is needed.
  - Playsets, MO2-style collapsible separators, Paradox Launcher sync (`.codex.bak` backups + running-process safety guard), and Steam Workshop collection import.
  - Development, `pytest`, TypeScript type-checking, Vite build commands, and authorship/review acknowledgements (Gemini as author, external review by GLM).
- **Repository Hygiene:** Runtime data directories (`playsets/`, `.stellariscodex_cache/`, `config.json`) live at the repository/working root and are anchored with leading `/` in `.gitignore` (`/.stellariscodex_cache/`, `/playsets/`, `/config.json`) so personal paths, game assets, and user playsets are never committed while the `stellaris_codex/playsets/` source package remains tracked. Zero personal or machine-specific paths appear in source code or tests. The compiled `stellaris_codex/static/` bundle is tracked in git so Python-only end users can run the app without Node.js.

---

## 3. Repository Layout & Tech Stack

Mirrors `BG3mod Codex` directly for consistent tooling and developer workflow:

```text
run.py                       # CLI launcher wrapper (default: serve + open browser)
pyproject.toml               # Python 3.11+, fastapi, uvicorn, httpx (dev: pytest)
config.example.json          # Example local path override config
LICENSE                      # MIT License
NOTICE.md                    # Trademark & prior-art notices
README.md                    # User & developer documentation
stellaris_codex/
  __init__.py
  __main__.py                # `python -m stellaris_codex` entrypoint
  cli.py                     # Argument parser (--check, --rebuild, --no-open, --host, --port, etc.)
  env.py                     # Cross-platform Stellaris / User / Workshop discovery
  model/
    __init__.py
    types.py                 # Dataclasses: ModDescriptor, Playset, FileEntry, ObjectDef, ConflictRecord, ProvenanceEntry
  formats/
    __init__.py
    descriptor.py            # .mod & descriptor.mod parser (path, archive, replace_path, deps, tags)
    clausewitz.py            # Pure-Python Clausewitz .txt tokenizer & top-level block extractor
    localisation.py          # Paradox l_english.yml key/value & line-span parser
    vdf.py                   # Minimal Valve VDF text parser (libraryfolders.vdf, appworkshop_281990.acf)
  playsets/
    __init__.py
    store.py                 # Codex playsets JSON (playsets/<slug>.json) with MO2-style separators
    paradox_sync.py          # Import from / apply to dlc_load.json + launcher-v2.sqlite + process guard
    steam_api.py             # Cached Steam Workshop HTTP client & collection importer
  index/
    __init__.py
    rules.py                 # Data-driven Stellaris folder rules (FIOS / LIOS / MERGE / FILE_ONLY)
    cache.py                 # Incremental per-mod disk cache (.stellariscodex_cache/)
    vfs.py                   # Tier 1 file VFS + replace_path planner (loose + .zip)
    resolver.py              # Tier 2 WorldIndex builder (file + object conflicts & provenance)
  api/
    __init__.py
    app.py                   # FastAPI REST API + SPA static serving
  static/                    # Compiled Vite/React bundle (from `npm run build` in web/, tracked for zero-Node installs)
web/                         # Vite + React + TypeScript + Tailwind CSS frontend
tests/                       # pytest unit, integration, and FastAPI TestClient suite
```

**Dependencies:**
- **Backend:** Python 3.11+, `fastapi>=0.115`, `uvicorn>=0.30`, `httpx>=0.27` (used for both the Steam Workshop client and FastAPI `TestClient` in `pytest`).
- **Frontend:** Node 20+, Vite, React, TypeScript, Tailwind CSS (compiled to `stellaris_codex/static/` so end users only need Python to run the app).

---

## 4. Cross-Platform Path Discovery (`env.py`)

`discover_paths()` resolves three roots:
1. `game_dir`: Stellaris installation root (containing `common/`, `events/`, `localisation/`, `launcher-settings.json`, `stellaris.exe` or `stellaris`). Also reads `<game_dir>/launcher-settings.json` (`version`, `rawVersion`, `modsCompatibilityVersion`) to detect the installed Stellaris version for mod compatibility badges and version-aware folder rules.
2. `user_dir`: Paradox user data directory (containing `mod/`, `dlc_load.json`, `launcher-v2.sqlite`).
3. `workshop_dir`: Steam Workshop content folder for AppID `281990` (`steamapps/workshop/content/281990`) and `appworkshop_281990.acf` when present.

**Resolution Precedence:**
1. **CLI flags / environment variables:** `--game-dir` / `STELLARIS_GAME`, `--user-dir` / `STELLARIS_USER`, `--workshop-dir` / `STELLARIS_WORKSHOP`.
2. **`config.json`:** Checked in the current working directory, then repository root (`game_dir`, `user_dir`, `workshop_dir`).
3. **Platform auto-discovery:**
   - **Windows:** Steam install path via Windows registry (`HKCU\Software\Valve\Steam`, `HKLM\SOFTWARE\WOW6432Node\Valve\Steam`), parsed through `steamapps/libraryfolders.vdf` to locate AppID `281990` (`Stellaris` + `workshop/content/281990`), plus standard GOG (`C:\GOG Games\Stellaris`) / Xbox-MS Store fallback checks or explicit `config.json`; user dir resolved via Windows Known Folder (`SHGetFolderPathW` / `CSIDL_PERSONAL` for `Documents\Paradox Interactive\Stellaris`, handling OneDrive redirection) with `%USERPROFILE%\Documents\Paradox Interactive\Stellaris` fallback.
   - **Linux:** Native Steam (`~/.local/share/Steam`, `~/.steam/steam`, Flatpak `~/.var/app/com.valvesoftware.Steam/.local/share/Steam`) via `libraryfolders.vdf`; user dir at `~/.local/share/Paradox Interactive/Stellaris` (and Proton `compatdata/281990` fallback).
   - **macOS:** Steam (`~/Library/Application Support/Steam`) via `libraryfolders.vdf`; user dir at `~/Documents/Paradox Interactive/Stellaris`.

If `game_dir` or `user_dir` cannot be located or fails validation, `--check` reports clear diagnostics and API startup enters an unconfigured error state rather than crashing silently. Note: Stellaris `dlc/*.zip` archives contain only audio/music assets while DLC gameplay scripts live in the loose vanilla tree, so DLC `.zip` layering is out of scope for Sub-project 1.

---

## 5. Formats & Parsers (`formats/`)

### 5.1 `.mod` & `descriptor.mod` (`formats/descriptor.py`)
Parses Paradox descriptor syntax into `ModDescriptor`:
- `registry_id`: Relative descriptor key used by `dlc_load.json` and `launcher-v2.sqlite` (e.g., `mod/ugc_683230077.mod`).
- `name`, `supported_version`, `remote_file_id` (Steam Workshop ID), `tags`, `picture`, and optional `version`.
- `path` (loose folder root) and `archive` (`.zip` archive path, resolved relative to `user_dir` when relative).
- `replace_path`: List of normalized relative directories (e.g., `common/solar_system_initializers`).
- `dependencies`: Mod names listed in `dependencies={ ... }`.
- Non-fatal `parse_warnings` list if any field is malformed or target directory/archive is missing on disk.

### 5.2 Valve VDF (`formats/vdf.py`)
Minimal recursive-descent Valve KeyValues (VDF) text parser supporting quoted keys/values, nested `{ ... }` blocks, and `//` comments. Used for:
- `libraryfolders.vdf`: Discovering Steam library roots and installed AppID `281990`.
- `appworkshop_281990.acf`: Reading `WorkshopItemsInstalled` (`size`, `timeupdated`, `manifest`) and `WorkshopItemDetails` (`latest_timeupdated`, `latest_manifest` when present as an offline staleness signal) to detect stale local Workshop downloads compared to Steam API `time_updated`.

### 5.3 Clausewitz `.txt` Tokenizer & Block Extractor (`formats/clausewitz.py`)
Pure-Python tokenizer and top-level extractor designed for speed and fidelity on Stellaris scripts:
- **Tokenizer:** Handles `#` line comments, `"..."` quoted strings with escapes, `{` / `}` brace nesting, `=`, `>=`, `<=`, `!=`, `<`, `>`, and `@scripted_variable` declarations/references.
- **Top-level extraction:** Yields `ObjectDef` records for each top-level statement/block, capturing:
  - `object_id`: Key identifier (see folder-specific rules below).
  - `kind`: Actual Clausewitz top-level keyword (e.g., `country_event`, `NGameplay`, `scripted_variable`) or folder-derived `entry` for standard `key = { ... }` blocks.
  - `start_line`, `end_line`: 1-based inclusive line span in the source file for on-demand diff extraction.
  - `normalized_hash`: SHA-256 of the token stream **excluding comments and insignificant whitespace**, so two layers that only differ in comments or indentation are recognized as `identical_override`.
- **Stellaris-specific extractors:**
  - **Standard `common/*` files:** Top-level `key = { ... }` uses `key` as `object_id`. Top-level `@var = value` statements are tracked as global `scripted_variable` objects **only** inside `common/scripted_variables/`; in all other `common/*.txt` files, `@var` definitions are file-scoped by the Clausewitz engine and are excluded from cross-file Tier 2 conflict resolution.
  - **`events/*.txt`:** Matches any top-level block whose keyword is `event` or ends with `_event` (skipping `namespace` and `inline_script` statements). The extractor inspects the inner `id = <namespace>.<number>` field and uses that event ID as `object_id` (emitting a non-fatal parse warning if `id` is missing).
  - **`common/defines/*.txt`:** Stellaris defines override per-key inside top-level `NGroup = { KEY = val }` blocks. The extractor emits `NGroup.KEY` as `object_id` with each key's line span and normalized hash.

### 5.4 Paradox Localisation `.yml` (`formats/localisation.py`)
Recursively scans `localisation/english/**/*.yml` (capturing `name_lists/` and `random_names/` subdirectories) and `localisation/replace/**/*.yml` (handling UTF-8 BOM, `l_english:` header, `#` comments, and `key:0 "text"` / `key "text"` entries; English-only in Sub-project 1):
- Extracts `object_id` (the localisation key), `version_tag`, `start_line..end_line`, and `normalized_hash` (normalized value string).
- Tracks whether the file sits under `localisation/replace/` so the Tier 2 resolver models Paradox's replace-folder override priority accurately.

---

## 6. Playsets, Separators & Paradox Launcher Sync (`playsets/`)

### 6.1 Codex Playset Store (`playsets/store.py`)
Playsets are stored as human-readable JSON files in `playsets/<slug>.json` (validated strictly against `[a-z0-9][a-z0-9_-]*` to prevent path traversal).

Schema:
```json
{
  "slug": "main-pack",
  "name": "Main Pack",
  "source": "paradox:IronyModManager",
  "updated_at": "2026-12-13T20:00:00Z",
  "items": [
    { "type": "separator", "id": "sep-1", "title": "Core Frameworks", "collapsed": false, "color": "#4f46e5" },
    { "type": "mod", "registry_id": "mod/ugc_683230077.mod", "enabled": true, "note": "" }
  ]
}
```
- **Operations:** Create, clone, rename, delete playset; toggle mod `enabled`; drag-reorder items; add/rename/collapse/color/delete `separator` items; move mods into or across sections.
- **Paradox / Irony JSON Import & Export:** Supports the Paradox Launcher / Irony JSON playset format (`{ "game": "stellaris", "name": "...", "mods": [{ "displayName", "enabled", "position", "steamId" }] }`) for importing existing Irony/Paradox collections and exporting Codex playsets (stripping separators; local-only mods without a `steamId` are skipped with a warning on export, matching Paradox Launcher's rule).
- **In-memory Re-resolution & Unapplied State:** Any mutation updates the active playset in memory and re-runs the Tier 1 + Tier 2 resolver immediately (target `< 1s` for ~100–150 active mods using cached manifests) without touching Paradox files on disk. Codex compares the active playset's ordered enabled mods against `dlc_load.json` to expose `has_unapplied_changes`.

### 6.2 Paradox Sync & Running-Process Guard (`playsets/paradox_sync.py`)
- **Import:**
  - `GET /api/playsets/paradox` lists available playsets from `launcher-v2.sqlite` (id, name, `isActive`, mod count) and reports `dlc_load.json` availability.
  - `POST /api/playsets/import/paradox` accepts `{ "source": "sqlite" | "dlc_load", "playset_id"?: string, "name"?: string }`. From `launcher-v2.sqlite`, it reads `playsets_mods` (`ORDER BY position ASC`, joining `mods.gameRegistryId`) for the chosen `playset_id` (defaulting to `isActive = 1`); from `dlc_load.json`, it imports `enabled_mods` in listed order.
- **Process Guard:**
  - Polled by `GET /api/system/paradox-status` and enforced server-side (`HTTP 409 Conflict`) on `POST /api/playsets/{slug}/apply`.
  - Cross-platform process detection (`tasklist` / `ps` or `pgrep`):
    - Windows: `stellaris.exe`, `Paradox Launcher.exe`, `dowser.exe`.
    - Linux / macOS: `stellaris`, `dowser`, `Paradox Launcher`.
- **Apply to Paradox (`POST /api/playsets/{slug}/apply`):**
  1. Verify neither Stellaris nor Paradox Launcher is running (`409` if running).
  2. Run a `PRAGMA table_info` schema guard on `launcher-v2.sqlite` (`playsets`: `id, name, isActive, loadOrder, createdOn`; `playsets_mods`: `playsetId, modId, enabled, position`; `mods`: `id, gameRegistryId`); abort cleanly with an explanatory error if a future launcher migration altered required columns.
  3. Create `.codex.bak` backups (`dlc_load.json.codex.bak`, `launcher-v2.sqlite.codex.bak`) before modifying either file.
  4. Extract ordered `enabled_mods` (stripping `separator` entries and disabled mods).
  5. Write `dlc_load.json` atomically (`tmp` file + `os.replace`), preserving `disabled_dlcs`.
  6. Update `launcher-v2.sqlite` inside a single `BEGIN ... COMMIT` transaction (with automatic `ROLLBACK` on error): find an existing playset row matching the Codex playset name or insert a new one (`id = uuid4()` `char(36)`, `createdOn = int(time.time() * 1000)` SQLite `INTEGER` epoch-milliseconds, `loadOrder = 'custom'`), set `isActive = 1` (and `0` on other playsets), delete existing `playsets_mods` rows for that `playsetId` (since `playsets_mods` has no primary key), and insert enabled mods (`enabled = 1`, `position = 0..k-1`) followed by disabled installed mods (`enabled = 0`, `position = k..m-1`) matching `mods.gameRegistryId`.
- **Launch (`POST /api/launch`):**
  - Supports `"steam"` (`steam://rungameid/281990`) or `"direct"` (launching `stellaris.exe` / `stellaris` directly).

---

## 7. Two-Tier Conflict Engine & Incremental Cache (`index/`)

### 7.1 Tier 1 — File-Level VFS (`index/vfs.py`)
- Layer `0` is `Vanilla` (`game_dir`); layers `1..N` are enabled mods in exact playset order.
- Relative paths are normalized with POSIX `/` separators and lowercased for lookup/comparison while preserving original casing for display.
- Reads files from loose directories or `.zip` archives (`archive` field in `.mod`).
- **Non-recursive `replace_path`:** When mod layer `k` declares `replace_path = "common/buildings"`, all files directly inside `common/buildings/` (not subdirectories — matching documented CK2/HOI4 Paradox behavior, verified via unit tests in `test_resolver.py`) from `Vanilla` and layers `< k` are marked `suppressed_by_replace_path` with provenance pointing to layer `k`, and excluded from active Tier 1 winners and Tier 2 parsing.
- **File collisions:** When multiple active layers provide the exact same normalized relative path (e.g. `common/buildings/00_capital_buildings.txt`), the **highest-index (last) mod in load order** wins the file. Earlier layers for that exact path are marked `shadowed_by_file` and **excluded from Tier 2**, preventing phantom object conflicts from files Stellaris will never load.

### 7.2 Tier 2 — Folder Rules & Object Resolver (`index/rules.py`, `index/resolver.py`)
`rules.py` ships with the complete documented Stellaris Wiki `common/*` rules table (~150+ folders) using **longest-prefix matching** and optional game-version awareness (from `launcher-settings.json`):

| Rule | Engine Behavior | Stellaris Folders (Representative + Key Edge Cases) |
| :--- | :--- | :--- |
| **`LIOS`** | *Last In, Only Served.* Across all active non-shadowed files in the folder, the **ASCII-latest filename** (`zz_b.txt` > `00_a.txt`, ASCII uppercase before lowercase) wins the object ID. On identical filename tie, Tier 1 load order already selected one file. | `common/buildings`, `common/districts`, `common/pop_jobs`, `common/decisions`, `common/edicts`, `common/governments`, `common/governments/civics`, `common/policies`, `common/scripted_effects`, `common/scripted_triggers`, `common/script_values`, `common/species_rights`, `common/static_modifiers`, `common/traditions`, `common/defines`, `common/game_rules`, `common/country_limits/ship_of_size_limits`, `common/technology` (`LIOS*` partial field merge), `common/traits` (`LIOS` in 4.6+; `DUPL/FIOS` pre-4.6 via `modsCompatibilityVersion`), `missions/*`, `situation_log/categories`, `interface`, `fonts` (plus all other Wiki-documented `LIOS` `common/*` folders) |
| **`FIOS`** | *First In, Only Served.* Across all active non-shadowed files in the folder, the **ASCII-earliest filename** (`00_a.txt` < `zz_b.txt`) wins the object ID. | `events`, `common/component_sets`, `common/component_templates`, `common/event_chains`, `common/global_ship_designs`, `common/governments/authorities`, `common/scripted_loc`, `common/scripted_variables`, `common/ship_behaviors`, `common/solar_system_initializers`, `common/special_projects`, `common/start_screen_messages` |
| **`MERGE`** | *Additive Merge.* Blocks with the same ID combine additively rather than overwriting. Surfaced as `additive_merge` rather than a destructive conflict. | `common/on_actions`, `common/country_limits/ownership_limits`, `common/random_names/base` |
| **`DUPL`** | *Duplicates Kept.* Multiple definitions coexist without overwriting; surfaced as informational `duplicate_ok`. | `common/name_lists`, `common/diplo_phrases`, `common/strategic_resources`, `common/terraform` |
| **`LOCA_REPLACE` / `LOCA_ORDINARY`** | `localisation/replace/**/*.yml` loads after ordinary localisation using `LIOS`. Ordinary `localisation/english/**/*.yml` collisions do not follow reliable filename LIOS (smallest UTF-8 byte sequence wins) and are surfaced as `LOCA_ORDINARY` warnings. | `localisation/replace`, `localisation/english` |
| **`FILE_ONLY`** | No object-level splitting; only Tier 1 file-path collisions apply in Sub-project 1. | `gfx`, `map`, `music`, `sound` |
| **`UNKNOWN_DEFAULT`** | Fallback only for genuinely undocumented `common/*` subfolders: reports Tier 2 object collisions with rule `UNKNOWN_DEFAULT` and warns that engine precedence is unverified for that folder rather than guessing FIOS/LIOS. | Any undocumented `common/*` folder |

**Conflict Output Model (`model/types.py`):**
Every collision (Tier 1 or Tier 2) produces a `ConflictRecord` with:
- `conflict_id`: `sha256(f"{tier}:{category}:{key}")[:16]`, where `category` is the normalized relative folder path (e.g., `common/buildings`).
- `tier`: `"file"` or `"object"`.
- `scope`: `"mod_conflict"` (2+ mods collide, with or without Vanilla), `"vanilla_override"` (1 mod overrides Vanilla), `"vanilla_wins"` (Vanilla beats a mod, e.g. under FIOS filename sorting), `"additive_merge"`, or `"duplicate_ok"`.
- `rule`: `"LIOS"`, `"FIOS"`, `"LOAD_ORDER"`, `"REPLACE_PATH"`, `"MERGE"`, `"DUPL"`, `"LOCA_REPLACE"`, `"LOCA_ORDINARY"`, or `"UNKNOWN_DEFAULT"`.
- `resolution_reason`: Machine + human-readable explanation (e.g., `"LIOS: 'zz_buildings.txt' (Mod B) sorts after '00_buildings.txt' (Mod A)"` or `"Load Order: #42 (Mod B) overrides #18 (Mod A) on same path"`).
- `identical`: `True` if all participating layers have matching `normalized_hash` (e.g. a mod copied a vanilla file verbatim).
- `winner_layer`, `losing_layers`, and full ordered `timeline` of `ProvenanceEntry` items (`layer_index`, `mod_name`, `relpath`, `start_line`, `end_line`, `status`: `winner | overridden | shadowed_by_file | suppressed_by_replace_path`).

### 7.3 Incremental Disk Cache (`index/cache.py`)
- Stores per-layer manifests under `.stellariscodex_cache/<layer_hash>.json` (with `CACHE_VERSION = 1` schema versioning; incompatible versions auto-rebuild) keyed by each file's `(relpath, size, mtime_ns)` (or archive `(size, mtime_ns)` for `.zip` mods).
- On startup or `--rebuild`, only new or modified files/mods are re-tokenized.
- Toggling mods or changing playset order reuses cached manifests and re-runs Tier 1 + Tier 2 resolution in memory.

---

## 8. Steam Workshop Client (`playsets/steam_api.py`)

Uses `httpx` against Steam's public keyless `ISteamRemoteStorage` endpoints:
- **`fetch_published_file_details(workshop_ids)`:** Posts form-encoded `itemcount` + `publishedfileids[i]` (chunked politely in batches of 100 IDs) to `https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/`. Extracts `title`, `time_updated`, `file_size`, `preview_url`, `tags`, and `description` (truncated in UI summaries).
- **`fetch_collection_details(collection_id)`:** Posts form-encoded `collectioncount=1` + `publishedfileids[0]=<id>` to `https://api.steampowered.com/ISteamRemoteStorage/GetCollectionDetails/v1/` to retrieve ordered child Workshop IDs for a collection URL or ID, cross-referencing installed `ugc_*.mod` descriptors to mark which mods are already installed vs. missing.
- **Caching & Offline Resilience:** Responses persist in `.stellariscodex_cache/steam_meta.json`. Steam requests run on explicit user action (**Refresh Steam** or **Import Collection**), never blocking startup. Network timeouts or HTTP errors return cached data with a non-fatal warning.
- **Stale Download Detection:** Compares Steam's `time_updated` (or offline `WorkshopItemDetails.latest_timeupdated` from `appworkshop_281990.acf`) against local `WorkshopItemsInstalled.timeupdated` (or local `.mod` mtime fallback) to surface an `Outdated` badge.

---

## 9. FastAPI REST API & Security (`api/app.py`)

Binds to `127.0.0.1` by default (configurable via `--host` / `--port`, auto-picking the next free port if busy). All playset slugs are validated with `^[a-z0-9][a-z0-9_-]*$`, and diff layer/file lookups verify membership inside the indexed `WorldIndex` (no arbitrary filesystem reads).

| Method & Path | Purpose |
| :--- | :--- |
| `GET /api/status` | Discovered paths, game version, active playset slug/name, `has_unapplied_changes`, layer/file/object/conflict counts, parse warnings |
| `GET /api/system/paradox-status` | `{ stellaris_running, launcher_running, blocked_apply }` |
| `POST /api/reindex` | Incremental re-scan (`?full=true` for full cache rebuild) |
| `POST /api/launch` | Launch Stellaris (`mode: "steam" | "direct"`) |
| `GET /api/playsets` | List all Codex playsets + active slug |
| `POST /api/playsets` | Create or clone a playset |
| `GET /api/playsets/paradox` | List available `launcher-v2.sqlite` playsets and `dlc_load.json` status |
| `GET /api/playsets/{slug}` | Full playset items (mods + separators) |
| `PUT /api/playsets/{slug}` | Save updated items (reorder, toggle, separators) and re-resolve conflicts |
| `DELETE /api/playsets/{slug}` | Delete a playset |
| `POST /api/playsets/{slug}/activate` | Switch active playset and re-resolve conflicts |
| `POST /api/playsets/import/paradox` | Import from `launcher-v2.sqlite` playset (`playset_id`) or `dlc_load.json` |
| `POST /api/playsets/import/collection` | Import from Steam Workshop Collection ID/URL |
| `POST /api/playsets/import/json` | Import Paradox/Irony JSON playset (`{ game, mods }`) |
| `GET /api/playsets/{slug}/export/json` | Export playset in Paradox/Irony JSON format |
| `POST /api/playsets/{slug}/apply` | Backup (`.codex.bak`) + write `dlc_load.json` & `launcher-v2.sqlite` (`409` if game/launcher running) |
| `GET /api/mods` | Installed mods with descriptor metadata, Steam cache info, and win/loss conflict counts |
| `GET /api/mods/detail?registry_id=...` | Detailed mod info, `replace_path` list, parse warnings, and conflict summary (query param avoids `/` issues in `mod/ugc_*.mod`) |
| `POST /api/steam/refresh` | Batch-refresh Steam Workshop metadata for installed Workshop mods |
| `GET /api/conflicts` | Paginated conflicts filtered by `scope`, `tier`, `rule`, `category`, `mod`, `search`, `hide_identical` |
| `GET /api/conflicts/{conflict_id}/diff` | Provenance timeline + on-demand raw text slices (`start_line..end_line`) for diffing any two layers |

---

## 10. Web UI (`web/`)

Built with Vite + React + TypeScript + Tailwind CSS and served statically from `stellaris_codex/static/`:

- **Persistent Top Bar:**
  - Active playset selector + **New / Import / Export JSON** menu.
  - Summary pills: `Active Mods`, `Mod Conflicts`, `Vanilla Overrides`.
  - Live safety banner (polled every 3s while tab is visible) whenever `stellaris.exe` or `Paradox Launcher.exe` / `dowser` is running, disabling **Apply to Paradox** with a clear explanation.
  - Unapplied-changes indicator badge on **Apply to Paradox** whenever `has_unapplied_changes` is true.
  - Action buttons: **Re-index**, **Apply to Paradox**, **Launch Stellaris**.
- **Load Order View (`LoadOrderView.tsx`):**
  - MO2-style ordered list supporting drag-and-drop reordering, move up/down/top/bottom controls, enable/disable checkboxes, and collapsible **Section Separators** (create, rename, color tag, collapse/expand, delete).
  - Row badges: priority index, mod name, `supported_version` compatibility badge (compared against `launcher-settings.json` `modsCompatibilityVersion`: `compatible` when major.minor matches including `X.Y.*`, `Outdated` when older, `Newer Version` when ahead of the game, and `Invalid Version` for malformed or overly broad `v4.*` values), winning/losing conflict counts, `replace_path` indicator, Steam Workshop link (`steam://url/CommunityFilePage/<id>`), `Stale Download` (Workshop download older than Steam/`appworkshop_281990.acf` latest), and `Warning` (`parse_warnings` present).
  - Toolbar: instant search, quick filters (`All`, `Enabled`, `Disabled`, `Has Conflicts`, `Outdated`), **Add Separator**, **Import from Paradox**, **Import Steam Collection**, **Import JSON**, **Refresh Steam**.
  - **Mod Inspector Drawer:** Opens on row click to show descriptor fields, `replace_path` entries, parse warnings, Steam description/update times, and a button to filter `ConflictsView` to that mod.
- **Conflicts & Overrides View (`ConflictsView.tsx`):**
  - Paginated table/list defaulting to `Mod-on-Mod Conflicts` with `Hide Identical` enabled.
  - Filters: **Scope** (`Mod Conflicts`, `Vanilla Overrides`, `Vanilla Wins`, `Additive Merges`, `Duplicate OK`, `All`), **Tier** (`All`, `File`, `Object`), **Rule** (`Load Order`, `LIOS`, `FIOS`, `replace_path`, `loca_replace`, `loca_ordinary`, `MERGE`, `DUPL`, `UNKNOWN_DEFAULT`), **Folder/Category**, **Mod**, and **Search** (object ID or file path).
  - Each row displays the colliding key/path, winning mod, overridden mods, and a **"Why This Won"** pill distinguishing load-order wins from LIOS/FIOS filename wins.
  - **Conflict Diff Drawer:** Shows the ordered layer provenance timeline (Vanilla -> all touching mods, highlighting winner, overridden, `shadowed_by_file`, and `suppressed_by_replace_path` layers) plus an on-demand side-by-side or unified text diff between any two selected layers.

---

## 11. Testing & Verification Strategy

- **Unit & Integration Tests (`pytest`):**
  - `test_formats.py`: `.mod` descriptors (`replace_path`, `archive`, `dependencies`, `picture`), VDF (`libraryfolders.vdf`, `appworkshop_281990.acf`), Clausewitz tokenizer/extractor (nested braces, `#` comments, file-scoped `@variables` vs. `common/scripted_variables/`, `*_event` IDs, `common/defines/` `NGroup.KEY`, comment-only identical hash), and recursive `.yml` localisation + `replace/`.
  - `test_resolver.py`: Tier 1 (`load_order`, synthetic non-recursive `replace_path`, `.zip` archive reading, shadowed-file exclusion) and Tier 2 (`LIOS`, `FIOS`, `MERGE`, `DUPL`, `LOCA_REPLACE`, `LOCA_ORDINARY`, `UNKNOWN_DEFAULT`, `vanilla_wins`, `identical_override`).
  - `test_playsets_sync.py`: Playset CRUD + separator persistence, Paradox/Irony JSON import/export, import from fixture `launcher-v2.sqlite` & `dlc_load.json`, `PRAGMA table_info` schema guard, atomic apply + `.codex.bak` backup creation + SQLite transaction rollback, and `HTTP 409` running-process guard.
  - `test_steam_api.py`: Mocked `httpx` responses for 100-ID batching, collection import (`collectioncount=1`) with installed vs. missing mods, and offline cache fallback.
  - `test_api.py`: FastAPI `TestClient` coverage for all endpoints (including `/api/mods/detail?registry_id=...`), pagination/filtering, path-traversal rejection, and on-demand diff slicing.
- **Frontend Verification:** `npx tsc --noEmit` and `npm run build` producing `stellaris_codex/static/`.
- **Real-World Read-Only Smoke Test:** `python run.py --check` against a local Stellaris installation + active Workshop mods to verify path discovery, cache build speed, and clean non-fatal handling of real Workshop mods without modifying any Paradox files.
