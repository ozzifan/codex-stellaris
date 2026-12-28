# Windows Installer for Codex: Stellaris — Design Specification

**Date:** 2026-12-28
**Feature Slug:** `windows-installer`
**Workflow Kind:** `feature`
**Parent Project:** Codex: Stellaris (`stellaris_codex`)
**Status:** approved by the maintainer on 2026-12-28

---

## 1. Intent, Goals, Non-Goals & Anti-Goals

### Intent
Windows *Stellaris* players currently have to install Python 3.11+, clone or unpack the source tree, install packages via `pip`, install Git separately for Patch Builder, and run Codex from a terminal window. This design packages **Codex: Stellaris** as a self-contained, per-user Windows installer (`Codex-Stellaris-<version>-Setup.exe`) that requires no Python, Node.js, Git, or Administrator privileges, launches cleanly into the Windows system tray, and is built and attached automatically to every draft GitHub Release.

### Goals
- **One-click Windows install:** Per-user Inno Setup installer (`%LOCALAPPDATA%\Programs\Codex Stellaris`, no UAC prompt) with Start Menu shortcut, optional Desktop shortcut, optional CLI `PATH` registration, and clean Add/Remove Programs uninstall.
- **System-tray desktop experience:** `Codex Stellaris.exe` starts without a console window, runs the FastAPI/Uvicorn server in the background, opens the browser UI, provides a system-tray menu (*Open Codex*, *Open Data Folder*, *View Log*, *Quit*), and handles single-instance re-launches by opening the running server's URL instead of spawning a second server.
- **Zero external runtime dependencies:** Bundles Python, all runtime packages, the pre-built `stellaris_codex/static/` web UI, and a pinned, SHA-256-verified **MinGit** so Patch Builder works out of the box without system Git.
- **Shared-runtime CLI included:** Ships `codex-stellaris.exe` (console) alongside `Codex Stellaris.exe` (tray) sharing the same PyInstaller `_internal/` directory so `--check`, `--validate`, and `--data-root` work at negligible extra disk cost.
- **Automated draft release attachment:** A `windows-latest` job in `.github/workflows/release-draft.yml` builds, smoke-tests, and attaches `Codex-Stellaris-<version>-Setup.exe` and `SHA256SUMS.txt` to every draft GitHub Release, backed by a reproducible local build script.

### Non-Goals
- **No code signing yet:** Unsigned binaries trigger Windows Defender SmartScreen (*"Windows protected your PC"*). Release notes and README will document *"More info → Run anyway"* and SHA-256 verification; signing (e.g., SignPath.io or Azure Trusted Signing) can be added later without changing the packaging layout.
- **No auto-updater or update-check network call.**
- **No macOS or Linux binary installers** (source/`pip` install remains the supported path there).
- **No native WebView wrapper (`pywebview`/Tauri):** Keeps full browser functionality (including the pop-out Tech Whiteboard `/?view=tech-whiteboard` and external Workshop links).
- **No changes to Paradox launcher safety guards** (backups, running-process checks, read-only mode) or the Stellaris Advisor public import surface (`tests/test_stellaris_advisor_surface.py`).

### Anti-Goals
- **Never delete or overwrite `%LOCALAPPDATA%\StellarisCodex`** (user playsets, caches, backups, patch workspace) during install, upgrade, or uninstall.
- **Never require `pystray`, `Pillow`, or `PyInstaller` for standard `pip install`, Linux/macOS installs, or CI's `.[dev]` test run** — keep them in optional dependency extras and import them lazily.
- **Never download unverified binaries in CI or local builds** — MinGit must be pinned to a specific version URL with a hard SHA-256 verification check.
- **Never flash black console windows** when Patch Builder invokes Git from the windowless tray process.

---

## 2. Approaches Considered

