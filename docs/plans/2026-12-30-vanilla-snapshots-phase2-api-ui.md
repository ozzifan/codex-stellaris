# Phase 2 Plan: `CodexState`/API Wiring, `BackupsModal` UI, Tests, Docs & Static Bundle

**Date:** 2026-12-30  
**Feature Spec:** `docs/specs/2026-12-30-vanilla-snapshots-design.md`  
**Phase:** 2 of 2 (`vanilla-snapshots-api-ui`)  
**Prerequisite:** Phase 1 (`c9e01e7`) — `stellaris_codex/vanilla_snapshots.py`, `parse_manifest_file_objects`, `.gitignore`

---

## Goal

Wire `VanillaSnapshotStore` into `CodexState` (with live `game_version` refresh on **Re-index** and a single non-blocking `start_background_vanilla_snapshot()` entry point), extend `GET /api/backups` and add `DELETE /api/backups/vanilla-snapshots/{snapshot_id}`, build the **Vanilla game snapshots** section inside `BackupsModal.tsx` (with 2-second auto-polling while capturing and delete protection for the currently installed version), update tests, docs (`CHANGELOG.md`, `README.md`, `ARCHITECTURE.md`), and commit the rebuilt `stellaris_codex/static/` bundle.

---

## Files to Create / Modify

1. **Modify** `stellaris_codex/api/state.py`
2. **Modify** `stellaris_codex/api/app.py`
3. **Modify** `stellaris_codex/api/routers/system.py`
4. **Modify** `stellaris_codex/api/routers/backups.py`
5. **Minor Phase 1 polish:** `stellaris_codex/vanilla_snapshots.py` (count `entry.stat()` and subdirectory `os.scandir()` `OSError`s in `skipped_file_count` and `warnings` rather than silently skipping)
6. **Modify** `web/src/api/types.ts`
7. **Modify** `web/src/api/client.ts`
8. **Modify** `web/src/components/BackupsModal.tsx`
9. **Modify tests:** `tests/test_vanilla_snapshots.py`, `tests/test_api.py`, `web/src/__tests__/BackupsModal.test.tsx`, `web/src/__tests__/App.test.tsx` (and check `tests/test_backups_api.py` / other `defer_index=True` tests)
10. **Modify docs:** `CHANGELOG.md`, `README.md`, `ARCHITECTURE.md`
11. **Rebuild & commit:** `stellaris_codex/static/`

---

## Step-by-Step Implementation

### Step 1: Tiny Phase 1 Polish (`stellaris_codex/vanilla_snapshots.py`)
- In `_iter_game_files` (`vanilla_snapshots.py:348-378`), yield or record any `OSError` from `entry.stat(follow_symlinks=False)` into `skipped_file_count` and `warnings` (matching the source-read error handling).
- Also record a `Could not list <relpath>` warning and bump `skipped_file_count` when `os.scandir(current_dir)` raises `OSError` on a subdirectory (rather than silently dropping the subtree with `continue`).

### Step 2: Wire `VanillaSnapshotStore` & Live `game_version` Refresh (`stellaris_codex/api/state.py`, `app.py`, `system.py`)

1. **`stellaris_codex/api/state.py`:**
   - Import `replace` from `dataclasses`, `read_game_version` from `stellaris_codex.env`, and `VanillaSnapshotStore` from `stellaris_codex.vanilla_snapshots`.
   - In `CodexState.__init__`, add keyword param `auto_snapshot_vanilla: bool | None = None`:
     - `self.auto_snapshot_vanilla: bool = bool(defer_index and not read_only) if auto_snapshot_vanilla is None else bool(auto_snapshot_vanilla and not read_only)`
     - `self.vanilla_snapshot_store = VanillaSnapshotStore(self.data_root, read_only=self.read_only)`
   - In `CodexState._reindex_unlocked`: right before `_refresh_descriptors()` (when `self.paths.game_dir is not None and self.paths.game_dir.is_dir()`), refresh `detected_version = read_game_version(self.paths.game_dir)` and apply `self.paths = replace(self.paths, game_version=detected_version)` **only when `detected_version is not None`** so a missing or half-written `launcher-settings.json` during a Steam update does not null the installed version, while a running tray instance still detects a *Stellaris* update on **Re-index**.
   - Add single trigger entry point on `CodexState`:
     ```python
     def start_background_vanilla_snapshot(self) -> bool:
         if not self.auto_snapshot_vanilla or self.vanilla_snapshot_store.is_capturing():
             return False
         worker = threading.Thread(
             target=self._run_vanilla_snapshot_capture,
             daemon=True,
             name="codex-vanilla-snapshot",
         )
         worker.start()
         return True
     ```
   - `_run_vanilla_snapshot_capture(self) -> None`:
     - Briefly acquire `self._lock` to read `(game_dir, user_dir, vanilla_manifest)`.
     - Outside `self._lock`, call `self.vanilla_snapshot_store.ensure_snapshot(game_dir, user_dir, vanilla_manifest=vanilla_manifest, paradox_status_fn=resolve_paradox_status_fn())`.
     - Log `INFO` on `"created"` / `"upgraded_script_docs"` and `WARNING` on unexpected exceptions (never crashing the server or failing indexing).
   - At the end of `_background_reindex_worker` (after `self.reindex(...)` has returned and `self._lock` is released), call `self.start_background_vanilla_snapshot()`.
