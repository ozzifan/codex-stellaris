# Steam Workshop Right-Click Context Menu & Descriptor Sync Implementation Plan

**Goal:** Enable end-to-end Steam Workshop mod management in **Codex: Stellaris** by synchronizing `<user_dir>/mod/ugc_<id>.mod` descriptors automatically and on demand (`POST /api/steam/sync-workshop`) and adding an accessible right-click context menu, **Sync Workshop** control, and inline **Add Mod** picker to `LoadOrderView`.

**Architecture:** Isolate `discover_paths` so synthetic `(game_dir, user_dir)` pairs never inherit the host OS Workshop path, add a pure `stellaris_codex/formats/workshop_sync.py` module that creates/repairs `ugc_<id>.mod` files (preserving user hand-edits) and prunes orphans only when confirmed unsubscribed by `appworkshop_281990.acf`, wire automatic startup/reindex sync plus `POST /api/steam/sync-workshop` into `CodexState` and FastAPI, and build `steamUrl.ts`, `ModContextMenu.tsx`, and the `LoadOrderView`/`App` controls in React 19.

**Tech Stack:** Python 3.11+, FastAPI, Pydantic v2, `pytest`, React 19, TypeScript 5.7, Vite 6, Tailwind CSS 4, Lucide Icons, Vitest + Testing Library.

**Spec:** [2026-12-18-steam-context-menu-and-workshop-sync-design.md](../specs/2026-12-18-steam-context-menu-and-workshop-sync-design.md)

## Global Constraints

- **Zero user credentials:** Never prompt for, store, or transmit Steam API keys, OAuth tokens, or user credentials.
- **Never mass-prune on unmounted drives or missing ACF:** If `paths.workshop_dir` is `None`/missing, or if `paths.appworkshop_acf` is `None`/missing/unparseable, orphan pruning must be skipped completely (**zero** `ugc_*.mod` deletions).
- **Never overwrite hand-edited `ugc_<id>.mod` metadata:** Never rewrite an existing warning-free `ugc_<id>.mod` whose target `path`/`archive` and `remote_file_id` already match the Workshop item on disk.
- **Never touch non-Workshop or external descriptors:** Never modify or delete local `.mod` files, `codex_patch_*.mod` descriptors, or any `ugc_<id>.mod` whose target `path`/`archive` is `None` or resolves outside `workshop_dir`.
- **Respect process & read-only guards:** Never write or delete files under `<user_dir>/mod/` when `state.read_only` is `True` or when `stellaris.exe` / Paradox Launcher is running (`paradox_status["blocked_apply"] == True`).
- **Strict sandbox/test path isolation without breaking `--user-dir`:** Skip host OS Steam Workshop fallback when **both** `game_dir` and `user_dir` are explicitly overridden without a sibling `<game_dir>/../../workshop/content/281990`; preserve host Steam discovery when only `user_dir` is overridden.
- **Zero live directory mutations in tests:** Every test must operate strictly inside `tmp_path` fixtures with mocked process and HTTP boundaries.

## Review Focus

