from __future__ import annotations

import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from stellaris_codex import cli
from stellaris_codex.cli import main as cli_main
from stellaris_codex.model.types import StellarisPaths
from stellaris_codex.validate.baseline import BaselineReport


def _dummy_paths(tmp_path: Path) -> StellarisPaths:
    game = tmp_path / "game"
    user = tmp_path / "user"
    ws = tmp_path / "ws"
    game.mkdir(parents=True, exist_ok=True)
    user.mkdir(parents=True, exist_ok=True)
    ws.mkdir(parents=True, exist_ok=True)
    return StellarisPaths(game_dir=game, user_dir=user, workshop_dir=ws)


def test_cli_server_mode_defers_index_and_spawns_browser_thread(tmp_path: Path, monkeypatch):
    paths = _dummy_paths(tmp_path)
    monkeypatch.setattr(cli, "discover_paths", lambda **kwargs: paths)

    create_calls: list[dict] = []
    from types import SimpleNamespace

    dummy_app = SimpleNamespace(state=SimpleNamespace())

    def fake_create_app(**kwargs):
        create_calls.append(kwargs)
        return dummy_app

    monkeypatch.setattr(cli, "create_app", fake_create_app)
    monkeypatch.setattr(cli, "_find_available_port", lambda host, port: 8765)

    uvicorn_calls: list[tuple] = []

    class FakeConfig:
        def __init__(self, app, **kwargs):
            self.app = app
            self.kwargs = kwargs

    class FakeServer:
        def __init__(self, config):
            self.config = config
            self.should_exit = False

        def run(self):
            uvicorn_calls.append(((self.config.app,), self.config.kwargs))

    monkeypatch.setattr(cli.uvicorn, "Config", FakeConfig)
    monkeypatch.setattr(cli.uvicorn, "Server", FakeServer)

    thread_calls: list[dict] = []

    class FakeThread:
        def __init__(self, target=None, args=(), daemon=None, **kwargs):
            self.started = False
            thread_calls.append(
                {
                    "target": target,
                    "args": args,
                    "daemon": daemon,
                    "thread": self,
                }
            )

        def start(self):
            self.started = True

    monkeypatch.setattr(cli.threading, "Thread", FakeThread)
    monkeypatch.setattr("stellaris_codex.version_info.get_head_commit", lambda: None)

    rc = cli_main(["--host", "127.0.0.1", "--port", "8765"])
    assert rc == 0
    assert len(create_calls) == 1
    assert create_calls[0]["defer_index"] is True
    assert len(thread_calls) == 1
    assert thread_calls[0]["target"] is cli._open_browser_when_ready
    assert thread_calls[0]["args"] == ("127.0.0.1", 8765, "http://127.0.0.1:8765")
    assert thread_calls[0]["daemon"] is True
    assert thread_calls[0]["thread"].started is True
    assert uvicorn_calls == [((dummy_app,), {"host": "127.0.0.1", "port": 8765, "log_level": "info"})]


