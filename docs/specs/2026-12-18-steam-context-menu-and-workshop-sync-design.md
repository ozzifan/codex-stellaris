# Steam Workshop Right-Click Context Menu & Descriptor Sync — Design Specification

**Date:** 2026-12-18
**Status:** Revised after design review (pending user approval)
**Parent Project:** Codex: Stellaris (`E:\Projects\Stellaris Codex`)

---

## 1. Intent & Why

Make **Codex: Stellaris** handle Steam Workshop subscriptions end-to-end for indexing, conflict analysis, playset curation, and **Direct Executable** (`stellaris.exe`) launch—without requiring a detour through **Paradox Launcher** just to generate `ugc_<id>.mod` files after subscribing on Steam:

1. **One-click access to Steam Workshop from any playset row:** Users curating a playset in `LoadOrderView` need a right-click (and keyboard-accessible) context menu on mod rows with **Open in Steam** (`steam://url/CommunityFilePage/<id>`) — plus browser fallback, ID copy, and row actions — so they can jump straight to an item's Steam Workshop page to subscribe or unsubscribe, including on `"Not Installed"` rows (such as unsubscribed mods or missing items from an imported Steam Collection).
2. **Automatic & on-demand `ugc_<id>.mod` descriptor synchronization:** `stellaris.exe` loads every mod listed in `<user_dir>/dlc_load.json` (`"enabled_mods": ["mod/ugc_<id>.mod", ...]`) directly from `<user_dir>/mod/ugc_<id>.mod`. Previously, **Codex: Stellaris** relied on Paradox Launcher having already cloned each Workshop folder's `descriptor.mod` into `<user_dir>/mod/ugc_<id>.mod`. Synchronizing `ugc_<id>.mod` descriptors directly inside **Codex: Stellaris** means:
   - Newly subscribed Workshop mods are immediately discoverable, indexable in `WorldIndex`, and playable via **Apply → Launch Stellaris → Direct Executable** (`stellaris.exe`) without opening Paradox Launcher.
   - **Relationship to `launcher-v2.sqlite` and `Launch via Steam`:** `launcher-v2.sqlite`'s 40-column Knex-managed `mods` table has no `UNIQUE(gameRegistryId)` or `UNIQUE(steamId)` constraint and is reconciled by Paradox Launcher's `ModsStorageV0` on launcher boot. **Codex: Stellaris** intentionally does **not** insert synthetic `mods` rows into `launcher-v2.sqlite`. Just like newly deployed `codex_patch_<slug>.mod` mods (`paradox_sync.py:378-393`), a newly synced `mod/ugc_<id>.mod` that Paradox Launcher has never scanned is written immediately to `dlc_load.json` (ready for **Direct Executable** launch) and listed in `skipped_unregistered_mods` so users who launch via **Paradox Launcher / Launch via Steam** (`steam://rungameid/281990`) know to open the launcher once to register new SQLite `mods` rows if they use the launcher UI.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- Provide a viewport-clamped, keyboard-accessible context menu (`ModContextMenu.tsx`) on playset mod rows in `LoadOrderView.tsx` (opened via right-click, a focusable row `⋯` actions button, or `ContextMenu` / `Shift+F10` on a focused row) with **Open in Steam**, **Open in Browser**, **Copy Workshop ID**, **Sync All Workshop Mods**, **Enable / Disable Mod**, **Inspect Mod Details**, **View Mod Conflicts**, **Move to Top**, **Move to Bottom**, **Send to "{Target Section}"** / **Move to Section…**, and **Remove from Playset**.
