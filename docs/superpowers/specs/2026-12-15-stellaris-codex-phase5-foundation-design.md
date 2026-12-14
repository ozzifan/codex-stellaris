# Sub-project 5: Foundation & First-Run UX — Design Specification

**Date:** 2026-12-15
**Status:** Revised after external review by GLM (awaiting user approval)
**Parent Project:** Stellaris Codex (`E:\Projects\Stellaris Codex`)
**Roadmap Context:** Phases 5–8 (Phase 5: Foundation & First-Run UX → Phase 6: Script Breakage & Reference Impact Analyzer → Phase 7: Field-Level 3-Way Smart Merge → Phase 8: Load-Order Safety & Productivity)

---

## Goal

Establish a clean, maintainable foundation before adding Phase 6–8 features and fix the cold-start terminal delay (`~66s` OS-cold / `~36s` OS-warm / `~6.6s` warm) for open-source users:

1. **Modularize `stellaris_codex/api/app.py`** (~2,039 lines) into focused state, schema, dependency, and `APIRouter` modules with zero breaking API/CLI/test changes.
2. **Non-blocking startup & live indexing progress** (Approach A — polling `GET /api/status`) so `stellaris-codex` / `python run.py` binds and opens the browser in ~1 second and streams live progress while indexing runs in a background thread.
3. **Frontend Vitest smoke test suite** (`web/src/__tests__/`) wired into `.github/workflows/ci.yml` so UI regressions are caught in CI alongside `pytest` and `tsc --noEmit`.

---

## 1. Backend Modularization (`stellaris_codex/api/`)

Split the monolithic `stellaris_codex/api/app.py` into focused modules while keeping public entry points compatible:

```
stellaris_codex/api/
├── __init__.py
├── app.py          # Thin FastAPI factory, middleware, router mounting, static SPA serving, re-exports
├── state.py        # CodexState, IndexingProgress, background reindex, lazy epoch-guarded Catalog/TechGraph caches
├── schemas.py      # All Pydantic request/payload models
├── deps.py         # _patch_http_errors(), _serialize_conflict(), shared FastAPI helpers
└── routers/
    ├── __init__.py
    ├── system.py   # /api/status, /api/system/paradox-status, /api/reindex, /api/launch
    ├── playsets.py # /api/mods*, /api/playsets*, /api/steam*
    ├── conflicts.py# /api/conflicts*
    ├── patches.py  # /api/patches* (including /tech-layout and /deploy)
    ├── validate.py # /api/validate*
    └── catalog.py  # /api/catalog*
```

### Backward-Compatibility & Circular-Import Guarantees
- `stellaris_codex.api.app` continues to export `create_app`, `CodexState`, and `get_paradox_process_status`.
- **No circular imports:** `state.py`, `deps.py`, `schemas.py`, and `routers/*.py` must **never** import `stellaris_codex.api.app` at module top level.
- Any router/state helper calling `get_paradox_process_status()` resolves it dynamically at call time (`sys.modules.get("stellaris_codex.api.app")`) with fallback to `stellaris_codex.playsets.paradox_sync.get_paradox_process_status`, so `monkeypatch.setattr("stellaris_codex.api.app.get_paradox_process_status", ...)` in `tests/test_api.py` continues to work.
- `_serialize_mod` remains a method on `CodexState` (since it reads `self.acf_installed_times`, `self.acf_latest_times`, and `self.paths`); `deps.py` holds `_patch_http_errors()` and `_serialize_conflict()`.
- `tools/agent/measure_index_timing.py` is updated in the same change to patch `build_or_load_layer_manifest` and `resolve_world_index` on `stellaris_codex.api.state` instead of `stellaris_codex.api.app`.
- All 46 existing `/api/*` routes keep their exact URL paths, HTTP methods, route-registration order (`/api/playsets/paradox` before `/api/playsets/{slug}`, `/api/patches/history*` before `/api/patches/{slug}`, SPA fallback `/{full_path:path}` last), handler function names (preserving OpenAPI `operationId`s), and JSON payloads—except for the additive `indexing` field on `GET /api/status` and `202 Accepted` when calling `POST /api/reindex?background=true`.

### Pre-Refactor Safety Net
Before moving code out of `api/app.py`, add tests in `tests/test_api.py` locking down:
- Full route table inventory (`method` + `path` in order for all 46 `/api/*` routes) and OpenAPI schema stability.
- The 5 previously uncovered patch handlers (`get_patch`, `update_patch`, `create_patch_entry`, `update_patch_entry`, `delete_patch_entry`).
- Sync `POST /api/reindex` returning `200`.

