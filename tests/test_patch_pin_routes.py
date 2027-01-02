from __future__ import annotations

import json
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from stellaris_codex.api.app import create_app
from stellaris_codex.env import discover_paths
from stellaris_codex.patch.external_tracking import TRACKED_PATCHES_FILE
from stellaris_codex.patch.materializer import PatchEntry
from stellaris_codex.playsets.store import _slugify_name


def _headers() -> dict[str, str]:
    return {"X-Codex-Request": "1"}


def _make_mod(
    user_dir: Path,
    mod_root: Path,
    filename: str,
    name: str,
    files: dict[str, str | bytes],
    *,
    remote_file_id: str | None = None,
) -> str:
    mod_root.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        p = mod_root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")
    lines = [f'name="{name}"', f'path="{mod_root.as_posix()}"', 'supported_version="v4.5.*"']
    if remote_file_id is not None:
        lines.append(f'remote_file_id="{remote_file_id}"')
    (user_dir / "mod" / filename).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f"mod/{filename}"


def _setup_env(tmp_path: Path, *, enabled_mods: list[str] | None = None) -> tuple[Path, Path, Path, Path, Path]:
    game = tmp_path / "game"
    user = tmp_path / "user"
    data = tmp_path / "data"
    (game / "common" / "buildings").mkdir(parents=True)
    (game / "common" / "technology").mkdir(parents=True)
    (game / "gfx").mkdir(parents=True)
    (game / "launcher-settings.json").write_text(
        json.dumps({"version": "4.5.4", "rawVersion": "v4.5.4", "modsCompatibilityVersion": "4.5"}),
        encoding="utf-8",
    )
    (game / "common" / "buildings" / "00_b.txt").write_text(
        "b_1 = {\n\tcost = 100\n}\n", encoding="utf-8"
    )
    (game / "common" / "technology" / "00_tech.txt").write_text(
        "tech_alpha = {\n\ttier = 1\n\tarea = physics\n\tcost = 100\n}\n", encoding="utf-8"
    )
    (user / "mod").mkdir(parents=True)

    mod1_root = tmp_path / "ws" / "111111"
    reg1 = _make_mod(
        user,
        mod1_root,
        "ugc_111111.mod",
        "AlphaMod",
        {
            "common/buildings/aa_b.txt": "b_1 = {\n\tcost = 200\n}\n",
            "common/technology/aa_tech.txt": (
                "tech_alpha = {\n\ttier = 2\n\tarea = physics\n\tcost = 200\n}\n"
            ),
            "common/extra/alpha_note.txt": "hello = 1\n",
            "gfx/icon.bin": b"\x89PNG\r\n\x1a\n\x00\x01\x02",
        },
        remote_file_id="111111",
    )

    mod2_root = tmp_path / "ws" / "222222"
    reg2 = _make_mod(
        user,
        mod2_root,
        "ugc_222222.mod",
        "BetaMod",
        {
            "common/buildings/bb_b.txt": "b_1 = {\n\tcost = 300\n}\n",
            "gfx/icon.bin": b"\x89PNG\r\n\x1a\n\x00\x09\x08",
        },
        remote_file_id="222222",
    )

    enabled = enabled_mods if enabled_mods is not None else [reg1, reg2]
    (user / "dlc_load.json").write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": enabled}),
        encoding="utf-8",
    )
    return game, user, data, mod1_root, mod2_root


def _make_client(game: Path, user: Path, data: Path):
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers=_headers())
    return app, app.state.codex, client


