"""The three routes that turn a conflict or object into a patch entry must agree."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from stellaris_codex.api.app import create_app
from stellaris_codex.env import discover_paths
from stellaris_codex.patch.materializer import TRUNCATION_BLOCK_REASON, PatchEntry
from stellaris_codex.patch.workspace import GitCommandError, PatchWorkspace

MOD_A = "mod/ugc_111.mod"
MOD_B = "mod/ugc_222.mod"


def _client(tmp_path: Path, monkeypatch, files: dict[str, dict[str, bytes]]) -> TestClient:
    """Playset `pair` with mods 111 then 222 enabled, plus an empty patch `p`."""
    monkeypatch.setattr(
        "stellaris_codex.patch.deploy.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )
    game, user = tmp_path / "game", tmp_path / "user"
    (user / "mod").mkdir(parents=True)
    game.mkdir()
    (game / "launcher-settings.json").write_text(
        json.dumps({"version": "4.5.4", "rawVersion": "v4.5.4", "modsCompatibilityVersion": "4.5"}),
        encoding="utf-8",
    )
    for wid in ("111", "222"):
        root = tmp_path / "ws" / wid
        root.mkdir(parents=True)
        (user / "mod" / f"ugc_{wid}.mod").write_text(
            f'name="Mod {wid}"\npath="{root.as_posix()}"\nremote_file_id="{wid}"\n', encoding="utf-8"
        )
    for owner, tree in files.items():
        base = game if owner == "game" else tmp_path / "ws" / owner
        for relpath, data in tree.items():
            dst = base / relpath
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
    app = create_app(
        paths=discover_paths(game_dir=game, user_dir=user), data_root=tmp_path / "data"
    )
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    items = [{"type": "mod", "registry_id": rid, "enabled": True} for rid in (MOD_A, MOD_B)]
    assert client.post("/api/playsets", json={"name": "Pair", "slug": "pair"}).status_code == 200
    assert client.put("/api/playsets/pair", json={"items": items}).status_code == 200
    assert client.post("/api/playsets/pair/activate").status_code == 200
    assert client.post("/api/patches", json={"name": "P", "slug": "p"}).status_code == 200
    return client


def _conflict(client: TestClient, key: str, tier: str = "object") -> dict[str, Any]:
    items = client.get("/api/conflicts", params={"limit": 100}).json()["items"]
    return next(c for c in items if c["key"] == key and c["tier"] == tier)


def _layer(conflict: dict[str, Any], registry_id: str) -> int:
    return next(e["layer_index"] for e in conflict["timeline"] if e["registry_id"] == registry_id)


def _resolve(client: TestClient, conflict: dict[str, Any], registry_id: str, **extra: Any) -> dict[str, Any]:
    res = client.post(
        "/api/patches/p/resolve-conflict",
        json={
            "conflict_id": conflict["conflict_id"],
            "source_layer": _layer(conflict, registry_id),
            **extra,
        },
    )
    assert res.status_code == 200, res.text
    return res.json()["entry"]


TECH = "common/technology"
TECH_A = b"@c = 5\r\ntech_x = {\r\n\tcost = @c\r\n\tarea = physics\r\n\ttier = 1\r\n}\r\n"
TECH_B = b"tech_x = {\r\n\tcost = 9\r\n\tarea = physics\r\n\ttier = 1\r\n}\r\n"


@pytest.mark.parametrize("route", ["resolve", "send", "tech"])
def test_crlf_source_gives_lf_content_and_file(tmp_path: Path, monkeypatch, route: str) -> None:
    client = _client(
        tmp_path, monkeypatch, {"111": {f"{TECH}/a.txt": TECH_B}, "222": {f"{TECH}/b.txt": TECH_A}}
    )
    if route == "resolve":
        entry = _resolve(client, _conflict(client, "tech_x"), MOD_B)
    elif route == "send":
        entry = client.post(
            "/api/catalog/send-to-patch", json={"slug": "p", "category": TECH, "object_id": "tech_x"}
        ).json()["entry"]
    else:
        entry = client.post(
            "/api/patches/p/tech-layout", json={"edits": [{"tech_id": "tech_x", "tier": 1}]}
        ).json()["entries"][0]
    assert entry["content"].strip() == "tech_x = {\n\tcost = @c\n\tarea = physics\n\ttier = 1\n}"
    assert "\r" not in entry["content"]
    assert entry["local_vars"] == {"@c": "5"}
    written = tmp_path / "data" / "codex_patches" / "p" / "mod_tree" / TECH / "~zz_codex_p.txt"
    assert written.read_bytes() == (
        b"@c = 5\n\ntech_x = {\n\tcost = @c\n\tarea = physics\n\ttier = 1\n}\n"
    )


def test_tech_layout_refuses_a_tech_with_a_full_file_override(tmp_path: Path, monkeypatch) -> None:
    client = _client(
        tmp_path, monkeypatch, {"111": {f"{TECH}/a.txt": TECH_B}, "222": {f"{TECH}/b.txt": TECH_A}}
    )
    _resolve(client, _conflict(client, "tech_x"), MOD_B, tier_override="file")
    before = client.get("/api/patches/p").json()
    res = client.post(
        "/api/patches/p/tech-layout", json={"edits": [{"tech_id": "tech_x", "tier": 3}]}
    )
    assert res.status_code == 409, res.text
    assert "tech_x" in res.json()["detail"]
    assert client.get("/api/patches/p").json() == before


def test_custom_and_edited_entry_content_is_stored_with_lf(tmp_path: Path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch, {})
    body = {"tier": "object", "category": TECH, "key": "tech_n", "content": "tech_n = {\r\n}\r\n"}
    entry = client.post("/api/patches/p/entries", json=body).json()["entry"]
    assert entry["content"] == "tech_n = {\n}\n"
    res = client.put(f"/api/patches/p/entries/{entry['entry_id']}", json={"content": "a = 1\r\n"})
    assert res.json()["entry"]["content"] == "a = 1\n"


@pytest.mark.parametrize(
    ("folder", "expected"),
    [("common/buildings", "~zz_codex_p.txt"), ("common/scripted_variables", "!00_codex_p.txt")],
)
def test_re_resolving_after_deploy_keeps_the_filename(
    tmp_path: Path, monkeypatch, folder: str, expected: str
) -> None:
    client = _client(
        tmp_path,
        monkeypatch,
        {"111": {f"{folder}/a.txt": b"o_1 = { v = 1 }\n"}, "222": {f"{folder}/b.txt": b"o_1 = { v = 2 }\n"}},
    )
    rule = _conflict(client, "o_1")["rule"]
    for _ in range(3):
        entry = _resolve(client, _conflict(client, "o_1"), MOD_A)
        assert entry["target_filename"] == expected
        assert client.post("/api/patches/p/deploy").status_code == 200
        updated = client.put(f"/api/patches/p/entries/{entry['entry_id']}", json={"rule": rule})
        assert updated.json()["entry"]["target_filename"] == expected


def test_resolve_solar_system_initializer_object_auto_filename_returns_400(
    tmp_path: Path, monkeypatch
) -> None:
    folder = "common/solar_system_initializers"
    client = _client(
        tmp_path,
        monkeypatch,
        {
            "111": {f"{folder}/00_a.txt": b"sys_1 = { class = rl_standard_stars }\n"},
            "222": {f"{folder}/01_b.txt": b"sys_1 = { class = sc_black_hole }\n"},
        },
    )
    conflict = _conflict(client, "sys_1")
    res = client.post(
        "/api/patches/p/resolve-conflict",
        json={"conflict_id": conflict["conflict_id"], "source_layer": _layer(conflict, MOD_A)},
    )
    assert res.status_code == 400, res.text
    assert TRUNCATION_BLOCK_REASON in res.json()["detail"]["reason"]


def test_file_override_of_an_object_conflict_stores_the_whole_file(tmp_path: Path, monkeypatch) -> None:
    whole = b"@v = 3\nb_1 = { cost = @v }\nb_2 = { cost = 2 }\n"
    client = _client(
        tmp_path,
        monkeypatch,
        {
            "111": {"common/buildings/a.txt": whole},
            "222": {"common/buildings/b.txt": b"b_1 = { cost = 9 }\nb_2 = { cost = 9 }\n"},
        },
    )
    for key in ("b_1", "b_2"):  # both overrides target the same file with the same content
        entry = _resolve(client, _conflict(client, key), MOD_A, tier_override="file")
        assert entry["tier"] == "file"
        assert entry["content"].encode("utf-8") == whole
    written = tmp_path / "data" / "codex_patches" / "p" / "mod_tree" / "common" / "buildings" / "a.txt"
    assert written.read_bytes() == whole


def test_send_to_patch_rejects_a_layer_that_lacks_the_object(tmp_path: Path, monkeypatch) -> None:
    client = _client(
        tmp_path,
        monkeypatch,
        {
            "111": {"common/buildings/b.txt": b"other = { cost = 1 }\n"},
            "222": {"common/buildings/b.txt": b"b_1 = { cost = 9 }\n"},
        },
    )
    body = {"slug": "p", "category": "common/buildings", "object_id": "b_1", "source_layer": 1}
    assert client.post("/api/catalog/send-to-patch", json=body).status_code == 404
    assert client.post("/api/catalog/send-to-patch", json={**body, "source_layer": 2}).status_code == 200


def test_saving_the_same_object_again_reports_a_replacement(tmp_path: Path, monkeypatch) -> None:
    client = _client(
        tmp_path,
        monkeypatch,
        {
            "111": {"common/buildings/a.txt": b"b_1 = { cost = 1 }\nb_2 = { cost = 1 }\n"},
            "222": {"common/buildings/b.txt": b"b_1 = { cost = 9 }\nb_2 = { cost = 9 }\n"},
        },
    )
    routes = {
        "/api/patches/p/resolve-conflict": {
            "conflict_id": _conflict(client, "b_1")["conflict_id"],
            "source_layer": _layer(_conflict(client, "b_1"), MOD_A),
        },
        "/api/catalog/send-to-patch": {
            "slug": "p",
            "category": "common/buildings",
            "object_id": "b_2",
            "source_layer": _layer(_conflict(client, "b_2"), MOD_A),
        },
    }
    for url, body in routes.items():
        replaced = [client.post(url, json=body).json()["replaced"] for _ in range(2)]
        assert replaced == [False, True], url


def test_git_failure_reaches_the_client_with_its_message(tmp_path: Path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch, {})
    monkeypatch.setattr(
        PatchWorkspace,
        "_commit_if_staged",
        lambda *_args: (_ for _ in ()).throw(GitCommandError("index.lock exists")),
    )
    res = client.post("/api/patches", json={"name": "Q", "slug": "q"})
    assert res.status_code == 500
    assert "index.lock exists" in res.json()["detail"]


def test_create_patch_entry_normalizes_category_for_tech_layout(tmp_path: Path, monkeypatch) -> None:
    client = _client(
        tmp_path,
        monkeypatch,
        {"111": {"common/technology/00_tech.txt": b"tech_x = {\n\tarea = physics\n\ttier = 1\n}\n"}},
    )
    created = client.post(
        "/api/patches/p/entries",
        json={
            "tier": "object",
            "category": "Common/Technology/",
            "key": "tech_x",
            "content": "tech_x = {\n\tarea = physics\n\ttier = 1\n}\n",
        },
    )
    assert created.status_code == 200
    assert created.json()["entry"]["category"] == "common/technology"

    layout = client.post(
        "/api/patches/p/tech-layout",
        json={"edits": [{"tech_id": "tech_x", "tier": 2}]},
    )
    assert layout.status_code == 200
    entries = [e for e in layout.json()["patch"]["entries"] if e["key"] == "tech_x"]
    assert len(entries) == 1
    assert "tier = 2" in entries[0]["content"]


@pytest.mark.parametrize(
    ("category", "rule", "target_filename", "expect_truncation"),
    [
        ("common/solar_system_initializers", "LIOS", None, True),
        ("common/solar_system_initializers", "FIOS", None, True),
        ("common/solar_system_initializers", "LOAD_ORDER", None, True),
        ("common/buildings", "LOAD_ORDER", None, False),
        ("common", "LIOS", "solar_system_initializers/!00_new.txt", True),
    ],
)
def test_create_object_entry_blocks_truncation_and_load_order(
    tmp_path: Path,
    monkeypatch,
    category: str,
    rule: str,
    target_filename: str | None,
    expect_truncation: bool,
) -> None:
    client = _client(tmp_path, monkeypatch, {})
    body: dict[str, Any] = {
        "tier": "object",
        "category": category,
        "key": "sys_bad",
        "rule": rule,
        "content": "sys_bad = { }\n",
    }
    if target_filename is not None:
        body["target_filename"] = target_filename
    res = client.post("/api/patches/p/entries", json=body)
    assert res.status_code == 400, res.text
    if expect_truncation:
        assert TRUNCATION_BLOCK_REASON in res.json()["detail"]["reason"]
    else:
        assert "LOAD_ORDER" in res.json()["detail"]["reason"]


def test_update_object_entry_guards_and_legacy_content_save(tmp_path: Path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch, {})
    # Non-truncation object entry rejects rule changes to LOAD_ORDER / FIOS_TRUNCATE
    b_res = client.post(
        "/api/patches/p/entries",
        json={
            "tier": "object",
            "category": "common",
            "key": "obj_x",
            "rule": "LIOS",
            "target_filename": "buildings/obj_x.txt",
            "content": "obj_x = { }\n",
        },
    )
    assert b_res.status_code == 200, b_res.text
    b_id = b_res.json()["entry"]["entry_id"]

    res_lo = client.put(f"/api/patches/p/entries/{b_id}", json={"rule": "LOAD_ORDER"})
    assert res_lo.status_code == 400, res_lo.text
    assert "LOAD_ORDER" in res_lo.json()["detail"]["reason"]

    res_ft = client.put(f"/api/patches/p/entries/{b_id}", json={"rule": "FIOS_TRUNCATE"})
    assert res_ft.status_code == 400, res_ft.text
    assert TRUNCATION_BLOCK_REASON in res_ft.json()["detail"]["reason"]

    # Moving a category="common" object entry into solar_system_initializers/ via target_filename is blocked
    res_move = client.put(
        f"/api/patches/p/entries/{b_id}",
        json={"target_filename": "solar_system_initializers/!00_new.txt"},
    )
    assert res_move.status_code == 400, res_move.text
    assert TRUNCATION_BLOCK_REASON in res_move.json()["detail"]["reason"]

    # Seed a legacy tier="object" entry in common/solar_system_initializers directly in workspace
    ws = PatchWorkspace(tmp_path / "data" / "codex_patches")
    legacy = PatchEntry(
        entry_id="legacy0123456789",
        tier="object",
        category="common/solar_system_initializers",
        key="sys_leg",
        rule="FIOS",
        target_filename="!00_codex_p.txt",
        content="sys_leg = { class = rl_standard_stars }\n",
    )
    ws.upsert_entry("p", legacy)

    # Updating rule on legacy truncation entry is refused even with LIOS or FIOS
    for rule in ("LIOS", "FIOS"):
        res_rule = client.put(f"/api/patches/p/entries/{legacy.entry_id}", json={"rule": rule})
        assert res_rule.status_code == 400, res_rule.text
        assert TRUNCATION_BLOCK_REASON in res_rule.json()["detail"]["reason"]

    # Content-only PUT sending unchanged target_filename succeeds (HTTP 200)
    res_content = client.put(
        f"/api/patches/p/entries/{legacy.entry_id}",
        json={
            "content": "sys_leg = { class = sc_black_hole }\n",
            "target_filename": "!00_codex_p.txt",
        },
    )
    assert res_content.status_code == 200, res_content.text
    assert res_content.json()["entry"]["content"] == "sys_leg = { class = sc_black_hole }\n"


def test_resolve_ssi_file_override_and_send_to_patch_blocked(tmp_path: Path, monkeypatch) -> None:
    folder = "common/solar_system_initializers"
    client = _client(
        tmp_path,
        monkeypatch,
        {
            "111": {f"{folder}/00_a.txt": b"sys_1 = { class = rl_standard_stars }\n"},
            "222": {f"{folder}/01_b.txt": b"sys_1 = { class = sc_black_hole }\n"},
        },
    )
    conflict = _conflict(client, "sys_1")
    entry = _resolve(client, conflict, MOD_A, tier_override="file")
    assert entry["tier"] == "file"
    assert entry["rule"] == "LOAD_ORDER"
    written = tmp_path / "data" / "codex_patches" / "p" / "mod_tree" / folder / "00_a.txt"
    assert written.exists()

    send_res = client.post(
        "/api/catalog/send-to-patch",
        json={"slug": "p", "category": folder, "object_id": "sys_1"},
    )
    assert send_res.status_code == 400, send_res.text
    assert TRUNCATION_BLOCK_REASON in send_res.json()["detail"]["reason"]


def test_file_tier_ssi_restore_saves_and_deploys_at_exact_relpath(
    tmp_path: Path, monkeypatch
) -> None:
    restore_rel = "common/solar_system_initializers/~zz_codex_compat-lost-systems_1.txt"
    client = _client(tmp_path, monkeypatch, {})
    created = client.post(
        "/api/patches/p/entries",
        json={
            "tier": "file",
            "category": "common/solar_system_initializers",
            "key": restore_rel,
            "target_filename": restore_rel,
            "content": "sys_restored = { class = rl_standard_stars }\n",
        },
    )
    assert created.status_code == 200, created.text
    dep = client.post("/api/patches/p/deploy")
    assert dep.status_code == 200, dep.text
    written = tmp_path / "data" / "codex_patches" / "p" / "mod_tree" / restore_rel
    assert written.read_text(encoding="utf-8") == "sys_restored = { class = rl_standard_stars }\n"