- Resolve valid numeric Steam Workshop IDs (`^[1-9]\d*$`) from `mod.remote_file_id`, `mod.steam.publishedfileid`, or `registry_id` (`mod/ugc_<id>.mod`) so `"Not Installed"` rows retain working Steam links in the context menu, inline row icon, and `ModInspectorDrawer`.
- Synchronize `<user_dir>/mod/ugc_<id>.mod` descriptors from `paths.workshop_dir` (`steamapps/workshop/content/281990`) automatically on startup and `reindex()` (when process-safe and not read-only) and explicitly via `POST /api/steam/sync-workshop`.
- Support both standard loose Workshop mod folders (`<wid>/descriptor.mod` → `path="..."`, or `archive="..."` when a loose `descriptor.mod` explicitly declares an in-folder archive) and legacy archive Workshop mods (`<wid>/*.zip` or `<wid>/*.bin` containing a top-level `descriptor.mod` → `archive="..."`), while skipping non-mod Workshop tool directories that contain neither.
- Preserve existing valid `ugc_<id>.mod` files untouched on disk—including user hand-edits to `supported_version` or `version`—updating an existing `ugc_<id>.mod` only when its target `path`/`archive` or `remote_file_id` is invalid/missing or the file has `parse_warnings`, and reporting metadata drift non-destructively.
- Prune orphaned `ugc_<id>.mod` descriptors **only** when the item's target is inside `workshop_dir`, its folder is absent from `workshop_dir`, **and** its Workshop ID is confirmed absent from `appworkshop_281990.acf` (`WorkshopItemsInstalled` and `WorkshopItemDetails`), so subscribed mods temporarily missing a folder (e.g. mid-redownload) are never pruned.
- Surface startup and on-demand Workshop sync outcomes in `GET /api/status` (`last_workshop_sync`) and show a UI toast/notice whenever startup auto-sync creates, updates, or prunes descriptors.
- Document startup/sync creation and ACF-verified pruning of `<user_dir>/mod/ugc_<id>.mod` files in `README.md` and `SECURITY.md`, and update the `Apply to Paradox` `skipped_unregistered_mods` toast so it accurately covers both unregistered local patches and newly synced Workshop mods (`Direct Executable` vs Paradox Launcher).
- Provide a lightweight **Add Mod** picker in `LoadOrderView.tsx` so newly subscribed and synced Workshop mods (or local mods not yet in the active playset) can be added directly into the playset load order.

### Non-Goals
- Inserting synthetic rows into `launcher-v2.sqlite`'s `mods` table (owned by Paradox Launcher's `ModsStorageV0` without unique constraints on `gameRegistryId`/`steamId`).
- Calling Steamworks SDK / authenticated Steam Web API endpoints to subscribe or unsubscribe programmatically; the user clicks Subscribe / Unsubscribe in their own Steam client window opened via `steam://url/CommunityFilePage/<id>`.
- Automatically mutating `playsets/<slug>.json` when a Workshop mod is subscribed or unsubscribed on disk:
  - Unsubscribing prunes `<user_dir>/mod/ugc_<id>.mod`, causing existing playset rows to show **"Not Installed"** (preserving load-order slot and section placement until the user either re-subscribes or chooses **Remove from Playset**).
  - Newly subscribed mods appear immediately in the indexed mod catalog and `LoadOrderView`'s **Add Mod** picker (or light up existing `"Not Installed"` rows in place).

### Anti-Goals & Hard Constraints
- **Zero user credentials:** Never prompt for, store, or transmit Steam API keys, OAuth tokens, or user credentials.
- **Never mass-prune on unmounted drives or missing ACF:** If `paths.workshop_dir` is `None`/missing, or if `paths.appworkshop_acf` is `None`/missing/unparseable, orphan pruning must be skipped completely (**zero** `ugc_*.mod` deletions).
- **Never overwrite hand-edited `ugc_<id>.mod` metadata:** Never rewrite an existing warning-free `ugc_<id>.mod` whose target `path`/`archive` and `remote_file_id` already match the Workshop item on disk.
- **Never touch non-Workshop or external descriptors:** Never modify or delete local `.mod` files, `codex_patch_*.mod` descriptors, or any `ugc_<id>.mod` whose target `path`/`archive` is `None` or resolves outside `workshop_dir`.
- **Respect process & read-only guards:** Never write or delete files under `<user_dir>/mod/` when `state.read_only` is `True` or when `stellaris.exe` / Paradox Launcher is running (`paradox_status["blocked_apply"] == True`).
- **Strict sandbox/test path isolation without breaking `--user-dir`:** When **both** `game_dir` and `user_dir` are explicitly overridden (e.g., `discover_paths(game_dir=tmp_game, user_dir=tmp_user)` in sandboxes or `pytest`) and `<resolved_game>/../../workshop/content/281990` does not exist, do not inherit the host OS Steam Workshop path; when **only** `user_dir` is overridden (e.g. a Steam user with custom `--user-dir` / `userdir.txt`), preserve host Steam discovery for `game_dir` and `workshop_dir`.

---

## 3. Approaches Considered

