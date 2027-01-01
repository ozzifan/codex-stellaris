"""API tests for GET /api/mods/files and POST /api/patches/{slug}/entries/from-mod."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from stellaris_codex.api import routers as api_routers
from stellaris_codex.api.app import create_app
from stellaris_codex.env import discover_paths
from stellaris_codex.patch.materializer import PatchEntry
from stellaris_codex.patch.staleness import auto_disable_patches_with_missing_sources


def _setup_env(tmp_path: Path) -> tuple[Path, Path, Path, Path, Path]:
    game = tmp_path / "game"
    user = tmp_path / "user"
    data = tmp_path / "data"
    (game / "common" / "buildings").mkdir(parents=True)
    (game / "launcher-settings.json").write_text(
        json.dumps({"version": "4.5.4", "rawVersion": "v4.5.4", "modsCompatibilityVersion": "4.5"}),
        encoding="utf-8",
    )
    (game / "common" / "buildings" / "00_b.txt").write_text("b_1 = { cost = 100 }\n", encoding="utf-8")

    # Active loose mod
    mod1_root = tmp_path / "ws" / "111"
    (mod1_root / "common" / "buildings").mkdir(parents=True)
    (mod1_root / "common" / "buildings" / "01_active.txt").write_text(
        "b_1 = { cost = 200 }\n", encoding="utf-8"
    )
    (mod1_root / "gfx" / "interface").mkdir(parents=True)
    (mod1_root / "gfx" / "interface" / "icon.dds").write_bytes(b"DDS \x00\xff\xfe\x80")
    (mod1_root / "common" / "cp1252.txt").write_bytes(b"\x93smart quotes\x94")
    (mod1_root / "descriptor.mod").write_text('name="ActiveMod"\nversion="1.0"\n', encoding="utf-8")
    (mod1_root / ".git").mkdir()
    (mod1_root / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (mod1_root / "__MACOSX" / "common").mkdir(parents=True)
    (mod1_root / "__MACOSX" / "common" / "junk.txt").write_text("junk\n", encoding="utf-8")
    (mod1_root / "common" / "thumbs.db").write_bytes(b"\x00\x01")

    # Disabled loose mod (for non-indexed disk walk & no-source-tracking test)
    mod2_root = tmp_path / "ws" / "222"
    (mod2_root / "common" / "traits").mkdir(parents=True)
    (mod2_root / "common" / "traits" / "t_disabled.txt").write_text(
        "trait_disabled = {}\n", encoding="utf-8"
    )
    (mod2_root / "common" / "traits" / "t_other.txt").write_text(
        "trait_other = {}\n", encoding="utf-8"
    )
    (mod2_root / "gfx" / "models").mkdir(parents=True)
    (mod2_root / "gfx" / "models" / "ship.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (mod2_root / "descriptor.mod").write_text('name="DisabledLoose"\nversion="1.0"\n', encoding="utf-8")

    # Disabled archive mods (.zip and .bin)
    zip_path = tmp_path / "ws" / "333.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("descriptor.mod", 'name="DisabledZip"\nversion="1.0"\n')
        zf.writestr("common/edicts/e_zip.txt", "edict_zip = {}\n")
        zf.writestr(".hidden/secret.txt", "nope\n")
        zf.writestr("gfx/pic.dds", b"DDS \x99")

    bin_path = tmp_path / "ws" / "444.bin"
    with zipfile.ZipFile(bin_path, "w") as zf:
        zf.writestr("descriptor.mod", 'name="DisabledBin"\nversion="1.0"\n')
        zf.writestr("common/relics/r_bin.txt", "relic_bin = {}\n")

    (user / "mod").mkdir(parents=True)
    (user / "mod" / "ugc_111.mod").write_text(
        f'name="ActiveMod"\npath="{mod1_root.as_posix()}"\nremote_file_id="111"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    (user / "mod" / "ugc_222.mod").write_text(
        f'name="DisabledLoose"\npath="{mod2_root.as_posix()}"\nremote_file_id="222"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    (user / "mod" / "ugc_333.mod").write_text(
        f'name="DisabledZip"\narchive="{zip_path.as_posix()}"\nremote_file_id="333"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    (user / "mod" / "ugc_444.mod").write_text(
        f'name="DisabledBin"\narchive="{bin_path.as_posix()}"\nremote_file_id="444"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    (user / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": ["mod/ugc_111.mod"]}),
        encoding="utf-8",
    )
    return game, user, data, mod1_root, mod2_root


def _make_client(game: Path, user: Path, data: Path) -> tuple[TestClient, object]:
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    return client, app.state.codex


def test_list_mod_files_manifest_disk_archive_filters_and_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    game, user, data, _mod1_root, _mod2_root = _setup_env(tmp_path)
    client, state = _make_client(game, user, data)

    # 1. Active indexed layer served from state.mod_manifests (disk walker must not be called)
    def fail_disk(_desc: object) -> list[tuple[str, int]]:
        raise AssertionError("disk walker should not be called for active indexed manifest")

    monkeypatch.setattr(api_routers.playsets, "_list_mod_files_from_disk", fail_disk)
    r_active = client.get("/api/mods/files", params={"registry_id": "mod/ugc_111.mod"})
    assert r_active.status_code == 200
    body = r_active.json()
    assert body["registry_id"] == "mod/ugc_111.mod"
    rels = [f["relpath"] for f in body["files"]]
    assert "common/buildings/01_active.txt" in rels
    assert "gfx/interface/icon.dds" in rels
    assert "descriptor.mod" not in rels
    assert ".git/config" not in rels
    assert "__MACOSX/common/junk.txt" not in rels
    assert "common/thumbs.db" not in rels
    by_rel = {f["relpath"]: f for f in body["files"]}
    assert by_rel["common/buildings/01_active.txt"]["is_text"] is True
    assert by_rel["gfx/interface/icon.dds"]["is_text"] is False

    # Restore real disk walker for non-indexed mods
    monkeypatch.undo()

    # 2. Non-indexed loose folder walked on disk, with search + limit + truncated
    r_loose = client.get("/api/mods/files", params={"registry_id": "mod/ugc_222.mod"})
    assert r_loose.status_code == 200
    loose_rels = [f["relpath"] for f in r_loose.json()["files"]]
    assert loose_rels == [
        "common/traits/t_disabled.txt",
        "common/traits/t_other.txt",
        "gfx/models/ship.png",
    ]
    assert {f["relpath"]: f["is_text"] for f in r_loose.json()["files"]}["gfx/models/ship.png"] is False

    r_search = client.get(
        "/api/mods/files", params={"registry_id": "mod/ugc_222.mod", "search": "TRAITS"}
    )
    assert r_search.status_code == 200
    assert r_search.json()["total_count"] == 2
    assert r_search.json()["truncated"] is False

    r_lim = client.get("/api/mods/files", params={"registry_id": "mod/ugc_222.mod", "limit": 1})
    assert r_lim.status_code == 200
    assert r_lim.json()["total_count"] == 3
    assert r_lim.json()["truncated"] is True
    assert len(r_lim.json()["files"]) == 1

    # 3. Non-indexed .zip and .bin archives walked on disk
    r_zip = client.get("/api/mods/files", params={"registry_id": "mod/ugc_333.mod"})
    assert r_zip.status_code == 200
    assert [f["relpath"] for f in r_zip.json()["files"]] == [
        "common/edicts/e_zip.txt",
        "gfx/pic.dds",
    ]
    r_bin = client.get("/api/mods/files", params={"registry_id": "mod/ugc_444.mod"})
    assert r_bin.status_code == 200
    assert [f["relpath"] for f in r_bin.json()["files"]] == ["common/relics/r_bin.txt"]

    # 4. Unknown mod -> 404
    assert client.get("/api/mods/files", params={"registry_id": "mod/missing.mod"}).status_code == 404

    # 5. Missing/invalid pinned frozen snapshot -> 409 (never falls back to live descriptor)
    ps = state.get_active_playset()
    ps.items[0].frozen_ref = "111/" + ("f" * 12)
    state.store.save_playset(ps, create_auto_snapshot=False)
    r_frozen = client.get("/api/mods/files", params={"registry_id": "mod/ugc_111.mod"})
    assert r_frozen.status_code == 409


def test_from_mod_text_binary_disabled_source_and_duplicates(tmp_path: Path) -> None:
    game, user, data, mod1_root, _mod2_root = _setup_env(tmp_path)
    client, state = _make_client(game, user, data)

    created = client.post("/api/patches", json={"name": "Whole File Patch", "slug": "wf-patch"})
    assert created.status_code == 200

    # 1. Active text file: sets tier="file", rule="LOAD_ORDER", source tracking & exact entry_id
    r_txt = client.post(
        "/api/patches/wf-patch/entries/from-mod",
        json={
            "source_registry_id": "mod/ugc_111.mod",
            "source_relpath": "common/buildings/01_active.txt",
        },
    )
    assert r_txt.status_code == 200
    e_txt = r_txt.json()["entry"]
    assert r_txt.json()["replaced"] is False
    expected_cat = "common/buildings"
    expected_key = "common/buildings/01_active.txt"
    expected_id = hashlib.sha256(f"file:{expected_cat}:{expected_key}".encode("utf-8")).hexdigest()[:16]
    raw_txt = (mod1_root / "common" / "buildings" / "01_active.txt").read_bytes()
    assert e_txt["entry_id"] == expected_id
    assert e_txt["tier"] == "file"
    assert e_txt["rule"] == "LOAD_ORDER"
    assert e_txt["target_filename"] == "common/buildings/01_active.txt"
    assert e_txt["content_kind"] == "text"
    assert e_txt["source_registry_id"] == "mod/ugc_111.mod"
    assert e_txt["source_hash"] == hashlib.sha256(raw_txt).hexdigest()

    # 2. Invalid UTF-8 (CP1252) file stored verbatim as binary blob (NO CP1252 fallback)
    r_bin = client.post(
        "/api/patches/wf-patch/entries/from-mod",
        json={
            "source_registry_id": "mod/ugc_111.mod",
            "source_relpath": "common/cp1252.txt",
        },
    )
    assert r_bin.status_code == 200
    e_bin = r_bin.json()["entry"]
    assert e_bin["content_kind"] == "binary"
    assert e_bin["content"] == ""
    assert e_bin["blob_path"] == f"blobs/{e_bin['entry_id']}.bin"
    blob_on_disk = (state.workspace.root / "wf-patch" / e_bin["blob_path"]).read_bytes()
    assert blob_on_disk == b"\x93smart quotes\x94"

    # 3. Disabled/unlisted mod leaves source_registry_id & source_hash empty (never auto-disabled)
    r_dis = client.post(
        "/api/patches/wf-patch/entries/from-mod",
        json={
            "source_registry_id": "mod/ugc_222.mod",
            "source_relpath": "common/traits/t_disabled.txt",
        },
    )
    assert r_dis.status_code == 200
    e_dis = r_dis.json()["entry"]
    assert e_dis["source_mod"] == "DisabledLoose"
    assert e_dis["source_registry_id"] == ""
    assert e_dis["source_hash"] == ""

    ps = state.get_active_playset()
    from stellaris_codex.model.types import PlaysetItem

    patch_item = PlaysetItem(type="mod", registry_id="mod/codex_patch_wf-patch.mod", enabled=True)
    # Use only the disabled-source entry via a fresh patch check
    disabled_only = client.post("/api/patches", json={"name": "DisOnly", "slug": "dis-only"})
    assert disabled_only.status_code == 200
    assert (
        client.post(
            "/api/patches/dis-only/entries/from-mod",
            json={
                "source_registry_id": "mod/ugc_222.mod",
                "source_relpath": "common/traits/t_disabled.txt",
            },
        ).status_code
        == 200
    )
    patch_item2 = PlaysetItem(type="mod", registry_id="mod/codex_patch_dis-only.mod", enabled=True)
    eff_desc, _ = state.effective_descriptors_for_playset(ps)
    auto_disabled = auto_disable_patches_with_missing_sources(
        [*ps.items, patch_item2],
        eff_desc,
        state.workspace,
        user_dir=user,
    )
    assert auto_disabled == []
    assert patch_item2.enabled is True
    assert patch_item.enabled is True

    # 4. Adding same whole file twice -> 409 entry_exists preserving user edits; replace=True overwrites
    edited = client.put(
        f"/api/patches/wf-patch/entries/{expected_id}",
        json={"content": "b_1 = { cost = 999 }\n"},
    )
    assert edited.status_code == 200

    r_dup = client.post(
        "/api/patches/wf-patch/entries/from-mod",
        json={
            "source_registry_id": "mod/ugc_111.mod",
            "source_relpath": "common/buildings/01_active.txt",
        },
    )
    assert r_dup.status_code == 409
    assert r_dup.json()["code"] == "entry_exists"
    assert r_dup.json()["existing_entry_id"] == expected_id
    # User edit preserved
    cur = client.get("/api/patches/wf-patch").json()
    cur_entry = next(e for e in cur["entries"] if e["entry_id"] == expected_id)
    assert "999" in cur_entry["content"]

    r_rep = client.post(
        "/api/patches/wf-patch/entries/from-mod",
        json={
            "source_registry_id": "mod/ugc_111.mod",
            "source_relpath": "common/buildings/01_active.txt",
            "replace": True,
        },
    )
    assert r_rep.status_code == 200
    assert r_rep.json()["replaced"] is True
    assert "200" in r_rep.json()["entry"]["content"]

    # 5. Same-path collision with a conflict-derived tier="file" entry -> 409 entry_exists;
    #    replace=True preserves conflict_id
    conflict_entry = PatchEntry(
        entry_id="deadbeef12345678",
        tier="file",
        category="common/edicts",
        key="common/edicts/e_zip.txt",
        rule="LOAD_ORDER",
        conflict_id="c_fake",
        source_mod="SomeMod",
        source_relpath="common/edicts/e_zip.txt",
        target_filename="common/edicts/e_zip.txt",
        content_kind="text",
        content="edict_zip = { custom = yes }\n",
    )
    state.workspace.upsert_entry("wf-patch", conflict_entry)
    r_col = client.post(
        "/api/patches/wf-patch/entries/from-mod",
        json={
            "source_registry_id": "mod/ugc_333.mod",
            "source_relpath": "common/edicts/e_zip.txt",
        },
    )
    assert r_col.status_code == 409
    assert r_col.json()["code"] == "entry_exists"
    assert r_col.json()["existing_entry_id"] == "deadbeef12345678"

    r_col_rep = client.post(
        "/api/patches/wf-patch/entries/from-mod",
        json={
            "source_registry_id": "mod/ugc_333.mod",
            "source_relpath": "common/edicts/e_zip.txt",
            "replace": True,
        },
    )
    assert r_col_rep.status_code == 200
    assert r_col_rep.json()["entry"]["conflict_id"] == "c_fake"

    # 6. Valid UTF-8 bytes containing NUL byte are stored as binary
    nul_file = mod1_root / "common" / "with_nul.txt"
    nul_file.write_bytes(b"hello\x00world")
    r_nul = client.post(
        "/api/patches/wf-patch/entries/from-mod",
        json={
            "source_registry_id": "mod/ugc_111.mod",
            "source_relpath": "common/with_nul.txt",
        },
    )
    assert r_nul.status_code == 200
    assert r_nul.json()["entry"]["content_kind"] == "binary"


def test_from_mod_guards_and_size_caps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    game, user, data, _mod1_root, _mod2_root = _setup_env(tmp_path)
    client, state = _make_client(game, user, data)
    assert client.post("/api/patches", json={"name": "Guards", "slug": "guards"}).status_code == 200

    # Non-mod relpath rejected
    r_desc = client.post(
        "/api/patches/guards/entries/from-mod",
        json={"source_registry_id": "mod/ugc_111.mod", "source_relpath": "descriptor.mod"},
    )
    assert r_desc.status_code == 400

    # Path traversal rejected
    r_trav = client.post(
        "/api/patches/guards/entries/from-mod",
        json={"source_registry_id": "mod/ugc_111.mod", "source_relpath": "../x.txt"},
    )
    assert r_trav.status_code == 400

    # Read-only rejected with 403
    state.read_only = True
    r_ro = client.post(
        "/api/patches/guards/entries/from-mod",
        json={
            "source_registry_id": "mod/ugc_111.mod",
            "source_relpath": "common/buildings/01_active.txt",
        },
    )
    assert r_ro.status_code == 403
    state.read_only = False

    # Oversized text (>32 MB mocked) -> 400 before reading file bytes
    monkeypatch.setattr(api_routers.patches, "_MAX_WHOLE_FILE_TEXT_BYTES", 5)
    orig_open = open
    read_paths: list[str] = []

    def tracking_open(file: object, *args: object, **kwargs: object) -> object:
        s = str(file)
        if s.endswith("01_active.txt"):
            read_paths.append(s)
        return orig_open(file, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr("builtins.open", tracking_open)
    r_big_txt = client.post(
        "/api/patches/guards/entries/from-mod",
        json={
            "source_registry_id": "mod/ugc_111.mod",
            "source_relpath": "common/buildings/01_active.txt",
        },
    )
    assert r_big_txt.status_code == 400
    assert read_paths == []
    monkeypatch.setattr("builtins.open", orig_open)

    # Oversized binary (>256 MB mocked) -> 400
    monkeypatch.setattr(api_routers.patches, "_MAX_WHOLE_FILE_BINARY_BYTES", 5)
    r_big_bin = client.post(
        "/api/patches/guards/entries/from-mod",
        json={
            "source_registry_id": "mod/ugc_111.mod",
            "source_relpath": "gfx/interface/icon.dds",
        },
    )
    assert r_big_bin.status_code == 400
    monkeypatch.undo()

    # Missing pinned snapshot -> 409
    ps = state.get_active_playset()
    ps.items[0].frozen_ref = "111/" + ("e" * 12)
    state.store.save_playset(ps, create_auto_snapshot=False)
    r_frozen = client.post(
        "/api/patches/guards/entries/from-mod",
        json={
            "source_registry_id": "mod/ugc_111.mod",
            "source_relpath": "common/buildings/01_active.txt",
        },
    )
    assert r_frozen.status_code == 409
