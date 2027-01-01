"""Shared filesystem and naming utilities for Codex: Stellaris."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

CODEX_PATCH_PREFIX = "codex_patch_"


def slugify_name(name: str, fallback: str = "codex-item") -> str:
    """Convert an arbitrary display name into a safe lowercase slug."""
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", name.strip().lower()).strip("-_")
    cleaned = re.sub(r"^[^a-z0-9]+", "", cleaned)
    return cleaned or fallback


def atomic_write_text(path: Path, text: str) -> None:
    """Atomically write UTF-8 text to `path` via a temp file and `os.replace`."""
    atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Atomically write `data` to `path` via a temp file and `os.replace`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def atomic_write_json(path: Path, data: Any) -> None:
    """Atomically write JSON-serialized `data` to `path`."""
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def rename_with_retry(src: Path, dst: Path) -> None:
    """Rename, waiting up to about two seconds while another program (often antivirus) has a file open."""
    for attempt in range(10):
        try:
            src.rename(dst)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.05 * (attempt + 1))