1. **Approach 1 — Auto-sync on startup & Re-index (when process-safe) + explicit `Sync Workshop` action + Playset Right-Click Context Menu *(Selected)*:**
   - *How it works:* `CodexState` runs idempotent `sync_workshop_descriptors` before `discover_descriptors` on startup and `reindex()` whenever `!read_only` and `!blocked_apply` (degrading to a non-fatal warning when Stellaris/Launcher is running and surfacing any changes via `status.last_workshop_sync`), paired with `POST /api/steam/sync-workshop` (**Sync Workshop** toolbar button & **Sync All Workshop Mods** row menu action) that syncs `ugc_*.mod`, re-indexes if descriptors changed, and refreshes Steam metadata.
   - *Trade-off:* Requires ACF-verified orphan pruning, hand-edit preservation, startup change reporting in `/api/status`, and `(game_dir + user_dir)` sandbox isolation in `discover_paths`, in exchange for zero-friction startup/reindex discovery plus one-click live refresh while Codex stays open.
2. **Approach 2 — Explicit `Sync Workshop` button only (no startup/reindex auto-sync):**
   - *How it works:* `ugc_*.mod` files are written/pruned only when the user clicks **Sync Workshop**.
   - *Trade-off:* Avoids startup filesystem writes, but subscribing in Steam before launching Codex (or clicking TopBar **Re-index**) silently misses new subscriptions in conflict analysis, playsets, and Direct Executable launch until the user remembers a separate button. Rejected by user in favor of Approach 1.
3. **Dropped Alternative — In-memory Workshop discovery without writing `<user_dir>/mod/ugc_<id>.mod`:**
   - *Why dropped:* `stellaris.exe` (via **Direct Executable** launch) reads `<user_dir>/dlc_load.json` (`"enabled_mods": ["mod/ugc_<id>.mod"]`) directly from `<user_dir>/mod/`. Without physical `ugc_<id>.mod` files on disk, `stellaris.exe` cannot load newly subscribed Workshop mods.

---

## 4. Detailed Architecture & Design

### 4.1 Path Discovery Isolation (`stellaris_codex/env.py`)

Update `discover_paths` so `workshop_dir` and `appworkshop_acf` resolution preserves single-path overrides while isolating synthetic `(game_dir, user_dir)` sandboxes:
1. **Explicit `workshop_dir`** (CLI `--workshop-dir`, `STELLARIS_WORKSHOP`, or `config.json["workshop_dir"]`): always wins.
2. **Sibling Steam library derivation when `game_dir` is explicit:** If `workshop_dir` was not explicitly provided and `game_dir` was explicitly provided, check `<resolved_game>/../../workshop/content/281990` (standard `<steamlib>/steamapps/common/Stellaris` layout). If that directory exists, use it as `resolved_ws`.
3. **Host OS Steam auto-discovery fallback:** Fall back to `_discover_steam_paths()`'s `steam_ws` (and `steam_acf`) **unless both `game_dir` and `user_dir` were explicitly overridden** (and step 2 found no sibling `workshop/content/281990`).
   - User passing only `--user-dir` / `STELLARIS_USER` / `config["user_dir"]`: `game_dir` is not explicit → host Steam discovery still supplies `game_dir`, `workshop_dir`, and `appworkshop_acf`.
   - User passing both `--game-dir` (inside a Steam library) and `--user-dir`: step 2 derives sibling `workshop_dir` and `resolved_ws.parent.parent / "appworkshop_281990.acf"`.
   - Sandbox or test passing `discover_paths(game_dir=tmp_game, user_dir=tmp_user)` without `workshop_dir`: both `game_dir` and `user_dir` are explicit and no sibling Workshop dir exists → `workshop_dir = None` and `appworkshop_acf = None`.

### 4.2 Workshop Descriptor Synchronizer (`stellaris_codex/formats/workshop_sync.py`)

Add a pure filesystem module exposing:

```python
@dataclass
class WorkshopSyncResult:
    created: list[str] = field(default_factory=list)         # sorted registry_ids ("mod/ugc_<id>.mod")
    updated: list[str] = field(default_factory=list)         # sorted registry_ids
    pruned: list[str] = field(default_factory=list)          # sorted registry_ids
    unchanged_count: int = 0
    metadata_drift: list[str] = field(default_factory=list)  # sorted registry_ids preserved despite metadata diff
    skipped_non_mods: list[str] = field(default_factory=list)  # sorted Workshop IDs
    warnings: list[str] = field(default_factory=list)
    synced_at: str | None = None                             # UTC ISO-8601 timestamp when sync ran

def sync_workshop_descriptors(
    user_dir: Path,
    workshop_dir: Path,
    *,
    appworkshop_acf: Path | None = None,
) -> WorkshopSyncResult: ...
```

