"""Integration tests for Phase 2 frozen-mod core wiring."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from stellaris_codex.api.app import create_app
from stellaris_codex.api.error_log_capture import (
    build_error_log_report,
    capture_last_run_error_baseline,
)
from stellaris_codex.api.state import CodexState
from stellaris_codex.frozen_mods import (
    FROZEN_LAUNCH_GUARD_FILENAME,
    freeze_version,
    frozen_descriptor_filename,
    load_skipped_frozen_items,
    resolve_descriptors_for_playset,
    resolve_frozen_root,
    save_skipped_frozen_items,
)
from stellaris_codex.model.types import (
    GameVersionInfo,
    ModDescriptor,
    Playset,
    PlaysetItem,
    StellarisPaths,
)
from stellaris_codex.patch.deploy import deploy_patch, undeploy_patch
from stellaris_codex.patch.materializer import PatchEntry
from stellaris_codex.playsets.paradox_sync import (
    has_unapplied_changes,
    import_from_dlc_load,
    import_from_sqlite,
)
from stellaris_codex.playsets.saves import (
    AutoLinkCandidate,
    CampaignRecord,
    CampaignRecordsData,
    CampaignRecordStore,
    LastAppliedRecord,
    SaveMeta,
    apply_auto_link_candidates,
    build_campaign_playset_slug_and_name,
    resolve_campaign_match,
)
from stellaris_codex.validate.error_log import compute_staleness_warnings


def _make_mod(
    root: Path,
    name: str,
    relpath: str,
    content: str,
    *,
    registry_id: str,
    dependencies: tuple[str, ...] = (),
) -> ModDescriptor:
    root.mkdir(parents=True, exist_ok=True)
    target = root / relpath
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    desc_text = f'name="{name}"\nsupported_version="3.14.*"\n'
    (root / "descriptor.mod").write_text(desc_text, encoding="utf-8")
    return ModDescriptor(
        registry_id=registry_id,
        name=name,
        path=root,
        supported_version="3.14.*",
        dependencies=dependencies,
    )


def _make_playset(
    slug: str,
    name: str,
    *,
    source: str = "codex",
    updated_at: str = "2027-01-01T00:00:00Z",
    items: list[PlaysetItem] | None = None,
    finalized: bool = False,
    finalized_game_version: str | None = None,
    missing_dep_override_patch_ids: list[str] | None = None,
) -> Playset:
    return Playset(
        slug=slug,
        name=name,
        source=source,
        updated_at=updated_at,
        items=list(items or []),
        finalized=finalized,
        finalized_game_version=finalized_game_version,
        missing_dep_override_patch_ids=list(missing_dep_override_patch_ids or []),
    )


def _setup_state(tmp_path: Path, *, raw_version: str = "v3.14.1") -> tuple[CodexState, Path, Path]:
    game_dir = tmp_path / "game"
    user_dir = tmp_path / "user"
    data_root = tmp_path / "data"
    workshop_dir = tmp_path / "workshop"
    (game_dir / "common" / "traits").mkdir(parents=True, exist_ok=True)
    (game_dir / "common" / "traits" / "00_vanilla.txt").write_text(
        "trait_vanilla = { cost = 1 }\n", encoding="utf-8"
    )
    (user_dir / "mod").mkdir(parents=True, exist_ok=True)
    (user_dir / "logs").mkdir(parents=True, exist_ok=True)
    data_root.mkdir(parents=True, exist_ok=True)
    workshop_dir.mkdir(parents=True, exist_ok=True)

    paths = StellarisPaths(
        game_dir=game_dir,
        user_dir=user_dir,
        workshop_dir=workshop_dir,
        game_version=GameVersionInfo(
            version="3.14.1",
            mods_compatibility_version="3.14",
            raw_version=raw_version,
        ),
    )
    state = CodexState(paths=paths, data_root=data_root, defer_index=True)
    return state, user_dir, workshop_dir


def test_resolve_descriptors_for_playset_handles_valid_and_broken_refs(tmp_path: Path) -> None:
    store_root = tmp_path / "frozen"
    mod_dir = tmp_path / "ws" / "111"
    live_desc = _make_mod(
        mod_dir,
        "Alpha Mod",
        "common/traits/01_alpha.txt",
        "trait_alpha = { cost = 1 }\n",
        registry_id="mod/ugc_111.mod",
    )
    snap = freeze_version(
        mod_dir,
        kind="workshop",
        store_key="111",
        base_descriptor=live_desc,
        store_root=store_root,
    )
    # Delete live mod folder — pinned item should still resolve from snapshot.
    import shutil

    shutil.rmtree(mod_dir)

    ps_ok = _make_playset(
        slug="ok",
        name="OK",
        items=[
            PlaysetItem(
                type="mod",
                registry_id="mod/ugc_111.mod",
                enabled=True,
                frozen_ref=snap.version.frozen_ref,
            )
        ],
    )
    resolved, warnings = resolve_descriptors_for_playset(ps_ok, {}, store_root)
    assert warnings == []
    assert "mod/ugc_111.mod" in resolved
    assert resolved["mod/ugc_111.mod"].path == snap.version.snapshot_dir / "content"

    # Missing snapshot, malformed frozen_ref, mismatched store_key, and corrupt meta.json
    # must all be excluded from resolved map (never falling back to live) with a warning.
    live_fallback = ModDescriptor(
        registry_id="mod/ugc_222.mod", name="Live 222", path=tmp_path / "live222"
    )
    # Create corrupt meta.json snapshot for 333
    corrupt_dir = store_root / "333" / "0123456789ab"
    corrupt_dir.mkdir(parents=True, exist_ok=True)
    (corrupt_dir / "meta.json").write_text("{not valid json", encoding="utf-8")
    live_333 = ModDescriptor(
        registry_id="mod/ugc_333.mod", name="Live 333", path=tmp_path / "live333"
    )

    ps_bad = _make_playset(
        slug="bad",
        name="Bad",
        items=[
            PlaysetItem(
                type="mod",
                registry_id="mod/ugc_222.mod",
                enabled=True,
                frozen_ref="222/deadbeefdead",
            ),
            PlaysetItem(
                type="mod",
                registry_id="mod/ugc_444.mod",
                enabled=True,
                frozen_ref="not-a-valid-ref",
            ),
            PlaysetItem(
                type="mod",
                registry_id="mod/ugc_555.mod",
                enabled=True,
                frozen_ref=snap.version.frozen_ref,  # store_key 111 != 555
            ),
            PlaysetItem(
                type="mod",
                registry_id="mod/ugc_333.mod",
                enabled=True,
                frozen_ref="333/0123456789ab",
            ),
        ],
    )
    live_map = {
        "mod/ugc_222.mod": live_fallback,
        "mod/ugc_333.mod": live_333,
        "mod/ugc_444.mod": ModDescriptor(registry_id="mod/ugc_444.mod", name="Live 444"),
        "mod/ugc_555.mod": ModDescriptor(registry_id="mod/ugc_555.mod", name="Live 555"),
    }
    resolved_bad, bad_warnings = resolve_descriptors_for_playset(ps_bad, live_map, store_root)
    assert resolved_bad == {}
    assert len(bad_warnings) == 4


def test_resolve_active_switches_between_live_and_two_frozen_digests(tmp_path: Path) -> None:
    state, _user_dir, workshop_dir = _setup_state(tmp_path)
    store_root, _ = resolve_frozen_root(state.data_root)

    mod_dir = workshop_dir / "12345"
    reg_id = "mod/ugc_12345.mod"
    rel = "common/traits/01_test.txt"

    desc_v1 = _make_mod(mod_dir, "Test Mod", rel, "trait_v1 = { cost = 1 }\n", registry_id=reg_id)
    snap_v1 = freeze_version(
        mod_dir, kind="workshop", store_key="12345", base_descriptor=desc_v1, store_root=store_root
    )

    desc_v2 = _make_mod(mod_dir, "Test Mod", rel, "trait_v2 = { cost = 2 }\n", registry_id=reg_id)
    snap_v2 = freeze_version(
        mod_dir, kind="workshop", store_key="12345", base_descriptor=desc_v2, store_root=store_root
    )
    assert snap_v1.version.digest != snap_v2.version.digest

    # Live now has v3
    desc_live = _make_mod(mod_dir, "Test Mod", rel, "trait_v3 = { cost = 3 }\n", registry_id=reg_id)
    state.descriptor_map = {reg_id: desc_live}

    def _object_keys_for_active() -> set[str]:
        return {
            key
            for (cat, key) in state.world_index.winning_objects
            if cat == "common/traits" and key in {"trait_v1", "trait_v2", "trait_v3"}
        }

    # 1. Live
    ps_live = _make_playset(
        slug="test-ps",
        name="Test PS",
        items=[PlaysetItem(type="mod", registry_id=reg_id, enabled=True, frozen_ref=None)],
    )
    state.store.save_playset(ps_live)
    state.active_slug = "test-ps"
    state.resolve_active()
    assert _object_keys_for_active() == {"trait_v3"}

    # 2. Switch to frozen v1
    ps_v1 = _make_playset(
        slug="test-ps",
        name="Test PS",
        items=[
            PlaysetItem(
                type="mod",
                registry_id=reg_id,
                enabled=True,
                frozen_ref=snap_v1.version.frozen_ref,
            )
        ],
    )
    state.store.save_playset(ps_v1)
    state.resolve_active()
    assert _object_keys_for_active() == {"trait_v1"}

    # 3. Switch to frozen v2
    ps_v2 = _make_playset(
        slug="test-ps",
        name="Test PS",
        items=[
            PlaysetItem(
                type="mod",
                registry_id=reg_id,
                enabled=True,
                frozen_ref=snap_v2.version.frozen_ref,
            )
        ],
    )
    state.store.save_playset(ps_v2)
    state.resolve_active()
    assert _object_keys_for_active() == {"trait_v2"}

    # 4. Back to Live
    state.store.save_playset(ps_live)
    state.resolve_active()
    assert _object_keys_for_active() == {"trait_v3"}


def test_game_version_drift_warning_in_status_payload(tmp_path: Path) -> None:
    state, _user_dir, _ws = _setup_state(tmp_path, raw_version="v3.14.2")
    ps = _make_playset(
        slug="fin",
        name="Finalized",
        finalized=True,
        finalized_game_version="v3.14.1",
        items=[],
    )
    state.store.save_playset(ps)
    state.active_slug = "fin"
    state.resolve_active()
    status = state.status_payload()
    assert status["game_version_drift_warning"] is not None
    assert "v3.14.1" in status["game_version_drift_warning"]
    assert "v3.14.2" in status["game_version_drift_warning"]
    assert any("v3.14.1" in w and "v3.14.2" in w for w in status["parse_warnings"])

    # No warning when finalized_game_version is None
    ps.finalized_game_version = None
    state.store.save_playset(ps)
    state.resolve_active()
    status_none = state.status_payload()
    assert status_none["game_version_drift_warning"] is None

    # No warning when installed game_version is None
    state.paths = replace(state.paths, game_version=None)
    ps.finalized_game_version = "v3.14.1"
    state.store.save_playset(ps)
    state.resolve_active()
    status_no_gv = state.status_payload()
    assert status_no_gv["game_version_drift_warning"] is None


def test_auto_disable_missing_dep_patches_skips_finalized(tmp_path: Path) -> None:
    state, _user_dir, ws = _setup_state(tmp_path)
    patch_dir = ws / "codex_patch_mypatch"
    patch_desc = _make_mod(
        patch_dir,
        "My Patch",
        "common/traits/01_patch.txt",
        "trait_p = { cost = 1 }\n",
        registry_id="mod/codex_patch_mypatch.mod",
        dependencies=("Missing Dependency Mod",),
    )
    state.descriptor_map = {patch_desc.registry_id: patch_desc}

    # Finalized playset must stay untouched.
    ps_fin = _make_playset(
        slug="fin",
        name="Fin",
        finalized=True,
        missing_dep_override_patch_ids=["mod/codex_patch_mypatch.mod"],
        items=[PlaysetItem(type="mod", registry_id=patch_desc.registry_id, enabled=True)],
    )
    state.store.save_playset(ps_fin)
    state.active_slug = "fin"
    assert state._maybe_auto_disable_missing_dep_patches() == []
    reloaded_fin = state.store.get_playset("fin")
    assert reloaded_fin.items[0].enabled is True
    assert reloaded_fin.missing_dep_override_patch_ids == ["mod/codex_patch_mypatch.mod"]

    # Unfinalized playset with pinned dependency resolves dependency from snapshot.
    store_root, _ = resolve_frozen_root(state.data_root)
    dep_dir = ws / "999"
    dep_desc = _make_mod(
        dep_dir,
        "Missing Dependency Mod",
        "common/traits/01_dep.txt",
        "trait_d = { cost = 1 }\n",
        registry_id="mod/ugc_999.mod",
    )
    snap = freeze_version(
        dep_dir, kind="workshop", store_key="999", base_descriptor=dep_desc, store_root=store_root
    )
    import shutil

    shutil.rmtree(dep_dir)

    ps_unfin = _make_playset(
        slug="unfin",
        name="Unfin",
        finalized=False,
        items=[
            PlaysetItem(
                type="mod",
                registry_id=dep_desc.registry_id,
                enabled=True,
                frozen_ref=snap.version.frozen_ref,
            ),
            PlaysetItem(type="mod", registry_id=patch_desc.registry_id, enabled=True),
        ],
    )
    state.store.save_playset(ps_unfin)
    state.active_slug = "unfin"
    assert state._maybe_auto_disable_missing_dep_patches() == []
    reloaded_unfin = state.store.get_playset("unfin")
    assert reloaded_unfin.items[1].enabled is True


def test_patch_deploy_undeploy_and_delete_guard_with_finalized_playset(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(
        "stellaris_codex.patch.deploy.get_paradox_process_status",
        lambda: {"blocked_apply": False},
    )
    state, user_dir, _ws = _setup_state(tmp_path)
    state.workspace.create_patch(name="Alpha Patch", slug="alpha")
    entry = PatchEntry(
        entry_id="e1",
        tier="file",
        category="common/traits",
        key="01_alpha.txt",
        rule="LOAD_ORDER",
        conflict_id=None,
        source_mod="vanilla",
        source_relpath="common/traits/01_alpha.txt",
        target_filename="common/traits/01_alpha.txt",
        content_kind="text",
        local_vars={},
        content="trait_a = { cost = 1 }\n",
    )
    state.workspace.upsert_entry("alpha", entry)
    reg_id = "mod/codex_patch_alpha.mod"

    # Initial deploy into non-finalized playset to freeze it.
    ps_live = _make_playset(slug="fin-ps", name="Fin PS", items=[])
    state.store.save_playset(ps_live)
    state.active_slug = "fin-ps"
    deploy_patch(state.workspace, "alpha", user_dir, state.store, "fin-ps")

    store_root, _ = resolve_frozen_root(state.data_root)
    live_patch_dir = user_dir / "mod" / "codex_patch_alpha"
    patch_desc = ModDescriptor(registry_id=reg_id, name="Alpha Patch", path=live_patch_dir)
    snap = freeze_version(
        live_patch_dir,
        kind="patch",
        store_key="patch_alpha",
        base_descriptor=patch_desc,
        store_root=store_root,
    )

    # Finalize playset pinning the patch snapshot.
    ps_fin = state.store.get_playset("fin-ps")
    ps_fin.finalized = True
    ps_fin.items[0].frozen_ref = snap.version.frozen_ref
    state.store.save_playset(ps_fin)

    # Edit patch and redeploy while finalized playset is active.
    entry.content = "trait_a = { cost = 99 }\n"
    state.workspace.upsert_entry("alpha", entry)
    dep_res = deploy_patch(state.workspace, "alpha", user_dir, state.store, "fin-ps")
    assert dep_res["finalized_playsets_keeping_frozen"] == ["fin-ps"]
    assert "cost = 99" in (live_patch_dir / "common" / "traits" / "01_alpha.txt").read_text(
        encoding="utf-8"
    )
    assert "cost = 1" in (
        snap.version.snapshot_dir / "content" / "common" / "traits" / "01_alpha.txt"
    ).read_text(encoding="utf-8")
    reloaded = state.store.get_playset("fin-ps")
    assert reloaded.items[0].frozen_ref == snap.version.frozen_ref

    # DELETE /api/patches/alpha must return 409 naming the finalized playset.
    app = create_app(
        paths=state.paths,
        data_root=state.data_root,
        defer_index=False,
        allowed_hosts=["testserver"],
    )
    client = TestClient(app, headers={"X-Codex-Request": "1"})
    resp = client.delete("/api/patches/alpha?undeploy=true")
    assert resp.status_code == 409, resp.text
    assert "fin-ps" in resp.json()["detail"]

    # Undeploy removes live copy only, leaving finalized playset and snapshot intact.
    undep_res = undeploy_patch(state.workspace, "alpha", user_dir, state.store, "fin-ps")
    assert undep_res["finalized_playsets_keeping_frozen"] == ["fin-ps"]
    assert not live_patch_dir.exists()
    assert (snap.version.snapshot_dir / "content").is_dir()
    assert len(state.store.get_playset("fin-ps").items) == 1

    # Unfinalize playset, but keep campaign record pinning patch -> still 409!
    reloaded.finalized = False
    state.store.save_playset(reloaded, allow_finalized_mutation=True)
    cstore = CampaignRecordStore(state.data_root)
    cstore.save(
        CampaignRecordsData(
            campaigns={
                "my_campaign": CampaignRecord(
                    playset_slug="fin-ps",
                    campaign_playset_slug="fin-ps",
                    applied_at=1.0,
                    recorded_at=2.0,
                    enabled_mod_ids=[reg_id],
                    mod_names={reg_id: "Alpha Patch"},
                    frozen_refs={reg_id: snap.version.frozen_ref},
                )
            }
        )
    )
    resp2 = client.delete("/api/patches/alpha")
    assert resp2.status_code == 409
    assert "my_campaign" in resp2.json()["detail"]


def test_has_unapplied_changes_and_imports_reverse_map_frozen_ids(tmp_path: Path) -> None:
    user_dir = tmp_path / "user"
    user_dir.mkdir(parents=True, exist_ok=True)
    digest_a = "aaaaaaaaaaaa"
    digest_b = "bbbbbbbbbbbb"
    frozen_id_a = f"mod/{frozen_descriptor_filename('111', digest_a)}"
    frozen_id_b = f"mod/{frozen_descriptor_filename('111', digest_b)}"

    ps = _make_playset(
        slug="ps",
        name="PS",
        items=[
            PlaysetItem(
                type="mod",
                registry_id="mod/ugc_111.mod",
                enabled=True,
                frozen_ref=f"111/{digest_a}",
            )
        ],
    )
    (user_dir / "dlc_load.json").write_text(
        json.dumps({"enabled_mods": [frozen_id_a]}), encoding="utf-8"
    )
    assert has_unapplied_changes(ps, user_dir) is False

    (user_dir / "dlc_load.json").write_text(
        json.dumps({"enabled_mods": [frozen_id_b]}), encoding="utf-8"
    )
    assert has_unapplied_changes(ps, user_dir) is True

    # import_from_dlc_load reverse-maps frozen IDs to base + frozen_ref
    imported_dlc = import_from_dlc_load(user_dir, slug="imp-dlc")
    assert len(imported_dlc.items) == 1
    assert imported_dlc.items[0].registry_id == "mod/ugc_111.mod"
    assert imported_dlc.items[0].frozen_ref == f"111/{digest_b}"

    # import_from_sqlite reverse-maps frozen IDs to base + frozen_ref
    db_path = user_dir / "launcher-v2.sqlite"
    con = sqlite3.connect(db_path)
    con.execute(
        "CREATE TABLE playsets (id TEXT, name TEXT, isActive INTEGER, loadOrder TEXT, createdOn INTEGER)"
    )
    con.execute("CREATE TABLE mods (id TEXT, gameRegistryId TEXT)")
    con.execute(
        "CREATE TABLE playsets_mods (playsetId TEXT, modId TEXT, enabled INTEGER, position INTEGER)"
    )
    con.execute("INSERT INTO playsets VALUES ('p1', 'Launcher PS', 1, 'CUSTOM', 100)")
    con.execute("INSERT INTO mods VALUES ('m1', ?)", (frozen_id_a,))
    con.execute("INSERT INTO playsets_mods VALUES ('p1', 'm1', 1, 0)")
    con.commit()
    con.close()

    imported_sql = import_from_sqlite(user_dir, slug="imp-sql")
    assert len(imported_sql.items) == 1
    assert imported_sql.items[0].registry_id == "mod/ugc_111.mod"
    assert imported_sql.items[0].frozen_ref == f"111/{digest_a}"


def test_error_log_capture_and_staleness_with_frozen_mods(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "stellaris_codex.api.error_log_capture.resolve_paradox_status_fn",
        lambda: lambda: {"blocked_apply": False},
    )
    state, user_dir, ws = _setup_state(tmp_path)
    store_root, _ = resolve_frozen_root(state.data_root)
    mod_dir = ws / "777"
    reg_id = "mod/ugc_777.mod"
    live_desc = _make_mod(
        mod_dir,
        "Frozen Err Mod",
        "common/traits/01_err.txt",
        "trait_err = { cost = 1 }\n",
        registry_id=reg_id,
    )
    snap = freeze_version(
        mod_dir, kind="workshop", store_key="777", base_descriptor=live_desc, store_root=store_root
    )
    frozen_launcher_id = f"mod/{frozen_descriptor_filename('777', snap.version.digest)}"
    ps = _make_playset(
        slug="frozen-err",
        name="Frozen Err",
        finalized=True,
        items=[
            PlaysetItem(
                type="mod",
                registry_id=reg_id,
                enabled=True,
                frozen_ref=snap.version.frozen_ref,
            )
        ],
    )
    state.store.save_playset(ps)
    state.active_slug = "frozen-err"
    state.resolve_active()

    dlc_path = user_dir / "dlc_load.json"
    dlc_path.write_text(json.dumps({"enabled_mods": [frozen_launcher_id]}), encoding="utf-8")
    now = time.time()
    os.utime(dlc_path, (now - 10, now - 10))

    err_path = user_dir / "logs" / "error.log"
    frozen_file = (
        snap.version.snapshot_dir / "content" / "common" / "traits" / "01_err.txt"
    ).as_posix()
    err_path.write_text(
        f'[12:00:00][trigger.cpp:100]: Bad trait in file: "{frozen_file}" line: 1\n',
        encoding="utf-8",
    )
    os.utime(err_path, (now, now))

    captured_slug = capture_last_run_error_baseline(state, already_checked_idle=True)
    assert captured_slug == "frozen-err"
    rec = state.error_baseline_store.load("frozen-err")
    assert rec.last_run is not None
    # Stored owner_enabled must use base registry IDs, not codex_frozen_* IDs.
    assert rec.last_run.enabled_mod_ids == [reg_id]

    report = build_error_log_report(state, compare="all")
    assert report["log_available"] is True
    assert any(e["relpath"] == "common/traits/01_err.txt" for e in report["knock_on_entries"]) or any(
        any(e["relpath"] == "common/traits/01_err.txt" for e in g["entries"])
        for g in report["mod_groups"]
    )

    # Staleness check skips live patch-folder / deploy-state checks for pinned patch items.
    patch_reg_id = "mod/codex_patch_mypatch.mod"
    ps_patch = _make_playset(
        slug="ps-patch",
        name="PS Patch",
        items=[
            PlaysetItem(
                type="mod",
                registry_id=patch_reg_id,
                enabled=True,
                frozen_ref="patch_mypatch/aaaaaaaaaaaa",
            )
        ],
    )
    warnings = compute_staleness_warnings(
        user_dir,
        error_log_mtime=now - 100,
        playset=ps_patch,
        descriptors={},
        patches=[
            {
                "slug": "mypatch",
                "name": "My Patch",
                "registry_id": patch_reg_id,
                "entry_count": 3,
                "last_deployed_sha": None,
                "latest_sha": "abc123",
            }
        ],
        missing_mod_paths=(),
    )
    assert not any(w.code in ("patch_undeployed", "patch_deployed_after_log") for w in warnings)


def test_campaign_records_frozen_refs_and_resolution(tmp_path: Path) -> None:
    store = CampaignRecordStore(tmp_path)
    last_app = LastAppliedRecord(
        playset_slug="main",
        applied_at=100.0,
        enabled_mod_ids=["mod/ugc_111.mod"],
        mod_names={"mod/ugc_111.mod": "Mod A"},
        frozen_refs={"mod/ugc_111.mod": "111/aaaaaaaaaaaa"},
    )
    data = CampaignRecordsData(last_applied=last_app)
    changed = apply_auto_link_candidates(
        data,
        [AutoLinkCandidate(campaign_dir="camp1", source_applied_at=100.0, source_record=last_app)],
        {"camp1"},
        now_epoch=200.0,
    )
    assert changed is True
    assert data.campaigns["camp1"].frozen_refs == {"mod/ugc_111.mod": "111/aaaaaaaaaaaa"}

    store.save(data)
    loaded = store.load()
    assert loaded.last_applied is not None
    assert loaded.last_applied.frozen_refs == {"mod/ugc_111.mod": "111/aaaaaaaaaaaa"}
    assert loaded.campaigns["camp1"].frozen_refs == {"mod/ugc_111.mod": "111/aaaaaaaaaaaa"}

    # Pre-Finalize record with no pins reuses finalized playset and sets adopt_playset_pins=True.
    ps_fin = _make_playset(
        slug="main",
        name="Main",
        finalized=True,
        items=[
            PlaysetItem(
                type="mod",
                registry_id="mod/ugc_111.mod",
                enabled=True,
                frozen_ref="111/aaaaaaaaaaaa",
            )
        ],
    )
    pre_fin_data = CampaignRecordsData(
        campaigns={
            "camp1": CampaignRecord(
                playset_slug="main",
                campaign_playset_slug="main",
                applied_at=100.0,
                recorded_at=200.0,
                enabled_mod_ids=["mod/ugc_111.mod"],
                mod_names={"mod/ugc_111.mod": "Mod A"},
                frozen_refs={},
            )
        }
    )
    meta = SaveMeta(
        campaign_dir="camp1",
        save_filename="autosave.sav",
        save_stem="autosave",
        empire_name="Terrans",
        in_game_date="2200.01.01",
        game_version="3.14.1",
        ironman=False,
        mod_names=("Mod A",),
        mtime_epoch=250.0,
    )
    descs = {"mod/ugc_111.mod": ModDescriptor(registry_id="mod/ugc_111.mod", name="Mod A")}
    res_adopt = resolve_campaign_match(meta, pre_fin_data, [ps_fin], ps_fin, descs)
    assert res_adopt.match_kind == "recorded_playset"
    assert res_adopt.matched_playset_slug == "main"
    assert res_adopt.adopt_playset_pins is True
    assert res_adopt.target_frozen_refs == {"mod/ugc_111.mod": "111/aaaaaaaaaaaa"}

    # Record with conflicting pin must NOT reuse that playset.
    conflict_data = CampaignRecordsData(
        campaigns={
            "camp1": CampaignRecord(
                playset_slug="main",
                campaign_playset_slug="main",
                applied_at=100.0,
                recorded_at=200.0,
                enabled_mod_ids=["mod/ugc_111.mod"],
                mod_names={"mod/ugc_111.mod": "Mod A"},
                frozen_refs={"mod/ugc_111.mod": "111/bbbbbbbbbbbb"},
            )
        }
    )
    res_conflict = resolve_campaign_match(meta, conflict_data, [ps_fin], ps_fin, descs)
    assert res_conflict.match_kind == "recorded_order"
    assert res_conflict.matched_playset_slug is None
    assert res_conflict.adopt_playset_pins is False
    assert res_conflict.target_frozen_refs == {"mod/ugc_111.mod": "111/bbbbbbbbbbbb"}

    # build_campaign_playset_slug_and_name mints a new slug when existing binding is finalized.
    bound_fin = _make_playset(slug="campaign-camp1", name="Terrans (campaign)", source="campaign", finalized=True)
    slug, name = build_campaign_playset_slug_and_name(
        "camp1",
        "Terrans",
        [bound_fin],
        lambda base: f"{base}-2",
        existing_binding="campaign-camp1",
    )
    assert slug == "campaign-camp1-2"
    assert name != bound_fin.name


def test_skipped_frozen_items_guard_round_trip_and_fail_closed(tmp_path: Path) -> None:
    assert load_skipped_frozen_items(tmp_path) == []

    save_skipped_frozen_items(tmp_path, ["mod/ugc_111.mod"])
    assert load_skipped_frozen_items(tmp_path) == ["mod/ugc_111.mod"]

    save_skipped_frozen_items(tmp_path, [])
    assert not (tmp_path / FROZEN_LAUNCH_GUARD_FILENAME).exists()
    assert load_skipped_frozen_items(tmp_path) == []

    # Corrupt guard file fails closed.
    (tmp_path / FROZEN_LAUNCH_GUARD_FILENAME).write_text("{corrupt", encoding="utf-8")
    blocked = load_skipped_frozen_items(tmp_path)
    assert len(blocked) == 1
    assert "unreadable" in blocked[0].lower()
