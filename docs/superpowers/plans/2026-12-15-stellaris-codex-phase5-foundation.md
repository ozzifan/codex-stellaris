# Phase 5 Implementation Plan: Foundation & First-Run UX

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Work inside a dedicated worktree `.worktrees/phase5-foundation` on branch `feat/phase5-foundation`.

**Goal:** Split `stellaris_codex/api/app.py` into clean FastAPI modules, make server startup non-blocking (`defer_index=True`) with live `/api/status` indexing progress polling, and add a Vitest frontend smoke test suite wired into CI.

**Spec:** [2026-12-15-stellaris-codex-phase5-foundation-design.md](../specs/2026-12-15-stellaris-codex-phase5-foundation-design.md)

---

### Task 1: Pre-Refactor API Safety Net (`tests/test_api.py`)
**Files:**
- Modify: `tests/test_api.py`

**Steps:**
1. Add `test_api_route_table_order_and_operation_ids` asserting:
   - All 46 `/api/*` `(method, path)` pairs are registered in `create_app(...)`.
   - Route-order invariants hold (`/api/playsets/paradox` precedes `/api/playsets/{slug}`, `/api/patches/history` precedes `/api/patches/{slug}`, SPA fallback `/{full_path:path}` is last).
2. Add `test_patch_entry_crud_and_sync_reindex` covering the 5 previously untested patch handlers (`get_patch`, `update_patch`, `create_patch_entry`, `update_patch_entry`, `delete_patch_entry`) and synchronous `POST /api/reindex` (`200 OK`, returns status payload).
3. Run `pytest tests/test_api.py -v` and verify all tests pass before any refactoring.
4. Commit (`test(api): add route-table inventory and patch CRUD/reindex safety net`).

---

### Task 2: Extract `schemas.py`, `deps.py`, `state.py` & Update `measure_index_timing.py`
**Files:**
- Create: `stellaris_codex/api/schemas.py`
- Create: `stellaris_codex/api/deps.py`
- Create: `stellaris_codex/api/state.py`
- Modify: `stellaris_codex/api/app.py` (re-export `CodexState` & import from new modules)
- Modify: `tools/agent/measure_index_timing.py` (patch `stellaris_codex.api.state` instead of `stellaris_codex.api.app`)
- Modify: `tests/test_api.py`

**Steps:**
1. Write unit tests in `tests/test_api.py` for `CodexState(defer_index=True)` progress transitions (`idle` -> `indexing` (`vanilla`, `mods`, `resolving`) -> `ready`), `_index_pause_event` seam, `report_progress=False` leaving `IndexingProgress` unchanged during `resolve_active()`, and stale `*.tmp` cleanup in `cache_dir`.
2. Run `pytest tests/test_api.py -v` to confirm failure.
3. Extract:
   - `stellaris_codex/api/schemas.py`: all Pydantic request/payload classes.
   - `stellaris_codex/api/deps.py`: `_patch_http_errors()`, `_serialize_conflict()`, and `resolve_paradox_status_fn()` (dynamically resolving `sys.modules.get("stellaris_codex.api.app")` fallback so submodules never import `api.app` at top level).
   - `stellaris_codex/api/state.py`: `IndexingProgress`, `CodexState` (keeping `_serialize_mod`, `loca_store`/`tech_graph` epoch caches, stale `*.tmp` sweep, `defer_index`, `start_background_reindex`, `is_indexing()`, `has_ready_index()`, `indexing_payload()`, `resolve_active(..., report_progress=False)`, `_index_pause_event` seam, and concise stderr phase logging for CLI `--check`/`--validate`).
4. Update `stellaris_codex/api/app.py` to import and re-export `CodexState` and `get_paradox_process_status`.
5. Update `tools/agent/measure_index_timing.py` lines 63–87 to target `stellaris_codex.api.state`.
6. Run `pytest -v`.
7. Commit (`refactor(api): extract schemas, deps, and CodexState with IndexingProgress`).

---

### Task 3: Split FastAPI Routers, Readiness Gate & Background Reindex
**Files:**
- Create: `stellaris_codex/api/routers/__init__.py`
- Create: `stellaris_codex/api/routers/system.py`
- Create: `stellaris_codex/api/routers/playsets.py`
- Create: `stellaris_codex/api/routers/conflicts.py`
- Create: `stellaris_codex/api/routers/patches.py`
- Create: `stellaris_codex/api/routers/validate.py`
- Create: `stellaris_codex/api/routers/catalog.py`
- Modify: `stellaris_codex/api/app.py`
- Modify: `tests/test_api.py`

**Steps:**
1. Write API tests in `tests/test_api.py` covering:
   - `create_app(..., defer_index=True)` with `_index_pause_event` holding `"indexing"`:
     - `GET /api/status` returns `200` with `indexing.state == "indexing"`.
     - `GET /api/system/paradox-status` returns `200`.
     - Data routes (e.g. `GET /api/mods`, `GET /api/catalog/categories`, `POST /api/playsets/{slug}/apply`) return `503 Service Unavailable`.
     - `POST /api/reindex` returns `409 Conflict` while indexing.
     - Releasing `_index_pause_event` transitions to `indexing.state == "ready"` and routes return `200`.
   - Failed initial index (`state == "error"`, `has_ready_index() == False`): data routes return `503` (not `200` with empty `WorldIndex`), while `POST /api/reindex?background=true` returns `202 Accepted` and recovers.
