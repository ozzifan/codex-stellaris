"""CLI entrypoint for Codex: Stellaris."""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn

from stellaris_codex.api.app import CodexState, create_app
from stellaris_codex.api.error_log_capture import resolve_active_baseline
from stellaris_codex.api.routers.system import build_restart_command
from stellaris_codex.api.state_helpers import normalize_target_game_version
from stellaris_codex.backups import run_first_run_backup
from stellaris_codex.env import discover_paths, legacy_data_warning, resolve_data_root
from stellaris_codex.model.types import StellarisPaths
from stellaris_codex.validate.baseline import audit_baseline, overlay_baseline_triage
from stellaris_codex.validate.candidates import scan_candidates


def _find_available_port(
    host: str,
    start_port: int,
    max_attempts: int = 50,
    *,
    retry_exact_seconds: float = 0.0,
) -> int:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET

    def _try_bind(port: int) -> bool:
        try:
            with socket.socket(family, socket.SOCK_STREAM) as sock:
                if sys.platform != "win32":
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((host, port))
                return True
        except OSError:
            return False

    if retry_exact_seconds > 0:
        deadline = time.monotonic() + retry_exact_seconds
        while True:
            if _try_bind(start_port):
                return start_port
            if time.monotonic() >= deadline:
                break
            time.sleep(0.1)

    for port in range(start_port, start_port + max_attempts):
        if _try_bind(port):
            return port
    raise RuntimeError(f"No available port found in range {start_port}..{start_port + max_attempts - 1}")


def _connect_host(host: str) -> str:
    """Map wildcard or empty bind hosts to a connectable loopback address."""
    if host in ("0.0.0.0", ""):
        return "127.0.0.1"
    if host == "::":
        return "::1"
    return host


def _browser_url(host: str, port: int) -> str:
    """Build the local browser URL for the given bind host and port."""
    h = _connect_host(host)
    formatted = f"[{h}]" if ":" in h and not h.startswith("[") else h
    return f"http://{formatted}:{port}"


def _open_browser_when_ready(host: str, port: int, url: str, timeout: float = 5.0) -> bool:
    """Wait until the server port accepts TCP connections, then open the browser."""
    connect_host = _connect_host(host)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((connect_host, port), timeout=0.25):
                webbrowser.open(url)
                return True
        except OSError:
            time.sleep(0.05)
    return False


def _local_host_allowlist() -> list[str]:
    """Collect loopback, local hostname, and interface IPs for wildcard binds."""
    import psutil

    hosts: list[str] = ["127.0.0.1", "localhost", "[::1]"]
    seen = {h.strip("[]").lower() for h in hosts}

    def _add(val: str) -> None:
        cleaned = val.strip().split("%", 1)[0].strip("[]")
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            hosts.append(f"[{cleaned}]" if ":" in cleaned else cleaned)

    for fn in (socket.gethostname, socket.getfqdn):
        try:
            name = fn()
        except OSError:
            name = ""
        if name:
            _add(name)
            if "." not in name:
                _add(f"{name}.local")

    try:
        for addrs in psutil.net_if_addrs().values():
            for snic in addrs:
                if snic.family in (socket.AF_INET, socket.AF_INET6) and snic.address:
                    _add(snic.address)
    except Exception:
        pass
    return hosts


