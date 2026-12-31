"""Unit tests for /api/system/version, /api/system/update/check, and /api/system/update/apply."""

from __future__ import annotations

import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from stellaris_codex.api.app import create_app
from stellaris_codex.api.routers import system as system_router
from stellaris_codex.api.state import SERVER_INSTANCE_ID
from stellaris_codex.model.types import StellarisPaths
from stellaris_codex.version_info import (
    GitUpdateResult,
    UpdateApplyError,
    UpdateCheckError,
    UpdateCheckResult,
    VersionInfo,
)

CSRF_HEADERS = {"X-Codex-Request": "1"}


def _make_paths(tmp_path: Path) -> StellarisPaths:
    game_dir = tmp_path / "game"
    user_dir = tmp_path / "user"
    workshop_dir = tmp_path / "workshop"
    game_dir.mkdir(parents=True, exist_ok=True)
    user_dir.mkdir(parents=True, exist_ok=True)
    workshop_dir.mkdir(parents=True, exist_ok=True)
    return StellarisPaths(game_dir=game_dir, user_dir=user_dir, workshop_dir=workshop_dir)


def _git_info() -> VersionInfo:
    return VersionInfo(
        version="0.1.0-beta.9",
        install_mode="git",
        repo_url="https://github.com/ozzifan/codex-stellaris",
        commit_sha="abc1234",
        branch="main",
        tag="v0.1.0-beta.9",
        commits_since_tag=2,
        dirty=False,
    )


def _installer_info() -> VersionInfo:
    return VersionInfo(
        version="0.1.0-beta.9",
        install_mode="windows-installer",
        repo_url="https://github.com/ozzifan/codex-stellaris",
        commit_sha="abc1234",
        built_at="2026-12-31T00:00:00Z",
    )


def _check_result(*, update_available: bool = True, can_apply_update: bool = True) -> UpdateCheckResult:
    return UpdateCheckResult(
        checked_at="2026-12-31T12:00:00Z",
        update_available=update_available,
        can_apply_update=can_apply_update,
        latest_commit="def5678",
        ahead_count=0,
        behind_count=1 if update_available else 0,
    )


def _make_client(tmp_path: Path, *, client_host: str = "127.0.0.1", indexing: bool = False):
    app = create_app(paths=_make_paths(tmp_path), data_root=tmp_path / "data", defer_index=True)
    if indexing:
        app.state.codex.is_indexing = lambda: True  # type: ignore[method-assign]
    else:
        app.state.codex.is_indexing = lambda: False  # type: ignore[method-assign]
        app.state.codex.has_ready_index = lambda: True  # type: ignore[method-assign]
    client = TestClient(app, base_url="http://127.0.0.1:8765", client=(client_host, 50000))
    return app, client


