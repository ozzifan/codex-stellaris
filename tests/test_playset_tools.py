from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from stellaris_codex.model.types import ModDescriptor, Playset, PlaysetItem
from stellaris_codex.playsets.diff import diff_playsets
from stellaris_codex.playsets.sorter import (
    build_whatif_reorders,
    plan_dependency_fix,
)
from stellaris_codex.playsets.store import (
    MAX_SNAPSHOTS_PER_PLAYSET,
    PlaysetStore,
    validate_snapshot_id,
)


def _mod(reg_id: str, name: str, deps: list[str] | None = None) -> ModDescriptor:
    return ModDescriptor(
        registry_id=reg_id,
        name=name,
        dependencies=list(deps or []),
    )


def _playset(slug: str, name: str, items: list[PlaysetItem]) -> Playset:
    return Playset(
        slug=slug,
        name=name,
        source="manual",
        updated_at="2026-12-15T00:00:00Z",
        items=items,
    )


def test_validate_snapshot_id_rejects_traversal() -> None:
    assert validate_snapshot_id("snap-1_a") == "snap-1_a"
    for bad in ("", "../evil", "..", "a/b", "a\\b", "SnapUpper", ".hidden", "-leading"):
        with pytest.raises(ValueError):
            validate_snapshot_id(bad)


def test_playset_store_auto_snapshot_dedup_coalesce_and_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = PlaysetStore(tmp_path)
    t0 = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)
    now_box = [t0]

    class _FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            dt = now_box[0]
            return dt if tz is None else dt.astimezone(tz)

    monkeypatch.setattr("stellaris_codex.playsets.store.datetime", _FakeDatetime)

    ps0 = _playset(
        "alpha",
        "Alpha",
        [PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True)],
    )
    store.save_playset(ps0)
    assert store.list_snapshots("alpha") == []

    # No-op save does not create a snapshot
    store.save_playset(ps0)
    assert store.list_snapshots("alpha") == []

    # First real edit creates auto_edit snapshot of ps0
    ps1 = _playset(
        "alpha",
        "Alpha",
        [
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),
        ],
    )
    store.save_playset(ps1)
    snaps = store.list_snapshots("alpha")
    assert len(snaps) == 1
    assert snaps[0].reason == "auto_edit"
    assert snaps[0].mod_count == 1
    first_snap_id = snaps[0].snapshot_id

    # Edit within 10s coalesces in place AND preserves original pre-burst state (ps0: 1 mod)
    now_box[0] = t0 + timedelta(seconds=5)
    ps2 = _playset(
        "alpha",
        "Alpha Renamed",
        [
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=False),
        ],
    )
    store.save_playset(ps2)
    snaps = store.list_snapshots("alpha")
    assert len(snaps) == 1
    assert snaps[0].snapshot_id == first_snap_id
    assert snaps[0].name == "Alpha"
    assert snaps[0].mod_count == 1
    assert [i.registry_id for i in snaps[0].items] == ["mod/a.mod"]

    # Edit after >10s creates a new auto_edit snapshot
    now_box[0] = t0 + timedelta(seconds=20)
    ps3 = _playset(
        "alpha",
        "Alpha v3",
        [
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
        ],
    )
    store.save_playset(ps3)
    snaps = store.list_snapshots("alpha")
    assert len(snaps) == 2

    # Restore an older snapshot: restores both name and items, and writes pre_restore snapshot
    now_box[0] = t0 + timedelta(seconds=30)
    target_id = snaps[-1].snapshot_id
    restored = store.restore_snapshot("alpha", target_id)
    assert restored.name == store.get_snapshot("alpha", target_id).name
    assert restored.items == store.get_snapshot("alpha", target_id).items

    snaps_after = store.list_snapshots("alpha")
    assert snaps_after[0].reason == "pre_restore"
    assert snaps_after[0].name == "Alpha v3"

    # delete_playset cleans .snapshots/<slug>/
    assert (tmp_path / ".snapshots" / "alpha").is_dir()
    assert store.delete_playset("alpha") is True
    assert not (tmp_path / ".snapshots" / "alpha").exists()


