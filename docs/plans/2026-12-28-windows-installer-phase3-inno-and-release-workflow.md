# Windows Installer Phase 3 — Inno Setup Installer & 3-Stage Release Workflow

**Date:** 2026-12-28
**Phase:** 3 of 4
**Spec:** `docs/specs/2026-12-28-windows-installer-design.md`
**Base Commit:** `57a3c8f` (Phase 2 complete on `feat/windows-installer`)

**Goal:** Add the per-user Inno Setup installer script (`packaging/windows/codex-stellaris.iss`), wire its fixed `AppId` into `build_windows_installer.py`'s installer round-trip guard (with `finally` uninstall cleanup and full `app_dir` removal polling), restructure `.github/workflows/release-draft.yml` into the 3-stage `prepare` → `windows-installer` → `draft` pipeline that attaches `Codex-Stellaris-<ver>-Setup.exe` and `SHA256SUMS.txt` to every draft release, and add verification tests in `tests/test_windows_packaging.py`.

## Constraints

- Per-user install with no UAC prompt: `PrivilegesRequired=lowest`, `DefaultDirName={localappdata}\Programs\Codex Stellaris` (no `PrivilegesRequiredOverridesAllowed=commandline`).
- Fixed `AppId` GUID (`{40AA1AD5-B014-47A1-BA35-60CD614A408A}`) so upgrades replace in place cleanly.
- `AppMutex=Local\CodexStellarisTrayMutex` and `CloseApplications=yes`.
- Windows shortcut filenames MUST NOT contain `:` — name both `.lnk` files `Codex Stellaris` (while keeping `AppName=Codex: Stellaris` for display).
- `WorkingDir: "{app}"` on Start Menu shortcut, Desktop shortcut, and post-install `[Run]` entry so `resolve_data_root()` never picks the installer's launch folder.
- Never touch `%LOCALAPPDATA%\StellarisCodex` on install, upgrade, or uninstall (no `[UninstallDelete]` entry for `StellarisCodex`).
- Safe per-user `HKCU\Environment\Path` append/remove only `{app}` with `ChangesEnvironment=yes`.
- In `.github/workflows/release-draft.yml`, carry over `--target "$GITHUB_SHA"` and the `prerelease` input handling unchanged, normalize `VERSION` without a leading `v` before building `TAG="v$VER"` and asset names, and keep existing action version pins (`actions/checkout@v7`, `actions/setup-python@v7`, `actions/upload-artifact@v7`, `actions/download-artifact@v7`).
- In the `draft` job (which has no git checkout), re-check tag absence via `gh api "repos/$GITHUB_REPOSITORY/git/ref/tags/$TAG"` instead of `git ls-remote`.

## Files

- Create: `packaging/windows/codex-stellaris.iss`
- Modify: `tools/packaging/build_windows_installer.py` (wire `APP_ID` constant into `run_installer_roundtrip_test(...)`, run `unins000.exe` in a `finally` block once install succeeds, poll until `app_dir` no longer exists)
- Modify: `.github/workflows/release-draft.yml` (update header comment and restructure into `prepare` → `windows-installer` → `draft`)
- Modify: `tests/test_windows_packaging.py`

## Steps

### Step 1: Create `packaging/windows/codex-stellaris.iss`

Accept preprocessor defines passed by `tools/packaging/build_windows_installer.py`:
- `MyAppVersion` (default `"0.1.0-beta.7"`)
- `MyAppSetupVersion` (default `"0.1.0.2007"`)
- `MySourceDir` (resolved path to `dist\codex-stellaris`)
- `MyOutputDir` (resolved path to installer output folder)

`[Setup]` settings:
- `AppId={{40AA1AD5-B014-47A1-BA35-60CD614A408A}`
- `AppName=Codex: Stellaris`
- `AppVersion={#MyAppVersion}`
- `VersionInfoVersion={#MyAppSetupVersion}`
- `AppPublisher=Codex: Stellaris`
- `AppPublisherURL=https://github.com/ozzifan/codex-stellaris`
- `DefaultDirName={localappdata}\Programs\Codex Stellaris`
- `DisableProgramGroupPage=yes`
- `PrivilegesRequired=lowest`
- `ArchitecturesAllowed=x64compatible`
- `ArchitecturesInstallIn64BitMode=x64compatible`
- `OutputDir={#MyOutputDir}`
- `OutputBaseFilename=Codex-Stellaris-{#MyAppVersion}-Setup`
- `SetupIconFile=codex.ico`
- `UninstallDisplayIcon={app}\Codex Stellaris.exe`
- `AppMutex=Local\CodexStellarisTrayMutex`
- `CloseApplications=yes`
- `ChangesEnvironment=yes`
- `Compression=lzma2/max`
- `SolidCompression=yes`
- `WizardStyle=modern`

