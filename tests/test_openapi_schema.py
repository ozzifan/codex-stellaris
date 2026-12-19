"""OpenAPI response model verification tests."""

from __future__ import annotations

from pathlib import Path

from stellaris_codex.api.app import create_app
from stellaris_codex.model.types import StellarisPaths


def test_openapi_schema_exposes_typed_response_models(tmp_path: Path) -> None:
    app = create_app(
        paths=StellarisPaths(game_dir=None, user_dir=None, workshop_dir=None),
        data_root=tmp_path,
        defer_index=False,
    )
    spec = app.openapi()
    schemas = spec["components"]["schemas"]
    paths = spec["paths"]

    expected_refs = {
        ("/api/status", "get"): "StatusResponse",
        ("/api/system/paradox-status", "get"): "ParadoxStatusResponse",
        ("/api/playsets", "get"): "PlaysetsListResponse",
        ("/api/playsets/{slug}/apply", "post"): "ApplyPlaysetResponse",
        ("/api/steam/sync-workshop", "post"): "SyncWorkshopResponse",
        ("/api/patches", "get"): "PatchesListResponse",
        ("/api/conflicts/{conflict_id}/merge-preview", "get"): "MergePreviewResponse",
    }
    for (route_path, method), model_name in expected_refs.items():
        ref = paths[route_path][method]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
        assert ref == f"#/components/schemas/{model_name}"
        assert model_name in schemas

    apply_props = schemas["ApplyPlaysetResponse"]["properties"]
    assert "applied" in apply_props
    assert "enabled_count" in apply_props
    assert "applied_mods" not in apply_props

    sync_props = schemas["SyncWorkshopResponse"]["properties"]
    assert "created" in sync_props
    assert "reindexed" in sync_props
    assert "refreshed_steam_count" in sync_props

    status_props = schemas["StatusResponse"]["properties"]
    assert "has_unapplied_changes" in status_props
    assert "active_mods" in status_props
    assert "last_workshop_sync" in status_props
    assert "non_identical_mod_conflicts" in status_props
    assert "accepted_mod_conflicts" in status_props
    assert "unreviewed_mod_conflicts" in status_props
    assert "accepted_conflicts_total" in status_props
