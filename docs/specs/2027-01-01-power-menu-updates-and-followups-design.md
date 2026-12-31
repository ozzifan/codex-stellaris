# Power Menu Version Status, Self-Update / Release Check & PR #59 Error-Log Follow-Ups — Design Specification

**Date:** 2027-01-01  
**Feature Slug:** `power-menu-updates-and-followups`  
**Workflow Kind:** `feature`  
**Parent Project:** Codex: Stellaris (`stellaris_codex`)  
**Roadmap / Backlog Items:** `Q10` + PR #59 Minor Follow-Ups

---

## 1. Intent & Why

Users running Codex: Stellaris—whether from a **Windows installer** build or a **local git checkout / CLI** install—currently have no way inside the app to see which version or commit is running, jump to the GitHub repository, check whether a newer release or commit is available, or pull updates without dropping to a terminal.

In parallel, five small follow-up improvements from the post-merge review of PR #59 (`error.log` diff) remain queued in the follow-up backlog: unquoted spaced Windows paths, running-process and staleness guards on `error-log/pin`, lock-free error-log parsing, skipping a duplicate pre-parse process check on Apply/Resume, and a one-line README tip.

This spec combines **Q10** and the **5 PR #59 follow-ups** into one cohesive feature branch.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
1. **Power menu version & repo info:** Show the running Codex version, install mode (Windows installer vs. git checkout with branch/commit/commits-since-tag vs. Python package), and a link to the GitHub repository inside the TopBar Power menu.
2. **Manual, offline-by-default update check:** Add an explicit **Check for updates** button in the Power menu (cached for the server session once checked) that checks:
   - GitHub Releases (`/repos/ozzifan/codex-stellaris/releases?per_page=10`, including beta pre-releases, excluding drafts) for `Codex-Stellaris-*-Setup.exe` assets on Windows installer builds (and non-draft releases on package installs).
   - `git fetch` + upstream ahead/behind status on local git checkouts.
3. **Safe update actions per install type:**
   - **Git / source checkout:** One-click **Update now** running `git fetch --quiet origin main`, re-checking all guards (on `main`, no tracked dirty changes, `ahead == 0`, `pyproject.toml` `dependencies`/`requires-python` unchanged, not indexing, loopback client, single-flight lock), then `git merge --ff-only origin/main` followed by automatic Codex restart reusing the existing restart-reconnect flow (showing `old_commit` if restart times out).
   - **Windows installer / package:** Display an **Update available** badge/link opening the GitHub Release page (or installer download URL).
4. **Windows installer version stamp:** Stamp `install_meta.json` into the Windows bundle at build time (`build_windows_installer.py`) without modifying `.iss` or `.github/workflows/`.
5. **PR #59 error-log follow-ups & malformed-quote attribution fix:** Resolve all five queued items plus the `in file: " file: common/...` unclosed-quote path-extraction bug cleanly without breaking external library contracts.

