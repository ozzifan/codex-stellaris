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
        == r'\bfile:\s*(?:"([^"]+)"|([^"\s,;]+))'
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
    assert MAX_SIGNATURES_PER_SIDE == 30_000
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


# ---------------------------------------------------------------------------
# Phase 2: Polish, Capture, API, Delete/Recycle, and CLI tests
# ---------------------------------------------------------------------------


def _setup_api_env(tmp_path: Path, *, with_log: bool = True, log_text: str | None = None):
    """Create a minimal real Stellaris fixture for Phase 2 API tests."""
    from fastapi.testclient import TestClient

    from stellaris_codex.api.app import create_app
    from stellaris_codex.env import discover_paths

    game = tmp_path / "game"
    user = tmp_path / "user"
    data = tmp_path / "data"
    (game / "common" / "buildings").mkdir(parents=True)
    (game / "launcher-settings.json").write_text(
        json.dumps({"version": "4.6.2", "rawVersion": "v4.6.2", "modsCompatibilityVersion": "4.6"}),
        encoding="utf-8",
    )
    (game / "common" / "buildings" / "00_b.txt").write_text("b_1 = { cost = 100 }\n", encoding="utf-8")
    exe_name = "stellaris.exe" if os.name == "nt" else "stellaris"
    (game / exe_name).write_text("fake-exe", encoding="utf-8")

    mod_a = tmp_path / "ws" / "111"
    (mod_a / "common" / "buildings").mkdir(parents=True)
    (mod_a / "common" / "buildings" / "a_b.txt").write_text("b_a = { cost = 10 }\n", encoding="utf-8")

    mod_b = tmp_path / "ws" / "222"
    (mod_b / "common" / "buildings").mkdir(parents=True)
    (mod_b / "common" / "buildings" / "b_b.txt").write_text("b_b = { cost = 20 }\n", encoding="utf-8")

    (user / "mod").mkdir(parents=True)
    (user / "mod" / "ugc_111.mod").write_text(
        f'name="Mod A"\npath="{mod_a.as_posix()}"\nremote_file_id="111"\nsupported_version="v4.6.*"\n',
        encoding="utf-8",
    )
    (user / "mod" / "ugc_222.mod").write_text(
        f'name="Mod B"\npath="{mod_b.as_posix()}"\nremote_file_id="222"\nsupported_version="v4.6.*"\n',
        encoding="utf-8",
    )
    dlc_path = user / "dlc_load.json"
    dlc_path.write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": ["mod/ugc_111.mod", "mod/ugc_222.mod"]}),
        encoding="utf-8",
    )

    if with_log:
        logs = user / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        (logs / "game.log").write_text("Game Version: v4.6.2\n", encoding="utf-8")
        err_path = logs / "error.log"
        err_path.write_text(
            log_text
            if log_text is not None
            else (
                '[12:00:00][a.cpp:1]: Bad alpha in file: "common/buildings/a_b.txt" line: 1\n'
                '[12:00:01][b.cpp:2]: Bad beta in file: "common/buildings/b_b.txt" line: 1\n'
            ),
            encoding="utf-8",
        )
        # Ensure error.log mtime is newer than dlc_load.json by default.
        now = time.time()
        os.utime(dlc_path, (now - 10, now - 10))
        os.utime(err_path, (now, now))

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=data)
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    return app, client, game, user, data, mod_a, mod_b


def test_phase1_polish_multi_mod_collision_and_baseline_counts(tmp_path: Path) -> None:
    mod_a = tmp_path / "mods" / "a"
    mod_b = tmp_path / "mods" / "b"
    descs = {
        "mod/a.mod": _make_desc("mod/a.mod", "Mod A", mod_a),
        "mod/b.mod": _make_desc("mod/b.mod", "Mod B", mod_b),
    }
    roots = build_disk_roots(descs, None, None)
    raw_text = (
        f'[12:00:00][a.cpp:1]: Boom in file: "{mod_a.as_posix()}/common/x.txt" line: 1\n'
        f'[12:00:01][a.cpp:1]: Boom in file: "{mod_b.as_posix()}/common/x.txt" line: 1\n'
        '[12:00:02][a.cpp:1]: Boom in file: "common/x.txt" line: 1\n'
    )
    raw_groups, _noise, _missing, _trunc = parse_raw_log_groups(raw_text)
    agg, _ = aggregate_with_disk_roots(raw_groups, roots)

    # Distinct explicit sources stay separate (relative path collapses into first explicit source).
    explicit_sources = {e.explicit_source_registry_id for e in agg}
    assert explicit_sources == {"mod/a.mod", "mod/b.mod"}
    assert len({e.signature_hash for e in agg}) == 1
    assert sum(e.occurrences for e in agg) == 3

    # build_baseline_slot collapses duplicate signature_hash without double-counting.
    slot = build_baseline_slot(
        agg,
        log_mtime_ns=1,
        log_size=10,
        log_mtime_sec=1.0,
        game_version="v4.6.2",
        enabled_mod_ids=["mod/a.mod", "mod/b.mod"],
    )
    assert slot.unique_signatures == 1
    assert slot.total_occurrences == 3
    assert len(slot.entries) == 1
    assert slot.entries[0].occurrences == 3

    # diff_error_log_report sums occurrences per signature_hash in exact_map and counts unique sigs.
    fe = _make_fe("common/x.txt")
    world = _make_world(
        [_make_layer(1, "mod/a.mod", "Mod A", {"common/x.txt": fe})],
        {"common/x.txt": (1, fe)},
    )
    sig = slot.entries[0].signature_hash
    loose = slot.entries[0].loose_signature_hash
    import dataclasses

    dup_slot = dataclasses.replace(slot, entries=[slot.entries[0], slot.entries[0]])
    report = diff_error_log_report(
        log_available=True,
        playset_slug="p",
        error_log_mtime=2.0,
        error_log_size=20,
        session_game_version="v4.6.2",
        compare_mode="last_run",
        baseline_record=None,
        baseline_slot=dup_slot,
        staleness_warnings=[],
        noise_counts={},
        active_items=[
            {
                "signature_hash": sig,
                "loose_signature_hash": loose,
                "relpath": "common/x.txt",
                "first_line": 1,
                "message": "Boom",
                "occurrences": 2,
                "registry_id": "mod/a.mod",
                "mod_name": "Mod A",
                "load_order": 1,
            },
            {
                "signature_hash": sig,
                "loose_signature_hash": loose,
                "relpath": "common/x.txt",
                "first_line": 1,
                "message": "Boom",
                "occurrences": 1,
                "registry_id": "mod/b.mod",
                "mod_name": "Mod B",
                "load_order": 2,
            },
        ],
        knock_on_items=[],
        overridden_items=[],
        world_index=world,
        descriptors=descs,
    )
    assert report["summary"]["active_unchanged_unique"] == 1
    assert report["mod_groups"][0]["entries"][0]["baseline_occurrences"] == 6


