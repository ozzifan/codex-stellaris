"""FastAPI APIRouter modules for codex; Stellaris."""

from stellaris_codex.api.routers import catalog, conflicts, patches, playsets, system, validate

__all__ = [
    "catalog",
    "conflicts",
    "patches",
    "playsets",
    "system",
    "validate",
]