### Non-Goals
- Automatic outbound network calls on app startup or background polling for updates.
- Downloading, verifying, or launching the Windows `.exe` installer from inside Codex (avoids UAC/antivirus/in-place-overwrite complexity).
- Running `npm install` or `npm run build` during git self-update (git checkouts rely on committed `stellaris_codex/static/`).
- Modifying `.github/workflows/release-draft.yml` or `packaging/windows/codex-stellaris.iss`.
- Re-implementing already-shipped backlog items (Workshop orphan pruning, Disabled-Mod Triage direct Enable / clickable cards, and PR #45 cleanups were shipped in `triage-ux-and-followups`).

### Anti-Goals (Failure Modes to Avoid)
- Any unsolicited outbound HTTP or `git fetch` request before the user clicks **Check for updates**.
- `GET /api/status` slowing down or blocking on `git` subprocesses.
- `git merge` mutating a dirty working tree, non-`main` branch, or diverged history, applying an update whose `pyproject.toml` dependency changes would crash Codex on restart, or hanging indefinitely waiting for interactive git/GCM credentials.
- Breaking `stellaris_codex/validate/baseline.py` (`_ERROR_LOG_FILE_RE` with path in group 1 or 2, `_is_benign_error_log_line`) or `parse_error_log_cached`'s signature, which are imported by downstream tools.

---

## 3. Constraints

- **Offline-by-default:** `GET /api/system/version` is strictly local (reads `install_meta.json` or runs local read-only `git` commands). Network access occurs only on `POST /api/system/update/check` and `POST /api/system/update/apply`.
- **Loopback security:** Both `POST /api/system/update/check` and `POST /api/system/update/apply` enforce `_require_loopback_client(request)` (matching `/api/system/restart` and `/api/system/shutdown`, with a generalized 403 message `"This system action is only allowed from localhost."`).
- **Readiness gate (`stellaris_codex/api/app.py`):** Exempt `GET /api/system/version` and `POST /api/system/update/check` from `_readiness_gate` so the Power menu works while indexing. Leave `POST /api/system/update/apply` gated (`503` while indexing, plus its `409` race guard).
- **Concurrency:** Long I/O (`git`, `httpx`, `parse_error_log_cached`, `workspace.list_patches()`) must not hold `state._lock`.
- **Running-process & read-only safety:** `POST /api/validate/error-log/pin` must refuse (`409`) while Stellaris or Paradox Launcher is running (`blocked_apply`) and refuse (`403`) in read-only mode.
- **No workflow file changes:** Keep `.github/workflows/` untouched so Project Supervisor can auto-merge the PR.

---

## 4. Approaches Considered

| Approach | Summary | Trade-offs | Decision |
|---|---|---|---|
| **Approach 1 (Selected)** | Dedicated `stellaris_codex/version_info.py` + `GET /api/system/version`, `POST /api/system/update/check`, `POST /api/system/update/apply`; promote `packaging>=23` to runtime `dependencies`; stamp `install_meta.json` in `build_windows_installer.py`. | Adds `packaging` (tiny, pure-Python, already used in dev/build) to runtime deps and adds 3 focused system routes. Keeps `GET /api/status` fast and isolated from git subprocesses; guarantees identical PEP-440 / SemVer comparison (`0.1.0b9` vs `0.1.0-beta.9`) across build, release, and runtime. | **Picked by maintainer** |
| **Approach 2 (Rejected)** | Embed version info in `GET /api/status` + write a custom SemVer/PEP-440 comparator with no new runtime dependency. | Avoids adding `packaging` and one GET route, but couples `CodexState.status_payload()` to `git` subprocesses and duplicates pre-release version comparison logic (`b9`, `-beta.9`, `rc1`) already solved by `packaging`. | Rejected |

---

## 5. Detailed Design — Part A: Q10 (Power Menu Version Info & Updates)

### 5.1 Runtime Dependencies (`pyproject.toml`)
- Move `"packaging>=23"` into `[project].dependencies` alongside `fastapi`, `uvicorn`, `httpx`, and `psutil` (keep `windows-build` and `dev` clean without conflicting pins).

### 5.2 Windows Installer Metadata (`tools/packaging/build_windows_installer.py`, `packaging/windows/codex-stellaris.spec`)
- Add a helper `write_install_meta(bundle_root: Path, *, version: str, commit_sha: str | None) -> Path` that writes `bundle_root / "install_meta.json"` right after PyInstaller and MinGit extraction succeed (before `run_bundle_smoke_tests`):
  ```json
  {
    "version": "0.1.0-beta.9",
    "commit_sha": "4eaf3ab...",
    "channel": "windows-installer",
    "built_at": "2027-01-01T00:00:00Z"
  }
  ```
- Resolve `commit_sha` via `git rev-parse HEAD` in `repo_root` (fallback to `os.environ.get("GITHUB_SHA")`, else `None`).
- Inno Setup (`packaging/windows/codex-stellaris.iss`) already copies `Source: "{#MySourceDir}\*"` recursively into `{app}`, so `install_meta.json` lands directly in `{app}\install_meta.json` with zero `.iss` or workflow edits.
- Add `"packaging.version"` to `common_hiddenimports` in `packaging/windows/codex-stellaris.spec` so PyInstaller reliably bundles it despite the lazy import.
- Assert in `run_bundle_smoke_tests` and `run_installer_roundtrip_test` that `install_meta.json` exists, parses as a JSON object with `channel == "windows-installer"` and non-empty string `version`. Also verify in `run_bundle_smoke_tests` that `packaging.version` is importable and version comparison works inside the frozen bundle (without network access).

### 5.3 Version & Update Service (`stellaris_codex/version_info.py`)

Constants:
- `GITHUB_REPO = "ozzifan/codex-stellaris"`
- `GITHUB_REPO_URL = "https://github.com/ozzifan/codex-stellaris"`
- `GITHUB_RELEASES_API_URL = "https://api.github.com/repos/ozzifan/codex-stellaris/releases?per_page=10"`
- `INSTALLER_ASSET_RE = re.compile(r"^Codex-Stellaris-.+-Setup\.exe$", re.IGNORECASE)`

#### Shared Git Execution & Consistent Display Version
- **Shared git lookup & subprocess hygiene:** Extract/share git executable resolution (`resolve_git_executable()` in `stellaris_codex/runtime.py`, used by both `patch/workspace.py` and `version_info.py`). Always pass `creationflags=subprocess.CREATE_NO_WINDOW` on `win32` (preventing flashing console windows in the tray app) and set `GIT_TERMINAL_PROMPT=0` and `GCM_INTERACTIVE=never` in subprocess `env`.
- **Single display version format:** Normalize display versions consistently to SemVer style (e.g., `0.1.0-beta.9`, matching `web/package.json` and `install_meta.json`) by converting PEP-440 pre-release tags (`a` → `-alpha.`, `b` → `-beta.`, `rc` → `-rc.`) when formatting `stellaris_codex.__version__` (`0.1.0b9` → `0.1.0-beta.9`).
- **Lazy `packaging` import:** Use a literal `from packaging.version import InvalidVersion, Version` inside the GitHub Releases comparison helper (not `importlib` and not at module level) and turn `ImportError` into a clear `UpdateCheckError("The 'packaging' package is required to check releases. Run 'pip install -e .' and restart Codex.")`.

#### Local Version Inspection (`get_version_info(*, repo_root: Path | None = None, git_exe: str | None = None) -> VersionInfo`)
Strictly local, zero network calls (optional keyword-only `repo_root` and `git_exe` seams allow testing against temporary clones without monkeypatching internals):
1. **Frozen (`runtime.is_frozen()`):**
   - `install_mode = "windows-installer"`
   - Read `runtime.install_dir() / "install_meta.json"` if present and parses as a JSON `dict` with a non-empty string `version`; use its `version`, `commit_sha` (shortened to 7 chars for display if full 40-char SHA, only if `isinstance(..., str)`), and `built_at`.
   - Fallback if `install_meta.json` is missing, unreadable, not a dict, or lacks a non-empty string `version`: `version = format_display_version(stellaris_codex.__version__)`, `commit_sha = None`, `built_at = None`.
2. **Git checkout (not frozen, `(repo_root / ".git").exists()`, and `resolve_git_executable()` resolves):**
   - `install_mode = "git"`
   - Run read-only `git` commands in `repo_root` with `timeout=5.0`:
     - `git rev-parse --short HEAD` → `commit_sha`
     - `git rev-parse --abbrev-ref HEAD` → `branch` (`None` or `"HEAD"` when detached)
     - `git describe --tags --long --abbrev=7` → split **from the right** via `rsplit("-", 2)` so hyphenated tags like `v0.1.0-beta.9-46-g4eaf3ab` parse cleanly into `tag="v0.1.0-beta.9"`, `commits_since_tag=46` (gracefully `tag = None, commits_since_tag = None` if repo has no tags or shallow clone lacks tags)
     - `git status --porcelain --untracked-files=no` → `dirty = bool(stdout.strip())` (ignores untracked files so a new spec/note file does not falsely mark the checkout dirty)
   - Any non-zero exit or timeout on local git commands yields a degraded `VersionInfo` (keeping `install_mode="git"`, setting failed fields to `None`, and recording a concise `git_error` string) — never raising an unhandled exception or HTTP 500.
   - `version = format_display_version(stellaris_codex.__version__)` (alongside `tag` and `commits_since_tag`).
3. **Python package (not frozen, no `.git` or no `git` binary):**
   - `install_mode = "package"`
   - `version = format_display_version(stellaris_codex.__version__)`

Always includes `repo_url = GITHUB_REPO_URL`.

#### Dependency-Change Guard Helper (`_pyproject_deps_changed(repo_root: Path, *, git_exe: str | None = None)`)
- Compare `[project].dependencies` and `[project].requires-python` between `HEAD` and `origin/main` using `git show HEAD:pyproject.toml` and `git show origin/main:pyproject.toml` parsed with stdlib `tomllib` (ignoring version bumps so routine releases are not blocked).
- Returns `True` if either field changed (or if `pyproject.toml` differs and cannot be parsed cleanly), blocking in-app apply so a new runtime dependency cannot leave Codex unable to start with an `ImportError`.

#### Update Check (`check_for_updates(info: VersionInfo, *, repo_root: Path | None = None, git_exe: str | None = None) -> UpdateCheckResult`)
Triggered only on explicit `POST /api/system/update/check`:
- **`windows-installer` and `package`:**
  - Lazily import `packaging.version.Version` (raising `UpdateCheckError` on `ImportError`).
  - Call `httpx.get(GITHUB_RELEASES_API_URL, headers={"Accept": "application/vnd.github+json", "User-Agent": f"codex-stellaris/{info.version}"}, timeout=10.0, follow_redirects=True)`.
  - Raise `UpdateCheckError` on transport error, timeout, non-200 status (with specific message on HTTP 403/429 GitHub rate limit), malformed JSON, a non-`list` response body, or non-`dict` release items.
  - Iterate non-draft releases (`not rel.get("draft")`). For `windows-installer`, require at least one asset whose `name` matches `INSTALLER_ASSET_RE`; for `package`, any non-draft release qualifies.
  - Parse `tag_name.lstrip("v")` with `packaging.version.Version`; skip unparseable tags; pick the highest version.
  - Parse `info.version.lstrip("v")` with `packaging.version.Version`.
  - `update_available = latest_ver > current_ver` (if no matching release exists, `update_available = False`).
  - Populate `latest_version` (normalized display format from winning release `tag_name.lstrip("v")`), `release_url` (`html_url`), `asset_name`, `asset_url` (`browser_download_url`), `can_apply_update = False`, `checked_at` (UTC ISO-8601).
- **`git`:**
  - Run `git fetch --quiet origin main` in `repo_root` with `timeout=20.0` (raise `UpdateCheckError` on non-zero exit / timeout).
  - Always compare against `origin/main` (not `@{u}`, which misreports on feature branches or fails when no upstream is configured):
    - `git rev-list --left-right --count HEAD...origin/main` → `(ahead_count, behind_count)`
    - `git rev-parse --short origin/main` → `latest_commit`
  - `update_available = behind_count > 0`.
  - Re-check `dirty` (`git status --porcelain --untracked-files=no`) and `deps_changed = _pyproject_deps_changed(repo_root, git_exe=git_exe)` when `update_available`.
  - `can_apply_update = update_available and branch == "main" and not dirty and ahead_count == 0 and not deps_changed`.
  - When `update_available` and not `can_apply_update`, set `blocked_reason` (checked in priority order):
    - `branch != "main"` → `"Switch to branch 'main' to update from Codex."`
    - `dirty` → `"Local working tree has uncommitted changes."`
    - `ahead_count > 0` → `"Local branch has commits ahead of origin/main."`
    - `deps_changed` → `"Dependencies changed in pyproject.toml. Update manually: run 'git pull' then 'pip install -e .'"`

#### Apply Git Update (`apply_git_update(*, repo_root: Path | None = None, git_exe: str | None = None) -> GitUpdateResult`)
Triggered only by `POST /api/system/update/apply`:
1. Acquire a module-level single-flight `threading.Lock` non-blockingly (`acquire(blocking=False)`); if already held (double-click or second tab), raise `UpdateApplyError("An update is already in progress.")` (mapped to `HTTP 409`). Release in `finally`.
2. Run `git fetch --quiet origin main` (`timeout=20.0`) **before** checking guards and merging, so network timeouts cannot interrupt file writes and the merge always targets the freshly fetched `origin/main`.
3. Re-verify all guards (TOCTOU guard): `install_mode == "git"`, `branch == "main"`, `not dirty` (`--untracked-files=no`), `ahead_count == 0` against `origin/main`, and `not _pyproject_deps_changed(repo_root, git_exe=git_exe)`. Raise `UpdateApplyError` (`HTTP 409`) if any guard fails.
4. Record `old_commit = git rev-parse --short HEAD`.
5. If `behind_count == 0`, return `GitUpdateResult(old_commit=old_commit, new_commit=old_commit, already_up_to_date=True)` without running a merge or scheduling a restart.
6. Run `git merge --ff-only origin/main` in `repo_root` with `timeout=30.0` (on timeout, kill git's process tree via `psutil` before draining pipes). On refused merge (`returncode != 0`) or `OSError` (such as an untracked-file conflict), nothing was updated — raise `UpdateApplyError` carrying `old_commit`, git stderr/stdout detail, and a safe non-destructive hint (`"Nothing was updated. Fix what git reports (move or rename any files it lists), then try again."`) without suggesting `git reset --hard`. On timeout or post-merge `rev-parse` failure, carry `old_commit` and the recovery hint (`"Run 'git status', then 'git merge --ff-only origin/main' or 'git reset --hard origin/main'."`), mapped to `HTTP 409`.
7. Record `new_commit = git rev-parse --short HEAD`.
8. Return `GitUpdateResult(old_commit=old_commit, new_commit=new_commit, already_up_to_date=False)`.

### 5.4 System API Routes (`stellaris_codex/api/routers/system.py` & `schemas.py`)

- **`GET /api/system/version` → `VersionInfoResponse`** *(exempt from `_readiness_gate` in `app.py`)*
  - Calls `get_version_info()` (no `state._lock` needed).
  - Attaches `last_update_check: UpdateCheckResponse | None` from `request.app.state._last_update_check` (in-memory session cache; `None` until the user clicks **Check for updates**).
- **`POST /api/system/update/check` → `UpdateCheckResponse`** *(exempt from `_readiness_gate` in `app.py`)*
  - `_require_loopback_client(request)` (generalize 403 detail in `system.py:165` to `"This system action is only allowed from localhost."`).
  - Calls `get_version_info()` then `check_for_updates(info)`.
  - Stores result on `request.app.state._last_update_check` and returns it.
  - Maps `UpdateCheckError` → `HTTP 502` with clean `detail`.
- **`POST /api/system/update/apply` → `UpdateApplyResponse`** *(remains gated by `_readiness_gate` → `503` while indexing)*
  - `_require_loopback_client(request)`.
  - If `state.is_indexing()` → `HTTP 409` (`"Indexing is currently in progress. Wait for it to finish before updating."`) for races past the middleware gate.
  - If `runtime.is_frozen()` or not a git checkout → `HTTP 400`.
  - Runs `apply_git_update()` in a `try ... finally` that clears `request.app.state._last_update_check` on **every** apply outcome (success, already up to date, or `UpdateApplyError`), so stale `can_apply_update: True` state never lingers.
  - Maps `UpdateApplyError` → `HTTP 409` (including `old_commit` and recovery hint in `detail` whenever the merge was attempted).
  - If `result.already_up_to_date`: returns `200` `{"status": "already_up_to_date", "instance_id": None, "old_commit": ..., "new_commit": ..., "restart_required": False}` (no restart scheduled).
  - If `restart_fn` is set on `request.app.state`: calls `_schedule_lifecycle_action(restart_fn)` and returns `JSONResponse(status_code=202, content={"status": "restarting", "instance_id": SERVER_INSTANCE_ID, "old_commit": ..., "new_commit": ..., "restart_required": False})`.
  - Else (e.g., running under bare `uvicorn`): returns `200` `{"status": "updated", "instance_id": None, "old_commit": ..., "new_commit": ..., "restart_required": True}`.

### 5.5 Frontend Power Menu (`web/src/components/TopBar.tsx`, `client.ts`, `types.ts`, `App.tsx`)

- Widen Power menu dropdown from `w-44` to `w-64`.
- When the Power menu opens, lazily call `api.getSystemVersion()` (local-only, zero network) if not yet loaded (or refresh local metadata).
- Render a footer section separated by `border-t border-slate-800` below `Backups…`, `Restart Codex`, `Shut Down Codex`:
  - **Version row:** `Codex: Stellaris` on the left, `v<version>` in monospace on the right.
  - **Subtitle row:**
    - `git`: `<branch> · <commit_sha>` plus `(+N commits)` when `commits_since_tag > 0`, and a subtle amber `(dirty)` tag when `dirty` is true.
    - `windows-installer`: `Windows installer` (with short `commit_sha` if present).
    - `package`: `Python package`.
  - **Update status & action area:**
    - Initial state (not checked yet): **Check for updates** button.
    - While checking: disabled spinner (`Checking…`).
    - Checked & up to date: green/muted `"Up to date"` + subtle `Re-check` link/button.
    - Checked & update available:
      - `git` with `can_apply_update`: **Update now (`N` behind)** button + `Re-check`. Clicking confirms unsaved edits via `confirmLeaveActiveTab()` (same as `handleRestartServer`), immediately sets `setBusyAction("update")` (disabling the Power button and action buttons during the fetch+merge so no new edits or double-clicks can occur while waiting), calls `api.applySystemUpdate()` (displaying `ApiError.detail` for both `503` indexing and `409` conflict errors, including `old_commit`/recovery hint when present), and on `status === "restarting"` sets `restartingFromInstanceIdRef.current = res.instance_id`, stores `res.old_commit`, and sets `setPowerState("restarting")` so the existing reconnect overlay handles restart seamlessly. Always clears `busyAction` in `finally` (and refreshes `getSystemVersion()` after non-restarting errors or `already_up_to_date` so the cached state is no longer stale). If `powerState` reaches `"restart_timeout"` after an update, display `old_commit` (e.g., `git reset --hard <old_commit>`) so the user knows which commit to roll back to. If `status === "already_up_to_date"`, shows an info toast. If `status === "updated"`, shows a toast noting Codex updated and needs a manual restart.
      - `git` with `!can_apply_update`: amber text showing `N behind` + `blocked_reason` + `Re-check`.
      - `windows-installer` / `package`: clickable link **Update available: v<latest_version> ↗** opening `release_url` (or `asset_url`) in a new tab (`target="_blank" rel="noopener noreferrer"`), plus `Re-check`.
    - Check error: compact rose inline error message + `Retry`.
  - **Repository link:** `GitHub Repository ↗` opening `repo_url` (`https://github.com/ozzifan/codex-stellaris`) in a new tab.
- Keep `TopBar.tsx` working even when `onRestart`/`onShutdown` are omitted (note: currently the Power button only renders when `onRestart || onShutdown`; keep that guard or show it always — builder's call, keeping existing guard avoids breaking existing TopBar tests that omit lifecycle props).

---

## 6. Detailed Design — Part B: PR #59 Error-Log Follow-Ups & Malformed-Quote Fix

### 6.1 Unquoted Absolute Windows Paths with Spaces & `in file: " file: ...` Fix (`baseline.py`, `error_log.py`)
- **Malformed unclosed quote (`in file: " file: common/...`, 301 real log entries):**
  - Stellaris emits lines like `in file: " file: common/scripted_effects/foo.txt`. Currently `_ERROR_LOG_FILE_RE` (`r'\bfile:\s*(?:"([^"]+)"|([^\s,;]+))'`) backtracks to group 2 and captures a single `"` as the file path, preventing mod attribution.
  - Exclude `"` from group 2 in `baseline.py`'s `_ERROR_LOG_FILE_RE`: `r'\bfile:\s*(?:"([^"]+)"|([^"\s,;]+))'` (preserving the group 1 / group 2 contract for downstream library consumers).
  - Iterate `_ERROR_LOG_FILE_RE.finditer(...)` in both `extract_error_log_path` (`baseline.py`) and `extract_raw_path_and_line` (`error_log.py`), taking the first match whose `(m.group(1) or m.group(2) or "").strip()` is non-empty (so an empty/whitespace quoted `file: " "` also skips to the real `file: common/...`).
  - **Signature-hash note:** Because signatures are prefixed with the extracted relpath (`error_log.py:251-252`), entries previously stored under the bogus `"` path will hash differently after upgrading and appear as new once until the user re-pins. Document this in `CHANGELOG.md` and `README.md`.
