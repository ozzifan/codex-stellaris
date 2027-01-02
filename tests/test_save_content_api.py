from __future__ import annotations

import json
import os
import threading
import zipfile
from dataclasses import replace
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from stellaris_codex.api.app import create_app
from stellaris_codex.api import state as state_mod
from stellaris_codex.api.routers import saves as saves_router_mod
from stellaris_codex.env import discover_paths
from stellaris_codex.playsets import save_content as save_content_mod
from stellaris_codex.playsets.save_content import SAVE_CONTENT_CAVEAT, SaveTokenCache
from stellaris_codex.playsets.saves import CampaignRecord, CampaignRecordsData


def _write_sav(
    user_dir: Path,
    campaign_dir: str,
    save_filename: str,
    *,
    empire_name: str,
    in_game_date: str = "2205.01.01",
    version: str = "Corona Borealis v4.6.2",
    mod_names: list[str] | tuple[str, ...] = (),
    gamestate: str | bytes | None = "dummy=yes\n",
    include_meta: bool = True,
    mtime: float = 1000.0,
) -> Path:
    sav_path = user_dir / "save games" / campaign_dir / save_filename
    sav_path.parent.mkdir(parents=True, exist_ok=True)
    mods_block = "\n".join(f'\t"{name}"' for name in mod_names)
    meta = (
        f'version="{version}"\n'
        f'date="{in_game_date}"\n'
        f'name="{empire_name}"\n'
        f'mods={{\n{mods_block}\n}}\n'
    )
    with zipfile.ZipFile(sav_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if include_meta:
            zf.writestr("meta", meta)
        if gamestate is not None:
            zf.writestr("gamestate", gamestate)
    os.utime(sav_path, (mtime, mtime))
    return sav_path


def _write_mod(
    tmp_path: Path,
    user_dir: Path,
    mod_filename: str,
    name: str,
    files: dict[str, str],
    *,
    remote_file_id: str | None = None,
) -> str:
    stem = mod_filename.removesuffix(".mod")
    mod_root = tmp_path / "mods" / stem
    for relpath, content in files.items():
        target = mod_root / relpath
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    lines = [
        f'name="{name}"',
        f'path="{mod_root.as_posix()}"',
        'supported_version="v4.6.*"',
    ]
    if remote_file_id is not None:
        lines.append(f'remote_file_id="{remote_file_id}"')
    (user_dir / "mod" / mod_filename).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f"mod/{mod_filename}"


def _setup_workspace(tmp_path: Path) -> tuple[Path, Path, Path]:
    game = tmp_path / "game"
    user = tmp_path / "user"
    data = tmp_path / "data"

    (game / "common" / "buildings").mkdir(parents=True)
    (game / "common" / "governments" / "civics").mkdir(parents=True)
    (game / "launcher-settings.json").write_text(
        json.dumps({"version": "4.6.2", "rawVersion": "v4.6.2", "modsCompatibilityVersion": "4.6"}),
        encoding="utf-8",
    )
    (game / "common" / "buildings" / "00_vanilla.txt").write_text(
        "building_vanilla = { cost = 100 }\n", encoding="utf-8"
    )
    (game / "common" / "governments" / "civics" / "00_vanilla_civics.txt").write_text(
        "civic_vanilla = { potential = {} }\n", encoding="utf-8"
    )
    # DLC civic under <game_dir>/dlc/<pack>/common/governments/civics/
    dlc_civics = game / "dlc" / "dlc01_utopia" / "common" / "governments" / "civics"
    dlc_civics.mkdir(parents=True)
    (dlc_civics / "00_dlc_civics.txt").write_text(
        "civic_dlc_only = { potential = {} }\n", encoding="utf-8"
    )

    (user / "mod").mkdir(parents=True)
    reg_a = _write_mod(
        tmp_path,
        user,
        "ugc_111111111.mod",
        "Mod Alpha",
        {
            "common/buildings/00_alpha.txt": (
                "building_alpha = { cost = 200 }\n"
                "building_shared = { cost = 150 }\n"
                "building_unused = { cost = 300 }\n"
            ),
            "common/governments/civics/00_alpha_civics.txt": (
                "civic_dlc_only = { potential = {} }\n"
            ),
            "common/ship_sizes/00_alpha_ships.txt": (
                "ship_alpha = { max_speed = 120 }\n"
            ),
        },
        remote_file_id="111111111",
    )
    reg_b = _write_mod(
        tmp_path,
        user,
        "ugc_222222222.mod",
        "Mod Beta",
        {
            "common/buildings/00_beta.txt": (
                "building_shared = { cost = 160 }\n"
                "building_beta = { cost = 250 }\n"
            ),
        },
        remote_file_id="222222222",
    )
    reg_patch = _write_mod(
        tmp_path,
        user,
        "codex_patch_demo.mod",
        "Codex Patch Demo",
        {
            "common/buildings/zz_codex_patch.txt": (
                "building_alpha = { cost = 210 }\n"
                "building_shared = { cost = 175 }\n"
            ),
        },
    )
    _write_mod(
        tmp_path,
        user,
        "ugc_333333333.mod",
        "Mod Disabled",
        {
            "common/buildings/00_disabled.txt": "building_disabled = { cost = 400 }\n",
        },
        remote_file_id="333333333",
    )

    (user / "dlc_load.json").write_text(
        json.dumps(
            {
                "disabled_dlcs": [],
                "enabled_mods": [reg_a, reg_b, reg_patch],
            }
        ),
        encoding="utf-8",
    )
    return game, user, data


def _make_client(game: Path, user: Path, data: Path) -> tuple[TestClient, Any]:
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    return client, app.state.codex


def test_content_usage_default_linked_save_and_cache_reuse(tmp_path: Path) -> None:
    game, user, data = _setup_workspace(tmp_path)
    client, state = _make_client(game, user, data)

    active_slug = state.active_slug
    assert active_slug is not None
    state.campaign_store.save(
        CampaignRecordsData(
            campaigns={
                "linked_camp": CampaignRecord(
                    playset_slug=active_slug,
                    campaign_playset_slug=None,
                    applied_at=900.0,
                    recorded_at=900.0,
                    enabled_mod_ids=[
                        "mod/ugc_111111111.mod",
                        "mod/ugc_222222222.mod",
                        "mod/codex_patch_demo.mod",
                    ],
                    mod_names={
                        "mod/ugc_111111111.mod": "Mod Alpha",
                        "mod/ugc_222222222.mod": "Mod Beta",
                        "mod/codex_patch_demo.mod": "Codex Patch Demo",
                    },
                )
            }
        )
    )

    _write_sav(
        user,
        "linked_camp",
        "linked.sav",
        empire_name="Linked Empire",
        mod_names=["Mod Alpha", "Mod Beta", "Codex Patch Demo"],
        gamestate='planet={ building="building_alpha" }\n',
        mtime=1000.0,
    )
    _write_sav(
        user,
        "newer_other",
        "other.sav",
        empire_name="Other Empire",
        mod_names=["Mod Disabled"],
        gamestate='planet={ building="building_disabled" }\n',
        mtime=2000.0,
    )

    resp1 = client.get("/api/saves/content-usage")
    assert resp1.status_code == 200
    body1 = resp1.json()
    assert body1["selection_reason"] == "linked_campaign"
    assert body1["selected_save"]["campaign_dir"] == "linked_camp"
    assert body1["selected_save"]["save_filename"] == "linked.sav"
    assert body1["selected_save"]["linked_to_playset"] is True
    assert body1["cache_hit"] is False
    assert body1["token_count"] > 0
    assert body1["caveat"] == SAVE_CONTENT_CAVEAT

    # Reorder/disable a mod in active playset; same save still hits token cache.
    ps = state.get_active_playset()
    assert ps is not None
    updated_items = [
        {"type": it.type, "registry_id": it.registry_id, "enabled": it.registry_id != "mod/ugc_222222222.mod"}
        for it in reversed(ps.items)
    ]
    put_resp = client.put(f"/api/playsets/{active_slug}", json={"items": updated_items})
    assert put_resp.status_code == 200

    resp2 = client.get(
        "/api/saves/content-usage",
        params={"campaign_dir": "linked_camp", "save_filename": "linked.sav"},
    )
    assert resp2.status_code == 200
    body2 = resp2.json()
    assert body2["cache_hit"] is True
    assert body2["selected_save"]["campaign_dir"] == "linked_camp"
    mod_ids = {m["registry_id"] for m in body2["mods"]}
    assert mod_ids == {"mod/ugc_111111111.mod"}


def test_content_usage_nested_payload_dlc_exclusion_and_single_dlc_scan(
    tmp_path: Path, monkeypatch
) -> None:
    game, user, data = _setup_workspace(tmp_path)
    client, _state = _make_client(game, user, data)

    dlc_calls: list[Path | None] = []
    orig_collect = save_content_mod.collect_dlc_vanilla_ids

    def spy_collect(game_dir: Path | None):
        dlc_calls.append(game_dir)
        return orig_collect(game_dir)

    monkeypatch.setattr(state_mod, "collect_dlc_vanilla_ids", spy_collect)

    _write_sav(
        user,
        "camp_one",
        "save_1.sav",
        empire_name="United Systems",
        mod_names=["Mod Alpha", "Mod Beta", "Codex Patch Demo"],
        gamestate=(
            'planet={ b="building_alpha" b2="building_shared" b3="building_beta" }\n'
            'government={ civic="civic_dlc_only" }\n'
            'ship={ design_size="ship_alpha" }\n'
        ),
        mtime=1500.0,
    )

    resp_all = client.get("/api/saves/content-usage")
    assert resp_all.status_code == 200
    all_json = resp_all.json()

    mods_by_id = {m["registry_id"]: m for m in all_json["mods"]}
    assert set(mods_by_id) == {"mod/ugc_111111111.mod", "mod/ugc_222222222.mod"}
    alpha = mods_by_id["mod/ugc_111111111.mod"]
    assert alpha["primary_match_count"] == 1
    assert alpha["shared_match_count"] == 1
    assert alpha["ship_design_match_count"] == 1
    assert alpha["checked_id_count"] == 4
    assert alpha["primary_categories"] == [
        {
            "category": "common/buildings",
            "label": "Buildings",
            "matches": [
                {
                    "id": "building_alpha",
                    "also_defined_by": [],
                    "also_in_patches": ["Codex Patch Demo"],
                }
            ],
        }
    ]
    assert alpha["shared_categories"] == [
        {
            "category": "common/buildings",
            "label": "Buildings",
            "matches": [
                {
                    "id": "building_shared",
                    "also_defined_by": ["Mod Beta"],
                    "also_in_patches": ["Codex Patch Demo"],
                }
            ],
        }
    ]
    assert alpha["ship_design_categories"] == [
        {
            "category": "common/ship_sizes",
            "label": "Ship Sizes",
            "matches": [
                {
                    "id": "ship_alpha",
                    "also_defined_by": [],
                    "also_in_patches": [],
                }
            ],
        }
    ]

    resp_single = client.get(
        "/api/saves/content-usage",
        params={"registry_id": "mod/ugc_111111111.mod"},
    )
    assert resp_single.status_code == 200
    single_json = resp_single.json()
    assert single_json["cache_hit"] is True
    assert single_json["mods"] == [alpha]
    assert len(dlc_calls) == 1


def test_content_usage_explicit_save_and_unmatched_registry_id_warning(tmp_path: Path) -> None:
    game, user, data = _setup_workspace(tmp_path)
    client, state = _make_client(game, user, data)

    active_slug = state.active_slug
    assert active_slug is not None
    state.campaign_store.save(
        CampaignRecordsData(
            campaigns={
                "linked_camp": CampaignRecord(
                    playset_slug=active_slug,
                    campaign_playset_slug=None,
                    applied_at=900.0,
                    recorded_at=900.0,
                    enabled_mod_ids=[
                        "mod/ugc_111111111.mod",
                        "mod/ugc_222222222.mod",
                        "mod/codex_patch_demo.mod",
                    ],
                    mod_names={
                        "mod/ugc_111111111.mod": "Mod Alpha",
                        "mod/ugc_222222222.mod": "Mod Beta",
                        "mod/codex_patch_demo.mod": "Codex Patch Demo",
                    },
                )
            }
        )
    )

    _write_sav(
        user,
        "linked_camp",
        "linked.sav",
        empire_name="Linked Empire",
        mod_names=["Mod Alpha", "Mod Beta", "Codex Patch Demo"],
        gamestate='planet={ b="building_alpha" }\n',
        mtime=1000.0,
    )
    _write_sav(
        user,
        "unlinked_camp",
        "explicit.sav",
        empire_name="Explicit Empire",
        in_game_date="2250.06.15",
        version="Corona Borealis v4.6.1",
        mod_names=["Mod Alpha", "Mod Disabled"],
        gamestate='planet={ b="building_beta" }\n',
        mtime=2000.0,
    )

    resp = client.get(
        "/api/saves/content-usage",
        params={"campaign_dir": "unlinked_camp", "save_filename": "explicit.sav"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["selection_reason"] == "explicit"
    assert body["selected_save"] == {
        "campaign_dir": "unlinked_camp",
        "save_filename": "explicit.sav",
        "empire_name": "Explicit Empire",
        "in_game_date": "2250.06.15",
        "game_version": "Corona Borealis v4.6.1",
        "mtime_epoch": body["selected_save"]["mtime_epoch"],
        "linked_to_playset": False,
    }
    linked_flags = {
        (s["campaign_dir"], s["save_filename"]): s["linked_to_playset"]
        for s in body["available_saves"]
    }
    assert linked_flags == {
        ("linked_camp", "linked.sav"): True,
        ("unlinked_camp", "explicit.sav"): False,
    }

    for bad_rid in ("mod/nonexistent.mod", "mod/ugc_333333333.mod", "mod/codex_patch_demo.mod"):
        r = client.get("/api/saves/content-usage", params={"registry_id": bad_rid})
        assert r.status_code == 200
        d = r.json()
        assert d["mods"] == []
        assert d["caveat"] == SAVE_CONTENT_CAVEAT
        assert any("not enabled" in w.lower() and "non-patch" in w.lower() for w in d["warnings"])


def test_content_usage_disabled_save_mods_warning(tmp_path: Path) -> None:
    game, user, data = _setup_workspace(tmp_path)
    client, _state = _make_client(game, user, data)

    _write_sav(
        user,
        "camp_disabled",
        "save.sav",
        empire_name="Disabled Test",
        mod_names=["Mod Alpha", "Mod Disabled", "Some Missing Mod"],
        gamestate='planet={ b="building_alpha" }\n',
        mtime=1500.0,
    )

    resp = client.get("/api/saves/content-usage")
    assert resp.status_code == 200
    body = resp.json()
    assert any("2" in w and "not enabled" in w.lower() for w in body["warnings"])


def test_content_usage_no_saves_and_unset_user_dir(tmp_path: Path) -> None:
    game, user, data = _setup_workspace(tmp_path)
    client, state = _make_client(game, user, data)

    resp_empty = client.get("/api/saves/content-usage")
    assert resp_empty.status_code == 200
    body_empty = resp_empty.json()
    assert body_empty["selected_save"] is None
    assert body_empty["selection_reason"] == "none"
    assert body_empty["available_saves"] == []
    assert body_empty["mods"] == []
    assert body_empty["caveat"] == SAVE_CONTENT_CAVEAT

    state.paths = replace(state.paths, user_dir=None)
    resp_none = client.get("/api/saves/content-usage")
    assert resp_none.status_code == 200
    body_none = resp_none.json()
    assert body_none["selected_save"] is None
    assert body_none["selection_reason"] == "none"
    assert body_none["available_saves"] == []
    assert body_none["mods"] == []
    assert body_none["caveat"] == SAVE_CONTENT_CAVEAT
    assert len(body_none["warnings"]) >= 1


def test_content_usage_error_codes(tmp_path: Path, monkeypatch) -> None:
    game, user, data = _setup_workspace(tmp_path)
    client, state = _make_client(game, user, data)

    # Lone parameters -> 400
    assert client.get("/api/saves/content-usage", params={"campaign_dir": "c1"}).status_code == 400
    assert client.get("/api/saves/content-usage", params={"save_filename": "a.sav"}).status_code == 400

    # Path traversal with both parameters -> 400
    assert (
        client.get(
            "/api/saves/content-usage",
            params={"campaign_dir": "../x", "save_filename": "a.sav"},
        ).status_code
        == 400
    )

    # Missing save -> 404
    assert (
        client.get(
            "/api/saves/content-usage",
            params={"campaign_dir": "missing_camp", "save_filename": "missing.sav"},
        ).status_code
        == 404
    )

    # Deleted mid-request after is_file() check -> 404
    deleted_sav = _write_sav(
        user,
        "deleted_camp",
        "gone.sav",
        empire_name="Gone",
        gamestate='planet={ b="building_alpha" }\n',
    )
    orig_read_meta = saves_router_mod.read_save_meta

    def delete_then_none(sav_path: Path, cdir: str, sname: str):
        if sav_path == deleted_sav and sav_path.exists():
            sav_path.unlink()
            return None, "missing"
        return orig_read_meta(sav_path, cdir, sname)

    monkeypatch.setattr(saves_router_mod, "read_save_meta", delete_then_none)
    assert (
        client.get(
            "/api/saves/content-usage",
            params={"campaign_dir": "deleted_camp", "save_filename": "gone.sav"},
        ).status_code
        == 404
    )
    monkeypatch.setattr(saves_router_mod, "read_save_meta", orig_read_meta)

    # Corrupt zip -> 422
    corrupt_path = user / "save games" / "bad_zip" / "corrupt.sav"
    corrupt_path.parent.mkdir(parents=True, exist_ok=True)
    corrupt_path.write_bytes(b"not-a-zip")
    assert (
        client.get(
            "/api/saves/content-usage",
            params={"campaign_dir": "bad_zip", "save_filename": "corrupt.sav"},
        ).status_code
        == 422
    )
    assert len(state.save_token_cache) == 0

    # Missing gamestate -> 422
    _write_sav(
        user,
        "no_gs",
        "missing_gs.sav",
        empire_name="No GS",
        gamestate=None,
    )
    assert (
        client.get(
            "/api/saves/content-usage",
            params={"campaign_dir": "no_gs", "save_filename": "missing_gs.sav"},
        ).status_code
        == 422
    )
    assert len(state.save_token_cache) == 0

    # Empty gamestate -> 422
    _write_sav(
        user,
        "empty_gs",
        "empty_gs.sav",
        empire_name="Empty GS",
        gamestate=b"",
    )
    assert (
        client.get(
            "/api/saves/content-usage",
            params={"campaign_dir": "empty_gs", "save_filename": "empty_gs.sav"},
        ).status_code
        == 422
    )
    assert len(state.save_token_cache) == 0

    # Oversized gamestate -> 422 and never cached
    _write_sav(
        user,
        "big_gs",
        "big_gs.sav",
        empire_name="Big GS",
        gamestate="x" * 250,
    )
    monkeypatch.setitem(SaveTokenCache.get_or_scan.__kwdefaults__, "max_bytes", 100)
    assert (
        client.get(
            "/api/saves/content-usage",
            params={"campaign_dir": "big_gs", "save_filename": "big_gs.sav"},
        ).status_code
        == 422
    )
    assert len(state.save_token_cache) == 0


def test_content_usage_does_not_hold_state_lock(tmp_path: Path, monkeypatch) -> None:
    game, user, data = _setup_workspace(tmp_path)
    client, state = _make_client(game, user, data)

    _write_sav(
        user,
        "lock_camp",
        "lock.sav",
        empire_name="Lock Test",
        mod_names=["Mod Alpha"],
        gamestate='planet={ b="building_alpha" }\n',
        mtime=1500.0,
    )

    def _probe_lock(out: list[bool]) -> None:
        def worker() -> None:
            acquired = state._lock.acquire(blocking=False)
            if acquired:
                state._lock.release()
            out.append(acquired)

        t = threading.Thread(target=worker)
        t.start()
        t.join(timeout=5.0)

    extract_results: list[bool] = []
    scan_results: list[bool] = []
    dlc_results: list[bool] = []

    orig_extract = save_content_mod.extract_save_tokens
    orig_scan = saves_router_mod.scan_recent_campaigns
    orig_dlc = state_mod.collect_dlc_vanilla_ids

    def wrapped_extract(*args, **kwargs):
        _probe_lock(extract_results)
        return orig_extract(*args, **kwargs)

    def wrapped_scan(*args, **kwargs):
        _probe_lock(scan_results)
        return orig_scan(*args, **kwargs)

    def wrapped_dlc(*args, **kwargs):
        _probe_lock(dlc_results)
        return orig_dlc(*args, **kwargs)

    monkeypatch.setattr(save_content_mod, "extract_save_tokens", wrapped_extract)
    monkeypatch.setattr(saves_router_mod, "scan_recent_campaigns", wrapped_scan)
    monkeypatch.setattr(state_mod, "collect_dlc_vanilla_ids", wrapped_dlc)

    resp = client.get("/api/saves/content-usage")
    assert resp.status_code == 200
    assert extract_results == [True]
    assert scan_results == [True]
    assert dlc_results == [True]
