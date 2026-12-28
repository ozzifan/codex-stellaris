"""Runtime path resolution for source and frozen (PyInstaller) builds."""

from __future__ import annotations

import sys
from pathlib import Path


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