#### Discovery & Classification Rules
- **Precondition guard:** If `not user_dir.is_dir()` or `not workshop_dir.is_dir()`, return an empty `WorkshopSyncResult()` without touching disk.
- Scan sorted entries in `workshop_dir` whose directory name matches `^[1-9]\d*\Z` and `entry.is_dir()` (ignoring temporary Steam download folders or non-numeric entries).
- For each numeric `<wid>` directory (`wid_dir`):
  1. **Loose `descriptor.mod` present (`(wid_dir / "descriptor.mod").is_file()`):**
     - Parse metadata (`name`, `version`, `supported_version`, `picture`, `tags`, `dependencies`, `replace_path`, and raw/resolved `archive`) via `descriptor.py`, passing `user_dir=wid_dir` so any relative `archive="..."` declared inside `descriptor.mod` resolves relative to `wid_dir` (ignoring any inner `path` or `remote_file_id`).
     - If `descriptor.mod` declared `archive`: verify the resolved archive path stays inside `wid_dir.resolve()` (`is_relative_to`) and `is_file()`. If valid, target is `archive = resolved_archive` (`path = None`); if escaping `wid_dir` or missing on disk, append a warning to `warnings` and skip `<wid>` (do not write a broken `ugc_<wid>.mod`).
     - Otherwise (`archive` not declared in `descriptor.mod`): target is `path = wid_dir.resolve()` (`archive = None`).
  2. **Legacy archive mod (no loose `descriptor.mod`):**
     - Inspect sorted top-level `*.zip` and `*.bin` files in `wid_dir`. Open each candidate with `zipfile.ZipFile` (catching `(zipfile.BadZipFile, OSError)` into `warnings`). Select the first archive containing a top-level entry whose normalized POSIX path case-insensitively equals `"descriptor.mod"` (with uncompressed size `<= 1_048_576` bytes), decode UTF-8 (`utf-8-sig` with replacement warning fallback matching `parse_descriptor_file`), and parse metadata. Target is `archive = archive_file.resolve()` (`path = None`).
  3. **Non-mod Workshop directory:**
     - If neither (1) nor (2) matches (e.g., external tool folders like `3709855159` Celestial Toolbox), record `wid` in `skipped_non_mods` and do **not** generate `ugc_<wid>.mod`.

#### Canonical Serialization & Hand-Edit-Safe Idempotency
- Fallback `name`: if `descriptor.mod` omitted `name`, use `f"Workshop Mod {wid}"`.
- Escape text values (`name`, `version`, `supported_version`, `picture`, `remote_file_id`, `tags`, `dependencies`) with `\` → `\\` and `"` → `\"` (matching `_read_escaped_string` in `stellaris_codex/formats/descriptor.py`).
- Format literal path keys (`path`, `archive`, `replace_path`) using forward slashes (`target.as_posix()`) without backslash doubling (matching `_LITERAL_PATH_KEYS` in `descriptor.py`), and always emit `remote_file_id="<wid>"`.
- **Hand-edit-safe target comparison (when `<user_dir>/mod/ugc_<wid>.mod` already exists):**
  - Parse the existing file with `parse_descriptor_file(ugc_path, user_dir=user_dir)`.
  - Check **pointer validity**:
    - `existing.parse_warnings` is empty,
    - `existing.remote_file_id == wid`, and
    - For directory mods: `existing.archive is None`, `existing.path is not None`, and `os.path.normcase(str(existing.path.resolve())) == os.path.normcase(str(desired_path))`; for archive mods: `existing.path is None`, `existing.archive is not None`, and `os.path.normcase(str(existing.archive.resolve())) == os.path.normcase(str(desired_archive))`.
  - If **pointer validity** holds: **do not rewrite `ugc_<wid>.mod`** (`unchanged_count += 1`, preserving `mtime` and any user hand-edits such as `supported_version` overrides). If any metadata field (`name`, `version`, `supported_version`, `picture`, `tags`, `dependencies`, `replace_path`) differs from the Workshop `descriptor.mod`, record `f"mod/ugc_{wid}.mod"` in `metadata_drift` without touching the file.
  - Only rewrite (`updated`) an existing `ugc_<wid>.mod` when pointer validity fails (e.g., parse warnings, missing/moved target path or archive-vs-directory transition, or wrong/missing `remote_file_id` on a descriptor targeting `workshop_dir`).
