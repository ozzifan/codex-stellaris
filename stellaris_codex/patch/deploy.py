"""Safe deployment and playset integration for Codex-managed local patch mods."""

from __future__ import annotations

import json
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from stellaris_codex.model.types import ModDescriptor, PlaysetItem
from stellaris_codex.patch.materializer import materialize_patch_tree
from stellaris_codex.patch.workspace import PatchWorkspace, _atomic_write_json
from stellaris_codex.playsets.mod_records import calculate_link_enforcement
from stellaris_codex.playsets.paradox_sync import (
    ParadoxRunningError,
    get_paradox_process_status,
)
from stellaris_codex.playsets.store import PlaysetStore, validate_slug
from stellaris_codex.utils import atomic_write_text as _atomic_write_text, rename_with_retry


class UnmanagedModError(RuntimeError):
    """Raised when a target mod folder exists without a `.codex_managed` marker."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _escape_clausewitz_str(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _format_descriptor_text(
    name: str,
    supported_version: str,
    tags: list[str],
    mod_path: str | None = None,
) -> str:
    lines: list[str] = [f'name="{_escape_clausewitz_str(name)}"']
    if mod_path is not None:
        lines.append(f'path="{_escape_clausewitz_str(mod_path)}"')
    if supported_version:
        lines.append(f'supported_version="{_escape_clausewitz_str(supported_version)}"')
    if tags:
        lines.append("tags={")
        for tag in tags:
            lines.append(f'\t"{_escape_clausewitz_str(tag)}"')
        lines.append("}")
    return "\n".join(lines) + "\n"


def _verify_managed_target(target_dir: Path, slug: str) -> bool:
    """Return True if `target_dir` exists and is Codex-managed; raise UnmanagedModError otherwise."""
    if not target_dir.exists():
        return False
    if not target_dir.is_dir():
        raise UnmanagedModError(
            f"Target path '{target_dir}' exists and is not a Codex-managed directory."
        )
    marker_path = target_dir / ".codex_managed"
    if not marker_path.is_file():
        raise UnmanagedModError(
            f"Refusing to modify unmanaged mod folder '{target_dir}' (missing .codex_managed)."
        )
    try:
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise UnmanagedModError(
            f"Refusing to modify mod folder '{target_dir}' with unreadable .codex_managed."
        ) from exc
    if not isinstance(marker, dict) or marker.get("managed_by") != "stellaris-codex":
        raise UnmanagedModError(
            f"Refusing to modify mod folder '{target_dir}' (invalid .codex_managed marker)."
        )
    marker_slug = marker.get("slug")
    if marker_slug is not None and marker_slug != slug:
        raise UnmanagedModError(
            f"Refusing to modify mod folder '{target_dir}' owned by different patch '{marker_slug}'."
        )
    return True


def _require_paradox_not_running() -> None:
    status = get_paradox_process_status()
    if status.get("blocked_apply"):
        raise ParadoxRunningError(
            "Cannot deploy or undeploy patch mods while Stellaris or Paradox Launcher is running."
        )


def deploy_patch(
    workspace: PatchWorkspace,
    slug: str,
    user_dir: Path,
    playset_store: PlaysetStore,
    active_slug: str | None,
    *,
    acyclic_links: Mapping[str, Sequence[str]] | None = None,
    descriptors: Mapping[str, ModDescriptor] | None = None,
) -> dict[str, Any]:
    """Safely deploy a patch mod to `user_dir/mod/` and update the active playset."""
    _require_paradox_not_running()

    slug = validate_slug(slug)
    user_dir = Path(user_dir)
    mod_root = user_dir / "mod"
    target_dir = mod_root / f"codex_patch_{slug}"
    mod_file = mod_root / f"codex_patch_{slug}.mod"
    registry_id = f"mod/codex_patch_{slug}.mod"
    staging_dir = mod_root / f".codex_staging_{slug}"
    old_dir = mod_root / f".codex_old_{slug}"

    # Load patch metadata, entries, and active playset before touching disk.
    meta = workspace._load_meta(slug)
    entries = workspace._load_entries(slug, strict=True)
    patch_dir = workspace._patch_dir(slug)

    playset = None
    if active_slug is not None:
        try:
            playset = playset_store.get_playset(active_slug)
        except FileNotFoundError:
            playset = None

    mod_root.mkdir(parents=True, exist_ok=True)

    # Recover or clean up stale staging / backup directories from interrupted deploys.
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    if old_dir.exists():
        if not target_dir.exists() and (old_dir / ".codex_managed").is_file():
            rename_with_retry(old_dir, target_dir)
        else:
            shutil.rmtree(old_dir)

    had_target = _verify_managed_target(target_dir, slug)

    # Re-materialize mod_tree/ deterministically and copy into staging directory.
    materialize_patch_tree(patch_dir, slug, entries)
    mod_tree = patch_dir / "mod_tree"
    if mod_tree.is_dir():
        shutil.copytree(mod_tree, staging_dir)
    else:
        staging_dir.mkdir(parents=True, exist_ok=True)

    _atomic_write_text(
        staging_dir / "descriptor.mod",
        _format_descriptor_text(
            name=meta.name,
            supported_version=meta.supported_version,
            tags=meta.tags,
        ),
    )
    _atomic_write_json(
        staging_dir / ".codex_managed",
        {"slug": slug, "managed_by": "stellaris-codex"},
    )

    # Re-check process guard right before touching user_dir/mod/.
    _require_paradox_not_running()

    # Windows-safe 3-step directory swap.
    try:
        if had_target:
            rename_with_retry(target_dir, old_dir)
        try:
            rename_with_retry(staging_dir, target_dir)
        except Exception:
            if had_target and old_dir.exists() and not target_dir.exists():
                rename_with_retry(old_dir, target_dir)
            raise
        if had_target and old_dir.exists():
            shutil.rmtree(old_dir)
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)

    # Atomically write <user_dir>/mod/codex_patch_<slug>.mod.
    _atomic_write_text(
        mod_file,
        _format_descriptor_text(
            name=meta.name,
            supported_version=meta.supported_version,
            tags=meta.tags,
            mod_path=target_dir.as_posix(),
        ),
    )

    # Record deployed commit SHA in .deploy_state.json.
    latest_sha = workspace.get_patch_latest_sha(slug)
    now_iso = _utc_now_iso()
    if latest_sha is not None:
        workspace.set_deploy_state(slug, latest_sha, now_iso)

    # Update active playset: preserve position if present, otherwise insert after lowest enabled target or append.
    # Finalized playsets are never mutated by deploy_patch.
    link_moves_out: list[dict[str, Any]] = []
    if playset is not None and not playset.finalized:
        found = False
        for item in playset.items:
            if item.type == "mod" and item.registry_id == registry_id:
                item.enabled = True
                found = True
                break
        if not found:
            targets = set((acyclic_links or {}).get(registry_id, ()))
            lowest_target_idx: int | None = None
            if targets:
                for idx, item in enumerate(playset.items):
                    if item.type == "mod" and item.enabled and item.registry_id in targets:
                        lowest_target_idx = idx
            new_item = PlaysetItem(type="mod", registry_id=registry_id, enabled=True)
            if lowest_target_idx is not None:
                playset.items.insert(lowest_target_idx + 1, new_item)
            else:
                playset.items.append(new_item)
        enforced_items, raw_link_moves = calculate_link_enforcement(
            playset.items, acyclic_links, descriptors
        )
        playset.items = enforced_items
        link_moves_out = [asdict(m) for m in raw_link_moves]
        playset.updated_at = now_iso
        playset_store.save_playset(playset)

    finalized_playsets_keeping_frozen = [
        ps.slug
        for ps in playset_store.list_playsets()
        if ps.finalized
        and any(item.type == "mod" and item.registry_id == registry_id for item in ps.items)
    ]

    return {
        "deployed": True,
        "slug": slug,
        "registry_id": registry_id,
        "target_dir": str(target_dir),
        "mod_file": str(mod_file),
        "last_deployed_sha": latest_sha,
        "last_deployed_at": now_iso,
        "link_moves": link_moves_out,
        "finalized_playsets_keeping_frozen": finalized_playsets_keeping_frozen,
    }


def undeploy_patch(
    workspace: PatchWorkspace,
    slug: str,
    user_dir: Path,
    playset_store: PlaysetStore,
    active_slug: str | None,
) -> dict[str, Any]:
    """Safely remove a Codex-managed patch mod from `user_dir/mod/` and the active playset."""
    _require_paradox_not_running()

    slug = validate_slug(slug)
    user_dir = Path(user_dir)
    mod_root = user_dir / "mod"
    target_dir = mod_root / f"codex_patch_{slug}"
    mod_file = mod_root / f"codex_patch_{slug}.mod"
    registry_id = f"mod/codex_patch_{slug}.mod"

    # Load active playset before touching disk.
    playset = None
    if active_slug is not None:
        try:
            playset = playset_store.get_playset(active_slug)
        except FileNotFoundError:
            playset = None

    if _verify_managed_target(target_dir, slug):
        shutil.rmtree(target_dir)

    if mod_file.is_file():
        mod_file.unlink()

    workspace.set_deploy_state(slug, None)

    if playset is not None and not playset.finalized:
        filtered = [
            item
            for item in playset.items
            if not (item.type == "mod" and item.registry_id == registry_id)
        ]
        if len(filtered) != len(playset.items):
            playset.items = filtered
            playset.updated_at = _utc_now_iso()
            playset_store.save_playset(playset)

    other_playsets_referencing: list[str] = []
    finalized_playsets_keeping_frozen: list[str] = []
    for ps in playset_store.list_playsets():
        has_item = any(item.type == "mod" and item.registry_id == registry_id for item in ps.items)
        if not has_item:
            continue
        if ps.finalized:
            finalized_playsets_keeping_frozen.append(ps.slug)
        if active_slug is not None and ps.slug == active_slug:
            continue
        other_playsets_referencing.append(ps.slug)

    return {
        "undeployed": True,
        "slug": slug,
        "registry_id": registry_id,
        "other_playsets_referencing": other_playsets_referencing,
        "finalized_playsets_keeping_frozen": finalized_playsets_keeping_frozen,
    }
