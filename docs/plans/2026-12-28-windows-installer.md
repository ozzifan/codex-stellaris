# Windows Installer Implementation Plan (Superseded)

> **Superseded:** This initial umbrella plan is superseded by the per-phase plans generated from the approved spec `docs/specs/2026-12-28-windows-installer-design.md`:
> - Phase 1: `docs/plans/2026-12-28-windows-installer-phase1-runtime-and-tray.md`
> - Phases 2–4: written just-in-time from the spec against committed `HEAD` at the end of each preceding phase.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Package Codex: Stellaris as a self-contained, per-user Windows installer (`Codex-Stellaris-<version>-Setup.exe`) with a system-tray launcher, shared-runtime CLI, bundled MinGit, and automated attachment in `.github/workflows/release-draft.yml`.

**Architecture:** `stellaris_codex/runtime.py` centralizes frozen-bundle path resolution (`sys._MEIPASS`, `sys.executable`, bundled MinGit) for `api/app.py`, `env.py`, and `patch/workspace.py`. `stellaris_codex/tray.py` runs Uvicorn on a background thread with rotating file logs, a Windows single-instance mutex, a headless `--smoke` check, and a lazy-imported `pystray` icon. PyInstaller (`--onedir`) produces `Codex Stellaris.exe` and `codex-stellaris.exe` sharing one `_internal/` runtime alongside SHA-256-verified MinGit, wrapped by Inno Setup and built in a 3-stage `release-draft.yml` pipeline (`prepare` → `windows-installer` → `draft`).

**Tech Stack:** Python 3.11+, FastAPI, Uvicorn, `pystray`, `Pillow`, PyInstaller 6, MinGit (Git for Windows 64-bit), Inno Setup 6, GitHub Actions (`windows-latest` + `ubuntu-latest`).

**Spec:** `docs/specs/2026-12-28-windows-installer-design.md`

## Global Constraints

- Python 3.11+ syntax; Ruff (`line-length = 120`, `target-version = "py311"`) passes across `stellaris_codex`, `tests`, `tools`, and `packaging`.
- Core `pyproject.toml` `dependencies` do not change; `pystray` and `Pillow` live in optional extra `windows`, and `pyinstaller`/`packaging` in `windows-build`.
- `pytest` runs cleanly under CI's `pip install -e ".[dev]"` on both Linux and Windows with no `pystray`/`Pillow` installed.
- Never delete or overwrite `%LOCALAPPDATA%\StellarisCodex` on install, upgrade, or uninstall.
- MinGit downloads must verify a pinned SHA-256 digest before extraction.
- Preserve Stellaris Advisor public import surface (`tests/test_stellaris_advisor_surface.py`) and all Paradox launcher safety rules.
- Work on branch `feat/windows-installer`; never commit to `main`, never push or open a PR.

## Review Focus

- Frozen bundle where `sys._MEIPASS` (`_internal/`) differs from `Path(sys.executable).parent` (install root): `static/` resolves under `_MEIPASS`, while `config.json` and `mingit/` resolve under `install_dir()` (Task 1).
- Tray launched with `sys.stdout = None` and `sys.stderr = None` (PyInstaller `console=False`) alongside an invalid `--target-version`: logs cleanly without `AttributeError` on `.isatty()` and exits non-zero (Task 2).
- Second tray launch while the first instance holds the mutex and has not yet written `runtime.json` (startup race): polls until `runtime.json` appears and opens the URL, or shows the already-running notice after timeout without starting a duplicate server (Task 2).
- Corrupted or tampered MinGit download (SHA-256 mismatch): `build_windows_installer.py` raises before extraction and writes nothing to `mingit/` (Task 3).
- `release-draft.yml` invoked with a leading `v` (e.g. `v0.1.0-beta.7`) or a failing `windows-installer` job: tag normalization never doubles `v`, and `draft` does not create an orphan draft release if `windows-installer` fails (Task 4).

---

### Task 1: Frozen-Bundle Runtime Helpers & MinGit Discovery

**Files:**
- Create: `stellaris_codex/runtime.py`
- Modify: `stellaris_codex/api/app.py:135-145`
- Modify: `stellaris_codex/env.py:114-130`
- Modify: `stellaris_codex/patch/workspace.py:122-151`
- Test: `tests/test_runtime.py` (new)

