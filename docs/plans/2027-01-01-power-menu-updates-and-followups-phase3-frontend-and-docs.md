# Phase 3 Plan: Power Menu UI, Pin Staleness Confirm, Static Rebuild & Docs

**Spec:** `docs/specs/2027-01-01-power-menu-updates-and-followups-design.md` (§5.5, §6.2, §6.5, §7)  
**Phase:** 3 of 3 (`frontend-and-docs`)  
**Base HEAD:** Phase 2 committed (`80fd156` on `feat/power-menu-updates-and-followups`)  
**Goal:** Add version/commit/GitHub-link info and manual update check/apply UI to the TopBar Power menu, add `busyAction="update"` and `old_commit` recovery text on `restart_timeout` in `App.tsx`, add `ApiError.code` and the `stale_error_log` confirm-and-retry flow on `ValidateView.tsx`, rebuild `stellaris_codex/static/`, add Vitest tests, and update `CHANGELOG.md`, `README.md`, and `ARCHITECTURE.md`.

---

## Step 1: API Types & Client (`web/src/api/types.ts`, `web/src/api/client.ts`)
- **File:** `web/src/api/types.ts`
  - Add DTO interfaces matching `stellaris_codex/api/schemas.py`:
    - `InstallMode = "windows-installer" | "git" | "package"`
    - `UpdateCheckResponse`: `checked_at`, `update_available`, `can_apply_update`, `latest_version`, `latest_commit`, `ahead_count`, `behind_count`, `release_url`, `asset_name`, `asset_url`, `blocked_reason`
    - `VersionInfoResponse`: `version`, `install_mode`, `repo_url`, `commit_sha`, `branch`, `tag`, `commits_since_tag`, `dirty`, `built_at`, `git_error`, `last_update_check`
    - `UpdateApplyResponse`: `status: "restarting" | "updated" | "already_up_to_date"`, `instance_id: string | null`, `old_commit: string`, `new_commit: string`, `restart_required: boolean`
- **File:** `web/src/api/client.ts`
  - Extend `ApiError` (around lines 105–152) with an optional `code: string | null = null` field populated from `data.detail.code` when `typeof data.detail.code === "string"`.
  - Also attach optional `oldCommit: string | null = null` populated from `data.detail.old_commit` when `typeof data.detail.old_commit === "string"` (so `409` apply errors display the rollback commit clearly).
  - Add client methods:
    - `getSystemVersion(): Promise<VersionInfoResponse>` -> `GET /api/system/version`
    - `checkSystemUpdates(): Promise<UpdateCheckResponse>` -> `POST /api/system/update/check`
    - `applySystemUpdate(): Promise<UpdateApplyResponse>` -> `POST /api/system/update/apply`
  - Update `pinErrorLogBaseline(force?: boolean): Promise<ErrorLogReportResponse>` (line 639) to send `body: JSON.stringify({ force: true })` when `force` is `true`.

## Step 2: Power Menu UI (`web/src/components/TopBar.tsx`)
- Widen the Power menu dropdown from `w-44` to `w-64`.
- Add local state for the menu footer:
  - `versionInfo: VersionInfoResponse | null`
  - `versionLoading: boolean`
  - `versionError: string | null`
  - `checkingUpdates: boolean`
  - `updateCheckError: string | null`