def test_playset_store_ring_buffer_prunes_non_manual_before_manual(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = PlaysetStore(tmp_path)
    t0 = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)
    now_box = [t0]

    class _FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            dt = now_box[0]
            return dt if tz is None else dt.astimezone(tz)

    monkeypatch.setattr("stellaris_codex.playsets.store.datetime", _FakeDatetime)

    ps = _playset(
        "ring",
        "Ring",
        [PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True)],
    )
    store.save_playset(ps)

    # Create 2 manual snapshots first (oldest)
    for i in range(2):
        now_box[0] = t0 + timedelta(seconds=i * 20)
        store.create_snapshot("ring", reason="manual", label=f"keep-{i}")

    # Create 26 auto_edit snapshots (total 28 -> pruned to 25, manuals preserved)
    for i in range(26):
        now_box[0] = t0 + timedelta(seconds=100 + i * 20)
        store.create_snapshot("ring", reason="auto_edit", label=f"auto-{i}")

    snaps = store.list_snapshots("ring")
    assert len(snaps) == MAX_SNAPSHOTS_PER_PLAYSET
    manual_labels = [s.label for s in snaps if s.reason == "manual"]
    assert sorted(manual_labels) == ["keep-0", "keep-1"]


def test_diff_playsets_added_removed_toggled_moved_unchanged() -> None:
    descriptors = {
        "mod/a.mod": _mod("mod/a.mod", "Mod A"),
        "mod/b.mod": _mod("mod/b.mod", "Mod B"),
        "mod/c.mod": _mod("mod/c.mod", "Mod C"),
        "mod/d.mod": _mod("mod/d.mod", "Mod D"),
        "mod/e.mod": _mod("mod/e.mod", "Mod E"),
    }
    left = _playset(
        "left",
        "Left",
        [
            PlaysetItem(type="separator", id="s1", title="Core"),
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),   # 1 -> 1 (unchanged)
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),   # 2 -> 3 (moved +1, toggled)
            PlaysetItem(type="mod", registry_id="mod/c.mod", enabled=True),   # 3 -> 2 (moved -1)
            PlaysetItem(type="mod", registry_id="mod/d.mod", enabled=False),  # 4 -> removed
        ],
    )
    right = _playset(
        "right",
        "Right",
        [
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),   # 1
            PlaysetItem(type="mod", registry_id="mod/c.mod", enabled=True),   # 2
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=False),  # 3
            PlaysetItem(type="mod", registry_id="mod/e.mod", enabled=True),   # 4 -> added
        ],
    )

    diff = diff_playsets(left, right, descriptors=descriptors)
    assert diff["left_label"] == "Left"
    assert diff["right_label"] == "Right"
    assert diff["unchanged_count"] == 1
    assert diff["added"] == [
        {"registry_id": "mod/e.mod", "mod_name": "Mod E", "right_pos": 4, "enabled": True}
    ]
    assert diff["removed"] == [
        {"registry_id": "mod/d.mod", "mod_name": "Mod D", "left_pos": 4, "enabled": False}
    ]
    assert diff["toggled"] == [
        {
            "registry_id": "mod/b.mod",
            "mod_name": "Mod B",
            "left_enabled": True,
            "right_enabled": False,
            "left_pos": 2,
            "right_pos": 3,
        }
    ]
    assert diff["moved"] == [
        {"registry_id": "mod/c.mod", "mod_name": "Mod C", "left_pos": 3, "right_pos": 2, "delta": -1},
        {"registry_id": "mod/b.mod", "mod_name": "Mod B", "left_pos": 2, "right_pos": 3, "delta": 1},
    ]
    assert diff["summary"] == {"added": 1, "removed": 1, "toggled": 1, "moved": 2, "unchanged": 1}