**Interfaces:**
- Produces in `stellaris_codex/runtime.py`:
  - `is_frozen() -> bool`
  - `bundle_dir() -> Path`
  - `install_dir() -> Path`
  - `bundled_git_path() -> Path | None`
- Consumes in `api/app.py`, `env.py`, `patch/workspace.py`: the four helpers above.

- [ ] **Step 1: Write the failing tests in `tests/test_runtime.py`**
  - `test_runtime_unfrozen_defaults`: `is_frozen()` is `False`; `bundle_dir()` and `install_dir()` point to the package parent; `bundled_git_path()` returns `None` when no `mingit/` exists.
  - `test_runtime_frozen_meipass_vs_install_dir`: monkeypatch `sys.frozen = True`, `sys._MEIPASS = tmp_meipass`, `sys.executable = tmp_install / "Codex Stellaris.exe"`; assert `bundle_dir() == tmp_meipass`, `install_dir() == tmp_install`, and `bundled_git_path()` finds `tmp_install / "mingit" / "cmd" / "git.exe"` (and falls back to `tmp_meipass / "mingit" / "cmd" / "git.exe"`).
  - `test_create_app_uses_frozen_static_dir`: under frozen monkeypatch with `tmp_meipass / "stellaris_codex" / "static" / "index.html"`, `TestClient(app, base_url="http://127.0.0.1:8765").get("/")` returns `200` with the frozen index HTML.
  - `test_load_config_uses_install_dir_when_frozen`: `_load_config(None, errors)` loads `tmp_install / "config.json"` when frozen.
  - `test_workspace_prefers_bundled_git_when_frozen_and_hides_console`: under frozen monkeypatch, `PatchWorkspace._require_git()` returns bundled `git.exe` even when `shutil.which("git")` returns another path; when unfrozen, `shutil.which("git")` wins; on `sys.platform == "win32"` (or monkeypatched `win32` + `subprocess.CREATE_NO_WINDOW`), `_run_git` passes `creationflags=subprocess.CREATE_NO_WINDOW` to `subprocess.run`.

- [ ] **Step 2: Run tests to verify they fail**
  - Run: `python -m pytest tests/test_runtime.py -v`
  - Expected: FAIL (`ModuleNotFoundError: No module named 'stellaris_codex.runtime'`).

- [ ] **Step 3: Implement `stellaris_codex/runtime.py` and update call sites**
  - Create `stellaris_codex/runtime.py` with `is_frozen()`, `bundle_dir()`, `install_dir()`, and `bundled_git_path()`.
  - Update `stellaris_codex/api/app.py` to resolve `static_dir` via `bundle_dir() / "stellaris_codex" / "static"` when `is_frozen()` (else `Path(__file__).resolve().parent.parent / "static"`).
  - Update `stellaris_codex/env.py` `_load_config` to use `install_dir() / "config.json"` as the third candidate when `is_frozen()`.
  - Update `stellaris_codex/patch/workspace.py` `_require_git()` (prefer `bundled_git_path()` when `is_frozen()`, else `shutil.which("git")` with fallback to `bundled_git_path()`) and `_run_git()` (pass `creationflags=subprocess.CREATE_NO_WINDOW` when `sys.platform == "win32"`).

- [ ] **Step 4: Run tests and lint**
  - Run: `python -m pytest tests/test_runtime.py tests/test_patch_workspace.py tests/test_stellaris_advisor_surface.py -v` and `ruff check stellaris_codex tests`
  - Expected: PASS.

- [ ] **Step 5: Commit**
  - `git add stellaris_codex/runtime.py stellaris_codex/api/app.py stellaris_codex/env.py stellaris_codex/patch/workspace.py tests/test_runtime.py`
  - `git commit -m "feat: add frozen-bundle runtime helpers and bundled MinGit discovery"`

---

### Task 2: Optional Extras, Shared Startup Helpers & Windows Tray Launcher

**Files:**
- Modify: `pyproject.toml:18-26`
- Modify: `stellaris_codex/cli.py:120-185`
- Create: `stellaris_codex/tray.py`
- Test: `tests/test_tray.py` (new)