| Approach | Summary | Trade-offs |
|---|---|---|
| **A. PyInstaller (`--onedir`) + `pystray` Tray Launcher + Inno Setup (Selected by maintainer)** | PyInstaller `--onedir` builds `Codex Stellaris.exe` (tray, no console) and `codex-stellaris.exe` (CLI, console) sharing one `_internal/` runtime, bundles pinned MinGit, and wraps everything in a per-user Inno Setup `.iss` installer built on `windows-latest`. | Fast CI builds (~2–3 min), native app icon and process name in Task Manager, CLI included for ~0 MB extra, battle-tested with FastAPI/Uvicorn. `--onedir` avoids most AV false positives seen with `--onefile`; unsigned `.exe` still triggers SmartScreen until signed. |
| B. Official Python Embeddable Zip + Inno Setup | Downloads PSF-signed `python-3.13-embed-amd64.zip`, installs wheels into it, bundles MinGit, and launches via `pythonw.exe` or a custom C launcher shim. | Slightly lower AV false-positive risk because `pythonw.exe` is PSF-signed, but Task Manager shows `pythonw.exe` unless a custom native shim is compiled and maintained, and `.pth`/wheel packaging is more brittle. Rejected. |
| C. Native WebView (`pywebview` / Tauri) | Renders the React UI inside an embedded Edge WebView2 window instead of the user's browser. | Breaks multi-tab browser workflows (pop-out Tech Whiteboard, browser extensions, external links) and adds WebView2 runtime complexity. Rejected. |

---

## 3. Detailed Design

### 3.1 Frozen-Bundle Path & Asset Resolution (`stellaris_codex/runtime.py`)

Add a small cross-platform helper module `stellaris_codex/runtime.py`:
- `is_frozen() -> bool`: returns `bool(getattr(sys, "frozen", False))`.
- `bundle_dir() -> Path`: when frozen, returns `Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))`; otherwise returns the package parent (`Path(__file__).resolve().parent.parent`).
- `install_dir() -> Path`: when frozen, returns `Path(sys.executable).resolve().parent`; otherwise returns the package parent.
- `bundled_git_path() -> Path | None`: checks `<install_dir>/mingit/cmd/git.exe` and `<bundle_dir>/mingit/cmd/git.exe`; returns the first existing file, else `None`.

Call-site updates:
- **`stellaris_codex/api/app.py`:** Resolve `static_dir` using `bundle_dir() / "stellaris_codex" / "static"` when frozen (falling back to `Path(__file__).resolve().parent.parent / "static"`).
- **`stellaris_codex/env.py`:** In `_load_config()`, omit the package-relative `Path(__file__).resolve().parent.parent / "config.json"` candidate when frozen so installed users keep their configuration in `<data_root>/config.json` (which survives upgrades and uninstalls; `Path.cwd() / "config.json"` and `<data_root>/config.json` are already searched). `resolve_data_root()` keeps its existing precedence (`--data-root` > `STELLARIS_DATA_ROOT` > `cwd` if it contains `pyproject.toml` or `config.json` > `default_data_root()`), which resolves to `%LOCALAPPDATA%\StellarisCodex` for installed shortcuts and post-install launches because those set `WorkingDir: "{app}"` and `{localappdata}\Programs\Codex Stellaris` contains neither file.

### 3.2 Bundled MinGit Discovery & Windowless Execution (`stellaris_codex/patch/workspace.py`)

Update `PatchWorkspace._require_git()`:
1. When `is_frozen()` is true, prefer `bundled_git_path()` if present (ensuring a consistent Git version regardless of what is installed on the host; `workspace.py` already passes `-c commit.gpgsign=false -c core.hooksPath=` and sets a local repo identity), then fall back to `shutil.which("git")`.
2. When not frozen, keep `shutil.which("git")` first, with fallback to `bundled_git_path()` if present.
3. Keep the existing `GitUnavailableError` message when neither is found.

Update `PatchWorkspace._run_git()`:
- On Windows (`sys.platform == "win32"`), pass `creationflags=subprocess.CREATE_NO_WINDOW` to `subprocess.run(...)` so Git operations never flash console windows when running under the windowless tray executable. (Other subprocess calls in `api/routers/system.py` and `api/routers/saves.py` only launch GUI `stellaris.exe`.)

### 3.3 Windows Tray Launcher (`stellaris_codex/tray.py`)

Add optional dependency extras in `pyproject.toml` (core `dependencies` stay unchanged):
- `windows = ["pystray>=0.19", "Pillow>=10.0"]`
- `windows-build = ["pyinstaller>=6.0", "packaging>=23"]`

