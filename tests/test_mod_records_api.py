from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from stellaris_codex.api.app import create_app
from stellaris_codex.env import discover_paths
from stellaris_codex.playsets.mod_records import (
    MAX_LINKS_PER_MOD,
    MAX_NOTES_LENGTH,
    MAX_QUOTE_LENGTH,
    ModRecordsUnavailableError,
)


def _mock_paradox_idle(monkeypatch: pytest.MonkeyPatch, blocked: bool = False) -> None:
    status = {
        "stellaris_running": blocked,
        "launcher_running": False,
        "blocked_apply": blocked,
        "check_failed": False,
    }
    monkeypatch.setattr(
        "stellaris_codex.api.app.get_paradox_process_status",
        lambda: dict(status),
    )


def _write_mod(
    user_dir: Path,
    ws_dir: Path,
    reg_file: str,
    name: str,
    *,
    remote_id: str | None = None,
    deps: list[str] | None = None,
    files: dict[str, str] | None = None,
) -> str:
    mod_root = ws_dir / reg_file.replace(".mod", "")
    mod_root.mkdir(parents=True, exist_ok=True)
    for rel, content in (files or {}).items():
        fpath = mod_root / rel
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(content, encoding="utf-8")

    lines = [
        f'name="{name}"',
        f'path="{mod_root.as_posix()}"',
        'supported_version="v4.5.*"',
    ]
    if remote_id is not None:
        lines.append(f'remote_file_id="{remote_id}"')
    if deps:
        deps_str = " ".join(f'"{d}"' for d in deps)
        lines.append(f"dependencies={{ {deps_str} }}")

    (user_dir / "mod").mkdir(parents=True, exist_ok=True)
    (user_dir / "mod" / reg_file).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f"mod/{reg_file}"


def _setup_env(
    tmp_path: Path,
    *,
    with_sqlite: bool = False,
    enabled_mods: list[str] | None = None,
    extra_mods: list[dict] | None = None,
) -> tuple[Path, Path, Path]:
    game = tmp_path / "game"
    user = tmp_path / "user"
    data = tmp_path / "data"
    ws = tmp_path / "ws"
    (game / "common" / "buildings").mkdir(parents=True)
    (game / "launcher-settings.json").write_text(
        json.dumps({"version": "4.5.4", "rawVersion": "v4.5.4", "modsCompatibilityVersion": "4.5"}),
        encoding="utf-8",
    )
    (game / "common" / "buildings" / "00_b.txt").write_text("b_1 = { cost = 100 }\n", encoding="utf-8")

    reg_a = _write_mod(
        user,
        ws,
        "ugc_111.mod",
        "Mod A",
        remote_id="111",
        files={"common/buildings/aa_same.txt": "b_1 = { cost = 110 }\n"},
    )
    reg_b = _write_mod(
        user,
        ws,
        "ugc_222.mod",
        "Mod B",
        remote_id="222",
        files={"common/buildings/aa_same.txt": "b_1 = { cost = 220 }\n"},
    )
    for spec in extra_mods or []:
        _write_mod(user, ws, **spec)

    enabled = enabled_mods if enabled_mods is not None else [reg_a, reg_b]
    (user / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": enabled}),
        encoding="utf-8",
    )

    if with_sqlite:
        db_path = user / "launcher-v2.sqlite"
        con = sqlite3.connect(db_path)
        con.executescript(
            """
            CREATE TABLE playsets (
                id CHAR(36) PRIMARY KEY,
                name TEXT,
                isActive INTEGER,
                loadOrder TEXT,
                createdOn INTEGER
            );
            CREATE TABLE mods (
                id CHAR(36) PRIMARY KEY,
                gameRegistryId TEXT
            );
            CREATE TABLE playsets_mods (
                playsetId CHAR(36),
                modId CHAR(36),
                enabled INTEGER,
                position INTEGER
            );
            INSERT INTO playsets (id, name, isActive, loadOrder, createdOn)
            VALUES ('ps-1', 'Test Active', 1, 'custom', 1700000000000);
            INSERT INTO mods (id, gameRegistryId) VALUES ('m-1', 'mod/ugc_111.mod');
            INSERT INTO mods (id, gameRegistryId) VALUES ('m-2', 'mod/ugc_222.mod');
            """
        )
        con.commit()
        con.close()

    return game, user, data


def _make_client(game: Path, user: Path, data: Path) -> tuple[TestClient, object]:
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    return client, app


def _enabled_order(items: list[dict]) -> list[str]:
    return [i["registry_id"] for i in items if i["type"] == "mod" and i["enabled"]]


