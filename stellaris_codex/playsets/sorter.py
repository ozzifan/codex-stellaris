"""Fixpoint minimal-movement dependency auto-fixer and What-If reorder builder."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Literal

from stellaris_codex.model.types import ModDescriptor, Playset, PlaysetItem
from stellaris_codex.playsets.mod_records import build_link_reachability, enforce_links
from stellaris_codex.validate.baseline import _strip_fork_suffix
from stellaris_codex.validate.rules import match_dependency_name
from stellaris_codex.validate.whatif import WhatIfReorder

FixStrategy = Literal["minimal", "move_requirements_up", "move_dependents_down"]
ConcreteStrategy = Literal["move_requirements_up", "move_dependents_down"]
MatchKind = Literal["exact", "normalized", "jaccard"]


@dataclass(frozen=True)
class DependencyMove:
    registry_id: str
    mod_name: str
    from_pos: int
    to_pos: int
    direction: Literal["up", "down"]
    anchor_registry_id: str
    anchor_mod_name: str
    match_kind: MatchKind
    dependencies: tuple[str, ...]


@dataclass
class DependencyFixPlan:
    strategy_requested: FixStrategy
    strategy_used: ConcreteStrategy
    moves: list[DependencyMove]
    reordered_items: list[PlaysetItem]
    baseline_enabled_order: list[str]
    plan_enabled_order: list[str]
    initial_late_count: int
    remaining_late_count: int
    cycles: list[list[str]]


@dataclass(frozen=True)
class _ResolvedDep:
    dependent_id: str
    dep_name: str
    match_kind: MatchKind
    matched_ids: tuple[str, ...]


@dataclass
class _MoveMeta:
    anchor_id: str
    match_kind: MatchKind
    dependencies: list[str]


def _is_codex_patch(registry_id: str | None) -> bool:
    if not registry_id:
        return False
    return registry_id.startswith("mod/codex_patch_") or registry_id.startswith("codex_patch_")


def _mod_name(registry_id: str, descriptors: dict[str, ModDescriptor]) -> str:
    desc = descriptors.get(registry_id)
    return desc.name if desc is not None else registry_id


def _mod_positions_by_reg(items: list[PlaysetItem]) -> dict[str, int]:
    positions: dict[str, int] = {}
    mod_pos = 0
    for item in items:
        if item.type == "mod" and item.registry_id:
            mod_pos += 1
            if item.registry_id not in positions:
                positions[item.registry_id] = mod_pos
    return positions


def _find_sccs(nodes: list[str], adj: dict[str, list[str]]) -> list[list[str]]:
    """Tarjan's strongly connected components algorithm."""
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[list[str]] = []

    def strongconnect(node: str) -> None:
        nonlocal index_counter
        indices[node] = index_counter
        lowlink[node] = index_counter
        index_counter += 1
        stack.append(node)
        on_stack.add(node)

        for nxt in adj.get(node, ()):
            if nxt not in indices:
                strongconnect(nxt)
                lowlink[node] = min(lowlink[node], lowlink[nxt])
            elif nxt in on_stack:
                lowlink[node] = min(lowlink[node], indices[nxt])

        if lowlink[node] == indices[node]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == node:
                    break
            sccs.append(comp)

    for n in nodes:
        if n not in indices:
            strongconnect(n)
    return sccs


def _extract_cycle_path(scc: list[str], adj: dict[str, list[str]]) -> list[str]:
    """Return a concrete cycle path within a non-trivial strongly connected component."""
    scc_set = set(scc)
    start = scc[0]
    path: list[str] = [start]
    visited: set[str] = {start}

    def dfs(curr: str) -> list[str] | None:
        for nxt in adj.get(curr, ()):
            if nxt not in scc_set:
                continue
            if nxt == start and len(path) > 1:
                return [*path, start]
            if nxt not in visited:
                visited.add(nxt)
                path.append(nxt)
                found = dfs(nxt)
                if found is not None:
                    return found
                path.pop()
        return None

    return dfs(start) or list(scc)


