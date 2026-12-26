"""Which launcher playset a Codex playset is written to (SC-P01), through the API."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from stellaris_codex.api.app import create_app
from stellaris_codex.env import discover_paths
from test_saves_api import _mock_paradox_idle, _setup_env, _write_sav

BETA = {"type": "mod", "registry_id": "mod/ugc_222222222.mod", "enabled": True}
SAME_NAME = "Paradox Active"  # the name of launcher playset "ps-1"


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.game, self.user, self.data, _ = _setup_env(tmp_path, with_exe=True)
        # An unrelated playset first, so that starting Codex does not import and link "ps-1".
        (self.data / "playsets").mkdir(parents=True)
        (self.data / "playsets" / "start.json").write_text(
            json.dumps({"slug": "start", "name": "Start", "items": [BETA]}), encoding="utf-8"
        )
        app = create_app(
            paths=discover_paths(game_dir=self.game, user_dir=self.user), data_root=self.data
        )
        self.client = TestClient(
            app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"}
        )
        self.state = app.state.codex

    def add(self, slug: str, name: str = SAME_NAME) -> None:
        res = self.client.post("/api/playsets", json={"name": name, "slug": slug, "items": [BETA]})
        assert res.status_code == 200 and res.json()["slug"] == slug

    def link(self, slug: str, launcher_id: str | None) -> None:
        path = self.data / "playsets" / f"{slug}.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**raw, "launcher_playset_id": launcher_id}), encoding="utf-8")

    def linked_id(self, slug: str) -> str | None:
        return self.state.store.get_playset(slug).launcher_playset_id

    def apply(self, slug: str, choice: str | None = None) -> dict:
        body = {} if choice is None else {"json": {"launcher_choice": choice}}
        res = self.client.post(f"/api/playsets/{slug}/apply", **body)
        assert res.status_code == 200, res.text
        return res.json()

    def sql(self, query: str, *args: str) -> list[tuple]:
        con = sqlite3.connect(self.user / "launcher-v2.sqlite")
        try:
            rows = con.execute(query, args).fetchall()
            con.commit()
            return rows
        finally:
            con.close()

    def names(self) -> dict[str, str]:
        return dict(self.sql("SELECT id, name FROM playsets"))

    def files(self) -> dict[str, bytes]:
        roots = (self.user, self.data / "playsets")
        return {str(p): p.read_bytes() for r in roots for p in r.rglob("*") if p.is_file()}


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    _mock_paradox_idle(monkeypatch)
    return Env(tmp_path)


def test_import_links_only_the_first_copy(env: Env):
    body = {"source": "sqlite", "playset_id": "ps-1"}
    first = env.client.post("/api/playsets/import/paradox", json=body).json()
    second = env.client.post("/api/playsets/import/paradox", json=body).json()
    assert first["launcher_playset_id"] == "ps-1"
    assert second["slug"] != first["slug"]
    assert second["launcher_playset_id"] is None


def test_clone_and_put_do_not_set_the_launcher_id(env: Env):
    env.add("mine")
    env.link("mine", "ps-1")
    clone = env.client.post("/api/playsets", json={"name": "Copy", "clone_from": "mine"}).json()
    assert clone["launcher_playset_id"] is None
    env.client.put("/api/playsets/mine", json={"name": "New", "launcher_playset_id": "other"})
    assert env.linked_id("mine") == "ps-1"


def test_apply_asks_and_changes_nothing(env: Env):
    env.add("mine")
    before = env.files()
    res = env.apply("mine")
    assert res["applied"] is False
    assert res["enabled_count"] == 0
    assert res["launcher_matches"] == [
        {"id": "ps-1", "mod_count": 1, "created_on": 1700000000000}
    ]
    assert env.files() == before


def test_apply_use_existing_then_never_asks_again(env: Env):
    env.add("mine")
    updated_at = env.state.store.get_playset("mine").updated_at
    res = env.apply("mine", "ps-1")
    assert (res["applied"], res["playset_id"], res["launcher_matches"]) == (True, "ps-1", [])
    saved = env.state.store.get_playset("mine")
    assert (saved.launcher_playset_id, saved.updated_at) == ("ps-1", updated_at)
    assert env.state.store.list_snapshots("mine") == []
    assert env.apply("mine")["playset_id"] == "ps-1"
    assert env.names() == {"ps-1": SAME_NAME}


def test_apply_new_keeps_the_existing_playset(env: Env):
    env.add("mine")
    before = env.sql("SELECT modId, enabled FROM playsets_mods WHERE playsetId = 'ps-1'")
    res = env.apply("mine", "new")
    assert res["applied"] is True
    assert env.linked_id("mine") == res["playset_id"] != "ps-1"
    assert env.names() == {"ps-1": SAME_NAME, res["playset_id"]: SAME_NAME}
    assert env.sql("SELECT modId, enabled FROM playsets_mods WHERE playsetId = 'ps-1'") == before


def test_apply_with_outdated_choice(env: Env):
    env.add("mine")
    assert env.apply("mine", "gone")["launcher_matches"][0]["id"] == "ps-1"
    env.sql("DELETE FROM playsets WHERE id = 'ps-1'")
    res = env.apply("mine", "ps-1")
    assert res["applied"] is True
    assert env.names() == {res["playset_id"]: SAME_NAME}


def test_same_name_playsets_get_their_own_launcher_playset(env: Env):
    env.add("one")
    env.add("two")
    assert env.apply("one", "ps-1")["playset_id"] == "ps-1"
    second = env.apply("two")
    assert second["applied"] is True
    assert second["playset_id"] != "ps-1"

    # A playset file copied by hand holds the same id: the first one applied moves off it.
    env.link("two", "ps-1")
    asked = env.apply("two")
    assert [m["id"] for m in asked["launcher_matches"]] == [second["playset_id"]]
    assert env.apply("two", second["playset_id"])["applied"] is True
    assert env.apply("one")["playset_id"] == "ps-1"


def test_rename_carries_over(env: Env):
    env.add("mine")
    env.apply("mine", "ps-1")
    env.client.put("/api/playsets/mine", json={"name": "Renamed"})
    assert env.apply("mine")["applied"] is True
    assert env.names() == {"ps-1": "Renamed"}


def test_failed_id_save_is_a_warning(env: Env, monkeypatch: pytest.MonkeyPatch):
    env.add("mine", "Fresh")

    def fail(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(env.state.store, "save_playset", fail)
    res = env.apply("mine")
    assert res["applied"] is True
    assert res["warnings"] == [
        'Codex could not remember which launcher playset belongs to "Fresh" (disk full).'
    ]


def test_damaged_playset_file_does_not_block_apply(env: Env):
    env.add("mine", "Fresh")
    (env.data / "playsets" / "broken.json").write_text("{", encoding="utf-8")
    assert env.apply("mine")["applied"] is True


def test_apply_without_a_launcher_database_keeps_the_id(env: Env):
    env.add("mine")
    env.link("mine", "ps-1")
    (env.user / "launcher-v2.sqlite").unlink()
    assert env.apply("mine")["applied"] is True
    assert env.linked_id("mine") == "ps-1"


def test_resume_never_asks_and_remembers_the_id(env: Env, monkeypatch: pytest.MonkeyPatch):
    body = _prepare_resume(env, SAME_NAME)
    popen = "stellaris_codex.api.routers.saves.subprocess.Popen"

    def fail(*_args, **_kwargs):
        raise OSError("no exe")

    monkeypatch.setattr(popen, fail)
    assert env.client.post("/api/saves/resume", json=body).status_code == 500
    created = env.linked_id("mine")
    assert created not in (None, "ps-1")

    monkeypatch.setattr(popen, lambda *_args, **_kwargs: object())
    res = env.client.post("/api/saves/resume", json=body)
    assert res.status_code == 200
    assert not any("separate launcher playset" in w for w in res.json()["warnings"])
    assert env.names() == {"ps-1": SAME_NAME, created: SAME_NAME}

    env.link("mine", None)
    env.sql("DELETE FROM playsets WHERE id = ?", created)
    res = env.client.post("/api/saves/resume", json=body)
    assert res.json()["warnings"] == [
        "Created a separate launcher playset, because Codex does not know whether it created "
        f'the existing one named "{SAME_NAME}".'
    ]


def _fail_dlc_write(*_args, **_kwargs):
    raise PermissionError("dlc_load.json is read-only")


DLC_WRITE = "stellaris_codex.playsets.paradox_sync._atomic_write_json"


def test_failed_dlc_write_leaves_no_launcher_playset_behind(
    env: Env, monkeypatch: pytest.MonkeyPatch
):
    env.client = TestClient(
        env.client.app,
        base_url="http://127.0.0.1:8765",
        headers={"X-Codex-Request": "1"},
        raise_server_exceptions=False,
    )
    env.add("mine", "Fresh")
    with monkeypatch.context() as m:
        m.setattr(DLC_WRITE, _fail_dlc_write)
        assert env.client.post("/api/playsets/mine/apply").status_code == 500
    assert env.sql("SELECT id, name, isActive FROM playsets") == [("ps-1", SAME_NAME, 1)]
    assert env.apply("mine")["applied"] is True


def _prepare_resume(env: Env, name: str) -> dict:
    env.add("mine", name)
    _write_sav(env.user, "camp", "a.sav", empire_name="Empire", mod_names=["Mod Beta"])
    env.client.post("/api/playsets/mine/activate")
    env.client.delete("/api/playsets/start")
    return {"campaign_dir": "camp", "save_filename": "a.sav"}


def test_resume_retries_after_failed_dlc_write_do_not_pile_up(
    env: Env, monkeypatch: pytest.MonkeyPatch
):
    body = _prepare_resume(env, "Fresh")
    monkeypatch.setattr(DLC_WRITE, _fail_dlc_write)
    for _ in range(2):
        assert env.client.post("/api/saves/resume", json=body).status_code == 500
    assert env.names() == {"ps-1": SAME_NAME}


@pytest.mark.parametrize(
    "target",
    [
        "stellaris_codex.api.routers.saves.subprocess.Popen",
        "stellaris_codex.api.routers.saves.write_continue_game",
    ],
)
def test_failed_resume_still_reports_the_separate_playset(
    env: Env, monkeypatch: pytest.MonkeyPatch, target: str
):
    body = _prepare_resume(env, SAME_NAME)

    def fail(*_args, **_kwargs):
        raise OSError("no exe")

    monkeypatch.setattr(target, fail)
    res = env.client.post("/api/saves/resume", json=body)
    assert res.status_code == 500
    assert "Created a separate launcher playset" in res.json()["detail"]


def test_resume_when_the_id_cannot_be_saved(env: Env, monkeypatch: pytest.MonkeyPatch):
    body = _prepare_resume(env, "Fresh")
    monkeypatch.setattr(
        "stellaris_codex.api.routers.saves.subprocess.Popen", lambda *_a, **_k: object()
    )
    save = env.state.store.save_playset

    def fail_with_id(ps, *args, **kwargs):
        if ps.launcher_playset_id:
            raise OSError("disk full")
        return save(ps, *args, **kwargs)

    monkeypatch.setattr(env.state.store, "save_playset", fail_with_id)
    res = env.client.post("/api/saves/resume", json=body)
    assert res.status_code == 200
    assert res.json()["launched"] is True
    assert any("could not remember" in w for w in res.json()["warnings"])


def test_choice_for_a_linked_playset_is_ignored(env: Env):
    env.add("mine")
    env.apply("mine", "ps-1")
    assert env.apply("mine", "new")["playset_id"] == "ps-1"
    assert env.names() == {"ps-1": SAME_NAME}


def test_exported_and_imported_copy_is_not_linked(env: Env):
    env.add("mine")
    env.apply("mine", "ps-1")
    exported = env.client.get("/api/playsets/mine/export/json").json()["export"]
    res = env.client.post("/api/playsets/import/json", json={"data": exported, "slug": "copy"})
    assert res.status_code == 200, res.text
    assert env.linked_id("copy") is None
    assert env.apply("mine")["playset_id"] == "ps-1"