def test_cli_server_mode_no_open_skips_browser_thread(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace

    paths = _dummy_paths(tmp_path)
    monkeypatch.setattr(cli, "discover_paths", lambda **kwargs: paths)
    monkeypatch.setattr(cli, "create_app", lambda **kwargs: SimpleNamespace(state=SimpleNamespace()))
    monkeypatch.setattr(cli, "_find_available_port", lambda host, port: 8765)
    monkeypatch.setattr(cli.uvicorn, "Config", lambda app, **kwargs: SimpleNamespace(app=app, kwargs=kwargs))
    monkeypatch.setattr(cli.uvicorn, "Server", lambda config: SimpleNamespace(config=config, should_exit=False, run=lambda: None))

    thread_calls: list[dict] = []
    monkeypatch.setattr(cli.threading, "Thread", lambda **kwargs: thread_calls.append(kwargs))
    monkeypatch.setattr("stellaris_codex.version_info.get_head_commit", lambda: None)

    rc = cli_main(["--no-open"])
    assert rc == 0
    assert thread_calls == []


def test_open_browser_when_ready_waits_for_port_and_opens(monkeypatch):
    attempts: list[tuple[str, int]] = []

    class DummySocket:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    def fake_create_connection(addr, timeout=None):
        attempts.append(addr)
        if len(attempts) < 3:
            raise OSError("connection refused")
        return DummySocket()

    opened: list[str] = []
    monkeypatch.setattr(cli.socket, "create_connection", fake_create_connection)
    monkeypatch.setattr(cli.webbrowser, "open", lambda url: opened.append(url) or True)
    monkeypatch.setattr(cli.time, "sleep", lambda _: None)

    result = cli._open_browser_when_ready("127.0.0.1", 8765, "http://127.0.0.1:8765", timeout=2.0)
    assert result is True
    assert attempts == [("127.0.0.1", 8765)] * 3
    assert opened == ["http://127.0.0.1:8765"]


def test_open_browser_when_ready_maps_wildcard_hosts(monkeypatch):
    attempts: list[tuple[str, int]] = []

    class DummySocket:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    def fake_create_connection(addr, timeout=None):
        attempts.append(addr)
        return DummySocket()

    opened: list[str] = []
    monkeypatch.setattr(cli.socket, "create_connection", fake_create_connection)
    monkeypatch.setattr(cli.webbrowser, "open", lambda url: opened.append(url) or True)

    assert cli._open_browser_when_ready("0.0.0.0", 8765, "http://127.0.0.1:8765", timeout=1.0) is True
    assert cli._open_browser_when_ready("::", 8765, "http://[::1]:8765", timeout=1.0) is True
    assert attempts == [("127.0.0.1", 8765), ("::1", 8765)]
    assert opened == ["http://127.0.0.1:8765", "http://[::1]:8765"]


def test_browser_url_maps_wildcard_and_ipv6_hosts():
    assert cli._browser_url("0.0.0.0", 8765) == "http://127.0.0.1:8765"
    assert cli._browser_url("", 8765) == "http://127.0.0.1:8765"
    assert cli._browser_url("::", 8765) == "http://[::1]:8765"
    assert cli._browser_url("::1", 8765) == "http://[::1]:8765"
    assert cli._browser_url("127.0.0.1", 8765) == "http://127.0.0.1:8765"


def test_cli_server_mode_maps_wildcard_and_ipv6_browser_urls(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace

    paths = _dummy_paths(tmp_path)
    monkeypatch.setattr(cli, "discover_paths", lambda **kwargs: paths)
    monkeypatch.setattr(cli, "create_app", lambda **kwargs: SimpleNamespace(state=SimpleNamespace()))
    monkeypatch.setattr(cli, "_find_available_port", lambda host, port: port)
    monkeypatch.setattr(cli.uvicorn, "Config", lambda app, **kwargs: SimpleNamespace(app=app, kwargs=kwargs))
    monkeypatch.setattr(cli.uvicorn, "Server", lambda config: SimpleNamespace(config=config, should_exit=False, run=lambda: None))

    thread_calls: list[dict] = []

    class FakeThread:
        def __init__(self, target=None, args=(), daemon=None, **kwargs):
            thread_calls.append({"target": target, "args": args, "daemon": daemon})

        def start(self):
            pass

    monkeypatch.setattr(cli.threading, "Thread", FakeThread)
    monkeypatch.setattr("stellaris_codex.version_info.get_head_commit", lambda: None)

    assert cli_main(["--host", "0.0.0.0", "--port", "9001"]) == 0
    assert thread_calls[-1]["args"] == ("0.0.0.0", 9001, "http://127.0.0.1:9001")

    assert cli_main(["--host", "::", "--port", "9002"]) == 0
    assert thread_calls[-1]["args"] == ("::", 9002, "http://[::1]:9002")


def test_open_browser_when_ready_times_out_cleanly(monkeypatch):
    def always_refuse(addr, timeout=None):
        raise OSError("connection refused")

    opened: list[str] = []
    monkeypatch.setattr(cli.socket, "create_connection", always_refuse)
    monkeypatch.setattr(cli.webbrowser, "open", lambda url: opened.append(url) or True)

    result = cli._open_browser_when_ready("127.0.0.1", 8765, "http://127.0.0.1:8765", timeout=0.05)
    assert result is False
    assert opened == []


def test_cli_check_and_validate_stay_synchronous(tmp_path: Path, monkeypatch, capsys):
    paths = _dummy_paths(tmp_path)
    monkeypatch.setattr(cli, "discover_paths", lambda **kwargs: paths)

    state_calls: list[dict] = []
    audit_calls: list[dict] = []

    class FakeState:
        def __init__(self, **kwargs):
            state_calls.append(kwargs)
            self.world_index = object()
            self.descriptor_map = {}
            self.paths = paths
            self.workspace = object()
            self.cache_dir = tmp_path / "cache"
            self.acf_installed_times = {}
            self.acf_latest_times = {}
            self.steam_client = SimpleNamespace(cached_items=dict)
            self.triage_store = SimpleNamespace(ignored_findings_map=lambda slug, source: {})
            self.error_baseline_store = SimpleNamespace(
                load=lambda slug: SimpleNamespace(last_run=None, pinned=None)
            )

        def effective_game_version(self):
            return None

        def status_payload(self):
            return {
                "game_version": None,
                "paths": {"game_dir": str(paths.game_dir), "user_dir": str(paths.user_dir), "workshop_dir": str(paths.workshop_dir), "errors": []},
                "total_mods": 0,
                "active_playset_name": "Test",
                "active_playset_slug": "test",
                "mod_conflicts": 0,
                "vanilla_overrides": 0,
                "vanilla_wins": 0,
                "additive_merges": 0,
                "duplicate_ok": 0,
            }

        def get_active_playset(self):
            return SimpleNamespace(name="Test", slug="test")

        def effective_descriptors_for_playset(self, _ps):
            return self.descriptor_map, []

        def active_fork_upstream_map_for_playset(self, _ps):
            return {}

        def load_acyclic_links_safe(self):
            return {"mod/b.mod": ("mod/a.mod",)}, ["sample link warning"]

    monkeypatch.setattr(cli, "CodexState", FakeState)

    def fake_audit(**kwargs):
        audit_calls.append(kwargs)
        return (
            BaselineReport(summary={}, counts_by_code={}),
            None,
        )

    monkeypatch.setattr(cli, "audit_baseline", fake_audit)
    monkeypatch.setattr(
        cli,
        "scan_candidates",
        lambda **kwargs: SimpleNamespace(total_candidates=0, tier_counts={"Blocked": 0, "Conflict": 0, "Caution": 0, "Clean": 0}),
    )

    assert cli_main(["--check"]) == 0
    assert cli_main(["--validate"]) == 0
    out = capsys.readouterr().out
    assert "Link warning: sample link warning" in out
    assert len(audit_calls) == 1
    assert audit_calls[0]["acyclic_links"] == {"mod/b.mod": ("mod/a.mod",)}
    assert len(state_calls) == 2
    for call in state_calls:
        assert call.get("defer_index", False) is False
        assert call.get("read_only", False) is True


def test_m10_check_and_validate_are_truly_read_only(tmp_path: Path, monkeypatch):
    import json

    game = tmp_path / "game"
    user = tmp_path / "user"
    data = tmp_path / "data"
    (game / "common" / "buildings").mkdir(parents=True)
    (game / "common" / "buildings" / "00_b.txt").write_text("b_1 = { cost = 100 }\n", encoding="utf-8")
    (user / "mod").mkdir(parents=True)
    (user / "dlc_load.json").write_text(json.dumps({"disabled_dlcs": [], "enabled_mods": []}), encoding="utf-8")
    data.mkdir(parents=True)

    paths = StellarisPaths(game_dir=game, user_dir=user, workshop_dir=tmp_path / "ws")
    monkeypatch.setattr(cli, "discover_paths", lambda **kwargs: paths)

    assert cli_main(["--check", "--data-root", str(data)]) == 0
    assert list(data.iterdir()) == []

    assert cli_main(["--validate", "--data-root", str(data)]) == 0
    assert list(data.iterdir()) == []


def test_cli_invalid_target_version_exits_cleanly(tmp_path: Path, monkeypatch, capsys):
    paths = _dummy_paths(tmp_path)
    monkeypatch.setattr(cli, "discover_paths", lambda **kwargs: paths)

    rc = cli_main(["--check", "--data-root", str(tmp_path / "data"), "--target-version", "not-a-version"])
    assert rc == 2
    assert "Error:" in capsys.readouterr().err


def _ipv6_available() -> bool:
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as probe:
            probe.bind(("::1", 0))
        return True
    except OSError:
        return False


@pytest.mark.skipif(not _ipv6_available(), reason="IPv6 is not available on this machine")
def test_ipv6_port_pick_uses_inet6(monkeypatch):
    seen_families: list[int] = []
    real_socket = cli.socket.socket

    def _spy_socket(family=cli.socket.AF_INET, type=cli.socket.SOCK_STREAM, *args, **kwargs):
        seen_families.append(family)
        return real_socket(family, type, *args, **kwargs)

    monkeypatch.setattr(cli.socket, "socket", _spy_socket)
    port = cli._find_available_port("::1", 0, max_attempts=1)
    assert isinstance(port, int)
    assert seen_families and seen_families[0] == cli.socket.AF_INET6


def test_no_free_port_prints_error_instead_of_traceback(tmp_path: Path, monkeypatch, capsys):
    paths = _dummy_paths(tmp_path)
    monkeypatch.setattr(cli, "discover_paths", lambda **kwargs: paths)
    monkeypatch.setattr(cli, "create_app", lambda **kwargs: object())

    def _no_port(host, start_port, max_attempts=50):
        raise RuntimeError("No available port found in range 8765..8814")

    monkeypatch.setattr(cli, "_find_available_port", _no_port)
    rc = cli_main(["--no-open", "--host", "::", "--data-root", str(tmp_path / "data")])
    err = capsys.readouterr().err
    assert rc == 1
    assert "Error: No available port" in err and "IPv6" in err


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("foo.lan", "foo.lan"),
        ("FOO.LAN.", "foo.lan"),
        ("foo.lan:8765", "foo.lan"),
        ("http://bar.lan:8765/", "bar.lan"),
        ("192.168.1.5", "192.168.1.5"),
        ("[fe80::1%eth0]:8765", "[fe80::1]"),
        ("*", "*"),
    ],
)
def test_allow_host_values_are_normalized(raw, expected):
    assert cli._normalize_allow_host(raw) == expected