def test_creation_routes_save_upstream_baselines(tmp_path: Path):
    game, user, data, _m1, _m2 = _setup_env(tmp_path)
    _app, state, client = _make_client(game, user, data)

    assert client.post("/api/patches", json={"name": "Compat", "slug": "compat"}).status_code == 200

    conflicts = client.get("/api/conflicts", params={"scope": "mod_conflict"}).json()["items"]
    b_obj = next(c for c in conflicts if c["key"] == "b_1" and c["tier"] == "object")
    bin_file = next(c for c in conflicts if c["key"] == "gfx/icon.bin" and c["tier"] == "file")

    # 1. resolve-conflict (object)
    r = client.post(
        "/api/patches/compat/resolve-conflict",
        json={"conflict_id": b_obj["conflict_id"], "source_layer": b_obj["winner_layer"]},
    )
    assert r.status_code == 200
    entry = r.json()["entry"]
    assert entry["source_pin_origin"] == "creation"
    assert "cost = 300" in (state.workspace.read_upstream_text("compat", entry["entry_id"]) or "")

    # 2. resolve-conflict (whole-file override)
    r_wf = client.post(
        "/api/patches/compat/resolve-conflict",
        json={
            "conflict_id": b_obj["conflict_id"],
            "source_layer": b_obj["winner_layer"],
            "tier_override": "file",
        },
    )
    assert r_wf.status_code == 200
    wf_entry = r_wf.json()["entry"]
    assert wf_entry["source_pin_origin"] == "creation"
    assert wf_entry["tier"] == "file"
    assert "b_1 = {" in (state.workspace.read_upstream_text("compat", wf_entry["entry_id"]) or "")

    # 3. resolve-conflict (binary)
    r_bin = client.post(
        "/api/patches/compat/resolve-conflict",
        json={"conflict_id": bin_file["conflict_id"], "source_layer": bin_file["winner_layer"]},
    )
    assert r_bin.status_code == 200
    bin_entry = r_bin.json()["entry"]
    assert bin_entry["source_pin_origin"] == "creation"
    assert bin_entry["source_is_binary"] is True
    assert state.workspace.read_upstream_text("compat", bin_entry["entry_id"]) is None

    # 4. tech-layout
    r_tech = client.post(
        "/api/patches/compat/tech-layout",
        json={"edits": [{"tech_id": "tech_alpha", "tier": 3}]},
    )
    assert r_tech.status_code == 200
    tech_entry = r_tech.json()["entries"][0]
    assert tech_entry["source_pin_origin"] == "creation"
    assert "tier = 2" in (state.workspace.read_upstream_text("compat", tech_entry["entry_id"]) or "")

    # 5. catalog/send-to-patch
    assert client.post("/api/patches", json={"name": "Cat", "slug": "cat"}).status_code == 200
    r_cat = client.post(
        "/api/catalog/send-to-patch",
        json={"slug": "cat", "category": "common/buildings", "object_id": "b_1"},
    )
    assert r_cat.status_code == 200
    cat_entry = r_cat.json()["entry"]
    assert cat_entry["source_pin_origin"] == "creation"
    assert "cost = 300" in (state.workspace.read_upstream_text("cat", cat_entry["entry_id"]) or "")

    # 6. entries/from-mod (text + binary)
    r_fm = client.post(
        "/api/patches/cat/entries/from-mod",
        json={
            "source_registry_id": "mod/ugc_111111.mod",
            "source_relpath": "common/extra/alpha_note.txt",
        },
    )
    assert r_fm.status_code == 200
    fm_entry = r_fm.json()["entry"]
    assert fm_entry["source_pin_origin"] == "creation"
    assert fm_entry["source_is_binary"] is False
    assert state.workspace.read_upstream_text("cat", fm_entry["entry_id"]) == "hello = 1\n"

    r_fm_bin = client.post(
        "/api/patches/cat/entries/from-mod",
        json={
            "source_registry_id": "mod/ugc_111111.mod",
            "source_relpath": "gfx/icon.bin",
        },
    )
    assert r_fm_bin.status_code == 200
    fm_bin_entry = r_fm_bin.json()["entry"]
    assert fm_bin_entry["source_pin_origin"] == "creation"
    assert fm_bin_entry["source_is_binary"] is True
    assert state.workspace.read_upstream_text("cat", fm_bin_entry["entry_id"]) is None

    # 7. manual POST entry stays untracked
    r_man = client.post(
        "/api/patches/cat/entries",
        json={
            "tier": "file",
            "category": "common/extra",
            "key": "common/extra/manual.txt",
            "source_mod": "Custom",
            "source_relpath": "common/extra/manual.txt",
            "content": "manual = yes\n",
        },
    )
    assert r_man.status_code == 200
    man_entry = r_man.json()["entry"]
    assert man_entry["source_registry_id"] == ""
    assert man_entry["source_hash"] == ""
    assert man_entry["source_pin_origin"] == ""
    assert state.workspace.read_upstream_text("cat", man_entry["entry_id"]) is None