2. Run `pytest tests/test_api.py -v` to confirm failure.
3. Move the 46 `/api/*` handlers (preserving exact handler function names, route paths, and registration order) into the 6 router modules under `stellaris_codex/api/routers/`.
4. Slim `stellaris_codex/api/app.py` to `create_app(...)` with:
   - CSRF middleware
   - Readiness gate middleware (`503` while `state.is_indexing()` or pre-ready `"error"`, exempting `GET /api/status`, `GET /api/system/paradox-status`, and `POST /api/reindex`)
   - 5s Paradox status TTL cache + router mounting + static SPA fallback
   - Update `POST /api/reindex` in `routers/system.py` for `background: bool = Query(default=False)` (`200` sync, `202` background, `409` if already indexing).
5. Run `pytest -v` (verify all 46-route inventory, OpenAPI `operationId`, and readiness tests pass).
6. Commit (`refactor(api): split routes into FastAPI routers and add 503 readiness gate`).

---

### Task 4: Non-Blocking CLI Startup & Port-Wait Browser Launch
**Files:**
- Modify: `stellaris_codex/cli.py`
- Modify: `tests/test_env.py` (or `tests/test_cli.py`)

**Steps:**
1. Write unit tests covering:
   - Server mode calls `create_app(..., defer_index=True)`.
   - Port-wait helper (`_open_browser_when_ready(host, port, url)`) waits until `socket.create_connection` succeeds before invoking `webbrowser.open(url)`, and times out cleanly if the port never opens.
   - `--check` and `--validate` continue calling synchronous `CodexState` without `defer_index=True`.
2. Run pytest on the new tests to confirm failure.
3. Implement `defer_index=True` and `_open_browser_when_ready(...)` in `stellaris_codex/cli.py`.
4. Run `pytest -v`.
5. Commit (`feat(cli): launch server non-blocking and open browser once listening`).

---

### Task 5: Frontend `IndexingProgressCard` & `ReadinessGate`
**Files:**
- Modify: `web/src/api/types.ts`
- Modify: `web/src/api/client.ts`
- Create: `web/src/components/IndexingProgressCard.tsx`
- Modify: `web/src/App.tsx`
- Rebuild: `stellaris_codex/static/`

**Steps:**
1. Add `IndexingProgressDto` (`state`, `phase`, `completed_layers`, `total_layers`, `current_layer_name`, `elapsed_ms`, `error`) and optional `indexing?: IndexingProgressDto` on `StatusResponse` in `web/src/api/types.ts`.
2. Update `api.reindex(full = false, background = false)` in `web/src/api/client.ts` to pass `?full=...&background=...`.
3. Create `web/src/components/IndexingProgressCard.tsx`:
   - Indeterminate progress bar for `descriptors`, `vanilla`, and `resolving` phases; determinate `completed_layers / total_layers` bar for `mods`.
   - Displays current layer name, elapsed timer, and a clear **Retry Index** button when `state === "error"`.
4. Update `web/src/App.tsx`:
   - Lift `ReadinessGate` **above** the `?view=tech-whiteboard` branch so both `MainApp` and pop-out `?view=tech-whiteboard` tabs wait for `indexing.state === "ready"` via `400ms` `/api/status` polling before mounting.
   - Update TopBar **Re-index** handler to trigger `api.reindex(full, true)` so background re-index enters the live progress screen smoothly.
5. Run `cd web && npx tsc --noEmit && npm run build` (and remove `web/tsconfig.tsbuildinfo` if created).
6. Commit (`feat(web): add live indexing progress screen and readiness gate`).

---

### Task 6: Frontend Vitest Smoke Suite, CI Workflow & Final Verification
**Files:**
- Modify: `web/package.json` & `web/package-lock.json`
- Create: `web/vitest.config.ts`
- Create: `web/src/test/setup.ts`
- Create: `web/src/__tests__/App.test.tsx`
- Create: `web/src/__tests__/Views.test.tsx`
- Modify: `.github/workflows/ci.yml`
- Rebuild: `stellaris_codex/static/` (if needed)

**Steps:**
1. Install pinned devDependencies in `web/`:
   `npm install -D vitest@^3.2.4 @testing-library/react@^16.3.0 @testing-library/dom@^10.4.0 @testing-library/jest-dom@^6.6.3 jsdom@^26.0.0`
   and add `"test": "vitest run"` to `web/package.json`.
2. Create `web/vitest.config.ts` using `mergeConfig(viteConfig, defineConfig({ test: { environment: "jsdom", setupFiles: ["./src/test/setup.ts"] } }))` and `web/src/test/setup.ts` importing `@testing-library/jest-dom/vitest`.
3. Write smoke tests:
   - `web/src/__tests__/App.test.tsx`:
     - Indexing progress screen renders while `indexing.state === "indexing"` and transitions to main workspace on `"ready"`.
     - `?view=tech-whiteboard` renders `TechWhiteboardView` without calling `api.getParadoxStatus()`.
     - Tab switching clears open drawers.
   - `web/src/__tests__/Views.test.tsx`:
     - `CatalogView` collapses **Other Folders** by default and expands on click.
     - `TechWhiteboardView` focus mode (`?view=tech-whiteboard&tech=tech_a`) hides empty Tier columns.
     - `LoadOrderView` & `ConflictsView` render cleanly with mocked API payloads.
4. Update `.github/workflows/ci.yml` `web` job to run `npm test` before `npx tsc --noEmit && npm run build`.
5. Run full verification:
   - `cd web && npm test && npx tsc --noEmit && npm run build`
   - `pytest -v`
   - `python run.py --check --data-root "E:\Projects\Stellaris Codex"`
   - Check `git status --short` is clean (remove `web/tsconfig.tsbuildinfo` if created).
6. Commit (`test(web): add Vitest smoke suite and wire into CI`).
