from __future__ import annotations

import json
from pathlib import Path

import pytest

from stellaris_codex.formats.descriptor import parse_descriptor_file
from stellaris_codex.index.cache import build_or_load_layer_manifest
from stellaris_codex.index.resolver import VfsLayerInput, resolve_world_index
from stellaris_codex.model.types import Playset, PlaysetItem
from stellaris_codex.patch.deploy import UnmanagedModError, deploy_patch, undeploy_patch
from stellaris_codex.patch.materializer import PatchEntry
from stellaris_codex.patch.workspace import PatchWorkspace
from stellaris_codex.playsets.paradox_sync import ParadoxRunningError
from stellaris_codex.playsets.store import PlaysetStore


def _clear_process_status(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "stellaris_codex.patch.deploy.get_paradox_process_status",
        lambda: {
            "stellaris_running": False,
            "launcher_running": False,
            "blocked_apply": False,
        },
    )


def test_redeploy_3step_swap_preserves_position_and_unmanaged_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_process_status(monkeypatch)

    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch(
        name="Balance Fixes",
        slug="balance-fixes",
        supported_version="v4.5.*",
        tags=["Fixes", "Balance"],
    )
    ws.upsert_entry(
        "balance-fixes",
        PatchEntry(
            entry_id="e1",
            tier="object",
            category="common/buildings",
            key="building_lab",
            rule="LIOS",
            source_mod="Mod A",
            source_relpath="common/buildings/00_buildings.txt",
            target_filename="~zz_codex_balance-fixes.txt",
            content="building_lab = {\n\tcost = 100\n}\n",
        ),
    )

    user_dir = tmp_path / "paradox_user"
    store = PlaysetStore(tmp_path / "playsets")
    store.save_playset(
        Playset(
            slug="main-pack",
            name="Main Pack",
            source="manual",
            updated_at="2026-12-14T00:00:00Z",
            items=[
                PlaysetItem(type="mod", registry_id="mod/ugc_111.mod", enabled=True),
                PlaysetItem(type="mod", registry_id="mod/ugc_222.mod", enabled=True),
            ],
        )
    )

    # First deploy
    res1 = deploy_patch(ws, "balance-fixes", user_dir, store, active_slug="main-pack")
    assert res1["deployed"] is True
    assert res1["registry_id"] == "mod/codex_patch_balance-fixes.mod"

    target_dir = user_dir / "mod" / "codex_patch_balance-fixes"
    mod_file = user_dir / "mod" / "codex_patch_balance-fixes.mod"
    assert target_dir.is_dir()
    assert (target_dir / "descriptor.mod").is_file()
    assert (target_dir / "common/buildings/~zz_codex_balance-fixes.txt").is_file()
    marker = json.loads((target_dir / ".codex_managed").read_text(encoding="utf-8"))
    assert marker == {"slug": "balance-fixes", "managed_by": "stellaris-codex"}

    assert mod_file.is_file()
    mod_text = mod_file.read_text(encoding="utf-8")
    assert f'path="{target_dir.as_posix()}"' in mod_text
    parsed_desc = parse_descriptor_file(mod_file, user_dir=user_dir)
    assert parsed_desc.name == "Balance Fixes"
    assert parsed_desc.path == target_dir
    assert parsed_desc.supported_version == "v4.5.*"
    assert parsed_desc.tags == ["Fixes", "Balance"]

    deploy_state = ws.get_deploy_state()
    assert deploy_state["balance-fixes"]["last_deployed_sha"] == ws.get_patch_latest_sha("balance-fixes")

    ps = store.get_playset("main-pack")
    assert [it.registry_id for it in ps.items] == [
        "mod/ugc_111.mod",
        "mod/ugc_222.mod",
        "mod/codex_patch_balance-fixes.mod",
    ]
    assert ps.items[-1].enabled is True

    # Move patch mod to index 0 (and disable it) then edit patch and redeploy
    ps.items = [
        PlaysetItem(type="mod", registry_id="mod/codex_patch_balance-fixes.mod", enabled=False),
        PlaysetItem(type="mod", registry_id="mod/ugc_111.mod", enabled=True),
        PlaysetItem(type="mod", registry_id="mod/ugc_222.mod", enabled=True),
    ]
    store.save_playset(ps)

    ws.upsert_entry(
        "balance-fixes",
        PatchEntry(
            entry_id="e1",
            tier="object",
            category="common/buildings",
            key="building_lab",
            rule="LIOS",
            source_mod="Mod A",
            source_relpath="common/buildings/00_buildings.txt",
            target_filename="~zz_codex_balance-fixes.txt",
            content="building_lab = {\n\tcost = 250\n}\n",
        ),
    )

    res2 = deploy_patch(ws, "balance-fixes", user_dir, store, active_slug="main-pack")
    assert res2["deployed"] is True
    assert "cost = 250" in (target_dir / "common/buildings/~zz_codex_balance-fixes.txt").read_text(
        encoding="utf-8"
    )
    assert not (user_dir / "mod" / ".codex_staging_balance-fixes").exists()
    assert not (user_dir / "mod" / ".codex_old_balance-fixes").exists()

    ps_after = store.get_playset("main-pack")
    assert [it.registry_id for it in ps_after.items] == [
        "mod/codex_patch_balance-fixes.mod",
        "mod/ugc_111.mod",
        "mod/ugc_222.mod",
    ]
    assert ps_after.items[0].enabled is True

    # Unmanaged ownership guard: remove .codex_managed and add an unmanaged file
    (target_dir / ".codex_managed").unlink()
    sentinel = target_dir / "user_manual_file.txt"
    sentinel.write_text("do not delete me", encoding="utf-8")

    with pytest.raises(UnmanagedModError):
        deploy_patch(ws, "balance-fixes", user_dir, store, active_slug="main-pack")
    assert sentinel.is_file()

    with pytest.raises(UnmanagedModError):
        undeploy_patch(ws, "balance-fixes", user_dir, store, active_slug="main-pack")
    assert sentinel.is_file()