def test_from_mod_records_frozen_ref_when_source_is_frozen(tmp_path: Path):
    import time

    game, user, data, _m1, _m2 = _setup_env(tmp_path)
    _app, state, client = _make_client(game, user, data)
    slug = state.active_slug
    assert slug is not None
    assert client.post("/api/patches", json={"name": "Fz", "slug": "fz"}).status_code == 200
    r_fin = client.post(f"/api/playsets/{slug}/finalize")
    assert r_fin.status_code == 200
    deadline = time.monotonic() + 10.0
    while state.is_indexing() and time.monotonic() < deadline:
        time.sleep(0.05)
    ps = state.get_active_playset()
    assert ps is not None
    frozen_ref = next(it.frozen_ref for it in ps.items if it.registry_id == "mod/ugc_111111.mod")
    assert frozen_ref

    r = client.post(
        "/api/patches/fz/entries/from-mod",
        json={
            "source_registry_id": "mod/ugc_111111.mod",
            "source_relpath": "common/extra/alpha_note.txt",
        },
    )
    assert r.status_code == 200
    entry = r.json()["entry"]
    assert entry["source_pin_origin"] == "creation"
    assert entry["source_frozen_ref"] == frozen_ref


def test_pin_sources_preview_hints_and_errors(tmp_path: Path):
    game, user, data, _m1, _m2 = _setup_env(tmp_path)
    _app, state, client = _make_client(game, user, data)

    assert client.get("/api/patches/does-not-exist/pin-sources/preview").status_code == 404

    assert client.post("/api/patches", json={"name": "Legacy", "slug": "legacy"}).status_code == 200
    # Add an "always load after" link from codex_patch_legacy -> ugc_111111
    state.record_store.add_link("mod/codex_patch_legacy.mod", "mod/ugc_111111.mod", source="user")

    state.workspace.upsert_entries_batch(
        "legacy",
        [
            PatchEntry(
                entry_id="e_not_active",
                tier="file",
                category="common/extra",
                key="common/extra/missing.txt",
                rule="LOAD_ORDER",
                source_mod="MissingMod [999999]",
                source_relpath="common/extra/missing.txt",
                target_filename="common/extra/missing.txt",
                content="x = 1\n",
            ),
            PatchEntry(
                entry_id="e_obj_missing",
                tier="object",
                category="common/buildings",
                key="b_nonexistent",
                rule="FIOS",
                source_mod="AlphaMod [111111]",
                source_relpath="common/buildings/aa_b.txt",
                target_filename="zz_legacy.txt",
                content="b_nonexistent = {}\n",
            ),
            PatchEntry(
                entry_id="e_link",
                tier="file",
                category="common/extra",
                key="common/extra/alpha_note.txt",
                rule="LOAD_ORDER",
                source_mod="UnknownName",
                source_relpath="common/extra/alpha_note.txt",
                target_filename="common/extra/alpha_note.txt",
                content="hello = 2\n",
            ),
            PatchEntry(
                entry_id="e_new",
                tier="file",
                category="common/extra",
                key="common/extra/new.txt",
                rule="LOAD_ORDER",
                source_mod="Custom",
                source_relpath="common/extra/new.txt",
                target_filename="common/extra/new.txt",
                content="new = 1\n",
                source_pin_origin="new_in_patch",
            ),
        ],
    )

    ps = state.get_active_playset()
    assert ps is not None
    for item in ps.items:
        if item.registry_id == "mod/ugc_111111.mod":
            item.frozen_ref = "mod_ugc_111111/abc123"
    state.store.save_playset(ps)

    r = client.get("/api/patches/legacy/pin-sources/preview")
    assert r.status_code == 200
    body = r.json()
    assert body["slug"] == "legacy"
    assert body["untracked_count"] == 3
    assert body["new_in_patch_count"] == 1
    by_id = {e["entry_id"]: e for e in body["untracked"]}
    assert by_id["e_not_active"]["best_confidence"] == "source_not_active"
    assert by_id["e_obj_missing"]["best_confidence"] == "source_object_missing"
    assert by_id["e_link"]["best_confidence"] == "link_match"
    assert by_id["e_link"]["candidates"][0]["is_frozen"] is True
    assert by_id["e_link"]["candidates"][0]["frozen_ref"] == "mod_ugc_111111/abc123"
    assert body["new_in_patch"][0]["entry_id"] == "e_new"
    avail = {s["registry_id"]: s for s in body["available_sources"]}
    assert avail["mod/ugc_111111.mod"]["is_frozen"] is True
    assert avail["mod/ugc_111111.mod"]["frozen_ref"] == "mod_ugc_111111/abc123"