Sections:
- `[Languages]`: `english` (`compiler:Default.isl`).
- `[Tasks]`:
  - `desktopicon`: *Create a desktop shortcut* (checked by default; no `unchecked` flag).
  - `addtopath`: *Add `codex-stellaris` CLI to your user PATH* (`Flags: unchecked`).
- `[Files]`: `Source: "{#MySourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs`
- `[Icons]` (no colon in shortcut filenames — valid NTFS/shell `.lnk` names):
  - Start Menu: `Name: "{autoprograms}\Codex Stellaris"; Filename: "{app}\Codex Stellaris.exe"; WorkingDir: "{app}"`
  - Desktop: `Name: "{autodesktop}\Codex Stellaris"; Filename: "{app}\Codex Stellaris.exe"; WorkingDir: "{app}"; Tasks: desktopicon`
- `[Run]`:
  - `Filename: "{app}\Codex Stellaris.exe"; WorkingDir: "{app}"; Description: "Launch Codex: Stellaris"; Flags: nowait postinstall skipifsilent`
- `[Code]`:
  - Safe `AddDirToUserPath(Dir: string)` called from `CurStepChanged(ssPostInstall)` when `WizardIsTaskSelected('addtopath')` is true: reads `HKCU\Environment\Path`, splits/compares case-insensitively with trailing-backslash trimming so duplicates are never added, and writes back with `RegWriteExpandStringValue` preserving `%VAR%` entries.
  - Safe `RemoveDirFromUserPath(Dir: string)` called from `CurUninstallStepChanged(usPostUninstall)`: removes only the matching `{app}` entry (preserving all other entries and leaving `Path` untouched if absent).
  - No reference to `StellarisCodex` anywhere in `[UninstallDelete]` or `[Code]`.

### Step 2: Wire `APP_ID` and harden `run_installer_roundtrip_test` in `tools/packaging/build_windows_installer.py`

1. Define `APP_ID = "{40AA1AD5-B014-47A1-BA35-60CD614A408A}"` matching `packaging/windows/codex-stellaris.iss`.
2. Pass `app_id=APP_ID` to `run_installer_roundtrip_test(installer_exe, Path(tmp), app_id=APP_ID)` in `main()`.
3. Wrap the post-install assertions in `try / finally` so once `Setup.exe` returns `0`, `unins000.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART` always runs (best-effort in `finally` on failure so a failed check never orphans `{AppId}_is1` in HKCU).
4. After `unins000.exe` returns `0`, poll until `app_dir` no longer exists (up to 10 s, every 0.25 s) and raise `RuntimeError` if it is still present after timeout.

### Step 3: Restructure `.github/workflows/release-draft.yml`

Update the header comment and workflow into 3 jobs:
1. **`prepare` (`runs-on: ubuntu-latest`, `timeout-minutes: 5`):**
   - Checks out repo (`actions/checkout@v7`, `fetch-depth: 1`), sets up Python `3.13` (`actions/setup-python@v7`).
   - Normalizes version (`VER="${VERSION#v}"`), exposes `outputs.version`, and checks that release/tag `v$VER` does not already exist (using `GH_TOKEN: ${{ github.token }}`).
   - Installs `packaging`, runs `python tools/release/draft_release_notes.py "$VER" "$RUNNER_TEMP/notes.md"`.
   - Runs `python tools/release/build_workshop_kit.py "$VER" "$RUNNER_TEMP/workshop-kit"`.
   - Uploads `release-notes-$VER` (`notes.md`) and `steam-workshop-kit-$VER` (`workshop-kit/`) as artifacts (90-day retention).
2. **`windows-installer` (`runs-on: windows-latest`, `needs: prepare`, `timeout-minutes: 20`):**
   - Checks out repo (`actions/checkout@v7`, `fetch-depth: 1`), sets up Python `3.13` (`actions/setup-python@v7`).
   - Installs `pip install --quiet ".[windows,windows-build]"`.
   - Runs `choco install innosetup --no-progress -y` unconditionally (letting `find_iscc()` in the build script be the single lookup).
   - Runs `python tools/packaging/build_windows_installer.py --version "${{ needs.prepare.outputs.version }}" --output-dir "$env:RUNNER_TEMP\installer"` (which automatically runs the installer round-trip smoke test because `GITHUB_ACTIONS` is set).
   - Uploads `windows-installer-${{ needs.prepare.outputs.version }}` (`Codex-Stellaris-<ver>-Setup.exe` + `SHA256SUMS.txt`) as an artifact (90-day retention).