1. **Corrupt sibling `.zip` next to a valid legacy archive mod in `<workshop_dir>/<wid>/`:** `sync_workshop_descriptors` records a warning for the corrupt `.zip` and continues scanning sorted `*.zip`/`*.bin` files in `<wid>/` so the valid archive containing top-level `descriptor.mod` is still synced (*pinned in Task 1 `test_corrupt_sibling_zip_does_not_block_valid_archive_mod`*).
2. **Drive-letter case and slash mismatch (`D:/Steam/...` or `D:\Steam\...` vs `d:\steam\...`) on Paradox-written `ugc_<id>.mod`:** pointer validity and ACF-verified pruning compare `os.path.normcase(str(p.resolve()))` so Paradox-written descriptors are neither rewritten on startup nor misclassified as external during unsubscribe pruning (*pinned in Task 1 `test_case_and_slash_insensitive_pointer_match_and_prune`*).
3. **First-run playset import (`_init_active_playset`) referencing a newly subscribed `mod/ugc_<id>.mod`:** `CodexState.__init__` syncs Workshop descriptors once before `_refresh_descriptors()` and `_init_active_playset()`, without double-running sync during the immediate `self.reindex()` call (*pinned in Task 2 `test_startup_sync_runs_once_before_initial_playset_resolution`*).
4. **Steam Web API failure during `POST /api/steam/sync-workshop` after disk sync succeeded:** endpoint commits the `ugc_*.mod` disk changes and conditional VFS re-index, returns HTTP `200`, and appends the Steam HTTP warning to `warnings` rather than failing the request (*pinned in Task 2 `test_sync_workshop_succeeds_with_warning_when_steam_http_fails`*).
5. **Filtered `LoadOrderView` (`search` / `quickFilter` active) during context-menu row removal & `Add Mod` insertion with bottom-pinned `codex_patch_*`:** context-menu actions mutate the true `playset.items` index rather than the filtered visible row index, and **Add Mod** inserts immediately before any trailing `mod/codex_patch_*.mod` entries (*pinned in Task 3 `LoadOrderView` Vitest suite*).

---

### Task 1: Path Discovery Isolation & Workshop Descriptor Synchronizer

**Files:**
- Modify: `stellaris_codex/env.py:246-314`
- Modify: `stellaris_codex/formats/descriptor.py:125-250`
- Create: `stellaris_codex/formats/workshop_sync.py`
- Modify: `tests/test_env.py`
- Create: `tests/test_workshop_sync.py`

**Interfaces:**
- Consumes:
  - `stellaris_codex.formats.vdf.parse_vdf(text: str) -> dict[str, Any]`
  - `stellaris_codex.model.types.ModDescriptor`, `StellarisPaths`
- Produces:
  - `stellaris_codex.env.discover_paths(game_dir: Path | None = None, user_dir: Path | None = None, workshop_dir: Path | None = None, config_path: Path | None = None) -> StellarisPaths` (isolated when both `game_dir` and `user_dir` are explicit without sibling `workshop/content/281990`; derives sibling `workshop/content/281990` when explicit `game_dir` sits in a Steam library; preserves host Steam discovery when only `user_dir` is explicit)
  - `stellaris_codex.formats.descriptor.parse_descriptor_text(text: str, *, registry_id: str, source_name: str, user_dir: Path | None = None, compat_version: str | None = None, check_targets_on_disk: bool = True) -> ModDescriptor`
  - `stellaris_codex.formats.workshop_sync.WorkshopSyncResult`:
    ```python
    @dataclass
    class WorkshopSyncResult:
        created: list[str] = field(default_factory=list)
        updated: list[str] = field(default_factory=list)
        pruned: list[str] = field(default_factory=list)
        unchanged_count: int = 0
        metadata_drift: list[str] = field(default_factory=list)
        skipped_non_mods: list[str] = field(default_factory=list)
        warnings: list[str] = field(default_factory=list)
        synced_at: str | None = None
    ```
  - `stellaris_codex.formats.workshop_sync.sync_workshop_descriptors(user_dir: Path, workshop_dir: Path, *, appworkshop_acf: Path | None = None) -> WorkshopSyncResult`

- [x] **Step 1: Write failing `discover_paths` isolation tests in `tests/test_env.py`**

Add tests in `tests/test_env.py` monkeypatching `stellaris_codex.env._discover_steam_paths` to return synthetic host paths `(host_game, host_ws, host_acf, [host_lib])`:
- `test_discover_paths_isolates_explicit_game_and_user_sandbox`: `discover_paths(game_dir=sandbox_game, user_dir=sandbox_user)` returns `paths.workshop_dir is None` and `paths.appworkshop_acf is None`.
- `test_discover_paths_derives_sibling_workshop_from_explicit_steam_game_dir`: when `explicit_game = steamlib / "steamapps" / "common" / "Stellaris"` and `steamlib / "steamapps" / "workshop" / "content" / "281990"` + `appworkshop_281990.acf` exist, `discover_paths(game_dir=explicit_game, user_dir=custom_user)` resolves both `workshop_dir` and `appworkshop_acf` from `steamlib`.
- `test_discover_paths_preserves_host_steam_when_only_user_dir_overridden`: `discover_paths(user_dir=custom_user)` returns `game_dir == host_game`, `workshop_dir == host_ws`, and `appworkshop_acf == host_acf`.