**Interfaces:**
- Consumes: `stellaris_codex.runtime.bundle_dir`, `stellaris_codex.cli` helpers (`_find_available_port`, `_browser_url`, `_open_browser_when_ready`, `prepare_cli_environment`).
- Produces:
  - `pyproject.toml` extras: `windows = ["pystray>=0.19", "Pillow>=10.0"]`, `windows-build = ["pyinstaller>=6.0", "packaging>=23"]`.
  - `stellaris_codex/cli.py`: `prepare_cli_environment(args: argparse.Namespace) -> StellarisPaths` (resolves `args.data_root`, runs `discover_paths`, appends `legacy_data_warning` when not explicitly overridden, validates `args.target_version` via `normalize_target_game_version`).
  - `stellaris_codex/tray.py`:
    - `TRAY_MUTEX_NAME = r"Local\CodexStellarisTrayMutex"`
    - `ensure_stdio() -> None`
    - `configure_logging(data_root: Path) -> Path` (1 MB × 3 `RotatingFileHandler` at `<data_root>/logs/codex.log`)
    - `acquire_single_instance_mutex(name: str = TRAY_MUTEX_NAME) -> tuple[int | None, bool]` (returns `(handle, already_running)`; returns `(None, False)` off Windows)
    - `handle_existing_instance(data_root: Path, *, timeout: float = 3.0, poll_interval: float = 0.1) -> bool`
    - `write_runtime_state(data_root: Path, url: str) -> Path` and `remove_runtime_state(data_root: Path) -> None`
    - `run_smoke_check(app, host: str, port: int) -> int`
    - `main(argv: list[str] | None = None) -> int`

- [ ] **Step 1: Write the failing tests in `tests/test_tray.py`**
  - `test_tray_importable_without_pystray_or_pillow`: importing `stellaris_codex.tray` succeeds with `pystray` and `PIL` blocked in `sys.modules`.
  - `test_ensure_stdio_handles_none_streams`: monkeypatching `sys.stdout = None`, `sys.stderr = None` and calling `ensure_stdio()` restores writable streams so `print()` and `isatty()` do not raise; `configure_logging(tmp_path)` creates `tmp_path / "logs" / "codex.log"`.
  - `test_invalid_target_version_with_none_stdio_returns_nonzero`: `tray.main(["--target-version", "not-a-version", "--data-root", str(tmp_path), "--smoke"])` with `sys.stdout = None, sys.stderr = None` returns `2` and logs the error without crashing.
  - `test_single_instance_polls_runtime_json_and_opens_url`: simulate mutex already held while a background thread writes `runtime.json` pointing to a listening loopback socket after 0.15 s; `handle_existing_instance` opens that URL via monkeypatched `webbrowser.open` and returns `True`.
  - `test_single_instance_timeout_does_not_open_dead_url`: when `runtime.json` is absent or points to a closed port for the full timeout (`timeout=0.25, poll_interval=0.05`), `handle_existing_instance` returns `False` without calling `webbrowser.open`.
  - `test_first_instance_overwrites_stale_runtime_json`: `write_runtime_state` overwrites a stale `runtime.json` and `remove_runtime_state` deletes it cleanly.
  - `test_smoke_mode_serves_status_and_exits_zero`: `tray.main(["--smoke", "--data-root", str(tmp_path), "--game-dir", str(tmp_path / "missing_game"), "--user-dir", str(tmp_path / "missing_user"), "--workshop-dir", str(tmp_path / "missing_ws")])` exits `0` (verifying real Uvicorn startup, `GET /` when static exists, `GET /api/status` 200, and clean `should_exit` shutdown).
  - `test_windows_mutex_acquire_and_duplicate` (`@pytest.mark.skipif(sys.platform != "win32", reason="Windows mutex")`): acquiring a unique test mutex name twice returns `(handle1, False)` then `(handle2, True)`, and closing both handles cleans up.

- [ ] **Step 2: Run tests to verify they fail**
  - Run: `python -m pytest tests/test_tray.py -v`
  - Expected: FAIL (`ModuleNotFoundError: No module named 'stellaris_codex.tray'`).

