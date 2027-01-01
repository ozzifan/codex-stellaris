# Phase 1 Plan: Version Info, Update Service, System Routes & Packaging Stamp

**Spec:** `docs/specs/2027-01-01-power-menu-updates-and-followups-design.md` (§5.1–§5.4, §3, §7)  
**Phase:** 1 of 3 (`version-info-updates-packaging`)  
**Goal:** Add shared git executable resolution, the `version_info.py` service, the three `/api/system/*` version/update routes (with readiness-gate exemptions and loopback guard), runtime `packaging>=23`, and the Windows installer `install_meta.json` stamp + frozen smoke-test verification.

---

## Step 1: Promote `packaging>=23` to Runtime Dependencies
- **File:** `pyproject.toml`
- Move `"packaging>=23"` into `[project].dependencies` (alongside `fastapi`, `uvicorn`, `httpx`, `psutil`). Remove duplicate entries only if conflicting; keeping `packaging>=23` solely in `dependencies` covers runtime, `dev`, and `windows-build`.

## Step 2: Extract Shared `resolve_git_executable()` Helper
- **File:** `stellaris_codex/runtime.py`
  - Add `resolve_git_executable() -> str | None`:
    - When `is_frozen()` is `True`: prefer `bundled_git_path()`, else `shutil.which("git")`.
    - When `is_frozen()` is `False`: prefer `shutil.which("git")`, else `bundled_git_path()`.
    - Return `str(path)` or `None`.
- **File:** `stellaris_codex/patch/workspace.py`
  - Replace the inline lookup inside `PatchWorkspace._require_git()` with a call to `resolve_git_executable()` (still raising `GitUnavailableError` with the exact same message when `None`).
- **File:** `tests/test_runtime.py`
  - Update `test_workspace_prefers_bundled_git_when_frozen_and_hides_console` to monkeypatch `stellaris_codex.runtime.is_frozen`, `stellaris_codex.runtime.bundled_git_path`, and `stellaris_codex.runtime.shutil.which` (keeping the `CREATE_NO_WINDOW` assertion intact).
  - Add a brief direct test for `resolve_git_executable()` returning `None` when neither bundled nor PATH git exists.

## Step 3: Create `stellaris_codex/version_info.py`
Define clean dataclasses, constants, exceptions, and functions with zero network calls in local inspection:
- **Constants:**
  - `GITHUB_REPO = "ozzifan/codex-stellaris"`
  - `GITHUB_REPO_URL = "https://github.com/ozzifan/codex-stellaris"`
  - `GITHUB_RELEASES_API_URL = "https://api.github.com/repos/ozzifan/codex-stellaris/releases?per_page=10"`
  - `INSTALLER_ASSET_RE = re.compile(r"^Codex-Stellaris-.+-Setup\.exe$", re.IGNORECASE)`
  - Module-level `_apply_lock = threading.Lock()` for single-flight git updates.
- **Exceptions:**
  - `UpdateCheckError(RuntimeError)`
  - `UpdateApplyError(RuntimeError)` with optional attribute `old_commit: str | None = None`.
- **Dataclasses:**
  - `VersionInfo`: `version: str`, `install_mode: Literal["windows-installer", "git", "package"]`, `repo_url: str`, `commit_sha: str | None = None`, `branch: str | None = None`, `tag: str | None = None`, `commits_since_tag: int | None = None`, `dirty: bool | None = None`, `built_at: str | None = None`, `git_error: str | None = None`.
  - `UpdateCheckResult`: `checked_at: str`, `update_available: bool`, `can_apply_update: bool`, `latest_version: str | None = None`, `latest_commit: str | None = None`, `ahead_count: int | None = None`, `behind_count: int | None = None`, `release_url: str | None = None`, `asset_name: str | None = None`, `asset_url: str | None = None`, `blocked_reason: str | None = None`.
  - `GitUpdateResult`: `old_commit: str`, `new_commit: str`, `already_up_to_date: bool = False`.