- [x] **Step 2: Write failing unit tests in `tests/test_workshop_sync.py`**

Create `tests/test_workshop_sync.py` covering:
- `test_sync_creates_loose_archive_and_skips_non_mod_dirs`:
  - `<ws>/1001/descriptor.mod` (with `name`, `version`, `tags`, `dependencies`, `replace_path="common/traits"`, escaped quotes `\"` and backslashes `\\`, and inner `path="mod/ignored"`) → creates `<user>/mod/ugc_1001.mod` (auto-creating missing `<user>/mod/`) with `path="<resolved_ws>/1001"`, `remote_file_id="1001"`, zero `parse_warnings` on round-trip via `parse_descriptor_file`.
  - `<ws>/1002/legacy.zip` and `<ws>/1003/legacy_pack.bin` containing top-level `descriptor.mod` → creates `ugc_1002.mod` and `ugc_1003.mod` with `archive="<resolved_archive>"`.
  - `<ws>/1004/descriptor.mod` declaring `archive="inner.zip"` alongside `<ws>/1004/inner.zip` → keeps `archive="<resolved_ws>/1004/inner.zip"`; `<ws>/1005/descriptor.mod` declaring `archive="../escape.zip"` → skipped with warning and no `ugc_1005.mod`.
  - `<ws>/3709855159/celestial_toolbox_generator/` (no `descriptor.mod` or archive) → `skipped_non_mods == ["3709855159"]`, no `ugc_3709855159.mod`.
- `test_corrupt_sibling_zip_does_not_block_valid_archive_mod`: `<ws>/2001/00_broken.zip` (invalid zip bytes) + `<ws>/2001/01_valid.zip` (contains `descriptor.mod`) → `created == ["mod/ugc_2001.mod"]` and `warnings` mentions `00_broken.zip`.
- `test_hand_edited_ugc_metadata_preserved_while_broken_pointer_repaired`:
  - Existing `ugc_1001.mod` with valid `path` and `remote_file_id="1001"` but hand-edited `supported_version="v4.6.*"` and old `version="1.0"`: `mtime` and file bytes stay identical, `unchanged_count == 1`, `metadata_drift == ["mod/ugc_1001.mod"]`.
  - Existing `ugc_1002.mod` pointing to a non-existent path inside `ws`: repaired in place (`updated == ["mod/ugc_1002.mod"]`).
- `test_case_and_slash_insensitive_pointer_match_and_prune`: existing `ugc_1001.mod` using flipped drive/folder case or backslashes matches without rewrite; when `1001` directory is removed and `1001` is absent from `appworkshop_281990.acf`, `ugc_1001.mod` is pruned.
- `test_acf_verified_orphan_pruning_guards`:
  - Folder `<ws>/1001` deleted AND `1001` absent from `appworkshop_281990.acf` → `pruned == ["mod/ugc_1001.mod"]`.
  - Folder `<ws>/1002` temporarily missing on disk BUT `1002` present in `WorkshopItemsInstalled` or `WorkshopItemDetails` (or `NeedsDownload`) in `appworkshop_281990.acf` → **not** pruned.
  - Local `my_local.mod`, `codex_patch_alpha.mod`, and `ugc_9999.mod` pointing to an existing or missing directory *outside* `ws` → **never** pruned.
  - `workshop_dir` missing OR `appworkshop_acf` `None`/missing/corrupt VDF → **zero** files pruned.