- **Atomic write:** When creating (`created`) or repairing (`updated`) `ugc_<wid>.mod`, create `<user_dir>/mod` (`mkdir(parents=True, exist_ok=True)`) if absent, write UTF-8 text to `<user_dir>/mod/.ugc_<wid>.mod.<uuid>.tmp`, and atomically `os.replace` onto `<user_dir>/mod/ugc_<wid>.mod`.

#### ACF-Verified Orphan Pruning
- Load known subscribed/tracked Workshop IDs from `appworkshop_acf`:
  - `appworkshop_acf` must be provided, exist on disk (`is_file()`), and parse via `parse_vdf` with a valid dict `AppWorkshop` root.
  - Collect `acf_known_ids = set(WorkshopItemsInstalled.keys()) | set(WorkshopItemDetails.keys())` (plus keys of `NeedsDownload` / `NeedsUpdate` if dict).
  - If `appworkshop_acf` is `None`, missing, or fails VDF parsing, **skip orphan pruning completely** (append an informational warning if `appworkshop_acf` was configured as a file path that failed to parse) so Codex never guesses unsubscription solely from a missing folder.
- When `acf_known_ids` is available and `<user_dir>/mod` exists:
  - Scan `<user_dir>/mod` for files matching `^ugc_([1-9]\d*)\.mod\Z`. Never touch non-matching `.mod` files (local mods, `codex_patch_*.mod`).
  - For any `ugc_<wid>.mod` whose `<wid>` is **not** among the valid Workshop mods discovered on disk in `workshop_dir`:
    - Parse `ugc_<wid>.mod` via `parse_descriptor_file(ugc_file, user_dir=user_dir)`.
    - Compute `target = existing.archive or existing.path`.
    - **Prune (`unlink`) if and only if ALL three conditions hold:**
      1. `target is not None` and `target` resolves **inside** `workshop_dir.resolve()` (case-normalized path containment; descriptors pointing outside `workshop_dir` or lacking a target are never deleted),
      2. `<wid>` has no valid mod folder/archive on disk under `workshop_dir`, **AND**
      3. `<wid> not in acf_known_ids` (confirming Steam actually unsubscribed the item rather than awaiting download).

### 4.3 Application State & REST API (`state.py`, `schemas.py`, `routers/playsets.py`)

1. **`CodexState` automatic sync hook & `/api/status` exposure (`stellaris_codex/api/state.py`, `stellaris_codex/api/schemas.py`):**
   - Store `self.last_workshop_sync: WorkshopSyncResult | None = None` and `self.workshop_sync_warnings: list[str] = []`.
   - Expose `last_workshop_sync: WorkshopSyncSummary | None = None` on `StatusResponse` (`GET /api/status` and `CodexState.status_payload()`).
   - Add `_maybe_sync_workshop_descriptors() -> WorkshopSyncResult | None`:
     - Returns `None` immediately when `self.read_only` is `True`, `self.paths.user_dir` is missing/not a dir, or `self.paths.workshop_dir` is missing/not a dir.
     - Calls `resolve_paradox_status_fn()()`; if `blocked_apply` is `True`, skips disk mutation, sets `self.workshop_sync_warnings = ["Skipped Steam Workshop descriptor sync because Stellaris or Paradox Launcher is running."]`, and returns `None`.
     - Otherwise runs `sync_workshop_descriptors(self.paths.user_dir, self.paths.workshop_dir, appworkshop_acf=self.paths.appworkshop_acf)`, updates `self.last_workshop_sync = result`, sets `self.workshop_sync_warnings = list(result.warnings)`, and returns `result`.
   - **Exact ordering in `__init__` and `_reindex_unlocked`:**
     - In `CodexState.__init__`: call `self._maybe_sync_workshop_descriptors()` once before `self._refresh_descriptors()`, `self._load_acf_times()`, and `self._init_active_playset()`. When `defer_index=False`, pass `sync_workshop=False` into the immediate `self.reindex(..., sync_workshop=False)` call so startup does not run sync twice back-to-back.
     - In `_reindex_unlocked(..., sync_workshop: bool = True)`: if `sync_workshop` is `True`, call `self._maybe_sync_workshop_descriptors()` **before** `self._refresh_descriptors()`, and initialize `self.manifest_warnings = list(self.workshop_sync_warnings)` (at `state.py:420`, **after** `_refresh_descriptors()` and `_load_acf_times()`, so sync warnings are never wiped by `self.manifest_warnings = []`!).

