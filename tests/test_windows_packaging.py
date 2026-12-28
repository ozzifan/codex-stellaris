"""Unit tests for Phase 2 Windows packaging helpers, icon, tray wrapper, and spec."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import struct
import subprocess
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from packaging.version import Version

REPO_ROOT = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = REPO_ROOT / "tools" / "packaging" / "build_windows_installer.py"
TRAY_ENTRY = REPO_ROOT / "packaging" / "windows" / "tray_entry.py"
SPEC_FILE = REPO_ROOT / "packaging" / "windows" / "codex-stellaris.spec"
ICON_FILE = REPO_ROOT / "packaging" / "windows" / "codex.ico"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def build_mod():
    return _load_module("build_windows_installer_test", BUILD_SCRIPT)


@pytest.fixture
def tray_entry_mod():
    return _load_module("tray_entry_test", TRAY_ENTRY)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_default_display_version_matches_web_package_json(build_mod):
    pkg = json.loads((REPO_ROOT / "web" / "package.json").read_text(encoding="utf-8"))
    assert build_mod.default_display_version() == pkg["version"]


def test_windows_file_version_monotonic_ordering(build_mod):
    assert build_mod.windows_file_version("0.1.0-beta.7") == "0.1.0.2007"
    assert build_mod.windows_file_version("0.1.0-rc.1") == "0.1.0.3001"
    assert build_mod.windows_file_version("0.1.0") == "0.1.0.65000"

    def as_tuple(v: str) -> tuple[int, int, int, int]:
        return tuple(int(p) for p in build_mod.windows_file_version(v).split("."))  # type: ignore[return-value]

    assert as_tuple("0.1.0.alpha.1") == as_tuple("0.1.0a1")
    assert as_tuple("0.1.0.beta.7") == as_tuple("0.1.0b7")
    assert as_tuple("0.1.0.rc.1") == as_tuple("0.1.0rc1")

    ordered = [
        "0.1.0.dev1",
        "0.1.0.alpha.1",
        "0.1.0.beta.7",
        "0.1.0.rc.1",
        "0.1.0",
        "0.1.0.post2",
        "0.2.0.dev0",
    ]
    tuples = [as_tuple(v) for v in ordered]
    assert tuples == sorted(tuples)
    assert len(set(tuples)) == len(tuples)

    for bad in ("0.1.0a1000", "0.1.0.post536", "1.2", "1.2.3.4", "not-a-version"):
        with pytest.raises(ValueError):
            build_mod.windows_file_version(bad)

    # Confirm valid Version sanity check agrees with our target display format.
    assert Version("0.1.0-beta.7") == Version("0.1.0b7")


def test_verify_sha256_accepts_match_and_rejects_mismatch(build_mod, tmp_path):
    sample = tmp_path / "sample.bin"
    sample.write_bytes(b"stellaris-codex-payload")
    digest = _sha256(sample)

    build_mod.verify_sha256(sample, digest)
    build_mod.verify_sha256(sample, digest.upper())

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        build_mod.verify_sha256(sample, "0" * 64)


def test_download_and_extract_mingit_rejects_bad_sha_and_deletes_bad_cache(build_mod, tmp_path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    bad_zip = cache_dir / f"MinGit-{build_mod.MINGIT_VERSION}-64-bit.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("cmd/git.exe", b"corrupted")

    dest_dir = tmp_path / "mingit"
    with patch.object(build_mod, "MINGIT_SHA256", "f" * 64):
        with pytest.raises(ValueError, match="removed"):
            build_mod.download_and_extract_mingit(dest_dir, cache_dir=cache_dir)

    assert not bad_zip.exists()
    assert not dest_dir.exists()


def test_download_and_extract_mingit_happy_path(build_mod, tmp_path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    good_zip = cache_dir / f"MinGit-{build_mod.MINGIT_VERSION}-64-bit.zip"
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("cmd/git.exe", b"fake-git-binary")

    real_digest = _sha256(good_zip)
    dest_dir = tmp_path / "mingit"
    with patch.object(build_mod, "MINGIT_SHA256", real_digest):
        git_exe = build_mod.download_and_extract_mingit(dest_dir, cache_dir=cache_dir)

    assert git_exe == dest_dir / "cmd" / "git.exe"
    assert git_exe.read_bytes() == b"fake-git-binary"


def test_write_sha256sums_format(build_mod, tmp_path):
    first = tmp_path / "alpha.exe"
    second = tmp_path / "beta.exe"
    first.write_bytes(b"one")
    second.write_bytes(b"two")

    out = build_mod.write_sha256sums([first, second], tmp_path / "SHA256SUMS.txt")
    lines = out.read_text(encoding="utf-8").splitlines()
    assert lines == [
        f"{_sha256(first)}  alpha.exe",
        f"{_sha256(second)}  beta.exe",
    ]


def test_should_run_installer_roundtrip_gating(build_mod, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert build_mod.should_run_installer_roundtrip(skip_inno=False, test_installer=False) is False
    assert build_mod.should_run_installer_roundtrip(skip_inno=False, test_installer=True) is True
    assert build_mod.should_run_installer_roundtrip(skip_inno=True, test_installer=True) is False

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert build_mod.should_run_installer_roundtrip(skip_inno=False, test_installer=False) is True
    assert build_mod.should_run_installer_roundtrip(skip_inno=True, test_installer=False) is False


def test_run_bundle_smoke_tests_enforces_timeout_and_prints_log(build_mod, tmp_path, capsys):
    bundle_root = tmp_path / "bundle"
    temp_dir = tmp_path / "data"
    log_file = temp_dir / "logs" / "codex.log"
    log_file.parent.mkdir(parents=True)
    log_file.write_text("boom-log-line\n", encoding="utf-8")

    seen_timeouts: list[int | None] = []

    def fake_ok(cmd, capture_output=False, text=False, timeout=None):
        seen_timeouts.append(timeout)
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    with patch.object(build_mod.subprocess, "run", side_effect=fake_ok):
        build_mod.run_bundle_smoke_tests(bundle_root, temp_dir)

    assert len(seen_timeouts) == 3
    assert all(t == build_mod.SMOKE_TIMEOUT_SECONDS for t in seen_timeouts)

    def fake_timeout(cmd, capture_output=False, text=False, timeout=None):
        raise subprocess.TimeoutExpired(cmd, timeout=timeout, output="partial-out", stderr="partial-err")

    with patch.object(build_mod.subprocess, "run", side_effect=fake_timeout):
        with pytest.raises(RuntimeError, match="timed out"):
            build_mod.run_bundle_smoke_tests(bundle_root, temp_dir)

    captured = capsys.readouterr()
    assert "boom-log-line" in captured.err

    def fake_fail(cmd, capture_output=False, text=False, timeout=None):
        return subprocess.CompletedProcess(cmd, 2, stdout="", stderr="bad-exit")

    with patch.object(build_mod.subprocess, "run", side_effect=fake_fail):
        with pytest.raises(RuntimeError, match="failed"):
            build_mod.run_bundle_smoke_tests(bundle_root, temp_dir)

    captured = capsys.readouterr()
    assert "boom-log-line" in captured.err
    assert "bad-exit" in captured.err


def test_icon_and_spec_files_exist():
    assert ICON_FILE.is_file()
    data = ICON_FILE.read_bytes()
    reserved, icon_type, count = struct.unpack_from("<HHH", data, 0)
    assert reserved == 0
    assert icon_type == 1
    assert count == 7

    sizes = set()
    for idx in range(count):
        width, height = struct.unpack_from("<BB", data, 6 + idx * 16)
        sizes.add((256 if width == 0 else width, 256 if height == 0 else height))
    assert sizes == {(s, s) for s in (16, 24, 32, 48, 64, 128, 256)}

    spec_text = SPEC_FILE.read_text(encoding="utf-8")
    for token in (
        "ICON_PATH",
        "pathex",
        "exclude_binaries=True",
        'name="Codex Stellaris"',
        'name="codex-stellaris"',
        "COLLECT(",
        "uvicorn.logging",
        "uvicorn.lifespan.on",
        "pystray._win32",
        "codex.ico",
        "static",
    ):
        assert token in spec_text, f"Missing {token!r} in {SPEC_FILE}"


def test_tray_entry_fallback_log_path_and_import_error(tray_entry_mod, tmp_path, monkeypatch):
    monkeypatch.delenv("STELLARIS_DATA_ROOT", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "real_localappdata"))

    assert tray_entry_mod._fallback_log_path(["--data-root", str(tmp_path / "d1")]) == (
        tmp_path / "d1" / "logs" / "codex-startup.log"
    )
    assert tray_entry_mod._fallback_log_path([f"--data-root={tmp_path / 'd2'}"]) == (
        tmp_path / "d2" / "logs" / "codex-startup.log"
    )

    fallback = tray_entry_mod._fallback_log_path([])
    assert "real_localappdata" not in str(fallback)
    assert fallback.name == "codex-startup.log"

    # Simulate an import error inside tray_entry.main() and confirm traceback lands in fallback log.
    target_data = tmp_path / "crash_data"
    monkeypatch.setattr(tray_entry_mod.sys, "argv", ["tray_entry.py", "--data-root", str(target_data)])
    real_import = __import__

    def failing_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "stellaris_codex" and "tray" in fromlist:
            raise ImportError("simulated tray failure")
        return real_import(name, globals, locals, fromlist, level)

    with patch("builtins.__import__", side_effect=failing_import):
        assert tray_entry_mod.main() == 1

    log_text = (target_data / "logs" / "codex-startup.log").read_text(encoding="utf-8")
    assert "simulated tray failure" in log_text


def test_build_order_runs_pyinstaller_before_mingit_and_stops_on_failure(build_mod, tmp_path):
    (tmp_path / "web").mkdir(parents=True)
    (tmp_path / "web" / "package.json").write_text('{"version": "0.1.0-beta.7"}', encoding="utf-8")
    spec = tmp_path / "packaging" / "windows" / "codex-stellaris.spec"
    spec.parent.mkdir(parents=True)
    spec.write_text("# dummy spec\n", encoding="utf-8")

    events: list[str] = []

    def fake_pyinstaller_ok(cmd, cwd=None):
        events.append("pyinstaller")
        assert "--noconfirm" in cmd
        assert Path(cwd) == tmp_path.resolve()
        return subprocess.CompletedProcess(cmd, 0)

    def fake_mingit(dest_dir, cache_dir=None):
        events.append("mingit")
        return dest_dir / "cmd" / "git.exe"

    def fake_smoke(bundle_root, temp_dir):
        events.append("smoke")

    with (
        patch.object(build_mod.subprocess, "run", side_effect=fake_pyinstaller_ok),
        patch.object(build_mod, "download_and_extract_mingit", side_effect=fake_mingit),
        patch.object(build_mod, "run_bundle_smoke_tests", side_effect=fake_smoke),
    ):
        rc = build_mod.main(["--version", "v0.1.0-beta.7", "--skip-inno"], repo_root=tmp_path)

    assert rc == 0
    assert events == ["pyinstaller", "mingit", "smoke"]

    # Now verify a failing PyInstaller aborts before MinGit or smoke tests run.
    events.clear()

    def fake_pyinstaller_fail(cmd, cwd=None):
        events.append("pyinstaller_fail")
        return subprocess.CompletedProcess(cmd, 1)

    with (
        patch.object(build_mod.subprocess, "run", side_effect=fake_pyinstaller_fail),
        patch.object(build_mod, "download_and_extract_mingit", side_effect=fake_mingit),
        patch.object(build_mod, "run_bundle_smoke_tests", side_effect=fake_smoke),
    ):
        with pytest.raises(RuntimeError, match="PyInstaller failed"):
            build_mod.main(["--version", "v0.1.0-beta.7", "--skip-inno"], repo_root=tmp_path)

    assert events == ["pyinstaller_fail"]