- [x] **Step 3: Run tests to verify they fail**

Run (from worktree root with `$env:PYTHONPATH = (Get-Location).Path`):
`python -m pytest tests/test_env.py tests/test_workshop_sync.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'stellaris_codex.formats.workshop_sync'` and `test_env.py` isolation failures).

- [x] **Step 4: Implement `discover_paths` isolation, `parse_descriptor_text`, and `workshop_sync.py`**

1. In `stellaris_codex/env.py:256-306`:
   - Keep track of `explicit_game`, `explicit_user`, `explicit_ws` from `_resolve_override(...)`.
   - If `explicit_ws is None` and `explicit_game is not None`: check `sibling_ws = explicit_game.parent.parent / "workshop" / "content" / STELLARIS_APP_ID`; if `sibling_ws.is_dir()`, set `resolved_ws = sibling_ws`.
   - Allow host Steam fallback (`steam_ws`, `steam_acf`) only when `not (explicit_game is not None and explicit_user is not None)`.
2. In `stellaris_codex/formats/descriptor.py`:
   - Extract `parse_descriptor_text(...)` from `parse_descriptor_file(...)` with `check_targets_on_disk: bool = True` so `parse_descriptor_file` delegates to it with zero behavior change while `workshop_sync.py` parses archive `descriptor.mod` bytes without false disk-target warnings.
