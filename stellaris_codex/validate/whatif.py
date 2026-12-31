"""Strictly read-only What-If load-order simulator using the real WorldIndex resolver."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from stellaris_codex.index.cache import LayerManifest, build_or_load_layer_manifest
from stellaris_codex.index.resolver import WorldIndex, resolve_world_index
from stellaris_codex.index.vfs import DigestCache, VfsLayerInput
from stellaris_codex.model.types import (
    ConflictRecord,
    GameVersionInfo,
    ModDescriptor,
    Playset,
    PlaysetItem,
)
from stellaris_codex.patch.workspace import PatchWorkspace
from stellaris_codex.playsets.mod_records import calculate_link_enforcement
from stellaris_codex.validate.baseline import audit_baseline
from stellaris_codex.validate.rules import AuditFinding

_MAX_DELTA_ITEMS = 200
_NON_DESTRUCTIVE_SCOPES = frozenset({"additive_merge", "duplicate_ok"})


@dataclass(frozen=True)
class WhatIfAddMod:
    registry_id: str
    placement: Literal["bottom", "top", "index"] = "bottom"
    target_index: int | None = None


@dataclass(frozen=True)
class WhatIfReorder:
    registry_id: str
    target_index: int


@dataclass
class WhatIfRequest:
    add_mods: list[WhatIfAddMod] = field(default_factory=list)
    disable_mods: list[str] = field(default_factory=list)
    reorder_moves: list[WhatIfReorder] = field(default_factory=list)


@dataclass
class WhatIfReport:
    summary: dict[str, int]
    new_conflicts: list[dict[str, Any]] = field(default_factory=list)
    resolved_conflicts: list[dict[str, Any]] = field(default_factory=list)
    winner_changed: list[dict[str, Any]] = field(default_factory=list)
    audit_delta: dict[str, list[AuditFinding]] = field(
        default_factory=lambda: {"new_findings": [], "resolved_findings": []}
    )
    simulated_enabled_order: list[str] = field(default_factory=list)
    link_moves: list[dict[str, Any]] = field(default_factory=list)


def _winner_info(conflict: ConflictRecord) -> tuple[str, str]:
    for entry in conflict.timeline:
        if entry.layer_index == conflict.winner_layer:
            return entry.registry_id, entry.mod_name
    for entry in conflict.timeline:
        if entry.status == "winner":
            return entry.registry_id, entry.mod_name
    return str(conflict.winner_layer), str(conflict.winner_layer)


def _serialize_conflict_summary(conflict: ConflictRecord) -> dict[str, Any]:
    winner_reg, winner_name = _winner_info(conflict)
    return {
        "conflict_id": conflict.conflict_id,
        "tier": conflict.tier,
        "scope": conflict.scope,
        "rule": conflict.rule,
        "category": conflict.category,
        "key": conflict.key,
        "winner_mod": winner_name,
        "winner_registry_id": winner_reg,
        "resolution_reason": conflict.resolution_reason,
        "participant_count": sum(1 for e in conflict.timeline if e.status != "truncated"),
    }


def simulate_whatif(
    playset: Playset | None,
    baseline_world_index: WorldIndex,
    descriptors: dict[str, ModDescriptor],
    request: WhatIfRequest,
    cache_dir: Path,
    steam_items: dict[str, dict[str, Any]] | None = None,
    game_version: GameVersionInfo | None = None,
    user_dir: Path | None = None,
    patch_workspace: PatchWorkspace | None = None,
    manifests: dict[str, LayerManifest] | None = None,
    *,
    acyclic_links: Mapping[str, Sequence[str]] | None = None,
    digest_cache: DigestCache | None = None,
    write_cache: bool = True,
) -> WhatIfReport:
    """Simulate playset changes in memory and return conflict and audit deltas without mutating state."""
    compat_version = game_version.mods_compatibility_version if game_version else None
    steam_map = steam_items or {}

    sim_order: list[str] = []
    if playset is not None:
        sim_order = [
            item.registry_id
            for item in playset.items
            if item.type == "mod" and item.enabled and item.registry_id
        ]

    if request.disable_mods:
        disable_set = set(request.disable_mods)
        sim_order = [rid for rid in sim_order if rid not in disable_set]

    for move in request.reorder_moves:
        if move.registry_id not in sim_order:
            continue
        sim_order.remove(move.registry_id)
        clamped_idx = max(0, min(move.target_index, len(sim_order)))
        sim_order.insert(clamped_idx, move.registry_id)

    for add in request.add_mods:
        if add.registry_id not in descriptors:
            raise ValueError(f"Unknown mod descriptor: {add.registry_id}")
        if add.registry_id in sim_order:
            sim_order.remove(add.registry_id)
        if add.placement == "top":
            sim_order.insert(0, add.registry_id)
        elif add.placement == "index":
            raw_idx = add.target_index if add.target_index is not None else len(sim_order)
            clamped_idx = max(0, min(raw_idx, len(sim_order)))
            sim_order.insert(clamped_idx, add.registry_id)
        else:
            sim_order.append(add.registry_id)

    link_moves_out: list[dict[str, Any]] = []
    if acyclic_links:
        tmp_items = [PlaysetItem(type="mod", registry_id=rid, enabled=True) for rid in sim_order]
        enforced_items, raw_link_moves = calculate_link_enforcement(
            tmp_items, acyclic_links, descriptors
        )
        sim_order = [
            item.registry_id
            for item in enforced_items
            if item.type == "mod" and item.enabled and item.registry_id
        ]
        link_moves_out = [asdict(m) for m in raw_link_moves]

    vanilla_layer = next(
        (layer for layer in baseline_world_index.layers if layer.layer_index == 0),
        VfsLayerInput(
            layer_index=0,
            registry_id="vanilla",
            mod_name="Vanilla",
            root_path=None,
            archive_path=None,
            replace_paths=(),
            manifest=LayerManifest(layer_key="vanilla", source_kind="dir"),
        ),
    )

    existing_manifests: dict[str, LayerManifest] = {
        layer.registry_id: layer.manifest for layer in baseline_world_index.layers if layer.layer_index > 0
    }
    if manifests:
        existing_manifests.update(manifests)

    sim_layers: list[VfsLayerInput] = [vanilla_layer]
    for layer_idx, reg_id in enumerate(sim_order, start=1):
        desc = descriptors.get(reg_id)
        if desc is None:
            continue
        manifest = existing_manifests.get(reg_id)
        if manifest is None:
            manifest, _ = build_or_load_layer_manifest(
                cache_dir,
                layer_key=desc.registry_id,
                root_path=desc.path,
                archive_path=desc.archive,
                write_cache=write_cache,
            )
            existing_manifests[reg_id] = manifest
        sim_layers.append(
            VfsLayerInput(
                layer_index=layer_idx,
                registry_id=desc.registry_id,
                mod_name=desc.name,
                root_path=desc.path,
                archive_path=desc.archive,
                replace_paths=tuple(desc.replace_path),
                manifest=manifest,
            )
        )

    sim_world_index = resolve_world_index(
        sim_layers,
        compat_version=compat_version,
        collect_winning_objects=False,
        digest_cache=digest_cache,
    )

    sim_playset = Playset(
        slug=playset.slug if playset else "whatif",
        name=playset.name if playset else "What-If Simulation",
        source="whatif",
        updated_at=playset.updated_at if playset else "",
        items=[PlaysetItem(type="mod", registry_id=rid, enabled=True) for rid in sim_order],
    )

    base_audit, _ = audit_baseline(
        playset=playset,
        world_index=baseline_world_index,
        descriptors=descriptors,
        steam_items=steam_map,
        game_version=game_version,
        user_dir=user_dir,
        patch_workspace=patch_workspace,
        include_error_log=False,
        index_ready=(playset is not None),
        acyclic_links=acyclic_links,
    )
    sim_audit, _ = audit_baseline(
        playset=sim_playset,
        world_index=sim_world_index,
        descriptors=descriptors,
        steam_items=steam_map,
        game_version=game_version,
        user_dir=user_dir,
        patch_workspace=patch_workspace,
        include_error_log=False,
        index_ready=(playset is not None),
        acyclic_links=acyclic_links,
    )

    base_destructive = {
        c.conflict_id: c
        for c in baseline_world_index.conflicts
        if c.scope not in _NON_DESTRUCTIVE_SCOPES and not c.identical
    }
    sim_destructive = {
        c.conflict_id: c
        for c in sim_world_index.conflicts
        if c.scope not in _NON_DESTRUCTIVE_SCOPES and not c.identical
    }

    new_conflict_records = [
        sim_destructive[cid] for cid in sim_destructive if cid not in base_destructive
    ]
    resolved_conflict_records = [
        base_destructive[cid] for cid in base_destructive if cid not in sim_destructive
    ]

    winner_changed_rows: list[dict[str, Any]] = []
    for cid, after_c in sim_destructive.items():
        before_c = base_destructive.get(cid)
        if before_c is None:
            continue
        before_reg, before_name = _winner_info(before_c)
        after_reg, after_name = _winner_info(after_c)
        if before_reg != after_reg:
            winner_changed_rows.append(
                {
                    "conflict_id": cid,
                    "tier": after_c.tier,
                    "category": after_c.category,
                    "key": after_c.key,
                    "rule": after_c.rule,
                    "before_winner": before_name,
                    "after_winner": after_name,
                    "before_winner_registry_id": before_reg,
                    "after_winner_registry_id": after_reg,
                    "resolution_reason": after_c.resolution_reason,
                }
            )

    base_findings = {f.finding_id: f for f in base_audit.findings}
    sim_findings = {f.finding_id: f for f in sim_audit.findings}
    new_findings = [f for fid, f in sim_findings.items() if fid not in base_findings]
    resolved_findings = [f for fid, f in base_findings.items() if fid not in sim_findings]

    baseline_mod_conflicts = sum(1 for c in baseline_world_index.conflicts if c.scope == "mod_conflict")
    simulated_mod_conflicts = sum(1 for c in sim_world_index.conflicts if c.scope == "mod_conflict")

    summary = {
        "baseline_mod_conflicts": baseline_mod_conflicts,
        "simulated_mod_conflicts": simulated_mod_conflicts,
        "delta_mod_conflicts": simulated_mod_conflicts - baseline_mod_conflicts,
        "new_conflicts_count": len(new_conflict_records),
        "resolved_conflicts_count": len(resolved_conflict_records),
        "winner_changed_count": len(winner_changed_rows),
        "new_audit_errors": sum(1 for f in new_findings if f.severity == "error"),
        "resolved_audit_errors": sum(1 for f in resolved_findings if f.severity == "error"),
    }

    return WhatIfReport(
        summary=summary,
        new_conflicts=[_serialize_conflict_summary(c) for c in new_conflict_records[:_MAX_DELTA_ITEMS]],
        resolved_conflicts=[
            _serialize_conflict_summary(c) for c in resolved_conflict_records[:_MAX_DELTA_ITEMS]
        ],
        winner_changed=winner_changed_rows[:_MAX_DELTA_ITEMS],
        audit_delta={
            "new_findings": new_findings,
            "resolved_findings": resolved_findings,
        },
        simulated_enabled_order=sim_order,
        link_moves=link_moves_out,
    )