- **Helpers:**
  - `format_display_version(raw: str) -> str`: strip leading `v`/`V`, normalize PEP-440 pre-release tags to SemVer style (`0.1.0a1` -> `0.1.0-alpha.1`, `0.1.0b9` -> `0.1.0-beta.9`, `0.1.0rc2` -> `0.1.0-rc.2`). Leave already-normalized strings untouched.
  - `_git_env() -> dict[str, str]`: copy `os.environ` with `GIT_TERMINAL_PROMPT="0"` and `GCM_INTERACTIVE="never"`.
  - `_run_git(args: list[str], *, cwd: Path, git_exe: str, timeout: float) -> subprocess.CompletedProcess[str]`: run with `capture_output=True`, `text=True`, `encoding="utf-8"`, `errors="replace"`, `env=_git_env()`, `timeout=timeout`, and `creationflags=subprocess.CREATE_NO_WINDOW` on `sys.platform == "win32"`.
  - `_parse_git_describe(output: str) -> tuple[str | None, int | None]`: strip and `rsplit("-", 2)`. When 3 parts and middle part is digits and last starts with `"g"`, return `(tag, int(count))`; else `(None, None)`.
  - `_read_install_meta(path: Path) -> dict[str, Any] | None`: read JSON; return `data` only if `isinstance(data, dict)` and `isinstance(data.get("version"), str)` and `data["version"].strip()`; else `None`. Only extract `commit_sha` and `built_at` when each is a `str` (else `None`).
  - `_pyproject_deps_changed(repo_root: Path, *, git_exe: str | None = None) -> bool`:
    - Resolve `git_exe = git_exe or runtime.resolve_git_executable()`.
    - Run `git show HEAD:pyproject.toml` and `git show origin/main:pyproject.toml`.
    - Parse both with stdlib `tomllib.loads` and compare `(project.get("dependencies"), project.get("requires-python"))`.
    - Return `True` if they differ, or if either git command/parse fails (conservative fail-safe when `pyproject.toml` differs between `HEAD` and `origin/main`).
