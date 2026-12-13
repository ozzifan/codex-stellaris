"""CLI entrypoint for Stellaris Codex."""

from __future__ import annotations

import argparse
import socket
import threading
import webbrowser
from pathlib import Path

import uvicorn

from stellaris_codex.api.app import CodexState, create_app
from stellaris_codex.env import discover_paths


def _find_available_port(host: str, start_port: int, max_attempts: int = 50) -> int:
    for port in range(start_port, start_port + max_attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((host, port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"No available port found in range {start_port}..{start_port + max_attempts - 1}")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stellaris-codex",
        description="Stellaris Mod Codex - load-order manager and Clausewitz conflict inspector",
    )
    parser.add_argument("--check", action="store_true", help="Verify paths, descriptors, and conflicts without starting the server")
    parser.add_argument("--rebuild", action="store_true", help="Force rebuild of incremental layer manifest cache")
    parser.add_argument("--no-open", action="store_true", help="Do not open the web UI in the default browser")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument("--game-dir", type=Path, default=None, help="Override Stellaris game directory")
    parser.add_argument("--user-dir", type=Path, default=None, help="Override Paradox Stellaris user directory")
    parser.add_argument("--workshop-dir", type=Path, default=None, help="Override Steam Workshop 281990 directory")
    parser.add_argument("--data-root", type=Path, default=None, help="Directory for Codex playsets and cache (default: cwd)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    paths = discover_paths(
        game_dir=args.game_dir,
        user_dir=args.user_dir,
        workshop_dir=args.workshop_dir,
    )

    if args.check:
        state = CodexState(paths=paths, data_root=args.data_root, force_rebuild=args.rebuild)
        status = state.status_payload()
        gv = status["game_version"]
        ver_str = f"{gv['version']} (compat {gv['mods_compatibility_version']})" if gv else "unknown"
        print(f"Game dir:     {status['paths']['game_dir']}")
        print(f"User dir:     {status['paths']['user_dir']}")
        print(f"Workshop dir: {status['paths']['workshop_dir']}")
        print(f"Game version: {ver_str}")
        print(f"Descriptors:  {status['total_mods']}")
        print(f"Active playset: {status['active_playset_name']} ({status['active_playset_slug']})")
        print(
            f"Conflicts:    mod_conflicts={status['mod_conflicts']}, "
            f"vanilla_overrides={status['vanilla_overrides']}, "
            f"vanilla_wins={status['vanilla_wins']}, "
            f"additive_merges={status['additive_merges']}, "
            f"duplicate_ok={status['duplicate_ok']}"
        )
        if status["paths"]["errors"]:
            for err in status["paths"]["errors"]:
                print(f"Path warning: {err}")
        return 0

    app = create_app(paths=paths, data_root=args.data_root, force_rebuild=args.rebuild)
    port = _find_available_port(args.host, args.port)
    url = f"http://{args.host}:{port}"

    if not args.no_open:
        threading.Timer(0.6, webbrowser.open, args=[url]).start()

    uvicorn.run(app, host=args.host, port=port, log_level="info")
    return 0