**Importability & platform guards:**
- `stellaris_codex/tray.py` MUST NOT import `pystray` or `PIL` at module top level (import them lazily inside the tray UI/icon helpers) and MUST guard all `ctypes.windll` / `os.startfile` calls behind `sys.platform == "win32"`. This keeps `tray.py` safely importable and unit-testable under CI's `pip install -e ".[dev]"` on both Linux and Windows.

**Shared startup helpers:**
- Factor shared CLI/tray environment setup out of `cli.py` (or reuse directly) so `tray.py` shares the exact same `resolve_data_root`, `discover_paths`, `legacy_data_warning`, `normalize_target_game_version` validation, `_find_available_port`, `_browser_url`, `_open_browser_when_ready`, and `create_app(..., defer_index=True)` logic.

**Tray lifecycle (`stellaris_codex/tray.py`):**
1. **Windowless stdio & logging:**
   - When `sys.stdout is None` or `sys.stderr is None` (PyInstaller `console=False`), redirect them to `os.devnull` (or a logging stream) before startup so no library crashes on `None.isatty()` or `print()`.
   - Configure a `RotatingFileHandler` (1 MB, 3 backups, UTF-8) at `<data_root>/logs/codex.log` capturing `stellaris_codex` and `uvicorn` logs.
2. **Single-instance guard (Windows):**
   - Acquire a per-user named mutex `Local\CodexStellarisTrayMutex` via `ctypes.windll.kernel32.CreateMutexW`.
   - Maintain a small runtime state file `<data_root>/runtime.json` (`{"pid": <int>, "url": "http://127.0.0.1:<port>"}`), written via `stellaris_codex.utils.atomic_write_json`. Treat any unparsable or truncated `runtime.json` as absent.
   - **Rule when mutex is NOT held (this process owns it):** Any leftover `runtime.json` on disk is stale (e.g., from a previous crash). Ignore/overwrite it once the new server is listening, and delete it on clean shutdown.
   - **Rule when mutex IS already held (`GetLastError() == ERROR_ALREADY_EXISTS`):** Another tray instance is running or starting up (cold startup runs Workshop sync and descriptor parsing before binding the port). Poll `runtime.json` for up to 20 seconds (every 100 ms) for a live PID / connectable loopback URL. If found, open that URL via `webbrowser.open(url)` and exit `0`. If still unavailable after 20 seconds, log a warning, show a native `MessageBoxW` (*"Codex: Stellaris is already running (or still starting). Check the system tray."*), and exit `0` — never spawn a duplicate server while the mutex is held.
3. **Background Uvicorn server:**
   - Pick an available port starting at `8765` on `127.0.0.1` (accepting `--port`, `--data-root`, `--game-dir`, `--user-dir`, `--workshop-dir`, `--target-version`, `--rebuild`, `--no-open`, and `--smoke` flags).
   - Instantiate `uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_config=None, log_level="info"))` and run `server.run()` on a background thread.
   - Wait for TCP readiness on `(host, port)`, write `runtime.json`, and open the browser (unless `--no-open`).