- Add optional prop `onApplyUpdate?: () => Promise<void>` (wired from `App.tsx`).
- When the Power menu opens (`powerMenuOpen` transitions to `true`), lazily call `api.getSystemVersion()` (local-only, zero network) if not yet loaded (or refresh local metadata). **Never** call `api.checkSystemUpdates()` automatically on mount or menu open.
- Render a footer section below `Backups…`, `Restart Codex`, `Shut Down Codex` separated by `border-t border-slate-800 px-3 py-2 text-[11px]`:
  - **Loading / error state:** subtle `"Loading version…"` or rose inline error if `getSystemVersion()` fails.
  - **Version row:** `"Codex: Stellaris"` on the left, `v${versionInfo.version}` in monospace on the right.
  - **Subtitle row:**
    - `git`: `${branch ?? "detached"} · ${commit_sha ?? "unknown"}` plus ` (+${commits_since_tag} commits)` when `commits_since_tag && commits_since_tag > 0`, and amber ` (dirty)` when `dirty === true`. If `git_error`, show a compact amber tooltip/note.
    - `windows-installer`: `"Windows installer"` plus ` · ${commit_sha}` when present.
    - `package`: `"Python package"`.
  - **Update status & action area:** (derived from `versionInfo.last_update_check`)
    - Not checked yet: **Check for updates** button (calls `api.checkSystemUpdates()`, updates `versionInfo.last_update_check` in local state).
    - While checking: disabled button with spinner (`"Checking…"`).
    - Check error: rose inline message + **Retry** button.
    - Checked & `!update_available`: emerald/muted `"Up to date"` + **Re-check** link button.
    - Checked & `update_available`:
      - `git` with `can_apply_update` and `onApplyUpdate`: **Update now (`${behind_count} behind`)** button (closes menu, calls `onApplyUpdate()`) + **Re-check**.
      - `git` with `!can_apply_update`: amber text showing `${behind_count} behind` + `blocked_reason` + **Re-check**.
      - `windows-installer` / `package`: `<a target="_blank" rel="noopener noreferrer">` link **Update available: v${latest_version} ↗** pointing to `release_url || asset_url`, plus **Re-check**.
  - **Repository link:** `<a href={versionInfo.repo_url} target="_blank" rel="noopener noreferrer">GitHub Repository ↗</a>`.
- Keep the existing `{(onRestart || onShutdown) && ...}` guard on the Power button so existing TopBar callers/tests without lifecycle props stay unaffected.

## Step 3: Update-Apply Busy State & Restart Recovery (`web/src/App.tsx`)
- Track `const updateOldCommitRef = useRef<string | null>(null)` alongside `restartingFromInstanceIdRef`.
- Add `handleApplyUpdate`:
  1. `if (!confirmLeaveActiveTab()) return;`
  2. `setBusyAction("update");` (disables the Power button and action buttons during the up-to-50s server-side fetch+merge so no new edits or double-clicks happen).
  3. Call `const res = await api.applySystemUpdate();`.
  4. On `res.status === "restarting"`: set `restartingFromInstanceIdRef.current = res.instance_id`, `updateOldCommitRef.current = res.old_commit`, and `setPowerState("restarting")`.
  5. On `res.status === "already_up_to_date"`: clear `updateOldCommitRef.current`, show an `"ok"` toast (`"Codex: Stellaris is already up to date."`).
  6. On `res.status === "updated"`: clear `updateOldCommitRef.current`, show an `"ok"` toast noting Codex updated from `${res.old_commit}` to `${res.new_commit}` and needs a manual restart.
  7. In `catch (err)`: format `err instanceof ApiError ? err.detail : "Failed to update Codex: Stellaris."` (append `(previous commit: ${err.oldCommit})` if `err instanceof ApiError && err.oldCommit` and not already present in `detail`) and `showToast("err", ...)`.
  8. In `finally`: `setBusyAction(null)`.
- On `powerState === "restart_timeout"` overlay message: if `updateOldCommitRef.current` is set, include a recovery note showing the previous commit (`Previous commit: ${updateOldCommitRef.current} — to roll back, run git reset --hard ${updateOldCommitRef.current}.`).
- Pass `onApplyUpdate={handleApplyUpdate}` to `<TopBar ... />`.
- When `handleApplyUpdate` finishes without restarting (error or `already_up_to_date`), increment a small `versionRefreshKey` prop (or let `TopBar` re-fetch `getSystemVersion()` on next open after apply — simplest: bump `versionRefreshKey` passed to `TopBar` so its cached `versionInfo` clears and re-fetches fresh state next time the menu opens).