- **Unquoted absolute Windows paths with spaces (`stellaris_codex/validate/error_log.py`):**
  - In `extract_raw_path_and_line(text)`, evaluate `file:` markers **left-to-right per marker** (so a spaced path in a later marker can never beat an earlier valid `file:` marker): for each `file:` match, try (1) quoted group 1 if non-empty, (2) drive-letter spaced path starting at that marker (`[a-zA-Z]:[\\/][^"\r\n]*?\.(?:<ext>)` before `:`, `,`, `;`, `line `, or whitespace/EOL, reusing `_BARE_EXTS`), (3) bare unquoted group 2 if non-empty. Stop at the first marker yielding a non-empty path and compute `end_pos` from that match.
  - Unquoted UNC paths with spaces (e.g. `\\server\share\...`) are intentionally out of scope.
  - **Why restricted to drive-letter paths:** Multi-file `inline_script` lines such as `file: common/buildings/x.txt:701(inline_script) common/inline_scripts/.../toggled_code.txt` contain spaces and end in `.txt`; a relative spaced-path pattern merges them into one bogus path and breaks baseline signature hashes. Restricting to `[a-zA-Z]:[\\/]` leaves all relative `inline_script` lines untouched while still parsing `file: C:/Program Files (x86)/Steam/.../gfx/a.dds`.
  - Do **not** change `parse_error_log_cached`'s signature.

