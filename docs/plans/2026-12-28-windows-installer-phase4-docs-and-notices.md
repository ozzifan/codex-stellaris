# Windows Installer Phase 4 — Documentation, Release Notes Template & Third-Party Notices

**Date:** 2026-12-28
**Phase:** 4 of 4
**Spec:** `docs/specs/2026-12-28-windows-installer-design.md`
**Base Commit:** `f010cff` (Phase 3 complete on `feat/windows-installer`)

**Goal:** Update all user-facing and maintainer documentation, the GitHub release notes template, and `THIRD_PARTY_NOTICES.md` to accurately reflect the Windows installer, system-tray launcher, bundled MinGit, 3-stage `release-draft.yml` workflow, and bundled third-party licenses.

## Constraints

- Keep documentation concise, accurate, and aligned with the implemented code and committed filenames:
  - Installer filename: `Codex-Stellaris-<version>-Setup.exe` (and `SHA256SUMS.txt`).
  - Install path: `%LOCALAPPDATA%\Programs\Codex Stellaris` (per-user, no UAC prompt).
  - User data & logs: `%LOCALAPPDATA%\StellarisCodex` (preserved across upgrades and uninstalls), logs at `%LOCALAPPDATA%\StellarisCodex\logs\codex.log`.
  - Shortcut filenames: `Codex Stellaris` (Start Menu + optional Desktop shortcut).
  - Bundled MinGit version: `2.56.1.2` (from `tools/packaging/build_windows_installer.py`).
  - Config file for installed builds: the install folder is not a supported config location; keep `config.json` in `%LOCALAPPDATA%\StellarisCodex`.
- Do NOT claim the installer is code-signed; clearly document Windows Defender SmartScreen (*"More info → Run anyway"*) and SHA-256 verification.
- Derive bundled Python dependency licenses in `THIRD_PARTY_NOTICES.md` from `importlib.metadata` against the actual environment (no drifting hand-written guesses, no unlisted packages like `opentelemetry-api`). Use `HPND` for `Pillow` and `PSF-2.0` for Python (and its bundled libraries).
- Keep `docs/` free of internal workflow-plugin references or review ruling IDs.

## Files

- Modify: `.github/release-notes-template.md`
- Modify: `README.md`
- Modify: `ARCHITECTURE.md`
- Modify: `CHANGELOG.md`
- Modify: `docs/maintainer-automation.md`
- Modify: `THIRD_PARTY_NOTICES.md`

## Steps

### Step 1: Update `.github/release-notes-template.md`

Replace the *"There is no installer yet."* paragraph under `## Installing` with:
- **Windows:** Download `Codex-Stellaris-{{VERSION}}-Setup.exe` (and optionally verify it against `SHA256SUMS.txt`). It installs per-user under `%LOCALAPPDATA%\Programs\Codex Stellaris` (no admin prompt), includes the system-tray launcher, `codex-stellaris.exe` CLI, and bundled MinGit for Patch Builder, and leaves `%LOCALAPPDATA%\StellarisCodex` untouched on upgrade/uninstall. Because the installer is not yet code-signed, Windows Defender SmartScreen may warn — click **More info → Run anyway** after checking the SHA-256 hash.
- **Linux, macOS, and source installs:** Keep the existing link to `README.md#requirements--installation` and mention `codex-stellaris --check` as a read-only first run.

### Step 2: Update `README.md`

1. Under `## Requirements & Installation`, add a `### Windows Installer` subsection before source installation covering:
   - Downloading `Codex-Stellaris-<version>-Setup.exe` from GitHub Releases and verifying with `SHA256SUMS.txt`.
   - Per-user install (`%LOCALAPPDATA%\Programs\Codex Stellaris`), no Python/Node.js/Git/admin required, bundled MinGit for Patch Builder.
   - SmartScreen note (*More info → Run anyway*).
   - System-tray launcher (`Codex Stellaris.exe`): menu items (*Open Codex*, *Open Data Folder*, *View Log*, *Quit*), single-instance behavior (re-launching opens the existing browser URL), rotating log at `%LOCALAPPDATA%\StellarisCodex\logs\codex.log`.
   - Optional installer tasks: Desktop shortcut (on by default) and adding `codex-stellaris.exe` to user `PATH` (off by default).
   - Uninstall leaves `%LOCALAPPDATA%\StellarisCodex` intact.
