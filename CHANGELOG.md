# Changelog

All notable changes to **Codex: Stellaris** will be documented in this file.

## [Unreleased]

### Added
- **Script Documentation Check (`validate/script_docs.py`, `validate/script_check.py`, `GET /api/validate/script-docs`, `POST /api/validate/script-docs/scan`, `ScriptDocPanel.tsx`):** Checks active mod scripts against Stellaris's generated `logs/script_documentation/` (`effects.log`, `triggers.log`, `scopes.log`) plus vanilla and enabled-mod `scripted_effects` / `scripted_triggers`, learning vanilla effect/trigger block containers (cached per installed game version in `.stellariscodex_cache/`), expanding `inline_script` calls, flagging `unknown`, `wrong_kind`, `bom`, and uncertain (`capitalisation`, `unsure`, `elsewhere`) findings, warning when logs are older than the installed Stellaris executable, and exposing a standalone server-free Python API (`check_mod_script_docs`) for checking individual mod folders against live installations or vanilla snapshot archives.

### Fixed
- **Stale index after patch redeploy or Re-index (`api/state.py`, `api/routers/patches.py`):** Redeploying, undeploying, or deleting a deployed patch now invalidates and rebuilds that patch's manifest so Conflicts & Overrides and the Catalog immediately reflect the newly deployed files without slowing down deploys on large playsets, and **Re-index** (`POST /api/reindex`) now clears in-memory mod manifests so updated files in any enabled mod are picked up from disk.
- **Catalog "Send to Patch" targeting a deleted patch (`EntityInspectorDrawer.tsx`):** The target patch selection now reconciles with the current patch list when patches are deleted or refreshed (falling back to the first remaining patch or disabling the button when none exist, while preserving valid selections and newly created patches).
- **Conflicts between individual ship components and sections (`formats/clausewitz.py`, `index/cache.py`, `validate/baseline.py`, `patch/smart_merge.py`):** Component templates and sets, ship sections, ship designs, ship behaviors, special projects, message types, scripted localisation (including live misspelled block names such as `define_text` and `defined_txt`) and ambient objects are now identified by their own `key` or `name`. Before, all blocks of one type counted as a single object, so these conflicts were hidden. The first start after updating rebuilds the index cache and takes longer; read-only `--check` and `--validate` runs do not write cache files, so they remain slower until Codex is started once with write access on that data root. Expect more conflict rows and updated `vanilla_wins_fios` findings in the Baseline Health Audit (which now excludes verbatim identical copies). Skip-note warnings now separate missing-identity and unlisted-type counts and exclude top-level colour blocks. If you resolved one of the old combined rows in a patch, review that entry: it contains only one template, and no longer marks a conflict as patched.
- **"Open in Steam" closing the Codex browser tab (`POST /api/steam/open-workshop`, `steamUrl.ts`, `ModContextMenu.tsx`, `ModInspectorDrawer.tsx`, `LoadOrderView.tsx`):** Opening a Workshop item in the Steam desktop client now prevents browser navigation on the Codex tab and launches `steam://url/CommunityFilePage/<id>` directly through the local OS protocol handler (matching **Launch Stellaris**), so Chromium/Edge no longer closes externally opened single-entry Codex tabs.
- **Baseline validation ignore expiry (`validate/baseline.py`):** Replaced static `finding_id` fallback hashes with evidence-bound digests for `patch_needs_deploy`, `patch_not_in_playset`, `workshop_delisted`, `dead_mod`, `missing_mod_files`, `unregistered_local_mod`, `duplicate_workshop_id`, and `duplicate_mod_name`, included matched `.mod` dependency names in `late_dependency` hashes, and hashed affected active file paths rather than per-path hit counts for `engine_log_errors` so repeated `error.log` lines on the same file no longer reset an ignore while newly failing files resurface it.
- **Validation ignore/unignore counts (`POST /api/validate/ignore`, `POST /api/validate/unignore`):** Both endpoints now return the live overlay `ignored_count` (matching `GET /api/validate/baseline` and `GET /api/validate/script-impact`) instead of raw sidecar record totals that included expired ignores.
- **Conflict drawer & `Show Ignored` async race guards (`ConflictDiffDrawer.tsx`, `App.tsx`, `ScriptImpactPanel.tsx`):** Keyed diff-drawer acceptance state to the active conflict and guarded Baseline Health Audit and Script Impact fetches with request sequence IDs so switching conflicts or rapidly toggling **Show Ignored** cannot flash or apply stale responses.

## [0.1.0-beta.4] - 2026-12-19

Fourth public pre-release, for testing. Python package version `0.1.0b4`.