### 6.2 Running-Process & Staleness Guards on `POST /api/validate/error-log/pin`
- **Backend (`stellaris_codex/api/routers/validate.py`, `schemas.py`):**
  - Add optional request body `PinErrorLogRequest(force: bool = False)` (default `None` so callers sending an empty body still work).
  - **Hard block (`HTTP 409`):** If `resolve_paradox_status_fn()().get("blocked_apply")` is True (Stellaris or Paradox Launcher running, or check failed), always refuse pinning — even if `force=True`.
  - **Soft block (`HTTP 409` unless `force=True`):** Compute staleness warnings for the current `error.log` with `patches=None` (matching `error_log_capture.py:69`, since `dlc_load_newer` and `load_order_mismatch` do not use patches — avoiding a duplicate `workspace.list_patches()` scan). If any warning has code `"dlc_load_newer"` or `"load_order_mismatch"` and `not force`, return `HTTP 409` with a structured JSON `detail` (`{"code": "stale_error_log", "reason": "<clear explanation>", "warning_codes": [...]}`) so clients can distinguish overridable staleness from a running-game hard block.
- **Frontend (`web/src/api/client.ts`, `web/src/views/ValidateView.tsx`):**
  - Update `api.pinErrorLogBaseline(force?: boolean)` to send `{ force: true }` when `force` is true (and capture optional `code` on `ApiError` from `detail.code`).
  - In `ValidateView.tsx`'s `handlePinCurrentLog`, when `ApiError` has `status === 409` and `code === "stale_error_log"`, prompt `window.confirm(...)` with the server's reason and, if confirmed, retry `api.pinErrorLogBaseline(true)`.

