# Windows Installer Phase 2 — App Icon, PyInstaller Spec, MinGit Bundling & Build Script

**Date:** 2026-12-28
**Phase:** 2 of 4
**Spec:** `docs/specs/2026-12-28-windows-installer-design.md`
**Base Commit:** `e0d20b0` (Phase 1 complete on `feat/windows-installer`)

**Goal:** Add the multi-size Windows app icon and generator script, the windowed tray entrypoint wrapper, the dual-EXE shared-runtime PyInstaller spec, and the reproducible Windows build script with monotonic 4-part versioning, post-COLLECT SHA-256-verified MinGit extraction, timeout-bounded isolated smoke tests, installer round-trip verification, and `SHA256SUMS.txt` generation.

## Constraints

- Python 3.11+ syntax; Ruff (`line-length = 120`, `target-version = "py311"`) passes on `stellaris_codex`, `tests`, `tools`, and `packaging`.
- Core `pyproject.toml` `dependencies` do not change; unit tests in `tests/test_windows_packaging.py` run cleanly under CI's `pip install -e ".[dev]"` on both Linux and Windows (no PyInstaller, Pillow, or Inno Setup required for pytest).
- MinGit is downloaded from a pinned official Git for Windows release URL and verified against a hard-coded SHA-256 digest **before** extraction; any mismatch fails loudly without creating `mingit/`.
- PyInstaller runs with `--noconfirm` on a freshly cleaned `dist/codex-stellaris/` **before** MinGit is extracted into `dist/codex-stellaris/mingit/`.
- All smoke tests pass isolated non-existent `--game-dir`/`--user-dir`/`--workshop-dir` paths, use an explicit `timeout=60`, and print `<temp_dir>/logs/codex.log` if they fail.
- `--version` defaults to reading `web/package.json` (`0.1.0-beta.7`) so local and CI builds produce the exact same display version and filename.

## Files

- Create: `tools/packaging/generate_icon.py`
- Create: `packaging/windows/codex.ico` (generated and committed)
- Create: `packaging/windows/tray_entry.py`
- Create: `packaging/windows/codex-stellaris.spec`
- Create: `tools/packaging/build_windows_installer.py`
- Create: `tests/test_windows_packaging.py`

## Steps

### Step 1: Create `tools/packaging/generate_icon.py` and generate `packaging/windows/codex.ico`

1. Write `tools/packaging/generate_icon.py` using `PIL.Image` and `PIL.ImageDraw` to render a crisp 512×512 anti-aliased emblem matching `workshop/thumbnail.png`'s palette (dark-navy rounded square `#0b1630`–`#1a2d5a`, steel-blue tilted orbit ellipse, warm amber star `#f5b041` in the center) and save a multi-size ICO (`16, 24, 32, 48, 64, 128, 256` px) to `packaging/windows/codex.ico`.
2. Run `python tools/packaging/generate_icon.py` locally to produce and commit `packaging/windows/codex.ico`.

### Step 2: Create `packaging/windows/tray_entry.py`

Create a minimal entrypoint wrapper that:
1. Imports `stellaris_codex.tray`.
2. Calls `raise SystemExit(stellaris_codex.tray.main())` inside a top-level `try / except BaseException` block so PyInstaller's windowed bootloader never pops an invisible modal dialog on unhandled exceptions.
3. On `SystemExit`, re-raises cleanly; on any other `BaseException`, appends the formatted traceback to `<resolved_data_root>/logs/codex.log` (best effort) and exits with code `1`.

### Step 3: Create `packaging/windows/codex-stellaris.spec`

Create a PyInstaller spec producing one shared-runtime directory `dist/codex-stellaris/`:
- Compute `REPO_ROOT = Path(SPECPATH).resolve().parents[1]`.
- `datas`:
  - `(str(REPO_ROOT / "stellaris_codex" / "static"), "stellaris_codex/static")`
  - `(str(REPO_ROOT / "packaging" / "windows" / "codex.ico"), "packaging/windows")`
- `hiddenimports`:
  - `uvicorn.logging`
  - `uvicorn.loops`, `uvicorn.loops.auto`
  - `uvicorn.protocols`, `uvicorn.protocols.http`, `uvicorn.protocols.http.auto`
  - `uvicorn.protocols.websockets`, `uvicorn.protocols.websockets.auto`
  - `uvicorn.lifespan`, `uvicorn.lifespan.on`
  - `pystray._win32`
- Two `Analysis` / `PYZ` / `EXE` targets sharing one `COLLECT(..., name="codex-stellaris")`:
  - `Codex Stellaris` (`packaging/windows/tray_entry.py`, `console=False`, `icon=str(ICON_PATH)`)
  - `codex-stellaris` (`run.py`, `console=True`, `icon=str(ICON_PATH)`)

### Step 4: Create `tools/packaging/build_windows_installer.py`

Implement clean, testable helpers and CLI `main(argv: list[str] | None = None) -> int`:
- Constants block at top:
  - `MINGIT_VERSION`, `MINGIT_URL`, `MINGIT_SHA256` pinned to the latest stable Git for Windows 64-bit MinGit 2.x release (fetched and verified from GitHub Releases at implementation time).
  - `SMOKE_TIMEOUT_SECONDS = 60`
