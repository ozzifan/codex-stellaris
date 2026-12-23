# Simple / Advanced Mode & Campaign Resume Picker — Design Specification

**Date:** 2026-12-23  
**Feature Slug:** `simple-mode-and-campaign-resume`  
**Workflow Kind:** `feature`  
**Parent Project:** Codex: Stellaris (`stellaris_codex`)

---

## 1. Goal & Scope

Deliver two complementary load-order quality-of-life features in a single phased build:

1. **Simple / Advanced Mode Toggle (Phase 1):** Let users treat Codex as a clean, approachable Stellaris load order manager by hiding the 4 analysis/patching tabs and VFS/conflict clutter by default for new users, while preserving **Advanced** automatically for existing users who already have patches.
2. **Campaign Resume Picker & Non-Destructive Playset Restore (Phases 2 & 3):** List the most recent save for the user's last several Stellaris campaigns, show how each campaign's mods compare to the active playset, restore the campaign's exact load order without ever overwriting existing playsets, and launch Stellaris directly into the chosen save (`stellaris.exe -continuelastsave` via `continue_game.json`).

### Phased Build Breakdown

- **Phase 1 — Simple / Advanced Mode (Frontend + preview flag):** `uiMode` state + patch-aware first-launch default, unified unsaved-edit discard guard (all three `PatchBuilderView` forms), `TopBar` segmented toggle + `Refresh mods` label, Simple Mode surface & wording cleanup (`IndexingProgressCard`, `state.py` progress label, `FixDependenciesModal` + `include_whatif=false`, `CompareSourcePane`, `formatPairOutcomeToast`), and frontend tests.
- **Phase 2 — Campaign Resume Backend (`saves.py`, `campaign_records.json`, API):** `.sav` `meta` scanner (with size cap & anchor check), `continue_game.json` reader/writer, `CampaignRecordStore` recorded on Apply to Paradox (with stat-filtered pre-overwrite auto-link scan outside `state._lock`), rename-safe matching + `probably_renamed` fallback, non-destructive `campaign_dir`-keyed campaign playset restore (preserving triage sidecar), 3 `/api/saves/*` endpoints (`-continuelastsave`, single `state._lock` scope, rollback & partial-failure reporting), and unit/API tests.
- **Phase 3 — Campaign Resume UI, Bundle, & Docs:** `Resume` button in `TopBar` (available in both Simple and Advanced modes), `CampaignResumeModal` (with confirm gate for empty/missing/ambiguous saves), frontend tests, rebuilt `stellaris_codex/static/`, docs (`CHANGELOG.md`, `README.md`, `ARCHITECTURE.md`, `SECURITY.md`), and live `-continuelastsave` launch confirmation.

---

## 2. Approaches Considered

### Part A: Simple / Advanced Mode

| Approach | Summary | Trade-offs |
|---|---|---|
| **1. Frontend `uiMode` state + `localStorage` persistence (Selected)** | Store `uiMode: "simple" \| "advanced"` in `App.tsx`, persisted in `localStorage["codex.uiMode"]`, and thread `simpleMode: boolean` to `TopBar`, `LoadOrderView`, `ModContextMenu`, `ModInspectorDrawer`, `CompareSourcePane`, and `FixDependenciesModal`. | Minimal backend impact (`include_whatif` preview flag + neutral progress string), zero route-table churn, instant toggle. Per-browser preference is ideal for a local desktop web UI. |
| 2. Backend-persisted preference (`config.json` / `/api/preferences`) | Persist `ui_mode` on disk via new API routes. | Adds API endpoints, read-only mode checks, and backend tests for a pure UI preference. Rejected. |
| 3. URL query parameter (`?mode=advanced`) | Drive mode from `window.location.search`. | Resets whenever Codex is opened from a desktop shortcut unless paired with `localStorage` anyway. Rejected. |

### Part B: Campaign Resume Picker

