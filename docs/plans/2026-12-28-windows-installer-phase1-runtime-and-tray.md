# Windows Installer Phase 1 — Runtime Helpers, MinGit Discovery & Tray Launcher

**Date:** 2026-12-28
**Phase:** 1 of 4
**Spec:** `docs/specs/2026-12-28-windows-installer-design.md`

**Goal:** Add frozen-bundle path resolution, bundled MinGit discovery with windowless Git execution, optional `windows`/`windows-build` packaging extras, shared CLI/tray startup setup, `.gitignore` entries for build/tray outputs, and a cross-platform-importable Windows system-tray launcher with single-instance mutex handoff and isolated headless `--smoke` mode.

## Constraints

- Python 3.11+ syntax; Ruff (`line-length = 120`, `target-version = "py311"`) passes on `stellaris_codex` and `tests`.
- Core `pyproject.toml` `dependencies` do not change.
- `stellaris_codex/tray.py` must NOT import `pystray` or `PIL` at module top level, and must guard all `ctypes.windll` / `os.startfile` calls behind `sys.platform == "win32"`.
- `pytest` runs cleanly under CI's `pip install -e ".[dev]"` on both Linux and Windows with no `pystray`/`Pillow` installed.
- `--smoke` mode never touches the real Stellaris user/game/workshop folders and never shows modal dialogs.
- Do not change Stellaris Advisor's pinned import surface (`tests/test_stellaris_advisor_surface.py`) or Paradox launcher safety guards.

## Files

- Create: `stellaris_codex/runtime.py`
- Modify: `stellaris_codex/api/app.py` (lines 135-145)
- Modify: `stellaris_codex/env.py` (lines 114-125)
- Modify: `stellaris_codex/patch/workspace.py` (lines 122-151)
- Modify: `pyproject.toml` (lines 18-26)
- Modify: `stellaris_codex/cli.py` (lines 154-180)
- Create: `stellaris_codex/tray.py`
- Modify: `.gitignore`
- Create: `tests/test_runtime.py`
- Create: `tests/test_tray.py`

## Steps

### Step 1: Add `.gitignore` entries and `pyproject.toml` optional extras

1. In `.gitignore`, add:
   - `/runtime.json`
   - `/logs/`
   - `/dist/`
   - `/build/`
2. In `pyproject.toml` under `[project.optional-dependencies]`, keep `dev` unchanged and add:
   ```toml
   windows = [
       "pystray>=0.19",
       "Pillow>=10.0",
   ]
   windows-build = [
       "pyinstaller>=6.0",
       "packaging>=23",
   ]
   ```

### Step 2: Create `stellaris_codex/runtime.py` and wire call sites

1. Create `stellaris_codex/runtime.py` with:
   - `is_frozen() -> bool`: returns `bool(getattr(sys, "frozen", False))`.
   - `bundle_dir() -> Path`: when `is_frozen()`, returns `Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))`; otherwise `Path(__file__).resolve().parent.parent`.
   - `install_dir() -> Path`: when `is_frozen()`, returns `Path(sys.executable).resolve().parent`; otherwise `Path(__file__).resolve().parent.parent`.
   - `bundled_git_path() -> Path | None`: checks `install_dir() / "mingit" / "cmd" / "git.exe"` and `bundle_dir() / "mingit" / "cmd" / "git.exe"`, returning the first existing file or `None`.
2. In `stellaris_codex/api/app.py`:
   - Resolve `static_dir` as `bundle_dir() / "stellaris_codex" / "static"` when `is_frozen()`, else `Path(__file__).resolve().parent.parent / "static"`.
3. In `stellaris_codex/env.py` (`_load_config`):
   - Only append `Path(__file__).resolve().parent.parent / "config.json"` when `not is_frozen()`. When frozen, installed users configure Codex via `<data_root>/config.json` (which survives upgrades and uninstalls), and `Path.cwd() / "config.json"` + `data_root / "config.json"` remain checked.
4. In `stellaris_codex/patch/workspace.py`:
   - `_require_git()`: when `is_frozen()`, check `bundled_git_path()` first and fall back to `shutil.which("git")`; when not frozen, check `shutil.which("git")` first and fall back to `bundled_git_path()`. Raise the existing `GitUnavailableError` if neither is found.
   - `_run_git()`: on Windows (`sys.platform == "win32"`), pass `creationflags=subprocess.CREATE_NO_WINDOW` to `subprocess.run(...)`.

### Step 3: Extract `prepare_cli_environment` in `stellaris_codex/cli.py`