def test_allow_host_rejects_unusable_values(tmp_path: Path, monkeypatch, capsys):
    paths = _dummy_paths(tmp_path)
    monkeypatch.setattr(cli, "discover_paths", lambda **kwargs: paths)
    with pytest.raises(ValueError):
        cli._normalize_allow_host("my laptop")
    rc = cli_main(["--no-open", "--allow-host", "my laptop", "--data-root", str(tmp_path / "data")])
    assert rc == 2
    assert "Invalid --allow-host" in capsys.readouterr().err


def test_allow_host_star_warns_even_with_specific_host(tmp_path: Path, monkeypatch, capsys):
    from types import SimpleNamespace

    paths = _dummy_paths(tmp_path)
    monkeypatch.setattr(cli, "discover_paths", lambda **kwargs: paths)
    create_calls: list[dict] = []
    monkeypatch.setattr(
        cli, "create_app", lambda **kwargs: create_calls.append(kwargs) or SimpleNamespace(state=SimpleNamespace())
    )
    monkeypatch.setattr(cli, "_find_available_port", lambda host, port, max_attempts=50: port)
    monkeypatch.setattr(cli.uvicorn, "Config", lambda app, **kwargs: SimpleNamespace(app=app, kwargs=kwargs))
    monkeypatch.setattr(cli.uvicorn, "Server", lambda config: SimpleNamespace(config=config, should_exit=False, run=lambda: None))
    rc = cli_main(["--no-open", "--host", "192.168.1.5", "--allow-host", "*", "--data-root", str(tmp_path / "data")])
    assert rc == 0
    assert create_calls[0]["allowed_hosts"] == ["*"]
    assert "disables Host-header" in capsys.readouterr().err