2. **`stellaris_codex/api/app.py`:**
   - Add optional `auto_snapshot_vanilla: bool | None = None` to `create_app(...)` and pass it straight through to `CodexState(...)`.
3. **`stellaris_codex/api/routers/system.py`:**
   - After the synchronous `state.reindex(full=full)` call (`system.py:95-96`), call `state.start_background_vanilla_snapshot()`.

### Step 3: Extend Backup Endpoints (`stellaris_codex/api/routers/backups.py`)

1. In `backups_payload(state)`:
   - Compute `current_id = derive_snapshot_id(read_game_version(state.paths.game_dir))` when `state.paths is not None and state.paths.game_dir is not None and state.paths.game_dir.is_dir()`, else `None`.
   - Call `snapshots = state.vanilla_snapshot_store.list_vanilla_snapshots(current_snapshot_id=current_id)`.
   - Add keys:
     - `"vanilla_snapshots_dir": str(state.vanilla_snapshot_store.snapshots_dir)`
     - `"current_vanilla_snapshot_id": current_id`
     - `"vanilla_snapshot_capturing": state.vanilla_snapshot_store.is_capturing()`
     - `"vanilla_snapshot_status": state.vanilla_snapshot_store.last_status`
     - `"vanilla_snapshots": snapshots`
     - `"vanilla_snapshots_size": sum(int(s["size"]) for s in snapshots)`
2. Add `DELETE /api/backups/vanilla-snapshots/{snapshot_id}` (handler `delete_vanilla_snapshot_entry`, already exempt from `_readiness_gate` via `path.startswith("/api/backups/")` at `app.py:89`):
   - Call `_require_writable(state)` (`403` when `state.read_only`).
   - Validate key via `validate_snapshot_key(snapshot_id)` (`400` on `ValueError`).
   - Compute live `current_id`; if `snapshot_id == current_id`, raise `HTTPException(status_code=409, detail="The snapshot for the currently installed Stellaris version is kept automatically and cannot be deleted.")`.
   - If `state.vanilla_snapshot_store.is_capturing()`, raise `HTTPException(status_code=409, detail="A vanilla snapshot capture is currently in progress. Wait for it to finish and try again.")`.
   - Call `state.vanilla_snapshot_store.delete_snapshot(valid_id)`:
     - `RuntimeError` (`"already_capturing"`) → `409`
     - `FileNotFoundError` → `404`
     - `OSError` (including `PermissionError` from a locked zip) → `500` with `str(exc)`
     (Keep `403` solely from `_require_writable(state)`.)
   - Return `backups_payload(state)`.

### Step 4: Frontend Types, API Client & `BackupsModal` UI

1. **`web/src/api/types.ts`:**
   - Add `VanillaSnapshotSummary` interface matching spec §3.5.
   - Extend `BackupsResponse` with:
     - `vanilla_snapshots_dir: string;`
     - `current_vanilla_snapshot_id: string | null;`
     - `vanilla_snapshot_capturing: boolean;`
     - `vanilla_snapshot_status: string | null;`
     - `vanilla_snapshots: VanillaSnapshotSummary[];`
     - `vanilla_snapshots_size: number;`
2. **`web/src/api/client.ts`:**
   - Add `deleteVanillaSnapshot(snapshotId: string): Promise<BackupsResponse>` calling `DELETE /api/backups/vanilla-snapshots/${encodeURIComponent(snapshotId)}`.