- `default_display_version(repo_root: Path = REPO_ROOT) -> str`: reads `version` from `web/package.json`.
- `windows_file_version(version_str: str) -> str`: parses with `packaging.version.Version` and returns `MAJOR.MINOR.PATCH.BUILD` where every component is `0..65535`:
  - `.devN` → `N` (`0..999`)
  - `aN` / `alpha.N` → `1000 + N`
  - `bN` / `beta.N` → `2000 + N`
  - `rcN` → `3000 + N`
  - final `X.Y.Z` → `65000`
  - `.postN` → `65000 + N`
  - Rejects invalid versions or out-of-range components with `ValueError`.
- `verify_sha256(path: Path, expected_hex: str) -> None`: streams SHA-256 digest and raises `ValueError` on mismatch (case-insensitive).
- `write_sha256sums(files: Sequence[Path], output_path: Path) -> Path`: writes `<64-hex>  <filename>\n` lines sorted in given order.
- `download_and_extract_mingit(dest_dir: Path, cache_dir: Path | None = None) -> Path`: downloads `MINGIT_URL` (or reuses cached zip), calls `verify_sha256(...)` **before** touching `dest_dir`, extracts into `dest_dir` (`dist/codex-stellaris/mingit/`), and returns `dest_dir / "cmd" / "git.exe"`.
- `run_bundle_smoke_tests(bundle_root: Path, temp_dir: Path) -> None`: runs each command with `timeout=SMOKE_TIMEOUT_SECONDS`, capturing output; on failure or timeout, prints stdout/stderr and the contents of `<temp_dir>/logs/codex.log` (if present) and raises `RuntimeError`:
  1. `codex-stellaris.exe --check --data-root <temp_dir> --game-dir <temp_dir>/missing_game --user-dir <temp_dir>/missing_user --workshop-dir <temp_dir>/missing_ws`
  2. `Codex Stellaris.exe --smoke --data-root <temp_dir>`
  3. `mingit/cmd/git.exe --version`
- `find_iscc() -> Path`: locates `ISCC.exe` via `shutil.which("ISCC")` or standard Inno Setup 6 install directories (`%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe`, `%ProgramFiles%\Inno Setup 6\ISCC.exe`, `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe`).
- `run_installer_roundtrip_test(setup_exe: Path, work_dir: Path) -> None`: installs silently to `work_dir / "app"` with `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR=<app_dir>`, asserts `_internal/` and `mingit/cmd/git.exe` exist, runs `<app_dir>/codex-stellaris.exe --check --data-root <data_dir> --game-dir <data_dir>/missing_game --user-dir <data_dir>/missing_user --workshop-dir <data_dir>/missing_ws` with `timeout=SMOKE_TIMEOUT_SECONDS`, runs `<app_dir>/unins000.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART`, and asserts `data_dir` still exists and was not deleted.
- `main(argv)`: parses `--version` (defaults to `default_display_version()`), `--output-dir` (defaults to `dist/installer`), `--skip-inno`, `--test-installer`, `--mingit-cache`. Order:
  1. Clean and recreate `dist/codex-stellaris/` (and `build/codex-stellaris/` if present).
  2. Run `sys.executable -m PyInstaller --noconfirm packaging/windows/codex-stellaris.spec`.
  3. Download, SHA-256 verify, and extract MinGit into `dist/codex-stellaris/mingit/`.
  4. Run `run_bundle_smoke_tests(...)`.
  5. Unless `--skip-inno`: locate `ISCC.exe`, compile `packaging/windows/codex-stellaris.iss` with `/DMyAppVersion=<ver>`, `/DMyAppSetupVersion=<win_ver>`, `/DMySourceDir=<bundle_root>`, `/DMyOutputDir=<output_dir>`, optionally run `run_installer_roundtrip_test(...)` when `--test-installer` is passed, and write `<output_dir>/SHA256SUMS.txt`.

### Step 5: Write unit tests in `tests/test_windows_packaging.py`

- `test_default_display_version_matches_web_package_json`
- `test_windows_file_version_monotonic_ordering` (covers `dev1`, `alpha.1`/`a1`, `beta.7`/`b7`, `rc.1`/`rc1`, final `0.1.0`, `post2`, strict ordering, and invalid strings raising `ValueError`)
- `test_verify_sha256_accepts_match_and_rejects_mismatch`
- `test_download_and_extract_mingit_rejects_bad_sha_before_extract` (uses a fake local cached zip and monkeypatched hash; asserts `dest_dir` is never created)
- `test_write_sha256sums_format`
- `test_icon_and_spec_files_exist` (ICO magic bytes `\x00\x00\x01\x00`, spec contains both EXE names, `uvicorn` hidden imports, `pystray._win32`, `codex.ico`, and `static`)
- `test_build_order_runs_pyinstaller_before_mingit` (checks `main()` order via monkeypatched subprocess/extract calls with `--skip-inno`)

### Step 6: Verify & commit

- Run `ruff check stellaris_codex tests tools packaging`
- Run `python -m pytest -q tests/test_windows_packaging.py` (and confirm full suite remains clean)
- Commit all Phase 2 changes on `feat/windows-installer`.