def _count_late(order: list[str], deps: list[_ResolvedDep]) -> int:
    pos = {rid: idx for idx, rid in enumerate(order)}
    late = 0
    for dep in deps:
        dep_idx = pos[dep.dependent_id]
        if min(pos[tid] for tid in dep.matched_ids) > dep_idx:
            late += 1
    return late


def _rebuild_items(original_items: list[PlaysetItem], plan_enabled_order: list[str]) -> list[PlaysetItem]:
    enabled_by_reg: dict[str, PlaysetItem] = {}
    for item in original_items:
        if item.type == "mod" and item.enabled and item.registry_id and item.registry_id not in enabled_by_reg:
            enabled_by_reg[item.registry_id] = item

    enabled_iter = iter(plan_enabled_order)
    reordered: list[PlaysetItem] = []
    for item in original_items:
        if item.type == "mod" and item.enabled and item.registry_id:
            next_rid = next(enabled_iter)
            src_item = enabled_by_reg[next_rid]
            reordered.append(PlaysetItem(**asdict(src_item)))
        else:
            reordered.append(PlaysetItem(**asdict(item)))
    return reordered


def _run_strategy(
    strategy: ConcreteStrategy,
    baseline_enabled_order: list[str],
    all_deps: list[_ResolvedDep],
    acyclic_deps: list[_ResolvedDep],
    original_items: list[PlaysetItem],
    descriptors: dict[str, ModDescriptor],
    *,
    acyclic_links: Mapping[str, Sequence[str]] | None = None,
) -> tuple[list[str], list[PlaysetItem], list[DependencyMove], int]:
    order = list(baseline_enabled_order)
    enabled_set = set(order)
    scoped_links = {
        mod_id: tuple(t for t in targets if t in enabled_set)
        for mod_id, targets in (acyclic_links or {}).items()
        if mod_id in enabled_set
    }
    scoped_links = {m: ts for m, ts in scoped_links.items() if ts}

    def _is_pinned_patch(rid: str) -> bool:
        return _is_codex_patch(rid) and rid not in scoped_links

    non_patch_limit = sum(1 for rid in order if not _is_pinned_patch(rid))
    max_passes = len(order) + 1
    meta_by_reg: dict[str, _MoveMeta] = {}

    def _record_link_moves(raw_moves: list[tuple[str, str]]) -> None:
        for mod_id, anchor_id in raw_moves:
            reason = f"Always load after {_mod_name(anchor_id, descriptors)}"
            prev = meta_by_reg.get(mod_id)
            if prev is None:
                meta_by_reg[mod_id] = _MoveMeta(
                    anchor_id=anchor_id,
                    match_kind="exact",
                    dependencies=[reason],
                )
            else:
                dep_names = list(prev.dependencies)
                if reason not in dep_names:
                    dep_names.append(reason)
                meta_by_reg[mod_id] = _MoveMeta(
                    anchor_id=anchor_id,
                    match_kind=prev.match_kind,
                    dependencies=dep_names,
                )

    # Pin unlinked-in-playset codex_patch_* mods at the bottom, preserving their relative order
    patches = [rid for rid in order if _is_pinned_patch(rid)]
    if patches:
        non_patches = [rid for rid in order if not _is_pinned_patch(rid)]
        new_order = non_patches + patches
        if new_order != order:
            anchor = non_patches[-1] if non_patches else patches[0]
            old_idx = {rid: idx for idx, rid in enumerate(order)}
            for idx, rid in enumerate(new_order):
                if rid in patches and old_idx[rid] != idx:
                    meta_by_reg[rid] = _MoveMeta(
                        anchor_id=anchor,
                        match_kind="exact",
                        dependencies=["Pinned Codex patch mod to bottom"],
                    )
        order = new_order

    if scoped_links:
        pre_items = _rebuild_items(original_items, order)
        pre_items, pre_link_moves = enforce_links(pre_items, scoped_links)
        order = [
            item.registry_id
            for item in pre_items
            if item.type == "mod" and item.enabled and item.registry_id
        ]
        _record_link_moves(pre_link_moves)

    for _ in range(max_passes):
        pos = {rid: idx for idx, rid in enumerate(order)}
        changed = False

        if strategy == "move_dependents_down":
            deps_by_mod: dict[str, list[_ResolvedDep]] = defaultdict(list)
            for dep in acyclic_deps:
                if _is_pinned_patch(dep.dependent_id):
                    continue
                if min(pos[tid] for tid in dep.matched_ids) > pos[dep.dependent_id]:
                    deps_by_mod[dep.dependent_id].append(dep)

            if not deps_by_mod:
                break

            candidates = [rid for rid in list(order) if rid in deps_by_mod]
            for dep_rid in candidates:
                pos = {rid: idx for idx, rid in enumerate(order)}
                cur_idx = pos[dep_rid]
                late_list = [
                    d for d in deps_by_mod[dep_rid] if min(pos[tid] for tid in d.matched_ids) > cur_idx
                ]
                if not late_list:
                    continue

                best_anchor_idx = -1
                best_dep: _ResolvedDep | None = None
                for d in late_list:
                    earliest_match_idx = min(pos[tid] for tid in d.matched_ids)
                    if earliest_match_idx > best_anchor_idx:
                        best_anchor_idx = earliest_match_idx
                        best_dep = d

                if best_dep is None or best_anchor_idx <= cur_idx:
                    continue

                anchor_rid = order[best_anchor_idx]
                target_idx = min(best_anchor_idx, non_patch_limit - 1)
                if target_idx <= cur_idx:
                    continue

                order.pop(cur_idx)
                order.insert(target_idx, dep_rid)
                changed = True

                prev = meta_by_reg.get(dep_rid)
                dep_names = list(prev.dependencies) if prev else []
                for d in late_list:
                    if d.dep_name not in dep_names:
                        dep_names.append(d.dep_name)
                meta_by_reg[dep_rid] = _MoveMeta(
                    anchor_id=anchor_rid,
                    match_kind=best_dep.match_kind,
                    dependencies=dep_names,
                )

        else:  # move_requirements_up
            reqs_by_mod: dict[str, list[_ResolvedDep]] = defaultdict(list)
            for dep in acyclic_deps:
                if min(pos[tid] for tid in dep.matched_ids) > pos[dep.dependent_id]:
                    req_rid = dep.matched_ids[0]
                    if _is_pinned_patch(req_rid):
                        continue
                    reqs_by_mod[req_rid].append(dep)

            if not reqs_by_mod:
                break

            candidates = [rid for rid in list(order) if rid in reqs_by_mod]
            for req_rid in candidates:
                pos = {rid: idx for idx, rid in enumerate(order)}
                cur_idx = pos[req_rid]
                late_list = [
                    d
                    for d in reqs_by_mod[req_rid]
                    if min(pos[tid] for tid in d.matched_ids) > pos[d.dependent_id]
                ]
                if not late_list:
                    continue

                earliest_dep = min(late_list, key=lambda d: pos[d.dependent_id])
                target_idx = pos[earliest_dep.dependent_id]
                if req_rid in scoped_links:
                    floor_idx = max(pos[t] for t in scoped_links[req_rid]) + 1
                    target_idx = max(target_idx, floor_idx)
                if target_idx >= cur_idx:
                    continue

                order.pop(cur_idx)
                order.insert(target_idx, req_rid)
                changed = True

                prev = meta_by_reg.get(req_rid)
                dep_names = list(prev.dependencies) if prev else []
                for d in late_list:
                    if d.dep_name not in dep_names:
                        dep_names.append(d.dep_name)
                meta_by_reg[req_rid] = _MoveMeta(
                    anchor_id=earliest_dep.dependent_id,
                    match_kind=earliest_dep.match_kind,
                    dependencies=dep_names,
                )

        if not changed:
            break

    reordered_items = _rebuild_items(original_items, order)
    if scoped_links:
        reordered_items, post_link_moves = enforce_links(reordered_items, scoped_links)
        order = [
            item.registry_id
            for item in reordered_items
            if item.type == "mod" and item.enabled and item.registry_id
        ]
        _record_link_moves(post_link_moves)
    from_positions = _mod_positions_by_reg(original_items)
    to_positions = _mod_positions_by_reg(reordered_items)

    moves: list[DependencyMove] = []
    for rid in order:
        if rid not in meta_by_reg:
            continue
        from_pos = from_positions[rid]
        to_pos = to_positions[rid]
        if from_pos == to_pos:
            continue
        meta = meta_by_reg[rid]
        anchor_id = meta.anchor_id
        match_kind: MatchKind = meta.match_kind
        dep_names = tuple(meta.dependencies)
        moves.append(
            DependencyMove(
                registry_id=rid,
                mod_name=_mod_name(rid, descriptors),
                from_pos=from_pos,
                to_pos=to_pos,
                direction="up" if to_pos < from_pos else "down",
                anchor_registry_id=anchor_id,
                anchor_mod_name=_mod_name(anchor_id, descriptors),
                match_kind=match_kind,
                dependencies=dep_names,
            )
        )

    remaining_late = _count_late(order, all_deps)
    return order, reordered_items, moves, remaining_late