Extract the shared startup logic from `cli.main()` into:
```python
def prepare_cli_environment(args: argparse.Namespace) -> StellarisPaths:
```
It:
1. Checks `chosen = args.data_root is not None or bool(os.environ.get("STELLARIS_DATA_ROOT", "").strip())`.
2. Sets `args.data_root = resolve_data_root(args.data_root)`.
3. Calls `discover_paths(game_dir=args.game_dir, user_dir=args.user_dir, workshop_dir=args.workshop_dir, data_root=args.data_root)`.
4. Appends `legacy_data_warning(args.data_root)` to `paths.errors` when not `chosen`.
5. Calls `normalize_target_game_version(args.target_version)` (raising `ValueError` on invalid input so `cli.main()` prints to `stderr` and returns `2`, and `tray.main()` logs and handles cleanly).

Keep `cli.main()` behavior identical.

### Step 4: Create `stellaris_codex/tray.py`

Implement `stellaris_codex/tray.py` with:
- Constants: `TRAY_MUTEX_NAME = r"Local\CodexStellarisTrayMutex"`, `DEFAULT_MUTEX_POLL_TIMEOUT = 20.0`, `DEFAULT_MUTEX_POLL_INTERVAL = 0.1`.
- `ensure_stdio() -> None`: if `sys.stdout is None` or `sys.stderr is None`, replace the missing stream(s) with `open(os.devnull, "w", encoding="utf-8")`.
- `configure_logging(data_root: Path) -> Path`: creates `<data_root>/logs/`, attaches a UTF-8 `RotatingFileHandler` (1 MB, 3 backups) at `<data_root>/logs/codex.log` to the `stellaris_codex` and `uvicorn` loggers (avoiding duplicate handlers on repeated calls), and returns `log_path`.
- `runtime_state_path(data_root: Path) -> Path`: returns `data_root / "runtime.json"`.
- `write_runtime_state(data_root: Path, url: str, pid: int | None = None) -> Path`: writes `{"pid": os.getpid() if pid is None else pid, "url": url}` using `stellaris_codex.utils.atomic_write_json`.
- `read_runtime_state(data_root: Path) -> dict[str, Any] | None`: parses `runtime.json` and returns `None` on missing, unparsable, truncated, or malformed data.
- `remove_runtime_state(data_root: Path) -> None`: unlinks `runtime.json` ignoring `OSError`.
- `acquire_single_instance_mutex(name: str = TRAY_MUTEX_NAME) -> tuple[int | None, bool]`: on Windows, calls `CreateMutexW(None, False, name)` and checks `GetLastError() == 183` (`ERROR_ALREADY_EXISTS`); returns `(handle, already_running)`. Off Windows, returns `(None, False)`.
- `release_single_instance_mutex(handle: int | None) -> None`: on Windows, calls `CloseHandle(handle)` if not `None`.
- `show_message_box(title: str, message: str, *, error: bool = False) -> None`: on Windows, calls `MessageBoxW(None, message, title, flags)`; off Windows, logs the message.
- `handle_existing_instance(data_root: Path, *, timeout: float = DEFAULT_MUTEX_POLL_TIMEOUT, poll_interval: float = DEFAULT_MUTEX_POLL_INTERVAL) -> bool`: polls `read_runtime_state(data_root)` until `timeout`; accepts a record only when `GET <url>/api/status` via `httpx.Client(trust_env=False)` returns HTTP `200` JSON (matching `run_smoke_check`, so a foreign process reusing a stale port is ignored), then calls `webbrowser.open(url)` and returns `True`; otherwise returns `False`.
- `_build_parser() -> argparse.ArgumentParser`: accepts `--port` (default `8765`), `--data-root`, `--game-dir`, `--user-dir`, `--workshop-dir`, `--target-version`, `--rebuild`, `--no-open`, `--smoke`.
- `_start_server_thread(app, host: str, port: int) -> tuple[uvicorn.Server, threading.Thread]`: creates `uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_config=None, log_level="info"))` and starts `server.run` on a daemon thread.
- `_wait_for_port(host: str, port: int, timeout: float = 10.0) -> bool`: waits until TCP connect succeeds.
- `run_smoke_check(app, host: str, port: int) -> int`: starts server on `host`/`port`; if `_wait_for_port` returns `False` (or the server thread exits early), stops the thread, logs the failure, and returns `1`. Otherwise uses `httpx.Client(trust_env=False)` to request `GET /api/status` (asserting HTTP `200` and JSON body) and, when `bundle_dir() / "stellaris_codex" / "static" / "index.html"` exists (or `is_frozen()`), `GET /` (asserting HTTP `200` HTML), sets `server.should_exit = True`, joins thread (up to 5 s), returns `0` on success or logs traceback and returns `1` on failure.
- `_load_tray_image()`: lazily imports `PIL.Image` and `PIL.ImageDraw`, loads `bundle_dir() / "packaging" / "windows" / "codex.ico"` if present, otherwise renders a simple 64×64 dark-navy / amber-circle fallback icon.
- `_run_tray_icon(url: str, data_root: Path, log_path: Path, on_quit: Callable[[], None]) -> None`: lazily imports `pystray`, creates icon with tooltip `f"Codex: Stellaris ({url})"` and menu items **Open Codex** (default), **Open Data Folder** (`os.startfile` on win32), **View Log** (`os.startfile` on win32), separator, **Quit**.
- `main(argv: list[str] | None = None) -> int`:
  1. Calls `ensure_stdio()` and parses args.
  2. One shared top-level `try/except Exception` startup handler covers both modes: logs the full traceback to `codex.log` (when logging is configured), calls `show_message_box(..., error=True)` with the log path **only when `not args.smoke`**, and returns `1`.
  3. In `--smoke` mode: forces missing `game_dir`/`user_dir`/`workshop_dir` under `<data_root>/smoke_empty/` when those flags were not explicitly supplied, configures logging, prepares environment (catching `ValueError` → log & return `2`), creates `app` with `defer_index=True`, finds a port starting at `args.port`, calls `run_smoke_check`, never acquires mutex, never opens browser, never shows any dialog.
  4. Normal tray mode: resolves `data_root` & configures logging, acquires mutex. If `already_running`: calls `handle_existing_instance(data_root)`; if `False`, shows info `MessageBoxW` (*"Codex: Stellaris is already running (or still starting). Check the system tray."*), releases handle, and returns `0`. If mutex owned: prepares environment (catching `ValueError` → log, `show_message_box(..., error=True)`, release mutex, return `2`), creates `app` (`defer_index=True`), picks port, starts server thread, waits for readiness via `_wait_for_port` (if `False` or thread exited, routes to startup-failure path: log, stop thread, `show_message_box(..., error=True)`, return `1` — never writes `runtime.json` or opens browser). Otherwise overwrites any stale `runtime.json` with `write_runtime_state`, optionally opens browser (`_open_browser_when_ready`), runs tray icon. On Quit or finally: sets `server.should_exit = True`, joins thread up to 5 s, removes `runtime.json`, releases mutex.

