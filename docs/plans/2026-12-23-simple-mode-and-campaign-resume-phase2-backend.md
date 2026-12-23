# Phase 2 Implementation Plan: Campaign Resume Backend

**Date:** 2026-12-23  
**Phase:** 2 of 3 (`campaign-resume-backend`)  
**Parent Spec:** `docs/specs/2026-12-23-simple-mode-and-campaign-resume-design.md`  
**Base Commit:** `b4ed143`  
**Delivery Note:** Phases 1–3 ship together as one combined PR on `feat/simple-mode-and-campaign-resume`; `CHANGELOG.md`, `SECURITY.md`, `README.md`, and `ARCHITECTURE.md` are updated together in Phase 3 before PR review.

---

## Goal

Implement the complete backend for the **Campaign Resume Picker & Non-Destructive Playset Restore**:
- Pure, server-free `stellaris_codex/playsets/saves.py` module for `.sav` `meta` scanning (validated against the committed real Stellaris 4.6.2 fixture `tests/fixtures/stellaris_462_meta.txt`, with 16 MB cap, brace-depth-0 parsing, anchor validation, and symlink/junction containment checks), `continue_game.json` read/write, renamed-mod normalization, `CampaignRecordStore` (`state.data_root / "campaign_records.json"`, schema-guarded, corrupt-quarantined, serialized through `state._lock`, no OS lockfile), campaign matching, diff computation, and snapshot-independent non-destructive restore helpers.
- Hook `POST /api/playsets/{slug}/apply` and `POST /api/saves/resume` to validate first, run a stat-filtered pre-overwrite auto-link scan **outside `state._lock`** (carrying source `last_applied` snapshot per candidate), bind only if `applied_at` still matches inside `state._lock`, and record `last_applied` (with `mod_names` at apply time) best-effort.
- Add 3 new endpoints in `stellaris_codex/api/routers/saves.py` mounted at the end of `app.py`:
  - `GET /api/saves/campaigns?limit=8` (stateless read, includes `is_continue_target`, `version_mismatch`, `mod_count`)
  - `POST /api/saves/restore` (non-destructive restore under `state._lock`, 422 when zero enabled mods for a modded save, rollback on error, `campaign_playset_slug` determined by `source == "campaign"`)
  - `POST /api/saves/resume` (single `state._lock` scope from pre-flight through `Popen([exe, "-continuelastsave"])`, pre-overwrite scan before lock, re-check running processes before `continue_game.json`, in-memory restore of `continue_game.json` on launch failure, explicit partial-failure reporting for **all** exceptions including `sqlite3.Error`, best-effort record write)
- Comprehensive unit tests (`tests/test_saves.py`), API tests (`tests/test_saves_api.py`), and updated route-table test (`tests/test_api.py`, `72 → 75`).

---

## Tasks

### Task 1: Pure Save Scanner, `continue_game.json`, & Renamed-Mod Normalization (`stellaris_codex/playsets/saves.py`)

**Files:**
- Fixture already captured: `tests/fixtures/stellaris_462_meta.txt` (207 bare quoted mod strings in `mods={ ... }`)
- Create `stellaris_codex/playsets/saves.py`

**Components:**
1. **Constants, exceptions, & dataclasses:**
   - `CAMPAIGN_RECORDS_FILENAME = "campaign_records.json"`
   - `CAMPAIGN_RECORDS_SCHEMA_VERSION = 1`
   - `MAX_META_BYTES = 16 * 1024 * 1024`
   - `CampaignRecordsSchemaError(RuntimeError)`
   - `SaveMeta(campaign_dir, save_filename, save_stem, empire_name, in_game_date, game_version, ironman, mod_names, mtime_epoch)`
   - `LastAppliedRecord(playset_slug, applied_at, enabled_mod_ids, mod_names)`
   - `CampaignRecord(playset_slug, campaign_playset_slug, applied_at, recorded_at, enabled_mod_ids, mod_names)`
   - `AutoLinkCandidate(campaign_dir, source_applied_at, source_record)` (carries the exact `last_applied` snapshot it was matched against so concurrent updates cannot misbind)
   - `CampaignRecordsData(schema_version, last_applied, campaigns, warnings, corrupt_path=None)`
   - `RenamedModMatch(save_name, matched_name, registry_id)`
   - `DiffVsCurrent(added_count, removed_count, reordered, matches_current)`
   - `CampaignResolution(...)` holding `match_kind`, `matched_playset_slug`, `matched_playset_name`, `target_playset_name`, `target_enabled_ids`, `missing_mod_names`, `ambiguous_mod_names`, `probably_renamed`, `diff_vs_current`, `source_playset_slug`, `recorded_mod_names`, `existing_campaign_playset_slug`.