2. **`POST /api/steam/sync-workshop` (`stellaris_codex/api/routers/playsets.py`, `stellaris_codex/api/schemas.py`):**
   - Guard order:
     - `state.read_only` → `HTTP 403` (`"Workshop sync is disabled in read-only mode."`; defensive guard for injected read-only states, as CLI `--check`/`--validate` do not start HTTP serving)
     - `state.is_indexing()` → `HTTP 409` (`"Indexing already in progress"`)
     - `state.paths.user_dir is None or not state.paths.user_dir.is_dir()` → `HTTP 400` (`"Stellaris user_dir is not configured."`)
     - `state.paths.workshop_dir is None or not state.paths.workshop_dir.is_dir()` → `HTTP 400` (`"Stellaris workshop_dir is not configured or not found on disk."`)
     - `resolve_paradox_status_fn()().get("blocked_apply")` → `HTTP 409` (`"Cannot sync Workshop descriptors while Stellaris or Paradox Launcher is running."`)
   - Under `state._lock`:
     1. Run `sync_res = sync_workshop_descriptors(state.paths.user_dir, state.paths.workshop_dir, appworkshop_acf=state.paths.appworkshop_acf)` and save `state.last_workshop_sync = sync_res` and `state.workshop_sync_warnings = list(sync_res.warnings)`.
     2. Determine `changed = bool(sync_res.created or sync_res.updated or sync_res.pruned)`.
     3. If `changed`: call `state._reindex_unlocked(full=False, report_progress=True, log_stderr=False, sync_workshop=False)` so descriptors, ACF timestamps, `manifest_warnings`, and `WorldIndex` update immediately. Else: call `state._load_acf_times()` so stale-download badges still refresh without paying for an unnecessary VFS re-resolve.
     4. Collect `workshop_ids = [d.remote_file_id for d in state.descriptors if d.remote_file_id]`.
   - Outside `state._lock` (matching `POST /api/steam/refresh` so network I/O does not hold `state._lock`), call `refreshed = state.steam_client.fetch_published_file_details(workshop_ids)` (`SteamWorkshopClient` already degrades network errors into `last_warnings` without raising), then re-acquire `state._lock` to call `state.invalidate_candidates()`.
   - Return typed `SyncWorkshopResponse`:
     ```python
     class SyncWorkshopResponse(BaseModel):
         created: list[str]
         updated: list[str]
         pruned: list[str]
         unchanged_count: int
         metadata_drift: list[str]
         skipped_non_mods: list[str]
         reindexed: bool
         refreshed_steam_count: int
         synced_at: str | None = None
         warnings: list[str]
     ```
   - Keep existing `POST /api/steam/refresh` intact for metadata-only refreshes (e.g. `ValidateView` or when Stellaris is running).

### 4.4 Frontend Right-Click Context Menu & Workshop Controls (`web/src/`)

1. **Steam Workshop ID & URL Helper (`web/src/utils/steamUrl.ts`):**
   - `resolveSteamWorkshopId(registryId: string | null | undefined, mod?: Pick<ModSummary, "remote_file_id" | "steam"> | null): string | null`:
     - Validates positive numeric IDs against `/^[1-9]\d*$/`.
     - Precedence: `mod?.remote_file_id` → `mod?.steam?.publishedfileid` → `/^(?:mod\/)?ugc_([1-9]\d*)\.mod$/i` match on `registryId`.
     - Returns `null` on local mods, `codex_patch_*` mods, `"0"`, or any non-numeric input.
   - `steamClientWorkshopUrl(workshopId: string): string` → `steam://url/CommunityFilePage/${workshopId}`.
   - `steamWebWorkshopUrl(workshopId: string): string` → `https://steamcommunity.com/sharedfiles/filedetails/?id=${workshopId}`.

