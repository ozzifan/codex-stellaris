"""Shared FastAPI dependencies, error mappers, and serializers."""

from __future__ import annotations

import sys
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable, Iterator

from fastapi import HTTPException, Request

if TYPE_CHECKING:
    from stellaris_codex.api.state import CodexState

from stellaris_codex.model.types import ConflictRecord, Playset
from stellaris_codex.patch.deploy import UnmanagedModError
from stellaris_codex.patch.materializer import FilenameSelectionError
from stellaris_codex.patch.workspace import (
    GitCommandError,
    GitConflictError,
    GitUnavailableError,
)
from stellaris_codex.playsets.paradox_sync import ParadoxRunningError, get_paradox_process_status
from stellaris_codex.playsets.store import validate_slug, validate_snapshot_id


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_slug_or_400(slug: str) -> str:
    try:
        return validate_slug(slug)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def remember_launcher_playset(
    state: CodexState, ps: Playset, apply_result: dict[str, Any]
) -> None:
    """Store the launcher playset that `ps` was applied to; a failure is only a warning."""
    launcher_id = apply_result["playset_id"]
    if launcher_id is None or launcher_id == ps.launcher_playset_id:
        return
    ps.launcher_playset_id = launcher_id
    try:
        state.store.save_playset(ps, create_auto_snapshot=False)
    except OSError as exc:
        apply_result["warnings"].append(
            f'Codex could not remember which launcher playset belongs to "{ps.name}" ({exc}).'
        )


def _validate_snapshot_id_or_400(snapshot_id: str) -> str:
    try:
        return validate_snapshot_id(snapshot_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@contextmanager
def _patch_http_errors() -> Iterator[None]:
    try:
        yield
    except HTTPException:
        raise
    except FilenameSelectionError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"reason": exc.reason, "blocking_relpath": exc.blocking_relpath},
        ) from exc
    except GitUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except GitCommandError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except (GitConflictError, ParadoxRunningError, UnmanagedModError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (FileNotFoundError, KeyError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _serialize_conflict(
    c: ConflictRecord,
    patched_by: list[dict[str, Any]] | None = None,
    *,
    resolution_fingerprint: str = "",
    accepted: bool = False,
    accepted_at: str | None = None,
    expected: bool = False,
) -> dict[str, Any]:
    return {
        "conflict_id": c.conflict_id,
        "tier": c.tier,
        "scope": c.scope,
        "rule": c.rule,
        "category": c.category,
        "key": c.key,
        "resolution_reason": c.resolution_reason,
        "identical": c.identical,
        "winner_layer": c.winner_layer,
        "losing_layers": list(c.losing_layers),
        "timeline": [asdict(entry) for entry in c.timeline],
        "patched_by": list(patched_by or []),
        "resolution_fingerprint": resolution_fingerprint,
        "accepted": accepted,
        "accepted_at": accepted_at,
        "expected": expected,
    }


def resolve_paradox_status_fn() -> Callable[[], dict[str, bool]]:
    """Resolve get_paradox_process_status dynamically so monkeypatching api.app works without circular imports."""
    app_mod = sys.modules.get("stellaris_codex.api.app")
    if app_mod is not None:
        fn = getattr(app_mod, "get_paradox_process_status", None)
        if callable(fn):
            return fn
    return get_paradox_process_status


def get_codex_state(request: Request) -> CodexState:
    """FastAPI dependency returning the active CodexState from app.state."""
    return request.app.state.codex
