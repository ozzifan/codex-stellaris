"""API tests for /api/validate/game-update* endpoints and CodexState epoch caching."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from stellaris_codex.api.app import create_app
from stellaris_codex.api.state import CodexState
from stellaris_codex.env import discover_paths
from stellaris_codex.index.cache import CACHE_VERSION, parse_manifest_file_objects
from stellaris_codex.model.types import StellarisPaths
from stellaris_codex.validate.script_check import ScriptDocFinding, ScriptDocReport
from stellaris_codex.vanilla_snapshots import (
    INDEX_MEMBER,
    MANIFEST_MEMBER,
    VanillaSnapshotStore,
)


def _headers() -> dict[str, str]:
    return {"X-Codex-Request": "1"}


def _make_client(app: Any) -> TestClient:
    return TestClient(app, base_url="http://127.0.0.1:8765", headers=_headers())


def _write_snapshot_zip(
    store: VanillaSnapshotStore,
    snapshot_id: str,
    files: dict[str, str],
    *,
    captured_at: str = "2027-01-01T00:00:00Z",
    cache_version: int = CACHE_VERSION,
) -> Path:
    store.snapshots_dir.mkdir(parents=True, exist_ok=True)
    zip_path = store.snapshots_dir / f"{snapshot_id}.zip"
    text_files: dict[str, dict[str, Any]] = {}
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for display_rel, content in files.items():
            norm_rel = display_rel.replace("\\", "/").lstrip("/").lower()
            raw = content.encode("utf-8")
            zf.writestr(f"game/{display_rel}", raw)
            objs = parse_manifest_file_objects(raw, norm_rel)[0]
            text_files[norm_rel] = {
                "display_path": display_rel,
                "size": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "objects": [
                    {
                        "object_id": o.object_id,
                        "kind": o.kind,
                        "normalized_hash": o.normalized_hash,
                    }
                    for o in objs
                ],
            }
        zf.writestr(
            INDEX_MEMBER,
            json.dumps(
                {
                    "format_version": 1,
                    "snapshot_id": snapshot_id,
                    "cache_version": cache_version,
                    "text_files": text_files,
                    "binary_files": {},
                }
            ),
        )
        zf.writestr(
            MANIFEST_MEMBER,
            json.dumps(
                {
                    "format_version": 1,
                    "snapshot_id": snapshot_id,
                    "captured_at": captured_at,
                    "script_docs_included": False,
                }
            ),
        )
    return zip_path


def _setup_env(
    tmp_path: Path,
    *,
    raw_version: str = "v4.6.0",
    with_error_log: bool = False,
) -> tuple[Path, Path, Path]:
    game = tmp_path / "game"
    user = tmp_path / "user"
    data = tmp_path / "data"
    (game / "common" / "buildings").mkdir(parents=True)
    (game / "launcher-settings.json").write_text(
        json.dumps(
            {
                "version": raw_version.lstrip("v"),
                "rawVersion": raw_version,
                "modsCompatibilityVersion": "4.6",
            }
        ),
        encoding="utf-8",
    )
    (game / "common" / "buildings" / "00_b.txt").write_text(
        "b_alpha = {\n\tcost = 150\n}\n",
        encoding="utf-8",
    )

    mod_a = user / "mod" / "mod_a"
    (mod_a / "common" / "buildings").mkdir(parents=True)
    (mod_a / "common" / "inline_scripts").mkdir(parents=True)
    (mod_a / "common" / "buildings" / "00_b.txt").write_text(
        "b_alpha = {\n\tcost = 999\n}\n",
        encoding="utf-8",
    )
    (mod_a / "common" / "inline_scripts" / "test_script.txt").write_text(
        "@foo = @[ 1 + 2 ]\ncategory = research\n",
        encoding="utf-8",
    )
    (user / "mod" / "mod_a.mod").write_text(
        f'name="Mod A"\npath="{mod_a.as_posix()}"\nsupported_version="4.6.*"\n',
        encoding="utf-8",
    )

    mod_b = user / "mod" / "mod_b"
    (mod_b / "common" / "buildings").mkdir(parents=True)
    (mod_b / "common" / "buildings" / "00_b.txt").write_text(
        "b_alpha = {\n\tcost = 222\n}\n",
        encoding="utf-8",
    )
    (user / "mod" / "mod_b.mod").write_text(
        f'name="Mod B"\npath="{mod_b.as_posix()}"\nsupported_version="4.6.*"\n',
        encoding="utf-8",
    )

    (user / "dlc_load.json").write_text(
        json.dumps(
            {
                "enabled_mods": ["mod/mod_a.mod", "mod/mod_b.mod"],
                "disabled_dlcs": [],
            }
        ),
        encoding="utf-8",
    )

    if with_error_log:
        logs_dir = user / "logs"
        logs_dir.mkdir(parents=True)
        (logs_dir / "error.log").write_text(
            "[12:00:00][trigger_impl.cpp:1]: Error in file: mod/mod_b/common/buildings/00_b.txt line: 1\n"
            "[12:00:00][trigger_impl.cpp:2]: Script Error: invalid thing in common/buildings/00_b.txt line: 2\n",
            encoding="utf-8",
        )

    data.mkdir(parents=True)
    return game, user, data


def test_get_game_update_with_no_game_dir_returns_200(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    paths = StellarisPaths(game_dir=None, user_dir=None, workshop_dir=None)
    app = create_app(paths=paths, data_root=data)
    client = _make_client(app)

    resp = client.get("/api/validate/game-update")
    assert resp.status_code == 200
    body = resp.json()
    assert body["scanned"] is False
    assert body["current_snapshot_id"] is None
    assert body["default_old_snapshot_id"] is None
    assert body["default_new_snapshot_id"] is None
    assert body["default_new_is_current"] is False
    assert body["vanilla_snapshot_capturing"] is False
    assert "vanilla_snapshot_status" in body
    assert body["snapshots"] == []
    assert body["script_docs_scanned"] is False
    assert body["script_docs_truncated"] is False
    assert body["error_log_available"] is False
    assert body["error_log_compare_mode"] == "all"
    assert any(p["pack_id"] == "4.6" for p in body["rule_packs"])


def test_get_game_update_one_snapshot_and_uncaptured_current_metadata(tmp_path: Path):
    game, user, data = _setup_env(tmp_path, raw_version="v4.6.0")
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    store = app.state.codex.vanilla_snapshot_store
    _write_snapshot_zip(
        store,
        "4.5.4",
        {"common/buildings/00_b.txt": "b_alpha = {\n\tcost = 100\n}\n"},
        captured_at="2026-12-01T00:00:00Z",
    )

    client = _make_client(app)
    resp = client.get("/api/validate/game-update")
    assert resp.status_code == 200
    body = resp.json()
    assert body["scanned"] is False
    assert body["current_snapshot_id"] == "4.6.0"
    assert body["default_new_snapshot_id"] == "4.5.4"
    assert body["default_new_is_current"] is False
    assert body["default_old_snapshot_id"] is None
    assert body["vanilla_snapshot_capturing"] is False
    assert body["vanilla_snapshot_status"] is None
    assert len(body["snapshots"]) == 1
    assert body["snapshot_warnings"] == []


def test_get_game_update_reversed_snapshot_order_warns(tmp_path: Path):
    game, user, data = _setup_env(tmp_path, raw_version="v4.5.0")
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    store = app.state.codex.vanilla_snapshot_store
    _write_snapshot_zip(
        store,
        "4.5.0",
        {"common/buildings/00_b.txt": "b_alpha = {\n\tcost = 100\n}\n"},
        captured_at="2026-12-01T00:00:00Z",
    )
    _write_snapshot_zip(
        store,
        "4.6.0",
        {"common/buildings/00_b.txt": "b_alpha = {\n\tcost = 150\n}\n"},
        captured_at="2027-01-01T00:00:00Z",
    )

    client = _make_client(app)
    resp = client.get("/api/validate/game-update")
    assert resp.status_code == 200
    body = resp.json()
    assert body["current_snapshot_id"] == "4.5.0"
    assert body["default_new_snapshot_id"] == "4.5.0"
    assert body["default_new_is_current"] is True
    assert body["default_old_snapshot_id"] == "4.6.0"
    assert body["snapshot_warnings"]
    assert "4.6.0" in body["snapshot_warnings"][0]
    assert "4.5.0" in body["snapshot_warnings"][0]


def test_scan_happy_path_and_mod_rollup_joins_all_four_signals(tmp_path: Path):
    game, user, data = _setup_env(tmp_path, raw_version="v4.6.0", with_error_log=True)
    # Add a custom user rule pack alongside bundled 4.6.json.
    knowledge_dir = data / "knowledge"
    knowledge_dir.mkdir(parents=True)
    (knowledge_dir / "custom.json").write_text(
        json.dumps(
            {
                "version": "custom",
                "rules": [
                    {
                        "id": "custom-cost-check",
                        "status": "lead",
                        "logged": False,
                        "folders": ["common/buildings"],
                        "old": r"cost\s*=\s*222",
                        "new": "Use updated cost",
                        "matches": ["cost = 222"],
                        "ignores": ["cost = 999"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    store = app.state.codex.vanilla_snapshot_store
    _write_snapshot_zip(
        store,
        "4.5.4",
        {"common/buildings/00_b.txt": "b_alpha = {\n\tcost = 100\n}\n"},
        captured_at="2026-12-01T00:00:00Z",
    )
    _write_snapshot_zip(
        store,
        "4.6.0",
        {"common/buildings/00_b.txt": "b_alpha = {\n\tcost = 150\n}\n"},
        captured_at="2027-01-01T00:00:00Z",
    )

    # Seed cached Script Docs report with certain, uncertain, and BOM findings + truncated=True.
    app.state.codex.script_doc_report = ScriptDocReport(
        scanned=True,
        docs_available=True,
        docs_stale=False,
        vanilla_available=True,
        docs_source="test",
        playset_slug=app.state.codex.active_slug,
        game_version="v4.6.0",
        installed_game_version="v4.6.0",
        generated_at="2027-01-01T00:00:00Z",
        elapsed_ms=1,
        scanned_mod_count=2,
        scanned_file_count=2,
        skipped_file_count=0,
        truncated=True,
        total_findings=10,
        summary={"total": 3, "certain": 1, "uncertain": 1, "bom": 1},
        findings=[
            ScriptDocFinding(
                file="common/buildings/00_b.txt",
                line=1,
                name="bad_effect",
                kind="unknown",
                ctx="effect",
                uncertain=False,
                mod_name="Mod A",
                registry_id="mod/mod_a.mod",
            ),
            ScriptDocFinding(
                file="common/buildings/00_b.txt",
                line=2,
                name="maybe_trigger",
                kind="unsure",
                ctx="trigger",
                uncertain=True,
                mod_name="Mod A",
                registry_id="mod/mod_a.mod",
            ),
            ScriptDocFinding(
                file="common/buildings/00_b.txt",
                line=1,
                name="UTF-8 BOM",
                kind="bom",
                ctx="effect",
                uncertain=False,
                mod_name="Mod B",
                registry_id="mod/mod_b.mod",
            ),
        ],
    )

    client = _make_client(app)
    resp = client.post("/api/validate/game-update/scan", json={})
    assert resp.status_code == 200
    body = resp.json()
    assert body["scanned"] is True
    assert body["script_docs_scanned"] is True
    assert body["script_docs_truncated"] is True
    assert body["error_log_compare_mode"] in {"all", "last_run", "pinned"}
    assert body["report"]["old_snapshot_id"] == "4.5.4"
    assert body["report"]["new_snapshot_id"] == "4.6.0"
    assert "4.6" in body["report"]["pack_ids"]
    assert "custom" in body["report"]["pack_ids"]
    assert body["report"]["overlap"]["available"] is True
    assert body["report"]["overlap"]["total_overlaps"] >= 2

    rollup_by_id = {row["registry_id"]: row for row in body["mod_rollup"]}
    assert "mod/mod_a.mod" in rollup_by_id
    assert "mod/mod_b.mod" in rollup_by_id

    row_a = rollup_by_id["mod/mod_a.mod"]
    # Mod A is loaded first, so Mod B overrides Mod A on common/buildings/00_b.txt
    assert row_a["overlap_overridden"] >= 1
    # Bundled 4.6 rule inline-script-formula-variable hits mod_a actively.
    assert row_a["migration_active"] >= 1
    assert row_a["script_docs_total"] == 2
    assert row_a["script_docs_certain"] == 1
    assert row_a["script_docs_uncertain"] == 1
    assert row_a["script_docs_bom"] == 0

    row_b = rollup_by_id["mod/mod_b.mod"]
    assert row_b["overlap_active"] >= 1
    assert row_b["migration_active"] >= 1
    assert row_b["migration_active_lead"] >= 1
    assert row_b["migration_active_silent"] >= 1
    assert row_b["script_docs_total"] == 1
    assert row_b["script_docs_bom"] == 1
    assert "error_log_new_unique" in row_b
    assert "error_log_total" in row_b
    assert body["error_log_available"] is True
    assert row_b["error_log_total"] >= 1


def test_scan_with_fewer_than_two_snapshots_still_runs_migration(tmp_path: Path):
    game, user, data = _setup_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = _make_client(app)

    resp = client.post("/api/validate/game-update/scan", json={})
    assert resp.status_code == 200
    body = resp.json()
    assert body["scanned"] is True
    assert body["report"]["overlap"]["available"] is False
    assert "two vanilla snapshots" in body["report"]["overlap"]["reason"].lower()
    assert body["report"]["migration"]["active_findings"] >= 1


def test_scan_with_corrupt_snapshot_returns_200_unavailable_overlap(tmp_path: Path):
    game, user, data = _setup_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    store = app.state.codex.vanilla_snapshot_store
    _write_snapshot_zip(
        store,
        "4.5.4",
        {"common/buildings/00_b.txt": "b_alpha = {\n\tcost = 100\n}\n"},
    )
    bad_zip = store.snapshots_dir / "4.6.0.zip"
    bad_zip.write_bytes(b"not a valid zip file")

    client = _make_client(app)
    resp = client.post(
        "/api/validate/game-update/scan",
        json={"old_snapshot_id": "4.5.4", "new_snapshot_id": "4.6.0"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["scanned"] is True
    assert body["report"]["overlap"]["available"] is False
    assert body["report"]["migration"]["active_findings"] >= 1


def test_scan_validation_errors(tmp_path: Path):
    game, user, data = _setup_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = _make_client(app)

    # Empty pack_ids
    r_empty = client.post("/api/validate/game-update/scan", json={"pack_ids": []})
    assert r_empty.status_code == 400

    # Unknown pack_id
    r_unknown = client.post("/api/validate/game-update/scan", json={"pack_ids": ["does-not-exist"]})
    assert r_unknown.status_code == 400

    # Equal snapshot IDs
    r_equal = client.post(
        "/api/validate/game-update/scan",
        json={"old_snapshot_id": "4.6.0", "new_snapshot_id": "4.6.0"},
    )
    assert r_equal.status_code == 400

    # Invalid snapshot key
    r_bad_key = client.post(
        "/api/validate/game-update/scan",
        json={"old_snapshot_id": "../evil", "new_snapshot_id": "4.6.0"},
    )
    assert r_bad_key.status_code == 400


def test_scan_works_in_read_only_mode(tmp_path: Path):
    game, user, data = _setup_env(tmp_path)
    paths = discover_paths(game_dir=game, user_dir=user)
    app = create_app(paths=paths, data_root=data)
    app.state.codex = CodexState(paths=paths, data_root=data, read_only=True)
    client = _make_client(app)
    resp = client.post("/api/validate/game-update/scan", json={})
    assert resp.status_code == 200
    body = resp.json()
    assert body["scanned"] is True
    assert body["report"]["migration"]["active_findings"] >= 1


def test_resolve_active_invalidates_game_update_report_and_bumps_epoch(tmp_path: Path):
    game, user, data = _setup_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = _make_client(app)

    state = app.state.codex
    epoch_before = state._game_update_epoch
    resp = client.post("/api/validate/game-update/scan", json={})
    assert resp.status_code == 200
    assert state.game_update_report is not None

    state.resolve_active()
    assert state.game_update_report is None
    assert state._game_update_epoch == epoch_before + 1


def test_diff_endpoint_happy_path_and_error_codes(tmp_path: Path):
    game, user, data = _setup_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    store = app.state.codex.vanilla_snapshot_store
    _write_snapshot_zip(
        store,
        "4.5.4",
        {"common/buildings/00_b.txt": "b_alpha = {\n\tcost = 100\n}\n"},
    )
    _write_snapshot_zip(
        store,
        "4.6.0",
        {"common/buildings/00_b.txt": "b_alpha = {\n\tcost = 150\n}\n"},
    )

    client = _make_client(app)
    # Happy path
    r_ok = client.get(
        "/api/validate/game-update/diff",
        params={
            "old_snapshot_id": "4.5.4",
            "new_snapshot_id": "4.6.0",
            "vanilla_relpath": "common/buildings/00_b.txt",
            "mod_relpath": "common/buildings/00_b.txt",
            "mod_registry_id": "mod/mod_b.mod",
            "object_id": "b_alpha",
        },
    )
    assert r_ok.status_code == 200
    diff_body = r_ok.json()
    assert "-cost = 100" in diff_body["old_vs_new_diff"] or "100" in diff_body["old_vs_new_diff"]
    assert "150" in diff_body["old_vs_new_diff"]
    assert "222" in diff_body["new_vs_mod_diff"]
    assert diff_body["mod_name"] == "Mod B"

    # Invalid snapshot key -> 400
    r_bad = client.get(
        "/api/validate/game-update/diff",
        params={
            "old_snapshot_id": "../bad",
            "new_snapshot_id": "4.6.0",
            "vanilla_relpath": "common/buildings/00_b.txt",
            "mod_relpath": "common/buildings/00_b.txt",
            "mod_registry_id": "mod/mod_b.mod",
        },
    )
    assert r_bad.status_code == 400

    # Missing snapshot -> 404
    r_missing = client.get(
        "/api/validate/game-update/diff",
        params={
            "old_snapshot_id": "4.1.0",
            "new_snapshot_id": "4.6.0",
            "vanilla_relpath": "common/buildings/00_b.txt",
            "mod_relpath": "common/buildings/00_b.txt",
            "mod_registry_id": "mod/mod_b.mod",
        },
    )
    assert r_missing.status_code == 404

    # Non-mod layer (layer_index == 0 / vanilla) -> 404
    r_vanilla = client.get(
        "/api/validate/game-update/diff",
        params={
            "old_snapshot_id": "4.5.4",
            "new_snapshot_id": "4.6.0",
            "vanilla_relpath": "common/buildings/00_b.txt",
            "mod_relpath": "common/buildings/00_b.txt",
            "mod_registry_id": "vanilla",
        },
    )
    assert r_vanilla.status_code == 404

    # Path traversal mod_relpath -> 404
    r_traversal = client.get(
        "/api/validate/game-update/diff",
        params={
            "old_snapshot_id": "4.5.4",
            "new_snapshot_id": "4.6.0",
            "vanilla_relpath": "common/buildings/00_b.txt",
            "mod_relpath": "../secret.txt",
            "mod_registry_id": "mod/mod_b.mod",
        },
    )
    assert r_traversal.status_code == 404


def test_moved_object_paths_round_trip_from_scan_to_diff_endpoint(tmp_path: Path):
    game, user, data = _setup_env(tmp_path)
    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    store = app.state.codex.vanilla_snapshot_store
    _write_snapshot_zip(
        store,
        "4.5.4",
        {"common/buildings/00_a.txt": "b_alpha = {\n\tcost = 100\n}\n"},
    )
    _write_snapshot_zip(
        store,
        "4.6.0",
        {"common/buildings/00_b.txt": "b_alpha = {\n\tcost = 150\n}\n"},
    )

    client = _make_client(app)
    r_scan = client.post(
        "/api/validate/game-update/scan",
        json={"old_snapshot_id": "4.5.4", "new_snapshot_id": "4.6.0"},
    )
    assert r_scan.status_code == 200
    item = next(
        i
        for i in r_scan.json()["report"]["overlap"]["items"]
        if i["registry_id"] == "mod/mod_b.mod" and i["object_id"] == "b_alpha"
    )
    assert item["old_vanilla_relpath"] == "common/buildings/00_a.txt"
    assert item["new_vanilla_relpath"] == "common/buildings/00_b.txt"

    r_diff = client.get(
        "/api/validate/game-update/diff",
        params={
            "old_snapshot_id": "4.5.4",
            "new_snapshot_id": "4.6.0",
            "vanilla_relpath": item["vanilla_relpath"],
            "old_vanilla_relpath": item["old_vanilla_relpath"],
            "new_vanilla_relpath": item["new_vanilla_relpath"],
            "mod_relpath": item["mod_relpath"],
            "mod_registry_id": item["registry_id"],
            "object_id": item["object_id"],
        },
    )
    assert r_diff.status_code == 200
    body = r_diff.json()
    assert "-\tcost = 100" in body["old_vs_new_diff"]
    assert "+\tcost = 150" in body["old_vs_new_diff"]
    assert "-\tcost = 150" in body["new_vs_mod_diff"]
    assert "+\tcost = 222" in body["new_vs_mod_diff"]
