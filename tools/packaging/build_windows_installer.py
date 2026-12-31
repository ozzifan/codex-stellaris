"""Reproducible Windows build script for Codex: Stellaris.

Builds the dual-EXE PyInstaller bundle, downloads and SHA-256-verifies the
pinned MinGit runtime, runs isolated timeout-bounded smoke tests, and
optionally compiles the Inno Setup installer and emits ``SHA256SUMS.txt``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from packaging.version import InvalidVersion, Version

APP_ID = "{40AA1AD5-B014-47A1-BA35-60CD614A408A}"
MINGIT_VERSION = "2.56.1.2"
MINGIT_URL = "https://github.com/git-for-windows/git/releases/download/v2.56.1.windows.2/MinGit-2.56.1.2-64-bit.zip"
MINGIT_SHA256 = "e9a9cad9be796c049d2bf709aadb728d85615011675b8e0c67548bda66f30d28"
SMOKE_TIMEOUT_SECONDS = 60

_CHUNK_SIZE = 1024 * 1024


def default_display_version(repo_root: Path | None = None) -> str:
    """Read the display version from ``web/package.json``."""
    root = (repo_root or Path(__file__).resolve().parents[2]).resolve()
    pkg_json = root / "web" / "package.json"
    data = json.loads(pkg_json.read_text(encoding="utf-8"))
    version = str(data["version"]).strip()
    if not version:
        raise ValueError(f"Empty version in {pkg_json}")
    return version


def windows_file_version(version_str: str) -> str:
    """Convert a PEP 440 / semver display version into a monotonic 4-part Windows version."""
    try:
        ver = Version(version_str.strip())
    except InvalidVersion as exc:
        raise ValueError(f"Invalid version string: {version_str!r}") from exc

    if len(ver.release) != 3:
        raise ValueError(f"Version must have exactly 3 release segments (MAJOR.MINOR.PATCH): {version_str!r}")

    for segment in ver.release:
        if not (0 <= segment <= 65535):
            raise ValueError(f"Version segment out of range 0..65535 in {version_str!r}: {segment}")

    major, minor, patch = ver.release

    if ver.is_devrelease:
        dev_num = ver.dev if ver.dev is not None else 0
        if not (0 <= dev_num < 1000):
            raise ValueError(f"dev number out of range 0..999 in {version_str!r}: {dev_num}")
        build = dev_num
    elif ver.pre is not None:
        pre_label, pre_num = ver.pre
        if not (0 <= pre_num < 1000):
            raise ValueError(f"prerelease number out of range 0..999 in {version_str!r}: {pre_num}")
        offsets = {"a": 1000, "b": 2000, "rc": 3000}
        if pre_label not in offsets:
            raise ValueError(f"Unsupported prerelease tag {pre_label!r} in {version_str!r}")
        build = offsets[pre_label] + pre_num
    elif ver.post is not None:
        if not (0 <= ver.post <= 535):
            raise ValueError(f"post number out of range 0..535 in {version_str!r}: {ver.post}")
        build = 65000 + ver.post
    else:
        build = 65000

    return f"{major}.{minor}.{patch}.{build}"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def verify_sha256(path: Path, expected_hex: str) -> None:
    """Stream-hash ``path`` and raise ``ValueError`` if it does not match ``expected_hex``."""
    actual = _sha256_file(path)
    expected = expected_hex.strip().lower()
    if actual != expected:
        raise ValueError(f"SHA-256 mismatch for {path.name}: expected {expected}, got {actual}")


def write_sha256sums(files: Sequence[Path], output_path: Path) -> Path:
    """Write ``<64-hex>  <filename>\\n`` lines for ``files`` in the given order."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{_sha256_file(p)}  {p.name}\n" for p in files]
    output_path.write_text("".join(lines), encoding="utf-8")
    return output_path


def resolve_git_commit_sha(repo_root: Path) -> str | None:
    """Resolve the current git commit SHA, falling back to GITHUB_SHA or None."""
    try:
        res = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if res.returncode == 0:
            sha = res.stdout.strip()
            if sha:
                return sha
    except (OSError, subprocess.TimeoutExpired):
        pass
    env_sha = os.environ.get("GITHUB_SHA", "").strip()
    return env_sha or None


