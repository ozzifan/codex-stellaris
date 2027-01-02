# Architecture

**Codex: Stellaris** is a local FastAPI + React/TypeScript application that models *Stellaris* mod overrides in two tiers without modifying third-party Workshop mods.

## High-Level Data Flow

```text
Browser UI (React, web/src)  ──HTTP──▶  FastAPI server (stellaris_codex/api)
                                              │  one shared CodexState object
        ┌──────────────┬───────────────┬──────┴───────┬──────────────┬──────────────┐
   formats/        index/          playsets/        patch/        validate/       catalog/
   (read files)    (who wins?)     (load orders,    (write patch  (health audit, (encyclopedia,
                                    launcher sync)   mods, git)    what-if)       tech tree)
```

1. **Discovery & Workshop Descriptor Sync (`env.py`, `formats/workshop_sync.py`, `formats/descriptor.py`):** Locates `game_dir`, `user_dir`, `workshop_dir`, and `appworkshop_281990.acf`, synchronizes `<user_dir>/mod/ugc_<id>.mod` descriptors for loose and archive Workshop items (preserving hand-edits and pruning orphans only when the Workshop folder is absent on disk and `appworkshop_281990.acf` does not list the item in `WorkshopItemsInstalled`, or dict-shaped `NeedsDownload`/`NeedsUpdate`, while Stellaris and Paradox Launcher are closed), and parses `.mod` descriptors into `ModDescriptor` dataclasses.
2. **Manifest Caching, Frozen Mods & Vanilla Snapshots (`index/cache.py`, `frozen_refs.py`, `frozen_mods.py`, `formats/clausewitz.py`, `formats/localisation.py`, `vanilla_snapshots.py`):** Parses script `.txt` blocks and English `.yml` localisation into per-layer JSON manifests under `.stellariscodex_cache/` (lazily deferring binary asset SHA-256 hashing until collision). `layer_cache_key` includes `frozen_ref` so switching between live and frozen versions never serves stale manifests. `frozen_refs.py` provides pure `frozen_ref` parsing, descriptor naming (`codex_frozen_*.mod`), and reverse-mapping helpers; `frozen_mods.py` manages the hard-link-deduplicated `<data_root>/frozen_mods/` store, fail-closed 5-source reference checks, `frozen_launch_guard.json`, and `resolve_descriptors_for_playset` (substituting snapshot descriptors under base `registry_id` for indexing, dependency checks, validation, and campaign matching). `vanilla_snapshots.py` archives compact self-contained `<data_root>/vanilla_snapshots/<version>-<build>.zip` snapshots of each installed *Stellaris* build in a background daemon thread after indexing finishes (outside `CodexState._lock`), storing `manifest.json`, `index.json` (text SHA-256 + object hashes and stat-only binary sizes), `game/<relpath>`, and fresh `script_documentation/` logs when available. The names a separate local project (Stellaris Advisor) imports from this package are pinned by `tests/test_stellaris_advisor_surface.py`.
3. **Two-Tier Resolution (`index/vfs.py`, `index/rules.py`, `index/resolver.py`):**
   - **Tier 1 (`build_vfs_plan`):** Applies `replace_path` rules and same-path `LOAD_ORDER` overrides.
   - **Tier 2 (`resolve_world_index`):** Groups Clausewitz objects by folder & ID and picks winners via `FIOS`, `FIOS_TRUNCATE`, `LIOS`, `MERGE`, `DUPL`, `LOCA_ORDINARY`, or `LOCA_REPLACE` rules.
4. **Consumers:**
   - **Playsets, Campaign Resume, Mod Records, Steam Suggestions, Triage Sidecar & Launcher Sync (`playsets/`):** Manages `playsets/<slug>.json` (enforcing the `finalized` lock in `PlaysetStore.save_playset`), campaign save scanning, recorded-order matching (including `frozen_refs`), non-destructive campaign playset restore, and `continue_game.json` writing (`playsets/saves.py` storing records in `<data_root>/campaign_records.json`, exposed via `api/routers/saves.py`), cross-process-locked per-mod notes and `"always load after"` links (`playsets/mod_records.py` stored in `<data_root>/mod_records.json` + `mod_records.json.lock`, exposed via `api/routers/mod_records.py`), on-demand Steam Workshop description load-order suggestions (`playsets/steam_suggestions.py`, exposed via `GET /api/mod-records/suggestions` and `POST /api/mod-records/suggestions/dismiss`), per-playset sidecar conflict acceptance and validation ignore records (`playsets/triage.py` under `playsets/.triage/<slug>.json`), per-playset `error.log` baseline sidecars (`playsets/.error_baselines/<slug>.json`), snapshots (including `pre_enforce_links` and `finalized*` metadata), dependency sorting, and atomic sync to `dlc_load.json` and `launcher-v2.sqlite`.
   - **Frozen Mods API (`api/routers/frozen_mods.py`):** Exposes `GET /api/frozen-mods`, `PUT /api/frozen-mods/location`, `POST /api/frozen-mods/open`, `DELETE /api/frozen-mods/{store_key}/{digest}`, `POST /api/playsets/{slug}/finalize` (supporting `?dry_run=true`), and `POST /api/playsets/{slug}/unfinalize` (supporting `?set_live=true` to clear every pin that has a live copy), exempt from the indexing readiness gate and serialized with `_frozen_op_lock`.
   - **Patch Builder (`patch/`):** Stores patch entries in a Git-backed `codex_patches/` workspace, materializes deterministic `~zz_` / `!00_` files, and deploys `.codex_managed` folders to `user_dir/mod/`.
   - **Validate (`validate/`):** Runs baseline health audits, `error.log` baseline diffing and attribution (`error_log.py`, captured by `api/error_log_capture.py`), candidate triage, non-mutating What-If simulations, static Script Impact analysis, Script Documentation checking (`script_docs.py`, `script_check.py`, also usable standalone without the server), Changed Vanilla Overlap diffing (`vanilla_diff.py`), and Version Migration Knowledge scanning (`migration_rules.py`, loading bundled packs from `stellaris_codex/knowledge/` and optional user packs from `<data_root>/knowledge/`).
   - **Catalog & Tech Whiteboard (`catalog/`):** Builds English encyclopedia views and the interactive technology prerequisite graph.