### Step 5: Write unit tests

1. `tests/test_runtime.py`:
   - `test_runtime_unfrozen_defaults`
   - `test_runtime_frozen_meipass_vs_install_dir` (covers `mingit` under `install_dir` and fallback under `_MEIPASS`)
   - `test_create_app_uses_frozen_static_dir` (constructs `create_app` with isolated `paths` and `data_root=tmp_path`, never touching real game/user/workshop folders)
   - `test_load_config_omits_package_root_when_frozen` (monkeypatches `env.__file__` to `<tmp>/pkg/stellaris_codex/env.py`, creates `<tmp>/pkg/config.json`, calls the real `_load_config` bypassing `conftest.py`'s stub, and asserts it is read when unfrozen and ignored when frozen)
   - `test_workspace_prefers_bundled_git_when_frozen_and_hides_console` (covers frozen preference, unfrozen `shutil.which` preference, and `CREATE_NO_WINDOW` on `win32`)
2. `tests/test_tray.py`:
   - `test_tray_importable_without_pystray_or_pillow`
   - `test_ensure_stdio_and_configure_logging_with_none_streams`
   - `test_invalid_target_version_smoke_with_none_stdio_returns_2`
   - `test_runtime_state_atomic_roundtrip_and_corrupt_handling`
   - `test_single_instance_polls_runtime_json_and_opens_url` (with a local HTTP handler answering `GET /api/status` 200 JSON)
   - `test_single_instance_timeout_returns_false_without_opening` (also covers a foreign TCP listener that does not serve `/api/status` 200 JSON)
   - `test_main_mutex_held_exits_before_create_app` (monkeypatches `acquire_single_instance_mutex` to return `(None, True)`, asserts `create_app` and `_start_server_thread` are never called and `0` is returned)
   - `test_main_mutex_free_overwrites_stale_runtime_json_and_cleans_up_on_quit` (pre-writes stale `runtime.json`, monkeypatches `acquire_single_instance_mutex` to return `(None, False)` and `_run_tray_icon` to call `on_quit()`, asserts `runtime.json` is overwritten while running and removed on quit)
   - `test_main_wait_for_port_failure_does_not_write_runtime_json` (returns `False` from `_wait_for_port`, asserts `runtime.json` is not written and `main` returns `1` after calling `show_message_box(..., error=True)`)
   - `test_smoke_mode_uses_isolated_missing_dirs_and_exits_zero`
   - `test_windows_mutex_acquire_and_duplicate` (`@pytest.mark.skipif(sys.platform != "win32", reason="Windows mutex")`)

### Step 6: Verify & commit

- Run `python -m pytest -q`
- Run `ruff check stellaris_codex tests`
- Commit all Phase 1 changes on `feat/windows-installer` with a clear commit message.