### Added
- **Side-by-Side Playset Compare & Staging Merge Builder (`PlaysetCompareModal.tsx`, `web/src/components/compare/`, `web/src/utils/playsetStaging.ts`, `POST /api/playsets`):** Two-pane side-by-side playset and snapshot comparison workspace (`95vw × 90vh`) with Longest Increasing Subsequence (LIS) relative-order filtering (`All`, `Only in Left`, `Order Differs`, `Added to Stage`), multi-select (`Checkbox`, `Ctrl/Cmd+Click`, `Shift+Click`, `Select Visible`, `Select Section` skipping uninstalled mods), order-preserving cross-pane drag-and-drop (including into filtered Right views and MO2-style section separators), `Stage Missing →`, `+ Stage`, and `Align →` neighbor-aligned actions, inline Right-pane enable/disable/remove/pin-target editing with a 30-step Undo stack (`Ctrl+Z`) and Reset, live **Side-by-Side Builder** / **Diff Summary** mode toggle, and atomic **Create & Load Playset** (`POST /api/playsets` with `clone_from`, `items`, and `activate: true`) that inherits the target playset's conflict-acceptance and validation-ignore triage sidecar and resolves `WorldIndex` in a single pass.

### Changed
- Saving a playset (`PUT /api/playsets/{slug}`) now also fails with HTTP 400 for items it used to accept: a missing or blank mod `registry_id`, non-boolean `enabled`/`collapsed` flags, non-string separator fields, and unknown item `type` values. Existing playsets that contain such items can be saved again once they are fixed.
- Enforced shared strict playset item validation (`parse_and_validate_playset_items` in `playsets/store.py`) across both `POST /api/playsets` and `PUT /api/playsets/{slug}` before any disk write—rejecting non-object items, unknown item `type` values, blank/non-string/duplicate mod `registry_id`s, non-boolean `enabled`/`collapsed` flags, non-string separator metadata, and zero-mod `activate=True` requests with `HTTP 400`, regenerating blank or duplicate separator IDs without collision, and handling triage sidecar copy `OSError`s non-fatally via `triage_warning`.

### Fixed
- When Codex is run from a clone of the repository (its default data folder), the Workshop sync backups in `backups/` are now ignored by git, like `playsets/` and `codex_patches/`, so they can't be committed by accident.
- Right after indexing finished, the status could briefly report the index as ready while still showing the previous mod list (for example 0 active mods) until the next refresh.

## [0.1.0-beta.3] - 2026-12-19

Third public pre-release, for testing. Python package version `0.1.0b3`.

### Added
- **Per-Playset Conflict Acceptance & Filtering (`playsets/triage.py`, `api/routers/conflicts.py`, `web/src/components/conflicts/`):** Fingerprint-bound conflict acceptance stored per playset in `playsets/.triage/<slug>.json` (auto-resurfacing whenever the winning mod, overridden mod set, or identical-file state changes; preserved across playset clones and optional `?include_triage=true` JSON export/import), single-row / checkbox-selected / bulk-filtered **Accept** and **Unaccept** actions (with confirmation above 25 items, inline toast **Undo**, **Show Accepted (N)** toggle, and **Accept Resolution** inside `ConflictDiffDrawer`), **Winning Mod** and **Overridden Mod** filters, clickable **Category Chips**, page-size selector (`25`/`50`/`100`), multi-token search across mod names and relative paths, and unreviewed conflict badges in `TopBar` and the **Conflicts & Overrides** tab.
- **Guarded Tier-1 `Flip Order…` Relative Reorder Preview (`POST /api/playsets/{slug}/reorder-relative`, `ReorderPreviewModal.tsx`):** Dry-run full-playset impact modal on eligible Tier 1 `LOAD_ORDER` rows allowing users to compare moving the overridden mod after the winner vs. moving the winner before the overridden mod—reporting flipped pair conflicts, collateral third-mod file/object winner changes with expandable samples, resurfaced accepted conflicts, and declared `.mod` dependency / `replace_path` crossing warnings gated behind an explicit **Override dependency / replace_path warning** checkbox and backed by a `pre_reorder_conflict` Undo snapshot.
- **Evidence-Bound Validation Ignore Triage (`POST /api/validate/ignore`, `POST /api/validate/unignore`, `BaselineAuditPanel.tsx`, `ScriptImpactPanel.tsx`):** Per-finding **Ignore** / **Un-ignore** actions and **Show Ignored (N)** toggles for Baseline Health Audit and Script Impact findings (including exact truncation backfill from `ScriptImpactReport.all_findings`), automatically re-surfacing ignored findings when underlying evidence hashes change and respected read-only by `codex-stellaris --check` and `--validate` (`--strict`).

### Changed
- Saving a playset (`PUT /api/playsets/{slug}`) now fails with HTTP 400 if the same mod (`registry_id`) appears in it more than once. A playset that already contains a duplicate can be saved again once the extra copy is removed.
- The **Flip Order…** preview no longer blocks other requests or changes Codex's in-memory caches while it resolves the playset. Applying a flip is refused (HTTP 409, "Preview it again") if the playset changed while it was being checked.