def test_pin_sources_batch_validation_fork_and_needs_deploy(tmp_path: Path):
    game, user, data, _m1, _m2 = _setup_env(tmp_path)
    _app, state, client = _make_client(game, user, data)

    assert client.post("/api/patches", json={"name": "PinMe", "slug": "pin-me"}).status_code == 200
    state.workspace.upsert_entries_batch(
        "pin-me",
        [
            PatchEntry(
                entry_id="e_obj",
                tier="object",
                category="common/buildings",
                key="b_1",
                rule="FIOS",
                source_mod="AlphaMod",
                source_relpath="common/buildings/aa_b.txt",
                target_filename="zz_pin.txt",
                content="b_1 = { cost = 250 }\n",
            ),
            PatchEntry(
                entry_id="e_bin",
                tier="file",
                category="gfx",
                key="gfx/icon.bin",
                rule="LOAD_ORDER",
                source_mod="AlphaMod",
                source_relpath="gfx/icon.bin",
                target_filename="gfx/icon.bin",
                content="",
                content_kind="text",
            ),
            PatchEntry(
                entry_id="e_was_new",
                tier="file",
                category="common/extra",
                key="common/extra/alpha_note.txt",
                rule="LOAD_ORDER",
                source_mod="Custom",
                source_relpath="common/extra/alpha_note.txt",
                target_filename="common/extra/alpha_note.txt",
                content="hello = 99\n",
                source_pin_origin="new_in_patch",
            ),
        ],
    )
    # Mark deployed so we can assert pinning leaves needs_deploy == False
    latest_sha = state.workspace.get_patch_latest_sha("pin-me")
    state.workspace.set_deploy_state("pin-me", latest_sha)

    # Set frozen_ref on mod1
    ps = state.get_active_playset()
    assert ps is not None
    for item in ps.items:
        if item.registry_id == "mod/ugc_111111.mod":
            item.frozen_ref = "mod_ugc_111111/fref1"
    state.store.save_playset(ps)

    # Request validation errors (400)
    assert client.post("/api/patches/pin-me/pin-sources", json={"pins": []}).status_code == 400
    assert client.post(
        "/api/patches/pin-me/pin-sources",
        json={
            "pins": [
                {"entry_id": "e_obj", "source_registry_id": "mod/ugc_111111.mod"},
                {"entry_id": "e_obj", "source_registry_id": "mod/ugc_111111.mod"},
            ]
        },
    ).status_code == 400
    assert client.post(
        "/api/patches/pin-me/pin-sources",
        json={"pins": [{"entry_id": "e_obj", "source_registry_id": None}]},
    ).status_code == 400
    assert client.post(
        "/api/patches/pin-me/pin-sources",
        json={
            "pins": [
                {
                    "entry_id": "e_obj",
                    "source_registry_id": "mod/ugc_111111.mod",
                    "mark_new_in_patch": True,
                }
            ]
        },
    ).status_code == 400

    # All-or-nothing 404 naming ALL unknown entry_ids
    r_unk = client.post(
        "/api/patches/pin-me/pin-sources",
        json={
            "pins": [
                {"entry_id": "missing_a", "source_registry_id": "mod/ugc_111111.mod"},
                {"entry_id": "missing_b", "source_registry_id": "mod/ugc_111111.mod"},
            ]
        },
    )
    assert r_unk.status_code == 404
    assert "missing_a" in r_unk.json()["detail"]
    assert "missing_b" in r_unk.json()["detail"]

    # All-or-nothing 400 naming ALL failing entry_ids
    r_fail = client.post(
        "/api/patches/pin-me/pin-sources",
        json={
            "pins": [
                {"entry_id": "e_obj", "source_registry_id": "mod/ugc_missing.mod"},
                {"entry_id": "e_bin", "source_registry_id": "mod/ugc_missing2.mod"},
            ]
        },
    )
    assert r_fail.status_code == 400
    assert "e_obj" in r_fail.json()["detail"]
    assert "e_bin" in r_fail.json()["detail"]

    # Read-only 403
    state.read_only = True
    try:
        r_ro = client.post(
            "/api/patches/pin-me/pin-sources",
            json={"pins": [{"entry_id": "e_obj", "source_registry_id": "mod/ugc_111111.mod"}]},
        )
        assert r_ro.status_code == 403
    finally:
        state.read_only = False

    # Happy-path single-commit batch pin
    commits_before = len(
        subprocess.check_output(
            ["git", "-C", str(state.workspace.root), "log", "--oneline"], text=True
        ).splitlines()
    )
    r_ok = client.post(
        "/api/patches/pin-me/pin-sources",
        json={
            "pins": [
                {"entry_id": "e_obj", "source_registry_id": "mod/ugc_111111.mod"},
                {"entry_id": "e_bin", "source_registry_id": "mod/ugc_111111.mod"},
                {"entry_id": "e_was_new", "source_registry_id": "mod/ugc_111111.mod"},
            ]
        },
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["pinned_count"] == 3
    assert r_ok.json()["patch"]["needs_deploy"] is False

    commits_after = len(
        subprocess.check_output(
            ["git", "-C", str(state.workspace.root), "log", "--oneline"], text=True
        ).splitlines()
    )
    assert commits_after == commits_before + 1

    entries = {e["entry_id"]: e for e in r_ok.json()["patch"]["entries"]}
    assert entries["e_obj"]["source_pin_origin"] == "manual_live"
    assert entries["e_obj"]["source_frozen_ref"] == "mod_ugc_111111/fref1"
    assert "cost = 200" in (state.workspace.read_upstream_text("pin-me", "e_obj") or "")
    assert entries["e_bin"]["source_is_binary"] is True
    assert state.workspace.read_upstream_text("pin-me", "e_bin") is None
    assert entries["e_was_new"]["source_pin_origin"] == "manual_live"
    assert state.workspace.read_upstream_text("pin-me", "e_was_new") == "hello = 1\n"


def test_pin_sources_via_active_fork(tmp_path: Path):
    game, user, data, _m1, _m2 = _setup_env(tmp_path)
    fork_root = tmp_path / "ws" / "fork_alpha"
    fork_reg = _make_mod(
        user,
        fork_root,
        "local_fork_alpha.mod",
        "AlphaMod (Fork)",
        {"common/extra/alpha_note.txt": "hello = fork\n"},
    )
    _app, state, client = _make_client(game, user, data)
    state.record_store.upsert_fork_record(fork_reg, upstream_registry_id="mod/ugc_111111.mod")

    ps = state.get_active_playset()
    assert ps is not None
    # Replace ugc_111111 with its fork in active playset
    from stellaris_codex.model.types import PlaysetItem

    ps.items = [it for it in ps.items if it.registry_id != "mod/ugc_111111.mod"]
    ps.items.append(PlaysetItem(type="mod", registry_id=fork_reg, enabled=True))
    state.store.save_playset(ps)
    state.resolve_active()

    assert client.post("/api/patches", json={"name": "Fk", "slug": "fk"}).status_code == 200
    state.workspace.upsert_entry(
        "fk",
        PatchEntry(
            entry_id="e_fork",
            tier="file",
            category="common/extra",
            key="common/extra/alpha_note.txt",
            rule="LOAD_ORDER",
            source_mod="AlphaMod",
            source_relpath="common/extra/alpha_note.txt",
            target_filename="common/extra/alpha_note.txt",
            content="hello = patched\n",
        ),
    )

    r = client.post(
        "/api/patches/fk/pin-sources",
        json={"pins": [{"entry_id": "e_fork", "source_registry_id": "mod/ugc_111111.mod"}]},
    )
    assert r.status_code == 200
    entry = r.json()["patch"]["entries"][0]
    assert entry["source_registry_id"] == "mod/ugc_111111.mod"
    assert state.workspace.read_upstream_text("fk", "e_fork") == "hello = fork\n"


def test_native_upstream_diff_endpoint(tmp_path: Path):
    game, user, data, m1, _m2 = _setup_env(tmp_path)
    _app, state, client = _make_client(game, user, data)

    assert client.post("/api/patches", json={"name": "Diff", "slug": "diff"}).status_code == 200
    r_fm = client.post(
        "/api/patches/diff/entries/from-mod",
        json={
            "source_registry_id": "mod/ugc_111111.mod",
            "source_relpath": "common/extra/alpha_note.txt",
        },
    )
    assert r_fm.status_code == 200
    eid = r_fm.json()["entry"]["entry_id"]

    # Modify upstream file and reindex
    (m1 / "common" / "extra" / "alpha_note.txt").write_text("hello = 999\n", encoding="utf-8")
    assert client.post("/api/reindex").status_code == 200

    r_diff = client.get(f"/api/patches/diff/entries/{eid}/upstream-diff")
    assert r_diff.status_code == 200
    body = r_diff.json()
    assert body["available"] is True
    assert body["changed"] is True
    assert "-hello = 1" in body["unified_diff"]
    assert "+hello = 999" in body["unified_diff"]

    assert client.get("/api/patches/diff/entries/nope/upstream-diff").status_code == 404
    assert client.get("/api/patches/nope/entries/nope/upstream-diff").status_code == 404


def test_external_patches_crud_validation_and_recovery(tmp_path: Path):
    game, user, data, m1, _m2 = _setup_env(tmp_path)
    ext_root = tmp_path / "ext" / "my_local"
    ext_reg = _make_mod(
        user,
        ext_root,
        "My Local Patch!.mod",
        "My Local Patch",
        {"common/extra/local.txt": "local = 1\n"},
    )
    ext_root2 = tmp_path / "ext" / "other_local"
    ext_reg2 = _make_mod(
        user,
        ext_root2,
        "other_local.mod",
        "Other Local",
        {"common/extra/other.txt": "other = 1\n"},
    )
    ext_before = sorted(p.relative_to(ext_root).as_posix() for p in ext_root.rglob("*"))

    _app, state, client = _make_client(game, user, data)

    # Empty store lists eligible local mods
    g0 = client.get("/api/external-patches")
    assert g0.status_code == 200
    eligible_ids = {m["registry_id"] for m in g0.json()["eligible_mods"]}
    assert ext_reg in eligible_ids
    assert "mod/ugc_111111.mod" not in eligible_ids

    # Reject empty entries, ineligible mod, uninstalled mod
    assert client.post("/api/external-patches", json={"registry_id": ext_reg, "entries": []}).status_code == 400
    assert client.post(
        "/api/external-patches",
        json={
            "registry_id": "mod/ugc_111111.mod",
            "entries": [
                {
                    "entry_id": "e1",
                    "source_registry_id": "mod/ugc_111111.mod",
                    "source_relpath": "common/extra/alpha_note.txt",
                }
            ],
        },
    ).status_code == 400
    assert client.post(
        "/api/external-patches",
        json={
            "registry_id": "mod/codex_patch_foo.mod",
            "entries": [
                {
                    "entry_id": "e1",
                    "source_registry_id": "mod/ugc_111111.mod",
                    "source_relpath": "common/extra/alpha_note.txt",
                }
            ],
        },
    ).status_code == 400
    assert client.post(
        "/api/external-patches",
        json={
            "registry_id": "mod/not_installed.mod",
            "entries": [
                {
                    "entry_id": "e1",
                    "source_registry_id": "mod/ugc_111111.mod",
                    "source_relpath": "common/extra/alpha_note.txt",
                }
            ],
        },
    ).status_code == 400

    # Create with object-tier entry and auto-slugified stem
    expected_track_id = _slugify_name(Path("My Local Patch!.mod").stem)
    r_create = client.post(
        "/api/external-patches",
        json={
            "registry_id": ext_reg,
            "entries": [
                {
                    "entry_id": "e_b1",
                    "tier": "object",
                    "category": "common/buildings",
                    "key": "b_1",
                    "rule": "FIOS",
                    "source_registry_id": "mod/ugc_111111.mod",
                    "source_relpath": "common/buildings/aa_b.txt",
                }
            ],
        },
    )
    assert r_create.status_code == 200
    created = r_create.json()["patch"]
    assert created["track_id"] == expected_track_id
    assert created["installed"] is True

    # Never writes into external mod folder
    ext_after = sorted(p.relative_to(ext_root).as_posix() for p in ext_root.rglob("*"))
    assert ext_after == ext_before

    # 409 on track_id bound to different registry_id
    r_conflict = client.post(
        "/api/external-patches",
        json={
            "registry_id": ext_reg2,
            "track_id": expected_track_id,
            "entries": [
                {
                    "entry_id": "e2",
                    "source_registry_id": "mod/ugc_111111.mod",
                    "source_relpath": "common/extra/alpha_note.txt",
                }
            ],
        },
    )
    assert r_conflict.status_code == 409

    # Re-pin object-tier entry sending only entry_id and source_registry_id
    (m1 / "common" / "buildings" / "aa_b.txt").write_text(
        "b_1 = {\n\tcost = 555\n}\n", encoding="utf-8"
    )
    assert client.post("/api/reindex").status_code == 200

    # Check upstream diff before re-pin
    r_diff = client.get(f"/api/external-patches/{expected_track_id}/entries/e_b1/upstream-diff")
    assert r_diff.status_code == 200
    assert r_diff.json()["available"] is True
    assert r_diff.json()["changed"] is True
    assert "+	cost = 555" in r_diff.json()["unified_diff"]

    r_repin = client.post(
        f"/api/external-patches/{expected_track_id}/pin",
        json={
            "entries": [
                {"entry_id": "e_b1", "source_registry_id": "mod/ugc_111111.mod"}
            ]
        },
    )
    assert r_repin.status_code == 200
    assert r_repin.json()["pinned_count"] == 1
    assert "cost = 555" in (
        state.external_patch_store.read_upstream_text(expected_track_id, "e_b1") or ""
    )

    # Read-only 403 checks
    state.read_only = True
    try:
        assert client.post(
            f"/api/external-patches/{expected_track_id}/pin",
            json={"entries": [{"entry_id": "e_b1", "source_registry_id": "mod/ugc_111111.mod"}]},
        ).status_code == 403
        assert client.delete(f"/api/external-patches/{expected_track_id}").status_code == 403
        assert client.post("/api/external-patches/reset").status_code == 403
    finally:
        state.read_only = False

    # 404 on unknown track_id / entry_id
    assert client.get("/api/external-patches/unknown/entries/e1/upstream-diff").status_code == 404
    assert client.get(f"/api/external-patches/{expected_track_id}/entries/nope/upstream-diff").status_code == 404
    assert client.delete("/api/external-patches/unknown").status_code == 404

    # Corrupt sidecar handling: GET returns store_error + eligible_mods, reset quarantines
    sidecar = data / TRACKED_PATCHES_FILE
    sidecar.write_text("{not valid json", encoding="utf-8")
    g_bad = client.get("/api/external-patches")
    assert g_bad.status_code == 200
    assert "store_error" in g_bad.json()
    assert g_bad.json()["tracked"] == []
    assert any(m["registry_id"] == ext_reg for m in g_bad.json()["eligible_mods"])

    r_reset = client.post("/api/external-patches/reset")
    assert r_reset.status_code == 200
    assert Path(r_reset.json()["quarantined_path"]).is_file()
    assert not sidecar.exists()


def test_real_route_auto_disable_wiring_for_external_patches(tmp_path: Path):
    game, user, data, _m1, _m2 = _setup_env(tmp_path)
    ext_root = tmp_path / "ext" / "ext_patch"
    ext_reg = _make_mod(
        user,
        ext_root,
        "ext_patch.mod",
        "Ext Patch",
        {"common/extra/ext.txt": "ext = 1\n"},
    )
    (user / "dlc_load.json").write_text(
        json.dumps(
            {
                "disabled_dlcs": [],
                "enabled_mods": ["mod/ugc_111111.mod", "mod/ugc_222222.mod", ext_reg],
            }
        ),
        encoding="utf-8",
    )
    _app, state, client = _make_client(game, user, data)
    slug = state.active_slug
    assert slug is not None

    # Track ext_patch depending on ugc_111111
    r_track = client.post(
        "/api/external-patches",
        json={
            "registry_id": ext_reg,
            "entries": [
                {
                    "entry_id": "e1",
                    "source_registry_id": "mod/ugc_111111.mod",
                    "source_relpath": "common/extra/alpha_note.txt",
                }
            ],
        },
    )
    assert r_track.status_code == 200

    # 1. Disable source via PUT /api/playsets/{slug} -> auto_disabled_patches names ext_patch
    ps = client.get(f"/api/playsets/{slug}").json()
    items = []
    for it in ps["items"]:
        if it["registry_id"] == "mod/ugc_111111.mod":
            items.append({**it, "enabled": False})
        else:
            items.append(it)
    r_put = client.put(f"/api/playsets/{slug}", json={"items": items})
    assert r_put.status_code == 200
    auto_dis = r_put.json()["auto_disabled_patches"]
    assert any(d["registry_id"] == ext_reg for d in auto_dis)
    saved_ps = state.store.get_playset(slug)
    ext_item = next(it for it in saved_ps.items if it.registry_id == ext_reg)
    assert ext_item.enabled is False

    # 2. Override survival: re-enable ext_patch with explicitly_enabled_patch_ids
    items_re = [{**it, "enabled": True} if it["registry_id"] == ext_reg else it for it in r_put.json()["items"]]
    r_ov = client.put(
        f"/api/playsets/{slug}",
        json={"items": items_re, "explicitly_enabled_patch_ids": [ext_reg]},
    )
    assert r_ov.status_code == 200
    assert ext_reg in state.store.get_playset(slug).missing_dep_override_patch_ids

    # 3. Clear override, re-enable both, delete source descriptor, POST /api/reindex
    items_both = [
        {**it, "enabled": True}
        if it["registry_id"] in ("mod/ugc_111111.mod", ext_reg)
        else it
        for it in r_ov.json()["items"]
    ]
    assert client.put(f"/api/playsets/{slug}", json={"items": items_both}).status_code == 200
    (user / "mod" / "ugc_111111.mod").unlink()
    r_reidx = client.post("/api/reindex")
    assert r_reidx.status_code == 200
    saved_after = state.store.get_playset(slug)
    ext_after = next(it for it in saved_after.items if it.registry_id == ext_reg)
    assert ext_after.enabled is False


def test_external_post_duplicate_same_mod_returns_409(tmp_path: Path) -> None:
    game, user, data, _m1, _m2 = _setup_env(tmp_path)
    ext_root = tmp_path / "ext" / "ext_dup"
    ext_reg = _make_mod(
        user,
        ext_root,
        "ext_dup.mod",
        "Ext Dup",
        {"common/extra/ext.txt": "ext = 1\n"},
    )
    (user / "dlc_load.json").write_text(
        json.dumps(
            {
                "disabled_dlcs": [],
                "enabled_mods": ["mod/ugc_111111.mod", "mod/ugc_222222.mod", ext_reg],
            }
        ),
        encoding="utf-8",
    )
    _app, _state, client = _make_client(game, user, data)
    payload = {
        "registry_id": ext_reg,
        "track_id": "ext-dup",
        "entries": [
            {
                "entry_id": "e1",
                "source_registry_id": "mod/ugc_111111.mod",
                "source_relpath": "common/extra/alpha_note.txt",
            }
        ],
    }
    r1 = client.post("/api/external-patches", json=payload)
    assert r1.status_code == 200
    r2 = client.post("/api/external-patches", json=payload)
    assert r2.status_code == 409
    assert "/pin" in r2.json()["detail"]