3. Create `stellaris_codex/formats/workshop_sync.py` implementing `WorkshopSyncResult` and `sync_workshop_descriptors` per Spec §4.2 (escape `\` and `"` in text fields; POSIX literal paths for `path`/`archive`/`replace_path`; atomic `.tmp` + `os.replace` writes; hand-edit-safe pointer comparison populating `metadata_drift`; ACF-verified orphan pruning).

- [x] **Step 5: Run unit tests to verify they pass**

Run: `python -m pytest tests/test_env.py tests/test_workshop_sync.py tests/test_formats.py -v`
Expected: PASS.

- [x] **Step 6: Commit Task 1**

```bash
git add stellaris_codex/env.py stellaris_codex/formats/descriptor.py stellaris_codex/formats/workshop_sync.py tests/test_env.py tests/test_workshop_sync.py
git commit -m "feat(workshop): add ACF-verified Workshop descriptor sync and sandbox path isolation"
```

---

### Task 2: `CodexState` Auto-Sync Hook, `/api/status` Summary & `POST /api/steam/sync-workshop`

**Files:**
- Modify: `stellaris_codex/api/schemas.py:227-249`
- Modify: `stellaris_codex/api/state.py:80-130,245-255,390-477,616-645`
- Modify: `stellaris_codex/api/routers/playsets.py:16-26,497-506`
- Modify: `tests/test_openapi_schema.py`
- Modify: `tests/test_api.py`

**Interfaces:**
- Consumes (from Task 1 & existing `api/deps.py`):
  - `WorkshopSyncResult`, `sync_workshop_descriptors` from `stellaris_codex.formats.workshop_sync`
  - `resolve_paradox_status_fn` from `stellaris_codex.api.deps`
- Produces:
  - `stellaris_codex.api.schemas.WorkshopSyncSummary(BaseModel)`:
    `created: list[str]`, `updated: list[str]`, `pruned: list[str]`, `unchanged_count: int = 0`, `metadata_drift: list[str]`, `skipped_non_mods: list[str]`, `warnings: list[str]`, `synced_at: str | None = None`
  - `stellaris_codex.api.schemas.StatusResponse.last_workshop_sync: WorkshopSyncSummary | None = None`
  - `stellaris_codex.api.schemas.SyncWorkshopResponse(WorkshopSyncSummary)` adding `reindexed: bool = False`, `refreshed_steam_count: int = 0`
  - `CodexState.last_workshop_sync: WorkshopSyncResult | None`
  - `CodexState.reindex(self, full: bool = False, *, log_stderr: bool = True, sync_workshop: bool = True) -> None`
  - `POST /api/steam/sync-workshop` returning `SyncWorkshopResponse` (`200`), or `403` (`read_only`), `400` (missing `user_dir`/`workshop_dir`), `409` (`is_indexing()` or `blocked_apply`)

- [x] **Step 1: Write failing API & OpenAPI schema tests in `tests/test_openapi_schema.py` and `tests/test_api.py`**

1. In `tests/test_openapi_schema.py`:
   - Add `("/api/steam/sync-workshop", "post"): "SyncWorkshopResponse"` to `expected_refs` and assert `"last_workshop_sync"` is in `schemas["StatusResponse"]["properties"]`.
2. In `tests/test_api.py`:
   - Update `test_api_route_table_order_and_operation_ids` (`56 -> 57` `/api/*` routes and unique `operationId`s, adding `("POST", "/api/steam/sync-workshop")` right after `("POST", "/api/steam/refresh")`).
   - Add `test_startup_sync_runs_once_before_initial_playset_resolution`: create a `tmp_path` fixture with `workshop_dir/<wid>/descriptor.mod`, `dlc_load.json` referencing `"mod/ugc_<wid>.mod"`, and **no** pre-existing `ugc_<wid>.mod` in `user_dir/mod/`; spy on `sync_workshop_descriptors` and construct `create_app(paths=discover_paths(game_dir=game, user_dir=user, workshop_dir=ws), data_root=data)` with `blocked_apply=False`. Assert `sync_workshop_descriptors` ran **exactly once** during startup, `ugc_<wid>.mod` was created, `GET /api/status` reports `active_mods == 1` and `last_workshop_sync["created"] == [f"mod/ugc_{wid}.mod"]`.
   - Add `test_startup_and_reindex_skip_sync_with_preserved_warning_when_blocked_apply`: with `blocked_apply=True`, assert startup and `POST /api/reindex` do **not** create `ugc_<wid>.mod`, and `GET /api/status` `parse_warnings` retains `"Skipped Steam Workshop descriptor sync because Stellaris or Paradox Launcher is running."` (proving `_reindex_unlocked` does not wipe sync warnings when resetting `manifest_warnings`).
   - Add `test_post_sync_workshop_lifecycle_and_guards`:
     - `400` when `workshop_dir` is `None`;
     - `409` when `blocked_apply=True`;
     - `403` when `app.state.codex.read_only = True`;
     - `200` when subscribing a new Workshop mod (`reindexed is True`, `created == [...]`, `GET /api/mods` includes the new mod), `200` on immediate repeat call with no disk changes (`reindexed is False`, `unchanged_count >= 1`), and `200` after deleting `<ws>/<wid>` + removing `<wid>` from `appworkshop_281990.acf` (`pruned == [...]`, `reindexed is True`).
   - Add `test_sync_workshop_succeeds_with_warning_when_steam_http_fails`: mock `steam_client.fetch_published_file_details` to record a warning in `steam_client.last_warnings` and return `{}`; assert `POST /api/steam/sync-workshop` still returns `200` with `created == [...]`, `reindexed is True`, `refreshed_steam_count == 0`, and the Steam warning included in `warnings`.

- [x] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_openapi_schema.py tests/test_api.py -k "openapi or route_table or sync_workshop or startup_sync or startup_and_reindex_skip_sync" -v`
Expected: FAIL (`KeyError: '/api/steam/sync-workshop'` / `404`).

- [x] **Step 3: Implement schemas, `CodexState` sync hooks, and `POST /api/steam/sync-workshop`**

1. Add `WorkshopSyncSummary`, `SyncWorkshopResponse`, and `StatusResponse.last_workshop_sync` to `stellaris_codex/api/schemas.py`.
2. In `stellaris_codex/api/state.py`:
   - Import `resolve_paradox_status_fn` from `stellaris_codex.api.deps` and `WorkshopSyncResult`, `sync_workshop_descriptors` from `stellaris_codex.formats.workshop_sync`.
   - Initialize `self.last_workshop_sync: WorkshopSyncResult | None = None` and `self.workshop_sync_warnings: list[str] = []`.
   - Implement `_maybe_sync_workshop_descriptors()` per Spec §4.3.1.
   - Call `self._maybe_sync_workshop_descriptors()` in `__init__` right before `self._refresh_descriptors()`, and pass `sync_workshop=False` into `self.reindex(full=force_rebuild, sync_workshop=False)` when `defer_index=False` (and `sync_workshop=False` into `start_background_reindex` on initial startup `defer_index=True` since `__init__` just synced).
   - In `_reindex_unlocked(..., sync_workshop: bool = True)`: run `self._maybe_sync_workshop_descriptors()` before `self._refresh_descriptors()` when `sync_workshop` is `True`, and set `self.manifest_warnings = list(self.workshop_sync_warnings)` (instead of `[]`) after `_load_acf_times()`.
   - Include `"last_workshop_sync": asdict(self.last_workshop_sync) if self.last_workshop_sync is not None else None` in `status_payload()`.
3. In `stellaris_codex/api/routers/playsets.py`:
   - Add `@router.post("/api/steam/sync-workshop", response_model=SyncWorkshopResponse)` implementing the guard order, locked sync + conditional `_reindex_unlocked(..., sync_workshop=False)` vs `_load_acf_times()`, unlocked `fetch_published_file_details`, locked `invalidate_candidates()`, and combined `warnings` per Spec §4.3.2.

- [x] **Step 4: Run full backend pytest suite to verify everything passes**

Run: `python -m pytest -q`
Expected: PASS (all existing tests + new Workshop sync & API tests green, zero live Workshop leakage).

- [x] **Step 5: Commit Task 2**

```bash
git add stellaris_codex/api/schemas.py stellaris_codex/api/state.py stellaris_codex/api/routers/playsets.py tests/test_openapi_schema.py tests/test_api.py
git commit -m "feat(api): wire startup/reindex Workshop sync and POST /api/steam/sync-workshop"
```

---

### Task 3: Frontend Right-Click Context Menu, `Sync Workshop`, `Add Mod` Picker, Static Rebuild & Docs

**Files:**
- Create: `web/src/utils/steamUrl.ts`
- Create: `web/src/components/ModContextMenu.tsx`
- Modify: `web/src/api/types.ts:25-46,157-161`
- Modify: `web/src/api/client.ts:252-257`
- Modify: `web/src/components/ModInspectorDrawer.tsx:91-179`
- Modify: `web/src/views/LoadOrderView.tsx`
- Modify: `web/src/App.tsx`
- Create: `web/src/__tests__/steamUrl.test.ts`
- Modify: `web/src/__tests__/Views.test.tsx`
- Modify: `web/src/__tests__/App.test.tsx`
- Modify: `README.md`
- Modify: `SECURITY.md`
- Rebuild: `stellaris_codex/static/`

**Interfaces:**
- Consumes (from Task 2):
  - `GET /api/status` → `StatusResponse.last_workshop_sync?: WorkshopSyncSummary | null`
  - `POST /api/steam/sync-workshop` → `SyncWorkshopResponse`
- Produces:
  - `web/src/utils/steamUrl.ts`:
    - `resolveSteamWorkshopId(registryId: string | null | undefined, mod?: Pick<ModSummary, "remote_file_id" | "steam"> | null): string | null`
    - `steamClientWorkshopUrl(workshopId: string): string`
    - `steamWebWorkshopUrl(workshopId: string): string`
  - `web/src/api/client.ts`: `api.syncWorkshop(): Promise<SyncWorkshopResponse>`
  - `web/src/components/ModContextMenu.tsx`: `ModContextMenu` component
  - Optional props on `LoadOrderViewProps`:
    - `onSyncWorkshop?: () => Promise<void>`
    - `onViewConflicts?: (registryId: string) => void`
    - `paradoxStatus?: ParadoxStatus | null`

- [x] **Step 1: Write failing Vitest unit & component tests**

1. Create `web/src/__tests__/steamUrl.test.ts` testing:
   - `resolveSteamWorkshopId`: prefers `mod.remote_file_id`, falls back to `mod.steam.publishedfileid`, falls back to `"mod/ugc_1121692237.mod"` / `"ugc_1121692237.mod"` when `mod` is `undefined` (`"Not Installed"` row), and returns `null` for `"mod/local_mod.mod"`, `"mod/codex_patch_alpha.mod"`, `"0"`, `"-5"`, or `"123;javascript:alert(1)"`.
   - `steamClientWorkshopUrl("1121692237")` → `"steam://url/CommunityFilePage/1121692237"` and `steamWebWorkshopUrl("1121692237")` → `"https://steamcommunity.com/sharedfiles/filedetails/?id=1121692237"`.
2. Add tests in `web/src/__tests__/Views.test.tsx`:
   - Right-clicking an installed Workshop mod row opens `ModContextMenu` (`role="menu"`) with enabled **Open in Steam** (`steam://url/CommunityFilePage/<id>`), **Open in Browser** (`https://steamcommunity.com/sharedfiles/filedetails/?id=<id>`), **Copy Workshop ID**, **Sync All Workshop Mods**, **Disable Mod**, **Inspect Mod Details**, **View Mod Conflicts**, **Move to Top** / **Move to Bottom**, and **Remove from Playset**; pressing `Escape` closes the menu.
   - Right-clicking (or clicking the row `⋯` actions button on) a `"Not Installed"` Workshop row (`registry_id: "mod/ugc_777888999.mod"`, absent from `mods`) still enables **Open in Steam**, **Open in Browser**, and **Copy Workshop ID** for `777888999` while disabling **View Mod Conflicts**.
   - Right-clicking a local mod row (`registry_id: "mod/local_custom.mod"`, `remote_file_id: null`) disables **Open in Steam**, **Open in Browser**, and **Copy Workshop ID**.
   - With `search` filter active hiding row `#0` so only row `#1` is visible, right-clicking visible row `#1` and clicking **Remove from Playset** calls `onUpdateItems` removing row `#1` (keeping row `#0` intact!).
   - Clicking **Add Mod** in `LoadOrderView` shows installed mods not yet in `playset.items` and inserts the selected mod immediately **before** any trailing `mod/codex_patch_*.mod` item.
   - **Sync Workshop** toolbar button calls `onSyncWorkshop` and is disabled when `paradoxStatus={{ stellaris_running: true, launcher_running: false, blocked_apply: true }}`.
3. Add a test in `web/src/__tests__/App.test.tsx`:
   - Initial `/api/status` payload carrying `last_workshop_sync` with `created: ["mod/ugc_555.mod"]` and `synced_at: "2026-12-18T12:00:00Z"` renders a one-time startup Workshop sync toast.

- [x] **Step 2: Run Vitest to verify new tests fail**

Run: `npm --prefix web test`
Expected: FAIL (`Cannot find module '../utils/steamUrl'`).

- [x] **Step 3: Implement `steamUrl.ts`, API types/client, `ModContextMenu.tsx`, `LoadOrderView.tsx`, `ModInspectorDrawer.tsx`, and `App.tsx`**

1. Create `web/src/utils/steamUrl.ts` per Spec §4.4.1.
2. Add `WorkshopSyncSummary`, `SyncWorkshopResponse`, and `StatusResponse.last_workshop_sync?: WorkshopSyncSummary | null` to `web/src/api/types.ts`, and `syncWorkshop()` (`POST /api/steam/sync-workshop`) to `web/src/api/client.ts`.
3. Create `web/src/components/ModContextMenu.tsx` per Spec §4.4.2:
   - Viewport-clamped `{ x, y }` positioning (`8px` margin), `role="menu"`, `ArrowDown`/`ArrowUp`/`Home`/`End`/`Escape` keyboard handling, focus return on close, and dismissal on outside `pointerdown`, `resize`, or `scroll`.
   - Items: **Open in Steam**, **Open in Browser**, **Copy Workshop ID** (with safe clipboard try/catch fallback), **Sync All Workshop Mods**, **Enable Mod** / **Disable Mod**, **Inspect Mod Details**, **View Mod Conflicts**, **Move to Top**, **Move to Bottom**, **Send to "{targetSep.title}"** (when `targetSep !== null`), **Move to Section…** (when `separators.length > 0`), and **Remove from Playset**.
4. Update `web/src/components/ModInspectorDrawer.tsx`:
   - Use `resolveSteamWorkshopId(registryId, mod)` so both installed Workshop mods and `"Not Installed"` Workshop rows (`!mod`) show **Open in Steam Workshop** (`steam://`) and **Open in Browser** (`https://`) links.
5. Update `web/src/views/LoadOrderView.tsx`:
   - Accept optional `onSyncWorkshop`, `onViewConflicts`, and `paradoxStatus`.
   - Add **Sync Workshop** toolbar button (`busyAction === "sync-workshop"`, disabled when `busyAction !== null || Boolean(paradoxStatus?.blocked_apply)`).
   - Add **Add Mod** toggle button + inline searchable picker beside **Add Separator** listing installed `mods` absent from `playset.items`, inserting into `targetSep` if active or immediately before any trailing `mod/codex_patch_*.mod` items.
   - Make mod rows focusable (`tabIndex={0}`), wire `onContextMenu` + keyboard `ContextMenu`/`Shift+F10` + row `⋯` ("Mod actions") button to open `ModContextMenu`, and use `resolveSteamWorkshopId(regId, mod)` for the inline row `<ExternalLink>` anchor so `"Not Installed"` Workshop rows link to Steam too.
6. Update `web/src/App.tsx`:
   - Implement `handleSyncWorkshop` (`busyAction = "sync-workshop"`, calling `api.syncWorkshop()`, `await refreshAll()`, and summarizing created/updated/pruned/unchanged counts in `showToast`).
   - Show a one-time startup toast (tracked via `useRef<string | null>(null)` on `status.last_workshop_sync.synced_at`) whenever startup auto-sync reports `created.length + updated.length + pruned.length > 0`.
   - Update `handleApplyToParadox`'s `skipped_unregistered_mods` toast (`App.tsx:380-385`) to cover both newly synced Workshop mods and local patches (`Direct Executable` via `dlc_load.json` vs Paradox Launcher SQLite scan).
   - Pass `onSyncWorkshop={handleSyncWorkshop}`, `onViewConflicts={(regId) => { setConflictModFilter(regId); setActiveTab("conflicts"); }}`, and `paradoxStatus={paradoxStatus}` to `LoadOrderView`.

- [x] **Step 4: Update `README.md`, `SECURITY.md`, and rebuild `stellaris_codex/static/`**

1. Update `README.md` (Safety Notes, Features, and Paradox Sync sections) and `SECURITY.md` (Local-Server Threat Model) to document automatic startup/reindex and manual `ugc_<id>.mod` descriptor sync + ACF-verified orphan pruning in `<user_dir>/mod/`, hand-edit preservation, and the `Direct Executable` (`dlc_load.json`) vs Paradox Launcher (`launcher-v2.sqlite`) registration behavior.
2. Run frontend lint, tests, and production build:
   - `npm --prefix web test`
   - `npm --prefix web run lint`
   - `npm --prefix web run build` (writes production bundle to `stellaris_codex/static/`)
3. Run full backend suite to verify SPA static serving and all API/unit tests:
   - `python -m pytest -q`

- [x] **Step 5: Commit Task 3**

```bash
git add web/ stellaris_codex/static/ README.md SECURITY.md
git commit -m "feat(web): add playset Steam context menu, Sync Workshop, Add Mod picker, and docs"
```