---

## 2. Non-Blocking Startup & Live Indexing Progress (Approach A)

### 2.1 `IndexingProgress` & `CodexState`
In `stellaris_codex/api/state.py`:

```python
@dataclass
class IndexingProgress:
    state: Literal["idle", "indexing", "ready", "error"] = "idle"
    phase: Literal["idle", "descriptors", "vanilla", "mods", "resolving", "ready", "error"] = "idle"
    completed_layers: int = 0
    total_layers: int = 0
    current_layer_name: str = ""
    started_at: float | None = None
    elapsed_ms: int = 0
    error: str | None = None
```

- `CodexState.__init__(..., defer_index: bool = False)`:
  - Sweeps any stale `*.tmp` files left in `self.cache_dir` from interrupted daemon runs before indexing.
  - Runs `_refresh_descriptors()`, `_load_acf_times()`, and `_init_active_playset()`.
  - When `defer_index=False` (default for tests, `--check`, `--validate`), runs `self.reindex(full=force_rebuild)` synchronously as today, setting `state="ready"` and `_has_ready_index=True`.
  - When `defer_index=True` (used by `cli.py` when starting the web server), starts `self.start_background_reindex(full=force_rebuild)` on a daemon `threading.Thread` so `create_app()` returns immediately.
- **Scoped Progress Updates:**
  - `resolve_active(..., report_progress: bool = False)` only updates `IndexingProgress` when `report_progress=True` (called from `reindex()` / `start_background_reindex()`). Playset switches, clones, and patch deletions call `resolve_active()` with `report_progress=False` so they never trigger `state="indexing"` or flash the full-screen progress card.
  - During `reindex()`:
    1. `phase="vanilla"`, `current_layer_name="Stellaris (Vanilla)"` (indeterminate until vanilla manifest finishes).
    2. `phase="mods"`, `total_layers=len(needed_mods)`, incrementing `completed_layers` and updating `current_layer_name=desc.name` before each mod manifest build.
    3. `phase="resolving"`, `current_layer_name="Resolving VFS & object conflicts"`.
    4. `phase="ready"` and `_has_ready_index = True` on completion (or `phase="error"`, `state="error"`, `error=str(exc)` on failure).
  - For `--check` / `--validate` / sync `reindex()`, log concise one-line phase progress to `stderr` so cold CLI runs aren't silent.
- **Thread-Safety & Deterministic Test Seam:**
  - `state.is_indexing()` checks `progress.state == "indexing"` under a lightweight `_progress_lock` (never blocked by `state._lock`).
  - `state.has_ready_index()` returns whether at least one index has succeeded.
  - `state.start_background_reindex(full: bool = False) -> bool` atomically transitions `idle/ready/error -> indexing` and spawns the worker thread; returns `False` if already indexing.
  - Expose an optional `_index_pause_event: threading.Event | None = None` seam on `CodexState` so tests can deterministically hold indexing in `"indexing"` to verify `503` gating and `409` concurrency without timing races.

### 2.2 Server Readiness Gate & Endpoints
- **`GET /api/status`**:
  - Always returns `200 OK` (even while indexing or in error), adding `"indexing": state.indexing_payload()` to the response object.
- **`GET /api/system/paradox-status`**:
  - Always returns `200 OK` (preserving the 5-second TTL cache).
- **Readiness Gate Middleware (in `api/app.py`)**:
  - When `state.is_indexing()` is `True` **or** (`state.progress.state == "error"` and `not state.has_ready_index()`), all `/api/*` requests **except** `GET /api/status`, `GET /api/system/paradox-status`, and `POST /api/reindex` return `503 Service Unavailable`:
    ```json
    {"detail": "Indexing in progress", "indexing": { ... }}
    ```
    (with `"Indexing failed"` in `detail` when `state == "error"`). This prevents serving an empty `WorldIndex` after a failed cold start while still allowing `POST /api/reindex` to retry.
- **`POST /api/reindex`**:
  - Exempt from the `503` readiness gate.
  - Accepts `full: bool = Query(default=False)` and `background: bool = Query(default=False)`.
  - If `state.is_indexing()` is already `True`, returns `409 Conflict`.
  - When `background=False` (default), runs synchronously and returns `200 OK` with `state.status_payload()`.
  - When `background=True` (used by the web UI **Re-index** and **Retry** buttons), starts background reindex and returns `202 Accepted` with `state.status_payload()`.