- [ ] **Step 3: Implement `pyproject.toml` extras, `cli.py` helper, and `stellaris_codex/tray.py`**
  - Add `windows` and `windows-build` optional dependency groups to `pyproject.toml`.
  - Extract `prepare_cli_environment(args)` in `stellaris_codex/cli.py` and call it from `cli.main()`.
  - Implement `stellaris_codex/tray.py` with lazy `pystray`/`PIL` imports, `sys.platform == "win32"` guards for `ctypes.windll`/`os.startfile`, rotating file logging, single-instance mutex + polling handoff, background `uvicorn.Server` (`log_config=None`), `--smoke` check using `httpx.get` against `GET /` (when `static/index.html` exists) and `GET /api/status`, tray menu (*Open Codex*, *Open Data Folder*, *View Log*, *Quit*), and `MessageBoxW` error reporting on startup failure.

- [ ] **Step 4: Run tests and lint**
  - Run: `python -m pytest tests/test_tray.py tests/test_cli.py -v` (or full `python -m pytest -q`) and `ruff check stellaris_codex tests`
  - Expected: PASS.

- [ ] **Step 5: Commit**
  - `git add pyproject.toml stellaris_codex/cli.py stellaris_codex/tray.py tests/test_tray.py`
  - `git commit -m "feat: add Windows system-tray launcher with single-instance guard and smoke mode"`

---

### Task 3: App Icon, PyInstaller Spec & Windows Build Script

**Files:**
- Create: `tools/packaging/generate_icon.py`
- Create: `packaging/windows/codex.ico`
- Create: `packaging/windows/tray_entry.py`
- Create: `packaging/windows/codex-stellaris.spec`
- Create: `tools/packaging/build_windows_installer.py`
- Test: `tests/test_windows_packaging.py` (new)