3. **`draft` (`runs-on: ubuntu-latest`, `needs: [prepare, windows-installer]`, `timeout-minutes: 5`):**
   - Downloads `release-notes-${{ needs.prepare.outputs.version }}` and `windows-installer-${{ needs.prepare.outputs.version }}` via `actions/download-artifact@v7` into explicit paths (`$RUNNER_TEMP/notes`, `$RUNNER_TEMP/installer`).
   - Builds `TAG="v$VER"`, re-checks release absence with `gh release view "$TAG"` and tag absence with `gh api "repos/$GITHUB_REPOSITORY/git/ref/tags/$TAG"` (no git checkout needed).
   - Constructs `FLAGS=(--draft --target "$GITHUB_SHA" --title "Codex: Stellaris $TAG" --notes-file "$RUNNER_TEMP/notes/notes.md")`, appends `--prerelease` when `PRERELEASE == "true"`, and runs `gh release create "$TAG" "${FLAGS[@]}" "$EXE" "$SUMS"`.
   - Writes summary lines to `$GITHUB_STEP_SUMMARY` mentioning both the Windows installer (`Codex-Stellaris-<ver>-Setup.exe` + `SHA256SUMS.txt`) and the Steam Workshop update kit artifact.

### Step 4: Add tests in `tests/test_windows_packaging.py`

- `test_inno_script_has_required_per_user_and_safety_settings`: asserts `AppId={{40AA1AD5-B014-47A1-BA35-60CD614A408A}}` (matching `build_windows_installer.APP_ID`), `PrivilegesRequired=lowest`, no `PrivilegesRequiredOverridesAllowed`, no `DefaultGroupName`, `DefaultDirName={localappdata}\Programs\Codex Stellaris`, `AppMutex=Local\CodexStellarisTrayMutex`, `CloseApplications=yes`, `ChangesEnvironment=yes`, `OutputBaseFilename=Codex-Stellaris-{#MyAppVersion}-Setup`, all four `/D` macro names (`MyAppVersion`, `MyAppSetupVersion`, `MySourceDir`, `MyOutputDir`), `WorkingDir: "{app}"` on Start Menu, Desktop, and `[Run]` entries, no `:` in shortcut filenames, and no `StellarisCodex` in `[UninstallDelete]` or `[Code]`.
- `test_release_draft_workflow_stages_and_tag_normalization`: uses indentation-anchored regexes to assert `prepare` → `windows-installer` (`runs-on: windows-latest`, `needs: prepare`) → `draft` (`needs: [prepare, windows-installer]`), strips leading `v`, uses `gh api` (not `git ls-remote`) in `draft`, carries over `--target "$GITHUB_SHA"` and `--prerelease`, installs `.[windows,windows-build]`, runs `choco install innosetup --no-progress -y` and `build_windows_installer.py`, and attaches both `Setup.exe` and `SHA256SUMS.txt` in `gh release create`.
- `test_build_script_main_iscc_branch_passes_resolved_paths_and_app_id`: monkeypatches `subprocess.run` (writing a dummy `Setup.exe` on the ISCC call), `download_and_extract_mingit`, `run_bundle_smoke_tests`, `find_iscc`, and `run_installer_roundtrip_test` with `repo_root=tmp_path` and `GITHUB_ACTIONS=true` to assert resolved `/DMySourceDir`/`/DMyOutputDir`, `app_id == APP_ID`, and `SHA256SUMS.txt` containing the dummy installer's real SHA-256 digest.
- `test_wait_for_app_dir_removed_cases`: tests both "already gone" (returns cleanly) and "still present after timeout" (raises `RuntimeError`).
- `test_check_hkcu_not_installed_aborts_when_key_exists` (`@pytest.mark.skipif(sys.platform != "win32", reason="Windows registry")`): patches `winreg.OpenKey` to succeed and asserts `run_installer_roundtrip_test` raises `RuntimeError` before launching `Setup.exe`.

### Step 5: Verify & commit

- Run `ruff check stellaris_codex tests tools packaging`
- Run `python -m pytest -q` (full suite)
- Validate `.github/workflows/release-draft.yml` YAML syntax with `pyyaml` if available (or report whether it was installed).
- If `pyinstaller` and `ISCC.exe` are available locally on Windows, run `python tools/packaging/build_windows_installer.py --test-installer` and note the result (otherwise note clearly which tool is absent and that `windows-latest` will run it).
- Commit all Phase 3 changes on `feat/windows-installer`.
