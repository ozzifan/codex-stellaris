# Steam Workshop Right-Click Context Menu & Descriptor Sync — Design Specification

**Date:** 2026-12-18
**Status:** Draft (pending user approval)
**Parent Project:** Codex: Stellaris (`E:\Projects\Stellaris Codex`)

---

## 1. Intent & Why

Make **Codex: Stellaris** handle Steam Workshop mods end-to-end without requiring the user to open **Paradox Launcher** after subscribing or unsubscribing on Steam:

1. **One-click right-click access to Steam Workshop from any playset row:** Users curating a playset in `LoadOrderView` need a right-click context menu on mod rows with **Open in Steam** (`steam://url/CommunityFilePage/<id>`) — plus browser fallback, ID copy, and row actions — so they can jump straight to an item's Steam Workshop page to subscribe or unsubscribe, including on `"Not Installed"` rows (such as unsubscribed mods or missing items from an imported Steam Collection).
2. **Automatic & on-demand `ugc_<id>.mod` descriptor synchronization:** Unlike BG3, `stellaris.exe` natively mounts every mod listed in `<user_dir>/dlc_load.json`, which references relative paths (`"mod/ugc_<id>.mod"`). Today, Paradox Launcher is the component that scans `steamapps/workshop/content/281990/<id>` and writes `<user_dir>/mod/ugc_<id>.mod` descriptors (and prunes orphaned `ugc_<id>.mod` files after unsubscribe). Synchronizing `ugc_<id>.mod` descriptors directly inside **Codex: Stellaris** closes the last gap where Paradox Launcher was still required.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- Provide a viewport-clamped, keyboard-accessible right-click context menu (`ModContextMenu.tsx`) on playset mod rows in `LoadOrderView.tsx` with **Open in Steam**, **Open in Browser**, **Copy Workshop ID**, **Sync Workshop**, **Enable / Disable Mod**, **Inspect Mod Details**, **View Mod Conflicts**, **Move to Top / Move to Bottom / Move to Section**, and **Remove from Playset**.
- Resolve valid numeric Steam Workshop IDs (`^[1-9]\d*$`) from `mod.remote_file_id`, `mod.steam.publishedfileid`, or `registry_id` (`mod/ugc_<id>.mod`) so `"Not Installed"` rows retain working Steam links in the context menu, inline row icon, and `ModInspectorDrawer`.
- Synchronize `<user_dir>/mod/ugc_<id>.mod` descriptors from `paths.workshop_dir` (`steamapps/workshop/content/281990`) automatically on startup and `reindex()` (when process-safe and not read-only) and explicitly via `POST /api/steam/sync-workshop` (**Sync Workshop**).
- Support both standard loose Workshop mod folders (`<wid>/descriptor.mod` → `path="..."`) and legacy archive Workshop mods (`<wid>/*.zip` or `<wid>/*.bin` containing a top-level `descriptor.mod` → `archive="..."`), while skipping non-mod Workshop tool directories that contain neither.
- Preserve existing unchanged `ugc_<id>.mod` files untouched on disk (semantic comparison rather than blind rewrites) and safely prune orphaned `ugc_<id>.mod` descriptors when unsubscribed.
- Provide a lightweight **Add Mod** picker in `LoadOrderView.tsx` so newly subscribed and synced Workshop mods (or local mods not yet in the active playset) can be added directly into the playset load order.

### Non-Goals
- Calling Steamworks SDK / authenticated Steam Web API endpoints to subscribe or unsubscribe programmatically; the user clicks Subscribe / Unsubscribe in their own Steam client window opened via `steam://url/CommunityFilePage/<id>`.
- Automatically mutating `playsets/<slug>.json` when a Workshop mod is subscribed or unsubscribed on disk:
  - Unsubscribing prunes `<user_dir>/mod/ugc_<id>.mod`, causing existing playset rows to show **"Not Installed"** (preserving load-order slot and section placement until the user either re-subscribes or chooses **Remove from Playset**).
  - Newly subscribed mods appear immediately in the indexed mod catalog and `LoadOrderView`'s **Add Mod** picker (or light up existing `"Not Installed"` rows in place).

