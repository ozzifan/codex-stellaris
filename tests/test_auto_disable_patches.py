"""Unit and API tests for auto-disabling Codex patches when tracked source mods are missing."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from fastapi.testclient import TestClient

from stellaris_codex.api import deps as api_deps
from stellaris_codex.api.app import create_app
from stellaris_codex.api.state import CodexState
from stellaris_codex.env import discover_paths
from stellaris_codex.model.types import ModDescriptor, Playset, PlaysetItem
from stellaris_codex.patch.materializer import PatchEntry
from stellaris_codex.patch.staleness import auto_disable_patches_with_missing_sources
from stellaris_codex.patch.workspace import PatchWorkspace


def _write_mod(
    user_dir: Path,
    ws_dir: Path,
    wid: str,
    name: str,
    relpath: str = "common/buildings/00_b.txt",
    content: str = "b_1 = { cost = 100 }\n",
) -> Path:
    mod_root = ws_dir / wid
    (mod_root / relpath).parent.mkdir(parents=True, exist_ok=True)
    (mod_root / relpath).write_text(content, encoding="utf-8")
    (mod_root / "descriptor.mod").write_text(
        f'name="{name}"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    (user_dir / "mod").mkdir(parents=True, exist_ok=True)
    (user_dir / "mod" / f"ugc_{wid}.mod").write_text(
        f'name="{name}"\npath="{mod_root.as_posix()}"\nremote_file_id="{wid}"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    return mod_root


def _setup_env(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    game = tmp_path / "game"
    user = tmp_path / "user"
    ws = tmp_path / "ws"
    data = tmp_path / "data"

    (game / "common" / "buildings").mkdir(parents=True)
    (game / "launcher-settings.json").write_text(
        json.dumps({"version": "4.5.4", "rawVersion": "v4.5.4", "modsCompatibilityVersion": "4.5"}),
        encoding="utf-8",
    )
    (game / "common" / "buildings" / "00_b.txt").write_text("b_1 = { cost = 100 }\n", encoding="utf-8")

    _write_mod(user, ws, "111", "Mod A", content="b_1 = { cost = 111 }\n")
    _write_mod(user, ws, "222", "Mod B", content="b_1 = { cost = 222 }\n")

    (user / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": ["mod/ugc_111.mod", "mod/ugc_222.mod"]}),
        encoding="utf-8",
    )
    data.mkdir(parents=True, exist_ok=True)
    return game, user, ws, data


def _write_fake_deployed_patch(user_dir: Path, slug: str, name: str) -> Path:
    patch_root = user_dir / "mod" / f"codex_patch_{slug}"
    patch_root.mkdir(parents=True, exist_ok=True)
    (patch_root / "descriptor.mod").write_text(
        f'name="{name}"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    dot_mod = user_dir / "mod" / f"codex_patch_{slug}.mod"
    dot_mod.write_text(
        f'name="{name}"\npath="{patch_root.as_posix()}"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    return patch_root


def _write_patch_workspace_entry(
    workspace: PatchWorkspace,
    slug: str,
    patch_name: str,
    entries: list[dict[str, object]],
) -> None:
    patch_dir = workspace.root / slug
    entries_dir = patch_dir / "entries"
    entries_dir.mkdir(parents=True, exist_ok=True)
    (patch_dir / "patch.json").write_text(
        json.dumps({"slug": slug, "name": patch_name}),
        encoding="utf-8",
    )
    for raw in entries:
        entry_id = str(raw["entry_id"])
        (entries_dir / f"{entry_id}.json").write_text(json.dumps(raw), encoding="utf-8")


def _entry_dict(
    entry_id: str,
    *,
    source_registry_id: str,
    source_hash: str = "deadbeef",
    key: str = "b_1",
) -> dict[str, object]:
    return {
        "entry_id": entry_id,
        "tier": "object",
        "category": "common/buildings",
        "key": key,
        "rule": "LIOS",
        "source_mod": "Source",
        "source_relpath": "common/buildings/00_b.txt",
        "target_filename": "zz_codex_patch.txt",
        "content_kind": "text",
        "local_vars": {},
        "content": f"{key} = {{ cost = 999 }}\n",
        "source_registry_id": source_registry_id,
        "source_hash": source_hash,
    }


def _make_desc(reg_id: str, name: str) -> ModDescriptor:
    return ModDescriptor(
        registry_id=reg_id,
        name=name,
    )


def _create_client(game: Path, user: Path, ws: Path, data: Path) -> tuple[TestClient, CodexState]:
    paths = discover_paths(game_dir=game, user_dir=user, workshop_dir=ws)
    app = create_app(paths=paths, data_root=data, force_rebuild=False)
    return (
        TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"}),
        app.state.codex,
    )


# ---------------------------------------------------------------------------
# Unit tests
# ---------------------------------------------------------------------------


def test_empty_descriptor_map_or_none_user_dir_disables_nothing(tmp_path: Path):
    ws = PatchWorkspace(tmp_path / "codex_patches")
    _write_patch_workspace_entry(
        ws,
        "my-patch",
        "My Patch",
        [_entry_dict("e1", source_registry_id="mod/ugc_111.mod")],
    )
    items = [
        PlaysetItem(type="mod", registry_id="mod/codex_patch_my-patch.mod", enabled=True),
    ]
    desc_map = {
        "mod/codex_patch_my-patch.mod": _make_desc("mod/codex_patch_my-patch.mod", "My Patch"),
    }

    assert (
        auto_disable_patches_with_missing_sources(items, {}, ws, user_dir=tmp_path / "user") == []
    )
    assert items[0].enabled is True

    assert (
        auto_disable_patches_with_missing_sources(items, desc_map, ws, user_dir=None) == []
    )
    assert items[0].enabled is True


def test_vanilla_and_empty_source_registry_id_never_auto_disable(tmp_path: Path):
    ws = PatchWorkspace(tmp_path / "codex_patches")
    _write_patch_workspace_entry(
        ws,
        "vanilla-only",
        "Vanilla Only",
        [_entry_dict("e1", source_registry_id="vanilla")],
    )
    _write_patch_workspace_entry(
        ws,
        "custom-only",
        "Custom Only",
        [_entry_dict("e2", source_registry_id="")],
    )
    items = [
        PlaysetItem(type="mod", registry_id="mod/codex_patch_vanilla-only.mod", enabled=True),
        PlaysetItem(type="mod", registry_id="mod/codex_patch_custom-only.mod", enabled=True),
    ]
    desc_map = {
        "mod/codex_patch_vanilla-only.mod": _make_desc("mod/codex_patch_vanilla-only.mod", "Vanilla Only"),
        "mod/codex_patch_custom-only.mod": _make_desc("mod/codex_patch_custom-only.mod", "Custom Only"),
    }

    disabled = auto_disable_patches_with_missing_sources(
        items, desc_map, ws, user_dir=tmp_path / "user"
    )
    assert disabled == []
    assert all(i.enabled for i in items)


def test_empty_source_hash_still_triggers_auto_disable(tmp_path: Path):
    ws = PatchWorkspace(tmp_path / "codex_patches")
    _write_patch_workspace_entry(
        ws,
        "no-hash",
        "No Hash Patch",
        [_entry_dict("e1", source_registry_id="mod/ugc_111.mod", source_hash="")],
    )
    items = [
        PlaysetItem(type="mod", registry_id="mod/codex_patch_no-hash.mod", enabled=True),
    ]
    desc_map = {
        "mod/codex_patch_no-hash.mod": _make_desc("mod/codex_patch_no-hash.mod", "No Hash Patch"),
    }
    steam_cache = {"111": {"title": "Cached Mod A"}}

    disabled = auto_disable_patches_with_missing_sources(
        items, desc_map, ws, user_dir=tmp_path / "user", steam_items_cache=steam_cache
    )
    assert len(disabled) == 1
    assert disabled[0].slug == "no-hash"
    assert disabled[0].missing_source_ids == ("mod/ugc_111.mod",)
    assert disabled[0].missing_source_names == ("Cached Mod A",)
    assert items[0].enabled is False


def test_corrupt_entry_invalid_slug_and_non_string_registry_id_fail_open(tmp_path: Path):
    ws = PatchWorkspace(tmp_path / "codex_patches")
    patch_dir = ws.root / "corrupt-patch" / "entries"
    patch_dir.mkdir(parents=True, exist_ok=True)
    (ws.root / "corrupt-patch" / "patch.json").write_text(
        json.dumps({"slug": "corrupt-patch", "name": "Corrupt Patch"}),
        encoding="utf-8",
    )
    (patch_dir / "bad.json").write_text("{not valid json", encoding="utf-8")

    items = [
        PlaysetItem(type="mod", registry_id="mod/codex_patch_corrupt-patch.mod", enabled=True),
        PlaysetItem(type="mod", registry_id="mod/codex_patch_BAD SLUG!.mod", enabled=True),
        PlaysetItem(type="mod", registry_id=None, enabled=True),
        PlaysetItem(type="mod", registry_id=123, enabled=True),  # type: ignore[arg-type]
    ]
    desc_map = {
        "mod/codex_patch_corrupt-patch.mod": _make_desc("mod/codex_patch_corrupt-patch.mod", "Corrupt Patch"),
        "mod/codex_patch_BAD SLUG!.mod": _make_desc("mod/codex_patch_BAD SLUG!.mod", "Bad Slug"),
    }

    disabled = auto_disable_patches_with_missing_sources(
        items, desc_map, ws, user_dir=tmp_path / "user"
    )
    assert disabled == []
    assert all(i.enabled for i in items)


def test_lazy_patch_name_fallback_reads_patch_json(tmp_path: Path):
    ws = PatchWorkspace(tmp_path / "codex_patches")
    _write_patch_workspace_entry(
        ws,
        "lazy-name",
        "Lazy Patch Title",
        [_entry_dict("e1", source_registry_id="mod/ugc_111.mod")],
    )
    items = [
        PlaysetItem(type="mod", registry_id="mod/codex_patch_lazy-name.mod", enabled=True),
    ]
    # Patch descriptor intentionally absent; unrelated mod keeps descriptor_map non-empty.
    desc_map = {
        "mod/ugc_999.mod": _make_desc("mod/ugc_999.mod", "Unrelated"),
    }

    disabled = auto_disable_patches_with_missing_sources(
        items, desc_map, ws, user_dir=tmp_path / "user"
    )
    assert len(disabled) == 1
    assert disabled[0].name == "Lazy Patch Title"
    assert items[0].enabled is False


def test_read_only_reindex_skips_auto_disable(tmp_path: Path):
    game, user, ws, data = _setup_env(tmp_path)
    _write_fake_deployed_patch(user, "my-patch", "My Patch")
    workspace = PatchWorkspace(data / "codex_patches")
    _write_patch_workspace_entry(
        workspace,
        "my-patch",
        "My Patch",
        [_entry_dict("e1", source_registry_id="mod/ugc_111.mod")],
    )
    # Remove Mod A descriptor so it looks missing
    (user / "mod" / "ugc_111.mod").unlink()

    playsets_dir = data / "playsets"
    playsets_dir.mkdir(parents=True, exist_ok=True)
    ps = Playset(
        slug="default",
        name="Default",
        source="manual",
        updated_at="2026-01-01T00:00:00Z",
        items=[
            PlaysetItem(type="mod", registry_id="mod/ugc_111.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/codex_patch_my-patch.mod", enabled=True),
        ],
    )
    ps_path = playsets_dir / "default.json"
    ps_path.write_text(json.dumps(asdict(ps), indent=2), encoding="utf-8")
    before_bytes = ps_path.read_bytes()

    paths = discover_paths(game_dir=game, user_dir=user, workshop_dir=ws)
    state = CodexState(paths=paths, data_root=data, read_only=True)
    state.reindex(full=False, sync_workshop=False)

    assert ps_path.read_bytes() == before_bytes
    assert not (playsets_dir / ".snapshots").exists()
    assert state.status_payload()["auto_disable_seq"] == 0
    assert state.status_payload()["auto_disable_at"] is None
    assert state.status_payload()["auto_disabled_patches"] == []


# ---------------------------------------------------------------------------
# API tests
# ---------------------------------------------------------------------------


def test_put_disable_mod_auto_disables_patch_and_saves_snapshot(tmp_path: Path):
    game, user, ws, data = _setup_env(tmp_path)
    _write_fake_deployed_patch(user, "my-patch", "My Patch")
    workspace = PatchWorkspace(data / "codex_patches")
    _write_patch_workspace_entry(
        workspace,
        "my-patch",
        "My Patch",
        [_entry_dict("e1", source_registry_id="mod/ugc_111.mod")],
    )

    client, state = _create_client(game, user, ws, data)
    slug = state.active_slug
    assert slug is not None

    # First ensure both Mod A and patch are enabled in active playset
    r_seed = client.put(
        f"/api/playsets/{slug}",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/codex_patch_my-patch.mod", "enabled": True},
            ]
        },
    )
    assert r_seed.status_code == 200
    assert r_seed.json()["auto_disabled_patches"] == []

    # Clear seed snapshot so the next PUT records the exact pre-disable state
    import shutil

    shutil.rmtree(state.store._snapshots_dir(slug), ignore_errors=True)

    # Now disable Mod A -> patch should auto-disable
    r = client.put(
        f"/api/playsets/{slug}",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": False},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/codex_patch_my-patch.mod", "enabled": True},
            ]
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert len(body["auto_disabled_patches"]) == 1
    adp = body["auto_disabled_patches"][0]
    assert adp["slug"] == "my-patch"
    assert adp["name"] == "My Patch"
    assert adp["missing_source_ids"] == ["mod/ugc_111.mod"]
    assert adp["missing_source_names"] == ["Mod A"]
    assert adp["active_source_ids"] == []
    assert adp["active_source_names"] == []

    saved_items = {i["registry_id"]: i["enabled"] for i in body["items"]}
    assert saved_items["mod/ugc_111.mod"] is False
    assert saved_items["mod/codex_patch_my-patch.mod"] is False

    # Verify latest auto_edit snapshot still has both Mod A and patch enabled
    snaps = state.store.list_snapshots(slug)
    auto_snaps = [s for s in snaps if s.reason == "auto_edit"]
    assert auto_snaps
    latest_snap = state.store.get_snapshot(slug, auto_snaps[0].snapshot_id)
    snap_items = {i.registry_id: i.enabled for i in latest_snap.items}
    assert snap_items["mod/ugc_111.mod"] is True
    assert snap_items["mod/codex_patch_my-patch.mod"] is True


def test_combo_patch_reports_remaining_active_sources(tmp_path: Path):
    game, user, ws, data = _setup_env(tmp_path)
    _write_fake_deployed_patch(user, "combo-patch", "Combo Patch")
    workspace = PatchWorkspace(data / "codex_patches")
    _write_patch_workspace_entry(
        workspace,
        "combo-patch",
        "Combo Patch",
        [
            _entry_dict("e1", source_registry_id="mod/ugc_111.mod", key="b_1"),
            _entry_dict("e2", source_registry_id="mod/ugc_222.mod", key="b_2"),
        ],
    )

    client, state = _create_client(game, user, ws, data)
    slug = state.active_slug
    assert slug is not None

    r = client.put(
        f"/api/playsets/{slug}",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": False},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/codex_patch_combo-patch.mod", "enabled": True},
            ]
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert len(body["auto_disabled_patches"]) == 1
    adp = body["auto_disabled_patches"][0]
    assert adp["missing_source_names"] == ["Mod A"]
    assert adp["active_source_ids"] == ["mod/ugc_222.mod"]
    assert adp["active_source_names"] == ["Mod B"]


def test_explicitly_enabled_patch_ids_allows_manual_reenable(tmp_path: Path):
    game, user, ws, data = _setup_env(tmp_path)
    _write_fake_deployed_patch(user, "my-patch", "My Patch")
    workspace = PatchWorkspace(data / "codex_patches")
    _write_patch_workspace_entry(
        workspace,
        "my-patch",
        "My Patch",
        [_entry_dict("e1", source_registry_id="mod/ugc_111.mod")],
    )

    client, state = _create_client(game, user, ws, data)
    slug = state.active_slug
    assert slug is not None

    # Stale echo without explicitly_enabled_patch_ids still auto-disables
    r_echo = client.put(
        f"/api/playsets/{slug}",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": False},
                {"type": "mod", "registry_id": "mod/codex_patch_my-patch.mod", "enabled": True},
            ]
        },
    )
    assert r_echo.status_code == 200
    assert len(r_echo.json()["auto_disabled_patches"]) == 1

    # Explicit override keeps patch enabled
    r_override = client.put(
        f"/api/playsets/{slug}",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": False},
                {"type": "mod", "registry_id": "mod/codex_patch_my-patch.mod", "enabled": True},
            ],
            "explicitly_enabled_patch_ids": ["mod/codex_patch_my-patch.mod"],
        },
    )
    assert r_override.status_code == 200
    body = r_override.json()
    assert body["auto_disabled_patches"] == []
    saved = {i["registry_id"]: i["enabled"] for i in body["items"]}
    assert saved["mod/codex_patch_my-patch.mod"] is True


def test_inactive_playset_put_skips_auto_disable(tmp_path: Path):
    game, user, ws, data = _setup_env(tmp_path)
    _write_fake_deployed_patch(user, "my-patch", "My Patch")
    workspace = PatchWorkspace(data / "codex_patches")
    _write_patch_workspace_entry(
        workspace,
        "my-patch",
        "My Patch",
        [_entry_dict("e1", source_registry_id="mod/ugc_111.mod")],
    )

    client, _state = _create_client(game, user, ws, data)
    r_create = client.post(
        "/api/playsets",
        json={"name": "Secondary", "slug": "secondary", "activate": False, "items": []},
    )
    assert r_create.status_code == 200

    r_put = client.put(
        "/api/playsets/secondary",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": False},
                {"type": "mod", "registry_id": "mod/codex_patch_my-patch.mod", "enabled": True},
            ]
        },
    )
    assert r_put.status_code == 200
    body = r_put.json()
    assert body["auto_disabled_patches"] == []
    saved = {i["registry_id"]: i["enabled"] for i in body["items"]}
    assert saved["mod/codex_patch_my-patch.mod"] is True


def test_reindex_missing_descriptor_resolves_steam_cache_and_idempotent(tmp_path: Path):
    game, user, ws, data = _setup_env(tmp_path)
    patch_root = _write_fake_deployed_patch(user, "my-patch", "My Patch")
    workspace = PatchWorkspace(data / "codex_patches")
    _write_patch_workspace_entry(
        workspace,
        "my-patch",
        "My Patch",
        [_entry_dict("e1", source_registry_id="mod/ugc_111.mod")],
    )

    # Create a second playset that must NOT be modified
    client, state = _create_client(game, user, ws, data)
    active_slug = state.active_slug
    assert active_slug is not None
    client.post(
        "/api/playsets",
        json={
            "name": "Other",
            "slug": "other",
            "activate": False,
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/codex_patch_my-patch.mod", "enabled": True},
            ],
        },
    )
    client.put(
        f"/api/playsets/{active_slug}",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/codex_patch_my-patch.mod", "enabled": True},
            ]
        },
    )

    # Seed Steam metadata cache for Mod A (111)
    state.steam_client.cache_path.parent.mkdir(parents=True, exist_ok=True)
    state.steam_client.cache_path.write_text(
        json.dumps({"items": {"111": {"title": "Steam Cached Mod A"}}}),
        encoding="utf-8",
    )

    # Simulate uninstall: remove Mod A from workshop dir and remove its descriptor
    import shutil

    shutil.rmtree(ws / "111")
    (user / "mod" / "ugc_111.mod").unlink()

    # Clear seed snapshots so reindex records a fresh auto_edit snapshot
    shutil.rmtree(state.store._snapshots_dir(active_slug), ignore_errors=True)

    snaps_before = len(state.store.list_snapshots(active_slug))
    r_reindex = client.post("/api/reindex")
    assert r_reindex.status_code == 200

    status = client.get("/api/status").json()
    assert status["auto_disable_seq"] == 1
    assert isinstance(status["auto_disable_at"], str) and status["auto_disable_at"]
    assert len(status["auto_disabled_patches"]) == 1
    assert status["auto_disabled_patches"][0]["missing_source_names"] == ["Steam Cached Mod A"]

    # Deployed patch files untouched
    assert patch_root.is_dir()
    assert (user / "mod" / "codex_patch_my-patch.mod").is_file()

    # Other playset untouched
    other_ps = state.store.get_playset("other")
    assert all(i.enabled for i in other_ps.items)

    snaps_after_first = len(state.store.list_snapshots(active_slug))
    assert snaps_after_first == snaps_before + 1

    # Second no-op reindex does not advance seq or create a snapshot
    r_reindex_2 = client.post("/api/reindex")
    assert r_reindex_2.status_code == 200
    status_2 = client.get("/api/status").json()
    assert status_2["auto_disable_seq"] == 1
    assert status_2["auto_disable_at"] == status["auto_disable_at"]
    assert len(state.store.list_snapshots(active_slug)) == snaps_after_first


def test_post_deploy_reindex_catches_missing_source(tmp_path: Path, monkeypatch):
    game, user, ws, data = _setup_env(tmp_path)
    monkeypatch.setattr(
        "stellaris_codex.api.app.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )
    monkeypatch.setattr(
        api_deps,
        "get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )

    client, state = _create_client(game, user, ws, data)
    active_slug = state.active_slug
    assert active_slug is not None

    # Create a real git-backed patch with an entry tracking Mod A
    r_create = client.post("/api/patches", json={"name": "Deploy Test Patch"})
    assert r_create.status_code == 200
    patch_slug = r_create.json()["meta"]["slug"]

    # Write entry directly and commit via workspace helper
    entry = PatchEntry(
        entry_id="a1b2c3d4e5f60708",
        tier="object",
        category="common/buildings",
        key="b_1",
        rule="LIOS",
        source_mod="Mod A",
        source_relpath="common/buildings/00_b.txt",
        target_filename="zz_deploy_test.txt",
        content="b_1 = { cost = 500 }\n",
        source_registry_id="mod/ugc_111.mod",
        source_hash="deadbeef",
    )
    state.workspace.upsert_entry(patch_slug, entry)

    # Remove Mod A from active playset before deploying
    client.put(
        f"/api/playsets/{active_slug}",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
            ]
        },
    )
    import shutil

    shutil.rmtree(state.store._snapshots_dir(active_slug), ignore_errors=True)
    snaps_before_deploy = len(state.store.list_snapshots(active_slug))

    r_deploy = client.post(f"/api/patches/{patch_slug}/deploy")
    assert r_deploy.status_code == 200
    assert r_deploy.json()["deployed"] is True

    # Deployed files stay on disk
    assert (user / "mod" / f"codex_patch_{patch_slug}.mod").is_file()
    assert (user / "mod" / f"codex_patch_{patch_slug}").is_dir()

    # Active playset has patch disabled after post-deploy reindex
    active_ps = state.store.get_playset(active_slug)
    patch_item = next(
        i for i in active_ps.items if i.registry_id == f"mod/codex_patch_{patch_slug}.mod"
    )
    assert patch_item.enabled is False

    status = client.get("/api/status").json()
    assert status["auto_disable_seq"] >= 1
    assert any(p["slug"] == patch_slug for p in status["auto_disabled_patches"])

    # An auto_edit snapshot exists capturing the state before auto-disable
    snaps = state.store.list_snapshots(active_slug)
    assert len(snaps) > snaps_before_deploy
    assert any(s.reason == "auto_edit" for s in snaps)


def test_sync_workshop_returns_auto_disabled_only_when_seq_advances(tmp_path: Path, monkeypatch):
    game, user, ws, data = _setup_env(tmp_path)
    _write_fake_deployed_patch(user, "my-patch", "My Patch")
    workspace = PatchWorkspace(data / "codex_patches")
    _write_patch_workspace_entry(
        workspace,
        "my-patch",
        "My Patch",
        [_entry_dict("e1", source_registry_id="mod/ugc_111.mod")],
    )
    monkeypatch.setattr(
        "stellaris_codex.api.app.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )
    monkeypatch.setattr(
        api_deps,
        "get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )

    # Create appworkshop_281990.acf so sync_workshop prunes orphaned descriptors
    acf_path = tmp_path / "appworkshop_281990.acf"
    acf_path.write_text(
        '"AppWorkshop"\n{\n\t"WorkshopItemsInstalled"\n\t{\n\t\t"111"\n\t\t{\n\t\t\t"timeupdated"\t\t"100"\n\t\t}\n\t\t"222"\n\t\t{\n\t\t\t"timeupdated"\t\t"100"\n\t\t}\n\t}\n}\n',
        encoding="utf-8",
    )

    from dataclasses import replace

    paths = replace(
        discover_paths(game_dir=game, user_dir=user, workshop_dir=ws),
        appworkshop_acf=acf_path,
    )
    app = create_app(paths=paths, data_root=data, force_rebuild=False)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    state = app.state.codex
    active_slug = state.active_slug
    assert active_slug is not None
    client.put(
        f"/api/playsets/{active_slug}",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/codex_patch_my-patch.mod", "enabled": True},
            ]
        },
    )
    monkeypatch.setattr(
        state.steam_client,
        "fetch_published_file_details",
        lambda ids: {},
    )
    state.steam_client.cache_path.parent.mkdir(parents=True, exist_ok=True)
    state.steam_client.cache_path.write_text(
        json.dumps({"items": {"111": {"title": "Mod A Workshop Title"}}}),
        encoding="utf-8",
    )

    # First sync with no changes -> seq stays 0, empty list, auto_disable_at is None
    r1 = client.post("/api/steam/sync-workshop")
    assert r1.status_code == 200
    assert r1.json()["auto_disable_seq"] == 0
    assert r1.json()["auto_disable_at"] is None
    assert r1.json()["auto_disabled_patches"] == []

    # Remove Mod A from workshop dir and ACF so sync prunes its descriptor and triggers reindex
    import shutil

    shutil.rmtree(ws / "111")
    acf_path.write_text(
        '"AppWorkshop"\n{\n\t"WorkshopItemsInstalled"\n\t{\n\t\t"222"\n\t\t{\n\t\t\t"timeupdated"\t\t"100"\n\t\t}\n\t}\n}\n',
        encoding="utf-8",
    )
    r2 = client.post("/api/steam/sync-workshop")
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["reindexed"] is True
    assert b2["auto_disable_seq"] == 1
    assert isinstance(b2["auto_disable_at"], str) and b2["auto_disable_at"]
    assert len(b2["auto_disabled_patches"]) == 1
    assert b2["auto_disabled_patches"][0]["missing_source_names"] == ["Mod A Workshop Title"]

    # Subsequent no-op sync must NOT echo the earlier auto-disable event
    r3 = client.post("/api/steam/sync-workshop")
    assert r3.status_code == 200
    b3 = r3.json()
    assert b3["auto_disable_seq"] == 1
    assert b3["auto_disable_at"] is None
    assert b3["auto_disabled_patches"] == []

    # Also verify no crash when steam cache lookup fails
    monkeypatch.setattr(
        state.steam_client,
        "cached_items",
        lambda: (_ for _ in ()).throw(RuntimeError("cache boom")),
    )
    r4 = client.put(
        f"/api/playsets/{active_slug}",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/codex_patch_my-patch.mod", "enabled": True},
            ]
        },
    )
    assert r4.status_code == 200
    assert len(r4.json()["auto_disabled_patches"]) == 1


def test_manual_override_persists_across_reindex_and_clears_when_resolved_or_disabled(
    tmp_path: Path,
):
    game, user, ws, data = _setup_env(tmp_path)
    _write_fake_deployed_patch(user, "my-patch", "My Patch")
    workspace = PatchWorkspace(data / "codex_patches")
    _write_patch_workspace_entry(
        workspace,
        "my-patch",
        "My Patch",
        [_entry_dict("e1", source_registry_id="mod/ugc_111.mod")],
    )

    client, state = _create_client(game, user, ws, data)
    active_slug = state.active_slug
    assert active_slug is not None

    # 1. Explicitly re-enable patch while ugc_111 is disabled -> override persisted
    r1 = client.put(
        f"/api/playsets/{active_slug}",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": False},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/codex_patch_my-patch.mod", "enabled": True},
            ],
            "explicitly_enabled_patch_ids": ["mod/codex_patch_my-patch.mod"],
        },
    )
    assert r1.status_code == 200
    assert r1.json()["auto_disabled_patches"] == []
    ps = state.store.get_playset(active_slug)
    assert ps.missing_dep_override_patch_ids == ["mod/codex_patch_my-patch.mod"]

    # 2. Subsequent reindex keeps patch enabled and does not emit an auto-disable event
    pre_seq = state.status_payload()["auto_disable_seq"]
    state.reindex(full=False, log_stderr=False, sync_workshop=False)
    assert state.status_payload()["auto_disable_seq"] == pre_seq
    ps_after_reindex = state.store.get_playset(active_slug)
    patch_item = next(
        it for it in ps_after_reindex.items if it.registry_id == "mod/codex_patch_my-patch.mod"
    )
    assert patch_item.enabled is True
    assert ps_after_reindex.missing_dep_override_patch_ids == ["mod/codex_patch_my-patch.mod"]

    # 3. Subsequent unrelated PUT without explicitly_enabled_patch_ids keeps patch enabled
    r2 = client.put(
        f"/api/playsets/{active_slug}",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": False},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/codex_patch_my-patch.mod", "enabled": True},
            ],
        },
    )
    assert r2.status_code == 200
    assert r2.json()["auto_disabled_patches"] == []
    assert r2.json()["missing_dep_override_patch_ids"] == ["mod/codex_patch_my-patch.mod"]

    # 4. Re-enabling ugc_111 clears the override automatically on reindex
    ps_with_a = state.store.get_playset(active_slug)
    for it in ps_with_a.items:
        if it.registry_id == "mod/ugc_111.mod":
            it.enabled = True
    state.store.save_playset(ps_with_a, create_auto_snapshot=False)
    state.reindex(full=False, log_stderr=False, sync_workshop=False)
    ps_cleared = state.store.get_playset(active_slug)
    assert ps_cleared.missing_dep_override_patch_ids == []

    # 5. Disabling ugc_111 again now auto-disables the patch
    r3 = client.put(
        f"/api/playsets/{active_slug}",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": False},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/codex_patch_my-patch.mod", "enabled": True},
            ],
        },
    )
    assert r3.status_code == 200
    assert len(r3.json()["auto_disabled_patches"]) == 1

    # 6. Explicitly re-enable, then manually disable patch -> override cleared
    r4 = client.put(
        f"/api/playsets/{active_slug}",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": False},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/codex_patch_my-patch.mod", "enabled": True},
            ],
            "explicitly_enabled_patch_ids": ["mod/codex_patch_my-patch.mod"],
        },
    )
    assert r4.status_code == 200
    assert r4.json()["missing_dep_override_patch_ids"] == ["mod/codex_patch_my-patch.mod"]
    r5 = client.put(
        f"/api/playsets/{active_slug}",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": False},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/codex_patch_my-patch.mod", "enabled": False},
            ],
        },
    )
    assert r5.status_code == 200
    assert r5.json()["missing_dep_override_patch_ids"] == []


def test_restore_snapshot_preserves_missing_dep_overrides_across_reindex(tmp_path: Path):
    game, user, ws, data = _setup_env(tmp_path)
    _write_fake_deployed_patch(user, "my-patch", "My Patch")
    workspace = PatchWorkspace(data / "codex_patches")
    _write_patch_workspace_entry(
        workspace,
        "my-patch",
        "My Patch",
        [_entry_dict("e1", source_registry_id="mod/ugc_111.mod")],
    )

    client, state = _create_client(game, user, ws, data)
    active_slug = state.active_slug
    assert active_slug is not None

    # Create a snapshot before explicit override (simulating an older/unrelated snapshot)
    snap = state.store.create_snapshot(active_slug, reason="manual", label="Before override")

    # Explicitly re-enable patch while ugc_111 is disabled -> override persisted
    r1 = client.put(
        f"/api/playsets/{active_slug}",
        json={
            "items": [
                {"type": "mod", "registry_id": "mod/ugc_111.mod", "enabled": False},
                {"type": "mod", "registry_id": "mod/ugc_222.mod", "enabled": True},
                {"type": "mod", "registry_id": "mod/codex_patch_my-patch.mod", "enabled": True},
            ],
            "explicitly_enabled_patch_ids": ["mod/codex_patch_my-patch.mod"],
        },
    )
    assert r1.status_code == 200
    assert r1.json()["missing_dep_override_patch_ids"] == ["mod/codex_patch_my-patch.mod"]

    # Update snapshot to have ugc_111 disabled + patch enabled, then restore it
    restored_source = state.store.get_playset(active_slug)
    snap2 = state.store.create_snapshot(
        active_slug, reason="manual", label="Override active", playset=restored_source
    )
    assert snap.snapshot_id != snap2.snapshot_id

    restored = state.store.restore_snapshot(active_slug, snap2.snapshot_id)
    assert restored.missing_dep_override_patch_ids == ["mod/codex_patch_my-patch.mod"]

    # Reindex after restore must keep patch enabled and not emit a new auto-disable event
    pre_seq = state.status_payload()["auto_disable_seq"]
    state.reindex(full=False, log_stderr=False, sync_workshop=False)
    assert state.status_payload()["auto_disable_seq"] == pre_seq
    ps_after = state.store.get_playset(active_slug)
    patch_item = next(it for it in ps_after.items if it.registry_id == "mod/codex_patch_my-patch.mod")
    assert patch_item.enabled is True
    assert ps_after.missing_dep_override_patch_ids == ["mod/codex_patch_my-patch.mod"]