| Approach | Summary | Trade-offs |
|---|---|---|
| **1. Pure `saves.py` scanner + `campaign_records.json` recorded on Apply to Paradox (Selected)** | Scan `<user_dir>/save games/*/*.sav` `meta` entries on demand; record `last_applied` (after running a stat-filtered auto-link scan) and `campaign_dir → {playset_slug, campaign_playset_slug, enabled_mod_ids, mod_names, applied_at}` in `campaign_records.json`. Restore exact matches by activating the playset, and restore drifted records or `.sav` fallbacks into a reusable `campaign_dir`-keyed campaign playset. | Keeps `PlaysetStore` and `ModRecordStore` schemas untouched, captures Steam-launched sessions, survives snapshot pruning, handles renamed mods, and never mutates the user's main playset. Adds one small JSON file and 3 API endpoints. |
| 2. Store campaign links inside `playsets/<slug>.json` | Add `campaigns: list[str]` to each playset JSON. | Mixes transient campaign history into exportable/diffable playset files and still needs a place for `last_applied`. Rejected. |
| 3. Stateless `.sav` matching only | Match `.sav` `mods={...}` against live playsets with no Apply tracking. | Loses load order whenever a playset is edited or two playsets share the same mod set in different orders. Rejected. |

---

## 3. Part A: Simple / Advanced Mode (Phase 1)

### 3.1 Goals, Non-Goals, & Anti-Goals
- **Goals:** Persistent `Simple | Advanced` toggle in `TopBar`; default to **Advanced** when no mode is stored and `patches.length > 0`, otherwise **Simple** (stored once after a successful `listPatches`); hide the 4 non-load-order tabs and all conflict/VFS clutter in Simple Mode while keeping all load-order, link, Steam-suggestion, and local-mod-refresh features; guard unsaved `PatchBuilderView` edits (across all three edit forms) on both tab changes and `Advanced → Simple`.
- **Non-Goals:** Skipping VFS indexing on startup in Simple Mode (VFS indexing continues to run normally so switching to Advanced is instant).
- **Anti-Goals:** Never silently discard unsaved patch edits; never strand the user on a hidden tab or open conflict/entity drawer; never break `localStorage`-restricted environments.

### 3.2 State, First-Launch Default, & Unsaved-Patch Guard (`web/src/App.tsx`, `PatchBuilderView.tsx`)
- Type: `export type UiMode = "simple" | "advanced";`
- Storage key: `codex.uiMode` (read/write wrapped in `try/catch`, matching `codex.announcedWorkshopSync`).
- **First-launch resolution (runs once on a successful `listPatches`):**
  - If `localStorage["codex.uiMode"]` is `"simple"` or `"advanced"`, initialize `uiMode` to that stored value and mark resolution complete.
  - Otherwise, track `uiModeResolved = false` and do not render mode-dependent chrome (tabs / conflict pills / toggle active state) until the first `refreshAll()` where `api.listPatches()` succeeds (`refreshAll()` returns `patchesOk: boolean` instead of conflating a failed `listPatches` with `patches: []`).
  - Once `patchesOk` is `true` (and the user has not toggled manually in the meantime), resolve to `"advanced"` when `patches.length > 0`, otherwise `"simple"`, persist once to `localStorage["codex.uiMode"]`, and set `uiModeResolved = true` so later patch creations/deletions or reloads never change the mode.
  - If `listPatches` fails (e.g. transient error or 503), do **not** persist `"simple"`; retry resolution on the next successful `refreshAll()`.