### Anti-Goals & Hard Constraints
- **Zero user credentials:** Never prompt for, store, or transmit Steam API keys, OAuth tokens, or user credentials.
- **Never mass-prune on unmounted drives:** If `paths.workshop_dir` is `None` or does not exist as a readable directory on disk (e.g., an external Steam library drive is temporarily disconnected), Workshop sync must be a complete no-op and **never** prune existing `ugc_*.mod` files.
- **Never touch non-Workshop or external descriptors:** Never modify or delete local `.mod` files, `codex_patch_*.mod` descriptors, or any `ugc_<id>.mod` whose target `path`/`archive` resolves to an existing location outside `workshop_dir`.
- **Respect process & read-only guards:** Never write or delete files under `<user_dir>/mod/` when `state.read_only` is `True` or when `stellaris.exe` / Paradox Launcher is running (`paradox_status["blocked_apply"] == True`).
- **Strict sandbox/test path isolation:** Never allow `discover_paths(game_dir=..., user_dir=...)` with an explicitly overridden custom/sandbox `user_dir` (and no sibling `workshop/content/281990`) to inherit the host machine's live Steam Workshop path from the OS registry.

---

## 3. Approaches Considered

1. **Approach 1 — Auto-sync on startup & Re-index (when process-safe) + explicit `Sync Workshop` action + Playset Right-Click Context Menu *(Selected)*:**
   - *How it works:* `CodexState` runs idempotent `sync_workshop_descriptors` before `discover_descriptors` on startup and `reindex()` whenever `!read_only` and `!blocked_apply` (degrading to a non-fatal warning when Stellaris/Launcher is running), paired with an explicit `POST /api/steam/sync-workshop` endpoint (**Sync Workshop** button & context-menu item) that syncs `ugc_*.mod`, re-indexes if descriptors changed, and refreshes Steam metadata.
   - *Trade-off:* Slightly tighter path-isolation requirements in `discover_paths` so sandboxed `user_dir` overrides never pull in the host OS Workshop folder, in exchange for zero-friction startup/reindex discovery plus one-click live refresh while Codex stays open.
2. **Approach 2 — Explicit `Sync Workshop` button only (no startup/reindex auto-sync):**
   - *How it works:* `ugc_*.mod` files are written/pruned only when the user clicks **Sync Workshop**.
   - *Trade-off:* Simpler startup path, but subscribing in Steam before launching Codex (or clicking TopBar **Re-index**) silently misses new subscriptions until the user remembers a separate button. Rejected by user in favor of Approach 1.
3. **Dropped Alternative — In-memory Workshop discovery without writing `<user_dir>/mod/ugc_<id>.mod`:**
   - *Why dropped:* `stellaris.exe` reads `<user_dir>/dlc_load.json` (`"enabled_mods": ["mod/ugc_<id>.mod"]`) directly from `<user_dir>/mod/`. Without physical `ugc_<id>.mod` files on disk, `stellaris.exe` cannot load newly subscribed Workshop mods unless Paradox Launcher is opened first, defeating the goal.

---

## 4. Detailed Architecture & Design

### 4.1 Path Discovery Isolation (`stellaris_codex/env.py`)

Update `discover_paths` so `workshop_dir` resolution follows strict isolation when `user_dir` is overridden:
1. **Explicit `workshop_dir`** (CLI `--workshop-dir`, `STELLARIS_WORKSHOP`, or `config.json["workshop_dir"]`): always wins.
2. **Sibling Steam library derivation when `game_dir` is explicit:** If `workshop_dir` was not explicitly provided and `game_dir` was explicitly provided, check `<resolved_game>/../../workshop/content/281990` (standard `<steamlib>/steamapps/common/Stellaris` layout). If that directory exists, use it as `resolved_ws`.
3. **Host OS Steam auto-discovery fallback:** Only fall back to `_discover_steam_paths()`'s `steam_ws` (and `steam_acf`) when `user_dir` was **not** explicitly overridden. When `user_dir` is explicitly overridden (e.g., `discover_paths(game_dir=tmp_game, user_dir=tmp_user)` in sandboxes or `pytest`) and neither (1) nor (2) produced a `workshop_dir`, set `workshop_dir = None` and `appworkshop_acf = None`.