2. **Path validation (`validate_save_path(user_dir, campaign_dir, save_filename) -> Path`):**
   - Reject empty strings, `/`, `\`, `..`, and non-`.sav` suffixes (raise `ValueError`).
   - Verify `(saves_root / campaign_dir / save_filename).resolve().is_relative_to(saves_root.resolve())`.
3. **`.sav` `meta` parser (`parse_save_meta(meta_text, campaign_dir, save_filename, mtime_epoch) -> SaveMeta | None`):**
   - Track brace depth across lines/tokens; read top-level scalar keys (`name=`, `date=`, `version=`, `ironman=`) and top-level `mods={ ... }` **only at brace depth 0**.
   - Require at least one anchor field (`date="..."` or `version="..."`); otherwise return `None` (caller skips with warning).
   - Parse `mods={ ... }` extracting bare quoted strings (unescaping `\"` / `\\`); if no `mods=` block exists and an anchor field is present, return `mod_names=()`.
4. **Zip reader & scanner:**
   - `read_save_meta(sav_path, campaign_dir, save_filename) -> tuple[SaveMeta | None, str | None]`:
     - Opens `zipfile.ZipFile`; checks `meta` member `file_size <= MAX_META_BYTES`; reads at most `MAX_META_BYTES + 1` bytes; rejects oversized/missing/corrupt entries with a warning string.
   - `scan_recent_campaigns(user_dir, limit=8, *, min_mtime=None) -> tuple[list[SaveMeta], list[str]]`:
     - Clamps `limit` to `1..25` (when `min_mtime` is provided, scan all eligible dirs without truncating to `limit`).
     - For each immediate subdir of `<user_dir>/save games/`: apply the same `entry.resolve().is_relative_to(saves_root.resolve())` containment check and skip escaping symlinks/junctions with a warning.
     - Picks the newest direct `*.sav` by `st_mtime` (also verifying containment).
     - If `min_mtime is not None`, skips dirs whose newest `mtime < min_mtime` **before** calling `read_save_meta`.
     - Sorts candidates by `(-mtime_epoch, campaign_dir)`.
5. **Version check (`is_version_mismatch(game_version, compat_version) -> bool`):**
   - Uses `major.minor` regex matching against `mods_compatibility_version`.
6. **`continue_game.json` helpers:**
   - `read_continue_game_title(user_dir) -> str | None`
   - `write_continue_game(user_dir, save_meta) -> None` (atomic write with exact keys `title`, `desc`, `date`).
7. **Renamed-mod normalization (`normalize_mod_name_for_match(name: str) -> str`):**
   - Strips parenthesized/bracketed version or status tags (e.g. `(4.6)`, `(4.4.*)`, `[2.4+]`, `(Updated)`, `(Updated 4.6)`), trailing/standalone version numbers (`v4.5`, `4.6.2`, `4.5.*`), collapses whitespace, and case-folds.
8. **`CampaignRecordStore`:**
   - Anchored at `data_root / CAMPAIGN_RECORDS_FILENAME` (`state.data_root`).
   - `load()` treats missing file as empty; validates `schema_version <= 1` (if newer, returns empty with warning and keeps `schema_version` or flag so `save()` refuses to overwrite) and validates each `last_applied` / `campaigns` record's field types (skipping malformed entries with warnings). If JSON is corrupt/unreadable, returns empty data with warning and remembers `corrupt_path`.
   - `save(data)` raises `CampaignRecordsSchemaError` if the on-disk file has `schema_version > CAMPAIGN_RECORDS_SCHEMA_VERSION`. If `data.corrupt_path` is present (or on-disk file is corrupt), quarantines it to `campaign_records.json.corrupt-<timestamp>` before overwriting. Writes via `atomic_write_json` and sweeps stale `.campaign_records.json.*.tmp` files.
   - No OS lockfile — callers serialize writes under `state._lock`.
   - `prune_missing_campaigns(data, existing_campaign_dirs)`: removes entries whose `campaign_dir` no longer exists under `<user_dir>/save games/`.