- **Functions:**
  - `get_version_info(*, repo_root: Path | None = None, git_exe: str | None = None) -> VersionInfo`:
    - Strictly local, zero network calls.
    - Frozen (`runtime.is_frozen()`): `install_mode="windows-installer"`, read `runtime.install_dir() / "install_meta.json"` via `_read_install_meta`; shorten 40-char `commit_sha` to 7 chars when it is a non-empty string, and pass `built_at` only when it is a string (else `None`). Fallback to `format_display_version(stellaris_codex.__version__)` with `commit_sha=None`, `built_at=None`.
    - Non-frozen with `(root / ".git").exists()` and resolved `git_exe`: `install_mode="git"`; run `rev-parse --short HEAD`, `rev-parse --abbrev-ref HEAD` (`"HEAD"` -> `None`), `describe --tags --long --abbrev=7` (missing-tag failure leaves `tag=None, commits_since_tag=None` without setting `git_error`), and `status --porcelain --untracked-files=no`. Any non-zero exit or timeout on `rev-parse`/`status` yields a degraded `VersionInfo` with `install_mode="git"`, affected fields `None`, and concise `git_error` — never raises.
    - Otherwise: `install_mode="package"`, `version=format_display_version(stellaris_codex.__version__)`.
    - Always sets `repo_url=GITHUB_REPO_URL`.
  - `compare_release_versions(current_raw: str, candidate_raw: str) -> int`:
    - Uses a **literal** `from packaging.version import InvalidVersion, Version` inside the function (never `importlib` and never at module level).
    - Turns `ImportError` into `UpdateCheckError("The 'packaging' package is required to check releases. Run 'pip install -e .' and restart Codex.")`.
    - Parses both versions (stripping leading `v`/`V`) and returns `-1`, `0`, or `1`.
  - `check_for_updates(info: VersionInfo, *, repo_root: Path | None = None, git_exe: str | None = None, http_get: Callable[..., Any] | None = None) -> UpdateCheckResult`:
    - `windows-installer` / `package`:
      - Use literal `from packaging.version import InvalidVersion, Version` (turning `ImportError` into `UpdateCheckError`).
      - Fetch `GITHUB_RELEASES_API_URL` with `httpx.get` (or injected `http_get` for tests), `headers={"Accept": "application/vnd.github+json", "User-Agent": f"codex-stellaris/{info.version}"}`, `timeout=10.0`, `follow_redirects=True`.
      - Map transport errors/timeouts to `UpdateCheckError`. Map HTTP `403`/`429` to a clear rate-limit `UpdateCheckError`, and other non-200 statuses to `UpdateCheckError`.
      - Parse JSON; require `isinstance(data, list)` and skip/reject non-`dict` items (raise `UpdateCheckError` if response body is not a list or if a release item is not a dict).
      - Skip `rel.get("draft")`. For `windows-installer`, require at least one dict asset whose string `name` matches `INSTALLER_ASSET_RE`.
      - Parse `tag_name.lstrip("v")` with `Version`, skip unparseable tags, pick the highest version.
      - Compare against `Version(info.version.lstrip("v"))`; map `InvalidVersion` on the local version to `UpdateCheckError`.
      - Populate `latest_version` (`format_display_version(...)`), `release_url` (`html_url`), `asset_name`, `asset_url` (`browser_download_url`), `can_apply_update=False`, `checked_at` (UTC ISO-8601).
    - `git`:
      - Run `git fetch --quiet origin main` (`timeout=20.0`), `git rev-list --left-right --count HEAD...origin/main` -> `(ahead_count, behind_count)`, `git rev-parse --short origin/main` -> `latest_commit`, and re-check `branch` and `dirty` (`git status --porcelain --untracked-files=no`). Map **every** git non-zero exit, timeout, or parse failure in check to `UpdateCheckError` (HTTP 502).
      - `update_available = behind_count > 0`.
      - When `update_available`, check `deps_changed = _pyproject_deps_changed(root, git_exe=resolved_git)`.
      - `can_apply_update = update_available and branch == "main" and not dirty and ahead_count == 0 and not deps_changed`.
      - Priority order for `blocked_reason` when `update_available and not can_apply_update`:
        1. `branch != "main"` -> `"Switch to branch 'main' to update from Codex."`
        2. `dirty` -> `"Local working tree has uncommitted changes."`
        3. `ahead_count > 0` -> `"Local branch has commits ahead of origin/main."`
        4. `deps_changed` -> `"Dependencies changed in pyproject.toml. Update manually: run 'git pull' then 'pip install -e .'"`
  - `apply_git_update(*, repo_root: Path | None = None, git_exe: str | None = None) -> GitUpdateResult`:
    - Acquire `_apply_lock.acquire(blocking=False)`; if already held, raise `UpdateApplyError("An update is already in progress.")`. Release in `finally`.
    - Run `git fetch --quiet origin main` (`timeout=20.0`) before checking guards or merging.
    - Re-verify `install_mode == "git"`, `branch == "main"`, `not dirty` (`--untracked-files=no`), `ahead_count == 0` against `origin/main`, and `not _pyproject_deps_changed(root, git_exe=resolved_git)`. Map **every** git failure, timeout, or guard failure in apply to `UpdateApplyError` (HTTP 409).
    - Record `old_commit = git rev-parse --short HEAD`.
    - If `behind_count == 0`: return `GitUpdateResult(old_commit=old_commit, new_commit=old_commit, already_up_to_date=True)`.
    - Run `git merge --ff-only origin/main` (`timeout=30.0`). On non-zero exit or timeout, raise `UpdateApplyError` with `old_commit=old_commit`, stderr/stdout detail, and recovery hint `"Run 'git status', then 'git merge --ff-only origin/main' or 'git reset --hard origin/main'."`.
    - Record `new_commit = git rev-parse --short HEAD` and return `GitUpdateResult(old_commit=old_commit, new_commit=new_commit, already_up_to_date=False)`.

## Step 4: Add Schemas, System Routes & Readiness Gate Exemptions
- **File:** `stellaris_codex/api/schemas.py`
  - Add `UpdateCheckResponse`, `VersionInfoResponse` (includes `last_update_check: UpdateCheckResponse | None = None`), and `UpdateApplyResponse` (`status: Literal["restarting", "updated", "already_up_to_date"]`, `instance_id: str | None = None`, `old_commit: str`, `new_commit: str`, `restart_required: bool`).