def write_install_meta(bundle_root: Path, *, version: str, commit_sha: str | None) -> Path:
    """Write ``install_meta.json`` into ``bundle_root`` describing the Windows installer build."""
    bundle_root.mkdir(parents=True, exist_ok=True)
    meta_path = bundle_root / "install_meta.json"
    payload = {
        "version": version,
        "commit_sha": commit_sha,
        "channel": "windows-installer",
        "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    meta_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return meta_path


def _verify_install_meta(app_dir: Path) -> dict[str, Any]:
    """Validate that ``install_meta.json`` exists and has the expected shape."""
    meta_path = app_dir / "install_meta.json"
    if not meta_path.is_file():
        raise RuntimeError(f"Missing install metadata file: {meta_path}")
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Failed to parse {meta_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"Invalid install metadata in {meta_path}: expected JSON object")
    if data.get("channel") != "windows-installer":
        raise RuntimeError(
            f"Invalid install metadata channel in {meta_path}: {data.get('channel')!r}"
        )
    version = data.get("version")
    if not isinstance(version, str) or not version.strip():
        raise RuntimeError(f"Invalid or missing version in {meta_path}: {version!r}")
    return data


def download_and_extract_mingit(dest_dir: Path, cache_dir: Path | None = None) -> Path:
    """Download, verify, and extract the pinned MinGit archive into ``dest_dir``."""
    zip_name = f"MinGit-{MINGIT_VERSION}-64-bit.zip"
    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        zip_path = cache_dir / zip_name
        part_path = cache_dir / f"{zip_name}.part"
        _download_or_verify_cached_mingit(zip_path, part_path)
        _extract_mingit_zip(zip_path, dest_dir)
    else:
        with tempfile.TemporaryDirectory(prefix="codex-mingit-") as tmp:
            tmp_dir = Path(tmp)
            zip_path = tmp_dir / zip_name
            part_path = tmp_dir / f"{zip_name}.part"
            _download_or_verify_cached_mingit(zip_path, part_path)
            _extract_mingit_zip(zip_path, dest_dir)

    return dest_dir / "cmd" / "git.exe"


def _download_or_verify_cached_mingit(zip_path: Path, part_path: Path) -> None:
    if zip_path.exists():
        try:
            verify_sha256(zip_path, MINGIT_SHA256)
            return
        except ValueError as exc:
            zip_path.unlink(missing_ok=True)
            raise ValueError(
                f"Cached MinGit archive failed verification and was removed so the next build re-downloads cleanly: {exc}"
            ) from exc

    part_path.unlink(missing_ok=True)
    try:
        with urllib.request.urlopen(MINGIT_URL, timeout=120) as resp, part_path.open("wb") as out:  # noqa: S310
            shutil.copyfileobj(resp, out)
        verify_sha256(part_path, MINGIT_SHA256)
        os.replace(part_path, zip_path)
    except BaseException:
        part_path.unlink(missing_ok=True)
        raise


def _extract_mingit_zip(zip_path: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(dest_dir)


def clean_build_dir(target: Path, allowed_parent: Path) -> None:
    """Safely remove and recreate ``target`` only if it sits strictly inside ``allowed_parent``."""
    resolved_target = target.resolve()
    resolved_parent = allowed_parent.resolve()
    if resolved_target == resolved_parent or not resolved_target.is_relative_to(resolved_parent):
        raise ValueError(f"Refusing to clean {resolved_target}: must be strictly inside {resolved_parent}")

    if resolved_target.exists():
        try:
            shutil.rmtree(resolved_target)
        except PermissionError as exc:
            locked = getattr(exc, "filename", None) or str(resolved_target)
            raise RuntimeError(f"Cannot clean build directory; file or directory is locked: {locked}") from exc

    resolved_target.mkdir(parents=True, exist_ok=True)


def _dump_codex_log(temp_dir: Path) -> None:
    log_path = temp_dir / "logs" / "codex.log"
    if log_path.exists():
        print(f"--- {log_path} ---", file=sys.stderr)
        print(log_path.read_text(encoding="utf-8", errors="replace"), file=sys.stderr)
        print(f"--- end {log_path.name} ---", file=sys.stderr)


def run_bundle_smoke_tests(bundle_root: Path, temp_dir: Path) -> None:
    """Run isolated timeout-bounded smoke checks against the assembled bundle."""
    commands = [
        [
            str(bundle_root / "codex-stellaris.exe"),
            "--check",
            "--data-root",
            str(temp_dir),
            "--game-dir",
            str(temp_dir / "missing_game"),
            "--user-dir",
            str(temp_dir / "missing_user"),
            "--workshop-dir",
            str(temp_dir / "missing_ws"),
        ],
        [
            str(bundle_root / "Codex Stellaris.exe"),
            "--smoke",
            "--data-root",
            str(temp_dir),
        ],
        [
            str(bundle_root / "mingit" / "cmd" / "git.exe"),
            "--version",
        ],
    ]

    for cmd in commands:
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=SMOKE_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as exc:
            for stream in (exc.stdout, exc.stderr):
                if stream:
                    text = stream.decode("utf-8", errors="replace") if isinstance(stream, bytes) else stream
                    print(text, file=sys.stderr)
            _dump_codex_log(temp_dir)
            raise RuntimeError(f"Smoke test timed out after {SMOKE_TIMEOUT_SECONDS}s: {cmd}") from exc

        if result.returncode != 0:
            if result.stdout:
                print(result.stdout, file=sys.stderr)
            if result.stderr:
                print(result.stderr, file=sys.stderr)
            _dump_codex_log(temp_dir)
            raise RuntimeError(f"Smoke test failed (exit {result.returncode}): {cmd}")

    _verify_install_meta(bundle_root)


def find_iscc() -> Path:
    """Locate Inno Setup 6's ``ISCC.exe`` compiler."""
    which_iscc = shutil.which("ISCC")
    if which_iscc:
        return Path(which_iscc)

    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate

    raise FileNotFoundError("Could not find Inno Setup 6 compiler (ISCC.exe) on PATH or standard install locations.")


def should_run_installer_roundtrip(*, skip_inno: bool, test_installer: bool) -> bool:
    """Return True when the silent install/uninstall round-trip test should run."""
    return not skip_inno and (test_installer or bool(os.environ.get("GITHUB_ACTIONS")))


def _check_hkcu_not_installed(app_id: str) -> None:
    if sys.platform != "win32":
        return
    import winreg

    subkey = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{app_id}_is1"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey):
            raise RuntimeError(
                f"Refusing installer round-trip test: existing installation detected at HKCU\\{subkey}."
            )
    except FileNotFoundError:
        return


def _wait_for_app_dir_removed(app_dir: Path, timeout: float = 10.0, poll_interval: float = 0.25) -> None:
    deadline = time.monotonic() + timeout
    while app_dir.exists():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(f"Uninstall left behind application directory after {timeout}s: {app_dir}")
        time.sleep(min(poll_interval, remaining))


def run_installer_roundtrip_test(setup_exe: Path, work_dir: Path, *, app_id: str | None = None) -> None:
    """Silently install, smoke-check, and uninstall ``setup_exe`` while preserving user data."""
    if app_id:
        _check_hkcu_not_installed(app_id)

    app_dir = work_dir / "app"
    data_dir = work_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    sentinel = data_dir / "sentinel.txt"
    sentinel.write_text("preserve-me\n", encoding="utf-8")

    install_cmd = [
        str(setup_exe),
        "/VERYSILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
        f"/DIR={app_dir}",
    ]
    res = subprocess.run(install_cmd, capture_output=True, text=True, timeout=SMOKE_TIMEOUT_SECONDS)
    if res.returncode != 0:
        raise RuntimeError(f"Silent install failed (exit {res.returncode}): {res.stderr or res.stdout}")

    unins_exe = app_dir / "unins000.exe"
    uninstall_cmd = [
        str(unins_exe),
        "/VERYSILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
    ]
    failed = False
    try:
        if not (app_dir / "_internal").is_dir():
            raise RuntimeError(f"Installed bundle missing _internal directory: {app_dir / '_internal'}")
        if not (app_dir / "mingit" / "cmd" / "git.exe").is_file():
            raise RuntimeError(f"Installed bundle missing mingit/cmd/git.exe under {app_dir}")
        _verify_install_meta(app_dir)

        check_cmd = [
            str(app_dir / "codex-stellaris.exe"),
            "--check",
            "--data-root",
            str(data_dir),
            "--game-dir",
            str(data_dir / "missing_game"),
            "--user-dir",
            str(data_dir / "missing_user"),
            "--workshop-dir",
            str(data_dir / "missing_ws"),
        ]
        check_res = subprocess.run(check_cmd, capture_output=True, text=True, timeout=SMOKE_TIMEOUT_SECONDS)
        if check_res.returncode != 0:
            raise RuntimeError(
                f"Installed CLI --check failed (exit {check_res.returncode}): {check_res.stderr or check_res.stdout}"
            )
    except BaseException:
        failed = True
        raise
    finally:
        if unins_exe.is_file():
            try:
                unins_res = subprocess.run(uninstall_cmd, capture_output=True, text=True, timeout=SMOKE_TIMEOUT_SECONDS)
            except Exception:
                if not failed:
                    raise
            else:
                if not failed and unins_res.returncode != 0:
                    raise RuntimeError(
                        f"Silent uninstall failed (exit {unins_res.returncode}): {unins_res.stderr or unins_res.stdout}"
                    )

    _wait_for_app_dir_removed(app_dir)

    if not sentinel.exists():
        raise RuntimeError(f"Uninstall removed user data sentinel: {sentinel}")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build the Windows bundle and installer for Codex: Stellaris.")
    parser.add_argument(
        "--version",
        dest="version",
        default=None,
        help="Display version (leading 'v' is stripped). Defaults to web/package.json version.",
    )
    parser.add_argument(
        "--output-dir",
        dest="output_dir",
        type=Path,
        default=None,
        help="Output directory for the Inno Setup installer and SHA256SUMS.txt (default: dist/installer).",
    )
    parser.add_argument(
        "--skip-inno",
        action="store_true",
        help="Build and smoke-test the PyInstaller + MinGit bundle only; skip Inno Setup compilation.",
    )
    parser.add_argument(
        "--test-installer",
        action="store_true",
        help="Run silent install/check/uninstall round-trip verification after compiling the installer.",
    )
    parser.add_argument(
        "--mingit-cache",
        type=Path,
        default=None,
        help="Optional directory to cache the verified MinGit zip archive.",
    )
    return parser


def main(argv: list[str] | None = None, *, repo_root: Path | None = None) -> int:
    root = (repo_root or Path(__file__).resolve().parents[2]).resolve()
    args = _build_parser().parse_args(argv)

    raw_version = args.version if args.version is not None else default_display_version(root)
    display_version = raw_version.strip().removeprefix("v").strip()
    win_version = windows_file_version(display_version)

    bundle_root = root / "dist" / "codex-stellaris"
    spec_path = root / "packaging" / "windows" / "codex-stellaris.spec"
    iss_path = root / "packaging" / "windows" / "codex-stellaris.iss"
    output_dir = (args.output_dir or (root / "dist" / "installer")).resolve()

    clean_build_dir(bundle_root, root / "dist")
    pyinstaller_work_dir = root / "build" / "codex-stellaris"
    if pyinstaller_work_dir.exists():
        clean_build_dir(pyinstaller_work_dir, root / "build")

    pyinstaller_cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", str(spec_path)]
    py_res = subprocess.run(pyinstaller_cmd, cwd=root)
    if py_res.returncode != 0:
        raise RuntimeError(f"PyInstaller failed with exit code {py_res.returncode}")

    download_and_extract_mingit(bundle_root / "mingit", cache_dir=args.mingit_cache)
    write_install_meta(bundle_root, version=display_version, commit_sha=resolve_git_commit_sha(root))

    with tempfile.TemporaryDirectory(prefix="codex-smoke-") as tmp:
        run_bundle_smoke_tests(bundle_root, Path(tmp))

    if not args.skip_inno:
        output_dir.mkdir(parents=True, exist_ok=True)
        iscc = find_iscc()
        iscc_cmd = [
            str(iscc),
            f"/DMyAppVersion={display_version}",
            f"/DMyAppSetupVersion={win_version}",
            f"/DMySourceDir={bundle_root.resolve()}",
            f"/DMyOutputDir={output_dir.resolve()}",
            str(iss_path),
        ]
        iscc_res = subprocess.run(iscc_cmd, cwd=root)
        if iscc_res.returncode != 0:
            raise RuntimeError(f"ISCC failed with exit code {iscc_res.returncode}")

        installer_exe = output_dir / f"Codex-Stellaris-{display_version}-Setup.exe"
        if not installer_exe.is_file():
            raise RuntimeError(f"Expected installer executable was not created: {installer_exe}")
        if should_run_installer_roundtrip(skip_inno=args.skip_inno, test_installer=args.test_installer):
            with tempfile.TemporaryDirectory(prefix="codex-roundtrip-") as tmp:
                run_installer_roundtrip_test(installer_exe, Path(tmp), app_id=APP_ID)

        write_sha256sums([installer_exe], output_dir / "SHA256SUMS.txt")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