### 4.2 Workshop Descriptor Synchronizer (`stellaris_codex/formats/workshop_sync.py`)

Add a pure filesystem module exposing:

```python
@dataclass
class WorkshopSyncResult:
    created: list[str] = field(default_factory=list)         # sorted registry_ids ("mod/ugc_<id>.mod")
    updated: list[str] = field(default_factory=list)         # sorted registry_ids
    pruned: list[str] = field(default_factory=list)          # sorted registry_ids
    unchanged_count: int = 0
    skipped_non_mods: list[str] = field(default_factory=list)  # sorted Workshop IDs
    warnings: list[str] = field(default_factory=list)

def sync_workshop_descriptors(user_dir: Path, workshop_dir: Path) -> WorkshopSyncResult: ...
```

#### Discovery & Classification Rules
- **Precondition guard:** If `not user_dir.is_dir()` or `not workshop_dir.is_dir()`, return an empty `WorkshopSyncResult()` without touching disk.
- Scan sorted entries in `workshop_dir` whose directory name matches `^[1-9]\d*\Z` and `entry.is_dir()` (ignoring temporary Steam download folders or non-numeric entries).
- For each numeric `<wid>` directory (`wid_dir`):
  1. **Loose directory mod:** If `(wid_dir / "descriptor.mod").is_file()`, parse its metadata (`name`, `version`, `supported_version`, `picture`, `tags`, `dependencies`, `replace_path`) via `descriptor.py` helpers, ignoring any inner `path`, `archive`, or `remote_file_id`. Target is `path = wid_dir.resolve()` (`archive = None`).
  2. **Legacy archive mod:** Else inspect sorted top-level `*.zip` and `*.bin` files in `wid_dir`. Open each candidate with `zipfile.ZipFile` (catching `(zipfile.BadZipFile, OSError)` into `warnings`). Select the first archive containing a top-level entry whose normalized POSIX path case-insensitively equals `"descriptor.mod"` (with uncompressed size `<= 1_048_576` bytes), decode UTF-8 (`utf-8-sig` with replacement warning fallback matching `parse_descriptor_file`), and parse metadata. Target is `archive = archive_file.resolve()` (`path = None`).
  3. **Non-mod Workshop directory:** If neither (1) nor (2) matches (for example, external generator/tool items like `3709855159` Celestial Toolbox), record `wid` in `skipped_non_mods` and do **not** generate `ugc_<wid>.mod`.

#### Canonical Serialization & Semantic Idempotency
- Fallback `name`: if `descriptor.mod` omitted `name`, use `f"Workshop Mod {wid}"`.
- Escape text values (`name`, `version`, `supported_version`, `picture`, `remote_file_id`, `tags`, `dependencies`) with `\` → `\\` and `"` → `\"` (matching `_read_escaped_string` in `stellaris_codex/formats/descriptor.py`).
- Format literal path keys (`path`, `archive`, `replace_path`) using forward slashes (`target.as_posix()`) without backslash doubling (matching `_LITERAL_PATH_KEYS` in `descriptor.py`), and always emit `remote_file_id="<wid>"`.
- **No-churn semantic comparison:** Before writing `<user_dir>/mod/ugc_<wid>.mod`, if the file already exists, parse it with `parse_descriptor_file(ugc_path, user_dir=user_dir)`. Treat it as **unchanged** (incrementing `unchanged_count` and skipping disk write so `mtime` is preserved) when:
  - `existing.parse_warnings` is empty,
  - `name`, `version or None`, `supported_version or ""`, `picture or None`, `tags`, `dependencies`, `replace_path`, and `remote_file_id == wid` all match, and
  - For directory mods: `existing.archive is None`, `existing.path is not None`, and `os.path.normcase(str(existing.path.resolve())) == os.path.normcase(str(desired_path))`; for archive mods: `existing.path is None`, `existing.archive is not None`, and `os.path.normcase(str(existing.archive.resolve())) == os.path.normcase(str(desired_archive))`.
