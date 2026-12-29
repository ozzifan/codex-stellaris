"""Tests for Phase 1 error.log parser, attribution, diff engine, and baseline store."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from stellaris_codex.index.resolver import WinningObject, WorldIndex
from stellaris_codex.index.vfs import LayerManifest, VfsLayerInput
from stellaris_codex.model.types import (
    ConflictRecord,
    FileEntry,
    GameVersionInfo,
    ModDescriptor,
    ObjectDef,
    Playset,
    PlaysetItem,
    ProvenanceEntry,
)
from stellaris_codex.validate import baseline as baseline_mod
from stellaris_codex.validate.error_log import (
    MAX_LINE_BUCKETS_PER_GROUP,
    MAX_MESSAGE_CHARS,
    MAX_SIGNATURES_PER_SIDE,
    AggregatedLogEntry,
    ErrorBaselineSchemaError,
    ErrorBaselineStore,
    aggregate_with_disk_roots,
    build_baseline_slot,
    build_disk_roots,
    classify_error_log_entries,
    compute_signature_hashes,
    compute_staleness_warnings,
    diff_error_log_report,
    extract_raw_path_and_line,
    group_log_entries,
    normalize_message_for_signature,
    parse_raw_log_groups,
    read_session_game_version,
    truncate_message,
)


def _make_layer(
    layer_index: int,
    registry_id: str,
    mod_name: str,
    files: dict[str, FileEntry] | None = None,
) -> VfsLayerInput:
    return VfsLayerInput(
        layer_index=layer_index,
        registry_id=registry_id,
        mod_name=mod_name,
        root_path=None,
        archive_path=None,
        replace_paths=(),
        manifest=LayerManifest(layer_key=registry_id, source_kind="dir", files=files or {}),
    )


def _make_fe(
    relpath: str,
    objects: tuple[ObjectDef, ...] = (),
) -> FileEntry:
    return FileEntry(
        relpath=relpath,
        display_path=relpath,
        size=100,
        mtime_ns=1,
        sha256="abc123",
        objects=objects,
    )


def _make_world(
    layers: list[VfsLayerInput],
    active_files: dict[str, tuple[int, FileEntry]],
    conflicts: list[ConflictRecord] | None = None,
    winning_objects: dict[tuple[str, str], WinningObject] | None = None,
) -> WorldIndex:
    return WorldIndex(
        layers=layers,
        active_files=active_files,
        conflicts=conflicts or [],
        winning_objects=winning_objects or {},
    )


def _make_desc(registry_id: str, name: str, path: Path | None = None) -> ModDescriptor:
    return ModDescriptor(registry_id=registry_id, name=name, path=path)


def test_backward_compat_regex_and_cache(tmp_path: Path) -> None:
    assert (
        baseline_mod._ERROR_LOG_FILE_RE.pattern
        == r'\bfile:\s*(?:"([^"]+)"|([^\s,;]+))'
    )
    assert baseline_mod._is_benign_error_log_line(
        "[12:00:00][game_singleobjectdatabase.h:170]: Object with key: foo"
    )
    assert baseline_mod.extract_error_log_path(
        '[12:00:00][a.cpp:1]: file: "common/buildings/x.txt" line: 10'
    ) == "common/buildings/x.txt"

    # Legacy positional ErrorLogCache construction remains valid.
    legacy = baseline_mod.ErrorLogCache(10, 20, {"common/a.txt": 1}, 100.0)
    assert legacy.raw_groups == ()
    assert legacy.noise_counts == {}
    assert legacy.missing_mod_paths == ()
    assert legacy.truncated_groups == 0

    log_path = tmp_path / "error.log"
    log_path.write_text(
        '[12:00:00][effect_impl.cpp:12]: Error at file: "/common/a.txt" line: 5\n'
        '[12:00:01][game_singleobjectdatabase.h:170]: Object with key: dup\n'
        '[12:00:02][mod.cpp:1]: Error at file: "mod/ugc_999.mod" line: 1\n',
        encoding="utf-8",
    )
    counts1, mtime1, cache1 = baseline_mod.parse_error_log_cached(log_path, cache=None)
    assert counts1 == {"common/a.txt": 1}
    assert mtime1 is not None
    counts2, mtime2, cache2 = baseline_mod.parse_error_log_cached(log_path, cache=cache1)
    assert cache2 is cache1
    assert counts2 == counts1
    assert mtime2 == mtime1


def test_group_log_entries_and_wall_clock_stripping() -> None:
    text = (
        "leading line one\n"
        "leading line two\n"
        "\n"
        "[12:34:56][effect_impl.cpp:88]: Bad modifier\n"
        "  detail line A\n"
        "  detail line B\n"
        "\n"
        "[t][x.cpp:1]: Second entry\n"
    )
    entries = group_log_entries(text)
    assert entries == [
        "leading line one",
        "leading line two",
        "[12:34:56][effect_impl.cpp:88]: Bad modifier\n  detail line A\n  detail line B",
        "[t][x.cpp:1]: Second entry",
    ]
    norm = normalize_message_for_signature(entries[2])
    assert "[12:34:56]" not in norm
    assert "[effect_impl.cpp:#]:" in norm


def test_signature_stability_cpp_lines_and_loose_fallback() -> None:
    msg1 = "[10:00:01][effect_impl.cpp:88]: Unknown modifier at common/buildings/a.txt:10 line: 10"
    msg2 = "[23:59:59][effect_impl.cpp:112]: Unknown modifier at common/buildings/a.txt:42 line: 42"
    t1 = normalize_message_for_signature(msg1)
    t2 = normalize_message_for_signature(msg2)
    assert t1 == t2
    s1, l1 = compute_signature_hashes("common/buildings/a.txt", t1)
    s2, l2 = compute_signature_hashes("common/buildings/a.txt", t2)
    assert s1 == s2
    assert l1 == l2

    # Entity ID changes exact signature but keeps loose signature identical.
    m_id1 = "[10:00:01][effect_impl.cpp:88]: Fleet 12345 failed to target 999"
    m_id2 = "[10:00:02][effect_impl.cpp:88]: Fleet 67890 failed to target 111"
    s_id1, l_id1 = compute_signature_hashes(
        "events/test.txt", normalize_message_for_signature(m_id1)
    )
    s_id2, l_id2 = compute_signature_hashes(
        "events/test.txt", normalize_message_for_signature(m_id2)
    )
    assert s_id1 != s_id2
    assert l_id1 == l_id2


def test_extract_raw_path_and_line_variants() -> None:
    p, ln = extract_raw_path_and_line(
        '[12:00:00][a.cpp:1]: Bad key in file: "common/test.txt" line: 42'
    )
    assert (p, ln) == ("common/test.txt", 42)

    p2, ln2 = extract_raw_path_and_line(
        "[12:00:00][a.cpp:1]: Unexpected token at common/scripted_effects/x.txt:17"
    )
    assert (p2, ln2) == ("common/scripted_effects/x.txt", 17)

    p3, ln3 = extract_raw_path_and_line(
        "[12:00:00][a.cpp:1]: Error in /home/user/mod/common/a.txt line 9"
    )
    assert (p3, ln3) == (None, None)

    p4, ln4 = extract_raw_path_and_line(
        '[12:00:00][a.cpp:1]: file: "/home/user/mod/common/a.txt" line: 9'
    )
    assert (p4, ln4) == ("/home/user/mod/common/a.txt", 9)


def test_bounded_dedup_truncation_and_line_buckets() -> None:
    long_msg = "x" * (MAX_MESSAGE_CHARS + 120)
    assert len(truncate_message(long_msg)) == MAX_MESSAGE_CHARS
    assert truncate_message(long_msg).endswith("…")

    # Repeated identical lines collapse into 1 RawLogGroup.
    lines = [
        f'[12:00:00][a.cpp:1]: Repeated error in file: "common/a.txt" line: {(i % 3) + 1}'
        for i in range(50)
    ]
    groups, noise, missing, truncated = parse_raw_log_groups("\n".join(lines))
    assert len(groups) == 1
    assert groups[0].occurrences == 50
    assert noise == {}
    assert missing == ()
    assert truncated == 0

    # Line bucket cap folds overflow into None.
    many_line_nums = [
        f'[12:00:00][a.cpp:1]: Same error in file: "common/a.txt" line: {i + 1}'
        for i in range(MAX_LINE_BUCKETS_PER_GROUP + 15)
    ]
    g_capped, _, _, _ = parse_raw_log_groups("\n".join(many_line_nums))
    assert len(g_capped) == 1
    lc_map = dict(g_capped[0].line_counts)
    assert None in lc_map
    assert lc_map[None] == 15

    # Signature cap reports truncated_signatures on baseline slot.
    synth_entries = [
        AggregatedLogEntry(
            signature_hash=f"{i:016x}",
            loose_signature_hash=f"{i:016x}",
            relpath="common/a.txt",
            first_line=1,
            message=f"err {i}",
            occurrences=i + 1,
        )
        for i in range(MAX_SIGNATURES_PER_SIDE + 5)
    ]
    slot = build_baseline_slot(
        synth_entries,
        log_mtime_ns=1,
        log_size=1,
        log_mtime_sec=1.0,
        game_version="v4.6.2",
        enabled_mod_ids=[],
    )
    assert len(slot.entries) == MAX_SIGNATURES_PER_SIDE
    assert slot.truncated_signatures == 5
    assert slot.entries[0].occurrences == MAX_SIGNATURES_PER_SIDE + 5


def test_noise_filtering_and_missing_mod_capture() -> None:
    text = (
        '[12:00:00][game_singleobjectdatabase.h:170]: Object with key: a already exists, using the one at b\n'
        "[12:00:01][mod.cpp:5]: Could not find files for mod: D:/Mods/missing_mod\n"
        "[12:00:02][mod.cpp:6]: Could not find files for mod: D:/Mods/missing_mod\n"
        '[12:00:03][mod.cpp:7]: Bad token in file: "mod/ugc_123.mod" line: 2\n'
        '[12:00:04][mod.cpp:8]: Bad token in file: "descriptor.mod" line: 3\n'
        '[12:00:05][emp.cpp:1]: Bad civic in file: "user_empire_designs_v3.4.txt" line: 4\n'
        '[12:00:06][real.cpp:1]: Real error in file: "common/real.txt" line: 10\n'
    )
    groups, noise, missing, truncated = parse_raw_log_groups(text)
    assert truncated == 0
    assert len(groups) == 1
    assert groups[0].raw_norm_path == "common/real.txt"
    assert noise == {"duplicate_object": 1, "descriptor": 4, "empire_designs": 1}
    assert missing == ("D:/Mods/missing_mod",)


def test_disk_root_stripping_windows_unc_posix_and_user_dir() -> None:
    win_mod = Path("D:/Steam/workshop/content/281990/12345")
    unc_mod = Path("//server/share/mods/unc_mod")
    posix_mod = Path("/home/user/stellaris/mod/local_mod")
    game_dir = Path("D:/Steam/steamapps/common/Stellaris")
    user_dir = Path("C:/Users/me/Documents/Paradox Interactive/Stellaris")

    descs = {
        "mod/ugc_12345.mod": _make_desc("mod/ugc_12345.mod", "Win Mod", win_mod),
        "mod/unc.mod": _make_desc("mod/unc.mod", "UNC Mod", unc_mod),
        "mod/local.mod": _make_desc("mod/local.mod", "POSIX Mod", posix_mod),
    }
    roots = build_disk_roots(descs, game_dir, user_dir)

    text = (
        r'[12:00:00][x.cpp:1]: Err at file: "D:\Steam\workshop\content\281990\12345\common\a.txt" line: 10'
        "\n"
        '[12:00:01][x.cpp:1]: Err at file: "common/a.txt" line: 10\n'
        '[12:00:02][x.cpp:1]: Err at file: "//server/share/mods/unc_mod/common/b.txt" line: 2\n'
        '[12:00:03][x.cpp:1]: Err at file: "/home/user/stellaris/mod/local_mod/common/c.txt" line: 3\n'
        '[12:00:04][x.cpp:1]: Err at file: "C:/Users/me/Documents/Paradox Interactive/Stellaris/dlc/weird.txt" line: 1\n'
    )
    raw_groups, _, _, _ = parse_raw_log_groups(text)
    agg, extra_noise = aggregate_with_disk_roots(raw_groups, roots)
    assert extra_noise == {}

    by_rel = {e.relpath: e for e in agg}
    assert "common/a.txt" in by_rel
    # Absolute Windows backslash path and relative forward-slash path merge into one entry!
    assert by_rel["common/a.txt"].occurrences == 2
    assert "D:" not in by_rel["common/a.txt"].message
    assert by_rel["common/b.txt"].explicit_source_registry_id == "mod/unc.mod"
    assert by_rel["common/c.txt"].explicit_source_registry_id == "mod/local.mod"
    assert by_rel["dlc/weird.txt"].explicit_source_registry_id == "__user_dir__"


def test_classify_per_occurrence_tier1_tier2_loca_merge_knock_on() -> None:
    obj_overridden = ObjectDef("b_old", "building", 1, 10, "h1")
    obj_active = ObjectDef("b_keep", "building", 11, 20, "h2")
    obj_win = ObjectDef("b_old", "building", 1, 10, "h3")

    mod_a_file = _make_fe("common/buildings/a.txt", (obj_overridden, obj_active))
    mod_b_file = _make_fe("common/buildings/zz_b.txt", (obj_win,))
    mod_a_merge = _make_fe("common/on_actions/a.txt", (ObjectDef("on_monthly_pulse", "on_action", 1, 5, "hm"),))
    mod_a_loca = _make_fe("localisation/english/a_l_english.yml", (ObjectDef("key_loc", "loc", 1, 5, "hl1"),))
    vanilla_file = _make_fe("common/vanilla_only.txt")

    layer_v = _make_layer(0, "vanilla", "Vanilla", {"common/vanilla_only.txt": vanilla_file})
    layer_a = _make_layer(
        1,
        "mod/a.mod",
        "Mod A",
        {
            "common/buildings/a.txt": mod_a_file,
            "common/on_actions/a.txt": mod_a_merge,
            "localisation/english/a_l_english.yml": mod_a_loca,
        },
    )
    layer_b = _make_layer(
        2,
        "mod/b.mod",
        "Mod B",
        {"common/buildings/zz_b.txt": mod_b_file},
    )

    winning_objects = {
        ("common/buildings", "b_old"): WinningObject(
            "common/buildings", "b_old", "building", 2, "Mod B", "mod/b.mod",
            "common/buildings/zz_b.txt", 1, 10, "cid1", 2,
        ),
        ("common/buildings", "b_keep"): WinningObject(
            "common/buildings", "b_keep", "building", 1, "Mod A", "mod/a.mod",
            "common/buildings/a.txt", 11, 20, None, 1,
        ),
        ("common/on_actions", "on_monthly_pulse"): WinningObject(
            "common/on_actions", "on_monthly_pulse", "on_action", 2, "Mod B", "mod/b.mod",
            "common/on_actions/zz_b.txt", 1, 5, "cid2", 2,
        ),
    }

    conflicts = [
        ConflictRecord(
            conflict_id="loc1",
            tier="object",
            scope="mod_conflict",
            rule="LOCA_REPLACE",
            category="localisation/english",
            key="key_loc",
            resolution_reason="LOCA_REPLACE",
            identical=False,
            winner_layer=2,
            losing_layers=(1,),
            timeline=(
                ProvenanceEntry(2, "Mod B", "mod/b.mod", "localisation/english/replace/b_l_english.yml", 1, 5, "winner"),
                ProvenanceEntry(1, "Mod A", "mod/a.mod", "localisation/english/a_l_english.yml", 1, 5, "overridden"),
            ),
        ),
        ConflictRecord(
            conflict_id="rp1",
            tier="file",
            scope="mod_conflict",
            rule="REPLACE_PATH",
            category="common/replaced",
            key="common/replaced/x.txt",
            resolution_reason="REPLACE_PATH",
            identical=False,
            winner_layer=2,
            losing_layers=(1,),
            timeline=(
                ProvenanceEntry(2, "Mod B", "mod/b.mod", "common/replaced/x.txt", None, None, "winner"),
                ProvenanceEntry(1, "Mod A", "mod/a.mod", "common/replaced/x.txt", None, None, "suppressed_by_replace_path"),
            ),
        ),
    ]

    active_files = {
        "common/buildings/a.txt": (1, mod_a_file),
        "common/buildings/zz_b.txt": (2, mod_b_file),
        "common/on_actions/a.txt": (1, mod_a_merge),
        "localisation/english/a_l_english.yml": (1, mod_a_loca),
        "common/vanilla_only.txt": (0, vanilla_file),
    }
    world = _make_world([layer_v, layer_a, layer_b], active_files, conflicts, winning_objects)
    descs = {
        "mod/a.mod": _make_desc("mod/a.mod", "Mod A"),
        "mod/b.mod": _make_desc("mod/b.mod", "Mod B"),
        "mod/disabled.mod": _make_desc("mod/disabled.mod", "Disabled Mod"),
    }

    entries = [
        # Split across overridden line 5 (count 2) and active line 15 (count 3)
        AggregatedLogEntry("sig_split", "lsig_split", "common/buildings/a.txt", 5, "err", 5, ((5, 2), (15, 3))),
        # MERGE stays active
        AggregatedLogEntry("sig_merge", "lsig_merge", "common/on_actions/a.txt", 2, "merge err", 1, ((2, 1),)),
        # LOCA_REPLACE overridden via conflicts
        AggregatedLogEntry("sig_loca", "lsig_loca", "localisation/english/a_l_english.yml", 2, "loc err", 1, ((2, 1),)),
        # Tier-1 shadowed via REPLACE_PATH explicit source
        AggregatedLogEntry("sig_rp", "lsig_rp", "common/replaced/x.txt", 1, "rp err", 1, ((1, 1),), "mod/a.mod"),
        # Tier-1 shadowed via active_hit belonging to Mod B
        AggregatedLogEntry("sig_t1", "lsig_t1", "common/buildings/zz_b.txt", 1, "t1 err", 1, ((1, 1),), "mod/a.mod"),
        # Disabled mod explicit source -> knock_on
        AggregatedLogEntry("sig_dis", "lsig_dis", "common/missing.txt", 1, "dis err", 1, ((1, 1),), "mod/disabled.mod"),
        # Vanilla active file -> knock_on
        AggregatedLogEntry("sig_van", "lsig_van", "common/vanilla_only.txt", 1, "van err", 1, ((1, 1),)),
        # Pathless -> knock_on
        AggregatedLogEntry("sig_pathless", "lsig_pathless", None, None, "general err", 1, ((None, 1),)),
    ]

    active, knock_on, overridden = classify_error_log_entries(entries, world, descs, "4.6")

    active_by_sig = {a["signature_hash"]: a for a in active}
    assert active_by_sig["sig_split"]["occurrences"] == 3
    assert "sig_merge" in active_by_sig

    ovr_by_sig = {o["signature_hash"]: o for o in overridden}
    assert ovr_by_sig["sig_split"]["occurrences"] == 2
    assert ovr_by_sig["sig_split"]["override_reason"] == "tier2_object"
    assert ovr_by_sig["sig_split"]["overridden_object_id"] == "b_old"
    assert ovr_by_sig["sig_loca"]["override_reason"] == "tier2_object"
    assert ovr_by_sig["sig_rp"]["overridden_by_registry_id"] == "mod/b.mod"
    assert ovr_by_sig["sig_rp"]["override_reason"] == "tier1_file"
    assert ovr_by_sig["sig_t1"]["overridden_by_registry_id"] == "mod/b.mod"
    assert ovr_by_sig["sig_t1"]["override_reason"] == "tier1_file"

    ko_by_sig = {k["signature_hash"]: k for k in knock_on}
    assert ko_by_sig["sig_dis"]["is_vanilla_file"] is False
    assert ko_by_sig["sig_van"]["is_vanilla_file"] is True
    assert ko_by_sig["sig_pathless"]["is_vanilla_file"] is False


def test_read_session_game_version(tmp_path: Path) -> None:
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    assert read_session_game_version(tmp_path, fallback="4.5.0") == "4.5.0"
    (logs_dir / "game.log").write_text(
        "[00:00:01][main.cpp:1]: Game Version: Phoenix v4.6.2 (9281)\n",
        encoding="utf-8",
    )
    assert read_session_game_version(tmp_path, fallback="4.5.0") == "v4.6.2"


def test_error_baseline_store_lifecycle_quarantine_and_schema_guard(tmp_path: Path) -> None:
    store = ErrorBaselineStore(tmp_path)
    slot = build_baseline_slot(
        [AggregatedLogEntry("a" * 16, "b" * 16, "common/x.txt", 1, "boom", 2)],
        log_mtime_ns=100,
        log_size=200,
        log_mtime_sec=10.0,
        game_version="v4.6.2",
        enabled_mod_ids=["mod/a.mod"],
    )

    rec = store.save_last_run("main", slot)
    assert rec.last_run is not None
    assert rec.pinned is None
    loaded = store.load("main")
    assert loaded.last_run is not None
    assert loaded.last_run.entries[0].signature_hash == "a" * 16

    store.save_pinned("main", slot)
    assert store.load("main").pinned is not None

    # clear_pinned keeps file while last_run exists
    store.clear_pinned("main")
    assert store.load("main").pinned is None
    assert store.load("main").last_run is not None
    assert store.delete_baseline("main") is True
    assert store.delete_baseline("main") is False

    # clear_pinned unlinks file when last_run is None
    store.save_pinned("pin-only", slot)
    sidecar = tmp_path / ".error_baselines" / "pin-only.json"
    assert sidecar.is_file()
    store.clear_pinned("pin-only")
    assert not sidecar.is_file()

    # Read-only refuses writes
    ro = ErrorBaselineStore(tmp_path, read_only=True)
    with pytest.raises(PermissionError):
        ro.save_last_run("main", slot)
    with pytest.raises(PermissionError):
        ro.save_pinned("main", slot)
    with pytest.raises(PermissionError):
        ro.clear_pinned("main")
    with pytest.raises(PermissionError):
        ro.delete_baseline("main")

    # Corrupt JSON quarantine
    bad_json = tmp_path / ".error_baselines" / "corrupt-json.json"
    bad_json.parent.mkdir(parents=True, exist_ok=True)
    bad_json.write_text("{not valid json", encoding="utf-8")
    r_bad = store.load("corrupt-json")
    assert r_bad.last_run is None
    assert not bad_json.is_file()
    assert any(".corrupt." in p.name for p in bad_json.parent.iterdir())

    # Valid JSON wrong shape quarantine
    bad_shape = tmp_path / ".error_baselines" / "bad-shape.json"
    bad_shape.write_text(
        json.dumps({"schema_version": 1, "last_run": {"entries": "nope"}}),
        encoding="utf-8",
    )
    r_shape = store.load("bad-shape")
    assert r_shape.last_run is None
    assert not bad_shape.is_file()

    # Newer schema version refuses overwrite, reads safely without quarantine
    newer = tmp_path / ".error_baselines" / "newer.json"
    newer.write_text(json.dumps({"schema_version": 99}), encoding="utf-8")
    r_new = store.load("newer")
    assert r_new.warnings
    assert newer.is_file()
    with pytest.raises(ErrorBaselineSchemaError):
        store.save_last_run("newer", slot)


def test_compute_staleness_warnings_all_five_codes(tmp_path: Path) -> None:
    now = time.time()
    user_dir = tmp_path / "user"
    mod_dir = user_dir / "mod" / "my_missing_mod"
    patch_dir = user_dir / "mod" / "codex_patch_p2"
    mod_dir.mkdir(parents=True)
    patch_dir.mkdir(parents=True)
    patch_file = patch_dir / "common" / "a.txt"
    patch_file.parent.mkdir(parents=True)
    patch_file.write_text("x = 1", encoding="utf-8")
    os.utime(patch_file, (now + 10, now + 10))

    dlc = user_dir / "dlc_load.json"
    dlc.write_text(json.dumps({"enabled_mods": ["mod/other.mod"]}), encoding="utf-8")
    os.utime(dlc, (now + 5, now + 5))

    playset = Playset(
        slug="test",
        name="Test",
        source="local",
        updated_at="",
        items=[
            PlaysetItem(type="mod", registry_id="mod/missing.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/codex_patch_p1.mod", enabled=True),
            PlaysetItem(type="mod", registry_id="mod/codex_patch_p2.mod", enabled=True),
        ],
    )
    descs = {"mod/missing.mod": _make_desc("mod/missing.mod", "Missing Mod", mod_dir)}
    patches = [
        {"slug": "p1", "name": "Patch One", "entry_count": 2, "last_deployed_sha": None, "latest_sha": "abc"},
        {"slug": "p2", "name": "Patch Two", "entry_count": 2, "last_deployed_sha": "abc", "latest_sha": "abc"},
    ]
    warns = compute_staleness_warnings(
        user_dir, now, playset, descs, patches, ["my_missing_mod"]
    )
    codes = {w.code for w in warns}
    assert "dlc_load_newer" in codes
    assert "patch_undeployed" in codes
    assert "patch_deployed_after_log" in codes
    assert "mod_files_not_loaded" in codes

    # load_order_mismatch triggers when error.log is newer than dlc_load.json
    os.utime(dlc, (now - 10, now - 10))
    warns2 = compute_staleness_warnings(user_dir, now, playset, descs, [], [])
    assert {w.code for w in warns2} == {"load_order_mismatch"}


def test_diff_error_log_report_all_and_fuzzy_matching() -> None:
    world = _make_world([_make_layer(1, "mod/a.mod", "Mod A")], {})
    active = [
        {
            "signature_hash": "exact1",
            "loose_signature_hash": "loose1",
            "relpath": "common/a.txt",
            "first_line": 1,
            "message": "exact err",
            "occurrences": 3,
            "registry_id": "mod/a.mod",
            "mod_name": "Mod A",
            "load_order": 1,
        },
        {
            "signature_hash": "new_fuzzy",
            "loose_signature_hash": "loose2",
            "relpath": "common/b.txt",
            "first_line": 2,
            "message": "fleet 99 failed",
            "occurrences": 2,
            "registry_id": "mod/a.mod",
            "mod_name": "Mod A",
            "load_order": 1,
        },
    ]
    knock_on = [
        {
            "signature_hash": "ko1",
            "loose_signature_hash": "lko1",
            "relpath": None,
            "first_line": None,
            "message": "ko err",
            "occurrences": 4,
            "is_vanilla_file": False,
        }
    ]
    overridden = [
        {
            "signature_hash": "ov1",
            "loose_signature_hash": "lov1",
            "relpath": "common/c.txt",
            "first_line": 1,
            "message": "ov err",
            "occurrences": 1,
            "source_registry_id": "mod/a.mod",
            "source_mod_name": "Mod A",
            "overridden_by_registry_id": "mod/b.mod",
            "overridden_by_mod_name": "Mod B",
            "overridden_object_id": "obj1",
            "override_reason": "tier2_object",
        }
    ]

    # Mode "all" marks everything new with baseline_occurrences=None.
    r_all = diff_error_log_report(
        log_available=True,
        playset_slug="p",
        error_log_mtime=1.0,
        error_log_size=10,
        session_game_version="v4.6.2",
        compare_mode="all",
        baseline_record=None,
        baseline_slot=None,
        staleness_warnings=[],
        noise_counts={"duplicate_object": 2},
        active_items=active,
        knock_on_items=knock_on,
        overridden_items=overridden,
        world_index=world,
        descriptors={},
        truncated_groups=3,
    )
    assert r_all["summary"]["active_new_unique"] == 2
    assert r_all["summary"]["active_unchanged_unique"] == 0
    assert r_all["summary"]["truncated_signatures"] == 3
    assert all(e["is_new"] and not e["matched_via_fuzzy"] and e["baseline_occurrences"] is None for e in r_all["mod_groups"][0]["entries"])

    # Baseline matches exact1, fuzzy-matches loose2, matches ko1 and ov1.
    slot = build_baseline_slot(
        [
            AggregatedLogEntry("exact1", "loose1", "common/a.txt", 1, "exact err", 7),
            AggregatedLogEntry("old_fuzzy", "loose2", "common/b.txt", 2, "fleet 11 failed", 5),
            AggregatedLogEntry("ko1", "lko1", None, None, "ko err", 9),
            AggregatedLogEntry("ov1", "lov1", "common/c.txt", 1, "ov err", 4),
        ],
        log_mtime_ns=1,
        log_size=1,
        log_mtime_sec=1.0,
        game_version="v4.6.2",
        enabled_mod_ids=["mod/a.mod"],
    )
    r_diff = diff_error_log_report(
        log_available=True,
        playset_slug="p",
        error_log_mtime=2.0,
        error_log_size=20,
        session_game_version="v4.6.2",
        compare_mode="last_run",
        baseline_record=None,
        baseline_slot=slot,
        staleness_warnings=[],
        noise_counts={},
        active_items=active,
        knock_on_items=knock_on,
        overridden_items=overridden,
        world_index=world,
        descriptors={},
    )
    assert r_diff["summary"]["active_new_unique"] == 0
    assert r_diff["summary"]["active_unchanged_unique"] == 2
    assert r_diff["summary"]["active_fuzzy_matched_unique"] == 1
    assert r_diff["knock_on_entries"][0]["baseline_occurrences"] == 9
    assert r_diff["overridden_entries"][0]["baseline_occurrences"] == 4


def test_audit_baseline_integration_and_option_a(tmp_path: Path) -> None:
    user_dir = tmp_path / "user"
    logs_dir = user_dir / "logs"
    logs_dir.mkdir(parents=True)
    log_path = logs_dir / "error.log"
    log_path.write_text(
        '[12:00:00][a.cpp:1]: Bad in file: "common/buildings/a.txt" line: 5\n'
        '[12:00:01][a.cpp:1]: Bad in file: "common/buildings/a.txt" line: 15\n',
        encoding="utf-8",
    )

    fe_a = _make_fe(
        "common/buildings/a.txt",
        (ObjectDef("b_old", "building", 1, 10, "h1"), ObjectDef("b_keep", "building", 11, 20, "h2")),
    )
    layer_a = _make_layer(1, "mod/a.mod", "Mod A", {"common/buildings/a.txt": fe_a})
    layer_b = _make_layer(2, "mod/b.mod", "Mod B", {})
    winning = {
        ("common/buildings", "b_old"): WinningObject(
            "common/buildings", "b_old", "building", 2, "Mod B", "mod/b.mod",
            "common/buildings/zz_b.txt", 1, 10, "c1", 2,
        ),
        ("common/buildings", "b_keep"): WinningObject(
            "common/buildings", "b_keep", "building", 1, "Mod A", "mod/a.mod",
            "common/buildings/a.txt", 11, 20, None, 1,
        ),
    }
    world = _make_world([layer_a, layer_b], {"common/buildings/a.txt": (1, fe_a)}, [], winning)
    descs = {
        "mod/a.mod": _make_desc("mod/a.mod", "Mod A", tmp_path / "mod_a"),
        "mod/b.mod": _make_desc("mod/b.mod", "Mod B", tmp_path / "mod_b"),
    }
    gv = GameVersionInfo("4.6.2", "v4.6.2", "4.6")

    # Default path (error_baseline=None) excludes Tier-2 overridden line 5 -> only 1 active hit.
    # Also test legacy positional ErrorLogCache re-parse path.
    st = log_path.stat()
    legacy_cache = baseline_mod.ErrorLogCache(
        st.st_size, st.st_mtime_ns, {"common/buildings/a.txt": 2}, float(st.st_mtime)
    )
    rep_default, cache_out = baseline_mod.audit_baseline(
        None, world, descs, {}, gv, user_dir, error_log_cache=legacy_cache
    )
    assert cache_out is not None and cache_out.raw_groups
    ef = [f for f in rep_default.findings if f.code == "engine_log_errors"]
    assert len(ef) == 1
    assert ef[0].severity == "info"
    assert ef[0].title == "Engine log errors in Mod A (1)"
    assert rep_default.error_log_summary == {
        "log_available": True,
        "compare_mode": "all",
        "has_baseline": False,
        "active_new_unique": 1,
        "active_total_unique": 1,
    }

    # Case A: baseline has unrelated sig -> warning (-2 health score)
    base_other = build_baseline_slot(
        [AggregatedLogEntry("other" * 3 + "x", "other" * 3 + "x", "common/z.txt", 1, "z", 1)],
        log_mtime_ns=1,
        log_size=1,
        log_mtime_sec=1.0,
        game_version="v4.6.2",
        enabled_mod_ids=["mod/a.mod"],
    )
    rep_new, _ = baseline_mod.audit_baseline(
        None,
        world,
        descs,
        {},
        gv,
        user_dir,
        error_log_cache=cache_out,
        error_baseline=base_other,
        error_baseline_source="last_run",
    )
    ef_new = [f for f in rep_new.findings if f.code == "engine_log_errors"][0]
    assert ef_new.severity == "warning"
    assert ef_new.title == "New engine log errors in Mod A (1 new, 1 total)"
    assert rep_new.summary["health_score"] == rep_default.summary["health_score"] - 2

    # Case B: baseline contains active signature -> info, 0 new
    roots = build_disk_roots(descs, None, user_dir)
    agg_entries, _ = aggregate_with_disk_roots(cache_out.raw_groups, roots)
    base_same = build_baseline_slot(
        agg_entries,
        log_mtime_ns=1,
        log_size=1,
        log_mtime_sec=1.0,
        game_version="v4.6.2",
        enabled_mod_ids=["mod/a.mod"],
    )
    rep_same, _ = baseline_mod.audit_baseline(
        None,
        world,
        descs,
        {},
        gv,
        user_dir,
        error_log_cache=cache_out,
        error_baseline=base_same,
        error_baseline_source="pinned",
    )
    ef_same = [f for f in rep_same.findings if f.code == "engine_log_errors"][0]
    assert ef_same.severity == "info"
    assert ef_same.title == "Engine log errors in Mod A (0 new, 1 baseline)"

    overlaid = baseline_mod.overlay_baseline_triage(rep_same, {})
    assert overlaid["error_log_summary"] == {
        "log_available": True,
        "compare_mode": "pinned",
        "has_baseline": True,
        "active_new_unique": 0,
        "active_total_unique": 1,
    }
