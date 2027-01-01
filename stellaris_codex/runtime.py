"""Runtime path resolution for source and frozen (PyInstaller) builds."""

from __future__ import annotations

import ctypes
import shutil
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_dll_directory_lock = threading.Lock()


def is_frozen() -> bool:
    """Return True when running from a frozen executable (e.g. PyInstaller)."""
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path:
    """Return the root directory containing bundled read-only data files."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent


def install_dir() -> Path:
    """Return the directory containing the installed executable (or repo root from source)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def bundled_git_path() -> Path | None:
    """Return the bundled MinGit executable path if present, otherwise None."""
    candidates = (
        install_dir() / "mingit" / "cmd" / "git.exe",
        bundle_dir() / "mingit" / "cmd" / "git.exe",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def resolve_git_executable() -> str | None:
    """Return the path to a usable git executable, or None if unavailable."""
    if is_frozen():
        bundled = bundled_git_path()
        return str(bundled) if bundled is not None else shutil.which("git")
    git_exe = shutil.which("git")
    if git_exe:
        return git_exe
    bundled = bundled_git_path()
    return str(bundled) if bundled is not None else None


def _set_dll_directory(path: str | None) -> None:
    ctypes.windll.kernel32.SetDllDirectoryW(path)


@contextmanager
def system_dll_search() -> Iterator[None]:
    """Start other programs inside this block so they do not load Codex's bundled DLLs.

    PyInstaller points the Windows DLL search at the bundle folder, and child processes inherit it.
    Does nothing when running from source or on other systems.
    """
    if sys.platform != "win32" or not is_frozen():
        yield
        return
    with _dll_directory_lock:
        _set_dll_directory(None)
        try:
            yield
        finally:
            _set_dll_directory(str(bundle_dir()))
