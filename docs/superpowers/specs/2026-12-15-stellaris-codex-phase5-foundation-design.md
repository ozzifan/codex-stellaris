# Sub-project 5: Foundation & First-Run UX — Design Specification

**Date:** 2026-12-15
**Status:** Draft (awaiting user approval)
**Parent Project:** Stellaris Codex (`E:\Projects\Stellaris Codex`)
**Roadmap Context:** Phases 5–8 (Phase 5: Foundation & First-Run UX → Phase 6: Script Breakage & Reference Impact Analyzer → Phase 7: Field-Level 3-Way Smart Merge → Phase 8: Load-Order Safety & Productivity)

---

## Goal

Establish a clean, maintainable foundation before adding Phase 6–8 features and fix the cold-start terminal delay for open-source users:

1. **Modularize `stellaris_codex/api/app.py`** (~2,040 lines) into focused state, schema, dependency, and `APIRouter` modules with zero breaking API/CLI/test changes.
2. **Non-blocking startup & live indexing progress** (Approach A — polling `GET /api/status`) so `stellaris-codex` / `python run.py` opens the browser in under 1 second and streams live per-layer progress while indexing runs in the background.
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
├── deps.py         # _patch_http_errors(), _serialize_conflict(), _serialize_mod(), shared helpers
└── routers/
    ├── __init__.py
    ├── system.py   # /api/status, /api/system/paradox-status, /api/reindex, /api/launch
    ├── playsets.py # /api/mods*, /api/playsets*, /api/steam*
    ├── conflicts.py# /api/conflicts*
    ├── patches.py  # /api/patches* (including /tech-layout and /deploy)
    ├── validate.py # /api/validate*
    └── catalog.py  # /api/catalog*