def test_get_mod_records_computed_fields_and_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    game, user, data = _setup_env(
        tmp_path,
        extra_mods=[{"reg_file": "local_c.mod", "name": "Local C"}],
    )
    client, app = _make_client(game, user, data)
    state = app.state.codex

    # Seed Steam cache with newer timestamp for mod 111
    state.steam_client._save_cache(
        {
            "items": {
                "111": {"time_updated": 2000},
                "222": {"time_updated": 1500},
            }
        }
    )

    # Seed mod_records.json directly with an outdated link and an external cycle
    records_path = data / "mod_records.json"
    records_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "mods": {
                    "mod/ugc_111.mod": {
                        "load_after": [
                            {
                                "target": "mod/ugc_222.mod",
                                "source": "patch",
                                "quote": "",
                                "mod_updated": 1000,
                                "target_updated": 1500,
                            },
                            {
                                "target": "mod/local_c.mod",
                                "source": "user",
                                "quote": "",
                                "mod_updated": None,
                                "target_updated": None,
                            },
                        ],
                        "dismissed": [],
                        "notes": "Keep after B",
                    },
                    "mod/local_c.mod": {
                        "load_after": [
                            {
                                "target": "mod/ugc_111.mod",
                                "source": "user",
                                "quote": "",
                                "mod_updated": None,
                                "target_updated": None,
                            }
                        ],
                        "dismissed": [],
                        "notes": "",
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    res = client.get("/api/mod-records")
    assert res.status_code == 200
    body = res.json()
    recs = body["records"]

    # Outgoing link on A -> B has check_again due to mod_updated_changed
    rec_a = recs["mod/ugc_111.mod"]
    assert rec_a["notes"] == "Keep after B"
    assert rec_a["check_again_count"] == 1
    assert rec_a["in_cycle"] is True
    ab = next(lnk for lnk in rec_a["load_after"] if lnk["target"] == "mod/ugc_222.mod")
    assert ab["mod_updated_changed"] is True
    assert ab["target_updated_changed"] is False
    assert ab["check_again"] is True
    assert ab["in_cycle"] is False
    assert ab["target_name"] == "Mod B"

    ac = next(lnk for lnk in rec_a["load_after"] if lnk["target"] == "mod/local_c.mod")
    assert ac["in_cycle"] is True
    assert ac["check_again"] is False

    # Synthesized reverse load_before on B even though B has no stored record on disk
    rec_b = recs["mod/ugc_222.mod"]
    assert rec_b["notes"] == ""
    assert rec_b["load_after"] == []
    assert rec_b["check_again_count"] == 0
    assert rec_b["in_cycle"] is False
    assert rec_b["load_before"] == [
        {
            "dependent": "mod/ugc_111.mod",
            "dependent_name": "Mod A",
            "source": "patch",
            "check_again": True,
            "in_cycle": False,
        }
    ]

    # Unsupported schema_version -> 503
    records_path.write_text(json.dumps({"schema_version": 2, "mods": {}}), encoding="utf-8")
    assert client.get("/api/mod-records").status_code == 503

    # Unavailable store -> 503
    def _boom():
        raise ModRecordsUnavailableError("locked")

    monkeypatch.setattr(state.record_store, "load", _boom)
    assert client.get("/api/mod-records").status_code == 503


def test_mutating_routes_read_only_403_schema_503_and_cycle_409(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    game, user, data = _setup_env(tmp_path)
    client, app = _make_client(game, user, data)
    state = app.state.codex

    # Read-only -> 403 on all mutating routes
    state.record_store.read_only = True
    assert (
        client.post(
            "/api/mod-records/links",
            json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 403
    )
    assert (
        client.delete(
            "/api/mod-records/links",
            params={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/mod-records/links/mark-checked",
            json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 403
    )
    assert (
        client.put(
            "/api/mod-records/notes",
            json={"registry_id": "mod/ugc_111.mod", "notes": "hello"},
        ).status_code
        == 403
    )
    state.record_store.read_only = False

    # Schema v2 -> 503 on mutating routes
    (data / "mod_records.json").write_text(json.dumps({"schema_version": 2, "mods": {}}), encoding="utf-8")
    assert (
        client.post(
            "/api/mod-records/links",
            json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 503
    )
    assert (
        client.delete(
            "/api/mod-records/links",
            params={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 503
    )
    assert (
        client.post(
            "/api/mod-records/links/mark-checked",
            json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 503
    )
    assert (
        client.put(
            "/api/mod-records/notes",
            json={"registry_id": "mod/ugc_111.mod", "notes": "hello"},
        ).status_code
        == 503
    )
    (data / "mod_records.json").unlink()

    # Cycle -> 409 (not 400) naming display names
    ok = client.post(
        "/api/mod-records/links",
        json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
    )
    assert ok.status_code == 200
    cyc = client.post(
        "/api/mod-records/links",
        json={"registry_id": "mod/ugc_222.mod", "target_registry_id": "mod/ugc_111.mod"},
    )
    assert cyc.status_code == 409
    assert "Mod A" in cyc.json()["detail"]
    assert "Mod B" in cyc.json()["detail"]

    # Unavailable store -> 503
    def _unavail(*args, **kwargs):
        raise ModRecordsUnavailableError("busy")

    monkeypatch.setattr(state.record_store, "set_notes", _unavail)
    assert (
        client.put(
            "/api/mod-records/notes",
            json={"registry_id": "mod/ugc_111.mod", "notes": "x"},
        ).status_code
        == 503
    )


def test_post_link_validation_enforcement_partial_failure_and_pair_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    game, user, data = _setup_env(
        tmp_path,
        extra_mods=[
            {
                "reg_file": "ugc_333.mod",
                "name": "Mod C",
                "remote_id": "333",
                "files": {
                    # Wins a third-mod conflict over A and B
                    "common/buildings/zz_third.txt": "b_1 = { cost = 330 }\n",
                },
            },
            {
                "reg_file": "ugc_444.mod",
                "name": "Mod D",
                "remote_id": "444",
                "files": {
                    "common/buildings/aa_same.txt": "b_1 = { cost = 440 }\n",
                },
            },
        ],
    )
    ws = tmp_path / "ws"
    # Distinct filenames so A, B, and C all participate in Tier 2 b_1 (C wins via zz_third.txt)
    (ws / "ugc_111" / "common" / "buildings" / "aa_a.txt").write_text(
        "b_1 = { cost = 110 }\n", encoding="utf-8"
    )
    (ws / "ugc_222" / "common" / "buildings" / "bb_b.txt").write_text(
        "b_1 = { cost = 220 }\n", encoding="utf-8"
    )
    # Give A and B an additional FIOS conflict (00_b wins over zz_a) + MERGE + identical
    (ws / "ugc_111" / "common" / "on_actions").mkdir(parents=True)
    (ws / "ugc_222" / "common" / "on_actions").mkdir(parents=True)
    (ws / "ugc_111" / "common" / "on_actions" / "oa.txt").write_text("on_a = {}\n", encoding="utf-8")
    (ws / "ugc_222" / "common" / "on_actions" / "oa.txt").write_text("on_a = {}\n", encoding="utf-8")
    # Identical building
    (ws / "ugc_111" / "common" / "buildings" / "id_same.txt").write_text(
        "b_id = { cost = 1 }\n", encoding="utf-8"
    )
    (ws / "ugc_222" / "common" / "buildings" / "id_same.txt").write_text(
        "b_id = { cost = 1 }\n", encoding="utf-8"
    )
    # FIOS category in v4.5: common/traits (lowest filename wins)
    (ws / "ugc_111" / "common" / "traits").mkdir(parents=True)
    (ws / "ugc_222" / "common" / "traits").mkdir(parents=True)
    (ws / "ugc_111" / "common" / "traits" / "zz_t.txt").write_text(
        "trait_x = { cost = 1 }\n", encoding="utf-8"
    )
    (ws / "ugc_222" / "common" / "traits" / "00_t.txt").write_text(
        "trait_x = { cost = 2 }\n", encoding="utf-8"
    )
    # A vs B only LIOS conflict
    (ws / "ugc_111" / "common" / "buildings" / "zz_ab.txt").write_text(
        "b_ab = { cost = 1 }\n", encoding="utf-8"
    )
    (ws / "ugc_222" / "common" / "buildings" / "zz_ab.txt").write_text(
        "b_ab = { cost = 2 }\n", encoding="utf-8"
    )

    client, app = _make_client(game, user, data)
    state = app.state.codex
    tick = [0]

    def _fake_now() -> str:
        tick[0] += 1
        return f"2026-01-01T00:00:{tick[0]:02d}Z"

    monkeypatch.setattr("stellaris_codex.api.routers.mod_records._utc_now_iso", _fake_now)
    # Create active playset: [A, B, C] (D not enabled)
    ps_res = client.post(
        "/api/playsets",
        json={
            "name": "Main",
            "slug": "main",
            "activate": True,
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_333.mod", "enabled": True},
            ],
        },
    )
    assert ps_res.status_code == 200
    old_updated_at = ps_res.json()["updated_at"]

    # Validation checks
    assert (
        client.post(
            "/api/mod-records/links",
            json={"registry_id": "", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/mod-records/links",
            json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_111.mod"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/mod-records/links",
            json={"registry_id": "vanilla", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/mod-records/links",
            json={"registry_id": "mod/missing.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 404
    )

    # Link A after B -> moves A below B, creates pre_enforce_links snapshot, bumps updated_at
    res = client.post(
        "/api/mod-records/links",
        json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["playset_updated"] is True
    assert len(body["link_moves"]) == 1
    assert body["link_moves"][0]["registry_id"] == "mod/ugc_111.mod"
    assert body["link_moves"][0]["anchor_registry_id"] == "mod/ugc_222.mod"

    # Snapshot created and updated_at changed
    snaps = client.get("/api/playsets/main/snapshots").json()["snapshots"]
    assert any(s["reason"] == "pre_enforce_links" for s in snaps)
    ps_after = client.get("/api/playsets/main").json()
    assert _enabled_order(ps_after["items"]) == ["mod/ugc_222.mod", "mod/ugc_111.mod", "mod/ugc_333.mod"]
    assert ps_after["updated_at"] != old_updated_at

    # Pair outcome: A wins b_ab (LIOS), B wins trait_x (FIOS), C wins b_1 (third mod)
    # MERGE (on_a) and identical (b_id) are excluded.
    po = body["pair_outcome"]
    assert po["both_enabled"] is True
    assert po["moved"] is True
    assert po["a_wins"] >= 1
    assert po["b_wins_needs_patch"] >= 1
    assert po["other_wins"] >= 1
    assert po["total"] == po["a_wins"] + po["b_wins_needs_patch"] + po["other_wins"]
    assert po["winners_changed"] >= 1

    # No-op control: re-posting existing valid link creates no snapshot and playset_updated=False
    snap_count_before = len(snaps)
    noop = client.post(
        "/api/mod-records/links",
        json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
    )
    assert noop.status_code == 200
    assert noop.json()["playset_updated"] is False
    assert noop.json()["link_moves"] == []
    assert noop.json()["pair_outcome"]["moved"] is False
    assert noop.json()["pair_outcome"]["winners_changed"] == 0
    assert len(client.get("/api/playsets/main/snapshots").json()["snapshots"]) == snap_count_before

    # Not-both-enabled uniform pair_outcome (D is disabled)
    dis_res = client.post(
        "/api/mod-records/links",
        json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_444.mod"},
    )
    assert dis_res.status_code == 200
    assert dis_res.json()["pair_outcome"] == {
        "both_enabled": False,
        "moved": False,
        "total": 0,
        "a_wins": 0,
        "b_wins_needs_patch": 0,
        "other_wins": 0,
        "winners_changed": 0,
    }

    # Partial failure: step 3 playset write raises PermissionError -> still 200 with warning
    # First move C above A so linking C after A tries to save the playset
    client.put(
        "/api/playsets/main",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_333.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": True},
            ]
        },
    )

    def _fail_save(*args, **kwargs):
        raise PermissionError("disk read-only")

    monkeypatch.setattr(state.store, "save_playset", _fail_save)
    pf_res = client.post(
        "/api/mod-records/links",
        json={"registry_id": "mod/ugc_333.mod", "target_registry_id": "mod/ugc_111.mod"},
    )
    assert pf_res.status_code == 200
    pf_body = pf_res.json()
    assert pf_body["playset_updated"] is False
    assert pf_body["link_moves"] == []
    assert "warning" in pf_body
    assert "disk read-only" in pf_body["warning"]


def test_post_link_enforces_max_links_per_mod(tmp_path: Path):
    game, user, data = _setup_env(tmp_path)
    client, app = _make_client(game, user, data)
    state = app.state.codex
    # Seed MAX_LINKS_PER_MOD synthetic links on mod A
    (data / "mod_records.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "mods": {
                    "mod/ugc_111.mod": {
                        "load_after": [
                            {"target": f"mod/fake_{i}.mod", "source": "user"}
                            for i in range(MAX_LINKS_PER_MOD)
                        ],
                        "dismissed": [],
                        "notes": "",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    assert state.descriptor_map
    res = client.post(
        "/api/mod-records/links",
        json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
    )
    assert res.status_code == 400
    assert str(MAX_LINKS_PER_MOD) in res.json()["detail"]


def test_delete_mark_checked_and_notes_endpoints(tmp_path: Path):
    game, user, data = _setup_env(tmp_path)
    client, app = _make_client(game, user, data)
    state = app.state.codex

    # Create link with initial timestamps
    state.steam_client._save_cache({"items": {"111": {"time_updated": 100}, "222": {"time_updated": 200}}})
    assert (
        client.post(
            "/api/mod-records/links",
            json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 200
    )

    # Bump Steam timestamp -> check_again becomes True
    state.steam_client._save_cache({"items": {"111": {"time_updated": 150}, "222": {"time_updated": 200}}})
    assert client.get("/api/mod-records").json()["records"]["mod/ugc_111.mod"]["check_again_count"] == 1

    # mark-checked on missing link -> 404
    assert (
        client.post(
            "/api/mod-records/links/mark-checked",
            json={"registry_id": "mod/ugc_222.mod", "target_registry_id": "mod/ugc_111.mod"},
        ).status_code
        == 404
    )

    # mark-checked clears check_again
    mc = client.post(
        "/api/mod-records/links/mark-checked",
        json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
    )
    assert mc.status_code == 200
    assert mc.json()["records"]["mod/ugc_111.mod"]["check_again_count"] == 0

    # notes validation
    assert (
        client.put(
            "/api/mod-records/notes",
            json={"registry_id": "mod/ugc_111.mod", "notes": "x" * (MAX_NOTES_LENGTH + 1)},
        ).status_code
        == 400
    )
    assert (
        client.put(
            "/api/mod-records/notes",
            json={"registry_id": "mod/orphan.mod", "notes": "cannot add"},
        ).status_code
        == 404
    )
    # Clearing orphan notes to "" is allowed
    assert (
        client.put(
            "/api/mod-records/notes",
            json={"registry_id": "mod/orphan.mod", "notes": ""},
        ).status_code
        == 200
    )
    assert (
        client.put(
            "/api/mod-records/notes",
            json={"registry_id": "mod/ugc_111.mod", "notes": "Important note"},
        ).status_code
        == 200
    )

    # delete link
    dl = client.delete(
        "/api/mod-records/links",
        params={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
    )
    assert dl.status_code == 200
    assert dl.json()["removed"] is True
    assert dl.json()["records"]["mod/ugc_111.mod"]["load_after"] == []
    assert dl.json()["records"]["mod/ugc_111.mod"]["notes"] == "Important note"


def test_playset_put_post_clone_activate_and_apply(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    game, user, data = _setup_env(tmp_path, with_sqlite=True)
    _mock_paradox_idle(monkeypatch, blocked=False)
    client, _ = _make_client(game, user, data)

    # Create link: A after B
    assert (
        client.post(
            "/api/mod-records/links",
            json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 200
    )

    # POST /api/playsets with items enforces link
    created = client.post(
        "/api/playsets",
        json={
            "name": "Enforced",
            "slug": "enforced",
            "activate": True,
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
            ],
        },
    )
    assert created.status_code == 200
    assert _enabled_order(created.json()["items"]) == ["mod/ugc_222.mod", "mod/ugc_111.mod"]
    assert len(created.json()["link_moves"]) == 1

    # Write an out-of-order playset directly on disk for clone / activate / apply tests
    raw_path = data / "playsets" / "raw.json"
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_text(
        json.dumps(
            {
                "slug": "raw",
                "name": "Raw Out Of Order",
                "source": "manual",
                "updated_at": "2026-01-01T00:00:00Z",
                "items": [
                    {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": True},
                    {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                ],
            }
        ),
        encoding="utf-8",
    )

    # Pure clone_from without items leaves order untouched
    cloned = client.post(
        "/api/playsets",
        json={"name": "Pure Clone", "slug": "pure-clone", "clone_from": "raw", "activate": False},
    )
    assert cloned.status_code == 200
    assert _enabled_order(cloned.json()["items"]) == ["mod/ugc_111.mod", "mod/ugc_222.mod"]
    assert cloned.json()["link_moves"] == []

    # PUT enforces and creates single auto_edit snapshot
    updated = client.put(
        "/api/playsets/enforced",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
            ]
        },
    )
    assert updated.status_code == 200
    assert _enabled_order(updated.json()["items"]) == ["mod/ugc_222.mod", "mod/ugc_111.mod"]
    assert len(updated.json()["link_moves"]) == 1

    # Unreadable mod_records.json fails open on PUT with link_warnings (never 500)
    (data / "mod_records.json").write_text(json.dumps({"schema_version": 2, "mods": {}}), encoding="utf-8")
    fail_open = client.put(
        "/api/playsets/enforced",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
            ]
        },
    )
    assert fail_open.status_code == 200
    assert len(fail_open.json()["link_warnings"]) >= 1
    assert _enabled_order(fail_open.json()["items"]) == ["mod/ugc_111.mod", "mod/ugc_222.mod"]

    # Restore valid link
    (data / "mod_records.json").unlink()
    assert (
        client.post(
            "/api/mod-records/links",
            json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 200
    )

    # activate enforces raw playset with pre_enforce_links snapshot
    act = client.post("/api/playsets/raw/activate")
    assert act.status_code == 200
    assert len(act.json()["link_moves"]) == 1
    assert _enabled_order(client.get("/api/playsets/raw").json()["items"]) == [
        "mod/ugc_222.mod",
        "mod/ugc_111.mod",
    ]
    raw_snaps = client.get("/api/playsets/raw/snapshots").json()["snapshots"]
    assert any(s["reason"] == "pre_enforce_links" for s in raw_snaps)

    # No-op control: second activate creates no new snapshot
    snap_count = len(raw_snaps)
    act2 = client.post("/api/playsets/raw/activate")
    assert act2.status_code == 200
    assert act2.json()["link_moves"] == []
    assert len(client.get("/api/playsets/raw/snapshots").json()["snapshots"]) == snap_count

    # apply blocked when resolve_paradox_status_fn reports blocked_apply=True (does not mutate disk)
    (data / "playsets" / "blocked.json").write_text(
        json.dumps(
            {
                "slug": "blocked",
                "name": "Blocked",
                "source": "manual",
                "updated_at": "2026-01-01T00:00:00Z",
                "items": [
                    {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": True},
                    {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                ],
            }
        ),
        encoding="utf-8",
    )
    _mock_paradox_idle(monkeypatch, blocked=True)
    blk = client.post("/api/playsets/blocked/apply")
    assert blk.status_code == 409
    assert _enabled_order(client.get("/api/playsets/blocked").json()["items"]) == [
        "mod/ugc_111.mod",
        "mod/ugc_222.mod",
    ]
    assert client.get("/api/playsets/blocked/snapshots").json()["snapshots"] == []

    # apply when idle enforces, snapshots, saves, and applies
    _mock_paradox_idle(monkeypatch, blocked=False)
    app_res = client.post("/api/playsets/blocked/apply")
    assert app_res.status_code == 200
    assert len(app_res.json()["link_moves"]) == 1
    assert _enabled_order(client.get("/api/playsets/blocked").json()["items"]) == [
        "mod/ugc_222.mod",
        "mod/ugc_111.mod",
    ]
    assert any(
        s["reason"] == "pre_enforce_links"
        for s in client.get("/api/playsets/blocked/snapshots").json()["snapshots"]
    )


def test_reorder_relative_undone_by_link_and_success_with_link_moves(tmp_path: Path):
    game, user, data = _setup_env(
        tmp_path,
        extra_mods=[
            {"reg_file": "ugc_333.mod", "name": "Mod X", "remote_id": "333"},
            {"reg_file": "ugc_444.mod", "name": "Mod Y", "remote_id": "444"},
        ],
    )
    client, _ = _make_client(game, user, data)
    # Order: [X, T(222), M(111), Y] with link M -> T
    client.post(
        "/api/playsets",
        json={
            "name": "Reorder",
            "slug": "reorder",
            "activate": True,
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_333.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_444.mod", "enabled": True},
            ],
        },
    )
    assert (
        client.post(
            "/api/mod-records/links",
            json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 200
    )

    # Adjacency check: moving M after X snaps M back under T (not adjacent to X) -> undone_by_link
    dry = client.post(
        "/api/playsets/reorder/reorder-relative",
        json={
            "registry_id": "mod/ugc_111.mod",
            "relation": "after",
            "target_registry_id": "mod/ugc_333.mod",
            "dry_run": True,
        },
    )
    assert dry.status_code == 200
    assert dry.json()["undone_by_link"] is True
    assert dry.json()["undone_by_link_detail"]
    assert len(dry.json()["link_moves"]) == 1

    # dry_run=False returns 409 and saves nothing
    apply_bad = client.post(
        "/api/playsets/reorder/reorder-relative",
        json={
            "registry_id": "mod/ugc_111.mod",
            "relation": "after",
            "target_registry_id": "mod/ugc_333.mod",
            "dry_run": False,
        },
    )
    assert apply_bad.status_code == 409
    assert apply_bad.json()["detail"]["preview"]["undone_by_link"] is True

    # Success path with undone_by_link=False and non-empty link_moves:
    # Move T after Y -> requested [X, M, Y, T], enforced [X, Y, T, M] (T is immediately after Y!)
    ok = client.post(
        "/api/playsets/reorder/reorder-relative",
        json={
            "registry_id": "mod/ugc_222.mod",
            "relation": "after",
            "target_registry_id": "mod/ugc_444.mod",
            "dry_run": False,
        },
    )
    assert ok.status_code == 200
    assert ok.json()["applied"] is True
    assert ok.json()["undone_by_link"] is False
    assert len(ok.json()["link_moves"]) == 1
    assert _enabled_order(client.get("/api/playsets/reorder").json()["items"]) == [
        "mod/ugc_333.mod",
        "mod/ugc_444.mod",
        "mod/ugc_222.mod",
        "mod/ugc_111.mod",
    ]


def test_fix_dependencies_preview_and_apply_with_links(tmp_path: Path):
    game, user, data = _setup_env(
        tmp_path,
        extra_mods=[
            {
                "reg_file": "codex_patch_link.mod",
                "name": "Linked Patch",
            },
            {
                "reg_file": "ugc_333.mod",
                "name": "Mod Dep",
                "remote_id": "333",
                "deps": ["Mod A"],
            },
        ],
    )
    client, _ = _make_client(game, user, data)
    # Link patch after Mod A, and Mod A after Mod Dep (overrides Mod Dep's dependency on Mod A)
    assert (
        client.post(
            "/api/mod-records/links",
            json={"registry_id": "mod/codex_patch_link.mod", "target_registry_id": "mod/ugc_111.mod"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/mod-records/links",
            json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_333.mod"},
        ).status_code
        == 200
    )

    client.post(
        "/api/playsets",
        json={
            "name": "Fix",
            "slug": "fix",
            "activate": True,
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_333.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/codex_patch_link.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
            ],
        },
    )

    prev = client.post("/api/playsets/fix/fix-dependencies/preview", json={"strategy": "minimal"})
    assert prev.status_code == 200
    assert prev.json()["initial_late_count"] == 0
    assert prev.json()["plan_enabled_order"] == [
        "mod/ugc_333.mod",
        "mod/ugc_111.mod",
        "mod/codex_patch_link.mod",
        "mod/ugc_222.mod",
    ]
    assert prev.json()["link_warnings"] == []

    app_res = client.post("/api/playsets/fix/fix-dependencies/apply", json={"strategy": "minimal"})
    assert app_res.status_code == 200
    assert app_res.json()["link_warnings"] == []


def test_patch_deploy_and_delete_cleanup_and_reindex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    game, user, data = _setup_env(tmp_path)
    _mock_paradox_idle(monkeypatch, blocked=False)
    client, app = _make_client(game, user, data)
    state = app.state.codex

    # Create active playset [A, B]
    client.post(
        "/api/playsets",
        json={
            "name": "PatchPS",
            "slug": "patchps",
            "activate": True,
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
            ],
        },
    )

    # Create patch p1
    p_res = client.post("/api/patches", json={"name": "Patch One", "slug": "p1"})
    assert p_res.status_code == 200
    patch_reg = "mod/codex_patch_p1.mod"

    # Pre-seed link: p1 loads after A
    (data / "mod_records.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "mods": {
                    patch_reg: {
                        "load_after": [{"target": "mod/ugc_111.mod", "source": "patch"}],
                        "dismissed": [],
                        "notes": "patch note",
                    },
                    "mod/ugc_222.mod": {
                        "load_after": [{"target": patch_reg, "source": "user"}],
                        "dismissed": [],
                        "notes": "",
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    # Deploy with schema v2 -> 503 before touching disk
    saved_records = (data / "mod_records.json").read_text(encoding="utf-8")
    (data / "mod_records.json").write_text(json.dumps({"schema_version": 2, "mods": {}}), encoding="utf-8")
    bad_dep = client.post("/api/patches/p1/deploy")
    assert bad_dep.status_code == 503
    assert not (user / "mod" / "codex_patch_p1.mod").exists()

    # Restore valid links and deploy -> inserts right below A (before B)
    (data / "mod_records.json").write_text(saved_records, encoding="utf-8")
    dep = client.post("/api/patches/p1/deploy")
    assert dep.status_code == 200
    assert dep.json()["link_warnings"] == []
    assert _enabled_order(client.get("/api/playsets/patchps").json()["items"]) == [
        "mod/ugc_111.mod",
        patch_reg,
        "mod/ugc_222.mod",
    ]
    assert patch_reg in state.mod_manifests

    # DELETE with undeploy=True and schema v2 -> 200 with warning AND still reindexes!
    (data / "mod_records.json").write_text(json.dumps({"schema_version": 2, "mods": {}}), encoding="utf-8")
    del_warn = client.delete("/api/patches/p1", params={"undeploy": "true"})
    assert del_warn.status_code == 200
    assert "warning" in del_warn.json()
    assert patch_reg not in state.mod_manifests

    # Create patch p2 and test undeploy=False cleanup
    assert client.post("/api/patches", json={"name": "Patch Two", "slug": "p2"}).status_code == 200
    patch_reg2 = "mod/codex_patch_p2.mod"
    (data / "mod_records.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "mods": {
                    patch_reg2: {"load_after": [], "dismissed": [], "notes": "bye"},
                    "mod/ugc_222.mod": {
                        "load_after": [{"target": patch_reg2, "source": "user"}],
                        "dismissed": [],
                        "notes": "",
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    del_ok = client.delete("/api/patches/p2", params={"undeploy": "false"})
    assert del_ok.status_code == 200
    assert "warning" not in del_ok.json()
    recs = client.get("/api/mod-records").json()["records"]
    assert patch_reg2 not in recs
    assert "mod/ugc_222.mod" not in recs


def test_validate_whatif_and_baseline_respect_links(tmp_path: Path):
    game, user, data = _setup_env(
        tmp_path,
        extra_mods=[
            {
                "reg_file": "ugc_333.mod",
                "name": "Mod C",
                "remote_id": "333",
                "deps": ["Mod A"],
            }
        ],
    )
    client, _ = _make_client(game, user, data)
    # Order [C, A, B]; C depends on A, but link A -> C overrides that dependency
    client.post(
        "/api/playsets",
        json={
            "name": "ValPS",
            "slug": "valps",
            "activate": True,
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_333.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
            ],
        },
    )
    assert (
        client.post(
            "/api/mod-records/links",
            json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_333.mod"},
        ).status_code
        == 200
    )

    # Baseline suppresses link-overridden late_dependency
    base = client.get("/api/validate/baseline")
    assert base.status_code == 200
    assert not any(f["code"] == "late_dependency" for f in base.json()["findings"])

    # What-If enforces link and round-tripping simulated_enabled_order yields zero further shifts
    wi = client.post(
        "/api/validate/whatif",
        json={
            "reorder_moves": [{"registry_id": "mod/ugc_111.mod", "target_index": 0}],
        },
    )
    assert wi.status_code == 200
    wi_body = wi.json()
    assert len(wi_body["link_moves"]) >= 1
    sim_order = wi_body["simulated_enabled_order"]
    assert sim_order.index("mod/ugc_111.mod") > sim_order.index("mod/ugc_333.mod")

    saved = client.put(
        "/api/playsets/valps",
        json={
            "items": [{"type": "mod", "registry_id": rid, "enabled": True} for rid in sim_order],
        },
    )
    assert saved.status_code == 200
    assert saved.json()["link_moves"] == []


def test_get_mod_suggestions_buckets_malformed_cache_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    game, user, data = _setup_env(
        tmp_path,
        extra_mods=[
            {"reg_file": "ugc_333.mod", "name": "Mod Charlie", "remote_id": "333"},
        ],
    )
    client, app = _make_client(game, user, data)
    state = app.state.codex

    # Create a playset so we can assert suggestions never mutate any playset
    ps_res = client.post(
        "/api/playsets",
        json={
            "name": "SuggPS",
            "slug": "suggps",
            "activate": True,
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_333.mod", "enabled": True},
            ],
        },
    )
    assert ps_res.status_code == 200
    ps_before = client.get("/api/playsets/suggps").json()

    # Empty Steam cache -> 200, empty mods, 0 total_suggestions
    empty_res = client.get("/api/mod-records/suggestions")
    assert empty_res.status_code == 200
    assert empty_res.json() == {"mods": {}, "total_suggestions": 0, "warnings": []}

    # Seed existing link B -> A so a Steam suggestion A -> B becomes a conflict
    assert (
        client.post(
            "/api/mod-records/links",
            json={"registry_id": "mod/ugc_222.mod", "target_registry_id": "mod/ugc_111.mod"},
        ).status_code
        == 200
    )

    # Refresh snapshot after link creation (which may reorder playset)
    ps_after_link = client.get("/api/playsets/suggps").json()
    assert ps_after_link["items"] != ps_before["items"] or ps_after_link["updated_at"] >= ps_before["updated_at"]

    # Seed Steam cache:
    # - 111: malformed non-mapping entry ("corrupt") must not 500
    # - 222: suggests Mod Charlie loads after Mod B (actionable), plus general advice
    # - 333: suggests Mod A loads after Mod B (conflicts with existing B -> A)
    state.steam_client._save_cache(
        {
            "items": {
                "111": "corrupt",
                "222": {
                    "title": "Mod B",
                    "description": (
                        "Load Mod Charlie below this mod. Place last in the load order."
                    ),
                },
                "333": {
                    "title": "Mod Charlie",
                    "description": (
                        "[h1]Load Order[/h1]\n[olist]\n"
                        "[*] https://steamcommunity.com/sharedfiles/filedetails/?id=222 \n"
                        "[*] https://steamcommunity.com/sharedfiles/filedetails/?id=111 \n"
                        "[/olist]"
                    ),
                },
            }
        }
    )

    res = client.get("/api/mod-records/suggestions")
    assert res.status_code == 200
    body = res.json()
    assert body["warnings"] == []

    # Actionable suggestion on Mod Charlie (from 222's description)
    charlie = body["mods"]["mod/ugc_333.mod"]
    assert charlie["registry_id"] == "mod/ugc_333.mod"
    assert charlie["suggestion_count"] == 1
    assert len(charlie["suggestions"]) == 1
    assert charlie["suggestions"][0]["target_registry_id"] == "mod/ugc_222.mod"
    assert charlie["suggestions"][0]["source_mod_id"] == "mod/ugc_222.mod"
    assert charlie["conflicts"] == []

    # Conflict on Mod A (from 333's olist: A after B conflicts with B after A)
    mod_a = body["mods"]["mod/ugc_111.mod"]
    assert mod_a["suggestion_count"] == 0
    assert mod_a["suggestions"] == []
    assert len(mod_a["conflicts"]) == 1
    assert mod_a["conflicts"][0]["target_registry_id"] == "mod/ugc_222.mod"
    assert mod_a["conflicts"][0]["conflict_cycle"]

    # Advice-only bundle on Mod B has suggestion_count == 0
    mod_b = body["mods"]["mod/ugc_222.mod"]
    assert mod_b["suggestion_count"] == 0
    assert len(mod_b["advice"]) == 1

    # total_suggestions counts only actionable suggestions
    assert body["total_suggestions"] == 1

    # Playset unchanged by GET /api/mod-records/suggestions
    ps_after_get = client.get("/api/playsets/suggps").json()
    assert ps_after_get["items"] == ps_after_link["items"]
    assert ps_after_get["updated_at"] == ps_after_link["updated_at"]

    # Schema v2 -> 503
    records_path = data / "mod_records.json"
    saved_records = records_path.read_text(encoding="utf-8")
    records_path.write_text(json.dumps({"schema_version": 2, "mods": {}}), encoding="utf-8")
    assert client.get("/api/mod-records/suggestions").status_code == 503
    records_path.write_text(saved_records, encoding="utf-8")

    # Unavailable store -> 503
    def _boom():
        raise ModRecordsUnavailableError("locked")

    monkeypatch.setattr(state.record_store, "load", _boom)
    assert client.get("/api/mod-records/suggestions").status_code == 503


def test_post_link_source_quote_and_dismiss_clearing(tmp_path: Path):
    game, user, data = _setup_env(tmp_path)
    client, _ = _make_client(game, user, data)

    # Omitting source/quote defaults to user / ""
    r1 = client.post(
        "/api/mod-records/links",
        json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
    )
    assert r1.status_code == 200
    lnk1 = r1.json()["records"]["mod/ugc_111.mod"]["load_after"][0]
    assert lnk1["source"] == "user"
    assert lnk1["quote"] == ""

    # Remove link, then dismiss target
    assert (
        client.delete(
            "/api/mod-records/links",
            params={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/mod-records/suggestions/dismiss",
            json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 200
    )
    raw_after_dismiss = json.loads((data / "mod_records.json").read_text(encoding="utf-8"))
    assert "mod/ugc_222.mod" in raw_after_dismiss["mods"]["mod/ugc_111.mod"]["dismissed"]

    # quote > MAX_QUOTE_LENGTH -> 400
    too_long = client.post(
        "/api/mod-records/links",
        json={
            "registry_id": "mod/ugc_111.mod",
            "target_registry_id": "mod/ugc_222.mod",
            "source": "steam",
            "quote": "q" * (MAX_QUOTE_LENGTH + 1),
        },
    )
    assert too_long.status_code == 400

    # source="steam" with exact MAX_QUOTE_LENGTH succeeds, persists both, and clears dismissed
    exact_quote = "x" * MAX_QUOTE_LENGTH
    r2 = client.post(
        "/api/mod-records/links",
        json={
            "registry_id": "mod/ugc_111.mod",
            "target_registry_id": "mod/ugc_222.mod",
            "source": "steam",
            "quote": exact_quote,
        },
    )
    assert r2.status_code == 200
    lnk2 = r2.json()["records"]["mod/ugc_111.mod"]["load_after"][0]
    assert lnk2["source"] == "steam"
    assert lnk2["quote"] == exact_quote
    raw_after_accept = json.loads((data / "mod_records.json").read_text(encoding="utf-8"))
    assert "mod/ugc_222.mod" not in raw_after_accept["mods"]["mod/ugc_111.mod"]["dismissed"]


def test_dismiss_suggestion_suppression_validation_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    game, user, data = _setup_env(tmp_path)
    client, app = _make_client(game, user, data)
    state = app.state.codex

    # Active playset to verify dismiss never mutates any playset
    client.post(
        "/api/playsets",
        json={
            "name": "DismissPS",
            "slug": "dismissps",
            "activate": True,
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
            ],
        },
    )
    ps_before = client.get("/api/playsets/dismissps").json()

    state.steam_client._save_cache(
        {
            "items": {
                "111": {
                    "title": "Mod A",
                    "description": (
                        "Load this mod after https://steamcommunity.com/sharedfiles/filedetails/?id=222"
                    ),
                }
            }
        }
    )

    before = client.get("/api/mod-records/suggestions").json()
    assert before["total_suggestions"] == 1

    # Validation errors -> 400
    for bad_mod, bad_target in [
        ("", "mod/ugc_222.mod"),
        ("mod/ugc_111.mod", ""),
        ("mod/ugc_111.mod", "mod/ugc_111.mod"),
        ("vanilla", "mod/ugc_222.mod"),
        ("mod/ugc_111.mod", "vanilla"),
    ]:
        res_bad = client.post(
            "/api/mod-records/suggestions/dismiss",
            json={"registry_id": bad_mod, "target_registry_id": bad_target},
        )
        assert res_bad.status_code == 400

    # Unknown IDs -> 404
    assert (
        client.post(
            "/api/mod-records/suggestions/dismiss",
            json={"registry_id": "mod/unknown.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/mod-records/suggestions/dismiss",
            json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/unknown.mod"},
        ).status_code
        == 404
    )

    # Read-only -> 403
    state.record_store.read_only = True
    assert (
        client.post(
            "/api/mod-records/suggestions/dismiss",
            json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 403
    )
    state.record_store.read_only = False

    # Valid dismiss returns {"records", "warnings"} (no inline suggestions) and suppresses GET
    ok = client.post(
        "/api/mod-records/suggestions/dismiss",
        json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
    )
    assert ok.status_code == 200
    assert set(ok.json().keys()) == {"records", "warnings"}
    after = client.get("/api/mod-records/suggestions").json()
    assert after["total_suggestions"] == 0
    assert after["mods"] == {}

    # Playset unchanged
    ps_after = client.get("/api/playsets/dismissps").json()
    assert ps_after["items"] == ps_before["items"]
    assert ps_after["updated_at"] == ps_before["updated_at"]

    # 200-cap overflow -> 400
    cap_path = data / "mod_records.json"
    cap_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "mods": {
                    "mod/ugc_111.mod": {
                        "load_after": [],
                        "dismissed": [f"mod/dummy_{i}.mod" for i in range(MAX_LINKS_PER_MOD)],
                        "notes": "",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    assert (
        client.post(
            "/api/mod-records/suggestions/dismiss",
            json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 400
    )

    # Schema v2 -> 503
    cap_path.write_text(json.dumps({"schema_version": 2, "mods": {}}), encoding="utf-8")
    assert (
        client.post(
            "/api/mod-records/suggestions/dismiss",
            json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 503
    )

    # Unavailable store -> 503
    def _unavail(*args, **kwargs):
        raise ModRecordsUnavailableError("busy")

    monkeypatch.setattr(state.record_store, "dismiss_suggestion", _unavail)
    assert (
        client.post(
            "/api/mod-records/suggestions/dismiss",
            json={"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"},
        ).status_code
        == 503
    )


def test_reorder_relative_undone_by_link_relative_order_and_revert(tmp_path: Path):
    game, user, data = _setup_env(
        tmp_path,
        extra_mods=[
            {"reg_file": "ugc_333.mod", "name": "Mod P", "remote_id": "333"},
            {"reg_file": "ugc_444.mod", "name": "Mod Z", "remote_id": "444"},
        ],
    )
    client, _ = _make_client(game, user, data)
    M = "mod/ugc_111.mod"
    T = "mod/ugc_222.mod"
    P = "mod/ugc_333.mod"
    Z = "mod/ugc_444.mod"

    # Case 1 & 2: [M, P, Z, T] with P -> M
    client.post(
        "/api/playsets",
        json={
            "name": "RelOrder",
            "slug": "relorder",
            "activate": True,
            "items": [
                {"type": "mod", "registry_id": M, "enabled": True},
                {"type": "mod", "registry_id": P, "enabled": True},
                {"type": "mod", "registry_id": Z, "enabled": True},
                {"type": "mod", "registry_id": T, "enabled": True},
            ],
        },
    )
    assert (
        client.post(
            "/api/mod-records/links",
            json={"registry_id": P, "target_registry_id": M},
        ).status_code
        == 200
    )

    # Moving M before T yields [P, Z, M, T]; enforcing P -> M moves P below M -> [Z, M, P, T].
    # M (index 1) < T (index 3) and != orig [M, P, Z, T] -> undone_by_link: False, HTTP 200.
    ok_non_adj = client.post(
        "/api/playsets/relorder/reorder-relative",
        json={"registry_id": M, "relation": "before", "target_registry_id": T, "dry_run": False},
    )
    assert ok_non_adj.status_code == 200
    assert ok_non_adj.json()["undone_by_link"] is False
    assert _enabled_order(client.get("/api/playsets/relorder").json()["items"]) == [Z, M, P, T]

    # Reset to [M, P, Z, T] and test moving M before Z -> reverted to original -> 409
    assert (
        client.put(
            "/api/playsets/relorder",
            json={"items": [{"type": "mod", "registry_id": r, "enabled": True} for r in (M, P, Z, T)]},
        ).status_code
        == 200
    )
    revert_res = client.post(
        "/api/playsets/relorder/reorder-relative",
        json={"registry_id": M, "relation": "before", "target_registry_id": Z, "dry_run": False},
    )
    assert revert_res.status_code == 409
    assert revert_res.json()["detail"]["preview"]["undone_by_link"] is True

    # Case 3: Direct order_violated (before): [T, A, M, B] with M -> T, move M before T
    # Enforced order != orig and moved_pos (1) > target_pos (0) -> 409, nothing saved
    assert (
        client.delete(
            "/api/mod-records/links",
            params={"registry_id": P, "target_registry_id": M},
        ).status_code
        == 200
    )
    A, B = P, Z
    assert (
        client.put(
            "/api/playsets/relorder",
            json={"items": [{"type": "mod", "registry_id": r, "enabled": True} for r in (T, A, M, B)]},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/mod-records/links",
            json={"registry_id": M, "target_registry_id": T},
        ).status_code
        == 200
    )
    viol_before = client.post(
        "/api/playsets/relorder/reorder-relative",
        json={"registry_id": M, "relation": "before", "target_registry_id": T, "dry_run": False},
    )
    assert viol_before.status_code == 409
    assert viol_before.json()["detail"]["preview"]["undone_by_link"] is True
    assert _enabled_order(client.get("/api/playsets/relorder").json()["items"]) == [T, A, M, B]

    # Case 4: Direct order_violated (after): [X, A, Q, B] with Q -> X, move X after Q
    # Enforced order != orig and moved_pos (1) < target_pos (2) -> 409, nothing saved
    client.delete("/api/mod-records/links", params={"registry_id": M, "target_registry_id": T})
    X, Q = T, M
    client.put(
        "/api/playsets/relorder",
        json={"items": [{"type": "mod", "registry_id": r, "enabled": True} for r in (X, A, Q, B)]},
    )
    assert (
        client.post(
            "/api/mod-records/links",
            json={"registry_id": Q, "target_registry_id": X},
        ).status_code
        == 200
    )
    viol_after = client.post(
        "/api/playsets/relorder/reorder-relative",
        json={"registry_id": X, "relation": "after", "target_registry_id": Q, "dry_run": False},
    )
    assert viol_after.status_code == 409
    assert viol_after.json()["detail"]["preview"]["undone_by_link"] is True
    assert _enabled_order(client.get("/api/playsets/relorder").json()["items"]) == [X, A, Q, B]


def test_suggestions_are_computed_once_until_an_input_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _mock_paradox_idle(monkeypatch)
    client, app = _make_client(*_setup_env(tmp_path))
    state = app.state.codex
    from stellaris_codex.api.routers import mod_records as router

    calls: list[int] = []
    extract = router.extract_steam_suggestions
    monkeypatch.setattr(
        router, "extract_steam_suggestions", lambda *a: calls.append(1) or extract(*a)
    )

    def total() -> int:
        return client.get("/api/mod-records/suggestions").json()["total_suggestions"]

    assert (total(), total(), len(calls)) == (0, 0, 1)
    state.steam_client._save_cache({"items": {"222": {"description": "Load Mod A below this mod."}}})
    assert (total(), total(), len(calls)) == (1, 1, 2)

    state._refresh_descriptors()
    assert (total(), len(calls)) == (1, 3)

    pair = {"registry_id": "mod/ugc_111.mod", "target_registry_id": "mod/ugc_222.mod"}
    assert client.post("/api/mod-records/suggestions/dismiss", json=pair).status_code == 200
    assert (total(), total(), len(calls)) == (0, 0, 4)


def test_whatif_shares_the_digest_cache(tmp_path: Path):
    game, user, data = _setup_env(tmp_path)
    for mod_dir in ("ugc_111", "ugc_222"):
        texture = tmp_path / "ws" / mod_dir / "gfx" / "x.dds"
        texture.parent.mkdir(parents=True)
        texture.write_text(mod_dir, encoding="utf-8")
    client, app = _make_client(game, user, data)
    digests = app.state.codex._digest_cache
    before = dict(digests)
    assert len(before) == 2
    digests.clear()
    assert client.post("/api/validate/whatif", json={}).status_code == 200
    assert digests == before


def test_mod_records_and_playsets_exclude_truncated_and_duplicate_ok():
    from stellaris_codex.api.routers.mod_records import _count_pair_conflicts
    from stellaris_codex.api.routers.playsets import _conflict_winner_and_participants
    from stellaris_codex.index.cache import LayerManifest
    from stellaris_codex.index.resolver import WorldIndex
    from stellaris_codex.index.vfs import VfsLayerInput
    from stellaris_codex.model.types import ConflictRecord, ProvenanceEntry

    def _layer(idx: int, rid: str, name: str) -> VfsLayerInput:
        return VfsLayerInput(idx, rid, name, None, None, (), LayerManifest(rid, "dir"))

    c_dup = ConflictRecord(
        conflict_id="c_dup",
        tier="object",
        scope="duplicate_ok",
        rule="FIOS_TRUNCATE",
        category="common/solar_system_initializers",
        key="sys_3",
        resolution_reason="dup",
        identical=False,
        winner_layer=2,
        losing_layers=(),
        timeline=[
            ProvenanceEntry(
                layer_index=1,
                mod_name="Mod A",
                registry_id="mod/a.mod",
                relpath="common/solar_system_initializers/01_a.txt",
                start_line=2,
                end_line=2,
                status="truncated",
            ),
            ProvenanceEntry(
                layer_index=2,
                mod_name="Mod B",
                registry_id="mod/b.mod",
                relpath="common/solar_system_initializers/02_b.txt",
                start_line=1,
                end_line=1,
                status="winner",
            ),
        ],
    )
    c_mod = ConflictRecord(
        conflict_id="c_mod",
        tier="object",
        scope="mod_conflict",
        rule="FIOS_TRUNCATE",
        category="common/solar_system_initializers",
        key="sys_1",
        resolution_reason="mod",
        identical=False,
        winner_layer=1,
        losing_layers=(2,),
        timeline=[
            ProvenanceEntry(
                layer_index=1,
                mod_name="Mod A",
                registry_id="mod/a.mod",
                relpath="common/solar_system_initializers/00_a.txt",
                start_line=1,
                end_line=1,
                status="winner",
            ),
            ProvenanceEntry(
                layer_index=2,
                mod_name="Mod B",
                registry_id="mod/b.mod",
                relpath="common/solar_system_initializers/01_b.txt",
                start_line=1,
                end_line=1,
                status="overridden",
            ),
            ProvenanceEntry(
                layer_index=3,
                mod_name="Mod C",
                registry_id="mod/c.mod",
                relpath="common/solar_system_initializers/02_c.txt",
                start_line=2,
                end_line=2,
                status="truncated",
            ),
        ],
    )
    wi = WorldIndex(
        layers=[
            _layer(0, "vanilla", "Vanilla"),
            _layer(1, "mod/a.mod", "Mod A"),
            _layer(2, "mod/b.mod", "Mod B"),
            _layer(3, "mod/c.mod", "Mod C"),
        ],
        active_files={},
        conflicts=[c_dup, c_mod],
        object_count=5,
    )
    assert _count_pair_conflicts(wi, "mod/a.mod", "mod/b.mod") == (True, 1, 1, 0, 0)
    assert _count_pair_conflicts(wi, "mod/a.mod", "mod/c.mod") == (True, 0, 0, 0, 0)

    win_reg, participants = _conflict_winner_and_participants(
        c_mod, {1: "mod/a.mod", 2: "mod/b.mod", 3: "mod/c.mod"}
    )
    assert win_reg == "mod/a.mod"
    assert participants == {"mod/a.mod", "mod/b.mod"}