### 6.3 Lock-Free Read/Parse on Error-Log Endpoints (`stellaris_codex/api/error_log_capture.py`, `validate.py`)
- Replace `build_error_log_report_locked` (whose only callers are the three error-log routes in `validate.py`; delete the locked helper) with `build_error_log_report(state: CodexState, *, compare: Literal["auto", "last_run", "pinned", "all"] = "auto") -> dict[str, Any]` following the same 3-phase pattern as `capture_last_run_error_baseline`:
  1. **Snapshot under `state._lock`:** capture `playset` (or `None`), `user_dir`, `game_dir`, `world_index`, `descriptors = dict(state.descriptor_map)`, `compat_version`, `fallback_gv`, `error_log_cache`, `error_baseline_store`, `workspace`.
  2. **Compute outside `state._lock`:** load baseline record, run `parse_error_log_cached`, `build_disk_roots`, `aggregate_with_disk_roots`, `classify_error_log_entries`, `workspace.list_patches()`, `compute_staleness_warnings`, `read_session_game_version`, `diff_error_log_report`.
  3. **Commit under `state._lock`:** update `state.error_log_cache = out_cache` if the log was parsed.
- Apply the same 3-phase lock-free pattern to `POST /api/validate/error-log/pin`:
  1. Snapshot under `state._lock` (validate `not read_only`, active playset exists, `user_dir` configured, capture `snapshotted_enabled_ids = _enabled_mod_ids(ps)`).
  2. Outside `state._lock`: check `resolve_paradox_status_fn()().get("blocked_apply")`, stat `error.log` and `dlc_load.json` (`_stat_file_sig`), parse & build slot, run `compute_staleness_warnings(..., patches=None)`, enforce `force` guard.
  3. Brief `with state._lock:` commit: re-verify `not state.read_only`, `not resolve_paradox_status_fn()().get("blocked_apply")`, active playset slug still matches, `_enabled_mod_ids(current_playset) == snapshotted_enabled_ids` (refuse with `409` if the playset changed mid-pin), AND re-stat `error.log` and `dlc_load.json` (mirroring `capture_last_run_error_baseline` lines 205-211 — refuse with `409` if either file changed mid-pin); update `state.error_log_cache` and call `state.error_baseline_store.save_pinned(slug, slot)`.
  4. Return `build_error_log_report(state, compare="pinned")` outside the lock.