**Interfaces:**
- Consumes: `stellaris_codex.tray.main`, `run.py`, `stellaris_codex/static/`.
- Produces:
  - `packaging/windows/codex.ico` (multi-size 16/24/32/48/64/128/256 px icon matching `workshop/thumbnail.png`'s dark-navy / amber-star / blue-orbit emblem).
  - `packaging/windows/codex-stellaris.spec` (two `EXE`s — `Codex Stellaris.exe` with `console=False` and `codex-stellaris.exe` with `console=True` — collected into `dist/codex-stellaris/` sharing one `_internal/`).
  - `tools/packaging/build_windows_installer.py`:
    - `MINGIT_VERSION`, `MINGIT_URL`, `MINGIT_SHA256` (pinned to latest stable Git for Windows 64-bit MinGit release verified at implementation time).
    - `windows_file_version(version_str: str) -> str`
    - `verify_sha256(path: Path, expected_hex: str) -> None`
    - `write_sha256sums(files: Sequence[Path], output_path: Path) -> Path`
    - `main(argv: list[str] | None = None) -> int` (flags: `--version`, `--output-dir`, `--skip-inno`, `--mingit-cache`; downloads & verifies MinGit, runs PyInstaller, runs `--check`, `--smoke`, and `mingit/cmd/git.exe --version`, runs `ISCC.exe` with `/DMyAppVersion=` and `/DMyAppSetupVersion=`, writes `SHA256SUMS.txt`).

- [ ] **Step 1: Write the failing tests in `tests/test_windows_packaging.py`**
  - `test_windows_file_version_monotonic_ordering`: verify `0.1.0.dev1` → `0.1.0.1`, `0.1.0-alpha.1` / `0.1.0a1` → `0.1.0.1001`, `0.1.0-beta.7` / `0.1.0b7` → `0.1.0.2007`, `0.1.0-rc.1` / `0.1.0rc1` → `0.1.0.3001`, `0.1.0` → `0.1.0.65000`, `0.1.0.post2` → `0.1.0.65002`; assert strictly increasing tuple order across that sequence; assert invalid string raises `ValueError`.
  - `test_verify_sha256_accepts_match_and_rejects_mismatch`: matching digest passes; mismatched digest raises `ValueError` (confirming extraction will not run on tampered/corrupted archives).
  - `test_write_sha256sums_format`: produces `<64-hex>  <filename>\n` matching standard `sha256sum` format.
  - `test_icon_and_spec_files_exist`: `packaging/windows/codex.ico` exists and starts with valid ICO header bytes (`\x00\x00\x01\x00`), and `packaging/windows/codex-stellaris.spec` declares both `Codex Stellaris` and `codex-stellaris` executables plus the `uvicorn` and `pystray._win32` hidden imports.

- [ ] **Step 2: Run tests to verify they fail**
  - Run: `python -m pytest tests/test_windows_packaging.py -v`
  - Expected: FAIL (`ModuleNotFoundError` / missing files).

- [ ] **Step 3: Implement icon generator, generate `codex.ico`, add PyInstaller spec & build script**
  - Create `tools/packaging/generate_icon.py` and run it to write `packaging/windows/codex.ico`.
  - Create `packaging/windows/tray_entry.py` calling `stellaris_codex.tray.main()`.
  - Create `packaging/windows/codex-stellaris.spec` with dual `EXE` + single `COLLECT` (`dist/codex-stellaris`), `datas` for `stellaris_codex/static` and `packaging/windows/codex.ico`, and the spec's `hiddenimports`.
  - Fetch the official latest stable Git for Windows 64-bit MinGit release URL and SHA-256 checksum, pin them in `tools/packaging/build_windows_installer.py`, and implement `windows_file_version`, `verify_sha256`, `write_sha256sums`, MinGit download/extract, PyInstaller build, 3 smoke tests (`--check`, `--smoke`, `mingit/cmd/git.exe --version`), `ISCC.exe` invocation, and `SHA256SUMS.txt` generation.

- [ ] **Step 4: Run tests and lint**
  - Run: `python -m pytest tests/test_windows_packaging.py -v` and `ruff check stellaris_codex tests tools packaging`
  - Expected: PASS.

- [ ] **Step 5: Commit**
  - `git add tools/packaging/ packaging/windows/ tests/test_windows_packaging.py`
  - `git commit -m "feat: add app icon, PyInstaller spec, and Windows installer build script"`

---

### Task 4: Inno Setup Script & Release Draft Workflow

**Files:**
- Create: `packaging/windows/codex-stellaris.iss`
- Modify: `.github/workflows/release-draft.yml`
- Modify: `tests/test_windows_packaging.py`

**Interfaces:**
- Consumes: `dist/codex-stellaris/` and `packaging/windows/codex.ico` (Task 3); `Local\CodexStellarisTrayMutex` (Task 2); `MyAppVersion`, `MyAppSetupVersion`, `MySourceDir`, `MyOutputDir` preprocessor defines passed by `tools/packaging/build_windows_installer.py`.
- Produces:
  - `packaging/windows/codex-stellaris.iss` compiling `Codex-Stellaris-<MyAppVersion>-Setup.exe`.
  - `.github/workflows/release-draft.yml` 3-stage workflow (`prepare` → `windows-installer` → `draft`).

- [ ] **Step 1: Add failing structure tests in `tests/test_windows_packaging.py`**
  - `test_inno_script_has_required_per_user_and_safety_settings`: asserts `packaging/windows/codex-stellaris.iss` sets `PrivilegesRequired=lowest`, `DefaultDirName={localappdata}\Programs\Codex Stellaris`, `AppMutex=Local\CodexStellarisTrayMutex`, `CloseApplications=yes`, `ChangesEnvironment=yes`, a fixed GUID `AppId`, and does not reference `StellarisCodex` in `[UninstallDelete]`.
  - `test_release_draft_workflow_stages_and_tag_normalization`: parses `.github/workflows/release-draft.yml` (text assertions) to confirm `prepare` → `windows-installer` (`runs-on: windows-latest`, `needs: prepare`) → `draft` (`needs: [prepare, windows-installer]`), strips leading `v` before constructing `TAG="v..."` and installer filename, and uploads both `Codex-Stellaris-*-Setup.exe` and `SHA256SUMS.txt`.

- [ ] **Step 2: Run tests to verify they fail**
  - Run: `python -m pytest tests/test_windows_packaging.py -v`
  - Expected: FAIL (`FileNotFoundError` for `.iss` and missing workflow jobs).

- [ ] **Step 3: Implement `packaging/windows/codex-stellaris.iss` and update `.github/workflows/release-draft.yml`**
  - Write `packaging/windows/codex-stellaris.iss` with fixed GUID `AppId`, `PrivilegesRequired=lowest`, `{localappdata}\Programs\Codex Stellaris`, `AppMutex=Local\CodexStellarisTrayMutex`, `CloseApplications=yes`, `Compression=lzma2/max`, `SolidCompression=yes`, Start Menu shortcut, optional Desktop shortcut (checked by default), optional safe per-user `HKCU\Environment\Path` task (unchecked by default, Pascal `[Code]` add/remove only `{app}`), and optional post-install launch of `Codex Stellaris.exe`.
  - Update `.github/workflows/release-draft.yml` (including header comment) to the 3-stage `prepare` → `windows-installer` → `draft` pipeline using `actions/checkout@v7`, `actions/setup-python@v7`, `actions/upload-artifact@v7`, and `actions/download-artifact@v7` (or matching version), installing `.[windows,windows-build]`, installing Inno Setup via `choco` if `ISCC.exe` is absent, running `build_windows_installer.py`, and attaching the `.exe` and `SHA256SUMS.txt` when creating the draft release.

- [ ] **Step 4: Run tests and lint**
  - Run: `python -m pytest tests/test_windows_packaging.py -v` and `ruff check stellaris_codex tests tools packaging`
  - Expected: PASS.

- [ ] **Step 5: Commit**
  - `git add packaging/windows/codex-stellaris.iss .github/workflows/release-draft.yml tests/test_windows_packaging.py`
  - `git commit -m "feat: add Inno Setup script and wire Windows installer into release-draft workflow"`

---

### Task 5: Documentation, Release Notes Template, Notices & End-to-End Verification

**Files:**
- Modify: `.github/release-notes-template.md`
- Modify: `README.md`
- Modify: `ARCHITECTURE.md`
- Modify: `CHANGELOG.md`
- Modify: `docs/maintainer-automation.md`
- Modify: `THIRD_PARTY_NOTICES.md`

**Interfaces:**
- Consumes: all filenames, flags, paths, and workflow stages from Tasks 1–4.

- [ ] **Step 1: Update documentation and notices**
  - `.github/release-notes-template.md`: replace *"There is no installer yet"* with Windows installer instructions (`Codex-Stellaris-{{VERSION}}-Setup.exe`, SmartScreen *"More info → Run anyway"*, `SHA256SUMS.txt`), keeping source/`pip` install for Linux/macOS/dev.
  - `README.md`: add Windows Installer section under *Requirements & Installation*, update the `config.json` search-path sentence to include the installed application folder, and update the architecture tree (`runtime.py`, `tray.py`, `packaging/`).
  - `ARCHITECTURE.md`: document `runtime.py`, `tray.py` (background Uvicorn server + system tray), and the frozen Windows distribution.
  - `CHANGELOG.md`: add entry under `## [Unreleased]`.
  - `docs/maintainer-automation.md`: update the `release-draft.yml` table row and release steps to describe the `windows-installer` job, attached `.exe`/`SHA256SUMS.txt`, and local build command.
  - `THIRD_PARTY_NOTICES.md`: add Windows binary bundle notices (MinGit / Git for Windows GPLv2, `pystray` LGPLv3, `Pillow` MIT-CMU, PyInstaller bootloader exception, and bundled runtime transitive licenses).

- [ ] **Step 2: Run full test suite & linter**
  - Run: `ruff check stellaris_codex tests tools packaging` and `python -m pytest -q`
  - Expected: all lint checks and tests PASS (including `tests/test_stellaris_advisor_surface.py`).

- [ ] **Step 3: Local Windows bundle/installer verification (if build tools present)**
  - Verify `python tools/release/draft_release_notes.py` still validates cleanly against the repo's version.
  - If `pyinstaller` / `ISCC.exe` are available locally, run `python tools/packaging/build_windows_installer.py` (or `--skip-inno`) and verify the built bundle passes `--check`, `--smoke`, and bundled MinGit execution. Record exact results.

- [ ] **Step 4: Commit**
  - `git add .github/release-notes-template.md README.md ARCHITECTURE.md CHANGELOG.md docs/maintainer-automation.md THIRD_PARTY_NOTICES.md`
  - `git commit -m "docs: document Windows installer, release workflow, and third-party notices"`