### Fixed
- **Accept / Unaccept All Matching Filter** stay disabled while the conflict list reloads after a filter change, so they can no longer act on a new filter while still showing the previous filter's count.
- If applying a **Flip Order…** move is refused because the load order changed, the preview refreshes automatically (showing the override checkbox if it is now needed) instead of leaving the user retrying into the same error.
- Deleting a playset removes its triage sidecar first, so a failure to remove the sidecar leaves the playset in place (with a clear error) instead of deleting it and leaving an orphaned sidecar for a future playset with the same slug.
- Workshop descriptor sync now copies an existing `ugc_<id>.mod` to `<data_root>/backups/workshop_sync/<UTC timestamp>/` (newest 10 kept) before overwriting or pruning it, skips the file with a warning if the backup fails (so if no backup can be made, that file is neither repaired nor pruned), and reports `backup_dir` in `WorkshopSyncResult` and `POST /api/steam/sync-workshop`.

## [0.1.0-beta.2] - 2026-12-18

Second public pre-release, for testing. Python package version `0.1.0b2`.

### Added
- **Playset Right-Click Steam Context Menu & `Add Mod` Picker:** Viewport-clamped, keyboard-accessible context menu (`ModContextMenu.tsx`, opened via right-click, focusable row `⋯` button, or `ContextMenu` / `Shift+F10`) on playset mod rows in `LoadOrderView` with **Open in Steam** (`steam://url/CommunityFilePage/<id>`), **Open in Browser**, **Copy Workshop ID**, **Sync All Workshop Mods**, **Enable / Disable Mod**, **Inspect Mod Details**, **View Mod Conflicts**, **Move to Top / Bottom / Section**, and **Remove from Playset** (including on `"Not Installed"` Workshop rows and in `ModInspectorDrawer`), plus an inline **Add Mod** picker that inserts installed mods into the active target section or immediately before bottom-pinned `codex_patch_*` mods.
- **Automatic & On-Demand Steam Workshop `ugc_<id>.mod` Descriptor Sync (`formats/workshop_sync.py`, `POST /api/steam/sync-workshop`):** Synchronizes `<user_dir>/mod/ugc_<id>.mod` descriptors from `workshop_dir` (`steamapps/workshop/content/281990`) on startup, `reindex()`, and **Sync Workshop**—supporting standard loose `descriptor.mod` folders (including in-folder `archive=` targets) and legacy `.zip`/`.bin` Workshop archives while skipping non-mod Workshop tool directories, preserving user hand-edits (such as `supported_version` overrides), pruning unsubscribed `ugc_<id>.mod` orphans only when confirmed absent from `appworkshop_281990.acf`, and surfacing sync summaries in `GET /api/status` (`last_workshop_sync`) and startup/manual UI toasts.

### Security & Hardening
- Isolated `discover_paths` so explicit `(game_dir, user_dir)` sandboxes without a sibling `workshop/content/281990` never inherit the host OS Steam Workshop or `appworkshop_281990.acf` paths (while preserving host Steam discovery when only `--user-dir` is overridden and deriving sibling Workshop paths for explicit Steam `game_dir` overrides).
- Enforced strict case-normalized `workshop_dir` target containment (`_targets_within_workshop`), `1 MiB` stream-capped ZIP member reads, running-process (`blocked_apply`) and read-only guards on all `<user_dir>/mod/ugc_*.mod` writes/deletions, and positive numeric (`/^[1-9]\d*$/`) Workshop ID validation before constructing `steam://` or `https://` URLs.

### Fixed
- The "Automatic Workshop sync" notice (formerly "Startup Workshop sync") no longer reappears on every page reload or new tab for the same sync.
- Keyboard focus returns to the same mod's row after **Move to Top / Bottom / Section** from the mod context menu, and pressing **Tab** now closes the menu.

## [0.1.0-beta.1] - 2026-12-15

First public pre-release, for testing. Python package version `0.1.0b1`.

