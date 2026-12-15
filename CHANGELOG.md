# Changelog

All notable changes to **codex; Stellaris** will be documented in this file.

## [Unreleased]

### Improved
- Hardened Clausewitz & localisation parsers: preserved Windows backslashes in `.mod` files, ignored top-level `inline_script` in `common/*`, fingerprinted `@[ ... ]` inline math and `rgb`/`hsv`/`hsv360` colors, supported `localisation/<lang>/replace/` and inner quotes in `.yml` values, and persisted parser warnings + case-rename invalidation in `CACHE_VERSION = 2`.
- Fixed `resolver.py` intra-mod duplicate scope (`duplicate_ok` instead of `vanilla_override`) and deterministic tie-breaking by `start_line`.
- Suppressed false-positive `dropped_producer` flags/variables when still set by another surviving script in the same mod.
- Redesigned Smart Merge to coalesce `if`/`else_if`/`else` chains atomically and preserve leading/inline `#` comments without changing semantic hashes.
- Hardened frontend state against out-of-order responses (`CatalogView`, `PatchBuilderView`, `App.tsx`), prevented overwriting unsaved Patch Builder edits, and deduplicated Paradox status polling.
- Extracted shared atomic write / slugify utilities to `stellaris_codex/utils.py` and documented core dataclasses in `stellaris_codex/model/types.py`.

## [0.1.0] - 2026-12-15

### Added
- VFS load-order manager, Clausewitz object-level & file-level conflict inspector, and Paradox Launcher sync (`dlc_load.json` + `launcher-v2.sqlite`).
- Git-backed multi-patch mod builder (`codex_patches/`), deterministic FIOS/LIOS filename selector, and safe `.codex_managed` deployer.
- Health audit validator, non-mutating What-If candidate scanner, Script Impact analyzer, Catalog & Pop-Out Tech Whiteboard, and Experimental Smart Merge.
- Playset snapshot ring-buffer, playset comparison, dependency auto-sorter, and selectable target game version.
- `codex-stellaris` (and `stellaris-codex`) CLI entry points with read-only `--check` and `--validate` modes.

### Security & Hardening
- Added `TrustedHostMiddleware` host allowlist to block DNS rebinding attacks.
- Capped LIOS/FIOS filename escalation loops to prevent infinite-loop hangs.
- Reordered launcher sync to commit SQLite before updating `dlc_load.json`, added never-overwritten `.codex.orig.bak` plus rolling timestamped backups, and used `sqlite3.Connection.backup()` for WAL safety.
- Switched Paradox/Stellaris running-process guard to `psutil` with Proton/Wine detection and fail-closed error handling.
- Isolated `PatchWorkspace` git commits (`commit.gpgsign=false`, empty `core.hooksPath`) and made entry validation + `mod_tree` materialization atomic.
- Guarded `CodexState.resolve_active()` with `RLock` and swapped `world_index` before invalidating report epochs.
- Gated Experimental Smart Merge to reject `else`/`else_if` chains and inline `#` comments.