def _normalize_allow_host(value: str) -> str:
    """Reduce an ``--allow-host`` value to the bare host name the server compares against.

    Accepts forms people naturally paste, such as ``http://foo.lan:8765/`` or ``[fe80::1%eth0]:8765``,
    and returns ``foo.lan`` / ``fe80::1``. ``*`` is returned unchanged. Raises ValueError for values
    that can never match a Host header (empty, or containing spaces).
    """
    raw = value.strip()
    if raw == "*":
        return raw
    if not raw or any(ch.isspace() for ch in raw):
        raise ValueError(f"Invalid --allow-host value {value!r}: expected a host name or IP address.")
    if "://" not in raw:
        raw = f"//{raw}"
    try:
        host = urlsplit(raw).hostname or ""
    except ValueError as exc:
        raise ValueError(f"Invalid --allow-host value {value!r}: {exc}") from exc
    host = host.split("%", 1)[0].rstrip(".").lower()
    if not host:
        raise ValueError(f"Invalid --allow-host value {value!r}: expected a host name or IP address.")
    return f"[{host}]" if ":" in host else host


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="codex-stellaris",
        description="Codex: Stellaris - load-order manager and Clausewitz conflict inspector",
    )
    parser.add_argument("--check", action="store_true", help="Verify paths, descriptors, and conflicts without starting the server")
    parser.add_argument("--validate", action="store_true", help="Run read-only baseline health audit and disabled-mod triage")
    parser.add_argument("--strict", action="store_true", help="Exit with code 2 when --validate finds baseline errors")
    parser.add_argument("--rebuild", action="store_true", help="Force rebuild of incremental layer manifest cache")
    parser.add_argument("--no-open", action="store_true", help="Do not open the web UI in the default browser")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument(
        "--allow-host",
        action="append",
        default=None,
        help="Additional Host header(s) allowed when binding to a LAN/wildcard address",
    )
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument("--game-dir", type=Path, default=None, help="Override Stellaris game directory")
    parser.add_argument("--user-dir", type=Path, default=None, help="Override Paradox Stellaris user directory")
    parser.add_argument("--workshop-dir", type=Path, default=None, help="Override Steam Workshop 281990 directory")
    parser.add_argument(
        "--data-root",
        type=Path,
        default=None,
        help="Directory for Codex playsets and cache (default: STELLARIS_DATA_ROOT, else the current folder when it "
        "holds pyproject.toml or config.json, else a per-user folder)",
    )
    parser.add_argument("--target-version", default=None, help="Override target Stellaris version (e.g. 4.6 or auto)")
    return parser


def prepare_cli_environment(args: argparse.Namespace) -> StellarisPaths:
    """Resolve data root, discover Stellaris paths, and validate CLI target version."""
    chosen = args.data_root is not None or bool(os.environ.get("STELLARIS_DATA_ROOT", "").strip())
    args.data_root = resolve_data_root(args.data_root)
    paths = discover_paths(
        game_dir=args.game_dir,
        user_dir=args.user_dir,
        workshop_dir=args.workshop_dir,
        data_root=args.data_root,
    )
    legacy_warning = None if chosen else legacy_data_warning(args.data_root)
    if legacy_warning:
        paths = replace(paths, errors=[*paths.errors, legacy_warning], unused_data_notice=legacy_warning)

    normalize_target_game_version(args.target_version)
    return paths


def main(argv: list[str] | None = None) -> int:

    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        paths = prepare_cli_environment(args)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    print(f"Data folder:  {args.data_root}")
    return _run_cli(args, paths)