def test_n12_wildcard_host_warning_and_allow_host_keeps_dns_rebinding_protection(tmp_path: Path, monkeypatch, capsys):
    from types import SimpleNamespace

    paths = _dummy_paths(tmp_path)
    monkeypatch.setattr(cli, "discover_paths", lambda **kwargs: paths)
    create_calls: list[dict] = []
    monkeypatch.setattr(
        cli, "create_app", lambda **kw: create_calls.append(kw) or SimpleNamespace(state=SimpleNamespace())
    )
    monkeypatch.setattr(cli, "_find_available_port", lambda host, port: 8765)
    monkeypatch.setattr(cli.uvicorn, "Config", lambda app, **kwargs: SimpleNamespace(app=app, kwargs=kwargs))
    monkeypatch.setattr(cli.uvicorn, "Server", lambda config: SimpleNamespace(config=config, should_exit=False, run=lambda: None))

    assert cli_main(["--host", "0.0.0.0", "--no-open"]) == 0
    err1 = capsys.readouterr().err
    assert "DNS-rebinding" in err1
    hosts_default = create_calls[-1]["allowed_hosts"]
    assert "*" not in hosts_default
    assert "127.0.0.1" in hosts_default
    assert "localhost" in hosts_default

    assert cli_main(["--host", "0.0.0.0", "--allow-host", "mybox.tailnet", "--no-open"]) == 0
    assert "mybox.tailnet" in create_calls[-1]["allowed_hosts"]
    assert "*" not in create_calls[-1]["allowed_hosts"]

    assert cli_main(["--host", "0.0.0.0", "--allow-host", "*", "--no-open"]) == 0
    err_star = capsys.readouterr().err
    assert "disables Host-header (DNS-rebinding) protection" in err_star
    assert create_calls[-1]["allowed_hosts"] == ["*"]