## Server Threading & Locking

- `create_app()` (`api/app.py`) instantiates one `CodexState` (`api/state.py`).
- FastAPI routes are synchronous functions running on AnyIO worker threads; initial/rebuild indexing can run in a background thread (`defer_index=True`).
- `CodexState._lock` (`threading.RLock`) serializes `resolve_active()`, `reindex()`, and mutating playset/target-version operations, and report epochs are invalidated only after `world_index` is replaced.
- Security middlewares enforce `TrustedHostMiddleware` (`127.0.0.1`, `localhost`, `[::1]` by default) and CSRF origin + `X-Codex-Request: 1` checks on mutating `/api/*` routes.

## Frontend (`web/src/`)

- Single React 19 + TypeScript + Tailwind v4 app built with Vite into `stellaris_codex/static/` so Python-only users do not need Node.js.
- Modular view, staging, and triage components including `CampaignResumeModal.tsx`, `web/src/components/compare/` (`CompareSourcePane.tsx`, `CompareTargetPane.tsx`, `CompareDiffSummary.tsx`) backed by `web/src/utils/playsetStaging.ts`, `web/src/components/conflicts/` (`ConflictFilterBar.tsx`, `ConflictBulkBar.tsx`, `ConflictRow.tsx`, `ReorderPreviewModal.tsx`), and `web/src/components/validate/` (`BaselineAuditPanel.tsx`, `ErrorLogPanel.tsx`, `ScriptDocPanel.tsx`, `GameUpdatePanel.tsx`).
- All HTTP requests go through `requestJson()` in `web/src/api/client.ts`.

## Runtime Helpers & Frozen Windows Distribution

- **`stellaris_codex/runtime.py`:** Centralizes source vs. frozen (`PyInstaller`) path resolution via `is_frozen()`, `bundle_dir()`, `install_dir()`, `bundled_git_path()` (locating bundled `mingit/cmd/git.exe` for Patch Builder), and `resolve_git_executable()`.
- **`stellaris_codex/version_info.py`:** Local version inspection (`install_meta.json`, git branch/commit/tag/dirty state, or package fallback), GitHub Releases update checking, and single-flight fast-forward git updates behind `GET /api/system/version`, `POST /api/system/update/check`, and `POST /api/system/update/apply`.
- **`stellaris_codex/tray.py`:** Windows system-tray launcher that runs Uvicorn on a background thread, redirects missing windowed stdio to `os.devnull`, configures UTF-8 rotating logs at `<data_root>/logs/codex.log` (`1 MB × 3` backups), coordinates single-instance handoff via the `Local\CodexStellarisTrayMutex` Windows mutex and `<data_root>/runtime.json`, lazily imports optional `pystray`/`PIL` dependencies, and supports isolated `--smoke` verification (including release-version comparison and frozen `install_meta.json` checks).
- **Frozen Windows distribution (`packaging/windows/`, `tools/packaging/`):** `packaging/windows/codex-stellaris.spec` produces a dual-EXE PyInstaller bundle sharing one `_internal/` directory (`Codex Stellaris.exe` windowed tray launcher + `codex-stellaris.exe` console CLI) with `packaging.version` in `common_hiddenimports`. `tools/packaging/build_windows_installer.py` downloads and SHA-256-verifies pinned MinGit (`2.56.1.2`), stamps `install_meta.json`, runs isolated smoke checks, compiles the per-user Inno Setup installer (`packaging/windows/codex-stellaris.iss`) to `Codex-Stellaris-<version>-Setup.exe`, and writes `SHA256SUMS.txt`.