def test_deploy_process_guard_and_undeploy_other_playsets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch(name="UI Fix", slug="ui-fix")
    ws.upsert_entry(
        "ui-fix",
        PatchEntry(
            entry_id="u1",
            tier="file",
            category="interface",
            key="interface/top.gui",
            rule="LOAD_ORDER",
            source_mod="Mod A",
            source_relpath="interface/top.gui",
            target_filename="interface/top.gui",
            content="guiTypes = {}\n",
        ),
    )

    user_dir = tmp_path / "paradox_user"
    store = PlaysetStore(tmp_path / "playsets")
    store.save_playset(
        Playset(
            slug="active-pack",
            name="Active Pack",
            source="manual",
            updated_at="2026-12-14T00:00:00Z",
            items=[PlaysetItem(type="mod", registry_id="mod/ugc_1.mod", enabled=True)],
        )
    )
    store.save_playset(
        Playset(
            slug="second-pack",
            name="Second Pack",
            source="manual",
            updated_at="2026-12-14T00:00:00Z",
            items=[
                PlaysetItem(type="mod", registry_id="mod/codex_patch_ui-fix.mod", enabled=True),
            ],
        )
    )

    # Blocked when Stellaris / Launcher is running
    monkeypatch.setattr(
        "stellaris_codex.patch.deploy.get_paradox_process_status",
        lambda: {
            "stellaris_running": True,
            "launcher_running": False,
            "blocked_apply": True,
        },
    )
    with pytest.raises(ParadoxRunningError):
        deploy_patch(ws, "ui-fix", user_dir, store, active_slug="active-pack")
    with pytest.raises(ParadoxRunningError):
        undeploy_patch(ws, "ui-fix", user_dir, store, active_slug="active-pack")

    # Clear process guard and deploy
    _clear_process_status(monkeypatch)
    deploy_patch(ws, "ui-fix", user_dir, store, active_slug="active-pack")
    assert (user_dir / "mod" / "codex_patch_ui-fix").is_dir()
    assert (user_dir / "mod" / "codex_patch_ui-fix.mod").is_file()
    assert "ui-fix" in ws.get_deploy_state()

    # Undeploy removes from active playset, disk, and deploy state, and reports second-pack
    un_res = undeploy_patch(ws, "ui-fix", user_dir, store, active_slug="active-pack")
    assert un_res["undeployed"] is True
    assert un_res["other_playsets_referencing"] == ["second-pack"]
    assert not (user_dir / "mod" / "codex_patch_ui-fix").exists()
    assert not (user_dir / "mod" / "codex_patch_ui-fix.mod").exists()
    assert "ui-fix" not in ws.get_deploy_state()
    assert [it.registry_id for it in store.get_playset("active-pack").items] == ["mod/ugc_1.mod"]
    assert [it.registry_id for it in store.get_playset("second-pack").items] == [
        "mod/codex_patch_ui-fix.mod"
    ]