9. **Matching & diff helpers:**
   - `mod_name_sets_match(save_mod_names, expected_mod_names) -> bool`: exact case-folded set match first, then `normalize_mod_name_for_match` set match fallback.
   - `resolve_campaign_match(meta, records_data, playsets, active_playset, descriptors, *, compat_version=None)`:
     - Checks `records_data.campaigns.get(meta.campaign_dir)` first; if absent, checks in-memory `records_data.last_applied` when `meta.mtime_epoch >= last_applied.applied_at` and mod names match (never writing on `GET`).
     - Authoritative `.sav` guard: compare `meta.mod_names` against `recorded.mod_names.values()` via `mod_name_sets_match`. On mismatch, fall through to Step 2.
     - Step 1 order check: if `recorded.playset_slug` exists and its ordered `enabled_mod_ids` equals `recorded.enabled_mod_ids` → `"recorded_playset"`. Otherwise → `"recorded_order"` targeting `campaign_dir`-derived campaign playset (snapshot-independent; missing IDs surfaced via `recorded.mod_names[reg_id]`).
     - Step 2 (`"exact_playset_match"`): playset where **every** enabled mod exists in `descriptors` and their descriptor names (case-folded set) equal `meta.mod_names`. Prefer active playset, else newest `updated_at`.
     - Step 3 (`"sav_fallback"`): exact case-insensitive descriptor match (duplicates: prefer unique match in active playset, else deterministic first by `registry_id` + add to `ambiguous_mod_names`), then unique `normalize_mod_name_for_match` match (`probably_renamed`), else `missing_mod_names`.
   - `compute_diff_vs_current(target_ids, active_enabled_ids, *, ordered: bool, missing_count: int) -> DiffVsCurrent`:
     - Compares **installed subset** only so missing uninstalled mods are not counted in `added_count`.
   - `build_campaign_playset_slug_and_name(campaign_dir, empire_name, existing_playsets, unique_slug_fn, existing_binding)`:
     - Reuses existing playset ONLY when `existing_binding` is set AND `playset.source == "campaign"`.
     - Otherwise derives base slug from `campaign_dir` (`f"campaign-{slugify_name(campaign_dir)}"`) via `unique_slug_fn` and ensures unique display name `"<empire_name> (campaign)"` (appending short `campaign_dir` suffix if taken).
   - `collect_auto_link_candidates(user_dir, last_applied) -> tuple[list[AutoLinkCandidate], set[str], list[str]]`:
     - Pure helper run **outside `state._lock`**: returns `(candidates, existing_campaign_dirs, warnings)`. Skips opening any save whose newest `mtime < last_applied.applied_at`. Each candidate carries its source `last_applied` snapshot.
   - `apply_auto_link_candidates(data, candidates, existing_campaign_dirs) -> bool`:
     - Run inside `state._lock` after reloading `campaign_records.json`: skips binding any candidate whose `source_applied_at != data.last_applied.applied_at` (prevents stale pre-lock snapshots from misbinding). Updates `data.campaigns[dir]` only if `source_applied_at` is newer than any existing record's `applied_at`. Prunes deleted `campaign_dir`s.

---

### Task 2: Wire `CampaignRecordStore` into `CodexState` and `POST /api/playsets/{slug}/apply`

**Files:**
- `stellaris_codex/api/state.py`
- `stellaris_codex/api/routers/playsets.py`
- `stellaris_codex/api/schemas.py`

**Changes:**
1. In `CodexState.__init__`: initialize `self.campaign_store = CampaignRecordStore(self.data_root)`.
2. In `stellaris_codex/api/routers/playsets.py` (`apply_playset`):
   - Validate `slug`, `user_dir`, playset existence, and `409` running-process guard **before** scanning so rejected requests never open saves.
   - Read `last_applied` snapshot best-effort and run `collect_auto_link_candidates(user_dir, last_applied)` **outside `state._lock`**.
   - Inside `state._lock`, after `apply_playset_to_paradox` succeeds: best-effort load `campaign_records.json`, call `apply_auto_link_candidates(...)`, overwrite `last_applied` with the applied playset's slug, epoch `applied_at`, ordered `enabled_mod_ids`, and `mod_names` (`{reg_id: desc.name}` falling back to `reg_id`), and save (swallowing/logging errors including `CampaignRecordsSchemaError` so Apply never fails due to `campaign_records.json`).
