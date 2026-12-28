# Windows Installer Phase 2 — App Icon, PyInstaller Spec, MinGit Bundling & Build Script

**Date:** 2026-12-28
**Phase:** 2 of 4
**Spec:** `docs/specs/2026-12-28-windows-installer-design.md`
**Base Commit:** `e0d20b0` (Phase 1 complete on `feat/windows-installer`)

**Goal:** Add the multi-size Windows app icon and generator script, the windowed tray entrypoint wrapper, the dual-EXE shared-runtime PyInstaller spec, and the reproducible Windows build script with monotonic 4-part versioning, post-COLLECT SHA-256-verified MinGit extraction, timeout-bounded isolated smoke tests, installer round-trip verification (enabled automatically in CI or via `--test-installer`), and `SHA256SUMS.txt` generation.

## Constraints

- Python 3.11+ syntax; Ruff (`line-length = 120`, `target-version = "py311"`) passes on `stellaris_codex`, `tests`, `tools`, and `packaging`.
- Core `pyproject.toml` `dependencies` do not change; unit tests in `tests/test_windows_packaging.py` run cleanly under CI's `pip install -e ".[dev]"` on both Linux and Windows (no PyInstaller, Pillow, or Inno Setup required for pytest).
- MinGit is downloaded from a pinned official Git for Windows release URL to a `.part` file, verified against a hard-coded SHA-256 digest **before** renaming or extracting; any mismatch fails loudly without creating `mingit/`, and a bad cached archive is deleted with a clear message.
- PyInstaller runs with `--noconfirm` on a freshly cleaned `<repo_root>/dist/codex-stellaris/` **before** MinGit is extracted into `<repo_root>/dist/codex-stellaris/mingit/`.
- All smoke tests pass isolated non-existent `--game-dir`/`--user-dir`/`--workshop-dir` paths, use an explicit `timeout=60`, and print `<temp_dir>/logs/codex.log` if they fail.
- `--version` strips any leading `v` and defaults to reading `web/package.json` (`0.1.0-beta.7`) so local and CI builds produce the exact same display version and filename.
- The non-`--skip-inno` Inno Setup branch compiles `packaging/windows/codex-stellaris.iss`, which is added in Phase 3; until then it is exercised only in unit tests / Phase 3.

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
1. Redirects `sys.stdout` / `sys.stderr` to `open(os.devnull, "w", encoding="utf-8")` **before** importing `stellaris_codex.tray` whenever either stream is `None`.
2. Provides a tiny self-contained `_fallback_log_path(argv)` helper (no `stellaris_codex` imports) that scans `argv` for `--data-root` (either `--data-root VALUE` or `--data-root=VALUE`), then `STELLARIS_DATA_ROOT`, and otherwise falls back to `<exe_dir>/logs/codex-startup.log` — never writing smoke tracebacks into the user's real `%LOCALAPPDATA%\StellarisCodex`.
3. Imports `stellaris_codex.tray` and calls `raise SystemExit(stellaris_codex.tray.main())` inside a top-level `try / except BaseException` block so PyInstaller's windowed bootloader never pops an invisible modal dialog on unhandled exceptions.
4. On `SystemExit`, re-raises cleanly; on any other `BaseException`, appends the formatted traceback to `_fallback_log_path(sys.argv[1:])` (best effort) and returns exit code `1`.

### Step 3: Create `packaging/windows/codex-stellaris.spec`

Create a PyInstaller spec producing one shared-runtime directory `dist/codex-stellaris/`:
- Compute `REPO_ROOT = Path(SPECPATH).resolve().parents[1]` and `ICON_PATH = REPO_ROOT / "packaging" / "windows" / "codex.ico"`.
- Pass `pathex=[str(REPO_ROOT)]` on both `Analysis` calls so `stellaris_codex` resolves regardless of CWD.
- `datas`:
  - `(str(REPO_ROOT / "stellaris_codex" / "static"), "stellaris_codex/static")`
  - `(str(ICON_PATH), "packaging/windows")`
- `hiddenimports`:
  - `uvicorn.logging`
  - `uvicorn.loops`, `uvicorn.loops.auto`
  - `uvicorn.protocols`, `uvicorn.protocols.http`, `uvicorn.protocols.http.auto`
  - `uvicorn.protocols.websockets`, `uvicorn.protocols.websockets.auto`
  - `uvicorn.lifespan`, `uvicorn.lifespan.on`
  - `pystray._win32`
- Two `Analysis` / `PYZ` / `EXE` targets, **both with `exclude_binaries=True`**, sharing one `COLLECT`:
  - `Codex Stellaris` (`packaging/windows/tray_entry.py`, `console=False`, `icon=str(ICON_PATH)`)
  - `codex-stellaris` (`run.py`, `console=True`, `icon=str(ICON_PATH)`)