def test_error_log_api_compare_pin_and_errors(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "stellaris_codex.api.app.get_paradox_process_status",
        lambda: {"blocked_apply": False, "stellaris_running": False, "launcher_running": False},
    )
    app, client, _game, user, _data, _mod_a, _mod_b = _setup_api_env(tmp_path)
    state = app.state.codex
    slug = state.active_slug
    assert slug is not None

    # No baseline yet -> auto falls back to "all".
    r_all = client.get("/api/validate/error-log")
    assert r_all.status_code == 200
    body = r_all.json()
    expected_keys = {
        "log_available",
        "playset_slug",
        "error_log_mtime",
        "error_log_size",
        "session_game_version",
        "compare_mode",
        "baselines",
        "staleness_warnings",
        "summary",
        "noise_counts",
        "mod_groups",
        "knock_on_entries",
        "overridden_entries",
    }
    assert set(body.keys()) == expected_keys
    assert body["log_available"] is True
    assert body["compare_mode"] == "all"
    assert body["summary"]["active_new_unique"] == 2
    assert body["session_game_version"] == "v4.6.2"

    # Explicit missing baseline returns 404.
    assert client.get("/api/validate/error-log?compare=last_run").status_code == 404
    assert client.get("/api/validate/error-log?compare=pinned").status_code == 404

    # Seed last_run -> auto selects last_run.
    last_slot = build_baseline_slot(
        [],
        log_mtime_ns=1,
        log_size=1,
        log_mtime_sec=1.0,
        game_version="v4.6.2",
        enabled_mod_ids=["mod/ugc_111.mod", "mod/ugc_222.mod"],
    )
    state.error_baseline_store.save_last_run(slug, last_slot)
    r_lr = client.get("/api/validate/error-log?compare=auto")
    assert r_lr.status_code == 200
    assert r_lr.json()["compare_mode"] == "last_run"
    assert r_lr.json()["summary"]["active_new_unique"] == 2

    # Pin current log -> auto prefers pinned over last_run and reports 0 new.
    r_pin = client.post("/api/validate/error-log/pin")
    assert r_pin.status_code == 200
    pin_body = r_pin.json()
    assert pin_body["compare_mode"] == "pinned"
    assert pin_body["baselines"]["pinned"] is not None
    assert pin_body["summary"]["active_new_unique"] == 0
    assert pin_body["summary"]["active_unchanged_unique"] == 2

    r_auto_pinned = client.get("/api/validate/error-log")
    assert r_auto_pinned.status_code == 200
    assert r_auto_pinned.json()["compare_mode"] == "pinned"

    # Clear pin -> auto falls back to last_run.
    r_clear = client.delete("/api/validate/error-log/pin")
    assert r_clear.status_code == 200
    assert r_clear.json()["compare_mode"] == "last_run"
    assert r_clear.json()["baselines"]["pinned"] is None

    # 409 on schema error, 500 on OSError.
    def _raise_schema(*_a, **_kw):
        raise ErrorBaselineSchemaError("newer schema")

    def _raise_os(*_a, **_kw):
        raise OSError("disk full")

    monkeypatch.setattr(state.error_baseline_store, "save_pinned", _raise_schema)
    assert client.post("/api/validate/error-log/pin").status_code == 409
    monkeypatch.setattr(state.error_baseline_store, "save_pinned", _raise_os)
    assert client.post("/api/validate/error-log/pin").status_code == 500
    monkeypatch.setattr(state.error_baseline_store, "clear_pinned", _raise_schema)
    assert client.delete("/api/validate/error-log/pin").status_code == 409
    monkeypatch.setattr(state.error_baseline_store, "clear_pinned", _raise_os)
    assert client.delete("/api/validate/error-log/pin").status_code == 500

    # read_only=True returns 403 on pin/clear.
    state.read_only = True
    assert client.post("/api/validate/error-log/pin").status_code == 403
    assert client.delete("/api/validate/error-log/pin").status_code == 403
    state.read_only = False

    # Missing error.log -> log_available=False on GET and 404 on POST pin.
    (user / "logs" / "error.log").unlink()
    r_missing = client.get("/api/validate/error-log")
    assert r_missing.status_code == 200
    assert r_missing.json()["log_available"] is False
    assert client.post("/api/validate/error-log/pin").status_code == 404

    # user_dir=None -> log_available=False, never crashes.
    orig_user = state.paths.user_dir
    state.paths = state.paths.__class__(
        game_dir=state.paths.game_dir,
        user_dir=None,
        workshop_dir=state.paths.workshop_dir,
    )
    r_none = client.get("/api/validate/error-log")
    assert r_none.status_code == 200
    assert r_none.json()["log_available"] is False
    state.paths = state.paths.__class__(
        game_dir=state.paths.game_dir,
        user_dir=orig_user,
        workshop_dir=state.paths.workshop_dir,
    )