3. Add Pydantic request/response schemas for `/api/saves/*` in `stellaris_codex/api/schemas.py` (`SaveCampaignRequest`, `RenamedModMatchDto`, `DiffVsCurrentDto`, `CampaignSaveSummaryDto`, `CampaignSavesListResponse`, `RestoreCampaignResponse`, `ResumeCampaignResponse`), explicitly including `is_continue_target`, `version_mismatch`, and `mod_count`.

---

### Task 3: Create `stellaris_codex/api/routers/saves.py` & Mount in `app.py`

**Files:**
- Create `stellaris_codex/api/routers/saves.py`
- Edit `stellaris_codex/api/app.py`

**Endpoints (mounted at the end of `app.py`):**
1. **`GET /api/saves/campaigns?limit=8`:**
   - Stateless read (never writes to disk).
   - Returns `{"campaigns": [...], "warnings": [...]}` with `is_continue_target`, `version_mismatch`, `mod_count`, `match_kind`, `matched_playset_slug`, `matched_playset_name`, `target_playset_name`, `missing_mod_names`, `ambiguous_mod_names`, `probably_renamed`, `diff_vs_current`.
   - Returns empty list gracefully when `user_dir` or `save games/` does not exist.
2. **`POST /api/saves/restore`:**
   - Body: `SaveCampaignRequest(campaign_dir, save_filename)`.
   - Held under `state._lock`.
   - HTTP 403 in `read_only` mode; HTTP 400 on invalid path; HTTP 404 if save missing/unparseable.
   - Helper `_restore_campaign_locked(state, req)` handles all 4 match kinds and returns `(restored_playset, response_dict)`:
     - Before creating or activating any playset: if `len(target_enabled_ids) == 0` and `len(meta.mod_names) > 0`, raise HTTP **422** (`"Cannot restore campaign: none of its mods are currently installed."`). Allow zero-mod restore for a genuinely mod-less save (`len(meta.mod_names) == 0`).
     - `recorded_playset` / `exact_playset_match`: activate target playset directly (zero mutation to playset items).
     - `recorded_order`: build/update reusable `campaign_dir`-keyed playset (`source="campaign"`) from `recorded.enabled_mod_ids` (borrowing separators from `recorded.playset_slug` if present, else flat ordered list); save reused playsets with default auto snapshot so Undo covers them; copy triage sidecar on creation; activate and enforce links.
     - `sav_fallback`: build/update reusable `campaign_dir`-keyed playset (`source="campaign"`) by copying active playset's items (preserving separators/order), flipping `enabled` by matched set, appending unmatched installed mods at bottom; save reused playsets with default auto snapshot so Undo covers them; copy triage sidecar on creation; activate and enforce links. Original active playset is untouched.
     - On error creating a new campaign playset, mirror `create_playset`'s rollback (remove newly written playset file and restore previous active slug).
     - Persist `campaigns[campaign_dir]`, setting **`campaign_playset_slug = restored_playset.slug if restored_playset.source == "campaign" else None`** (determined by the playset's `source`, never by match kind, so resuming your own campaign playset and later drifting always reuses the same slug). Record-write errors emit a warning in the response.
     - Returns the **saved, post-`enforce_links_and_save`** `Playset` object alongside metadata.
3. **`POST /api/saves/resume`:**
   - Body: `SaveCampaignRequest(campaign_dir, save_filename)`.
   - Pre-flight validation before scanning (HTTP 403 if `read_only`; HTTP 409 if `resolve_paradox_status_fn()()["blocked_apply"]`; HTTP 404 if `game_dir` unset, `stellaris.exe`/`stellaris` missing, or save missing/unparseable; HTTP 400 on invalid path).
   - Run `collect_auto_link_candidates(user_dir, last_applied)` **outside `state._lock`** before acquiring the lock.
   - Held end-to-end under **one `state._lock` scope**:
     - Step 1: `_restore_campaign_locked` (returns saved, post-`enforce_links_and_save` `Playset` object + metadata).
     - Wrap Steps 2–4 in one error handler: known HTTP/domain exceptions (`ParadoxRunningError` → 409, `SchemaMismatchError` → 422, `FileNotFoundError` → 404, `HTTPException` keeps status) and any unexpected exception (including `sqlite3.Error`) → 500, **all** carrying the explicit "what changed" message (e.g., `"Playset '<name>' was restored and activated in Codex, but <step> failed: <reason>..."`).
     - Step 2: `apply_playset_to_paradox(restored_ps, user_dir)` using the restored `Playset` object directly.
     - Step 3: Re-check `resolve_paradox_status_fn()()["blocked_apply"]` immediately before writing `continue_game.json`; abort with HTTP 409 + explicit partial-state message if running. Capture previous `continue_game.json` bytes (if any) in memory, then call `write_continue_game`.
     - Step 4: Spawn `subprocess.Popen([str(exe_path), "-continuelastsave"], cwd=str(game_dir))`. On failure, restore previous `continue_game.json` bytes (or unlink if it did not exist) and raise HTTP 500 with explicit partial-state message.
     - Step 5: Best-effort reload `campaign_records.json`, call `apply_auto_link_candidates(...)` (binding campaigns played under the previous `last_applied` if `applied_at` still matches), prune deleted `campaign_dir`s, update `last_applied` and `campaigns[campaign_dir]`, and save (errors logged/warned, never turning a successful launch into 500).
     - Return restore metadata + `"launched": True`, `"skipped_unregistered_mods": [...]`.

---

### Task 4: Unit & API Tests

**Files:**
- Create `tests/test_saves.py`
- Create `tests/test_saves_api.py`
- Update `tests/test_api.py` (`72 → 75` routes and operation IDs)

**Coverage:**
- `tests/test_saves.py`:
  - Parse real Stellaris 4.6.2 fixture `tests/fixtures/stellaris_462_meta.txt` asserting `len(meta.mod_names) == 207`, `empire_name == "Orbis Customer Synergies"`, `in_game_date == "2201.01.01"`, `game_version == "Corona Borealis v4.6.2"`.
  - Save without `mods=` block (`()`), unparseable `meta` without `date=`/`version=` skipped with warning, oversized `meta` (> 16 MB) skipped, corrupt zip skipped.
  - Newest-per-campaign with `(-mtime_epoch, campaign_dir)` tie-break, `limit` clamping, escaping symlink/junction skipped with warning, path-traversal rejection.
  - `is_version_mismatch`, `read_continue_game_title`, `write_continue_game` JSON format.
  - Authoritative `.sav` drift guard (externally modified save bypasses stale record and falls through).
  - Renamed mod with valid record (`recorded.mod_names` exact & normalized near-miss).
  - Renamed mod in `sav_fallback` (`probably_renamed` & `ambiguous_mod_names`).
  - Pruned snapshot (`recorded_order` restores from `recorded.enabled_mod_ids`).
  - Campaign playset collision safety (same/non-ASCII empire names, never matches user `"Campaign"` playset), triage copy, main playset unchanged, `diff_vs_current` excluding missing uninstalled mods from `added_count`, `exact_playset_match` skipping descriptor-less enabled mods.
  - In-memory `last_applied` match on `GET`, pruning of deleted `campaign_dir`s.
  - `CampaignRecordStore` newer-schema refusal (`CampaignRecordsSchemaError` on save), corrupt file quarantine to `.corrupt-*`, per-record validation, and stale `.tmp` sweep.
- `tests/test_saves_api.py`:
  - `POST /api/playsets/{slug}/apply`: add an older campaign and a newer mismatched campaign; spy on `read_save_meta` to assert neither older nor irrelevant saves are opened unnecessarily (stat-filtered) and assert scan runs while `state._lock` is not held; assert `last_applied` recorded with `mod_names`.
  - `GET /api/saves/campaigns`: snapshot names, mtimes, and contents of data root and user dir around `GET` (with a corrupt `campaign_records.json` and stale `.tmp` present) to prove zero disk writes; verify `is_continue_target`, `version_mismatch`, and `mod_count`.
  - `POST /api/saves/restore`: main playset untouched, HTTP 422 when zero installed mods for a modded save, rollback on error, and **"resume own campaign playset, drift, restore → same slug"**.
  - `POST /api/saves/resume`: play X and Y under A, resume Z, edit A → assert X and Y resolve as `recorded_order`; 403/409/404 pre-flight blocks without mutating disk; process re-check before `continue_game.json`; `continue_game.json` restored on `Popen` failure; partial-failure message on Apply 422 and `sqlite3.Error` (500); best-effort record write; happy path with fake `stellaris.exe`/`stellaris` and patched `subprocess.Popen` verifying `[exe, "-continuelastsave"]`.
- `tests/test_api.py`: Update route count assertions `72 → 75` and append the 3 `/api/saves/*` routes to `expected_api_routes`.

**Verification commands:**
- `pytest tests/test_saves.py tests/test_saves_api.py tests/test_api.py`
- `ruff check stellaris_codex tests`