- **Atomic write:** When creating or updating `ugc_<wid>.mod`, create `<user_dir>/mod` if needed, write UTF-8 text to `<user_dir>/mod/.ugc_<wid>.mod.<uuid>.tmp`, and atomically `os.replace` onto `<user_dir>/mod/ugc_<wid>.mod`.

#### Safe Orphan Pruning
- Scan `<user_dir>/mod` (if it exists) for files matching `^ugc_([1-9]\d*)\.mod\Z`.
- Never touch non-matching `.mod` files (local mods, `codex_patch_*.mod`).
- For any `ugc_<wid>.mod` whose `<wid>` is **not** among the valid Workshop mods discovered in `workshop_dir`:
  - Parse `ugc_<wid>.mod` via `parse_descriptor_file(ugc_file, user_dir=user_dir)`.
  - Compute `target = existing.archive or existing.path`.
  - Check whether `target` resolves inside `workshop_dir.resolve()` (using `os.path.normcase` `Path.is_relative_to` / path-parts comparison).
  - **Prune (`unlink`) if and only if:**
    1. `target` resolves inside `workshop_dir`, **OR**
    2. `target` is `None` or does not exist on disk (`not target.exists()`).
  - If `target` points to an **existing** directory or file outside `workshop_dir` (e.g., a custom/hand-crafted override), leave `ugc_<wid>.mod` untouched.

### 4.3 Application State & REST API (`state.py`, `schemas.py`, `routers/playsets.py`)

1. **`CodexState` automatic sync hook (`stellaris_codex/api/state.py`):**
   - Store `self.last_workshop_sync: WorkshopSyncResult | None = None` and `self.workshop_sync_warnings: list[str] = []`.
   - Add `_maybe_sync_workshop_descriptors() -> WorkshopSyncResult | None`:
     - Returns `None` immediately when `self.read_only` is `True`, `self.paths.user_dir` is missing/not a dir, or `self.paths.workshop_dir` is missing/not a dir.
     - Calls `resolve_paradox_status_fn()()`; if `blocked_apply` is `True`, skips disk mutation and records `"Skipped Steam Workshop descriptor sync because Stellaris or Paradox Launcher is running."` in `self.workshop_sync_warnings`.
     - Otherwise runs `sync_workshop_descriptors(self.paths.user_dir, self.paths.workshop_dir)`, updates `self.last_workshop_sync`, and records `result.warnings` in `self.workshop_sync_warnings`.
   - Invoke `_maybe_sync_workshop_descriptors()` during `CodexState.__init__` before the initial `_refresh_descriptors()` (so first-run playset imports and `defer_index=True` immediately see Workshop descriptors) and at the start of `_reindex_unlocked()` before `_refresh_descriptors()`, appending `self.workshop_sync_warnings` into `self.manifest_warnings`. (Avoid double-running during synchronous `__init__` by passing `_skip_workshop_sync=True` on the immediate `self.reindex()` call in `__init__` since `__init__` just synced moments earlier.)

