"""The three routes that turn a conflict or object into a patch entry must agree."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from stellaris_codex.api.app import create_app
from stellaris_codex.env import discover_paths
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