### Added
- **Playsets & Paradox Launcher Sync:** Named playsets (`playsets/<slug>.json`) with Mod Organizer 2–style collapsible section separators, ring-buffer snapshots with undo/restore, side-by-side playset comparison, fixpoint dependency auto-sorter, Steam Workshop metadata & collection import, Irony JSON import/export, and Paradox Launcher sync (`dlc_load.json` + `launcher-v2.sqlite`).
- **Two-Tier Conflict Inspector:** Tier 1 VFS file-path / `replace_path` resolution and Tier 2 Clausewitz object-level resolution (`FIOS`, `LIOS`, `MERGE`, `DUPL`, `LOCA_REPLACE`, `LOCA_ORDINARY`) with ordered provenance timelines, unified/side-by-side diffs, and selectable target game version (`4.6` traits `LIOS` vs. pre-`4.6` `FIOS`).
- **Multi-Patch Mod Builder & Deployer:** Git-backed multi-patch workspace (`codex_patches/`), deterministic `LIOS`/`FIOS` filename selection with collision-proof `@var` file splitting, Experimental 3-way/2-way Smart Merge with `if`/`else_if`/`else` chain coalescing and `#` comment preservation (falling back to the Raw Clausewitz Editor when non-contiguous repeated keys would reorder statements), and `.codex_managed` 3-step mod deployment.
- **Validate, What-If & Script Impact:** Baseline health audit (`0–100` score + `error.log` attribution), disabled-mod risk triage, non-mutating What-If simulation sandbox, and on-demand Script Impact static breakage analyzer.
- **Catalog & Pop-Out Tech Whiteboard:** Searchable English encyclopedia across 10 curated categories plus generic folders, on-demand entity inspector, and interactive pop-out Tech Whiteboard (`/?view=tech-whiteboard`).
- **CLI & Tooling:** `codex-stellaris` (and `stellaris-codex` alias) console entry points with strictly read-only `--check` and `--validate` (`--strict`) modes, `--allow-host` LAN host allowlisting, Pydantic OpenAPI response schemas (`tools/agent/export_openapi.py`), ruff + ESLint + Vitest + pytest CI across Linux and Windows, and pre-built `stellaris_codex/static/` bundle.

### Fixed
- `.mod` descriptors: a Windows path with a trailing backslash (`path="C:\mods\x\"`) no longer swallows the rest of the line, text fields keep escaped quotes (`name="Top \"#1\" Edition"`), and doubled separators in UNC paths (`\\nas\\share\\mod`) are collapsed. Path-style fields (`path`, `archive`, `replace_path`) now read backslashes literally; other fields keep `\"` and `\\` escapes.
- Patch workspace: unreadable entry files are listed (`corrupt_entries` in the API, with a warning panel in Patch Builder) and each can be deleted, even when several are corrupt at once or the file name is not a normal entry ID. Rebuilding resumes once none remain.
- CLI: `--allow-host` values are normalized (ports, schemes, trailing dots, IPv6 zone IDs) or rejected with a clear message; `--allow-host '*'` always prints a DNS-rebinding warning; "no free port" exits with a message instead of a traceback.
- Patch Builder: asks before discarding unsaved edits when switching entries or patches, and no longer briefly shows the pre-save text after Save.
- Pop-up windows: focus returns to the opening control even when the dialog autofocuses a field (e.g. Create / Clone Playset); hidden elements no longer break the Tab focus trap; Escape during IME composition no longer closes a dialog.
- Manual merge editor: text typed while the Smart Merge preview is loading is kept and counts as unsaved; re-seeding from the current side no longer triggers a false "unsaved changes" prompt; seeding over typed edits asks first.

### Security & Hardening
- Enforced an IPv4/IPv6-safe `Host` header allowlist to block DNS-rebinding attacks (keeping loopback, local hostname, and local interface IPs protected even on `--host 0.0.0.0` unless explicitly opted out) alongside `Origin`, `Sec-Fetch-Site`, and `X-Codex-Request` CSRF checks.
- Reordered Paradox Launcher sync to commit `launcher-v2.sqlite` before writing `dlc_load.json`, added never-overwritten `.codex.orig.bak` plus rolling timestamped backups via `sqlite3.Connection.backup()`, and hardened the `psutil` running-process guard (Proton/Wine `.exe` detection, self-PID exclusion, fail-closed error handling).
- Isolated `PatchWorkspace` git operations (`commit.gpgsign=false`, empty `core.hooksPath`), refused mutating rebuilds when any patch entry JSON is corrupt, and added snapshot rollback on failed entry writes/deletes.
- Capped `LIOS`/`FIOS` filename escalation at 16 prefix characters and rejected Windows-unsafe path segments (`<>:"/\|?*`, reserved device names, trailing dots/spaces).
- Guarded `CodexState.resolve_active()` with `RLock` and swapped `world_index` before invalidating cached report epochs.
- Hardened Clausewitz & `.mod` parsers for cross-platform Windows/UNC/trailing-backslash paths, unterminated `@[` inline-math recovery, `rgb`/`hsv`/`hsv360` fingerprinting, inner quotes and apostrophe keys in localisation `.yml`, and persistent parser warnings across directory and `.zip` manifest caches (`CACHE_VERSION = 4`).
- Shared accessible `ModalShell` (`role="dialog"`, `aria-modal`, backdrop press-origin guard, focus trap & focus return, stacked Escape scoping) across all modals/drawers with unsaved-edit confirmation in `ManualMergeModal`.