def test_deploy_patch_retries_temporary_permission_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch(name="Retry Patch", slug="retry-patch")
    ws.upsert_entry(
        "retry-patch",
        PatchEntry(
            entry_id="r1",
            tier="file",
            category="interface",
            key="interface/top.gui",
            rule="LOAD_ORDER",
            source_mod="Mod A",
            source_relpath="interface/top.gui",
            target_filename="interface/top.gui",
            content="guiTypes = {}\n",
        ),
    )
    user_dir = tmp_path / "paradox_user"
    store = PlaysetStore(tmp_path / "playsets")
    _clear_process_status(monkeypatch)
    monkeypatch.setattr("time.sleep", lambda s: None)

    real_rename, calls = Path.rename, []

    def rename(self: Path, target: Path) -> Path:
        if "codex_patch_retry-patch" in target.name:
            calls.append(self)
            if len(calls) <= 2:
                raise PermissionError(5, "Access is denied")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    res = deploy_patch(ws, "retry-patch", user_dir, store, active_slug=None)
    assert res["deployed"] is True
    assert len(calls) == 3
    assert (user_dir / "mod" / "codex_patch_retry-patch" / "interface" / "top.gui").is_file()


def test_deploy_patch_permanent_refusal_restores_old_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch(name="Restore Patch", slug="restore-patch")
    ws.upsert_entry(
        "restore-patch",
        PatchEntry(
            entry_id="r1",
            tier="file",
            category="interface",
            key="interface/top.gui",
            rule="LOAD_ORDER",
            source_mod="Mod A",
            source_relpath="interface/top.gui",
            target_filename="interface/top.gui",
            content="guiTypes = { version = 1 }\n",
        ),
    )
    user_dir = tmp_path / "paradox_user"
    store = PlaysetStore(tmp_path / "playsets")
    _clear_process_status(monkeypatch)
    deploy_patch(ws, "restore-patch", user_dir, store, active_slug=None)

    target_dir = user_dir / "mod" / "codex_patch_restore-patch"
    ws.upsert_entry(
        "restore-patch",
        PatchEntry(
            entry_id="r1",
            tier="file",
            category="interface",
            key="interface/top.gui",
            rule="LOAD_ORDER",
            source_mod="Mod A",
            source_relpath="interface/top.gui",
            target_filename="interface/top.gui",
            content="guiTypes = { version = 2 }\n",
        ),
    )

    real_rename, staging_calls = Path.rename, []

    def rename(self: Path, target: Path) -> Path:
        if self.name.startswith(".codex_staging_restore-patch") and target == target_dir:
            staging_calls.append(self)
            raise PermissionError(5, "Access is denied")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    monkeypatch.setattr("time.sleep", lambda s: None)

    with pytest.raises(PermissionError):
        deploy_patch(ws, "restore-patch", user_dir, store, active_slug=None)

    assert len(staging_calls) == 10
    assert "version = 1" in (target_dir / "interface" / "top.gui").read_text(encoding="utf-8")


