"""Windowed PyInstaller entrypoint wrapper for Codex Stellaris."""

from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path


def _ensure_stdio() -> None:
    """Redirect ``None`` stdio streams to ``os.devnull`` before imports."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _fallback_log_path(argv: list[str] | None = None) -> Path:
    """Resolve a self-contained startup log path without importing ``stellaris_codex``.

    Checks ``--data-root`` in ``argv``, then ``STELLARIS_DATA_ROOT``, and finally
    falls back next to the executable/script so smoke tracebacks never touch the
    user's real ``%LOCALAPPDATA%\\StellarisCodex``.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    data_root: str | None = None
    for idx, arg in enumerate(args):
        if arg.startswith("--data-root="):
            data_root = arg.split("=", 1)[1].strip()
            break
        if arg == "--data-root" and idx + 1 < len(args):
            data_root = args[idx + 1].strip()
            break

    if not data_root:
        env_root = os.environ.get("STELLARIS_DATA_ROOT", "").strip()
        if env_root:
            data_root = env_root

    if data_root:
        return Path(data_root) / "logs" / "codex-startup.log"

    if getattr(sys, "frozen", False):
        base_dir = Path(sys.executable).resolve().parent
    else:
        base_dir = Path(__file__).resolve().parent
    return base_dir / "logs" / "codex-startup.log"


def _write_fallback_traceback(exc: BaseException, argv: list[str] | None = None) -> None:
    try:
        log_path = _fallback_log_path(argv)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write("Unhandled startup error in Codex Stellaris tray entrypoint:\n")
            traceback.print_exception(type(exc), exc, exc.__traceback__, file=fh)
            fh.write("\n")
    except Exception:
        pass


def main() -> int:
    _ensure_stdio()
    try:
        from stellaris_codex import tray

        raise SystemExit(tray.main())
    except SystemExit:
        raise
    except BaseException as exc:
        _write_fallback_traceback(exc, sys.argv[1:])
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