2. Label the existing `Python 3.11+` / `Git` requirements bullets as **source-install requirements** so they do not contradict the Windows installer subsection.
3. Update **Where Codex Keeps Its Data** to list `runtime.json` and `logs/` (`logs/codex.log`), add a one-line note on the tray launcher flags (`--smoke`, no `--host`/`--allow-host`), and state that the install folder is not a supported config location (keep `config.json` in `%LOCALAPPDATA%\StellarisCodex`).
4. Update the repository/architecture tree in `README.md` to mention `runtime.py`, `tray.py`, and `packaging/`.

### Step 3: Update `ARCHITECTURE.md`

Add concise notes for:
- `stellaris_codex/runtime.py` (`is_frozen()`, `bundle_dir()`, `install_dir()`, `bundled_git_path()`).
- `stellaris_codex/tray.py` (background Uvicorn server thread, rotating file logs, Windows single-instance mutex + `runtime.json`, lazy `pystray`/`PIL` imports, isolated `--smoke` mode).
- Frozen Windows distribution (`packaging/windows/`, `tools/packaging/`, dual-EXE shared `_internal/` PyInstaller bundle, bundled MinGit, Inno Setup per-user installer).

### Step 4: Update `CHANGELOG.md`

Under `## [Unreleased]`, add an entry summarizing the Windows per-user installer, system-tray launcher, shared-runtime `codex-stellaris.exe` CLI, bundled MinGit (`2.56.1.2`), single-instance handoff, rotating logs, and automated 3-stage `release-draft.yml` build/attachment.

### Step 5: Update `docs/maintainer-automation.md`

1. Update the `release-draft.yml` row in the workflow table to describe the 3-stage `prepare` → `windows-installer` → `draft` workflow that builds and attaches `Codex-Stellaris-<version>-Setup.exe` and `SHA256SUMS.txt` alongside creating the draft release.
2. Update **Making a release** to note that the draft release now automatically includes the Windows installer `.exe` and `SHA256SUMS.txt`, and document the local build command (`python tools/packaging/build_windows_installer.py --version <version>` and `--skip-inno` / `--test-installer`, noting that `--test-installer` refuses to run on a machine where Codex is already installed).

### Step 6: Update `THIRD_PARTY_NOTICES.md`

Add a `## Windows Installer Bundle` section covering:
- **Python runtime** — PSF-2.0 (and its bundled libraries).
- **MinGit (`2.56.1.2`, Git for Windows)** — GPLv2.
- **pystray** — LGPLv3 (optional `[windows]` extra, bundled only in the Windows installer).
- **Pillow** — HPND (optional `[windows]` extra, bundled only in the Windows installer).
- **PyInstaller bootloader** — GPLv2 with the PyInstaller bootloader exception (used to build the Windows executables).
- **Bundled runtime Python dependencies** — inspect the installed runtime closure using `importlib.metadata` (recursively following `Requires-Dist` from `fastapi`, `uvicorn`, `httpx`, `psutil`, excluding extras) and list the actual installed packages with their metadata licenses verbatim.

### Step 7: Verify & commit

- Run `ruff check stellaris_codex tests tools packaging`
- Run `python -m pytest -q` (full suite)
- Verify `python tools/release/draft_release_notes.py` still validates the current repo version cleanly (writing notes to a temp file, not into the repo).
- Confirm `docs/` and `.github/release-notes-template.md` have no stray internal workflow references or ruling IDs.
- Commit all Phase 4 changes on `feat/windows-installer`.