def plan_dependency_fix(
    playset: Playset,
    descriptors: dict[str, ModDescriptor],
    strategy: FixStrategy = "minimal",
    *,
    acyclic_links: Mapping[str, Sequence[str]] | None = None,
    fork_upstream_map: Mapping[str, str] | None = None,
) -> DependencyFixPlan:
    """Compute a fixpoint minimal-movement dependency fix plan for a playset."""
    enabled_order = [
        item.registry_id
        for item in playset.items
        if item.type == "mod" and item.enabled and item.registry_id
    ]
    enabled_set = set(enabled_order)
    scoped_links = {
        mod_id: tuple(t for t in targets if t in enabled_set)
        for mod_id, targets in (acyclic_links or {}).items()
        if mod_id in enabled_set
    }
    scoped_links = {m: ts for m, ts in scoped_links.items() if ts}
    reachable = build_link_reachability(scoped_links)

    enabled_names: dict[str, list[str]] = defaultdict(list)
    for rid in enabled_order:
        desc = descriptors.get(rid)
        if desc is not None:
            enabled_names[desc.name].append(rid)

    if fork_upstream_map:
        for upstream_id, fork_id in fork_upstream_map.items():
            if fork_id not in enabled_set:
                continue
            up_desc = descriptors.get(upstream_id)
            if up_desc is not None and fork_id not in enabled_names[up_desc.name]:
                enabled_names[up_desc.name].append(fork_id)
            fork_desc = descriptors.get(fork_id)
            if fork_desc is not None:
                base = _strip_fork_suffix(fork_desc.name)
                if base and fork_id not in enabled_names[base]:
                    enabled_names[base].append(fork_id)

    def _expand_with_active_forks(reg_ids: Sequence[str]) -> list[str]:
        if not fork_upstream_map:
            return list(reg_ids)
        expanded: list[str] = []
        seen: set[str] = set()
        for rid in reg_ids:
            if rid not in seen:
                expanded.append(rid)
                seen.add(rid)
            fork_id = fork_upstream_map.get(rid)
            if fork_id and fork_id in enabled_set and fork_id not in seen:
                expanded.append(fork_id)
                seen.add(fork_id)
        return expanded

    all_deps: list[_ResolvedDep] = []
    adj: dict[str, list[str]] = defaultdict(list)
    for dep_rid in enabled_order:
        desc = descriptors.get(dep_rid)
        if desc is None or not desc.dependencies:
            continue
        for dep_name in desc.dependencies:
            match_kind, matched_ids = match_dependency_name(dep_name, enabled_names)
            if match_kind == "missing" or not matched_ids:
                continue
            expanded_ids = _expand_with_active_forks(matched_ids)
            active_matches = tuple(
                tid
                for tid in expanded_ids
                if tid in enabled_set and tid != dep_rid and dep_rid not in reachable.get(tid, ())
            )
            if not active_matches:
                continue
            resolved = _ResolvedDep(
                dependent_id=dep_rid,
                dep_name=dep_name,
                match_kind=match_kind,
                matched_ids=active_matches,
            )
            all_deps.append(resolved)
            for req_rid in active_matches:
                adj[req_rid].append(dep_rid)

    sccs = _find_sccs(enabled_order, adj)
    cycles: list[list[str]] = []
    cyclic_edges: set[tuple[str, str]] = set()
    for scc in sccs:
        if len(scc) > 1:
            cycles.append(_extract_cycle_path(scc, adj))
            scc_set = set(scc)
            for u in scc:
                for v in adj.get(u, ()):
                    if v in scc_set:
                        cyclic_edges.add((u, v))

    acyclic_deps: list[_ResolvedDep] = []
    for dep in all_deps:
        non_cyclic = tuple(tid for tid in dep.matched_ids if (tid, dep.dependent_id) not in cyclic_edges)
        if non_cyclic:
            acyclic_deps.append(
                _ResolvedDep(
                    dependent_id=dep.dependent_id,
                    dep_name=dep.dep_name,
                    match_kind=dep.match_kind,
                    matched_ids=non_cyclic,
                )
            )

    initial_late_count = _count_late(enabled_order, all_deps)

    if strategy == "minimal":
        up_order, up_items, up_moves, up_late = _run_strategy(
            "move_requirements_up",
            enabled_order,
            all_deps,
            acyclic_deps,
            playset.items,
            descriptors,
            acyclic_links=scoped_links,
        )
        down_order, down_items, down_moves, down_late = _run_strategy(
            "move_dependents_down",
            enabled_order,
            all_deps,
            acyclic_deps,
            playset.items,
            descriptors,
            acyclic_links=scoped_links,
        )
        if (up_late, len(up_moves)) <= (down_late, len(down_moves)):
            chosen_strategy: ConcreteStrategy = "move_requirements_up"
            plan_order, reordered_items, moves, remaining_late = up_order, up_items, up_moves, up_late
        else:
            chosen_strategy = "move_dependents_down"
            plan_order, reordered_items, moves, remaining_late = down_order, down_items, down_moves, down_late
    else:
        chosen_strategy = strategy
        plan_order, reordered_items, moves, remaining_late = _run_strategy(
            strategy,
            enabled_order,
            all_deps,
            acyclic_deps,
            playset.items,
            descriptors,
            acyclic_links=scoped_links,
        )

    return DependencyFixPlan(
        strategy_requested=strategy,
        strategy_used=chosen_strategy,
        moves=moves,
        reordered_items=reordered_items,
        baseline_enabled_order=enabled_order,
        plan_enabled_order=plan_order,
        initial_late_count=initial_late_count,
        remaining_late_count=remaining_late,
        cycles=cycles,
    )


def build_whatif_reorders(
    baseline_enabled_order: list[str],
    plan_enabled_order: list[str],
) -> list[WhatIfReorder]:
    """Convert target enabled order into sequential 0-based WhatIfReorder moves."""
    working = list(baseline_enabled_order)
    reorders: list[WhatIfReorder] = []
    for target_idx, rid in enumerate(plan_enabled_order):
        if target_idx >= len(working):
            break
        if working[target_idx] != rid and rid in working:
            working.remove(rid)
            working.insert(target_idx, rid)
            reorders.append(WhatIfReorder(registry_id=rid, target_index=target_idx))
    return reorders