- Update `DELETE /api/validate/error-log/pin` to perform the `read_only`/clear step under `state._lock` and then call lock-free `build_error_log_report(state, compare="auto")` outside the lock.
- **Warm `state.error_log_cache` before `audit_baseline`:** In `GET /api/validate/baseline` (and the baseline ignore/unignore routes calling `_audit_baseline_locked` at `validate.py:510, 591`), pre-warm `state.error_log_cache` outside `state._lock` using the same snapshot → `parse_error_log_cached` → commit helper so `audit_baseline` hits a warm cache instead of parsing cold `error.log` under `state._lock`.

### 6.4 Skip Duplicate Pre-Parse Process Check (`error_log_capture.py`, `playsets.py`, `saves.py`)
- Add keyword-only parameter `already_checked_idle: bool = False` to `capture_last_run_error_baseline(state: CodexState, *, already_checked_idle: bool = False) -> str | None`.
- When `already_checked_idle` is `True`, skip the pre-parse `resolve_paradox_status_fn()().get("blocked_apply")` check (line 191), while **always** keeping the post-parse commit-time TOCTOU re-check under `state._lock` (line 206).
- Pass `already_checked_idle=True` from `apply_playset` (`playsets.py:606`) and `resume_campaign` (`saves.py:518`). Leave `post_launch` (`system.py:107, 122`) at the default `False`.