- **File:** `stellaris_codex/api/routers/system.py`
  - Generalize `_require_loopback_client` 403 detail from `"Shutdown and restart are only allowed from localhost."` to `"This system action is only allowed from localhost."`.
  - Add `GET /api/system/version` (`response_model=VersionInfoResponse`): calls `get_version_info()` (outside `state._lock`) and attaches `getattr(request.app.state, "_last_update_check", None)`.
  - Add `POST /api/system/update/check` (`response_model=UpdateCheckResponse`): calls `_require_loopback_client(request)`, runs `get_version_info()` and `check_for_updates(info)`, caches result on `request.app.state._last_update_check`, returns it. Maps `UpdateCheckError` -> `HTTP 502`.
  - Add `POST /api/system/update/apply`:
    - Calls `_require_loopback_client(request)`.
    - If `state.is_indexing()` -> `HTTP 409` (`"Indexing is currently in progress. Wait for it to finish before updating."`).
    - If `runtime.is_frozen()` or `get_version_info().install_mode != "git"` -> `HTTP 400`.
    - Calls `apply_git_update()` inside `try ... finally` that clears `request.app.state._last_update_check = None` on **every** outcome.
    - On `UpdateApplyError as exc`: if `exc.old_commit`, return `JSONResponse(status_code=409, content={"detail": {"reason": str(exc), "old_commit": exc.old_commit}})` (else `HTTPException(status_code=409, detail=str(exc))`).
    - If `result.already_up_to_date`: return `200` `UpdateApplyResponse(status="already_up_to_date", instance_id=None, old_commit=result.old_commit, new_commit=result.new_commit, restart_required=False)`.
    - If `restart_fn` is set on `request.app.state`: `_schedule_lifecycle_action(restart_fn)` and return `JSONResponse(status_code=202, content={"status": "restarting", "instance_id": SERVER_INSTANCE_ID, "old_commit": result.old_commit, "new_commit": result.new_commit, "restart_required": False})`.
    - Else: return `200` `UpdateApplyResponse(status="updated", instance_id=None, old_commit=result.old_commit, new_commit=result.new_commit, restart_required=True)`.
- **File:** `stellaris_codex/api/app.py`
  - In `_readiness_gate`, exempt `GET /api/system/version` and `POST /api/system/update/check`. Keep `POST /api/system/update/apply` gated (`503` while indexing).

## Step 5: Windows Packaging Stamp & Frozen Verification
- **File:** `packaging/windows/codex-stellaris.spec`
  - Add `"packaging.version"` to `common_hiddenimports`.
- **File:** `tools/packaging/build_windows_installer.py`
  - Add `resolve_git_commit_sha(repo_root: Path) -> str | None` (`git rev-parse HEAD`, fallback to `os.environ.get("GITHUB_SHA")`, else `None`).
  - Add `write_install_meta(bundle_root: Path, *, version: str, commit_sha: str | None) -> Path` writing `install_meta.json` (`version`, `commit_sha`, `channel: "windows-installer"`, `built_at` UTC ISO-8601).
  - Call `write_install_meta` in `main()` after `download_and_extract_mingit(...)` and before `run_bundle_smoke_tests(...)`.
  - Add `_verify_install_meta(app_dir: Path) -> dict[str, Any]` asserting `install_meta.json` exists, parses as a dict, has `channel == "windows-installer"`, and non-empty string `version`. Call it in both `run_bundle_smoke_tests` (after the smoke commands loop) and `run_installer_roundtrip_test`.
- **File:** `stellaris_codex/tray.py`
  - In `run_smoke_check`, call `compare_release_versions("0.1.0-beta.9", "0.1.0-beta.10")` in-process and require `-1`.
  - When `is_frozen()` is `True`, also `GET /api/system/version` and require HTTP 200 with `install_mode == "windows-installer"` and a non-empty string `version` matching `install_meta.json`. Keep frozen-only assertions conditioned on `is_frozen()` so existing `tests/test_tray.py` source-mode smoke tests continue to pass.