2. **`POST /api/steam/sync-workshop` (`stellaris_codex/api/routers/playsets.py`, `stellaris_codex/api/schemas.py`):**
   - Guard order:
     - `state.read_only` → `HTTP 403` (`"Workshop sync is disabled in read-only mode."`)
     - `state.is_indexing()` → `HTTP 409` (`"Indexing already in progress"`)
     - `state.paths.user_dir is None or not state.paths.user_dir.is_dir()` → `HTTP 400` (`"Stellaris user_dir is not configured."`)
     - `state.paths.workshop_dir is None or not state.paths.workshop_dir.is_dir()` → `HTTP 400` (`"Stellaris workshop_dir is not configured or not found on disk."`)
     - `resolve_paradox_status_fn()().get("blocked_apply")` → `HTTP 409` (`"Cannot sync Workshop descriptors while Stellaris or Paradox Launcher is running."`)
   - Under `state._lock`:
     1. Run `sync_res = sync_workshop_descriptors(state.paths.user_dir, state.paths.workshop_dir)` and save `state.last_workshop_sync = sync_res`.
     2. Determine `changed = bool(sync_res.created or sync_res.updated or sync_res.pruned)`.
     3. If `changed`: call `state._reindex_unlocked(full=False, report_progress=True, log_stderr=False, sync_workshop=False)` so descriptors, ACF timestamps, and `WorldIndex` update immediately. Else: call `state._load_acf_times()` so stale-download badges still refresh without paying for an unnecessary VFS re-resolve.
     4. Collect `workshop_ids = [d.remote_file_id for d in state.descriptors if d.remote_file_id]`.
   - Outside `state._lock` (matching `POST /api/steam/refresh` so network I/O does not hold `state._lock`), call `refreshed = state.steam_client.fetch_published_file_details(workshop_ids)`, then re-acquire `state._lock` to call `state.invalidate_candidates()`.
   - Return typed `SyncWorkshopResponse`:
     ```python
     class SyncWorkshopResponse(BaseModel):
         created: list[str]
         updated: list[str]
         pruned: list[str]
         unchanged_count: int
         skipped_non_mods: list[str]
         reindexed: bool
         refreshed_steam_count: int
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
   - Triggered by `onContextMenu` on any mod row in `LoadOrderView.tsx` (`e.preventDefault()`, anchored at `{ x: e.clientX, y: e.clientY }`).
   - Viewport-clamped (`8px` margin from `window.innerWidth` / `window.innerHeight`), `role="menu"`, keyboard navigable (`ArrowDown`, `ArrowUp`, `Home`, `End`, `Escape`), and dismissed on outside `pointerdown`, `Escape`, window `resize`, or `scroll`.
   - Menu items:
     - **Open in Steam** (`steam://url/CommunityFilePage/<id>`; disabled when `workshopId === null`)
     - **Open in Browser** (`https://steamcommunity.com/sharedfiles/filedetails/?id=<id>`, `target="_blank" rel="noopener noreferrer"`; disabled when `workshopId === null`)
     - **Copy Workshop ID** (writes `workshopId` to clipboard and triggers toast/feedback; disabled when `workshopId === null`)
     - **Sync Workshop** (invokes `onSyncWorkshop`; disabled when `busyAction !== null` or `blockedApply`)
     - Divider
     - **Enable Mod** / **Disable Mod**
     - **Inspect Mod Details** (`onInspectMod(regId)`)
     - **View Mod Conflicts** (`onViewConflicts(regId)`; disabled when `!mod`)
     - Divider
     - **Move to Top** (disabled when `index === 0`)
     - **Move to Bottom** (disabled when `index === items.length - 1`)
     - **Send to Target Section** / **Move to Section…** (when `separators.length > 0`)
     - Divider
     - **Remove from Playset** (removes item at `index` via `onUpdateItems`; reversible via **Undo / Toggle Last** thanks to automatic pre-edit snapshots)

3. **`LoadOrderView.tsx`, `ModInspectorDrawer.tsx`, and `App.tsx` Updates:**
   - **Inline row Steam link & `ModInspectorDrawer`:** Use `resolveSteamWorkshopId(regId, mod)` in `LoadOrderView.tsx` and `ModInspectorDrawer.tsx` so `"Not Installed"` Workshop rows (`!mod`, `regId = "mod/ugc_<id>.mod"`) still display working **Open in Steam** / **Open in Browser** links.
   - **Toolbar `Sync Workshop` button (`LoadOrderView.tsx` & `App.tsx`):** Add **Sync Workshop** (`busyAction === "sync-workshop"`, disabled when `busyAction !== null` or `paradoxStatus?.blocked_apply`, with tooltip explaining when Stellaris/Launcher blocks disk sync). Toast summarizes changes clearly (e.g., `"Synced Workshop: +1 new, 1 pruned (262 unchanged)."` or `"Workshop up to date (263 mods)."`).
   - **Inline `Add Mod` bar (`LoadOrderView.tsx`):** Add an **Add Mod** toggle button beside **Add Separator** (disabled when `!playset || busyAction !== null` or when all installed `mods` are already present in `playset.items`, showing badge count of available installed mods not in the playset). Opening it reveals an inline searchable `<select>` / filter picker + **Add to Playset** button that inserts the chosen mod (enabled by default) at the bottom of the target separator if `targetSep` is active, otherwise immediately before any trailing `mod/codex_patch_*.mod` items at the bottom of the playset.