2. **Playset Row Context Menu (`web/src/components/ModContextMenu.tsx`):**
   - Opened on any mod row in `LoadOrderView.tsx` via:
     1. Right-click (`onContextMenu`, `e.preventDefault()`, anchored at `{ x: e.clientX, y: e.clientY }`),
     2. Keyboard `ContextMenu` or `Shift+F10` on a focused mod row (`tabIndex={0}` on the row container, anchored to the row's bounding rect), or
     3. Clicking a compact focusable `⋯` ("Mod actions") button (`aria-haspopup="menu"`, `aria-expanded`) at the right end of each mod row (anchored to the button's bounding rect).
   - Viewport-clamped (`8px` margin from `window.innerWidth` / `window.innerHeight`), `role="menu"`, keyboard navigable (`ArrowDown`, `ArrowUp`, `Home`, `End`, `Escape`), restoring focus on close, and dismissed on outside `pointerdown`, `Escape`, window `resize`, or `scroll`.
   - Menu items:
     - **Open in Steam** (`steam://url/CommunityFilePage/<id>`; disabled when `workshopId === null`)
     - **Open in Browser** (`https://steamcommunity.com/sharedfiles/filedetails/?id=<id>`, `target="_blank" rel="noopener noreferrer"`; disabled when `workshopId === null`)
     - **Copy Workshop ID** (writes `workshopId` to clipboard and triggers toast/feedback; disabled when `workshopId === null`)
     - **Sync All Workshop Mods** (invokes `onSyncWorkshop`; disabled when `!onSyncWorkshop || busyAction !== null || blockedApply`)
     - Divider
     - **Enable Mod** / **Disable Mod**
     - **Inspect Mod Details** (`onInspectMod(regId)`)
     - **View Mod Conflicts** (`onViewConflicts(regId)`; disabled when `!mod || !onViewConflicts`)
     - Divider
     - **Move to Top** (disabled when `index === 0`)
     - **Move to Bottom** (disabled when `index === items.length - 1`)
     - **Send to "{targetSep.title}"** (rendered only when `separators.length > 0 && targetSep !== null`, moving directly to the bottom of `targetSep`)
     - **Move to Section…** (rendered when `separators.length > 0`, opening the row's inline section `<select>` picker)
     - Divider
     - **Remove from Playset** (removes item at `index` via `onUpdateItems`; reversible via **Undo / Toggle Last** thanks to automatic pre-edit snapshots)

3. **`LoadOrderView.tsx`, `ModInspectorDrawer.tsx`, `App.tsx`, and Docs Updates:**
   - **New optional `LoadOrderViewProps`:** `onViewConflicts?: (registryId: string) => void`, `onSyncWorkshop?: () => Promise<void>`, and `paradoxStatus?: ParadoxStatus | null` (optional so existing component tests remain backward-compatible; wired in `App.tsx`).
   - **Inline row Steam link & `ModInspectorDrawer`:** Use `resolveSteamWorkshopId(regId, mod)` in `LoadOrderView.tsx` and `ModInspectorDrawer.tsx` so `"Not Installed"` Workshop rows (`!mod`, `regId = "mod/ugc_<id>.mod"`) still display working **Open in Steam** / **Open in Browser** links.
   - **Startup auto-sync notice & `Apply to Paradox` toast (`App.tsx`):**
     - When `status.last_workshop_sync` arrives on initial load with `created.length + updated.length + pruned.length > 0` (deduplicated by `synced_at`), display a toast summarizing the startup descriptor sync (e.g., `"Startup Workshop sync: +1 new descriptor, 1 unsubscribed descriptor pruned."`).
     - Update `handleApplyToParadox`'s `skipped_unregistered_mods` toast wording in `App.tsx:380-385` so it accurately describes both newly synced Workshop mods and local patch mods (`"Ready for Direct Executable launch via dlc_load.json. Unregistered in launcher SQLite (...): if launching via Paradox Launcher / Steam, open Paradox Launcher once to register, close it, then click Apply again."`).
   - **Toolbar `Sync Workshop` button (`LoadOrderView.tsx` & `App.tsx`):** Add **Sync Workshop** (`busyAction === "sync-workshop"`, disabled when `busyAction !== null` or `paradoxStatus?.blocked_apply`, with tooltip explaining when Stellaris/Launcher blocks disk sync). Toast summarizes changes clearly (e.g., `"Synced Workshop: +1 new, 1 pruned (262 unchanged)."` or `"Workshop up to date (263 mods)."`).
   - **Inline `Add Mod` bar (`LoadOrderView.tsx`):** Add an **Add Mod** toggle button beside **Add Separator** (disabled when `!playset || busyAction !== null` or when all installed `mods` are already present in `playset.items`, showing badge count of available installed mods not in the playset). Opening it reveals an inline searchable `<select>` / filter picker + **Add to Playset** button that inserts the chosen mod (enabled by default) at the bottom of the target separator if `targetSep` is active, otherwise immediately before any trailing `mod/codex_patch_*.mod` items at the bottom of the playset.
   - **Documentation (`README.md` & `SECURITY.md`):** Document automatic startup/reindex and manual `ugc_<id>.mod` Workshop descriptor creation and ACF-verified orphan pruning in `<user_dir>/mod/`, plus the Direct Executable vs Paradox Launcher SQLite registration distinction.

---

## 5. What Is Left to the Builder

- Exact file structure / helper split between `stellaris_codex/formats/descriptor.py` and `stellaris_codex/formats/workshop_sync.py` (keep each module focused and concise).
- Exact Lucide icons and Tailwind spacing inside `ModContextMenu.tsx` and the inline **Add Mod** bar, matching `LoadOrderView.tsx`'s dark-slate (`slate-900` / `cyan-400` / `rose-400`) palette.
- Clipboard fallback behavior in `Copy Workshop ID` when `navigator.clipboard` is unavailable in test/non-secure environments (graceful error/no-crash).

---

## 6. Verification Criteria

- **Unit tests (`tests/test_workshop_sync.py` & `tests/test_env.py`):**
  - Loose `descriptor.mod` creation (`path=`), loose `descriptor.mod` declaring an in-folder `archive=` (valid in-folder archive vs path-traversal/missing rejection with warning), legacy `.zip` and `.bin` archive `descriptor.mod` creation, missing `<user_dir>/mod` directory auto-creation, and non-mod tool directory skipping (`skipped_non_mods`).
  - Special characters (`\"`, `\\`) in `name` / `tags` / `dependencies` and `replace_path` round-tripping through `parse_descriptor_file` with zero `parse_warnings`.
  - Hand-edit-safe idempotency: existing Paradox-formatted or user-edited `ugc_<id>.mod` (different key order, drive-letter case, or custom `supported_version` / `version`) with valid target pointer is **not** rewritten (`mtime` and custom `supported_version` preserved, `unchanged_count == 1`, `metadata_drift` populated), whereas a broken target pointer or `parse_warnings` file is repaired (`updated`).
  - ACF-verified orphan pruning:
    - Removes `ugc_<id>.mod` pointing inside `workshop_dir` when `<workshop_dir>/<id>` is deleted **and** `<id>` is absent from `appworkshop_281990.acf`.
    - **Preserves** `ugc_<id>.mod` when `<workshop_dir>/<id>` is temporarily missing on disk but `<id>` is still present in `appworkshop_281990.acf` (`WorkshopItemsInstalled` or `WorkshopItemDetails`).
    - **Preserves** local `.mod`, `codex_patch_*.mod`, and any `ugc_<id>.mod` pointing outside `workshop_dir`.
    - Performs **zero** deletions when `workshop_dir` or `appworkshop_acf` is missing/unreadable.
  - `discover_paths` isolation: explicit `(game_dir, user_dir)` pair without `workshop_dir` (and no sibling Steam `workshop/content/281990` next to `game_dir`) yields `workshop_dir=None`, while explicit `user_dir` **alone** still discovers host Steam `game_dir` and `workshop_dir`, and explicit Steam `game_dir` derives sibling `workshop/content/281990`.
- **API & State tests (`tests/test_api.py` & `tests/test_openapi_schema.py`):**
  - Startup and `POST /api/reindex` auto-sync new Workshop mods when `!blocked_apply`, expose `last_workshop_sync` in `GET /api/status`, and preserve Workshop sync warnings in `manifest_warnings` across `_reindex_unlocked`'s warning-list reset when `blocked_apply=True` or an archive is corrupt.
  - `POST /api/steam/sync-workshop` returns `409` when `blocked_apply=True` or indexing is active, `403` when `state.read_only=True`, `400` when `workshop_dir` is missing, and `200` (`SyncWorkshopResponse` OpenAPI schema) creating/updating/pruning `ugc_*.mod`, conditionally re-indexing, and still succeeding (`200` with warnings) when Steam HTTP metadata fetch fails after disk sync succeeds.
- **Frontend tests (`web/src/__tests__/`):**
  - `steamUrl.test.ts`: `resolveSteamWorkshopId` precedence, `"Not Installed"` `mod/ugc_<id>.mod` fallback, local/`codex_patch_*` `null` return, and malformed/injection rejection.
  - `ModContextMenu` & `LoadOrderView` tests: right-click and row `⋯` / keyboard `ContextMenu` trigger open menu on installed and `"Not Installed"` Workshop rows (with active `steam://` and `https://` links) vs local rows (Steam items disabled), `Escape` / outside pointerdown closes menu, **Remove from Playset** removes the row via `onUpdateItems`, **Add Mod** inserts an installed mod not yet in the playset (before trailing `codex_patch_*`), startup `last_workshop_sync` change toast renders once, and **Sync Workshop** calls `api.syncWorkshop()` and disables while `blocked_apply` is `true`.
- **Zero live directory mutations:** All tests operate strictly on `tmp_path` fixtures.