def test_plan_dependency_fix_baseline_late_rule_and_minimal_one_move() -> None:
    # 5 patches above 1 base mod -> minimal chooses move_requirements_up in 1 move
    descriptors: dict[str, ModDescriptor] = {
        "mod/base.mod": _mod("mod/base.mod", "Base Overhaul"),
    }
    items: list[PlaysetItem] = []
    for i in range(1, 6):
        rid = f"mod/patch_{i}.mod"
        descriptors[rid] = _mod(rid, f"Patch {i}", deps=["Base Overhaul"])
        items.append(PlaysetItem(type="mod", registry_id=rid, enabled=True))
    items.append(PlaysetItem(type="mod", registry_id="mod/base.mod", enabled=True))

    ps = _playset("p", "P", items)
    plan = plan_dependency_fix(ps, descriptors, strategy="minimal")

    assert plan.strategy_used == "move_requirements_up"
    assert plan.initial_late_count == 5
    assert plan.remaining_late_count == 0
    assert len(plan.moves) == 1
    move = plan.moves[0]
    assert move.registry_id == "mod/base.mod"
    assert move.from_pos == 6
    assert move.to_pos == 1
    assert move.direction == "up"
    assert plan.plan_enabled_order[0] == "mod/base.mod"

    # Exact baseline.py rule: if one of multiple matching mods is already above, NOT late
    multi_desc = {
        "mod/req_early.mod": _mod("mod/req_early.mod", "Shared Core"),
        "mod/dep.mod": _mod("mod/dep.mod", "Dependent", deps=["Shared Core"]),
        "mod/req_late.mod": _mod("mod/req_late.mod", "Shared Core"),
    }
    multi_ps = _playset(
        "m",
        "M",
        [
            PlaysetItem(type="mod", registry_id="mod/req_early.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/dep.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/req_late.mod", enabled=True),
        ],
    )
    multi_plan = plan_dependency_fix(multi_ps, multi_desc)
    assert multi_plan.initial_late_count == 0
    assert multi_plan.moves == []


def test_plan_dependency_fix_multipass_convergence_and_preservation() -> None:
    # Chain: C depends on B, B depends on A. Order is [C, B, A] -> move_dependents_down needs 2 passes
    descriptors = {
        "mod/a.mod": _mod("mod/a.mod", "Mod A"),
        "mod/b.mod": _mod("mod/b.mod", "Mod B", deps=["Mod A"]),
        "mod/c.mod": _mod("mod/c.mod", "Mod C", deps=["Mod B"]),
        "mod/disabled.mod": _mod("mod/disabled.mod", "Disabled"),
        "mod/codex_patch_main.mod": _mod("mod/codex_patch_main.mod", "Codex Patch", deps=["Mod C"]),
    }
    ps = _playset(
        "chain",
        "Chain",
        [
            PlaysetItem(type="separator", id="sep1", title="Top"),
            PlaysetItem(type="mod", registry_id="mod/c.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/disabled.mod", enabled=False),
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/codex_patch_main.mod", enabled=True),
        ],
    )
    plan = plan_dependency_fix(ps, descriptors, strategy="move_dependents_down")
    assert plan.remaining_late_count == 0
    assert plan.plan_enabled_order == [
        "mod/a.mod",
        "mod/b.mod",
        "mod/c.mod",
        "mod/codex_patch_main.mod",
    ]
    # Separator at index 0 and disabled mod at index 2 stay in place
    assert plan.reordered_items[0].type == "separator"
    assert plan.reordered_items[2].registry_id == "mod/disabled.mod"
    assert plan.reordered_items[2].enabled is False
    assert plan.reordered_items[-1].registry_id == "mod/codex_patch_main.mod"

    # build_whatif_reorders reproduces plan_enabled_order sequentially
    reorders = build_whatif_reorders(plan.baseline_enabled_order, plan.plan_enabled_order)
    sim = list(plan.baseline_enabled_order)
    for mv in reorders:
        sim.remove(mv.registry_id)
        sim.insert(max(0, min(mv.target_index, len(sim))), mv.registry_id)
    assert sim == plan.plan_enabled_order


def test_plan_dependency_fix_cycle_and_match_kind() -> None:
    descriptors = {
        "mod/a.mod": _mod("mod/a.mod", "Cycle A", deps=["Cycle B"]),
        "mod/b.mod": _mod("mod/b.mod", "Cycle B", deps=["Cycle A"]),
        "mod/norm_dep.mod": _mod("mod/norm_dep.mod", "Norm Dep", deps=["UI Overhaul (3.12)"]),
        "mod/norm_base.mod": _mod("mod/norm_base.mod", "UI Overhaul [4.0]"),
        "mod/jacc_dep.mod": _mod("mod/jacc_dep.mod", "Jacc Dep", deps=["Planetary Diversity Exotic Worlds"]),
        "mod/jacc_base.mod": _mod("mod/jacc_base.mod", "Planetary Diversity Exotic"),
    }
    ps = _playset(
        "cyc",
        "Cycle",
        [
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/norm_dep.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/norm_base.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/jacc_dep.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/jacc_base.mod", enabled=True),
        ],
    )
    plan = plan_dependency_fix(ps, descriptors, strategy="minimal")
    assert len(plan.cycles) >= 1
    kinds_by_reg = {m.registry_id: m.match_kind for m in plan.moves}
    # Either the base moved up or the dep moved down; match_kind should reflect normalized & jaccard
    assert "normalized" in kinds_by_reg.values()
    assert "jaccard" in kinds_by_reg.values()