### 6.5 README Tip (`README.md`)
- Under **Error Log Diff**, add a one-line tip noting that starting Stellaris via Codex (**Launch** / **Resume**) — or clicking **Apply to Paradox** between external Steam/Launcher runs — ensures each session's `error.log` is archived before the next launch overwrites it.

---

## 7. Verification & Documentation

- **Backend unit tests (`pytest`):**
  - `tests/test_version_info.py`: `install_meta.json` reading, bad-shape JSON (list / missing `version`) & fallback, display version normalization (`0.1.0b9` → `0.1.0-beta.9`), git info parsing (`git describe` hyphenated tag `rsplit("-", 2)`, `--untracked-files=no`, detached, broken-git/timeout degradation without raising, no-git fallback), lazy `packaging` ImportError handling, GitHub Releases filtering (skips drafts, non-list/non-dict responses, includes beta prereleases, matches `Codex-Stellaris-*-Setup.exe`, compares `0.1.0b9` vs `0.1.0-beta.10` and `0.1.0`), git update check against `origin/main` (including feature branch with no upstream, using `repo_root` seam against temp clones), `pyproject.toml` dependency-change guard (ignores version bump, blocks on `dependencies`/`requires-python` diff), and apply guards (single-flight lock, `behind_count == 0` already-up-to-date, non-`main`, dirty, ahead, untracked-file overwrite `409` with recovery hint + `old_commit`, `git merge --ff-only origin/main` success).
  - `tests/test_system_update_routes.py`: `GET /api/system/version` & `POST /api/system/update/check` work while indexing (readiness gate exempt), session cache, loopback guard (`403` generalized message), `502` on error, `POST /api/system/update/apply` (gated `503` while indexing, loopback guard, `400` frozen, `409` on concurrent apply or guard failure, clears cached check on both success and failure, `200 already_up_to_date`, `202` restart vs `200` no-restart).
  - `tests/test_windows_packaging.py`: verify `write_install_meta` writes expected JSON fields, `codex-stellaris.spec` includes `packaging.version`, and bundle smoke test checks `install_meta.json` + `packaging.version` usability.
  - `tests/test_runtime.py`: update `_require_git` monkeypatches for shared `runtime.resolve_git_executable()`.
  - `tests/test_error_log_diff.py`: `in file: " file: common/...` unclosed-quote attribution (in both `baseline.py` and `error_log.py`), per-marker left-to-right priority (earlier relative marker beats later spaced drive-letter marker), drive-letter spaced Windows path extraction, regression test confirming `file: common/buildings/x.txt:701(inline_script) common/inline_scripts/.../toggled_code.txt` keeps its existing path, pre-fix baseline hash-resurface test, `pin` `409` when `blocked_apply=True` (even with `force=True`), `pin` `409` with `code="stale_error_log"` on `dlc_load_newer`/`load_order_mismatch` (without calling `list_patches()`) and `200` with `force=True`, `pin` `409` on mid-pin `error.log`/`dlc_load.json` stat change or `enabled_mod_ids` mismatch, `already_checked_idle=True` skips pre-parse check while keeping commit-time check, and lock-free `GET`/`POST`/`DELETE` + `GET /api/validate/baseline` cache pre-warm verification.