- Pass `tray_exe`, `cli_exe`, and the merged, deduplicated `binaries` and `datas` of both analyses (plus `zipfiles`) into `COLLECT(..., name="codex-stellaris")`.

### Step 4: Create `tools/packaging/build_windows_installer.py`

Implement clean, testable helpers and CLI `main(argv: list[str] | None = None, *, repo_root: Path | None = None) -> int` (resolving `repo_root = (repo_root or Path(__file__).resolve().parents[2]).resolve()` at call time):
- Constants block at top:
  - `MINGIT_VERSION`, `MINGIT_URL`, `MINGIT_SHA256` pinned to the latest stable Git for Windows 64-bit MinGit 2.x release (fetched and verified from GitHub Releases at implementation time).
  - `SMOKE_TIMEOUT_SECONDS = 60`
- `default_display_version(repo_root: Path | None = None) -> str`: reads `version` from `<repo_root>/web/package.json`.
- `windows_file_version(version_str: str) -> str`: parses with `packaging.version.Version` and returns `MAJOR.MINOR.PATCH.BUILD` where:
  - `ver.release` must have **exactly 3 segments**, each in `0..65535`.
  - `.devN` → `N` (requires `0 <= N < 1000`)
  - `aN` / `alpha.N` → `1000 + N` (requires `0 <= N < 1000`)
  - `bN` / `beta.N` → `2000 + N` (requires `0 <= N < 1000`)
  - `rcN` → `3000 + N` (requires `0 <= N < 1000`)
  - final `X.Y.Z` → `65000`
  - `.postN` → `65000 + N` (requires `0 <= N <= 535`)
  - Raises `ValueError` for invalid strings, wrong segment count, or out-of-range components.
- `verify_sha256(path: Path, expected_hex: str) -> None`: streams SHA-256 digest and raises `ValueError` on mismatch (case-insensitive).
- `write_sha256sums(files: Sequence[Path], output_path: Path) -> Path`: writes `<64-hex>  <filename>\n` lines in given order.
- `download_and_extract_mingit(dest_dir: Path, cache_dir: Path | None = None) -> Path`:
  - Downloads `MINGIT_URL` to a `.part` file in `cache_dir` (or temp dir), calls `verify_sha256(...)`, and atomically renames `.part` to the final zip name only after verification succeeds.
  - If reusing a cached zip and `verify_sha256(...)` fails, deletes the bad cached zip and raises `ValueError` explaining it was removed so the next build re-downloads cleanly.
  - Extracts into `dest_dir` (`<repo_root>/dist/codex-stellaris/mingit/`) and returns `dest_dir / "cmd" / "git.exe"`.
- `clean_build_dir(target: Path, allowed_parent: Path) -> None`: resolves both paths, asserts `target.is_relative_to(allowed_parent)` and `target != allowed_parent`, removes `target` if present (turning `PermissionError` into a clear `RuntimeError` naming the locked file/directory), and recreates it.
- `run_bundle_smoke_tests(bundle_root: Path, temp_dir: Path) -> None`: runs each command with `timeout=SMOKE_TIMEOUT_SECONDS`, capturing output; on non-zero exit or `subprocess.TimeoutExpired`, prints stdout/stderr and the contents of `<temp_dir>/logs/codex.log` (if present) and raises `RuntimeError`:
  1. `codex-stellaris.exe --check --data-root <temp_dir> --game-dir <temp_dir>/missing_game --user-dir <temp_dir>/missing_user --workshop-dir <temp_dir>/missing_ws`
  2. `Codex Stellaris.exe --smoke --data-root <temp_dir>`
  3. `mingit/cmd/git.exe --version`
