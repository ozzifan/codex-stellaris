"""Side-by-side comparison for playsets and playset snapshots."""

from __future__ import annotations

from typing import Any

from stellaris_codex.model.types import ModDescriptor, Playset, PlaysetItem
from stellaris_codex.playsets.store import PlaysetSnapshot


def _mod_positions(items: list[PlaysetItem]) -> dict[str, tuple[int, bool]]:
    """Return 1-based mod positions and enabled flags keyed by registry_id."""
    positions: dict[str, tuple[int, bool]] = {}
    mod_pos = 0
    for item in items:
        if item.type != "mod" or not item.registry_id:
            continue
        mod_pos += 1
        if item.registry_id not in positions:
            positions[item.registry_id] = (mod_pos, bool(item.enabled))
    return positions


def _mod_name(registry_id: str, descriptors: dict[str, ModDescriptor] | None) -> str:
    if descriptors and registry_id in descriptors:
        return descriptors[registry_id].name
    return registry_id


def diff_playsets(
    left: Playset | PlaysetSnapshot,
    right: Playset | PlaysetSnapshot,
    descriptors: dict[str, ModDescriptor] | None = None,
    left_label: str | None = None,
    right_label: str | None = None,
) -> dict[str, Any]:
    """Compare two playsets or snapshots by 1-based mod positions and enabled states."""
    left_map = _mod_positions(left.items)
    right_map = _mod_positions(right.items)

    added: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    toggled: list[dict[str, Any]] = []
    moved: list[dict[str, Any]] = []
    unchanged_count = 0

    for rid, (r_pos, r_enabled) in sorted(right_map.items(), key=lambda kv: kv[1][0]):
        name = _mod_name(rid, descriptors)
        if rid not in left_map:
            added.append(
                {
                    "registry_id": rid,
                    "mod_name": name,
                    "right_pos": r_pos,
                    "enabled": r_enabled,
                }
            )
            continue

        l_pos, l_enabled = left_map[rid]
        if l_enabled != r_enabled:
            toggled.append(
                {
                    "registry_id": rid,
                    "mod_name": name,
                    "left_enabled": l_enabled,
                    "right_enabled": r_enabled,
                    "left_pos": l_pos,
                    "right_pos": r_pos,
                }
            )
        if l_pos != r_pos:
            moved.append(
                {
                    "registry_id": rid,
                    "mod_name": name,
                    "left_pos": l_pos,
                    "right_pos": r_pos,
                    "delta": r_pos - l_pos,
                }
            )
        if l_enabled == r_enabled and l_pos == r_pos:
            unchanged_count += 1

    for rid, (l_pos, l_enabled) in sorted(left_map.items(), key=lambda kv: kv[1][0]):
        if rid not in right_map:
            removed.append(
                {
                    "registry_id": rid,
                    "mod_name": _mod_name(rid, descriptors),
                    "left_pos": l_pos,
                    "enabled": l_enabled,
                }
            )

    return {
        "left_label": left_label if left_label is not None else left.name,
        "right_label": right_label if right_label is not None else right.name,
        "added": added,
        "removed": removed,
        "toggled": toggled,
        "moved": moved,
        "unchanged_count": unchanged_count,
        "summary": {
            "added": len(added),
            "removed": len(removed),
            "toggled": len(toggled),
            "moved": len(moved),
            "unchanged": unchanged_count,
        },
    }