def test_truncated_baseline_warns(tmp_path: Path) -> None:
    app, client, *_ = _setup_api_env(tmp_path)
    state = app.state.codex
    slot = build_baseline_slot(
        [],
        log_mtime_ns=1,
        log_size=1,
        log_mtime_sec=1.0,
        game_version="v4.6.2",
        enabled_mod_ids=[],
        truncated_groups=7,
    )
    state.error_baseline_store.save_pinned(state.active_slug, slot)

    def codes(compare: str) -> set[str]:
        body = client.get(f"/api/validate/error-log?compare={compare}").json()
        return {w["code"] for w in body["staleness_warnings"]}

    assert "baseline_truncated" in codes("pinned")
    assert "baseline_truncated" not in codes("all")


def test_baseline_health_endpoint_and_load_order_mismatch(tmp_path: Path) -> None:
    app, client, _game, user, _data, _mod_a, _mod_b = _setup_api_env(tmp_path)
    state = app.state.codex
    slug = state.active_slug
    assert slug is not None

    # No baseline: info severity.
    r_base = client.get("/api/validate/baseline").json()
    assert r_base["error_log_summary"]["has_baseline"] is False
    assert r_base["error_log_summary"]["active_total_unique"] == 2
    base_score = r_base["summary"]["health_score"]

    # With empty baseline: both mods promoted to warning (-4 health score).
    empty_slot = build_baseline_slot(
        [],
        log_mtime_ns=1,
        log_size=1,
        log_mtime_sec=1.0,
        game_version="v4.6.2",
        enabled_mod_ids=["mod/ugc_111.mod", "mod/ugc_222.mod"],
    )
    state.error_baseline_store.save_last_run(slug, empty_slot)
    r_warn = client.get("/api/validate/baseline").json()
    assert r_warn["error_log_summary"]["has_baseline"] is True
    assert r_warn["error_log_summary"]["active_new_unique"] == 2
    assert r_warn["summary"]["health_score"] == base_score - 4
    ef = [f for f in r_warn["findings"] if f["code"] == "engine_log_errors"]
    assert len(ef) == 2
    assert all(f["severity"] == "warning" for f in ef)

    # Mismatched dlc_load.json with newer error.log -> load_order_mismatch -> falls back to no baseline.
    dlc_path = user / "dlc_load.json"
    dlc_path.write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": ["mod/ugc_111.mod"]}),
        encoding="utf-8",
    )
    now = time.time()
    os.utime(dlc_path, (now - 10, now - 10))
    os.utime(user / "logs" / "error.log", (now, now))
    r_mm = client.get("/api/validate/baseline").json()
    assert r_mm["error_log_summary"]["has_baseline"] is False
    assert r_mm["summary"]["health_score"] == base_score


def test_capture_on_apply_launch_resume_and_commit_safety(tmp_path: Path, monkeypatch) -> None:
    from stellaris_codex.api import error_log_capture
    from stellaris_codex.playsets.saves import LastAppliedRecord

    app, client, _game, user, _data, _mod_a, _mod_b = _setup_api_env(tmp_path)
    state = app.state.codex
    slug = state.active_slug
    assert slug is not None

    blocked_flag = {"val": False}
    monkeypatch.setattr(
        "stellaris_codex.api.app.get_paradox_process_status",
        lambda: {"stellaris_running": blocked_flag["val"], "launcher_running": False, "blocked_apply": blocked_flag["val"]},
    )
    monkeypatch.setattr(
        "stellaris_codex.playsets.paradox_sync.get_paradox_process_status",
        lambda: {"stellaris_running": blocked_flag["val"], "launcher_running": False, "blocked_apply": blocked_flag["val"]},
    )
    monkeypatch.setattr(
        "stellaris_codex.api.routers.system.subprocess.Popen",
        lambda *a, **kw: None,
    )

    # Launch when blocked_apply=True skips capture silently.
    blocked_flag["val"] = True
    r_blocked = client.post("/api/launch", json={"mode": "direct"})
    assert r_blocked.status_code == 200
    assert state.error_baseline_store.load(slug).last_run is None

    # Launch when read_only=True skips capture silently.
    blocked_flag["val"] = False
    state.read_only = True
    r_ro = client.post("/api/launch", json={"mode": "direct"})
    assert r_ro.status_code == 200
    assert state.error_baseline_store.load(slug).last_run is None
    state.read_only = False

    # Launch when idle captures last_run.
    r_ok = client.post("/api/launch", json={"mode": "direct"})
    assert r_ok.status_code == 200
    saved = state.error_baseline_store.load(slug).last_run
    assert saved is not None
    assert saved.unique_signatures == 2

    # Same (mtime_ns, size) skips re-save.
    save_calls = []
    orig_save = state.error_baseline_store.save_last_run

    def _spy_save(s, slot):
        save_calls.append((s, slot))
        return orig_save(s, slot)

    monkeypatch.setattr(state.error_baseline_store, "save_last_run", _spy_save)
    assert error_log_capture.capture_last_run_error_baseline(state) is None
    assert save_calls == []

    # Record last_applied pointing to a different playset -> apply captures under last_applied.playset_slug.
    other = client.post("/api/playsets", json={"name": "Other Pack", "slug": "other-pack"})
    assert other.status_code == 200
    data = state.campaign_store.load()
    data.last_applied = LastAppliedRecord(
        playset_slug="other-pack",
        applied_at=time.time(),
        enabled_mod_ids=["mod/ugc_111.mod", "mod/ugc_222.mod"],
        mod_names={"mod/ugc_111.mod": "Mod A", "mod/ugc_222.mod": "Mod B"},
    )
    state.campaign_store.save(data)
    # Write a fresh error.log newer than dlc_load.json
    err_path = user / "logs" / "error.log"
    err_path.write_text(
        '[12:00:00][a.cpp:1]: Fresh in file: "common/buildings/a_b.txt" line: 1\n',
        encoding="utf-8",
    )
    now = time.time()
    os.utime(user / "dlc_load.json", (now - 10, now - 10))
    os.utime(err_path, (now, now))
    r_apply = client.post(f"/api/playsets/{slug}/apply")
    assert r_apply.status_code == 200
    assert state.error_baseline_store.load("other-pack").last_run is not None

    # Double-apply (error.log.mtime < dlc_load.json.mtime) skips capture.
    save_calls.clear()
    r_apply2 = client.post(f"/api/playsets/{slug}/apply")
    assert r_apply2.status_code == 200
    assert save_calls == []

    # Corrupt dlc_load.json does not abort Apply.
    (user / "dlc_load.json").write_text("{corrupt", encoding="utf-8")
    r_apply_corrupt = client.post(f"/api/playsets/{slug}/apply")
    assert r_apply_corrupt.status_code == 200

    # Commit-time safety: flipping blocked_apply inside parse aborts commit without mutating cache.
    err_path.write_text(
        '[12:00:05][a.cpp:1]: Race in file: "common/buildings/a_b.txt" line: 1\n',
        encoding="utf-8",
    )
    dlc_path = user / "dlc_load.json"
    dlc_path.write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": ["mod/ugc_111.mod", "mod/ugc_222.mod"]}),
        encoding="utf-8",
    )
    now = time.time()
    os.utime(dlc_path, (now - 10, now - 10))
    os.utime(err_path, (now, now))
    orig_cache = state.error_log_cache
    orig_parse = error_log_capture.parse_error_log_cached
    lock_was_free = []

    def _race_parse(path, cache=None):
        acquired = state._lock.acquire(blocking=False)
        lock_was_free.append(acquired)
        if acquired:
            state._lock.release()
        blocked_flag["val"] = True
        return orig_parse(path, cache=cache)

    monkeypatch.setattr(error_log_capture, "parse_error_log_cached", _race_parse)
    assert error_log_capture.capture_last_run_error_baseline(state) is None
    assert lock_was_free == [True]
    assert state.error_log_cache is orig_cache
    blocked_flag["val"] = False
    monkeypatch.setattr(error_log_capture, "parse_error_log_cached", orig_parse)

    # save_last_run raising OSError never aborts Launch.
    monkeypatch.setattr(
        state.error_baseline_store,
        "save_last_run",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("boom")),
    )
    assert client.post("/api/launch", json={"mode": "direct"}).status_code == 200