def test_deployed_patch_wins_conflict_in_world_index(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_process_status(monkeypatch)

    # Mod A and Mod B conflict on building_research_lab_1 (LIOS in common/buildings)
    mod_a_dir = tmp_path / "mods" / "mod_a"
    (mod_a_dir / "common/buildings").mkdir(parents=True)
    (mod_a_dir / "common/buildings/00_buildings.txt").write_text(
        "building_research_lab_1 = {\n\tcost = 200\n}\n",
        encoding="utf-8",
    )

    mod_b_dir = tmp_path / "mods" / "mod_b"
    (mod_b_dir / "common/buildings").mkdir(parents=True)
    (mod_b_dir / "common/buildings/zz_buildings.txt").write_text(
        "building_research_lab_1 = {\n\tcost = 400\n}\n",
        encoding="utf-8",
    )

    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch(name="Compat", slug="compat")
    ws.upsert_entry(
        "compat",
        PatchEntry(
            entry_id="b1",
            tier="object",
            category="common/buildings",
            key="building_research_lab_1",
            rule="LIOS",
            source_mod="Mod A",
            source_relpath="common/buildings/00_buildings.txt",
            target_filename="~zz_codex_compat.txt",
            content="building_research_lab_1 = {\n\tcost = 200\n}\n",
        ),
    )

    user_dir = tmp_path / "paradox_user"
    store = PlaysetStore(tmp_path / "playsets")
    store.save_playset(
        Playset(
            slug="active",
            name="Active",
            source="manual",
            updated_at="2026-12-14T00:00:00Z",
            items=[],
        )
    )
    deploy_patch(ws, "compat", user_dir, store, active_slug="active")

    patch_mod_file = user_dir / "mod" / "codex_patch_compat.mod"
    patch_desc = parse_descriptor_file(patch_mod_file, user_dir=user_dir)
    assert patch_desc.path is not None

    cache_dir = tmp_path / ".cache"
    man_a, _ = build_or_load_layer_manifest(cache_dir, "mod_a", mod_a_dir, None)
    man_b, _ = build_or_load_layer_manifest(cache_dir, "mod_b", mod_b_dir, None)
    man_p, _ = build_or_load_layer_manifest(cache_dir, "patch", patch_desc.path, None)

    layers = [
        VfsLayerInput(1, "mod/mod_a.mod", "Mod A", mod_a_dir, None, (), man_a),
        VfsLayerInput(2, "mod/mod_b.mod", "Mod B", mod_b_dir, None, (), man_b),
        VfsLayerInput(3, patch_desc.registry_id, patch_desc.name, patch_desc.path, None, (), man_p),
    ]
    idx = resolve_world_index(layers, compat_version="4.5")

    conflict = next(
        c for c in idx.conflicts if c.tier == "object" and c.key == "building_research_lab_1"
    )
    assert conflict.winner_layer == 3
    assert "~zz_codex_compat.txt" in conflict.resolution_reason


def test_deploy_patch_link_insertion_and_enforcement(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from stellaris_codex.model.types import ModDescriptor

    _clear_process_status(monkeypatch)
    ws = PatchWorkspace(tmp_path / "codex_patches")
    for slug, name in [
        ("linked", "Linked Patch"),
        ("unlinked", "Unlinked Patch"),
        ("dislink", "Disabled Link Patch"),
    ]:
        ws.create_patch(name=name, slug=slug)

    user_dir = tmp_path / "paradox_user"
    store = PlaysetStore(tmp_path / "playsets")
    store.save_playset(
        Playset(
            slug="main",
            name="Main",
            source="manual",
            updated_at="2026-12-14T00:00:00Z",
            items=[
                PlaysetItem(type="mod", registry_id="mod/t1.mod", enabled=True),
                PlaysetItem(type="mod", registry_id="mod/mid.mod", enabled=True),
                PlaysetItem(type="mod", registry_id="mod/t2.mod", enabled=True),
                PlaysetItem(type="mod", registry_id="mod/end.mod", enabled=True),
                PlaysetItem(type="mod", registry_id="mod/dis.mod", enabled=False),
            ],
        )
    )
    descs = {
        "mod/t1.mod": ModDescriptor(registry_id="mod/t1.mod", name="Target 1"),
        "mod/t2.mod": ModDescriptor(registry_id="mod/t2.mod", name="Target 2"),
        "mod/mid.mod": ModDescriptor(registry_id="mod/mid.mod", name="Mid"),
        "mod/end.mod": ModDescriptor(registry_id="mod/end.mod", name="End"),
        "mod/codex_patch_linked.mod": ModDescriptor(
            registry_id="mod/codex_patch_linked.mod", name="Linked Patch"
        ),
    }

    # First deploy of linked patch inserts immediately after lowest enabled target (t2)
    links = {
        "mod/codex_patch_linked.mod": ["mod/t1.mod", "mod/t2.mod"],
        "mod/codex_patch_dislink.mod": ["mod/dis.mod", "mod/missing.mod"],
    }
    res_linked = deploy_patch(
        ws, "linked", user_dir, store, active_slug="main", acyclic_links=links, descriptors=descs
    )
    assert res_linked["link_moves"] == []
    assert [it.registry_id for it in store.get_playset("main").items] == [
        "mod/t1.mod",
        "mod/mid.mod",
        "mod/t2.mod",
        "mod/codex_patch_linked.mod",
        "mod/end.mod",
        "mod/dis.mod",
    ]

    # Unlinked patch and patch linked only to disabled/missing targets append at bottom
    deploy_patch(
        ws, "unlinked", user_dir, store, active_slug="main", acyclic_links=links, descriptors=descs
    )
    deploy_patch(
        ws, "dislink", user_dir, store, active_slug="main", acyclic_links=links, descriptors=descs
    )
    assert [it.registry_id for it in store.get_playset("main").items][-2:] == [
        "mod/codex_patch_unlinked.mod",
        "mod/codex_patch_dislink.mod",
    ]

    # Re-deploy while already below target keeps position with no link_moves
    res_keep = deploy_patch(
        ws, "linked", user_dir, store, active_slug="main", acyclic_links=links, descriptors=descs
    )
    assert res_keep["link_moves"] == []

    # Move patch above target (with a filler so net position changes) and add a follower mod linked after the patch
    ps = store.get_playset("main")
    ps.items = [
        PlaysetItem(type="mod", registry_id="mod/after_patch.mod", enabled=True),
        PlaysetItem(type="mod", registry_id="mod/codex_patch_linked.mod", enabled=True),
        PlaysetItem(type="mod", registry_id="mod/filler.mod", enabled=True),
        PlaysetItem(type="mod", registry_id="mod/t2.mod", enabled=True),
    ]
    store.save_playset(ps)
    links_with_follower = {
        "mod/codex_patch_linked.mod": ["mod/t2.mod"],
        "mod/after_patch.mod": ["mod/codex_patch_linked.mod"],
    }
    # descriptors=None falls back to registry_id
    res_moved = deploy_patch(
        ws,
        "linked",
        user_dir,
        store,
        active_slug="main",
        acyclic_links=links_with_follower,
        descriptors=None,
    )
    assert [it.registry_id for it in store.get_playset("main").items] == [
        "mod/filler.mod",
        "mod/t2.mod",
        "mod/codex_patch_linked.mod",
        "mod/after_patch.mod",
    ]
    moved_ids = [m["registry_id"] for m in res_moved["link_moves"]]
    assert "mod/codex_patch_linked.mod" in moved_ids
    assert "mod/after_patch.mod" in moved_ids
    for m in res_moved["link_moves"]:
        assert m["mod_name"] == m["registry_id"]
        assert m["anchor_mod_name"] == m["anchor_registry_id"]