## Step 6: Tests & Verification
- **New:** `tests/test_version_info.py` covering:
  - `format_display_version` (`0.1.0b9` -> `0.1.0-beta.9`, `0.1.0a2` -> `0.1.0-alpha.2`, `0.1.0rc1` -> `0.1.0-rc.1`, `v0.1.0-beta.9` -> `0.1.0-beta.9`)
  - `install_meta.json` reading, 7-char SHA truncation, bad-shape JSON (list, missing `version`, non-string `built_at` and `commit_sha`), and missing-file fallback
  - Git info parsing (hyphenated tag `git describe` via `rsplit("-", 2)`, `--untracked-files=no`, detached HEAD, broken-git/timeout degradation without raising, no-git fallback)
  - Lazy `packaging` `ImportError` -> `UpdateCheckError`, and `InvalidVersion` on local version -> `UpdateCheckError`
  - GitHub Releases filtering (empty list and no matching asset -> `update_available=False`, skips drafts, rejects non-list/non-dict responses, includes beta pre-releases, matches `Codex-Stellaris-*-Setup.exe`, rate-limit 403/429 message, compares `0.1.0b9` vs `0.1.0-beta.10` and `0.1.0`)
  - Git update check & apply against real temporary bare-remote + clone repos via `repo_root` seam (feature branch with no upstream still compares against `origin/main`, `pyproject.toml` version bump allowed while `dependencies`/`requires-python` diff blocked, `_pyproject_deps_changed` fail-safe when `git show` fails or TOML is invalid, single-flight lock contention, `behind_count == 0` -> `already_up_to_date`, non-`main`, dirty, ahead, untracked-file overwrite error carries `old_commit` + recovery hint, merge timeout raises `UpdateApplyError` with `old_commit` + recovery hint, clean `git merge --ff-only origin/main` success)
- **New:** `tests/test_system_update_routes.py` (monkeypatch `stellaris_codex.api.routers.system.get_version_info`, `.check_for_updates`, `.apply_git_update`, and `runtime.is_frozen` so route tests never hit GitHub or real git) covering:
  - `GET /api/system/version` and `POST /api/system/update/check` succeed while indexing (readiness gate exempt)
  - Session cache populated by check and cleared by apply on both success and failure
  - Loopback guard (`403` generalized message) on both check and apply
  - `502` on `UpdateCheckError`
  - `POST /api/system/update/apply`: `503` while indexing via readiness gate, in-route indexing `409` race guard, `400` when frozen/non-git, `409` on `UpdateApplyError` (with `old_commit` payload when merge attempted), `200 already_up_to_date`, `202 restarting` (with `instance_id` and scheduled `restart_fn`), and `200 updated` (`restart_required=True`) when `restart_fn` is absent
- **Updated:** `tests/test_runtime.py` (for `resolve_git_executable`)
- **Updated:** `tests/test_windows_packaging.py`:
  - Update `test_run_bundle_smoke_tests_enforces_timeout_and_prints_log` (`:157-195`) to create `bundle_root/install_meta.json` (and verify `_verify_install_meta` runs cleanly).
  - Update `test_build_order_runs_pyinstaller_before_mingit_and_stops_on_failure` (`:261-291`) and `test_build_script_main_iscc_branch_passes_resolved_paths_and_app_id` (`:396-442`) to patch `build_mod.resolve_git_commit_sha` and verify `install_meta.json` is written between `"mingit"` and `"smoke"`.
  - Add direct tests for `write_install_meta`, `_verify_install_meta`, and `"packaging.version"` in `codex-stellaris.spec`.
- **Note on docs:** Required docs (`CHANGELOG.md`, `README.md`, `ARCHITECTURE.md`) are owned by Phase 3 alongside the frontend UI and static rebuild.
- **Run:**
  - `python -m pytest -q tests/test_runtime.py tests/test_version_info.py tests/test_system_update_routes.py tests/test_windows_packaging.py`
  - `ruff check stellaris_codex tests`