- **Frontend tests (`vitest`):**
  - `web/src/__tests__/App.test.tsx`: add `getSystemVersion` to the mocked `../api/client` so existing Power menu tests continue to pass, plus coverage for the `busyAction` lock during apply and `old_commit` display on `restart_timeout`.
  - `TopBar` Power menu tests: renders version/commit/GitHub link, manual **Check for updates** button (no fetch on mount), up-to-date state, Windows installer update link, git **Update now** triggering busy state then restart state, `already_up_to_date` toast, and error state.
  - `ErrorLogPanel` / `ValidateView` test: `409 stale_error_log` triggers confirm dialog and retries with `force: true`; running-game `409` shows error without force-retry.
- **Build & docs:**
  - Rebuild `stellaris_codex/static/` (`npm run build --prefix web`).
  - Update `CHANGELOG.md` (`[Unreleased]`, including the one-time re-pin note for entries previously stored under path `"`), `README.md` (Power menu version/update note, `install_meta.json` under "Where things are" / installer section, and Error Log Diff consecutive-launch + re-pin note), and `ARCHITECTURE.md` (`resolve_git_executable()`, `version_info.py`, the three system routes, and `install_meta.json` build output).

---

## 8. Left to the Builder

- Exact Pydantic field names and TypeScript DTO shapes (as long as they match the behaviors in Sections 5 and 6).
- Exact Tailwind styling, icon choices (`lucide-react`), and copy tweaks inside the Power menu footer.
- Whether `GET /api/system/version` caches local git metadata briefly (e.g., 5s) or runs fresh on each Power menu open.