def _run_cli(args: argparse.Namespace, paths) -> int:

    if args.check:
        state = CodexState(
            paths=paths,
            data_root=args.data_root,
            force_rebuild=args.rebuild,
            target_game_version=args.target_version,
            read_only=True,
        )
        status = state.status_payload()
        gv = status["game_version"]
        ver_str = f"{gv['version']} (compat {gv['mods_compatibility_version']})" if gv else "unknown"
        print(f"Game dir:     {status['paths']['game_dir']}")
        print(f"User dir:     {status['paths']['user_dir']}")
        print(f"Workshop dir: {status['paths']['workshop_dir']}")
        print(f"Game version: {ver_str}")
        print(f"Descriptors:  {status['total_mods']}")
        print(f"Active playset: {status['active_playset_name']} ({status['active_playset_slug']})")
        conflicts_line = (
            f"Conflicts:    mod_conflicts={status['mod_conflicts']}, "
            f"vanilla_overrides={status['vanilla_overrides']}, "
            f"vanilla_wins={status['vanilla_wins']}, "
            f"additive_merges={status['additive_merges']}, "
            f"duplicate_ok={status['duplicate_ok']}"
        )
        if status.get("accepted_conflicts_total", 0) > 0:
            conflicts_line += (
                f" (unreviewed={status['unreviewed_mod_conflicts']}, "
                f"accepted={status['accepted_mod_conflicts']})"
            )
        print(conflicts_line)
        if status["paths"]["errors"]:
            for err in status["paths"]["errors"]:
                print(f"Path warning: {err}")
        return 0

    if args.validate:
        if (
            paths.game_dir is None
            or not paths.game_dir.is_dir()
            or paths.user_dir is None
            or not paths.user_dir.is_dir()
        ):
            print("Error: Stellaris game_dir and user_dir must be configured and exist for --validate.")
            if paths.errors:
                for err in paths.errors:
                    print(f"Path error: {err}")
            return 1
        for err in paths.errors:
            print(f"Path warning: {err}")

        state = CodexState(
            paths=paths,
            data_root=args.data_root,
            force_rebuild=args.rebuild,
            target_game_version=args.target_version,
            read_only=True,
        )
        active_ps = state.get_active_playset()
        eff_descriptors = (
            state.effective_descriptors_for_playset(active_ps)[0]
            if active_ps is not None
            else state.descriptor_map
        )
        steam_items = state.steam_client.cached_items()

        game_version = state.effective_game_version()
        acyclic_links, link_warnings = state.load_acyclic_links_safe()
        for warn in link_warnings:
            print(f"Link warning: {warn}")
        baseline_slot, baseline_source = resolve_active_baseline(
            state.error_baseline_store, active_ps, state.paths.user_dir
        )
        report, _ = audit_baseline(
            playset=active_ps,
            world_index=state.world_index,
            descriptors=eff_descriptors,
            steam_items=steam_items,
            game_version=game_version,
            user_dir=state.paths.user_dir,
            patch_workspace=state.workspace,
            include_error_log=True,
            acyclic_links=acyclic_links,
            error_baseline=baseline_slot,
            error_baseline_source=baseline_source,
            game_dir=state.paths.game_dir,
            fork_upstream_map=state.active_fork_upstream_map_for_playset(active_ps),
        )
        candidates_report = scan_candidates(
            playset=active_ps,
            world_index=state.world_index,
            descriptors=eff_descriptors,
            cache_dir=state.cache_dir,
            steam_items=steam_items,
            game_version=game_version,
            user_dir=state.paths.user_dir,
            acf_installed_times=state.acf_installed_times,
            acf_latest_times=state.acf_latest_times,
            write_cache=False,
            fork_upstream_map=state.active_fork_upstream_map_for_playset(active_ps),
        )

        ignored_map = (
            state.triage_store.ignored_findings_map(active_ps.slug, source="baseline")
            if active_ps is not None
            else {}
        )
        overlaid = overlay_baseline_triage(report, ignored_map, include_ignored=False)

        s = overlaid["summary"]
        ignored_suffix = f", ignored={overlaid['ignored_count']}" if overlaid["ignored_count"] > 0 else ""
        tc = candidates_report.tier_counts
        ps_label = f"{active_ps.name} ({active_ps.slug})" if active_ps else "none"
        print(f"Active playset: {ps_label}")
        print(
            f"Health score:   {s['health_score']}/100 "
            f"(errors={s['errors']}, warnings={s['warnings']}, infos={s['infos']}{ignored_suffix})"
        )
        if overlaid["findings"]:
            print("Top findings:")
            for f in overlaid["findings"][:10]:
                print(f"  [{f['severity'].upper()}] {f['code']}: {f['title']}")
        print(
            f"Disabled mods:  total={candidates_report.total_candidates} "
            f"(Blocked={tc['Blocked']}, Conflict={tc['Conflict']}, "
            f"Caution={tc['Caution']}, Clean={tc['Clean']})"
        )
        if args.strict and s["errors"] > 0:
            return 2
        return 0

    base_hosts = ["127.0.0.1", "localhost", "[::1]"]
    extra_allow: list[str] = []
    for raw_allow in args.allow_host or []:
        if not raw_allow or not raw_allow.strip():
            continue
        try:
            normalized = _normalize_allow_host(raw_allow)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        if normalized != raw_allow.strip():
            print(f"[codex] Note: --allow-host {raw_allow!r} will match Host '{normalized}'.", file=sys.stderr)
        extra_allow.append(normalized)
    bind_label = args.host or "0.0.0.0"
    if "*" in extra_allow:
        allowed_hosts = ["*"]
        print(
            "[codex] WARNING: '--allow-host *' disables Host-header (DNS-rebinding) protection: any website you "
            f"visit could send requests to this server (bound to {bind_label}).",
            file=sys.stderr,
        )
    elif args.host in ("0.0.0.0", "::", ""):
        allowed_hosts = [*_local_host_allowlist(), *extra_allow]
        print(
            f"[codex] WARNING: Binding to {bind_label} exposes unauthenticated write endpoints on your "
            "network. DNS-rebinding Host protection remains active for loopback, local hostname, and local "
            "interface IPs (use --allow-host <host> to add custom names, or --allow-host '*' to disable).",
            file=sys.stderr,
        )
    else:
        extra = [args.host] if args.host not in ("127.0.0.1", "localhost", "::1", "[::1]") else []
        allowed_hosts = [*base_hosts, *extra, *extra_allow] if (extra or extra_allow) else None

    for err in paths.errors:
        print(f"[codex] WARNING: {err}", file=sys.stderr)
    try:
        args.data_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"Error: cannot use the data folder {args.data_root}: {exc}", file=sys.stderr)
        return 1

    first_backup = run_first_run_backup(data_root=args.data_root, user_dir=paths.user_dir)
    if first_backup["status"] == "made":
        print(f"[codex] Made a first backup of your launcher files and playsets in {first_backup['path']}")
    elif first_backup["status"] == "failed":
        print(f"[codex] WARNING: Could not make the first backup: {first_backup.get('error')}", file=sys.stderr)

    app = create_app(
        paths=paths,
        data_root=args.data_root,
        force_rebuild=args.rebuild,
        defer_index=True,
        target_game_version=args.target_version,
        allowed_hosts=allowed_hosts,
    )
    try:
        retry_seconds = 5.0 if os.environ.get("CODEX_RESTARTING") == "1" else 0.0
        if retry_seconds > 0:
            port = _find_available_port(args.host, args.port, retry_exact_seconds=retry_seconds)
        else:
            port = _find_available_port(args.host, args.port)
    except RuntimeError as exc:
        hint = " (this machine may not support IPv6; try --host 127.0.0.1)" if ":" in args.host else ""
        print(f"Error: {exc} on host {args.host!r}{hint}.", file=sys.stderr)
        return 1
    url = _browser_url(args.host, port)

    if not args.no_open:
        threading.Thread(
            target=_open_browser_when_ready,
            args=(args.host, port, url),
            daemon=True,
        ).start()

    config = uvicorn.Config(app, host=args.host, port=port, log_level="info")
    server = uvicorn.Server(config)
    restart_requested = threading.Event()

    def _request_shutdown() -> None:
        server.should_exit = True

    def _request_restart() -> None:
        restart_requested.set()
        server.should_exit = True

    from stellaris_codex.version_info import get_head_commit

    app.state.shutdown_fn = _request_shutdown
    app.state.restart_fn = _request_restart
    app.state.started_commit_sha = get_head_commit()
    server.run()

    if restart_requested.is_set():
        cmd = build_restart_command(sys.argv[1:], port=port, module="stellaris_codex")
        env = os.environ.copy()
        env["CODEX_RESTARTING"] = "1"
        proc = subprocess.Popen(cmd, cwd=os.getcwd(), env=env)
        try:
            return proc.wait()
        except KeyboardInterrupt:
            if sys.platform != "win32":
                proc.terminate()
            while True:
                try:
                    return proc.wait()
                except KeyboardInterrupt:
                    continue
    return 0
