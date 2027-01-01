"""Unit tests for bundled 4.6 knowledge pack and migration_rules engine."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pytest

from stellaris_codex.index.cache import LayerManifest, parse_manifest_file_objects
from stellaris_codex.index.resolver import resolve_world_index
from stellaris_codex.index.vfs import VfsLayerInput
from stellaris_codex.model.types import FileEntry
from stellaris_codex.validate.migration_rules import (
    RulePackInfo,
    _compile_and_validate_rule,
    analyze_migration_rules,
    bundled_knowledge_dir,
    discover_rule_packs,
    find_rule_offsets,
    strip_comments,
    user_knowledge_dir,
)


def _make_layer(
    tmp_path: Path,
    layer_index: int,
    registry_id: str,
    mod_name: str,
    files: dict[str, str],
    *,
    replace_path: tuple[str, ...] = (),
) -> VfsLayerInput:
    root = tmp_path / f"layer_{layer_index}_{registry_id}"
    root.mkdir(parents=True, exist_ok=True)
    manifest_files: dict[str, FileEntry] = {}
    for display_rel, content in files.items():
        norm_rel = display_rel.replace("\\", "/").lstrip("/").lower()
        target = root / display_rel
        target.parent.mkdir(parents=True, exist_ok=True)
        raw = content.encode("utf-8")
        target.write_bytes(raw)
        objs, warns = parse_manifest_file_objects(raw, norm_rel)
        manifest_files[norm_rel] = FileEntry(
            relpath=norm_rel,
            display_path=display_rel,
            size=len(raw),
            mtime_ns=target.stat().st_mtime_ns,
            sha256=hashlib.sha256(raw).hexdigest(),
            objects=objs,
            warnings=tuple(warns),
        )
    manifest = LayerManifest(layer_key=registry_id, source_kind="dir", files=manifest_files)
    return VfsLayerInput(
        layer_index=layer_index,
        registry_id=registry_id,
        mod_name=mod_name,
        manifest=manifest,
        root_path=root,
        archive_path=None,
        replace_paths=replace_path,
    )


def _write_pack(directory: Path, name: str, payload: Any) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _make_pack(pack_id: str, rules: list[dict[str, Any]], *, source: str = "user") -> RulePackInfo:
    compiled = []
    warnings: list[str] = []
    for raw in rules:
        rule, warns = _compile_and_validate_rule(raw, pack_id)
        warnings.extend(warns)
        assert rule is not None, f"Unexpected rule failure: {warns}"
        compiled.append(rule)
    return RulePackInfo(
        pack_id=pack_id,
        source=source,  # type: ignore[arg-type]
        rule_count=len(compiled),
        confirmed_count=sum(1 for r in compiled if r.status == "confirmed"),
        lead_count=sum(1 for r in compiled if r.status == "lead"),
        warnings=tuple(warnings),
        rules=tuple(compiled),
    )


def test_bundled_4_6_pack_loads_cleanly_with_expected_counts() -> None:
    packs = discover_rule_packs()
    pack_by_id = {p.pack_id: p for p in packs}
    assert "4.6" in pack_by_id
    pack = pack_by_id["4.6"]
    assert pack.source == "bundled"
    assert pack.warnings == ()
    assert pack.rule_count == 83
    assert pack.confirmed_count == 69
    assert pack.lead_count == 14

    logged_true = sum(1 for r in pack.rules if r.logged is True)
    logged_none = sum(1 for r in pack.rules if r.logged is None)
    logged_false = sum(1 for r in pack.rules if r.logged is False)
    assert logged_true == 24
    assert logged_none == 48
    assert logged_false == 11

    rule_ids = {r.id for r in pack.rules}
    assert "inline-script-formula-variable" in rule_ids

    raw_data = json.loads((bundled_knowledge_dir() / "4.6.json").read_text(encoding="utf-8"))
    assert isinstance(raw_data, list)
    assert len(raw_data) == 83
    compiled_by_id = {r.id: r for r in pack.rules}
    for raw in raw_data:
        rule = compiled_by_id[raw["id"]]
        for sample in raw.get("matches", []):
            assert find_rule_offsets(rule, strip_comments(sample)), (
                f"{rule.id} failed matches sample: {sample!r}"
            )
        for sample in raw.get("ignores", []):
            assert not find_rule_offsets(rule, strip_comments(sample)), (
                f"{rule.id} failed ignores sample: {sample!r}"
            )


def test_strip_comments_empty_string_discriminating_inline_script_rule() -> None:
    packs = discover_rule_packs()
    pack = next(p for p in packs if p.pack_id == "4.6")
    rule = next(r for r in pack.rules if r.id == "inline-script-formula-variable")

    sample = "@x = @[ $A$ * 2 ]\n# comment\ncategory = research"
    stripped = strip_comments(sample)
    assert stripped == "@x = @[ $A$ * 2 ]\n\ncategory = research"
    offsets = find_rule_offsets(rule, stripped)
    assert len(offsets) == 1
    assert stripped.count("\n", 0, offsets[0]) + 1 == 1


def test_strip_comments_preserves_hash_inside_quotes() -> None:
    sample = 'name = "Keep # this" # drop this\nvalue = 1'
    assert strip_comments(sample) == 'name = "Keep # this" \nvalue = 1'


def test_without_block_guard_keeps_file_absolute_line_numbers() -> None:
    rule, warns = _compile_and_validate_rule(
        {
            "id": "needs-flag",
            "status": "confirmed",
            "logged": False,
            "folders": ["common/buildings/"],
            "old": r"\bbad_token\b",
            "without": r"\bguard_flag\s*=\s*yes\b",
            "new": "Add guard_flag = yes.",
        },
        "test",
    )
    assert rule is not None
    assert warns == []

    text = (
        "building_ok = {\n"
        "    guard_flag = yes\n"
        "    bad_token = 1\n"
        "}\n"
        "building_bad = {\n"
        "    foo = bar\n"
        "    bad_token = 2\n"
        "}\n"
    )
    stripped = strip_comments(text)
    offsets = find_rule_offsets(rule, stripped)
    assert len(offsets) == 1
    line = stripped.count("\n", 0, offsets[0]) + 1
    assert line == 7


def test_named_at_group_targets_group_line() -> None:
    rule, warns = _compile_and_validate_rule(
        {
            "id": "at-group-test",
            "status": "lead",
            "logged": None,
            "folders": ["common/events/"],
            "old": r"block\s*=\s*\{\s*\n\s*(?P<at>legacy_key\s*=\s*yes)",
            "new": "Replace legacy_key.",
        },
        "test",
    )
    assert rule is not None
    assert warns == []
    assert rule.at_group == "at"

    text = "header = 1\nblock = {\n    legacy_key = yes\n}\n"
    stripped = strip_comments(text)
    offsets = find_rule_offsets(rule, stripped)
    assert len(offsets) == 1
    assert stripped.count("\n", 0, offsets[0]) + 1 == 3


@pytest.mark.parametrize("pattern", ["", "a*", "^"])
def test_empty_match_regex_is_rejected(pattern: str) -> None:
    rule, warns = _compile_and_validate_rule(
        {
            "id": "degenerate",
            "status": "confirmed",
            "logged": True,
            "folders": ["common/buildings/"],
            "old": pattern,
            "new": "Do nothing.",
        },
        "test",
    )
    assert rule is None
    assert len(warns) == 1
    assert "empty string" in warns[0].lower()


def test_non_lowercase_folder_normalized_with_warning() -> None:
    rule, warns = _compile_and_validate_rule(
        {
            "id": "folder-norm",
            "status": "confirmed",
            "logged": None,
            "folders": [r"\Common\Buildings"],
            "old": r"\bfoo\b",
            "new": "Use bar.",
        },
        "test",
    )
    assert rule is not None
    assert rule.folders == ("common/buildings/",)
    assert len(warns) == 1
    assert "common/buildings/" in warns[0]


def test_corrupt_user_pack_and_failing_self_test_are_skipped_with_warnings(
    tmp_path: Path,
) -> None:
    b_dir = tmp_path / "bundled"
    data_root = tmp_path / "data"
    u_dir = user_knowledge_dir(data_root)

    _write_pack(b_dir, "base.json", [])
    _write_pack(u_dir, "corrupt.json", "{ not valid json")
    _write_pack(
        u_dir,
        "mixed.json",
        {
            "version": "1.0",
            "rules": [
                {
                    "id": "bad-match",
                    "status": "confirmed",
                    "logged": True,
                    "folders": ["common/buildings/"],
                    "old": r"\bnever_here\b",
                    "new": "fix",
                    "matches": ["something else"],
                },
                {
                    "id": "bad-ignore",
                    "status": "lead",
                    "logged": False,
                    "folders": ["common/buildings/"],
                    "old": r"\bfoo\b",
                    "new": "fix",
                    "ignores": ["foo = 1"],
                },
                {
                    "id": "good-rule",
                    "status": "confirmed",
                    "logged": None,
                    "folders": ["common/buildings/"],
                    "old": r"\bold_kw\b",
                    "new": "new_kw",
                    "matches": ["old_kw = yes"],
                    "ignores": ["new_kw = yes"],
                },
            ],
        },
    )

    packs = discover_rule_packs(data_root, bundled_dir=b_dir)
    by_id = {p.pack_id: p for p in packs}

    assert by_id["corrupt"].rule_count == 0
    assert by_id["corrupt"].warnings

    assert by_id["mixed"].source == "user"
    assert by_id["mixed"].rule_count == 1
    assert by_id["mixed"].rules[0].id == "good-rule"
    assert len(by_id["mixed"].warnings) == 2


def test_user_pack_replaces_bundled_pack_wholesale(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    u_dir = user_knowledge_dir(data_root)
    _write_pack(
        u_dir,
        "4.6.json",
        [
            {
                "id": "custom-only",
                "status": "lead",
                "logged": False,
                "folders": ["common/buildings/"],
                "old": r"\bcustom_bad\b",
                "new": "Fix custom_bad.",
            }
        ],
    )

    packs = discover_rule_packs(data_root)
    by_id = {p.pack_id: p for p in packs}
    assert by_id["4.6"].source == "user"
    assert by_id["4.6"].rule_count == 1
    assert [r.id for r in by_id["4.6"].rules] == ["custom-only"]


def test_symlinked_user_pack_is_ignored(tmp_path: Path) -> None:
    b_dir = tmp_path / "bundled"
    b_dir.mkdir()
    data_root = tmp_path / "data"
    u_dir = user_knowledge_dir(data_root)
    u_dir.mkdir(parents=True)

    outside = _write_pack(
        tmp_path / "outside",
        "secret.json",
        [
            {
                "id": "from-symlink",
                "status": "confirmed",
                "logged": True,
                "folders": ["common/buildings/"],
                "old": r"\bsecret\b",
                "new": "none",
            }
        ],
    )
    link_path = u_dir / "linked.json"
    try:
        link_path.symlink_to(outside)
    except OSError:
        pytest.skip("OS does not permit symlink creation without elevated privileges")

    packs = discover_rule_packs(data_root, bundled_dir=b_dir)
    assert packs == []


def test_user_knowledge_dir_is_never_created_automatically(tmp_path: Path) -> None:
    data_root = tmp_path / "fresh_data_root"
    u_dir = user_knowledge_dir(data_root)
    assert not u_dir.exists()
    discover_rule_packs(data_root, bundled_dir=tmp_path / "empty_bundled")
    assert not u_dir.exists()
    assert not data_root.exists()


def test_analyze_migration_rules_active_vs_overridden_and_merge_dupl(
    tmp_path: Path,
) -> None:
    vanilla = _make_layer(tmp_path, 0, "vanilla", "Vanilla", {})

    # Mod A:
    # - tier1 file overridden by Mod B (same relpath)
    # - tier2 object overridden by Mod C (cross-file LIOS)
    # - suppressed file via replace_path from Mod D
    # - MERGE/DUPL file (on_actions) stays active even when another mod also has the object
    mod_a = _make_layer(
        tmp_path,
        1,
        "mod_a",
        "Mod A",
        {
            "common/buildings/00_shared.txt": "b_shared = {\n    old_hit = yes\n}\n",
            "common/buildings/01_mod_a.txt": "b_over = {\n    old_hit = yes\n}\n",
            "common/relics/01_suppressed.txt": "r_old = {\n    old_hit = yes\n}\n",
            "common/on_actions/01_a.txt": "on_game_start = {\n    events = { old_hit }\n}\n",
        },
    )
    mod_b = _make_layer(
        tmp_path,
        2,
        "mod_b",
        "Mod B",
        {
            "common/buildings/00_shared.txt": "b_shared = {\n    new_ok = yes\n}\n",
        },
    )
    mod_c = _make_layer(
        tmp_path,
        3,
        "mod_c",
        "Mod C",
        {
            "common/buildings/zz_mod_c.txt": "b_over = {\n    new_ok = yes\n}\n",
        },
    )
    mod_d = _make_layer(
        tmp_path,
        4,
        "mod_d",
        "Mod D",
        {
            "common/on_actions/02_d.txt": "on_game_start = {\n    events = { new_ok }\n}\n",
        },
        replace_path=("common/relics",),
    )

    world = resolve_world_index([vanilla, mod_a, mod_b, mod_c, mod_d])
    pack = _make_pack(
        "test",
        [
            {
                "id": "hit-rule",
                "status": "confirmed",
                "logged": False,
                "folders": ["common/buildings/", "common/relics/", "common/on_actions/"],
                "old": r"\bold_hit\b",
                "new": "Use new_ok.",
            }
        ],
    )

    report = analyze_migration_rules(world, [pack])
    assert report.scanned_mod_count == 4
    assert report.skipped_file_count == 0
    assert report.total_findings == 4
    by_rel = {f.relpath: f for f in report.findings}

    # Tier 1 shadowed
    assert by_rel["common/buildings/00_shared.txt"].overridden is True
    assert by_rel["common/buildings/00_shared.txt"].overridden_by == "Mod B"

    # Tier 2 object shadowed
    assert by_rel["common/buildings/01_mod_a.txt"].overridden is True
    assert by_rel["common/buildings/01_mod_a.txt"].overridden_by == "Mod C"

    # replace_path suppressed
    assert by_rel["common/relics/01_suppressed.txt"].overridden is True
    assert by_rel["common/relics/01_suppressed.txt"].overridden_by == "Mod D"

    # MERGE stays active
    assert by_rel["common/on_actions/01_a.txt"].overridden is False
    assert by_rel["common/on_actions/01_a.txt"].overridden_by is None

    assert report.active_findings == 1
    assert report.overridden_findings == 3
    assert report.per_mod_counts["mod_a"] == {
        "active": 1,
        "overridden": 3,
        "confirmed": 4,
        "lead": 0,
        "silent": 4,
        "active_confirmed": 1,
        "active_lead": 0,
        "active_silent": 1,
    }


def test_strict_three_state_logged_counting(tmp_path: Path) -> None:
    vanilla = _make_layer(tmp_path, 0, "vanilla", "Vanilla", {})
    mod_a = _make_layer(
        tmp_path,
        1,
        "mod_a",
        "Mod A",
        {
            "common/buildings/01_test.txt": "b_1 = {\n    tok_true\n    tok_null\n    tok_false\n}\n",
        },
    )
    world = resolve_world_index([vanilla, mod_a])
    pack = _make_pack(
        "states",
        [
            {
                "id": "r-true",
                "status": "confirmed",
                "logged": True,
                "folders": ["common/buildings/"],
                "old": r"\btok_true\b",
                "new": "fix",
            },
            {
                "id": "r-null",
                "status": "lead",
                "logged": None,
                "folders": ["common/buildings/"],
                "old": r"\btok_null\b",
                "new": "fix",
            },
            {
                "id": "r-false",
                "status": "confirmed",
                "logged": False,
                "folders": ["common/buildings/"],
                "old": r"\btok_false\b",
                "new": "fix",
            },
        ],
    )

    report = analyze_migration_rules(world, [pack])
    assert report.total_findings == 3
    assert report.confirmed_findings == 2
    assert report.lead_findings == 1
    assert report.silent_findings == 1
    assert report.per_mod_counts["mod_a"]["silent"] == 1
    assert report.per_mod_counts["mod_a"]["active_silent"] == 1


def test_unreadable_mod_file_skips_cleanly_and_increments_skipped_count(
    tmp_path: Path,
) -> None:
    vanilla = _make_layer(tmp_path, 0, "vanilla", "Vanilla", {})
    mod_a = _make_layer(
        tmp_path,
        1,
        "mod_a",
        "Mod A",
        {
            "common/buildings/missing.txt": "b_missing = { old_hit = yes }\n",
            "common/buildings/ok.txt": "b_ok = { old_hit = yes }\n",
        },
    )
    # Remove the file on disk after building the manifest to simulate an unreadable file.
    (mod_a.root_path / "common/buildings/missing.txt").unlink()

    world = resolve_world_index([vanilla, mod_a])
    pack = _make_pack(
        "skip",
        [
            {
                "id": "hit",
                "status": "confirmed",
                "logged": True,
                "folders": ["common/buildings/"],
                "old": r"\bold_hit\b",
                "new": "fix",
            }
        ],
    )
    report = analyze_migration_rules(world, [pack])
    assert report.skipped_file_count == 1
    assert report.scanned_file_count == 1
    assert report.total_findings == 1
    assert report.findings[0].relpath == "common/buildings/ok.txt"


def test_pre_cap_per_mod_counts_and_round_robin_capping(tmp_path: Path) -> None:
    vanilla = _make_layer(tmp_path, 0, "vanilla", "Vanilla", {})
    mod_a = _make_layer(
        tmp_path,
        1,
        "mod_a",
        "Mod A",
        {
            "common/buildings/a.txt": "b_a = {\n" + "    old_hit = 1\n" * 5 + "}\n",
        },
    )
    mod_b = _make_layer(
        tmp_path,
        2,
        "mod_b",
        "Mod B",
        {
            "common/buildings/b.txt": "b_b = {\n" + "    old_hit = 2\n" * 5 + "}\n",
        },
    )
    world = resolve_world_index([vanilla, mod_a, mod_b])
    pack = _make_pack(
        "cap",
        [
            {
                "id": "hit",
                "status": "confirmed",
                "logged": False,
                "folders": ["common/buildings/"],
                "old": re.escape("old_hit"),
                "new": "fix",
            }
        ],
    )

    report = analyze_migration_rules(world, [pack], max_findings=4)
    assert report.truncated is True
    assert report.total_findings == 10
    assert report.active_findings == 10
    assert report.silent_findings == 10
    assert len(report.findings) == 4
    assert [f.registry_id for f in report.findings] == [
        "mod_a",
        "mod_b",
        "mod_a",
        "mod_b",
    ]
    assert report.per_mod_counts["mod_a"]["active"] == 5
    assert report.per_mod_counts["mod_b"]["active"] == 5


def test_without_handles_one_line_and_consecutive_blocks_with_accurate_lines() -> None:
    rule, warns = _compile_and_validate_rule(
        {
            "id": "one-line-without",
            "status": "confirmed",
            "logged": False,
            "folders": ["common/buildings/"],
            "old": r"\bbad_token\b",
            "without": r"\bguard_flag\s*=\s*yes\b",
            "new": "Add guard_flag = yes.",
        },
        "test",
    )
    assert rule is not None
    assert warns == []

    text = (
        "ok_one = { guard_flag = yes bad_token = 1 }\n"
        "bad_one = { foo = bar bad_token = 2 }\n"
        'quoted_brace = { desc = "a } b" guard_flag = yes bad_token = 3 }\n'
        "bad_two = { bad_token = 4 } ok_two = { guard_flag = yes bad_token = 5 }\n"
    )
    stripped = strip_comments(text)
    offsets = find_rule_offsets(rule, stripped)
    lines = [stripped.count("\n", 0, off) + 1 for off in offsets]
    assert lines == [2, 4]


def test_fios_truncate_dropped_key_marks_migration_finding_overridden(
    tmp_path: Path,
) -> None:
    from dataclasses import replace

    from stellaris_codex.model.types import TruncatedFileRecord

    vanilla = _make_layer(tmp_path, 0, "vanilla", "Vanilla", {})
    mod_a = _make_layer(
        tmp_path,
        1,
        "mod_a",
        "Mod A",
        {
            "common/buildings/00_a.txt": (
                "b_trigger = {\n\tcost = 10\n}\n"
                "b_dropped = {\n\told_hit = yes\n}\n"
            ),
        },
    )
    base_world = resolve_world_index([vanilla, mod_a])
    trunc_rec = TruncatedFileRecord(
        category="common/buildings",
        truncated_layer=1,
        truncated_mod="Mod A",
        truncated_registry_id="mod_a",
        truncated_relpath="common/buildings/00_a.txt",
        trigger_key="b_trigger",
        trigger_line=1,
        earlier_layer=0,
        earlier_mod="Earlier Mod",
        earlier_registry_id="earlier",
        earlier_relpath="common/buildings/00_earlier.txt",
        dropped_keys=("b_dropped",),
        lost_keys=(),
    )
    winning_without_dropped = {
        k: v for k, v in base_world.winning_objects.items() if k[1] != "b_dropped"
    }
    world = replace(
        base_world,
        winning_objects=winning_without_dropped,
        truncated_files=(trunc_rec,),
    )
    pack = _make_pack(
        "trunc",
        [
            {
                "id": "hit",
                "status": "confirmed",
                "logged": True,
                "folders": ["common/buildings/"],
                "old": r"\bold_hit\b",
                "new": "fix",
            }
        ],
    )
    report = analyze_migration_rules(world, [pack])
    assert report.total_findings == 1
    assert report.findings[0].overridden is True
    assert report.findings[0].overridden_by == "truncated by Earlier Mod (b_trigger)"


def test_bundled_4_6_pack_matches_and_ignores_without_spaces_around_equals() -> None:
    packs = discover_rule_packs()
    pack = next(p for p in packs if p.pack_id == "4.6")
    raw_data = json.loads((bundled_knowledge_dir() / "4.6.json").read_text(encoding="utf-8"))
    compiled_by_id = {r.id: r for r in pack.rules}
    for raw in raw_data:
        rule = compiled_by_id[raw["id"]]
        for sample in raw.get("matches", []):
            collapsed = sample.replace(" = ", "=")
            assert find_rule_offsets(rule, strip_comments(collapsed)), (
                f"{rule.id} failed collapsed matches sample: {collapsed!r}"
            )
        for sample in raw.get("ignores", []):
            collapsed = sample.replace(" = ", "=")
            assert not find_rule_offsets(rule, strip_comments(collapsed)), (
                f"{rule.id} failed collapsed ignores sample: {collapsed!r}"
            )