```

### Backward-Compatibility Guarantees
- `stellaris_codex.api.app` continues to export `create_app`, `CodexState`, and `get_paradox_process_status`.
- All 46 existing `/api/*` routes, HTTP status codes, query/path parameter names, and JSON payloads remain identical.
- Any router helper calling `get_paradox_process_status()` resolves via `stellaris_codex.api.app.get_paradox_process_status` (or a thin delegate) so existing `monkeypatch.setattr("stellaris_codex.api.app.get_paradox_process_status", ...)` calls in `tests/test_api.py` continue to work without modification.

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
  - When `defer_index=False` (default for tests, `--check`, `--validate`), runs `self.reindex(full=force_rebuild)` synchronously as today, ending with `state="ready"`.
  - When `defer_index=True` (used by `cli.py` when starting the web server), initializes descriptors/playset metadata lightly or kicks off `self.start_background_reindex(full=force_rebuild)` on a daemon `threading.Thread` so `create_app()` returns immediately.
- During `reindex(...)`:
  - Updates `IndexingProgress` under a dedicated lightweight `_progress_lock` (never blocked by heavy I/O) as each step advances:
    1. `phase="descriptors"` (`_refresh_descriptors()` + `_load_acf_times()` + `_init_active_playset()`).
    2. `phase="vanilla"`, `current_layer_name="Stellaris (Vanilla)"`, `completed_layers=0`, `total_layers=1 + len(needed_mods)`.
    3. `phase="mods"`, incrementing `completed_layers` and updating `current_layer_name=desc.name` before each `build_or_load_layer_manifest(...)` call.
    4. `phase="resolving"`, `current_layer_name="Resolving VFS & object conflicts"`.
    5. `phase="ready"` on completion (or `phase="error"`, `state="error"`, `error=str(exc)` on failure).
- Thread-safety:
  - `state.is_indexing()` checks `progress.state == "indexing"` under `_progress_lock`.
  - `state.start_background_reindex(full: bool = False) -> bool` atomically transitions `idle/ready/error -> indexing` and spawns the worker thread; returns `False` if already indexing (used to return `409 Conflict` on duplicate `POST /api/reindex`).

### 2.2 Server Readiness Gate & Endpoints
- **`GET /api/status`**:
  - Always returns `200 OK` (even while indexing), adding `"indexing": state.indexing_payload()` to the response object.
  - While indexing, conflict/file/object counts safely reflect the current snapshot (`0` on cold boot until ready).
- **`GET /api/system/paradox-status`**:
  - Always returns `200 OK` (with the existing 5-second TTL cache).
- **Readiness Middleware (in `api/app.py`)**:
  - While `state.is_indexing()` is `True`, all `/api/*` requests **except** `GET /api/status` and `GET /api/system/paradox-status` return `503 Service Unavailable`:
    ```json
    {"detail": "Indexing in progress", "indexing": { ... }}
    ```
- **`POST /api/reindex`**:
  - Accepts `full: bool = Query(default=False)` and `background: bool = Query(default=False)`.
  - If `state.is_indexing()` is already `True`, returns `409 Conflict`.
  - When `background=False` (default, preserving test expectations), runs synchronously and returns `state.status_payload()`.
  - When `background=True` (used by the web UI **Re-index** button), starts background reindex and returns `202 Accepted` with `state.status_payload()`.

### 2.3 CLI (`stellaris_codex/cli.py`)
- Server mode passes `defer_index=True` to `create_app(paths=paths, data_root=args.data_root, force_rebuild=args.rebuild, defer_index=True)`, finds the port, opens the browser immediately, and runs `uvicorn.run(...)`.
- `--check` and `--validate` keep synchronous execution.

### 2.4 Frontend (`web/src/App.tsx` & `web/src/api/`)
- Add `IndexingProgressDto` to `web/src/api/types.ts` and optional `indexing?: IndexingProgressDto` on `StatusResponse`.
- Update `api.reindex(full, background)` in `web/src/api/client.ts` to accept `background?: boolean` (TopBar **Re-index** triggers `background = true`).
- In `MainApp` (`web/src/App.tsx`):
  - On mount (and when triggered by a background re-index), call `api.getStatus()` first.
  - If `status.indexing?.state === "indexing"`, display a clean full-screen **IndexingProgressCard** (showing phase label, `"completed_layers / total_layers layers"`, `current_layer_name`, animated progress bar, and elapsed timer) and poll `api.getStatus()` every `400ms`.
  - Once `status.indexing?.state === "ready"`, automatically clear the progress screen and run `refreshAll()` to populate all views.
  - If `status.indexing?.state === "error"`, display the error message and a **Retry Index** button (`POST /api/reindex?background=true`).

---

## 3. Frontend Smoke Tests (`web/`) & CI

- Add devDependencies to `web/package.json`: `vitest`, `@testing-library/react`, `@testing-library/jest-dom`, `jsdom`.
- Add `"test": "vitest run"` script to `web/package.json` and `web/vitest.config.ts` (`environment: "jsdom"`, setup file registering `@testing-library/jest-dom/vitest`).
- Add focused smoke tests with mocked `api.*` calls under `web/src/__tests__/`:
  1. `App.test.tsx`:
     - Renders the live indexing progress screen when `api.getStatus()` reports `indexing.state === "indexing"`, then transitions to the main Load Order workspace once polling returns `"ready"`.
     - Short-circuits `?view=tech-whiteboard` directly to `TechWhiteboardView` without calling `api.getParadoxStatus()`.
     - Switching tabs clears open inspector/diff drawers.
  2. `Views.test.tsx`:
     - `CatalogView`: renders curated categories with **Other Folders** collapsed by default and expands on click.
     - `TechWhiteboardView`: in focus mode (`?view=tech-whiteboard&tech=tech_a`), hides empty Tier columns.
     - `LoadOrderView` & `ConflictsView`: render key headings/rows cleanly with mocked payloads.
- Update `.github/workflows/ci.yml` `web` job to run `npm test` before `npx tsc --noEmit` and `npm run build`.

---

## 4. Verification Criteria

- All existing 66+ Python tests pass unchanged (plus new tests for `defer_index=True`, `503` readiness gating, `409` duplicate reindex, and progress transitions).
- `cd web && npm test && npx tsc --noEmit && npm run build` passes with 0 errors and updates `stellaris_codex/static/`.
- `python run.py --check` exits `0`.
- `git status --short` clean with zero personal paths or untracked build artifacts.