def test_version_and_check_exempt_from_readiness_gate_while_indexing(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(system_router, "get_version_info", _git_info)
    monkeypatch.setattr(system_router, "check_for_updates", lambda _info: _check_result())
    _app, client = _make_client(tmp_path, indexing=True)

    ver_resp = client.get("/api/system/version")
    assert ver_resp.status_code == 200
    assert ver_resp.json()["version"] == "0.1.0-beta.9"
    assert ver_resp.json()["last_update_check"] is None

    check_resp = client.post("/api/system/update/check", headers=CSRF_HEADERS)
    assert check_resp.status_code == 200
    assert check_resp.json()["update_available"] is True
    assert check_resp.json()["latest_commit"] == "def5678"

    # Session cache is attached to subsequent GET /api/system/version responses.
    ver_after = client.get("/api/system/version")
    assert ver_after.status_code == 200
    assert ver_after.json()["last_update_check"]["latest_commit"] == "def5678"

    # POST /api/system/update/apply remains gated by readiness middleware (503 while indexing).
    apply_resp = client.post("/api/system/update/apply", headers=CSRF_HEADERS)
    assert apply_resp.status_code == 503


def test_loopback_guard_rejects_remote_clients_for_check_and_apply(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(system_router, "get_version_info", _git_info)
    _app, client = _make_client(tmp_path, client_host="192.168.1.50")

    for path in ("/api/system/update/check", "/api/system/update/apply"):
        resp = client.post(path, headers=CSRF_HEADERS)
        assert resp.status_code == 403
        assert resp.json()["detail"] == "This system action is only allowed from localhost."


def test_update_check_maps_error_to_502(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(system_router, "get_version_info", _git_info)

    def _boom(_info):
        raise UpdateCheckError("GitHub API rate limit exceeded")

    monkeypatch.setattr(system_router, "check_for_updates", _boom)
    _app, client = _make_client(tmp_path)

    resp = client.post("/api/system/update/check", headers=CSRF_HEADERS)
    assert resp.status_code == 502
    assert "rate limit" in resp.json()["detail"]


def test_update_apply_in_route_indexing_race_guard_returns_409(tmp_path: Path, monkeypatch):
    from fastapi import HTTPException

    monkeypatch.setattr(system_router, "get_version_info", _git_info)
    monkeypatch.setattr(system_router.runtime, "is_frozen", lambda: False)
    app, _client = _make_client(tmp_path, indexing=True)

    fake_request = MagicMock()
    fake_request.client.host = "127.0.0.1"
    fake_request.app = app

    with pytest.raises(HTTPException) as exc_info:
        system_router.post_system_update_apply(fake_request, state=app.state.codex)
    assert exc_info.value.status_code == 409
    assert "Indexing is currently in progress" in exc_info.value.detail


def test_update_apply_rejects_frozen_or_non_git_with_400(tmp_path: Path, monkeypatch):
    _app, client = _make_client(tmp_path)

    monkeypatch.setattr(system_router.runtime, "is_frozen", lambda: True)
    monkeypatch.setattr(system_router, "get_version_info", _git_info)
    resp_frozen = client.post("/api/system/update/apply", headers=CSRF_HEADERS)
    assert resp_frozen.status_code == 400

    monkeypatch.setattr(system_router.runtime, "is_frozen", lambda: False)
    monkeypatch.setattr(system_router, "get_version_info", _installer_info)
    resp_installer = client.post("/api/system/update/apply", headers=CSRF_HEADERS)
    assert resp_installer.status_code == 400


def test_update_apply_error_clears_cache_and_includes_old_commit_when_present(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(system_router.runtime, "is_frozen", lambda: False)
    monkeypatch.setattr(system_router, "get_version_info", _git_info)
    monkeypatch.setattr(system_router, "check_for_updates", lambda _info: _check_result())
    _app, client = _make_client(tmp_path)

    # First error with old_commit (merge attempted)
    assert client.post("/api/system/update/check", headers=CSRF_HEADERS).status_code == 200

    def _merge_fail():
        raise UpdateApplyError("merge conflict. Run 'git status'.", old_commit="abc1234")

    monkeypatch.setattr(system_router, "apply_git_update", _merge_fail)
    resp = client.post("/api/system/update/apply", headers=CSRF_HEADERS)
    assert resp.status_code == 409
    assert resp.json()["detail"] == {
        "reason": "merge conflict. Run 'git status'.",
        "old_commit": "abc1234",
    }
    assert client.get("/api/system/version").json()["last_update_check"] is None

    # Second error without old_commit (guard failed before merge)
    assert client.post("/api/system/update/check", headers=CSRF_HEADERS).status_code == 200

    def _guard_fail():
        raise UpdateApplyError("Local working tree has uncommitted changes.")

    monkeypatch.setattr(system_router, "apply_git_update", _guard_fail)
    resp2 = client.post("/api/system/update/apply", headers=CSRF_HEADERS)
    assert resp2.status_code == 409
    assert resp2.json()["detail"] == "Local working tree has uncommitted changes."
    assert client.get("/api/system/version").json()["last_update_check"] is None


def test_update_apply_already_up_to_date_clears_cache(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(system_router.runtime, "is_frozen", lambda: False)
    monkeypatch.setattr(system_router, "get_version_info", _git_info)
    monkeypatch.setattr(system_router, "check_for_updates", lambda _info: _check_result())
    monkeypatch.setattr(
        system_router,
        "apply_git_update",
        lambda: GitUpdateResult(old_commit="abc1234", new_commit="abc1234", already_up_to_date=True),
    )
    _app, client = _make_client(tmp_path)

    assert client.post("/api/system/update/check", headers=CSRF_HEADERS).status_code == 200
    resp = client.post("/api/system/update/apply", headers=CSRF_HEADERS)
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "already_up_to_date",
        "instance_id": None,
        "old_commit": "abc1234",
        "new_commit": "abc1234",
        "restart_required": False,
    }
    assert client.get("/api/system/version").json()["last_update_check"] is None


def test_update_apply_restarting_schedules_restart_fn_and_clears_cache(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(system_router.runtime, "is_frozen", lambda: False)
    monkeypatch.setattr(system_router, "get_version_info", _git_info)
    monkeypatch.setattr(system_router, "check_for_updates", lambda _info: _check_result())
    monkeypatch.setattr(
        system_router,
        "apply_git_update",
        lambda: GitUpdateResult(old_commit="abc1234", new_commit="def5678", already_up_to_date=False),
    )
    app, client = _make_client(tmp_path)
    restarted = threading.Event()
    app.state.restart_fn = restarted.set

    assert client.post("/api/system/update/check", headers=CSRF_HEADERS).status_code == 200
    resp = client.post("/api/system/update/apply", headers=CSRF_HEADERS)
    assert resp.status_code == 202
    assert resp.json() == {
        "status": "restarting",
        "instance_id": SERVER_INSTANCE_ID,
        "old_commit": "abc1234",
        "new_commit": "def5678",
        "restart_required": False,
    }
    assert restarted.wait(timeout=2.0)
    assert client.get("/api/system/version").json()["last_update_check"] is None


def test_update_apply_updated_without_restart_fn_sets_restart_required(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(system_router.runtime, "is_frozen", lambda: False)
    monkeypatch.setattr(system_router, "get_version_info", _git_info)
    monkeypatch.setattr(system_router, "check_for_updates", lambda _info: _check_result())
    monkeypatch.setattr(
        system_router,
        "apply_git_update",
        lambda: GitUpdateResult(old_commit="abc1234", new_commit="def5678", already_up_to_date=False),
    )
    _app, client = _make_client(tmp_path)

    assert client.post("/api/system/update/check", headers=CSRF_HEADERS).status_code == 200
    resp = client.post("/api/system/update/apply", headers=CSRF_HEADERS)
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "updated",
        "instance_id": None,
        "old_commit": "abc1234",
        "new_commit": "def5678",
        "restart_required": True,
    }
    assert client.get("/api/system/version").json()["last_update_check"] is None


def test_version_restart_pending_flag(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(system_router, "get_version_info", _git_info)
    app, client = _make_client(tmp_path)

    # Nothing stored -> False
    assert client.get("/api/system/version").json()["restart_pending"] is False

    # Same full commit -> False
    app.state.started_commit_sha = "a" * 40
    monkeypatch.setattr(system_router, "get_head_commit", lambda: "a" * 40)
    assert client.get("/api/system/version").json()["restart_pending"] is False

    # HEAD moved after server start -> True
    monkeypatch.setattr(system_router, "get_head_commit", lambda: "b" * 40)
    assert client.get("/api/system/version").json()["restart_pending"] is True

    # Git failure (returns None) -> False and no error
    monkeypatch.setattr(system_router, "get_head_commit", lambda: None)
    resp = client.get("/api/system/version")
    assert resp.status_code == 200
    assert resp.json()["restart_pending"] is False