- **Unified unsaved-patch guard:**
  - `PatchBuilderView` accepts `onDirtyChange?: (dirty: boolean) => void`, reporting changes to:
    `editorDirty || (showAddEntryForm && Boolean(customKey || customContent || customCategory)) || (showNewPatchForm && Boolean(newPatchName || newPatchDesc))`
    (and resetting to `false` on unmount).
  - `App.tsx` defines a single `confirmLeaveActiveTab()` guard: when `activeTab === "patches" && patchEditorDirty`, prompt `window.confirm("You have unsaved changes to this entry. Discard them?")` (matching `PatchBuilderView`'s existing entry-switch prompt).
  - Call `confirmLeaveActiveTab()` in both normal tab switches (`handleSelectTab`, `jumpToTab`, `returnToOriginTab`) and `Advanced → Simple` transitions (when `activeTab === "patches"`). If declined, abort the tab/mode switch so edits remain intact.
- **Transition on `Advanced → Simple` (after guard passes):**
  - Set `activeTab` to `"load-order"` and clear `returnTab` (`null`).
  - Close open drawers (`setSelectedConflict(null)`, `setInspectedEntity(null)`, and `setInspectedModId(null)` — matching the existing `activeTab` effect in `App.tsx`).

### 3.3 UI Surface in Simple Mode
- **`TopBar` (`web/src/components/TopBar.tsx`):**
  - Add a compact segmented **`Simple | Advanced`** toggle (`role="group"` / `aria-pressed` buttons).
  - **Hide:** `Mod Conflicts` and `Vanilla Overrides` summary pills.
  - **Adjust:** Subtitle reads `Load Order Manager` (vs. `VFS Load Order & Conflict Analyzer` in Advanced Mode). Keep the `Re-index` button so users can still pick up edits to local (non-Workshop) mods even while Stellaris/Launcher is running; label it **`Refresh mods`** in Simple Mode (vs. **`Re-index`** in Advanced Mode).
  - **Keep:** Brand + Target Game Version selector, playset switcher + `New` / `Clone` / `Export` / `Delete`, `Active Mods` pill, `Refresh mods`, `Apply to Paradox`, `Resume` (Phase 3), `Launch Stellaris`, and safety/unapplied-changes banners.
- **Navigation Bar (`web/src/App.tsx`):**
  - **Hide:** `Conflicts & Overrides`, `Patch Builder`, `Validate`, and `Catalog` tabs; `Back to <Tab>` return button; `Indexed X files / Y objects` counter.
  - **Keep:** `Load Order` tab header.
- **`LoadOrderView`, `ModContextMenu`, & `CompareSourcePane`:**
  - **Hide:** `Conflicts` quick-filter button (if `quickFilter === "conflicts"` when `simpleMode` becomes `true`, reset to `"all"`), row `+win / -loss` badges, row `replace_path (N)` badge, `View Mod Conflicts` item in `ModContextMenu`, and the per-mod `"N conflicts"` badge in `CompareSourcePane`.
  - **Keep:** Drag/arrow/position sorting, separators & target separator, search, `All` / `Enabled` / `Disabled` / `Outdated` filters, tag filter, `Undo / Toggle Last`, `History`, `Compare`, `Fix Late Deps`, `Add Separator`, `Add Mod`, `Import from Paradox` / `Import Steam Collection` / `Import JSON`, `Sync Workshop`, `Refresh Steam`, load-after links, and Steam description `N tip(s)` chips.
- **`FixDependenciesModal` (`web/src/components/FixDependenciesModal.tsx` & `playsets.py`):**
  - Accept `simpleMode?: boolean`, hide the **`What-If Conflict Delta`** row when `simpleMode` is `true`, and pass `include_whatif=false` to `POST /api/playsets/{slug}/fix-dependencies/preview` so the server skips `simulate_whatif` in Simple Mode.
- **`ModInspectorDrawer` (`web/src/components/ModInspectorDrawer.tsx`):**
  - **Hide:** `View Mod Conflicts (N)` button, `Conflicts` row (`X wins / Y overridden`) in Descriptor Metadata, and `replace_path Directives` section.
  - **Keep:** `Mod Record & Load-After Links` (including Steam Suggested Links, Conflicting Suggestions, Load-Order Advice, and Notes), Steam Workshop links, Descriptor Metadata (Version, Supported, Workshop ID, Location, Tags), Dependencies, Parse Warnings, and Steam Workshop Info.
- **Simple Mode link toasts (`web/src/utils/modRecords.ts`):**
  - Extend `formatPairOutcomeToast(modName, targetName, outcome, options?: { simpleMode?: boolean })`: when `simpleMode` is `true`, return only `` `${modName} now always loads after ${targetName}.` `` (omitting conflict win/loss counts and `"(need a patch)"`). Callers (`LoadOrderView`, `ModInspectorDrawer`) append `warning` only; link-move handling is unchanged.
- **Neutral startup copy (`web/src/components/IndexingProgressCard.tsx` & `stellaris_codex/api/state.py`):**
  - Because `IndexingProgressCard` renders inside `ReadinessGate` outside `MainApp` (and cannot see `uiMode`), use neutral copy in **both** modes:
    - Subtitle: `"Building mod index"` (error: `"Unable to build mod index"`), replacing `"Building VFS Load Order & Conflict Index"`.
    - `resolving` phase label: `"Finalizing mod index..."`, replacing `"Resolving conflicts & overrides..."`.
    - Server `current_layer_name` during `resolving` (`stellaris_codex/api/state.py`): change `"Resolving VFS & object conflicts"` to `"Finalizing mod index"` (and ignore `current_layer_name` during `resolving` if a legacy value appears).

---

## 4. Part B: Campaign Resume Picker Backend (Phase 2)

### 4.1 Goals, Non-Goals, & Anti-Goals
- **Goals:** Scan `<user_dir>/save games/` on demand (reading only `meta` inside each `.sav` zip with a size cap and anchor validation); record applied playsets on Apply to Paradox (running a stat-filtered auto-link scan before overwriting `last_applied`); preserve exact load order from `recorded.enabled_mod_ids` without relying on 25-cap snapshots; handle renamed mods in both recorded campaigns (`recorded.mod_names`) and `.sav` fallback (`probably_renamed`); never overwrite existing playsets (restore drifted records & fallbacks into reusable `campaign_dir`-keyed campaign playsets with `source == "campaign"`); support `Restore Playset` and `Restore & Launch` (`stellaris.exe -continuelastsave`).
- **Non-Goals:** Parsing multi-MB `gamestate` files (confirmed `meta`'s `mods={...}` is alphabetically sorted and holds no load order); picking arbitrary older saves within a campaign; passing `-continuelastsave` via Steam URI; altering `PlaysetStore` or `ModRecordStore` schemas.
- **Anti-Goals:** Never overwrite or roll back an existing user playset; never write `continue_game.json` / Paradox files while Stellaris or Paradox Launcher is running; never mutate disk state if `stellaris.exe` is missing; never silently treat an unparseable `meta` as a mod-less save; never hide partial state changes if `/resume` fails after restoring the playset; never accept path traversal.

### 4.2 Save Scanner & `continue_game.json` (`stellaris_codex/playsets/saves.py`)

Pure, server-free module (no FastAPI imports).

- **Discovery:** Given `user_dir: Path`, inspect `<user_dir>/save games/`. For each immediate subdirectory (`campaign_dir`), find `*.sav` files directly inside it and select the one with the highest `st_mtime`. Sort campaign directories by **`(-mtime_epoch, campaign_dir)`** (deterministic tie-break) and take the top `limit` (default `8`, clamped to `1..25`).
- **Reading `meta`:** Open `.sav` with `zipfile.ZipFile` and read only `"meta"` with a **16 MB size cap** (skipping oversized entries with a warning), decoded as UTF-8 (`errors="replace"`). Require at least one anchor field (`date=` or `version=`) for `meta` to be treated as validly parsed; otherwise skip the save with a warning so an unparseable or foreign-format save is never mistaken for a mod-less vanilla save. Skip unreadable/corrupt zip files gracefully with a warning.
- **Extracted fields (`SaveMeta`):**
  - `campaign_dir`, `save_filename`, `save_stem` (without `.sav`)
  - `empire_name` (`name="..."`, fallback `campaign_dir`)
  - `in_game_date` (`date="..."`)
  - `game_version` (`version="..."`)
  - `ironman` (`ironman=yes` if present, else `False`)
  - `mod_names: tuple[str, ...]` (quoted strings inside top-level `mods={ ... }` block—alphabetically sorted, no load order; when anchor fields are present and no `mods=` block exists, parses cleanly as `()`)
  - `mtime_epoch: float`
- **Path validation:** Reject empty strings, path separators (`/`, `\`), `..`, and non-`.sav` extensions, and verify `(saves_root / campaign_dir / save_filename).resolve()` stays inside `saves_root.resolve()`.
- **Version compatibility:** Extract `v<major>.<minor>` from `game_version` and compare against installed Stellaris `mods_compatibility_version` (using `env.py` major.minor logic) to set `version_mismatch: bool`.
- **`continue_game.json`:**
  - Read `<user_dir>/continue_game.json` if present; compare `"title"` against `"save games/{campaign_dir}/{save_stem}"` for `is_continue_target`.
  - `write_continue_game(user_dir, save_meta)` atomically writes:
    ```json
    {
      "title": "save games/<campaign_dir>/<save_stem>",
      "desc": "<empire_name>",
      "date": "<in_game_date>"
    }
    ```

### 4.3 `CampaignRecordStore` (`campaign_records.json`)

Lives at `state.data_root / "campaign_records.json"` (matching `ModRecordStore.data_root`). Uses `atomic_write_json`, sweeps stale `.campaign_records.json.*.tmp` files, and is serialized through `state._lock` (no separate OS lock file needed). `schema_version: 1`. Unreadable or newer-schema files are treated as empty with a logged warning.

```json
{
  "schema_version": 1,
  "last_applied": {
    "playset_slug": "main-4-6",
    "applied_at": 1798020000.0,
    "enabled_mod_ids": ["mod/ugc_123.mod", "..."],
    "mod_names": {"mod/ugc_123.mod": "StopSpam 4.5"}
  },
  "campaigns": {
    "orbiscustomersynergies_-2113555390": {
      "playset_slug": "main-4-6",
      "campaign_playset_slug": null,
      "applied_at": 1798020000.0,
      "recorded_at": "2026-12-23T10:00:00Z",
      "enabled_mod_ids": ["mod/ugc_123.mod", "..."],
      "mod_names": {"mod/ugc_123.mod": "StopSpam 4.5"}
    }
  }
}
```

- **Recording on Apply to Paradox (not on launch):**
  - Every successful Apply to Paradox (`POST /api/playsets/{slug}/apply` and the Apply step inside `POST /api/saves/resume`) updates `campaign_records.json`.
  - **Pre-overwrite auto-link scan (outside `state._lock`):** Before acquiring `state._lock` in `POST /api/playsets/{slug}/apply`, stat-filter `<user_dir>/save games/` for campaign dirs whose newest `.sav` has `mtime_epoch >= last_applied.applied_at`, open only those `meta` entries, and pass the matched candidates into the locked update. Bind each matching campaign to `campaigns[campaign_dir]` (only if its `applied_at` is newer than any existing record for that `campaign_dir`).
  - Store `last_applied` with `playset_slug`, `applied_at` (epoch), ordered `enabled_mod_ids`, and `mod_names` (`{reg_id: desc.name}` falling back to `reg_id` if a descriptor is absent). Best-effort on `/apply` so a `campaign_records.json` write error never blocks Apply.
  - Prune `campaigns` entries whose `campaign_dir` no longer exists under `<user_dir>/save games/` during pre-overwrite updates.
  - Do **not** record on `POST /api/launch`.
- **Stateless `GET /api/saves/campaigns`:** Read endpoints do not write to disk. During listing, derive matches against both `campaigns` and `last_applied` (for campaigns with `mtime_epoch >= last_applied.applied_at` whose `meta.mod_names` match `last_applied.mod_names.values()`) purely in memory.
- **Recording on restore:** After any restore (`POST /api/saves/restore` or `POST /api/saves/resume`), write `campaigns[campaign_dir]` with:
  - `recorded_playset` / `exact_playset_match`: the activated `playset_slug`, its `enabled_mod_ids`, `mod_names`, and `campaign_playset_slug: null`.
  - `recorded_order` / `sav_fallback`: the created/reused `campaign_playset_slug`, source `playset_slug` (if any), and the restored `enabled_mod_ids` / `mod_names`.

### 4.4 Renamed-Mod Normalization Helper

Pure helper `normalize_mod_name_for_match(name: str) -> str`:
- Strips parenthesized/bracketed version or status tags (e.g. `(4.6)`, `(4.4.*)`, `[2.4+]`, `[4.6]`, `(Updated)`, `(Updated 4.6)`), trailing/standalone version numbers (`v4.5`, `4.6.2`, `4.5.*`), collapses whitespace, and case-folds.
- Only accepts a fallback rename match when **exactly one** installed descriptor has the same non-empty normalized name (and is not already matched by exact name). Multiple candidates → `ambiguous_mod_names`; zero → `missing_mod_names`.

### 4.5 Campaign → Playset Matching, Diffing, & Non-Destructive Restore

Strict precedence order:

1. **`recorded_playset` / `recorded_order` (`.sav`-authoritative against `recorded.mod_names`, snapshot-independent):**
   - Check `campaign_records.campaigns[campaign_dir]` (or an in-memory match against `last_applied` during `GET`).
   - **Authoritative `.sav` guard (rename-safe):** Compare `.sav` `meta.mod_names` (case-folded set) against **`recorded.mod_names.values()`** (names at Apply time—**not** current descriptor names). If exact case-folded comparison fails, try a `normalize_mod_name_for_match` comparison before falling through. If it still does not match, fall through to Step 2 / Step 3.
   - **Order check:**
     - If `recorded.playset_slug` still exists in `PlaysetStore` AND its current ordered `enabled_mod_ids` equals `recorded.enabled_mod_ids`: `match_kind = "recorded_playset"` (restore activates that playset directly—zero mutation).
     - Otherwise (playset edited, reordered, or deleted): `match_kind = "recorded_order"`. **Do not rely on `PlaysetStore` snapshots** (which cap at 25 and get pruned): restore directly from `recorded.enabled_mod_ids` into a dedicated reusable campaign playset (see **Campaign Playset Naming & Reuse** below), optionally borrowing separator positions from `recorded.playset_slug` if it still exists, else writing the flat ordered list of installed `recorded.enabled_mod_ids`. Any `recorded.enabled_mod_ids` no longer in `descriptor_map` appear in `missing_mod_names` using `recorded.mod_names[reg_id]`.
2. **`exact_playset_match`:** Search `PlaysetStore.list_playsets()` for a playset where **every** enabled mod has a descriptor in `descriptor_map` and those descriptor names (case-folded set) exactly equal `.sav` `meta.mod_names`. Prefer the active playset, else most recently `updated_at`. Restore activates that playset directly (zero mutation).
3. **`sav_fallback` (non-destructive campaign playset):**
   - Resolve each name in `meta.mod_names` against `descriptor_map`:
     - Exact case-insensitive match on `desc.name` → `matched_registry_ids` (duplicates: prefer unique match in active playset, else deterministic first by `registry_id` and add to `ambiguous_mod_names`).
     - No exact match → unique `normalize_mod_name_for_match` match → include in `matched_registry_ids` AND record `{ save_name, matched_name, registry_id }` in `probably_renamed`.
     - Still unmatched → `missing_mod_names`.
   - **Restore behavior (never modifies the active/main playset):**
     - Target playset: dedicated reusable campaign playset keyed by `campaign_dir`.
     - Seed its items by copying the current active playset's items (if one exists) to preserve separators and relative load order: flip `enabled = (item.registry_id in matched_set)` on copied mod items, append any remaining `matched_registry_ids` at the bottom (`enabled = True`), save & activate the campaign playset, run `enforce_links_and_save`, and refresh `WorldIndex`. The user's original active playset remains completely untouched.

- **Campaign Playset Naming, Reuse, & Triage:**
  - Derive the base slug from **`campaign_dir`** (e.g. `campaign-<slugified-campaign_dir>`) and resolve uniqueness via `state._unique_slug(...)` so two campaigns sharing the same empire name or non-ASCII empire names never collide or match a user playset named `"Campaign"`.
  - Reuse an existing playset **only** when `source == "campaign"` AND `campaign_records.campaigns[campaign_dir].campaign_playset_slug` matches its slug.
  - Display name: `"<empire name> (campaign)"` (appending a short suffix from `campaign_dir` if another playset already uses that display name, since Paradox Launcher keys playsets by name).
  - When creating a new campaign playset, copy the triage sidecar via `state.triage_store.copy_triage(src_slug, ps.slug)` from `recorded.playset_slug` (for `recorded_order`) or the active playset (for `sav_fallback`).

- **Diff vs. Current Active Playset (`diff_vs_current`):**
  - For ordered matches (`recorded_playset`, `recorded_order`, `exact_playset_match`), compare the **installed subset** of the campaign's ordered `enabled_mod_ids` against the active playset's ordered `enabled_mod_ids` → `{ added_count, removed_count, reordered, matches_current }` (missing uninstalled mods are reported separately in `missing_mod_names`, not counted as `added_count`).
  - For `sav_fallback`, compare by matched mod set (`reordered: false`, `matches_current: added_count == 0 and removed_count == 0 and len(missing_mod_names) == 0`).

### 4.6 API Endpoints (`stellaris_codex/api/routers/saves.py`)

Mount `saves.router` at the end of `app.py` (preserving existing route order; update `test_api_route_table_order_and_operation_ids` in `tests/test_api.py` from 72 → 75).

1. **`GET /api/saves/campaigns?limit=8`:** Stateless read. Returns `{ "campaigns": [...], "warnings": [...] }` with `campaign_dir`, `save_filename`, `empire_name`, `in_game_date`, `game_version`, `version_mismatch`, `ironman`, `mtime_epoch`, `is_continue_target`, `mod_count`, `match_kind`, `matched_playset_slug`, `matched_playset_name`, `target_playset_name`, `missing_mod_names`, `ambiguous_mod_names`, `probably_renamed`, `diff_vs_current`. Returns empty list gracefully if `user_dir` or `save games` does not exist.
2. **`POST /api/saves/restore`:** Body `{ "campaign_dir", "save_filename" }`. Held under `state._lock`. HTTP 403 in `read_only` mode; HTTP 400 on invalid path; HTTP 404 if save not found. Executes matching restore path (mirroring `create_playset`'s rollback if creating a new campaign playset fails mid-write), updates `campaign_records.json`, returns `{ "status": "restored", "match_kind", "active_slug", "active_playset_name", "enabled_count", "missing_mod_names", "ambiguous_mod_names", "probably_renamed", "link_moves" }`.
3. **`POST /api/saves/resume`:** Body `{ "campaign_dir", "save_filename" }`. Held end-to-end under **one `state._lock` scope** from pre-flight through launch.
   - **Pre-flight checks before any mutation:** HTTP 403 in `read_only` mode; HTTP 409 if `resolve_paradox_status_fn()()["blocked_apply"]` is `True`; HTTP 404 if `game_dir` unset, `stellaris.exe`/`stellaris` missing, or save not found; HTTP 400 on invalid path.
   - **Execution sequence:**
     1. Restore playset (same logic as `POST /api/saves/restore`, keeping the restored `Playset` object).
     2. Apply the **restored `Playset` object** directly to Paradox (`apply_playset_to_paradox`).
     3. Call `resolve_paradox_status_fn()` once more immediately before writing `continue_game.json`; abort with HTTP 409 + explicit partial-state message if Stellaris or Paradox Launcher started in the meantime. Retain the previous `continue_game.json` bytes in memory (no rolling backup file needed for this single small JSON overwritten on every save) and atomically write `<user_dir>/continue_game.json`.
     4. Spawn `subprocess.Popen([str(exe_path), "-continuelastsave"], cwd=str(state.paths.game_dir))` (no extra `exeArgs` unless live testing proves them required). If `Popen` fails, restore the previous `continue_game.json` bytes in memory and report exact partial state.
     5. Best-effort: record `campaigns[campaign_dir]` and `last_applied` in `campaign_records.json` (errors are logged/warned and never turn a successful launch into a 500).
   - **Partial-failure reporting:** Every failure after Step 1 returns an explicit message stating exactly what changed (e.g., `"Playset '<name>' was restored and activated in Codex, but Apply to Paradox failed: <reason>. continue_game.json was not written and Stellaris was not launched."`).
   - Returns restore metadata plus `"launched": true`, `"skipped_unregistered_mods": [...]`.

---

## 5. Part C: Campaign Resume UI (Phase 3)

Works identically in both **Simple** and **Advanced** modes.

- **`TopBar.tsx`:** Add a **`Resume`** button right next to **`Launch Stellaris`** that opens `CampaignResumeModal`.
- **`CampaignResumeModal.tsx`** (`ModalShell`, `max-w-2xl`):
  - Fetches `GET /api/saves/campaigns` on open (loading, error, and empty states).
  - Selectable list of recent campaigns (first pre-selected):
    - Empire name, in-game date, `Continue` pill (`is_continue_target`), `Ironman` pill (`ironman`).
    - Last-played timestamp, game version (amber if `version_mismatch`), match badge (`Playset: <name>`, `Saved order → <target_playset_name>`, or `From save (<N> mods) → <target_playset_name>`), and `diff_vs_current` pill (`Matches current` or `+N / -M / reordered`).
    - Warnings: `probably_renamed` (`"StopSpam 4.5" → "StopSpam 4.6" (probably renamed)`), `missing_mod_names`, and `ambiguous_mod_names`.
  - Footer actions for selected campaign (both buttons disabled while any action is in flight):
    - **`Restore Playset`**: calls `POST /api/saves/restore`, refreshes app state (`refreshAll`), closes modal, shows toast.
    - **`Restore & Launch`**: if the selected campaign has `mod_count === 0`, non-empty `missing_mod_names`, or non-empty `ambiguous_mod_names`, require an explicit confirmation prompt (`window.confirm` or inline confirm step) before proceeding. Calls `POST /api/saves/resume`, refreshes app state (`refreshAll` even on error so any partial playset switch is reflected), closes modal on success, shows toast or inline error banner. Disabled with notice when `paradoxStatus.blocked_apply` is `true`.

---

## 6. Verification & Tests

1. **Simple / Advanced Mode frontend tests (`web/src/__tests__/`):**
   - Default mode & one-time persistence: empty `localStorage` + `patches.length === 0` (with `patchesOk: true`) → Simple (`"simple"` stored); empty `localStorage` + `patches.length > 0` → Advanced (`"advanced"` stored); failed `listPatches` does **not** persist `"simple"`; subsequent reloads/patch edits do not flip the stored mode.
   - Update existing `web/src/__tests__/App.test.tsx` cases that expect Advanced tabs with empty `localStorage` to seed `codex.uiMode = "advanced"` via a shared helper.
   - Unsaved patch discard prompt: dirty `PatchBuilderView` (across entry editor, Add Custom Entry, and New Patch forms) prompts `"You have unsaved changes to this entry. Discard them?"` on both `Advanced → Simple` and normal tab change; cancel keeps edits intact, confirm completes the switch.
   - Simple Mode surface & wording: hides 4 tabs, `Mod Conflicts`/`Vanilla Overrides` pills, `Conflicts` filter (resets to `All`), `+win/-loss` & `replace_path` badges/sections, `CompareSourcePane` conflict badge, `View Mod Conflicts`, and `FixDependenciesModal` `What-If Conflict Delta` (sending `include_whatif=false`); labels `Re-index` as `Refresh mods`; `formatPairOutcomeToast(..., { simpleMode: true })` returns `"X now always loads after Y."` (callers append `warning` only); `IndexingProgressCard` and `state.py` use neutral copy in both modes.
2. **Campaign Resume unit tests (`tests/test_saves.py`):**
   - `.sav` `meta` parsing (with sanitized fixture once captured from real Stellaris 4.6.2), **save without a `mods=` block** (parses as `()` when anchor key present), unparseable `meta` without `date=`/`version=` skipped with warning, oversized `meta` skipped, corrupt zip skipping, newest-per-campaign selection with `(-mtime_epoch, campaign_dir)` tie-break, `limit` clamping, path-traversal rejection, `write_continue_game` JSON format.
   - **Renamed mod with a valid record:** mod renamed `"StopSpam 4.5" → "StopSpam 4.6"` still matches `recorded.mod_names` (and near-miss normalization fallback) and restores by `registry_id`.
   - **Renamed mod in `sav_fallback`:** `normalize_mod_name_for_match` populates `probably_renamed`; ambiguous matches go to `ambiguous_mod_names`.
   - **Pruned snapshot:** drifted playset with no snapshot still restores exact `recorded.enabled_mod_ids` into the `campaign_dir`-keyed campaign playset without falling through to `sav_fallback`.
   - **Campaign playset collision safety & triage:** two campaigns with the same or non-ASCII empire name produce distinct `campaign_dir`-derived slugs and never overwrite a user playset named `"Campaign"`; triage sidecar copied on creation; original active playset remains completely untouched.
   - Pre-overwrite auto-link scan before replacing `last_applied`, authoritative `.sav` drift guard, pruning of deleted `campaign_dir`s, `exact_playset_match` skipping descriptor-less enabled mods, and `diff_vs_current` excluding missing uninstalled mods from `added_count`.
3. **Campaign Resume API tests (`tests/test_saves_api.py`, `tests/test_api.py`):**
   - Route table test updated (`72 → 75` routes and operation IDs).
   - `POST /api/playsets/{slug}/apply` runs stat-filtered auto-link scan outside `state._lock` before overwriting `last_applied`.
   - `GET /api/saves/campaigns` (stateless, no disk writes), `POST /api/saves/restore` (main playset untouched, rollback on error), and `POST /api/saves/resume` (409/404/403 pre-flight blocks, re-check before `continue_game.json`, `continue_game.json` restored on `Popen` failure, partial-failure error detail when Apply fails after restore, best-effort record write, and happy path calling `Popen([exe, "-continuelastsave"])`).
4. **Campaign Resume frontend tests (`web/src/__tests__/CampaignResumeModal.test.tsx`):**
   - Opens from `TopBar` `Resume` button, renders diff pills, `probably renamed` notes, missing-mod/version warnings, confirms before `Restore & Launch` on empty/missing/ambiguous saves, disables buttons while in flight, disabled on `blocked_apply`, and refreshes on partial Apply failure.
5. **Live launch confirmation, docs, & bundle hygiene:**
   - Confirm with one real Stellaris 4.6.2 launch via `stellaris.exe -continuelastsave` (backing up real `continue_game.json` first) that Stellaris loads the save named in `continue_game.json`, and capture a sanitized `meta` fixture for `tests/test_saves.py`.
   - Update `CHANGELOG.md`, `README.md` (including `campaign_records.json` in data-root files), `ARCHITECTURE.md` (adding `saves.py`), and `SECURITY.md` (`continue_game.json`).
   - Rebuild & commit `stellaris_codex/static/`, and pass `pytest`, `ruff check stellaris_codex tests`, `npm test`, `npm run lint`, `npm run build`.
