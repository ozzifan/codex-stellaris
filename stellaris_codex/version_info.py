"""Version discovery, GitHub release update checking, and git fast-forward updates."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import httpx
import psutil

import stellaris_codex
from stellaris_codex import runtime

GITHUB_REPO = "ozzifan/codex-stellaris"
GITHUB_REPO_URL = "https://github.com/ozzifan/codex-stellaris"
GITHUB_RELEASES_API_URL = "https://api.github.com/repos/ozzifan/codex-stellaris/releases?per_page=10"
INSTALLER_ASSET_RE = re.compile(r"^Codex-Stellaris-.+-Setup\.exe$", re.IGNORECASE)

_PEP440_PRERELEASE_RE = re.compile(r"^(\d+(?:\.\d+)*)(a|b|rc)(\d+)$", re.IGNORECASE)
_PRERELEASE_MAP = {"a": "alpha", "b": "beta", "rc": "rc"}
_MERGE_RECOVERY_HINT = "Run 'git status', then 'git merge --ff-only origin/main' or 'git reset --hard origin/main'."
_MERGE_REFUSED_HINT = (
    "Nothing was updated. Fix what git reports (move or rename any files it lists), then try again."
)
_MERGE_PARTIAL_HINT = (
    "The update stopped halfway and some Codex files were already changed. "
    "Close any program that may be using the Codex folder, run 'git status' there to see the changed files, "
    "then run 'git reset --hard origin/main' to finish the update, and restart Codex."
)
_MERGE_UNKNOWN_HINT = "Run 'git status' in the Codex folder to see whether any files were changed."

_apply_lock = threading.Lock()


class UpdateCheckError(RuntimeError):
    """Raised when checking for updates fails."""


class UpdateApplyError(RuntimeError):
    """Raised when applying a git fast-forward update fails or is blocked."""

    def __init__(self, message: str, *, old_commit: str | None = None) -> None:
        super().__init__(message)
        self.old_commit = old_commit


@dataclass
class VersionInfo:
    version: str
    install_mode: Literal["windows-installer", "git", "package"]
    repo_url: str
    commit_sha: str | None = None
    branch: str | None = None
    tag: str | None = None
    commits_since_tag: int | None = None
    dirty: bool | None = None
    built_at: str | None = None
    git_error: str | None = None


@dataclass
class UpdateCheckResult:
    checked_at: str
    update_available: bool
    can_apply_update: bool
    latest_version: str | None = None
    latest_commit: str | None = None
    ahead_count: int | None = None
    behind_count: int | None = None
    release_url: str | None = None
    asset_name: str | None = None
    asset_url: str | None = None
    blocked_reason: str | None = None


@dataclass
class GitUpdateResult:
    old_commit: str
    new_commit: str
    already_up_to_date: bool = False


def format_display_version(raw: str) -> str:
    """Strip leading v/V and normalize PEP-440 pre-release tags to SemVer style."""
    cleaned = raw.strip().lstrip("vV")
    match = _PEP440_PRERELEASE_RE.match(cleaned)
    if not match:
        return cleaned
    base, kind, num = match.groups()
    return f"{base}-{_PRERELEASE_MAP[kind.lower()]}.{num}"


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    return env


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    try:
        children = psutil.Process(proc.pid).children(recursive=True)
    except psutil.Error:
        children = []
    for child in children:
        try:
            child.kill()
        except psutil.Error:
            pass
    proc.kill()


def _run_git(
    args: list[str],
    *,
    cwd: Path,
    git_exe: str,
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    extra_kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        extra_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    cmd = [git_exe, *args]
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_git_env(),
        **extra_kwargs,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        # git's network helpers inherit the pipes: killing git alone leaves communicate() waiting on them.
        _kill_process_tree(proc)
        proc.communicate(timeout=5.0)
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


def get_head_commit(*, repo_root: Path | None = None, git_exe: str | None = None) -> str | None:
    """Return the full HEAD commit SHA for a git checkout, or None on any non-git/error case."""
    if repo_root is None and runtime.is_frozen():
        return None
    root = repo_root if repo_root is not None else runtime.install_dir()
    if not (root / ".git").exists():
        return None
    resolved_git = git_exe or runtime.resolve_git_executable()
    if not resolved_git:
        return None
    try:
        proc = _run_git(["rev-parse", "HEAD"], cwd=root, git_exe=resolved_git, timeout=5.0)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode != 0:
        return None
    sha = proc.stdout.strip()
    return sha or None


def _parse_git_describe(output: str) -> tuple[str | None, int | None]:
    parts = output.strip().rsplit("-", 2)
    if len(parts) == 3 and parts[1].isdigit() and parts[2].startswith("g"):
        return parts[0], int(parts[1])
    return None, None


def _read_install_meta(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    version = data.get("version")
    if not isinstance(version, str) or not version.strip():
        return None
    return data


def _pyproject_deps_changed(repo_root: Path, *, git_exe: str | None = None) -> bool:
    """Return True if [project].dependencies or [project].requires-python changed.

    Conservatively returns True if either git show or TOML parsing fails.
    """
    resolved_git = git_exe or runtime.resolve_git_executable()
    if not resolved_git:
        return True
    snapshots: list[tuple[Any, Any]] = []
    for ref in ("HEAD", "origin/main"):
        try:
            proc = _run_git(["show", f"{ref}:pyproject.toml"], cwd=repo_root, git_exe=resolved_git, timeout=10.0)
        except (subprocess.TimeoutExpired, OSError):
            return True
        if proc.returncode != 0:
            return True
        try:
            parsed = tomllib.loads(proc.stdout)
        except (tomllib.TOMLDecodeError, ValueError):
            return True
        project = parsed.get("project") if isinstance(parsed.get("project"), dict) else {}
        snapshots.append((project.get("dependencies"), project.get("requires-python")))
    return snapshots[0] != snapshots[1]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _short_error(proc: subprocess.CompletedProcess[str], fallback: str) -> str:
    detail = proc.stderr.strip() or proc.stdout.strip()
    return detail or fallback


def get_version_info(*, repo_root: Path | None = None, git_exe: str | None = None) -> VersionInfo:
    """Inspect local version and install metadata without making network calls."""
    if runtime.is_frozen():
        meta = _read_install_meta(runtime.install_dir() / "install_meta.json")
        if meta is not None:
            raw_sha = meta.get("commit_sha")
            commit_sha = raw_sha.strip()[:7] if isinstance(raw_sha, str) and raw_sha.strip() else None
            raw_built_at = meta.get("built_at")
            built_at = raw_built_at if isinstance(raw_built_at, str) else None
            return VersionInfo(
                version=format_display_version(meta["version"]),
                install_mode="windows-installer",
                repo_url=GITHUB_REPO_URL,
                commit_sha=commit_sha,
                built_at=built_at,
            )
        return VersionInfo(
            version=format_display_version(stellaris_codex.__version__),
            install_mode="windows-installer",
            repo_url=GITHUB_REPO_URL,
            commit_sha=None,
            built_at=None,
        )

    root = Path(repo_root) if repo_root is not None else runtime.install_dir()
    resolved_git = git_exe if git_exe is not None else runtime.resolve_git_executable()
    version = format_display_version(stellaris_codex.__version__)

    if not (root / ".git").exists() or not resolved_git:
        return VersionInfo(
            version=version,
            install_mode="package",
            repo_url=GITHUB_REPO_URL,
        )

    commit_sha: str | None = None
    branch: str | None = None
    tag: str | None = None
    commits_since_tag: int | None = None
    dirty: bool | None = None
    git_errors: list[str] = []

    def _safe_git(args: list[str], *, label: str) -> subprocess.CompletedProcess[str] | None:
        try:
            proc = _run_git(args, cwd=root, git_exe=resolved_git, timeout=5.0)
        except subprocess.TimeoutExpired:
            git_errors.append(f"{label} timed out")
            return None
        except OSError as exc:
            git_errors.append(f"{label}: {exc}")
            return None
        return proc

    sha_proc = _safe_git(["rev-parse", "--short", "HEAD"], label="git rev-parse")
    if sha_proc is not None:
        if sha_proc.returncode == 0:
            commit_sha = sha_proc.stdout.strip() or None
        else:
            git_errors.append(_short_error(sha_proc, "git rev-parse HEAD failed"))

    branch_proc = _safe_git(["rev-parse", "--abbrev-ref", "HEAD"], label="git rev-parse branch")
    if branch_proc is not None:
        if branch_proc.returncode == 0:
            raw_branch = branch_proc.stdout.strip()
            branch = None if not raw_branch or raw_branch == "HEAD" else raw_branch
        else:
            git_errors.append(_short_error(branch_proc, "git rev-parse branch failed"))

    try:
        desc_proc = _run_git(
            ["describe", "--tags", "--long", "--abbrev=7"],
            cwd=root,
            git_exe=resolved_git,
            timeout=5.0,
        )
        if desc_proc.returncode == 0:
            tag, commits_since_tag = _parse_git_describe(desc_proc.stdout)
    except (subprocess.TimeoutExpired, OSError):
        pass

    status_proc = _safe_git(["status", "--porcelain", "--untracked-files=no"], label="git status")
    if status_proc is not None:
        if status_proc.returncode == 0:
            dirty = bool(status_proc.stdout.strip())
        else:
            git_errors.append(_short_error(status_proc, "git status failed"))

    return VersionInfo(
        version=version,
        install_mode="git",
        repo_url=GITHUB_REPO_URL,
        commit_sha=commit_sha,
        branch=branch,
        tag=tag,
        commits_since_tag=commits_since_tag,
        dirty=dirty,
        git_error=git_errors[0] if git_errors else None,
    )


def compare_release_versions(current_raw: str, candidate_raw: str) -> int:
    """Compare two version strings using packaging.version.Version.

    Returns -1 if current < candidate, 0 if equal, 1 if current > candidate.
    """
    try:
        from packaging.version import InvalidVersion, Version
    except ImportError as exc:
        raise UpdateCheckError(
            "The 'packaging' package is required to check releases. Run 'pip install -e .' and restart Codex."
        ) from exc

    try:
        current = Version(current_raw.strip().lstrip("vV"))
        candidate = Version(candidate_raw.strip().lstrip("vV"))
    except InvalidVersion as exc:
        raise UpdateCheckError(f"Invalid version string: {exc}") from exc

    if current < candidate:
        return -1
    if current > candidate:
        return 1
    return 0


def _find_installer_asset(release: dict[str, Any]) -> tuple[str | None, str | None]:
    assets = release.get("assets")
    if not isinstance(assets, list):
        return None, None
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = asset.get("name")
        if isinstance(name, str) and INSTALLER_ASSET_RE.match(name):
            url = asset.get("browser_download_url")
            return name, url if isinstance(url, str) else None
    return None, None


def _check_github_releases(
    info: VersionInfo,
    *,
    checked_at: str,
    http_get: Callable[..., Any] | None = None,
) -> UpdateCheckResult:
    try:
        from packaging.version import InvalidVersion, Version
    except ImportError as exc:
        raise UpdateCheckError(
            "The 'packaging' package is required to check releases. Run 'pip install -e .' and restart Codex."
        ) from exc

    try:
        current = Version(info.version.strip().lstrip("vV"))
    except InvalidVersion as exc:
        raise UpdateCheckError(f"Invalid local version '{info.version}': {exc}") from exc

    getter = http_get or httpx.get
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"codex-stellaris/{info.version}",
    }
    try:
        response = getter(
            GITHUB_RELEASES_API_URL,
            headers=headers,
            timeout=10.0,
            follow_redirects=True,
        )
    except (httpx.HTTPError, OSError) as exc:
        raise UpdateCheckError(f"Failed to reach GitHub releases API: {exc}") from exc

    if response.status_code in (403, 429):
        raise UpdateCheckError(
            f"GitHub API rate limit exceeded (HTTP {response.status_code}). Try again later."
        )
    if response.status_code != 200:
        raise UpdateCheckError(f"GitHub releases API returned HTTP {response.status_code}.")

    try:
        data = response.json()
    except ValueError as exc:
        raise UpdateCheckError(f"Invalid JSON from GitHub releases API: {exc}") from exc

    if not isinstance(data, list):
        raise UpdateCheckError("Unexpected response format from GitHub releases API: expected a list.")

    best: tuple[Any, dict[str, Any], str | None, str | None] | None = None
    for rel in data:
        if not isinstance(rel, dict):
            raise UpdateCheckError("Unexpected release item format from GitHub releases API.")
        if rel.get("draft"):
            continue
        tag_name = rel.get("tag_name")
        if not isinstance(tag_name, str) or not tag_name.strip():
            continue
        try:
            parsed = Version(tag_name.strip().lstrip("vV"))
        except InvalidVersion:
            continue
        asset_name, asset_url = _find_installer_asset(rel)
        if info.install_mode == "windows-installer" and asset_name is None:
            continue
        if best is None or parsed > best[0]:
            best = (parsed, rel, asset_name, asset_url)

    if best is None:
        return UpdateCheckResult(
            checked_at=checked_at,
            update_available=False,
            can_apply_update=False,
        )

    best_ver, best_rel, asset_name, asset_url = best
    release_url = best_rel.get("html_url")
    return UpdateCheckResult(
        checked_at=checked_at,
        update_available=best_ver > current,
        can_apply_update=False,
        latest_version=format_display_version(best_rel["tag_name"]),
        release_url=release_url if isinstance(release_url, str) else None,
        asset_name=asset_name,
        asset_url=asset_url,
    )


def _git_status_snapshot(
    root: Path,
    git_exe: str,
    error_cls: type[RuntimeError],
) -> tuple[int, int, str, str | None, bool]:
    """Fetch origin/main and return (ahead, behind, latest_commit, branch, dirty)."""

    def _run_checked(args: list[str], *, timeout: float, label: str) -> subprocess.CompletedProcess[str]:
        try:
            proc = _run_git(args, cwd=root, git_exe=git_exe, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise error_cls(f"{label} timed out.") from exc
        except OSError as exc:
            raise error_cls(f"{label} failed: {exc}") from exc
        if proc.returncode != 0:
            raise error_cls(f"{label} failed: {_short_error(proc, 'unknown git error')}")
        return proc

    _run_checked(["fetch", "--quiet", "origin", "main"], timeout=20.0, label="git fetch")

    counts_proc = _run_checked(
        ["rev-list", "--left-right", "--count", "HEAD...origin/main"],
        timeout=5.0,
        label="git rev-list",
    )
    parts = counts_proc.stdout.strip().split()
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        raise error_cls(f"Unexpected output from git rev-list: {counts_proc.stdout.strip()!r}")
    ahead_count, behind_count = int(parts[0]), int(parts[1])

    latest_commit = _run_checked(
        ["rev-parse", "--short", "origin/main"],
        timeout=5.0,
        label="git rev-parse origin/main",
    ).stdout.strip()

    raw_branch = _run_checked(
        ["rev-parse", "--abbrev-ref", "HEAD"],
        timeout=5.0,
        label="git rev-parse HEAD",
    ).stdout.strip()
    branch = None if not raw_branch or raw_branch == "HEAD" else raw_branch

    dirty = bool(
        _run_checked(
            ["status", "--porcelain", "--untracked-files=no"],
            timeout=5.0,
            label="git status",
        ).stdout.strip()
    )
    return ahead_count, behind_count, latest_commit, branch, dirty


def _blocked_reason(
    *,
    branch: str | None,
    dirty: bool,
    ahead_count: int,
    deps_changed: bool,
) -> str | None:
    if branch != "main":
        return "Switch to branch 'main' to update from Codex."
    if dirty:
        return "Local working tree has uncommitted changes."
    if ahead_count > 0:
        return "Local branch has commits ahead of origin/main."
    if deps_changed:
        return "Dependencies changed in pyproject.toml. Update manually: run 'git pull', then 'pip install -e .', then restart Codex."
    return None


def check_for_updates(
    info: VersionInfo,
    *,
    repo_root: Path | None = None,
    git_exe: str | None = None,
    http_get: Callable[..., Any] | None = None,
) -> UpdateCheckResult:
    """Check GitHub releases (installer/package) or origin/main (git) for updates."""
    checked_at = _utc_now_iso()
    if info.install_mode in ("windows-installer", "package"):
        return _check_github_releases(info, checked_at=checked_at, http_get=http_get)

    root = Path(repo_root) if repo_root is not None else runtime.install_dir()
    resolved_git = git_exe if git_exe is not None else runtime.resolve_git_executable()
    if not (root / ".git").exists() or not resolved_git:
        raise UpdateCheckError("Git repository or git executable is unavailable.")

    ahead_count, behind_count, latest_commit, branch, dirty = _git_status_snapshot(
        root,
        resolved_git,
        UpdateCheckError,
    )
    update_available = behind_count > 0
    deps_changed = _pyproject_deps_changed(root, git_exe=resolved_git) if update_available else False
    can_apply_update = (
        update_available and branch == "main" and not dirty and ahead_count == 0 and not deps_changed
    )
    blocked = (
        _blocked_reason(
            branch=branch,
            dirty=dirty,
            ahead_count=ahead_count,
            deps_changed=deps_changed,
        )
        if update_available and not can_apply_update
        else None
    )
    return UpdateCheckResult(
        checked_at=checked_at,
        update_available=update_available,
        can_apply_update=can_apply_update,
        latest_commit=latest_commit or None,
        ahead_count=ahead_count,
        behind_count=behind_count,
        blocked_reason=blocked,
    )


def _failed_merge_hint(root: Path, git_exe: str) -> str:
    """Pick the advice for a failed merge. The tree was clean before it, so any change now is git's own."""
    try:
        proc = _run_git(
            ["status", "--porcelain", "--untracked-files=no"], cwd=root, git_exe=git_exe, timeout=5.0
        )
    except (subprocess.TimeoutExpired, OSError):
        return _MERGE_UNKNOWN_HINT
    if proc.returncode != 0:
        return _MERGE_UNKNOWN_HINT
    return _MERGE_PARTIAL_HINT if proc.stdout.strip() else _MERGE_REFUSED_HINT