3. **`web/src/components/BackupsModal.tsx`:**
   - Add 2-second auto-polling `useEffect`: when `data?.vanilla_snapshot_capturing` is `true`, set a `setInterval` (or chained `setTimeout`) calling `api.getBackups()` every `2000 ms` (updating `data` silently without flashing loading spinner, and stopping automatically once `vanilla_snapshot_capturing` becomes `false` or the modal unmounts). Maintain a monotonically increasing request counter stamping each `getBackups()` and `run()` action call; apply a response only if its stamp is not older than the last applied one so an in-flight poll never reverts an action response (and ignore poll errors silently instead of setting `error`). Non-capturing mounts still fetch only once.
   - Add a **`Vanilla game snapshots ({data.vanilla_snapshots.length}, {formatBytes(data.vanilla_snapshots_size)})`** section between **Backups** and **Recycle bin**:
     - `Capturing current game version…` pill when `data.vanilla_snapshot_capturing` is `true`.
     - Helper text noting snapshots are captured automatically in `data.vanilla_snapshots_dir` (~20 MB per game update) for future update comparisons.
     - Empty state when `data.vanilla_snapshots.length === 0` (when `data.vanilla_snapshot_status === "skipped_game_running"`, note that capture waits until *Stellaris* is closed and Codex restarts or re-indexes).
     - Per-snapshot row:
       - `s.game_version || s.snapshot_id`
       - **`Current version`** cyan badge when `s.is_current`
       - **`Script docs`** emerald badge when `s.script_docs_included`; otherwise **`Script docs pending`** slate badge when `s.is_current` (with tooltip `"Added automatically on the next start or Re-index once Stellaris has written fresh logs/script_documentation/"`), or **`No script docs`** slate badge when not `s.is_current`
       - `Captured {formatWhen(s.captured_at)} · {formatBytes(s.size)}`
       - **`Delete`** button: disabled when `readOnly || busy !== null || s.is_current || data.vanilla_snapshot_capturing` (with `title="The currently installed game version is kept automatically"` when `s.is_current`). Prompts `window.confirm` before calling `api.deleteVanillaSnapshot(s.snapshot_id)`.

### Step 5: Tests

1. **`tests/test_vanilla_snapshots.py`:**
   - `CodexState._reindex_unlocked` refreshes `self.paths.game_version` when `launcher-settings.json` changes, and preserves the existing `self.paths.game_version` when `read_game_version` returns `None`. (Note: reindex now populates `game_version` for hand-built `StellarisPaths` lacking it; re-check `tests/test_cli.py`.)
   - Trigger wiring tests on a back-dated fixture joining the `codex-vanilla-snapshot` thread by name: (a) `defer_index=True, auto_snapshot_vanilla=None` produces the zip after indexing turns ready without holding `CodexState._lock`; (b) synchronous `POST /api/reindex` does the same; (c) `read_only=True` and `defer_index=False` never start the thread.
   - `GET /api/backups` returns all 6 new vanilla-snapshot keys with `is_current` and `vanilla_snapshot_status`.
   - `DELETE /api/backups/vanilla-snapshots/{snapshot_id}`: `409` on `is_current`, `409` while `is_capturing()` is `True`, `403` on `read_only`, `400` on invalid key, `404` on missing, `500` on `PermissionError`/`OSError`, `200` deleting older version.
   - `entry.stat()` `OSError` and subdirectory `os.scandir()` `OSError` (via `monkeypatch` on `os.scandir`) are counted in `skipped_file_count` and `warnings`.
2. **`tests/test_api.py`:**
   - Add `("DELETE", "/api/backups/vanilla-snapshots/{snapshot_id}")` to ordered `expected_api_routes` and update route/operationId counts `86` → `87`.
   - Pass `auto_snapshot_vanilla=False` in existing `defer_index=True` test helpers only if needed to prevent background capture racing with `tmp_path` teardown.
3. **`web/src/__tests__/BackupsModal.test.tsx`:**
   - Update `payload()` fixture with the 6 new `BackupsResponse` keys and mock `deleteVanillaSnapshot`.
   - Test rendering **Vanilla game snapshots** list, `Current version` badge + disabled Delete on current, `Script docs` / `Script docs pending` (current) / `No script docs` (non-current), `Capturing current game version…` pill + 2s polling stopping once `vanilla_snapshot_capturing` flips `false`, `skipped_game_running` empty-state note, and confirmation + `deleteVanillaSnapshot` call on older versions.
4. **`web/src/__tests__/App.test.tsx`:**
   - Update the `BackupsResponse` fixture around line `4082-4097` with the 6 new keys (confirm `getBackups` is still called once for the non-capturing fixture).

### Step 6: Documentation & Rebuilt Static Bundle

1. **`CHANGELOG.md`:** Add entry under `## [Unreleased]` for automatic vanilla version snapshots and viewing/pruning them inside **Backups**.
2. **`README.md`:**
   - Add bullet under **Features** (mentioning automatic background capture in `<data_root>/vanilla_snapshots/` and viewing/pruning in **Backups**).
   - Add `vanilla_snapshots/` to the `--data-root` row (`README.md:213`).
   - Add `vanilla_snapshots/` to the **Not backed up** list (`README.md:239`).
   - Add `vanilla_snapshots.py` to the module tree if present.
3. **`ARCHITECTURE.md`:** Mention `vanilla_snapshots.py` and `<data_root>/vanilla_snapshots/<version>-<build>.zip`.
4. Rebuild `stellaris_codex/static/` via `npm run build --prefix web` and commit.

---

## Verification Commands

Run sequentially (never run pytest while npm build runs):

```bash
ruff check stellaris_codex tests
python -m pytest -q
npm run lint --prefix web
npm test --prefix web
(cd web && npx tsc --noEmit)
npm run build --prefix web
```