### 2.3 CLI (`stellaris_codex/cli.py`)
- Server mode passes `defer_index=True` to `create_app(paths=paths, data_root=args.data_root, force_rebuild=args.rebuild, defer_index=True)`, finds an available port, spawns a port-wait thread that polls `socket.create_connection((connect_host, port))` (up to 5s) before calling `webbrowser.open(url)`, and runs `uvicorn.run(...)`.
- `--check` and `--validate` keep synchronous execution.

### 2.4 Frontend (`web/src/App.tsx` & `web/src/api/`)
- Add `IndexingProgressDto` to `web/src/api/types.ts` and `indexing?: IndexingProgressDto` on `StatusResponse`.
- Update `api.reindex(full, background)` in `web/src/api/client.ts` to support `background?: boolean` (TopBar **Re-index** triggers `background = true`).
- Lift the readiness check **above** the `?view=tech-whiteboard` branch in `App.tsx` (so both `MainApp` and pop-out `?view=tech-whiteboard` tabs wait cleanly for readiness instead of hitting `503`):
  - On mount (and when triggered by a background re-index), call `api.getStatus()`.
  - While `indexing.state === "indexing"`, render a clean full-screen **IndexingProgressCard** polling `api.getStatus()` every `400ms`:
    - Uses an **indeterminate** animated progress bar during `descriptors`, `vanilla`, and `resolving` phases (since vanilla/resolve dominate cold time).
    - Uses a **determinate** `completed_layers / total_layers` progress bar during the `mods` phase, showing `current_layer_name` and elapsed time.
  - Once `indexing.state === "ready"`, render the target view (`TechWhiteboardView` or `MainApp` calling `refreshAll()`).
  - If `indexing.state === "error"`, display the error message and a **Retry Index** button (`api.reindex(false, true)`).

---

## 3. Frontend Smoke Tests (`web/`) & CI

- Pin Node-18/20/22/24-compatible devDependencies in `web/package.json`:
  - `vitest`: `^3.2.4`
  - `@testing-library/react`: `^16.3.0`
  - `@testing-library/dom`: `^10.4.0`
  - `@testing-library/jest-dom`: `^6.6.3`
  - `jsdom`: `^26.0.0`
- Add `"test": "vitest run"` script to `web/package.json`.
- Create `web/vitest.config.ts` using `mergeConfig(viteConfig, defineConfig({ test: { environment: "jsdom", setupFiles: ["./src/test/setup.ts"] } }))` so the React plugin is inherited, and place `web/src/test/setup.ts` inside `src/` so `tsconfig.json` includes `@testing-library/jest-dom/vitest` matcher types cleanly.
- Add focused smoke tests with mocked `api.*` calls under `web/src/__tests__/`:
  1. `App.test.tsx`:
     - Renders the live indexing progress screen when `api.getStatus()` reports `indexing.state === "indexing"`, then transitions to the main Load Order workspace once polling returns `"ready"`.
     - Short-circuits `?view=tech-whiteboard` directly to `TechWhiteboardView` once ready without calling `api.getParadoxStatus()`.
     - Switching tabs clears open inspector/diff drawers.
  2. `Views.test.tsx`:
     - `CatalogView`: renders curated categories with **Other Folders** collapsed by default and expands on click.
     - `TechWhiteboardView`: in focus mode (`?view=tech-whiteboard&tech=tech_a`), hides empty Tier columns.
     - `LoadOrderView` & `ConflictsView`: render key headings/rows cleanly with mocked payloads.
- Update `.github/workflows/ci.yml` `web` job to run `npm test` before `npx tsc --noEmit` and `npm run build`.

---

## 4. Verification Criteria

- All existing 66+ Python tests pass unchanged (plus new route-table, untested patch handler, sync reindex, `defer_index=True`, `503` gating, `409` concurrent reindex, error-state gate, and progress-transition tests).
- Measured browser startup reaches first `200 /api/status` in `~1s` (within ~1.5s budget) while background indexing completes without blocking UI rendering.
- `cd web && npm test && npx tsc --noEmit && npm run build` passes with 0 errors and updates `stellaris_codex/static/`.
- `python run.py --check` exits `0`.
- `git status --short` clean with zero personal paths or untracked build artifacts.