def apply_git_update(
    *,
    repo_root: Path | None = None,
    git_exe: str | None = None,
) -> GitUpdateResult:
    """Fetch origin/main and apply a clean fast-forward merge if all guards pass."""
    if not _apply_lock.acquire(blocking=False):
        raise UpdateApplyError("An update is already in progress.")
    try:
        root = Path(repo_root) if repo_root is not None else runtime.install_dir()
        resolved_git = git_exe if git_exe is not None else runtime.resolve_git_executable()
        if not (root / ".git").exists() or not resolved_git:
            raise UpdateApplyError("Git repository or git executable is unavailable.")

        ahead_count, behind_count, _latest_commit, branch, dirty = _git_status_snapshot(
            root,
            resolved_git,
            UpdateApplyError,
        )

        if branch != "main":
            raise UpdateApplyError("Switch to branch 'main' to update from Codex.")
        if dirty:
            raise UpdateApplyError("Local working tree has uncommitted changes.")
        if ahead_count > 0:
            raise UpdateApplyError("Local branch has commits ahead of origin/main.")

        try:
            old_proc = _run_git(["rev-parse", "--short", "HEAD"], cwd=root, git_exe=resolved_git, timeout=5.0)
        except subprocess.TimeoutExpired as exc:
            raise UpdateApplyError("git rev-parse HEAD timed out.") from exc
        except OSError as exc:
            raise UpdateApplyError(f"git rev-parse HEAD failed: {exc}") from exc
        if old_proc.returncode != 0:
            raise UpdateApplyError(
                f"git rev-parse HEAD failed: {_short_error(old_proc, 'unknown git error')}"
            )
        old_commit = old_proc.stdout.strip()

        if behind_count == 0:
            return GitUpdateResult(old_commit=old_commit, new_commit=old_commit, already_up_to_date=True)

        if _pyproject_deps_changed(root, git_exe=resolved_git):
            raise UpdateApplyError(
                "Dependencies changed in pyproject.toml. Update manually: run 'git pull', then 'pip install -e .', then restart Codex."
            )

        try:
            merge_proc = _run_git(
                ["merge", "--ff-only", "origin/main"],
                cwd=root,
                git_exe=resolved_git,
                timeout=30.0,
            )
        except subprocess.TimeoutExpired as exc:
            raise UpdateApplyError(
                f"git merge --ff-only origin/main timed out. {_MERGE_RECOVERY_HINT}",
                old_commit=old_commit,
            ) from exc
        except OSError as exc:
            raise UpdateApplyError(
                f"git merge --ff-only origin/main could not start: {exc}. Nothing was updated.",
                old_commit=old_commit,
            ) from exc
        if merge_proc.returncode != 0:
            detail = _short_error(merge_proc, "merge failed")
            raise UpdateApplyError(
                f"git merge --ff-only origin/main failed: {detail}. {_failed_merge_hint(root, resolved_git)}",
                old_commit=old_commit,
            )

        try:
            new_proc = _run_git(["rev-parse", "--short", "HEAD"], cwd=root, git_exe=resolved_git, timeout=5.0)
        except subprocess.TimeoutExpired as exc:
            raise UpdateApplyError(
                f"git rev-parse HEAD timed out after merge. {_MERGE_RECOVERY_HINT}",
                old_commit=old_commit,
            ) from exc
        except OSError as exc:
            raise UpdateApplyError(
                f"git rev-parse HEAD failed after merge: {exc}. {_MERGE_RECOVERY_HINT}",
                old_commit=old_commit,
            ) from exc
        if new_proc.returncode != 0:
            raise UpdateApplyError(
                f"git rev-parse HEAD failed after merge: {_short_error(new_proc, 'unknown git error')}. {_MERGE_RECOVERY_HINT}",
                old_commit=old_commit,
            )
        new_commit = new_proc.stdout.strip()
        return GitUpdateResult(old_commit=old_commit, new_commit=new_commit, already_up_to_date=False)
    finally:
        _apply_lock.release()