---

## 5. What Is Left to the Builder

- Exact file structure / helper split between `stellaris_codex/formats/descriptor.py` and `stellaris_codex/formats/workshop_sync.py` (keep each module focused and concise).
- Exact Lucide icons and Tailwind spacing inside `ModContextMenu.tsx` and the inline **Add Mod** bar, matching `LoadOrderView.tsx`'s dark-slate (`slate-900` / `cyan-400` / `rose-400`) palette.
- Clipboard fallback behavior in `Copy Workshop ID` when `navigator.clipboard` is unavailable in test/non-secure environments (graceful error/no-crash).

---

## 6. Verification Criteria

- **Unit tests (`tests/test_workshop_sync.py` & `tests/test_env.py`):**
  - Loose `descriptor.mod` creation, legacy `.zip` and `.bin` archive `descriptor.mod` creation, and non-mod tool directory skipping (`skipped_non_mods`).
  - Special characters (`\"`, `\\`) in `name` / `tags` / `dependencies` and `replace_path` round-tripping through `parse_descriptor_file` with zero `parse_warnings`.
  - Semantic idempotency: existing Paradox-formatted `ugc_<id>.mod` (different key order / drive-letter case) is not rewritten (`mtime` unchanged, `unchanged_count == 1`).
  - Orphan pruning: removes `ugc_<id>.mod` pointing inside `workshop_dir` when `<workshop_dir>/<id>` is deleted; preserves local `.mod`, `codex_patch_*.mod`, and `ugc_<id>.mod` pointing to an existing directory outside `workshop_dir`; performs **zero** deletions when `workshop_dir` itself is missing.
  - `discover_paths` isolation: explicit `user_dir` without `workshop_dir` (and no sibling Steam `workshop/content/281990` next to `game_dir`) yields `workshop_dir=None` even when host Steam libraries exist, while explicit Steam `game_dir` derives sibling `workshop/content/281990`.
- **API & State tests (`tests/test_api.py` & `tests/test_openapi_schema.py`):**
  - Startup and `POST /api/reindex` auto-sync new Workshop mods when `!blocked_apply`, and skip disk writes with a warning when `blocked_apply=True` or `read_only=True`.
  - `POST /api/steam/sync-workshop` returns `409` when `blocked_apply=True` or indexing is active, `403` when `read_only=True`, `400` when `workshop_dir` is missing, and `200` (`SyncWorkshopResponse` schema) creating/updating/pruning `ugc_*.mod`, conditionally re-indexing, and refreshing Steam metadata.
- **Frontend tests (`web/src/__tests__/`):**
  - `steamUrl.test.ts`: `resolveSteamWorkshopId` precedence, `"Not Installed"` `mod/ugc_<id>.mod` fallback, local/`codex_patch_*` `null` return, and malformed/injection rejection.
  - `ModContextMenu` & `LoadOrderView` tests: right-click opens menu on installed and `"Not Installed"` Workshop rows (with active `steam://` and `https://` links) vs local rows (Steam items disabled), `Escape` / outside pointerdown closes menu, **Remove from Playset** removes the row via `onUpdateItems`, **Add Mod** inserts an installed mod not yet in the playset, and **Sync Workshop** calls `api.syncWorkshop()` and disables while `blocked_apply` is `true`.
- **Zero live directory mutations:** All tests operate strictly on `tmp_path` fixtures.