4. **Headless smoke-test mode (`--smoke`):**
   - Skips the single-instance mutex, browser launch, and `pystray` UI, and **never shows any modal dialog** (`MessageBoxW` or PyInstaller's bootloader exception dialog — `tray_entry.py` catches every unhandled exception, writes the traceback to `<data_root>/logs/codex.log`, and exits non-zero).
   - Forces non-existent `game_dir`, `user_dir`, and `workshop_dir` under `<data_root>/smoke_empty/` (unless explicitly overridden) so `CodexState.__init__` never touches the real Stellaris user folder or runs Workshop descriptor sync against real files.
   - Starts the real Uvicorn server on an ephemeral loopback port, sends `GET /` (verifying HTTP `200` and bundled `static/index.html`) and `GET /api/status` (verifying HTTP `200` JSON), sets `server.should_exit = True`, joins the server thread, and exits `0` (or non-zero on failure, with the reason recorded in `<data_root>/logs/codex.log`). Used by the build script to verify the frozen bundle end-to-end.
5. **System-tray icon & menu (`pystray`):**
   - Load `codex.ico` from `bundle_dir() / "packaging" / "windows" / "codex.ico"` (with a simple Pillow fallback if missing in dev runs).
   - Tooltip: `Codex: Stellaris (http://127.0.0.1:<port>)`.
   - Menu items:
     - **Open Codex** (default action, triggered by left-click / double-click) → `webbrowser.open(url)`.
     - **Open Data Folder** → `os.startfile(data_root)`.
     - **View Log** → `os.startfile(log_path)`.
     - Separator.
     - **Quit** → sets `server.should_exit = True`, waits up to 5 s for the server thread to stop, removes `runtime.json`, releases the mutex, calls `icon.stop()`, and exits `0`.
6. **Startup failure handling:**
   - If startup raises an unhandled exception (e.g., unreadable data root, invalid `--target-version`, or port exhaustion), log the full traceback to `codex.log` and show a native Windows `MessageBoxW` (`MB_ICONERROR`) with a short error message and the path to `codex.log`.

### 3.4 App Icon (`packaging/windows/codex.ico`)

- Add a generator script `tools/packaging/generate_icon.py` (using Pillow) that draws the orbit-ring + amber-star emblem from `workshop/thumbnail.png` on a dark-navy rounded-square background and writes a multi-size `.ico` (`16, 24, 32, 48, 64, 128, 256` px) to `packaging/windows/codex.ico`.
- Commit `packaging/windows/codex.ico` so builds do not need to regenerate it on every run (while keeping the script reproducible if the icon is ever tweaked).

### 3.5 PyInstaller Spec & Local Build Script

- **Entrypoint wrapper:** `packaging/windows/tray_entry.py` calls `stellaris_codex.tray.main()` inside a top-level `try/except BaseException` so in `--smoke` mode (or before logging is configured) PyInstaller's windowed bootloader never pops an invisible unhandled-exception dialog.
- **PyInstaller spec (`packaging/windows/codex-stellaris.spec`):**
  - Builds two `EXE` targets (`Codex Stellaris.exe` with `console=False`, `codex-stellaris.exe` with `console=True`), both using `packaging/windows/codex.ico`, combined into a single `COLLECT` directory `dist/codex-stellaris/` sharing one `_internal/` folder.
  - Bundles `stellaris_codex/static` and `packaging/windows/codex.ico` via `datas`.
  - Declares required `hiddenimports` for `uvicorn` (`uvicorn.logging`, `uvicorn.loops`, `uvicorn.loops.auto`, `uvicorn.protocols`, `uvicorn.protocols.http`, `uvicorn.protocols.http.auto`, `uvicorn.protocols.websockets`, `uvicorn.protocols.websockets.auto`, `uvicorn.lifespan`, `uvicorn.lifespan.on`) and `pystray._win32`.
- **Build script (`tools/packaging/build_windows_installer.py`):**
  - Accepts `--version <display_version>` (defaults to reading `web/package.json` so local and CI builds produce the exact same display spelling, e.g. `0.1.0-beta.7`), `--output-dir <path>`, and optional `--skip-inno` (for testing the PyInstaller + MinGit bundle without Inno Setup).
  - **Monotonic Windows 4-part version helper (`windows_file_version(version_str) -> str`):** Converts PEP 440 / display versions into a Windows `MAJOR.MINOR.PATCH.BUILD` string where every field fits `0..65535` and pre-releases strictly sort below their corresponding final release:
    - `.devN` → `N` (`0..999`)
    - `aN` / `alpha.N` → `1000 + N`
    - `bN` / `beta.N` → `2000 + N`
    - `rcN` → `3000 + N`
    - final `X.Y.Z` → `65000` (and `.postN` → `65000 + N`)
    - Examples: `0.1.0-beta.7` / `0.1.0b7` → `0.1.0.2007`, `0.1.0-rc.1` → `0.1.0.3001`, `0.1.0` → `0.1.0.65000`.
  - Deletes and recreates `dist/codex-stellaris/` (and any stale `build/` output), then runs PyInstaller with `--noconfirm` and `packaging/windows/codex-stellaris.spec`.
  - Downloads a pinned **MinGit 64-bit** archive (`MinGit-<ver>-64-bit.zip`) from official Git for Windows GitHub Releases, **verifies its SHA-256 digest** against a pinned constant (failing loudly on mismatch), and extracts it into `dist/codex-stellaris/mingit/` **after** PyInstaller finishes `COLLECT` (so PyInstaller never deletes MinGit or prompts on an existing output directory).
  - Runs automated **bundle smoke tests** with an explicit per-step `timeout=` (e.g., 60 s each), printing `<temp_dir>\logs\codex.log` on failure:
    1. `dist/codex-stellaris/codex-stellaris.exe --check --data-root <temp_dir> --game-dir <temp_dir>/missing_game --user-dir <temp_dir>/missing_user --workshop-dir <temp_dir>/missing_ws` exits `0`.
    2. `dist/codex-stellaris/Codex Stellaris.exe --smoke --data-root <temp_dir>` exits `0` (verifies frozen Uvicorn loops/protocols/lifespan + bundled `static/index.html` + `/api/status`, using isolated non-existent game/user/workshop paths).
    3. `dist/codex-stellaris/mingit/cmd/git.exe --version` exits `0`.
  - Locates `ISCC.exe` (via `PATH` or standard Inno Setup 6 install paths) and compiles `packaging/windows/codex-stellaris.iss` into `<output-dir>/Codex-Stellaris-<version>-Setup.exe`.
  - Runs an **installer round-trip smoke test** (when not `--skip-inno` and running in CI or with `--test-installer`): executes `Setup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR=<temp_install>`, asserts `<temp_install>\_internal\` and `<temp_install>\mingit\cmd\git.exe` exist, runs `<temp_install>\codex-stellaris.exe --check --data-root <temp_data> --game-dir <temp_data>/missing_game --user-dir <temp_data>/missing_user --workshop-dir <temp_data>/missing_ws`, and runs `<temp_install>\unins000.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART` (confirming `<temp_data>` is untouched).
  - Writes `<output-dir>/SHA256SUMS.txt` containing the SHA-256 hash of `Codex-Stellaris-<version>-Setup.exe`.
  - All new Python files under `tools/packaging/` and `packaging/windows/` conform to the repo's Ruff config (`line-length = 120`, `target-version = "py311"`).

### 3.6 Inno Setup Installer (`packaging/windows/codex-stellaris.iss`)

- `AppId={{...}}` — fixed GUID dedicated to Codex: Stellaris so future upgrades replace the installation in place without creating duplicate Add/Remove Programs entries.
- `PrivilegesRequired=lowest` — installs per-user without UAC elevation.
- `DefaultDirName={localappdata}\Programs\Codex Stellaris`
- `AppVersion={#MyAppVersion}` and `VersionInfoVersion={#MyAppSetupVersion}`
- `AppMutex=Local\CodexStellarisTrayMutex` and `CloseApplications=yes` — cleanly prompts to close a running tray instance before upgrading or uninstalling.
- `Compression=lzma2/max` and `SolidCompression=yes` for compact installer size.
- **Shortcuts & tasks:**
  - Always creates Start Menu shortcut (`Codex: Stellaris` → `Codex Stellaris.exe`, `WorkingDir: "{app}"`).
  - Optional task: *Create a desktop shortcut* (checked by default, `WorkingDir: "{app}"`).
  - Optional task: *Add `codex-stellaris` CLI to your user PATH* (unchecked by default; safely appends/removes only `{app}` in `HKCU\Environment\Path` with `ChangesEnvironment=yes`).
- **Post-install:** Optional checkbox *Launch Codex: Stellaris* (`WorkingDir: "{app}"`, `nowait postinstall skipifsilent`).
- **Uninstall:** Removes `{app}` and shortcuts only; never touches `%LOCALAPPDATA%\StellarisCodex`.

### 3.7 Release Workflow (`.github/workflows/release-draft.yml`)

Structure the workflow into three stages so a failed Windows build never leaves behind a half-finished draft release:
1. **`prepare` (`ubuntu-latest`, ~2 min):** Checks versions across `pyproject.toml`, `web/package.json`, `CHANGELOG.md`, and `docs/steam-changenotes.md`; verifies the release/tag does not already exist; builds `notes.md` and the Steam Workshop kit; uploads `notes.md` and `steam-workshop-kit-<version>` as artifacts.
2. **`windows-installer` (`windows-latest`, `needs: prepare`, `timeout-minutes: 20`):**
   - Checks out repo (`actions/checkout@v7`), sets up Python 3.13 (`actions/setup-python@v7`), installs `pip install --quiet ".[windows,windows-build]"`.
   - Ensures `ISCC.exe` is available (installs via `choco install innosetup --no-progress` if missing).
   - Normalizes version without leading `v` (`$ver = $env:VERSION -replace '^v', ''`).
   - Runs `python tools/packaging/build_windows_installer.py --version "$ver" --output-dir "$env:RUNNER_TEMP\installer"` (which includes the `--check`, `--smoke`, and MinGit smoke tests).
   - Uploads `windows-installer-<ver>` (`Codex-Stellaris-<ver>-Setup.exe` + `SHA256SUMS.txt`) as an artifact (90-day retention).
3. **`draft` (`ubuntu-latest`, `needs: [prepare, windows-installer]`):**
   - Downloads `notes.md` and `windows-installer-<ver>` artifacts.
   - Creates the draft release with `TAG="v${VERSION#v}"`, carrying over the existing `--target "$GITHUB_SHA"` and `prerelease` (`if [[ "$PRERELEASE" == "true" ]]; then FLAGS+=(--prerelease); fi`) behavior unchanged, and attaches `Codex-Stellaris-<ver>-Setup.exe` and `SHA256SUMS.txt` directly in `gh release create "$TAG" ... "$EXE" "$SUMS"`.
   - Writes the summary to `$GITHUB_STEP_SUMMARY`.

> **Note:** Because this PR modifies `.github/workflows/`, per `docs/review-process.md`, the maintainer merges it on GitHub rather than Project Supervisor auto-merging.

### 3.8 Documentation & Notices

- **`.github/release-notes-template.md`:** Replace *"There is no installer yet"* with Windows installer instructions (`Codex-Stellaris-{{VERSION}}-Setup.exe`, SmartScreen *"More info → Run anyway"* note, `SHA256SUMS.txt`), keeping source/`pip` install for Linux/macOS/developers.
- **`README.md`:**
  - Add Windows Installer section under *Requirements & Installation* (per-user install, tray menu, bundled MinGit, SmartScreen note, where user data/logs live).
  - Update the `config.json` search-path sentence to state that installed builds keep user configuration in `<data_root>\config.json` (and do not read from the application folder).
  - Update the architecture tree to mention `runtime.py`, `tray.py`, and `packaging/`.
- **`.gitignore`:** Add `/dist/`, `/build/`, `/runtime.json`, and `/logs/` so local PyInstaller builds and dev tray runs do not dirty a clone.
- **`ARCHITECTURE.md`:** Note `runtime.py`, `tray.py` (background Uvicorn server + system tray), and the frozen Windows distribution.
- **`CHANGELOG.md`:** Add entry under `## [Unreleased]`.
- **`docs/maintainer-automation.md` & `.github/workflows/release-draft.yml` header comment:** Document the `windows-installer` job, the attached `.exe`/`SHA256SUMS.txt` assets, and the local build command.
- **`THIRD_PARTY_NOTICES.md`:** Add notices for the Windows binary bundle — Python runtime (PSF-2.0 and its bundled libraries), MinGit (Git for Windows, GPLv2), `pystray` (LGPLv3), `Pillow` (HPND), PyInstaller bootloader exception, and transitive Python packages actually present in the build environment (generated/verified from `importlib.metadata` during packaging rather than a drifting hand-written list).

---

## 4. Verification & Testing Plan

### Automated Unit Tests (Linux & Windows CI — `pip install -e ".[dev]"`)
- `tests/test_runtime.py`:
  - `is_frozen()`, `bundle_dir()`, `install_dir()`, `bundled_git_path()` behavior under both normal and monkeypatched `sys.frozen` / `sys._MEIPASS` states.
  - `PatchWorkspace._require_git()` prefers bundled MinGit when frozen and falls back cleanly when absent; `_run_git()` passes `CREATE_NO_WINDOW` on Windows.
- `tests/test_tray.py`:
  - Importable with no `pystray` or `PIL` installed.
  - Single-instance behavior: when mutex is held and `runtime.json` becomes ready, opens the URL and exits without starting a server; when mutex is held and `runtime.json` stays absent/unconnectable after timeout, reports already-running and exits without starting a second server; when mutex is not held, overwrites any stale `runtime.json` and starts normally.
  - Windowless stdio guard (`sys.stdout = None`, `sys.stderr = None`) does not crash logging setup.
  - `--smoke` mode starts on an ephemeral port using isolated non-existent game/user/workshop paths under `tmp_path`, never touches real Stellaris folders, never shows dialogs, verifies `/` and `/api/status`, and exits cleanly.
  - Windows-only mutex tests marked with `@pytest.mark.skipif(sys.platform != "win32", ...)`.
- `tests/test_windows_packaging.py`:
  - `windows_file_version()` monotonic ordering (`0.1.0-alpha.1` < `0.1.0-beta.7` < `0.1.0-rc.1` < `0.1.0` < `0.1.0.post1`, matching PEP 440 equivalents like `0.1.0b7`, and rejecting invalid versions).
- Existing `pytest` suite, `ruff check stellaris_codex tests`, and `tests/test_stellaris_advisor_surface.py` remain green.

### Local Windows End-to-End Verification
1. Run `python tools/packaging/build_windows_installer.py` on Windows and verify both `Codex-Stellaris-<version>-Setup.exe` and `SHA256SUMS.txt` are produced (including passing `--check`, `--smoke`, and MinGit smoke tests).
2. Run `dist/codex-stellaris/codex-stellaris.exe --check --data-root <temp_dir>` against a test copy of a Stellaris user folder.
3. Launch `Codex Stellaris.exe`: verify no console window appears, tray icon appears, browser opens, second launch re-opens browser without spawning a second server, *Open Data Folder* / *View Log* / *Quit* work cleanly.
4. Test Patch Builder Git commit with `PATH` cleared of system `git` to confirm bundled MinGit works with no console flash.
5. Run `Codex-Stellaris-<version>-Setup.exe` from a folder containing a dummy `config.json`: verify per-user install without UAC, the post-install launch uses `%LOCALAPPDATA%\StellarisCodex` (not the installer's folder), upgrade over existing install cleanly prompts if tray is running, and uninstall leaves `%LOCALAPPDATA%\StellarisCodex` untouched.

---

## 5. Risks & What's Left to the Builder

### Risks
- **Windows SmartScreen warning:** Expected for unsigned installers until code signing is adopted; mitigated with clear release-note guidance and `SHA256SUMS.txt`.
- **MinGit upstream URL / version churn:** Pinned MinGit release URL and SHA-256 live in one clearly marked constant block in `tools/packaging/build_windows_installer.py` so bumping MinGit is a 2-line change.
- **Inno Setup user `PATH` editing:** Must safely append/remove only Codex's directory without truncating or corrupting `HKCU\Environment\Path` (use Inno Setup's `ChangesEnvironment=yes` + safe Pascal `[Code]` check).
- **Pre-existing behaviours made more visible by an installer:**
  - If port `8765` is occupied and Codex falls back to `8766`, browser `localStorage` (e.g., Simple/Advanced mode preference) is origin-scoped per port — unchanged from CLI behavior.
  - Starting `codex-stellaris.exe` from a directory containing a `config.json` or `pyproject.toml` still uses that directory as `data_root` per the documented precedence in `env.py`.

### Left to the Builder
- Exact pinned MinGit 64-bit release version (latest stable Git for Windows 2.x MinGit release at implementation time, with verified SHA-256).
- Exact GUID generated for Inno Setup `AppId`.
- Exact visual styling/proportions of the orbit-and-star icon in `tools/packaging/generate_icon.py`.