## Step 4: Error-Log Pin Staleness Confirm (`web/src/views/ValidateView.tsx`)
- In `handlePinCurrentLog` (around line 337):
  - Call `await api.pinErrorLogBaseline()` first.
  - In `catch (err)`: if `err instanceof ApiError && err.status === 409 && err.code === "stale_error_log"`:
    - Call `const proceed = window.confirm(`${err.detail}\n\nPin this log anyway?`);`.
    - If `proceed`, retry `const res = await api.pinErrorLogBaseline(true);` and update `errorLogReport` + `compareMode = "pinned"` + `onRefreshBaseline()` just like the normal success path.
    - If cancelled, leave `errorLogError` cleared and return cleanly.
  - For any other error (including running-game `409` without `code === "stale_error_log"`), show `err.detail` in `errorLogError` without prompting to force.

## Step 5: Frontend Tests (`web/src/__tests__/`)
- **`web/src/__tests__/App.test.tsx`:**
  - Update the mocked `../api/client` to include `getSystemVersion`, `checkSystemUpdates`, `applySystemUpdate`, and optional `code`/`oldCommit` params on `MockApiError`.
  - Ensure existing Power menu tests (around lines 4105, 4123) pass with `getSystemVersion` returning a valid default payload.
  - Add tests verifying:
    - Opening Power menu fetches `getSystemVersion()` (and does NOT call `checkSystemUpdates()` automatically).
    - Clicking **Check for updates** updates the menu to **Up to date**, Windows installer link, or git **Update now**.
    - Clicking **Update now** sets busy state while pending, transitions to `"restarting"` on `202`, handles `already_up_to_date` toast, and shows `old_commit` on `restart_timeout`.
- **`web/src/__tests__/ErrorLogPanel.test.tsx`:**
  - Add a test confirming that `409` with `code="stale_error_log"` triggers `window.confirm` and retries `api.pinErrorLogBaseline(true)`.
  - Add a test confirming that a running-game `409` (no `code`) shows the error inline without calling `window.confirm` or retrying.

## Step 6: Static Rebuild & Required Documentation
- **Docs:**
  - **`CHANGELOG.md`** (`[Unreleased]`):
    - `### Added`: Power menu version/commit display, GitHub repo link, manual **Check for updates** button (GitHub Releases check for Windows installer/package builds, `git fetch origin main` check for git checkouts), one-click **Update now** (`git merge --ff-only origin/main` + automatic restart, with `pyproject.toml` dependency-change guard and `old_commit` recovery hint), and `install_meta.json` version stamp in the Windows installer.
    - `### Changed`: Error-log pin guards (`409` while Stellaris/Launcher runs; confirmable `409` when `error.log` is stale vs `dlc_load.json` / active load order), lock-free error-log endpoints & baseline cache pre-warm, and `already_checked_idle` optimization on Apply/Resume.
    - `### Fixed`: Error-log attribution for malformed `in file: " file: common/...` entries (note: previously misattributed entries stored under bogus path `"` resurface once until the user re-pins) and unquoted drive-letter spaced Windows paths.
  - **`README.md`**:
    - Under **Error Log Diff**: add a one-line tip noting that launching via Codex (**Launch** / **Resume**) — or clicking **Apply to Paradox** between external Steam/Launcher runs — ensures each session's `error.log` is archived before the next launch overwrites it. Also mention the pin running-game / staleness guard (with confirmable override) and the one-time re-pin note for entries previously stored under path `"`.
    - Under **Windows Installer** ("Good to know" / "Where things are"): document `install_meta.json` inside `%LOCALAPPDATA%\Programs\Codex Stellaris` and the Power menu **Check for updates** feature (manual, offline by default).
  - **`ARCHITECTURE.md`**:
    - Update `stellaris_codex/runtime.py` description to include `resolve_git_executable()`.
    - Add `stellaris_codex/version_info.py` and the three `/api/system/version`, `/api/system/update/check`, `/api/system/update/apply` routes.
    - Update the Windows distribution bullet to mention `install_meta.json` and `"packaging.version"` hidden import verification.
- **Rebuild static bundle** (in order, not concurrently with pytest):
  - `npm run lint --prefix web`
  - `npm test --prefix web`
  - `npm run build --prefix web`
  - Commit rebuilt `stellaris_codex/static/` together with the Phase 3 edits.

## Step 7: Final Verification
- `python -m pytest -q`
- `ruff check stellaris_codex tests`
- Confirm `git status` is clean on `feat/power-menu-updates-and-followups`.