def test_delete_playset_baseline_recycle_and_rollback(tmp_path: Path, monkeypatch) -> None:
    app, client, _game, _user, _data, _mod_a, _mod_b = _setup_api_env(tmp_path)
    state = app.state.codex
    c = client.post("/api/playsets", json={"name": "Disposable", "slug": "disposable"})
    assert c.status_code == 200
    slot = build_baseline_slot(
        [],
        log_mtime_ns=1,
        log_size=1,
        log_mtime_sec=1.0,
        game_version="v4.6.2",
        enabled_mod_ids=[],
    )
    state.error_baseline_store.save_pinned("disposable", slot)
    state.triage_store.ignore_findings(
        "disposable",
        {"baseline:f1": {"source": "baseline", "finding_id": "f1", "evidence_hash": "h", "code": "c", "title": "t"}},
        source="baseline",
    )

    # Failure in delete_baseline removes recycle copy and keeps triage + playset JSON intact.
    monkeypatch.setattr(
        state.error_baseline_store,
        "delete_baseline",
        lambda _s: (_ for _ in ()).throw(OSError("locked")),
    )
    r_fail1 = client.delete("/api/playsets/disposable")
    assert r_fail1.status_code == 500
    assert (state.playsets_dir / "disposable.json").is_file()
    assert (state.playsets_dir / ".triage" / "disposable.json").is_file()
    assert (state.playsets_dir / ".error_baselines" / "disposable.json").is_file()

    # Success in delete_baseline followed by failure in delete_triage KEEPS recycled copy.
    monkeypatch.undo()
    monkeypatch.setattr(
        state.triage_store,
        "delete_triage",
        lambda _s: (_ for _ in ()).throw(OSError("triage locked")),
    )
    r_fail2 = client.delete("/api/playsets/disposable")
    assert r_fail2.status_code == 500
    assert "recycle bin" in r_fail2.json()["detail"].lower()
    assert not (state.playsets_dir / ".error_baselines" / "disposable.json").is_file()
    assert (state.playsets_dir / "disposable.json").is_file()

    # Re-seed baseline and delete cleanly -> recycle bin contains .error_baselines/disposable.json.
    monkeypatch.undo()
    state.error_baseline_store.save_pinned("disposable", slot)
    r_ok = client.delete("/api/playsets/disposable")
    assert r_ok.status_code == 200
    recycled_path = Path(r_ok.json()["recycled"])
    assert (recycled_path / "playsets" / ".error_baselines" / "disposable.json").is_file()
    assert not (state.playsets_dir / ".error_baselines" / "disposable.json").is_file()