- `find_iscc() -> Path`: locates `ISCC.exe` via `shutil.which("ISCC")` or standard Inno Setup 6 install directories (`%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe`, `%ProgramFiles%\Inno Setup 6\ISCC.exe`, `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe`).
- `should_run_installer_roundtrip(*, skip_inno: bool, test_installer: bool) -> bool`: returns `not skip_inno and (test_installer or bool(os.environ.get("GITHUB_ACTIONS")))`.
- `run_installer_roundtrip_test(setup_exe: Path, work_dir: Path, *, app_id: str | None = None) -> None`:
  - If `app_id` is supplied on Windows, checks `HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\<app_id>_is1` and refuses with a clear `RuntimeError` if Codex is already installed (preventing overwriting the user's real uninstall registry entry).
  - Creates `data_dir` and writes a sentinel file `data_dir / "sentinel.txt"`.
  - Runs `setup_exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR=<app_dir>` with `timeout=SMOKE_TIMEOUT_SECONDS` and checks `returncode == 0`.
  - Asserts `<app_dir>/_internal/` and `<app_dir>/mingit/cmd/git.exe` exist.
  - Runs `<app_dir>/codex-stellaris.exe --check --data-root <data_dir> --game-dir <data_dir>/missing_game --user-dir <data_dir>/missing_user --workshop-dir <data_dir>/missing_ws` with `timeout=SMOKE_TIMEOUT_SECONDS` and checks `returncode == 0`.
  - Runs `<app_dir>/unins000.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART` with `timeout=SMOKE_TIMEOUT_SECONDS` and checks `returncode == 0`.
  - Asserts `data_dir / "sentinel.txt"` still exists and `<app_dir>/codex-stellaris.exe` is gone.
- `main(argv, *, repo_root: Path | None = None) -> int`:
  - Parses `--version` (strips leading `v`; defaults to `default_display_version(root)`), `--output-dir` (defaults to `root / "dist" / "installer"`), `--skip-inno`, `--test-installer`, `--mingit-cache`.
  - Derives `bundle_root = root / "dist" / "codex-stellaris"`, `spec_path = root / "packaging" / "windows" / "codex-stellaris.spec"`, `iss_path = root / "packaging" / "windows" / "codex-stellaris.iss"`.
  - Order:
    1. `clean_build_dir(bundle_root, root / "dist")` (and clean `root / "build" / "codex-stellaris"` if present).
    2. Run `[sys.executable, "-m", "PyInstaller", "--noconfirm", str(spec_path)]` with `cwd=root`; fail loudly if returncode != 0 (do NOT extract MinGit).
    3. Download, SHA-256 verify, and extract MinGit into `bundle_root / "mingit"`.
    4. Run `run_bundle_smoke_tests(bundle_root, temp_dir)`.
    5. Unless `--skip-inno`: create `output_dir`, locate `ISCC.exe`, compile `iss_path` with `cwd=root` and absolute resolved defines `/DMyAppVersion=<ver>`, `/DMyAppSetupVersion=<win_ver>`, `/DMySourceDir=<bundle_root.resolve()>`, `/DMyOutputDir=<output_dir.resolve()>`, run `run_installer_roundtrip_test(...)` when `should_run_installer_roundtrip(...)` is True, and write `<output_dir>/SHA256SUMS.txt`.

### Step 5: Write unit tests in `tests/test_windows_packaging.py`

- `test_default_display_version_matches_web_package_json`
- `test_windows_file_version_monotonic_ordering` (asserts exact strings `0.1.0.2007`, `0.1.0.3001`, `0.1.0.65000`, strict ordering across `dev1 < alpha.1 == a1 < beta.7 == b7 < rc.1 == rc1 < 0.1.0 < 0.1.0.post2 < 0.2.0.dev0`, and rejects `0.1.0a1000`, `0.1.0.post536`, `1.2`, `1.2.3.4`, and invalid strings)
- `test_verify_sha256_accepts_match_and_rejects_mismatch`
- `test_download_and_extract_mingit_rejects_bad_sha_and_deletes_bad_cache` (patches only `MINGIT_SHA256` so real `verify_sha256` runs; asserts bad cached zip is removed and `dest_dir` is never created)
- `test_download_and_extract_mingit_happy_path` (creates a fake cached zip containing `cmd/git.exe`, patches `MINGIT_SHA256` to its real digest, asserts `dest_dir / "cmd" / "git.exe"` is extracted and returned)
- `test_write_sha256sums_format`
- `test_should_run_installer_roundtrip_gating` (tests `--skip-inno`, `--test-installer`, and `GITHUB_ACTIONS` env var)
- `test_run_bundle_smoke_tests_enforces_timeout_and_prints_log` (patches `subprocess.run` to verify `timeout=` is passed on every step, and simulates `TimeoutExpired` / non-zero exit asserting `RuntimeError` and `codex.log` output printed)
- `test_icon_and_spec_files_exist` (parses ICO directory header to verify all 7 sizes `16, 24, 32, 48, 64, 128, 256`; checks spec defines `ICON_PATH`, `pathex`, `exclude_binaries=True`, both EXE names, merged `COLLECT`, `uvicorn` hidden imports, `pystray._win32`, `codex.ico`, and `static`)
- `test_tray_entry_fallback_log_path_and_import_error` (tests `_fallback_log_path` with `--data-root` and verifies it never falls back to the real user data root)
- `test_build_order_runs_pyinstaller_before_mingit_and_stops_on_failure` (passes `repo_root=tmp_path` with `--skip-inno` and leading `v` in `--version`; checks order and checks that a failing PyInstaller skips MinGit extraction)

### Step 6: Verify & commit

- Run `ruff check stellaris_codex tests tools packaging`
- Run `python -m pytest -q tests/test_windows_packaging.py`
- On Windows (when `pyinstaller` is installed): run `python tools/packaging/build_windows_installer.py --skip-inno` and verify `dist/codex-stellaris/Codex Stellaris.exe`, `dist/codex-stellaris/codex-stellaris.exe`, `dist/codex-stellaris/_internal/`, and `dist/codex-stellaris/mingit/cmd/git.exe` exist and all 3 smoke tests pass.
- Commit all Phase 2 changes on `feat/windows-installer`.