def test_cli_readonly_triage_check_and_validate_strict(tmp_path: Path, monkeypatch, capsys):
    import json

    from stellaris_codex.api.state import CodexState
    from stellaris_codex.model.types import Playset, PlaysetItem
    from stellaris_codex.playsets.store import PlaysetStore
    from stellaris_codex.playsets.triage import (
        PlaysetTriageStore,
        build_layer_reg_map,
        compute_conflict_fingerprint,
    )
    from stellaris_codex.validate.rules import make_finding_id

    game = tmp_path / "game"
    user = tmp_path / "user"
    data = tmp_path / "data"
    (game / "common" / "buildings").mkdir(parents=True)
    (game / "launcher-settings.json").write_text(
        json.dumps({"version": "4.5.4", "rawVersion": "v4.5.4", "modsCompatibilityVersion": "4.5"}),
        encoding="utf-8",
    )
    (game / "common" / "buildings" / "00_b.txt").write_text("b_1 = { cost = 100 }\n", encoding="utf-8")

    mod_a = tmp_path / "mods_local" / "mod_a"
    mod_b = tmp_path / "mods_local" / "mod_b"
    (mod_a / "common" / "buildings").mkdir(parents=True)
    (mod_b / "common" / "buildings").mkdir(parents=True)
    (mod_a / "common" / "buildings" / "50_a.txt").write_text("b_shared = { cost = 150 }\n", encoding="utf-8")
    (mod_b / "common" / "buildings" / "90_b.txt").write_text("b_shared = { cost = 200 }\n", encoding="utf-8")
    (mod_a / "gfx").mkdir(parents=True)
    (mod_b / "gfx").mkdir(parents=True)
    (mod_a / "gfx" / "same.gui").write_text("guiTypes = {}\n", encoding="utf-8")
    (mod_b / "gfx" / "same.gui").write_text("guiTypes = {}\n", encoding="utf-8")
    (mod_a / "gfx" / "diff.gui").write_text("guiTypes = { a = 1 }\n", encoding="utf-8")
    (mod_b / "gfx" / "diff.gui").write_text("guiTypes = { b = 2 }\n", encoding="utf-8")

    (user / "mod").mkdir(parents=True)
    (user / "mod" / "a.mod").write_text(
        f'name="Mod A"\npath="{mod_a.as_posix()}"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    (user / "mod" / "b.mod").write_text(
        f'name="Mod B"\npath="{mod_b.as_posix()}"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    (user / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": []}),
        encoding="utf-8",
    )

    # Seed playset directly in data/playsets/cli-ps.json (no cache dir created)
    playsets_dir = data / "playsets"
    ps_store = PlaysetStore(playsets_dir)
    ps_store.save_playset(
        Playset(
            slug="cli-ps",
            name="CLI Playset",
            source="manual",
            updated_at="2026-12-19T00:00:00Z",
            items=[
                PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
                PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),
                PlaysetItem(type="mod", registry_id="mod/missing_ghost.mod", enabled=True),
            ],
        ),
        create_auto_snapshot=False,
    )

    paths = StellarisPaths(game_dir=game, user_dir=user, workshop_dir=tmp_path / "ws_nonexistent")
    monkeypatch.setattr(cli, "discover_paths", lambda **kwargs: paths)

    # Before ignoring the missing_descriptor baseline error, --validate --strict exits 2
    assert cli_main(["--validate", "--strict", "--data-root", str(data)]) == 2
    out_before = capsys.readouterr().out
    assert "missing_descriptor" in out_before
    assert "ignored=" not in out_before

    # Before accepting any conflict, --check omits "(unreviewed="
    assert cli_main(["--check", "--data-root", str(data)]) == 0
    check_before = capsys.readouterr().out
    assert "(unreviewed=" not in check_before

    # Compute fingerprint of one non-identical mod_conflict using a read-only CodexState
    ro_probe = CodexState(paths=paths, data_root=data, read_only=True)
    reg_map = build_layer_reg_map(ro_probe.world_index.layers)
    non_id_mod_conflicts = [
        c for c in ro_probe.world_index.conflicts if c.scope == "mod_conflict" and not c.identical
    ]
    assert len(non_id_mod_conflicts) == 2
    accepted_target = non_id_mod_conflicts[0]
    fp = compute_conflict_fingerprint(accepted_target, reg_map)

    triage_store = PlaysetTriageStore(playsets_dir, read_only=False)
    triage_store.accept_conflicts(
        "cli-ps",
        {
            fp: {
                "conflict_id": accepted_target.conflict_id,
                "tier": accepted_target.tier,
                "category": accepted_target.category,
                "key": accepted_target.key,
                "winner_registry_id": "mod/b.mod",
            }
        },
    )
    err_fid = make_finding_id("missing_descriptor", ("mod/missing_ghost.mod",))
    triage_store.ignore_findings(
        "cli-ps",
        {
            f"baseline:{err_fid}": {
                "source": "baseline",
                "finding_id": err_fid,
                "evidence_hash": err_fid,
                "code": "missing_descriptor",
                "title": "Missing descriptor: mod/missing_ghost.mod",
            }
        },
        source="baseline",
    )

    def _snapshot_tree(root: Path) -> dict[str, tuple[int, bytes]]:
        return {
            p.relative_to(root).as_posix(): (p.stat().st_mtime_ns, p.read_bytes())
            for p in sorted(root.rglob("*"))
            if p.is_file()
        }

    before_tree = _snapshot_tree(data)

    # 1. --check reads sidecar read-only and prints (unreviewed=1, accepted=1)
    assert cli_main(["--check", "--data-root", str(data)]) == 0
    check_after = capsys.readouterr().out
    assert "(unreviewed=1, accepted=1)" in check_after
    assert _snapshot_tree(data) == before_tree

    # 2. --validate --strict respects ignored baseline error -> exit 0, health 100/100, ignored=1
    assert cli_main(["--validate", "--strict", "--data-root", str(data)]) == 0
    val_after = capsys.readouterr().out
    assert "Health score:   100/100 (errors=0, warnings=0, infos=0, ignored=1)" in val_after
    assert "missing_descriptor" not in val_after
    assert _snapshot_tree(data) == before_tree