def test_cli_validate_uses_error_baseline_read_only(tmp_path: Path, capsys) -> None:
    from stellaris_codex.api.state import CodexState
    from stellaris_codex.cli import main as cli_main
    from stellaris_codex.env import discover_paths

    app, _client, game, user, data, _mod_a, _mod_b = _setup_api_env(tmp_path)
    slug = app.state.codex.active_slug
    assert slug is not None
    empty_slot = build_baseline_slot(
        [],
        log_mtime_ns=1,
        log_size=1,
        log_mtime_sec=1.0,
        game_version="v4.6.2",
        enabled_mod_ids=["mod/ugc_111.mod", "mod/ugc_222.mod"],
    )
    app.state.codex.error_baseline_store.save_last_run(slug, empty_slot)
    sidecar = data / "playsets" / ".error_baselines" / f"{slug}.json"
    before = sidecar.read_text(encoding="utf-8")

    # Verify real read_only CodexState leaves sidecar untouched and prints WARNING.
    ro_state = CodexState(
        paths=discover_paths(game_dir=game, user_dir=user),
        data_root=data,
        read_only=True,
    )
    assert ro_state.error_baseline_store.read_only is True

    rc = cli_main(
        [
            "--validate",
            "--game-dir",
            str(game),
            "--user-dir",
            str(user),
            "--data-root",
            str(data),
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "[WARNING] engine_log_errors: New engine log errors in" in out
    assert sidecar.read_text(encoding="utf-8") == before


def _write_minimal_sav(
    user_dir: Path,
    campaign_dir: str,
    save_filename: str,
    *,
    empire_name: str = "United Nations of Earth",
    mod_names: tuple[str, ...] = ("Mod A", "Mod B"),
) -> Path:
    import zipfile

    sav_path = user_dir / "save games" / campaign_dir / save_filename
    sav_path.parent.mkdir(parents=True, exist_ok=True)
    mods_block = "\n".join(f'\t"{name}"' for name in mod_names)
    meta = (
        'version="Phoenix v4.6.2"\n'
        'date="2205.01.01"\n'
        f'name="{empire_name}"\n'
        f"mods={{\n{mods_block}\n}}\n"
    )
    with zipfile.ZipFile(sav_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("meta", meta)
        zf.writestr("gamestate", "dummy = yes\n")
    return sav_path


def test_resume_captures_fresh_error_log_before_dlc_load_rewrite(tmp_path: Path, monkeypatch) -> None:
    app, client, _game, user, _data, _mod_a, _mod_b = _setup_api_env(tmp_path)
    state = app.state.codex
    slug = state.active_slug
    assert slug is not None

    monkeypatch.setattr(
        "stellaris_codex.api.app.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )
    monkeypatch.setattr(
        "stellaris_codex.playsets.paradox_sync.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )
    monkeypatch.setattr(
        "stellaris_codex.api.routers.saves.subprocess.Popen",
        lambda *a, **kw: None,
    )

    _write_minimal_sav(user, "une_12345", "autosave_2205.01.01.sav")

    # Seed an older last_run slot with 1 signature.
    old_slot = build_baseline_slot(
        [AggregatedLogEntry("0" * 16, "0" * 16, "common/old.txt", 1, "old err", 1)],
        log_mtime_ns=1,
        log_size=1,
        log_mtime_sec=1.0,
        game_version="v4.6.2",
        enabled_mod_ids=["mod/ugc_111.mod", "mod/ugc_222.mod"],
    )
    state.error_baseline_store.save_last_run(slug, old_slot)

    # Write a fresh error.log with 3 distinct signatures newer than dlc_load.json.
    err_path = user / "logs" / "error.log"
    err_path.write_text(
        '[12:00:00][a.cpp:1]: Err one in file: "common/buildings/a_b.txt" line: 1\n'
        '[12:00:01][b.cpp:2]: Err two in file: "common/buildings/b_b.txt" line: 1\n'
        '[12:00:02][c.cpp:3]: Err three in file: "common/buildings/a_b.txt" line: 2\n',
        encoding="utf-8",
    )
    dlc_path = user / "dlc_load.json"
    now = time.time()
    os.utime(dlc_path, (now - 10, now - 10))
    os.utime(err_path, (now, now))
    expected_mtime_ns = err_path.stat().st_mtime_ns

    r_resume = client.post(
        "/api/saves/resume",
        json={"campaign_dir": "une_12345", "save_filename": "autosave_2205.01.01.sav"},
    )
    assert r_resume.status_code == 200
    assert r_resume.json()["launched"] is True

    updated = state.error_baseline_store.load(slug).last_run
    assert updated is not None
    assert updated.log_mtime_ns == expected_mtime_ns
    assert updated.unique_signatures == 3


def test_save_last_run_errors_never_abort_apply_or_resume(tmp_path: Path, monkeypatch) -> None:
    app, client, _game, user, _data, _mod_a, _mod_b = _setup_api_env(tmp_path)
    state = app.state.codex
    slug = state.active_slug
    assert slug is not None

    monkeypatch.setattr(
        "stellaris_codex.api.app.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )
    monkeypatch.setattr(
        "stellaris_codex.playsets.paradox_sync.get_paradox_process_status",
        lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False},
    )
    monkeypatch.setattr(
        "stellaris_codex.api.routers.saves.subprocess.Popen",
        lambda *a, **kw: None,
    )
    _write_minimal_sav(user, "une_99999", "autosave_2205.01.01.sav")

    for exc_factory in (
        lambda: OSError("disk full"),
        lambda: ErrorBaselineSchemaError("newer schema"),
    ):
        # Ensure error.log is newer than dlc_load.json so capture actually invokes save_last_run.
        now = time.time()
        os.utime(user / "dlc_load.json", (now - 10, now - 10))
        os.utime(user / "logs" / "error.log", (now, now))
        monkeypatch.setattr(
            state.error_baseline_store,
            "save_last_run",
            lambda *_a, _f=exc_factory, **_kw: (_ for _ in ()).throw(_f()),
        )
        assert client.post(f"/api/playsets/{slug}/apply").status_code == 200

        now2 = time.time()
        os.utime(user / "dlc_load.json", (now2 - 10, now2 - 10))
        os.utime(user / "logs" / "error.log", (now2, now2))
        r_res = client.post(
            "/api/saves/resume",
            json={"campaign_dir": "une_99999", "save_filename": "autosave_2205.01.01.sav"},
        )
        assert r_res.status_code == 200


def test_diff_error_log_report_equal_count_tiebreakers() -> None:
    world = _make_world(
        [
            _make_layer(1, "mod/z.mod", "Mod Z"),
            _make_layer(2, "mod/a.mod", "Mod A"),
        ],
        {},
    )
    active = [
        {
            "signature_hash": "sig_b",
            "loose_signature_hash": "ls_b",
            "relpath": "common/same.txt",
            "first_line": 1,
            "message": "err b",
            "occurrences": 3,
            "registry_id": "mod/z.mod",
            "mod_name": "Mod Z",
            "load_order": 1,
        },
        {
            "signature_hash": "sig_a",
            "loose_signature_hash": "ls_a",
            "relpath": "common/same.txt",
            "first_line": 1,
            "message": "err a",
            "occurrences": 3,
            "registry_id": "mod/z.mod",
            "mod_name": "Mod Z",
            "load_order": 1,
        },
        {
            "signature_hash": "sig_zmod_tie",
            "loose_signature_hash": "ls_zmt",
            "relpath": "common/t.txt",
            "first_line": 1,
            "message": "err z2",
            "occurrences": 2,
            "registry_id": "mod/a.mod",
            "mod_name": "Mod A",
            "load_order": 2,
        },
        {
            "signature_hash": "sig_c",
            "loose_signature_hash": "ls_c",
            "relpath": "common/t.txt",
            "first_line": 1,
            "message": "err c",
            "occurrences": 2,
            "registry_id": "mod/b.mod",
            "mod_name": "Mod B",
            "load_order": 2,
        },
    ]
    knock_on = [
        {
            "signature_hash": "ko_b",
            "loose_signature_hash": "lko_b",
            "relpath": "common/k.txt",
            "first_line": 1,
            "message": "ko b",
            "occurrences": 2,
            "is_vanilla_file": True,
        },
        {
            "signature_hash": "ko_a",
            "loose_signature_hash": "lko_a",
            "relpath": "common/k.txt",
            "first_line": 1,
            "message": "ko a",
            "occurrences": 2,
            "is_vanilla_file": True,
        },
    ]
    overridden = [
        {
            "signature_hash": "ov_b",
            "loose_signature_hash": "lov_b",
            "relpath": "common/o.txt",
            "first_line": 1,
            "message": "ov b",
            "occurrences": 2,
            "source_registry_id": "mod/a.mod",
            "source_mod_name": "Mod A",
            "overridden_by_registry_id": "mod/z.mod",
            "overridden_by_mod_name": "Mod Z",
            "overridden_object_id": None,
            "override_reason": "tier1_file",
        },
        {
            "signature_hash": "ov_a",
            "loose_signature_hash": "lov_a",
            "relpath": "common/o.txt",
            "first_line": 1,
            "message": "ov a",
            "occurrences": 2,
            "source_registry_id": "mod/a.mod",
            "source_mod_name": "Mod A",
            "overridden_by_registry_id": "mod/z.mod",
            "overridden_by_mod_name": "Mod Z",
            "overridden_object_id": None,
            "override_reason": "tier1_file",
        },
    ]

    report = diff_error_log_report(
        log_available=True,
        playset_slug="p",
        error_log_mtime=1.0,
        error_log_size=10,
        session_game_version="v4.6.2",
        compare_mode="all",
        baseline_record=None,
        baseline_slot=None,
        staleness_warnings=[],
        noise_counts={},
        active_items=active,
        knock_on_items=knock_on,
        overridden_items=overridden,
        world_index=world,
        descriptors={},
    )
    # mod_groups tiebreaker: (-new_unique, -new_occurrences, load_order, registry_id)
    assert [g["registry_id"] for g in report["mod_groups"]] == [
        "mod/z.mod",
        "mod/a.mod",
        "mod/b.mod",
    ]
    # entries tiebreaker: (not is_new, -occurrences, relpath, first_line, signature_hash)
    assert [e["signature_hash"] for e in report["mod_groups"][0]["entries"]] == [
        "sig_a",
        "sig_b",
    ]
    # knock_on_entries tiebreaker: (not is_new, -occurrences, relpath, signature_hash)
    assert [e["signature_hash"] for e in report["knock_on_entries"]] == ["ko_a", "ko_b"]
    # overridden_entries tiebreaker: (not is_new, -occurrences, relpath, signature_hash)
    assert [e["signature_hash"] for e in report["overridden_entries"]] == ["ov_a", "ov_b"]


def test_path_extraction_unclosed_quote_and_empty_quoted() -> None:
    line = '[12:00:00][effect.cpp:1]: Bad in file: " file: common/scripted_effects/foo.txt line: 7'
    assert baseline_mod.extract_error_log_path(line) == "common/scripted_effects/foo.txt"
    assert extract_raw_path_and_line(line) == ("common/scripted_effects/foo.txt", 7)

    empty_quoted = '[12:00:00][effect.cpp:1]: Bad in file: " " file: common/scripted_effects/bar.txt line: 3'
    assert baseline_mod.extract_error_log_path(empty_quoted) == "common/scripted_effects/bar.txt"
    assert extract_raw_path_and_line(empty_quoted) == ("common/scripted_effects/bar.txt", 3)

    stray_quote_later = '[12:00:00][effect.cpp:1]: in file: " file: common/a.txt msg "foo"'
    assert baseline_mod.extract_error_log_path(stray_quote_later) == "common/a.txt"
    assert extract_raw_path_and_line(stray_quote_later) == ("common/a.txt", None)


def test_path_extraction_drive_letter_spaced_and_unspaced() -> None:
    spaced = (
        "[12:00:00][gfx.cpp:1]: Missing in file: "
        "C:/Program Files (x86)/Steam/steamapps/common/Stellaris/gfx/a.dds line: 12"
    )
    assert extract_raw_path_and_line(spaced) == (
        "c:/program files (x86)/steam/steamapps/common/stellaris/gfx/a.dds",
        12,
    )

    unspaced = "[12:00:00][b.cpp:1]: Bad in file: C:/Steam/Stellaris/common/buildings/x.txt:701(inline_script) line: 5"
    assert extract_raw_path_and_line(unspaced) == (
        "c:/steam/stellaris/common/buildings/x.txt:701(inline_script)",
        5,
    )


def test_path_extraction_left_to_right_priority() -> None:
    line = (
        "[12:00:00][x.cpp:1]: Bad in file: common/a.txt "
        "ref file: C:/Program Files (x86)/b.dds line: 9"
    )
    assert extract_raw_path_and_line(line) == ("common/a.txt", 9)


def test_path_extraction_inline_script_regression() -> None:
    line = (
        "[12:00:00][x.cpp:1]: file: common/buildings/x.txt:701(inline_script) "
        "common/inline_scripts/jobs/toggled_code.txt"
    )
    assert extract_raw_path_and_line(line) == (
        "common/buildings/x.txt:701(inline_script)",
        None,
    )


def test_prefix_baseline_hash_resurfaces_after_quote_fix() -> None:
    from stellaris_codex.validate.error_log import compute_signature_hashes

    msg = "Bad in file: common/buildings/a_b.txt"
    old_exact, old_loose = compute_signature_hashes('"', msg)
    old_slot = build_baseline_slot(
        [
            AggregatedLogEntry(
                signature_hash=old_exact,
                loose_signature_hash=old_loose,
                relpath='"',
                first_line=1,
                message=msg,
                occurrences=1,
            )
        ],
        log_mtime_ns=1,
        log_size=1,
        log_mtime_sec=1.0,
        game_version="v4.6.2",
        enabled_mod_ids=["mod/a.mod"],
    )
    new_exact, new_loose = compute_signature_hashes("common/buildings/a_b.txt", msg)
    world = _make_world(
        [
            _make_layer(0, "vanilla", "Vanilla"),
            _make_layer(1, "mod/a.mod", "Mod A"),
        ],
        {"common/buildings/a_b.txt": (1, _make_fe("common/buildings/a_b.txt"))},
    )
    report = diff_error_log_report(
        log_available=True,
        playset_slug="p",
        error_log_mtime=2.0,
        error_log_size=20,
        session_game_version="v4.6.2",
        compare_mode="pinned",
        baseline_record=None,
        baseline_slot=old_slot,
        staleness_warnings=[],
        noise_counts={},
        active_items=[
            {
                "signature_hash": new_exact,
                "loose_signature_hash": new_loose,
                "relpath": "common/buildings/a_b.txt",
                "first_line": 1,
                "message": msg,
                "occurrences": 1,
                "registry_id": "mod/a.mod",
                "mod_name": "Mod A",
                "load_order": 1,
            }
        ],
        knock_on_items=[],
        overridden_items=[],
        world_index=world,
        descriptors={"mod/a.mod": _make_desc("mod/a.mod", "Mod A")},
    )
    assert report["summary"]["active_new_unique"] == 1
    assert report["mod_groups"][0]["entries"][0]["is_new"] is True


def test_pin_blocked_when_game_running_even_with_force(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "stellaris_codex.api.app.get_paradox_process_status",
        lambda: {"blocked_apply": True, "stellaris_running": True, "launcher_running": False},
    )
    app, client, *_ = _setup_api_env(tmp_path)
    assert client.post("/api/validate/error-log/pin").status_code == 409
    assert client.post("/api/validate/error-log/pin", json={"force": True}).status_code == 409
    assert app.state.codex.error_baseline_store.load(app.state.codex.active_slug).pinned is None


def test_pin_stale_error_log_soft_guard_and_force_override(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "stellaris_codex.api.app.get_paradox_process_status",
        lambda: {"blocked_apply": False, "stellaris_running": False, "launcher_running": False},
    )
    app, client, _game, user, *_ = _setup_api_env(tmp_path)
    state = app.state.codex

    list_patches_called = 0
    build_slot_called = 0

    def _spy_list_patches(*_a, **_kw):
        nonlocal list_patches_called
        list_patches_called += 1
        return []

    def _spy_build_slot(*_a, **_kw):
        nonlocal build_slot_called
        build_slot_called += 1
        raise AssertionError("build_slot_from_log_file must not be called when stale guard fires")

    monkeypatch.setattr(state.workspace, "list_patches", _spy_list_patches)
    monkeypatch.setattr("stellaris_codex.api.routers.validate.build_slot_from_log_file", _spy_build_slot)

    # Case 1: dlc_load_newer
    dlc_path = user / "dlc_load.json"
    err_path = user / "logs" / "error.log"
    now = time.time()
    os.utime(err_path, (now - 10, now - 10))
    os.utime(dlc_path, (now, now))

    r1 = client.post("/api/validate/error-log/pin")
    assert r1.status_code == 409
    d1 = r1.json()["detail"]
    assert d1["code"] == "stale_error_log"
    assert "dlc_load_newer" in d1["warning_codes"]
    assert list_patches_called == 0
    assert build_slot_called == 0

    # Case 2: load_order_mismatch (error.log newer than dlc_load.json)
    dlc_path.write_text(
        json.dumps({"disabled_dlcs": [], "enabled_mods": ["mod/ugc_222.mod"]}),
        encoding="utf-8",
    )
    os.utime(dlc_path, (now - 10, now - 10))
    os.utime(err_path, (now, now))
    r2 = client.post("/api/validate/error-log/pin")
    assert r2.status_code == 409
    d2 = r2.json()["detail"]
    assert d2["code"] == "stale_error_log"
    assert d2["warning_codes"] == ["load_order_mismatch"]
    assert list_patches_called == 0
    assert build_slot_called == 0

    # Case 3: force=True bypasses soft staleness guard
    monkeypatch.undo()
    monkeypatch.setattr(
        "stellaris_codex.api.app.get_paradox_process_status",
        lambda: {"blocked_apply": False, "stellaris_running": False, "launcher_running": False},
    )
    r3 = client.post("/api/validate/error-log/pin", json={"force": True})
    assert r3.status_code == 200
    assert r3.json()["baselines"]["pinned"] is not None


def test_pin_toctou_conflicts_return_409_without_saving(tmp_path: Path, monkeypatch) -> None:
    from stellaris_codex.api.error_log_capture import build_slot_from_log_file as real_build

    app, client, _game, user, *_ = _setup_api_env(tmp_path)
    state = app.state.codex
    slug = state.active_slug
    err_path = user / "logs" / "error.log"
    dlc_path = user / "dlc_load.json"

    def _reset_mtimes():
        now = time.time()
        os.utime(dlc_path, (now - 10, now - 10))
        os.utime(err_path, (now, now))

    # 1. error.log changes mid-pin
    monkeypatch.setattr(
        "stellaris_codex.api.app.get_paradox_process_status",
        lambda: {"blocked_apply": False, "stellaris_running": False, "launcher_running": False},
    )

    def _mutate_error_log(*args, **kwargs):
        res = real_build(*args, **kwargs)
        err_path.write_text(err_path.read_text(encoding="utf-8") + "\n[12:05:00][x.cpp:1]: extra\n", encoding="utf-8")
        return res

    monkeypatch.setattr("stellaris_codex.api.routers.validate.build_slot_from_log_file", _mutate_error_log)
    r_err = client.post("/api/validate/error-log/pin")
    assert r_err.status_code == 409
    assert "changed while pinning" in r_err.json()["detail"]
    assert state.error_baseline_store.load(slug).pinned is None

    # 2. dlc_load.json changes mid-pin
    _reset_mtimes()

    def _mutate_dlc(*args, **kwargs):
        res = real_build(*args, **kwargs)
        dlc_path.write_text(dlc_path.read_text(encoding="utf-8") + " ", encoding="utf-8")
        return res

    monkeypatch.setattr("stellaris_codex.api.routers.validate.build_slot_from_log_file", _mutate_dlc)
    r_dlc = client.post("/api/validate/error-log/pin")
    assert r_dlc.status_code == 409
    assert "changed while pinning" in r_dlc.json()["detail"]
    assert state.error_baseline_store.load(slug).pinned is None

    # 3. active playset enabled_mod_ids changes mid-pin
    _reset_mtimes()

    def _mutate_playset(*args, **kwargs):
        res = real_build(*args, **kwargs)
        ps = state.get_active_playset()
        ps.items[0].enabled = False
        state.store.save_playset(ps)
        return res

    monkeypatch.setattr("stellaris_codex.api.routers.validate.build_slot_from_log_file", _mutate_playset)
    r_ps = client.post("/api/validate/error-log/pin")
    assert r_ps.status_code == 409
    assert "Active playset changed" in r_ps.json()["detail"]
    assert state.error_baseline_store.load(slug).pinned is None

    # Restore playset enabled state for case 4
    ps = state.get_active_playset()
    ps.items[0].enabled = True
    state.store.save_playset(ps)
    _reset_mtimes()

    # 4. blocked_apply becomes True only at commit time
    calls = {"n": 0}

    def _running_on_commit():
        calls["n"] += 1
        return {
            "blocked_apply": calls["n"] >= 2,
            "stellaris_running": calls["n"] >= 2,
            "launcher_running": False,
        }

    monkeypatch.setattr("stellaris_codex.api.app.get_paradox_process_status", _running_on_commit)
    monkeypatch.setattr("stellaris_codex.api.routers.validate.build_slot_from_log_file", real_build)
    r_blk = client.post("/api/validate/error-log/pin")
    assert r_blk.status_code == 409
    assert "running" in r_blk.json()["detail"]
    assert calls["n"] >= 2
    assert state.error_baseline_store.load(slug).pinned is None


def test_capture_last_run_already_checked_idle(tmp_path: Path, monkeypatch) -> None:
    from stellaris_codex.api.error_log_capture import capture_last_run_error_baseline

    app, _client, _game, _user, *_ = _setup_api_env(tmp_path)
    state = app.state.codex
    calls = {"n": 0}

    def _status():
        calls["n"] += 1
        return {"blocked_apply": False, "stellaris_running": False, "launcher_running": False}

    monkeypatch.setattr("stellaris_codex.api.app.get_paradox_process_status", _status)
    slug = capture_last_run_error_baseline(state, already_checked_idle=True)
    assert slug == state.active_slug
    assert calls["n"] == 1


def test_error_log_routes_lock_free_and_baseline_prewarms(tmp_path: Path, monkeypatch) -> None:
    from stellaris_codex.validate.baseline import parse_error_log_cached as real_parse

    monkeypatch.setattr(
        "stellaris_codex.api.app.get_paradox_process_status",
        lambda: {"blocked_apply": False, "stellaris_running": False, "launcher_running": False},
    )
    app, client, *_ = _setup_api_env(tmp_path)
    state = app.state.codex
    lock_states: list[bool] = []

    def _spy_parse(*args, **kwargs):
        acquired = state._lock.acquire(blocking=False)
        lock_states.append(acquired)
        if acquired:
            state._lock.release()
        return real_parse(*args, **kwargs)

    monkeypatch.setattr("stellaris_codex.api.error_log_capture.parse_error_log_cached", _spy_parse)

    # 1. GET /api/validate/error-log
    state.error_log_cache = None
    lock_states.clear()
    assert client.get("/api/validate/error-log").status_code == 200
    assert lock_states and all(lock_states)

    # 2. POST /api/validate/error-log/pin
    state.error_log_cache = None
    lock_states.clear()
    assert client.post("/api/validate/error-log/pin").status_code == 200
    assert lock_states and all(lock_states)

    # 3. DELETE /api/validate/error-log/pin
    state.error_log_cache = None
    lock_states.clear()
    assert client.delete("/api/validate/error-log/pin").status_code == 200
    assert lock_states and all(lock_states)

    # 4. GET /api/validate/baseline pre-warms outside state._lock
    state.error_log_cache = None
    lock_states.clear()
    assert client.get("/api/validate/baseline").status_code == 200
    assert state.error_log_cache is not None
    assert lock_states and all(lock_states)



