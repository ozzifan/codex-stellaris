"""Import-free validation and naming helpers for frozen mod references."""

from __future__ import annotations

import re
from typing import Literal

WORKSHOP_STORE_KEY_RE = re.compile(r"^[1-9]\d*\Z")
PATCH_STORE_KEY_RE = re.compile(r"^patch_[a-z0-9][a-z0-9_-]*\Z")
DIGEST_RE = re.compile(r"^[0-9a-f]{12}\Z")
FROZEN_WORKSHOP_DESC_RE = re.compile(r"^codex_frozen_([1-9]\d*)_([0-9a-f]{12})\.mod\Z")
FROZEN_PATCH_DESC_RE = re.compile(r"^codex_frozen_patch_([a-z0-9][a-z0-9_-]*)_([0-9a-f]{12})\.mod\Z")

_UGC_REGISTRY_RE = re.compile(r"^ugc_([1-9]\d*)\.mod\Z", re.IGNORECASE)
_PATCH_REGISTRY_RE = re.compile(r"^codex_patch_([a-z0-9][a-z0-9_-]*)\.mod\Z")


def validate_store_key(store_key: str) -> tuple[Literal["workshop", "patch"], str]:
    """Validate a frozen mod store key and return ``(kind, store_key)``."""
    if not isinstance(store_key, str):
        raise ValueError(f"Invalid frozen mod store key: {store_key!r}")
    if WORKSHOP_STORE_KEY_RE.match(store_key):
        return ("workshop", store_key)
    if PATCH_STORE_KEY_RE.match(store_key):
        return ("patch", store_key)
    raise ValueError(f"Invalid frozen mod store key: {store_key!r}")


def validate_digest(digest: str) -> str:
    """Validate a 12-character lowercase hex frozen snapshot digest."""
    if not isinstance(digest, str) or not DIGEST_RE.match(digest):
        raise ValueError(f"Invalid frozen mod digest: {digest!r}")
    return digest


def validate_frozen_ref(frozen_ref: str) -> tuple[str, str]:
    """Validate ``<store_key>/<digest>`` and return ``(store_key, digest)``."""
    if not isinstance(frozen_ref, str):
        raise ValueError(f"Invalid frozen_ref: {frozen_ref!r}")
    parts = frozen_ref.split("/")
    if len(parts) != 2:
        raise ValueError(f"Invalid frozen_ref format (expected '<store_key>/<digest>'): {frozen_ref!r}")
    store_key, digest = parts
    validate_store_key(store_key)
    validate_digest(digest)
    return (store_key, digest)


def expected_store_key_for_registry_id(registry_id: str) -> str | None:
    """Return the expected frozen store key for a Workshop or Codex patch registry ID."""
    if not isinstance(registry_id, str) or registry_id[:4].lower() != "mod/":
        return None
    filename = registry_id[4:]
    match = _UGC_REGISTRY_RE.match(filename)
    if match:
        return match.group(1)
    match = _PATCH_REGISTRY_RE.match(filename)
    if match:
        return f"patch_{match.group(1)}"
    return None


def frozen_descriptor_filename(store_key: str, digest: str) -> str:
    """Return the materialized ``codex_frozen_*.mod`` filename for a frozen snapshot."""
    validate_store_key(store_key)
    validate_digest(digest)
    return f"codex_frozen_{store_key}_{digest}.mod"


def parse_frozen_descriptor_id(registry_id: str) -> tuple[str, str] | None:
    """Parse ``mod/codex_frozen_*.mod`` into ``(base_registry_id, frozen_ref)`` or ``None``."""
    if not isinstance(registry_id, str) or registry_id[:4].lower() != "mod/":
        return None
    filename = registry_id[4:]
    match = FROZEN_WORKSHOP_DESC_RE.match(filename)
    if match:
        wid, digest = match.group(1), match.group(2)
        return (f"mod/ugc_{wid}.mod", f"{wid}/{digest}")
    match = FROZEN_PATCH_DESC_RE.match(filename)
    if match:
        slug, digest = match.group(1), match.group(2)
        return (f"mod/codex_patch_{slug}.mod", f"patch_{slug}/{digest}")
    return None


def map_dlc_or_launcher_id(registry_id: str) -> tuple[str, str | None]:
    """Map a ``dlc_load.json`` or launcher registry ID to ``(base_registry_id, frozen_ref)``."""
    parsed = parse_frozen_descriptor_id(registry_id)
    if parsed is not None:
        return parsed
    return (registry_id, None)