def test_cli_restart_spawns_after_server_stop_and_waits_for_child(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace

    paths = _dummy_paths(tmp_path)
    app = SimpleNamespace(state=SimpleNamespace())
    events: list[str] = []

    monkeypatch.setattr(cli, "discover_paths", lambda **kwargs: paths)
    monkeypatch.setattr(cli, "create_app", lambda **kwargs: app)
    monkeypatch.setattr(cli, "_find_available_port", lambda host, port, **kw: 8775)
    monkeypatch.setattr(cli.uvicorn, "Config", lambda a, **kw: SimpleNamespace(app=a, kwargs=kw))

    class FakeServer:
        def __init__(self, config):
            self.should_exit = False

        def run(self):
            events.append("server_start")
            app.state.restart_fn()
            assert self.should_exit is True
            events.append("server_stopped")

    class FakeProc:
        def wait(self):
            events.append("proc_wait")
            return 0

    spawned: list[tuple[list[str], dict]] = []

    def fake_popen(cmd, **kwargs):
        events.append("spawned")
        spawned.append((cmd, kwargs))
        return FakeProc()

    monkeypatch.setattr(cli.uvicorn, "Server", FakeServer)
    monkeypatch.setattr(cli.subprocess, "Popen", fake_popen)
    monkeypatch.setattr("stellaris_codex.version_info.get_head_commit", lambda: None)
    monkeypatch.setattr(cli.sys, "argv", ["codex-stellaris", "--port", "8775"])

    rc = cli_main(["--no-open", "--port", "8775"])
    assert rc == 0
    assert events == ["server_start", "server_stopped", "spawned", "proc_wait"]
    cmd, kwargs = spawned[0]
    assert "-m" in cmd and "stellaris_codex" in cmd
    assert "--port" in cmd and "8775" in cmd and "--no-open" in cmd
    assert kwargs["env"]["CODEX_RESTARTING"] == "1"


@pytest.mark.parametrize(("platform", "expect_terminate"), [("win32", False), ("linux", True)])
def test_cli_restart_keyboard_interrupt_waits_without_terminate_on_windows(
    tmp_path: Path, monkeypatch, platform: str, expect_terminate: bool
):
    from types import SimpleNamespace

    paths = _dummy_paths(tmp_path)
    app = SimpleNamespace(state=SimpleNamespace())

    monkeypatch.setattr(cli, "discover_paths", lambda **kwargs: paths)
    monkeypatch.setattr(cli, "create_app", lambda **kwargs: app)
    monkeypatch.setattr(cli, "_find_available_port", lambda host, port, **kw: 8776)
    monkeypatch.setattr(cli.uvicorn, "Config", lambda a, **kw: SimpleNamespace(app=a, kwargs=kw))
    monkeypatch.setattr(cli.sys, "platform", platform)

    class FakeServer:
        def __init__(self, config):
            self.should_exit = False

        def run(self):
            app.state.restart_fn()

    terminated = False
    wait_calls = 0

    class FakeProc:
        def terminate(self):
            nonlocal terminated
            terminated = True

        def wait(self):
            nonlocal wait_calls
            wait_calls += 1
            if wait_calls == 1:
                raise KeyboardInterrupt()
            return 0

    monkeypatch.setattr(cli.uvicorn, "Server", FakeServer)
    monkeypatch.setattr(cli.subprocess, "Popen", lambda cmd, **kwargs: FakeProc())
    monkeypatch.setattr("stellaris_codex.version_info.get_head_commit", lambda: None)

    rc = cli_main(["--no-open", "--port", "8776"])
    assert rc == 0
    assert wait_calls == 2
    assert terminated is expect_terminate