def test_sorter_reports_pinned_codex_patch_move() -> None:
    descriptors = {
        "mod/codex_patch_main.mod": _mod("mod/codex_patch_main.mod", "Codex Patch"),
        "mod/a.mod": _mod("mod/a.mod", "Mod A"),
    }
    ps = _playset(
        "patch-top",
        "Patch Top",
        [
            PlaysetItem(type="mod", registry_id="mod/codex_patch_main.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
        ],
    )
    plan = plan_dependency_fix(ps, descriptors, strategy="minimal")
    assert plan.plan_enabled_order == ["mod/a.mod", "mod/codex_patch_main.mod"]
    patch_moves = [m for m in plan.moves if m.registry_id == "mod/codex_patch_main.mod"]
    assert len(patch_moves) == 1
    assert patch_moves[0].from_pos == 1
    assert patch_moves[0].to_pos == 2


def test_sorter_acyclic_links_patch_pinning_and_none_regression() -> None:
    descriptors = {
        "mod/a.mod": _mod("mod/a.mod", "Mod A"),
        "mod/b.mod": _mod("mod/b.mod", "Mod B"),
        "mod/disabled_t.mod": _mod("mod/disabled_t.mod", "Disabled Target"),
        "mod/codex_patch_linked.mod": _mod("mod/codex_patch_linked.mod", "Linked Patch"),
        "mod/codex_patch_unlinked.mod": _mod("mod/codex_patch_unlinked.mod", "Unlinked Patch"),
        "mod/codex_patch_dislink.mod": _mod("mod/codex_patch_dislink.mod", "Disabled Link Patch"),
    }
    ps = _playset(
        "pinning",
        "Pinning",
        [
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/codex_patch_linked.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/codex_patch_unlinked.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/codex_patch_dislink.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/disabled_t.mod", enabled=False),
        ],
    )
    # None regression: all three patches pinned to bottom
    plan_none = plan_dependency_fix(ps, descriptors, strategy="minimal", acyclic_links=None)
    assert plan_none.plan_enabled_order == [
        "mod/a.mod",
        "mod/b.mod",
        "mod/codex_patch_linked.mod",
        "mod/codex_patch_unlinked.mod",
        "mod/codex_patch_dislink.mod",
    ]

    # With links: linked-to-enabled patch stays near Mod A; disabled/missing-target & unlinked pin to bottom
    links = {
        "mod/codex_patch_linked.mod": ["mod/a.mod"],
        "mod/codex_patch_dislink.mod": ["mod/disabled_t.mod", "mod/missing.mod"],
    }
    plan = plan_dependency_fix(ps, descriptors, strategy="minimal", acyclic_links=links)
    assert plan.plan_enabled_order == [
        "mod/a.mod",
        "mod/codex_patch_linked.mod",
        "mod/b.mod",
        "mod/codex_patch_unlinked.mod",
        "mod/codex_patch_dislink.mod",
    ]


def test_sorter_links_override_contradicting_deps_and_cycles_and_respect_disabled() -> None:
    # Direct & two-hop chain override + cycle breaking
    descriptors = {
        "mod/a.mod": _mod("mod/a.mod", "Mod A", deps=["Mod B"]),
        "mod/b.mod": _mod("mod/b.mod", "Mod B", deps=["Mod A"]),
        "mod/c.mod": _mod("mod/c.mod", "Mod C", deps=["Mod A"]),
        "mod/mid.mod": _mod("mod/mid.mod", "Mid"),
    }
    ps = _playset(
        "override",
        "Override",
        [
            PlaysetItem(type="mod", registry_id="mod/a.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/mid.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/b.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/c.mod", enabled=True),
        ],
    )
    # Control without links: A<->B cycle exists and C depends on A (not late)
    control = plan_dependency_fix(ps, descriptors, strategy="minimal")
    assert len(control.cycles) == 1

    # Link B -> mid -> A (two-hop): overrides A->B (breaking cycle!) and link C -> A doesn't break anything
    links = {"mod/b.mod": ["mod/mid.mod"], "mod/mid.mod": ["mod/a.mod"]}
    plan = plan_dependency_fix(ps, descriptors, strategy="minimal", acyclic_links=links)
    assert plan.cycles == []
    assert plan.initial_late_count == 0
    assert plan.remaining_late_count == 0

    # Chain through a disabled mod must NOT suppress a real late dependency
    dis_descs = {
        "mod/dep.mod": _mod("mod/dep.mod", "Dep", deps=["Req"]),
        "mod/req.mod": _mod("mod/req.mod", "Req"),
        "mod/dis.mod": _mod("mod/dis.mod", "Disabled Bridge"),
    }
    dis_ps = _playset(
        "dis-bridge",
        "Disabled Bridge",
        [
            PlaysetItem(type="mod", registry_id="mod/dep.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/dis.mod", enabled=False),
            PlaysetItem(type="mod", registry_id="mod/req.mod", enabled=True),
        ],
    )
    dis_links = {"mod/req.mod": ["mod/dis.mod"], "mod/dis.mod": ["mod/dep.mod"]}
    dis_plan = plan_dependency_fix(dis_ps, dis_descs, strategy="minimal", acyclic_links=dis_links)
    assert dis_plan.initial_late_count == 1
    assert dis_plan.remaining_late_count == 0


def test_sorter_move_requirements_up_clamp_and_pre_enforce_and_combined_reasons() -> None:
    # [T, D, R] with D depends on R, R -> T => clamps R right below T: [T, R, D]
    descs1 = {
        "mod/t.mod": _mod("mod/t.mod", "Target T"),
        "mod/d.mod": _mod("mod/d.mod", "Dep D", deps=["Req R"]),
        "mod/r.mod": _mod("mod/r.mod", "Req R"),
    }
    ps1 = _playset(
        "clamp",
        "Clamp",
        [
            PlaysetItem(type="mod", registry_id="mod/t.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/d.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/r.mod", enabled=True),
        ],
    )
    plan_clamp = plan_dependency_fix(
        ps1, descs1, strategy="move_requirements_up", acyclic_links={"mod/r.mod": ["mod/t.mod"]}
    )
    assert plan_clamp.plan_enabled_order == ["mod/t.mod", "mod/r.mod", "mod/d.mod"]
    assert plan_clamp.remaining_late_count == 0

    # [D, R, X, T] with D depends on R, R -> T => pre-enforce puts R below T, then minimal moves D down => [X, T, R, D]
    descs2 = {
        "mod/d.mod": _mod("mod/d.mod", "Dep D", deps=["Req R"]),
        "mod/r.mod": _mod("mod/r.mod", "Req R"),
        "mod/x.mod": _mod("mod/x.mod", "Mod X"),
        "mod/t.mod": _mod("mod/t.mod", "Target T"),
    }
    ps2 = _playset(
        "pre-enf",
        "Pre-Enforce",
        [
            PlaysetItem(type="mod", registry_id="mod/d.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/r.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/x.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/t.mod", enabled=True),
        ],
    )
    # Control without links: D depends on R so R moves above D instead of below T
    control_pre = plan_dependency_fix(ps2, descs2, strategy="minimal")
    assert control_pre.plan_enabled_order == ["mod/r.mod", "mod/d.mod", "mod/x.mod", "mod/t.mod"]

    plan_pre = plan_dependency_fix(
        ps2, descs2, strategy="minimal", acyclic_links={"mod/r.mod": ["mod/t.mod"]}
    )
    assert plan_pre.plan_enabled_order == ["mod/x.mod", "mod/t.mod", "mod/r.mod", "mod/d.mod"]
    assert plan_pre.remaining_late_count == 0

    # Mod moved by both strategy and enforcement keeps combined dependency reasons
    # [M, T, R] with M depends on R (exact/normalized) and M -> T
    # Wait: M moves below T via pre-enforce, and below R via strategy
    descs3 = {
        "mod/m.mod": _mod("mod/m.mod", "Mod M", deps=["Req R"]),
        "mod/t.mod": _mod("mod/t.mod", "Target T"),
        "mod/r.mod": _mod("mod/r.mod", "Req R"),
    }
    ps3 = _playset(
        "combined",
        "Combined",
        [
            PlaysetItem(type="mod", registry_id="mod/m.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/t.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/r.mod", enabled=True),
        ],
    )
    plan_comb = plan_dependency_fix(
        ps3, descs3, strategy="move_dependents_down", acyclic_links={"mod/m.mod": ["mod/t.mod"]}
    )
    assert plan_comb.plan_enabled_order == ["mod/t.mod", "mod/r.mod", "mod/m.mod"]
    m_moves = [m for m in plan_comb.moves if m.registry_id == "mod/m.mod"]
    assert len(m_moves) == 1
    assert "Always load after Target T" in m_moves[0].dependencies
    assert "Req R" in m_moves[0].dependencies

    # Zero-net-displacement link move is excluded: [M, T, L, Z] with M->T, T->Z, L->T
    descs4 = {
        "mod/m.mod": _mod("mod/m.mod", "M"),
        "mod/t.mod": _mod("mod/t.mod", "T"),
        "mod/l.mod": _mod("mod/l.mod", "L"),
        "mod/z.mod": _mod("mod/z.mod", "Z"),
    }
    ps4 = _playset(
        "zero-net",
        "Zero Net",
        [
            PlaysetItem(type="mod", registry_id="mod/m.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/t.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/l.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/z.mod", enabled=True),
        ],
    )
    plan_zero = plan_dependency_fix(
        ps4,
        descs4,
        strategy="minimal",
        acyclic_links={"mod/m.mod": ["mod/t.mod"], "mod/t.mod": ["mod/z.mod"], "mod/l.mod": ["mod/t.mod"]},
    )
    assert plan_zero.plan_enabled_order == ["mod/z.mod", "mod/t.mod", "mod/l.mod", "mod/m.mod"]
    assert [m.registry_id for m in plan_zero.moves] == ["mod/m.mod"]


def test_sorter_minimal_tie_break_uses_total_move_count_with_links() -> None:
    # Start: [D, X1, X2, R] with D depending on R, and X1 -> D, X2 -> D.
    # Pre-enforce: already valid (X1 and X2 are below D).
    # - move_requirements_up: [R, D, X1, X2] -> 1 move (R moves up).
    # - move_dependents_down: D moves below R, dragging X1 and X2 below D -> 3 moves (D, X1, X2).
    # Both achieve remaining_late_count == 0; minimal picks move_requirements_up.
    descs = {
        "mod/d.mod": _mod("mod/d.mod", "Dependent D", deps=["Req R"]),
        "mod/x1.mod": _mod("mod/x1.mod", "Follower X1"),
        "mod/x2.mod": _mod("mod/x2.mod", "Follower X2"),
        "mod/r.mod": _mod("mod/r.mod", "Req R"),
    }
    ps = _playset(
        "tie-break",
        "Tie Break",
        [
            PlaysetItem(type="mod", registry_id="mod/d.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/x1.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/x2.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/r.mod", enabled=True),
        ],
    )
    links = {"mod/x1.mod": ["mod/d.mod"], "mod/x2.mod": ["mod/d.mod"]}

    plan_up = plan_dependency_fix(ps, descs, strategy="move_requirements_up", acyclic_links=links)
    plan_down = plan_dependency_fix(ps, descs, strategy="move_dependents_down", acyclic_links=links)
    plan_min = plan_dependency_fix(ps, descs, strategy="minimal", acyclic_links=links)

    assert plan_up.remaining_late_count == 0
    assert plan_down.remaining_late_count == 0
    assert len(plan_up.moves) == 1
    assert len(plan_down.moves) == 3
    assert plan_min.strategy_used == "move_requirements_up"
    assert len(plan_min.moves) == 1
    assert plan_min.plan_enabled_order == ["mod/r.mod", "mod/d.mod", "mod/x1.mod", "mod/x2.mod"]



