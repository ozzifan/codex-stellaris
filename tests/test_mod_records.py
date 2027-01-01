"""Tests for ModRecordStore, cross-process locking, validation, cycles, and pure placement."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

from stellaris_codex.model.types import ModDescriptor, Playset, PlaysetItem
from stellaris_codex.playsets import mod_records as mr
from stellaris_codex.playsets.mod_records import (
    DEFAULT_PERMISSION_BACKOFF,
    MAX_LINKS_PER_MOD,
    MAX_NOTES_LENGTH,
    MAX_QUOTE_LENGTH,
    MOD_RECORDS_FILENAME,
    MOD_RECORDS_LOCK_FILENAME,
    LinkCycleError,
    LinkMove,
    ModRecordsSchemaError,
    ModRecordStore,
    ModRecordsUnavailableError,
    active_fork_upstream_map,
    build_link_reachability,
    calculate_link_enforcement,
    enforce_links,
)


def _mod(reg_id: str, enabled: bool = True) -> PlaysetItem:
    return PlaysetItem(type="mod", registry_id=reg_id, enabled=enabled)


def _sep(title: str = "Sep") -> PlaysetItem:
    return PlaysetItem(type="separator", title=title, id=title.lower())


def _ids(items: list[PlaysetItem]) -> list[str]:
    return [i.registry_id if i.type == "mod" else f"SEP:{i.title}" for i in items]  # type: ignore[misc]


def test_mod_records_is_server_free_and_no_sorter_top_level_import() -> None:
    source = Path(mr.__file__).read_text(encoding="utf-8")
    assert "import fastapi" not in source
    assert "from fastapi" not in source
    # Verify sorter is not imported at module top-level
    lines = source.splitlines()
    for line in lines:
        if "playsets.sorter" in line:
            assert line.startswith("    "), f"Expected lazy indented import, got: {line!r}"


# ---------------------------------------------------------------------------
# Pure placement & reachability tests
# ---------------------------------------------------------------------------


def test_enforce_links_chain_and_multiple_targets() -> None:
    items = [_mod("C"), _mod("B"), _mod("A"), _mod("P")]
    links = {"C": ["B"], "B": ["A"]}
    out, moves = enforce_links(items, links)
    assert _ids(out) == ["A", "B", "C", "P"]
    assert moves == [("B", "A"), ("C", "B")]

    # Idempotent
    out2, moves2 = enforce_links(out, links)
    assert _ids(out2) == _ids(out)
    assert moves2 == []

    # Multiple targets: moves below lowest enabled target
    items_multi = [_mod("P"), _mod("A"), _mod("X"), _mod("B")]
    out_multi, moves_multi = enforce_links(items_multi, {"P": ["A", "B"]})
    assert _ids(out_multi) == ["A", "X", "B", "P"]
    assert moves_multi == [("P", "B")]


def test_enforce_links_multi_pass_convergence_and_idempotence() -> None:
    # [T, M, G] with M -> T, T -> G => [G, T, M] moving (T, G) then (M, T)
    items = [_mod("T"), _mod("M"), _mod("G")]
    links = {"M": ["T"], "T": ["G"]}
    out, moves = enforce_links(items, links)
    assert _ids(out) == ["G", "T", "M"]
    assert moves == [("T", "G"), ("M", "T")]

    out2, moves2 = enforce_links(out, links)
    assert _ids(out2) == ["G", "T", "M"]
    assert moves2 == []


def test_enforce_links_ignores_disabled_missing_already_lower_and_preserves_separators() -> None:
    items = [
        _sep("Core"),
        _mod("M_disabled", enabled=False),
        _mod("M_ok"),
        _mod("T_disabled", enabled=False),
        _mod("A"),
        _sep("Patches"),
        _mod("M_already_below"),
    ]
    links = {
        "M_disabled": ["A"],
        "M_ok": ["T_disabled", "MISSING"],
        "M_already_below": ["A"],
    }
    out, moves = enforce_links(items, links)
    assert _ids(out) == _ids(items)
    assert moves == []


def test_enforce_links_preserves_sibling_relative_order_independent_of_dict_order() -> None:
    items = [_mod("P1"), _mod("P2"), _mod("A")]
    out1, _ = enforce_links(items, {"P1": ["A"], "P2": ["A"]})
    out2, _ = enforce_links(items, {"P2": ["A"], "P1": ["A"]})
    assert _ids(out1) == ["A", "P1", "P2"]
    assert _ids(out2) == ["A", "P1", "P2"]


def test_calculate_link_enforcement_positions_names_and_empty_links() -> None:
    items = [_sep("Top"), _mod("mod/a.mod"), _mod("mod/dis.mod", enabled=False), _mod("mod/b.mod")]
    descs = {
        "mod/a.mod": ModDescriptor(registry_id="mod/a.mod", name="Alpha"),
        "mod/b.mod": ModDescriptor(registry_id="mod/b.mod", name="Beta"),
    }

    # None / empty returns unchanged copy and []
    copy_items, empty_moves = calculate_link_enforcement(items, None, descs)
    assert _ids(copy_items) == _ids(items)
    assert empty_moves == []
    assert copy_items is not items
    assert copy_items[0] is not items[0]

    out, moves = calculate_link_enforcement(items, {"mod/a.mod": ["mod/b.mod"]}, descs)
    assert _ids(out) == ["SEP:Top", "mod/dis.mod", "mod/b.mod", "mod/a.mod"]
    assert moves == [
        LinkMove(
            registry_id="mod/a.mod",
            mod_name="Alpha",
            anchor_registry_id="mod/b.mod",
            anchor_mod_name="Beta",
            from_pos=1,
            to_pos=2,
        )
    ]

    # descriptors=None falls back to registry_id
    _, fallback_moves = calculate_link_enforcement(items, {"mod/a.mod": ["mod/b.mod"]}, None)
    assert fallback_moves[0].mod_name == "mod/a.mod"
    assert fallback_moves[0].anchor_mod_name == "mod/b.mod"


def test_calculate_link_enforcement_drops_zero_net_displacement() -> None:
    # [M, T, L, Z] with M -> T, T -> Z, L -> T => [Z, T, L, M]
    # T stays at 1-based pos 2 (2->2) and L stays at 3 (3->3), so only M (1->4) is reported.
    items = [_mod("mod/m.mod"), _mod("mod/t.mod"), _mod("mod/l.mod"), _mod("mod/z.mod")]
    links = {"mod/m.mod": ["mod/t.mod"], "mod/t.mod": ["mod/z.mod"], "mod/l.mod": ["mod/t.mod"]}
    out, moves = calculate_link_enforcement(items, links)
    assert _ids(out) == ["mod/z.mod", "mod/t.mod", "mod/l.mod", "mod/m.mod"]
    assert len(moves) == 1
    assert moves[0].registry_id == "mod/m.mod"
    assert moves[0].from_pos == 1
    assert moves[0].to_pos == 4


def test_build_link_reachability_transitive_closure() -> None:
    assert build_link_reachability({}) == {}
    reach = build_link_reachability({"C": ["B"], "B": ["A"], "A": []})
    assert reach == {"C": {"B", "A"}, "B": {"A"}, "A": set()}


# ---------------------------------------------------------------------------
# ModRecordStore: read-only, missing data_root, BOM, schema, quarantine
# ---------------------------------------------------------------------------


def test_read_only_blocks_writes_no_lockfile_and_no_quarantine(tmp_path: Path) -> None:
    records_path = tmp_path / MOD_RECORDS_FILENAME
    records_path.write_text("{not valid json", encoding="utf-8")
    store = ModRecordStore(tmp_path, read_only=True)

    loaded = store.load()
    assert loaded.records == {}
    assert loaded.warnings
    assert records_path.exists()
    assert not (tmp_path / MOD_RECORDS_LOCK_FILENAME).exists()
    assert list(tmp_path.glob(f"{MOD_RECORDS_FILENAME}.corrupt.*")) == []

    with pytest.raises(PermissionError):
        store.add_link("mod/a.mod", "mod/b.mod")
    with pytest.raises(PermissionError):
        store.remove_link("mod/a.mod", "mod/b.mod")
    with pytest.raises(PermissionError):
        store.mark_link_checked("mod/a.mod", "mod/b.mod", mod_updated=1, target_updated=2)
    with pytest.raises(PermissionError):
        store.set_notes("mod/a.mod", "hello")
    with pytest.raises(PermissionError):
        store.delete_mod_and_inbound_links("mod/a.mod")
    with pytest.raises(PermissionError):
        store.dismiss_suggestion("mod/a.mod", "mod/b.mod")


def test_missing_data_root_created_on_write_and_write_oserror_wrapped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_root = tmp_path / "nested" / "data"
    store = ModRecordStore(data_root)
    assert not data_root.exists()
    assert store.load().records == {}
    assert not data_root.exists()

    store.add_link("mod/a.mod", "mod/b.mod")
    assert (data_root / MOD_RECORDS_FILENAME).is_file()

    def boom_replace(src: Path, dst: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom_replace)
    with pytest.raises(ModRecordsUnavailableError):
        store.add_link("mod/a.mod", "mod/c.mod")


def test_utf8_bom_loads_cleanly(tmp_path: Path) -> None:
    records_path = tmp_path / MOD_RECORDS_FILENAME
    payload = {"schema_version": 1, "mods": {"mod/a.mod": {"load_after": [{"target": "mod/b.mod"}]}}}
    records_path.write_bytes(b"\xef\xbb\xbf" + json.dumps(payload).encode("utf-8"))
    store = ModRecordStore(tmp_path)
    loaded = store.load()
    assert loaded.acyclic_links == {"mod/a.mod": ("mod/b.mod",)}
    assert loaded.warnings == []


def test_schema_version_greater_than_1_raises_without_quarantine(tmp_path: Path) -> None:
    records_path = tmp_path / MOD_RECORDS_FILENAME
    records_path.write_text(json.dumps({"schema_version": 2, "mods": {}}), encoding="utf-8")
    store = ModRecordStore(tmp_path)
    with pytest.raises(ModRecordsSchemaError):
        store.load()
    assert records_path.is_file()
    assert list(tmp_path.glob(f"{MOD_RECORDS_FILENAME}.corrupt.*")) == []

    links, warnings = store.load_acyclic_links_safe()
    assert links == {}
    assert warnings and "schema_version" in warnings[0]


def test_malformed_json_quarantines_with_collision_suffix(tmp_path: Path) -> None:
    records_path = tmp_path / MOD_RECORDS_FILENAME
    records_path.write_text("{broken1", encoding="utf-8")
    store = ModRecordStore(tmp_path)
    loaded1 = store.load()
    assert loaded1.records == {}
    assert any("Quarantined" in w for w in loaded1.warnings)
    corrupt_files_1 = list(tmp_path.glob(f"{MOD_RECORDS_FILENAME}.corrupt.*"))
    assert len(corrupt_files_1) == 1

    # Second corrupt file in same second gets collision suffix -1
    records_path.write_text("{broken2", encoding="utf-8")
    loaded2 = store.load()
    assert loaded2.records == {}
    assert any("Quarantined" in w for w in loaded2.warnings)
    corrupt_files_2 = list(tmp_path.glob(f"{MOD_RECORDS_FILENAME}.corrupt.*"))
    assert len(corrupt_files_2) == 2


def test_concurrent_quarantine_race_loser_rereads_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records_path = tmp_path / MOD_RECORDS_FILENAME
    records_path.write_text("{corrupt", encoding="utf-8")

    store_a = ModRecordStore(tmp_path)
    store_b = ModRecordStore(tmp_path)

    # Simulate loser reading corrupt bytes before lock, then winning writer writing valid JSON
    original_read = ModRecordStore._read_text_with_retry
    call_count = 0

    def racing_read(self: ModRecordStore) -> str:
        nonlocal call_count
        call_count += 1
        if self is store_b and call_count == 1:
            # First read by B sees corrupt bytes; before B acquires lock, A replaces with valid JSON
            return "{corrupt"
        return original_read(self)

    valid_payload = {
        "schema_version": 1,
        "mods": {"mod/a.mod": {"load_after": [{"target": "mod/b.mod"}], "dismissed": [], "notes": ""}},
    }
    records_path.write_text(json.dumps(valid_payload), encoding="utf-8")
    monkeypatch.setattr(ModRecordStore, "_read_text_with_retry", racing_read)

    # B re-reads under lock and returns the freshly valid file without quarantining it
    loaded_b = store_b.load()
    assert loaded_b.acyclic_links == {"mod/a.mod": ("mod/b.mod",)}
    assert records_path.is_file()
    assert list(tmp_path.glob(f"{MOD_RECORDS_FILENAME}.corrupt.*")) == []

    # Also verify store_a sees the valid file
    assert store_a.load().acyclic_links == {"mod/a.mod": ("mod/b.mod",)}


def test_add_link_on_corrupt_file_quarantines_and_persists_new_link(tmp_path: Path) -> None:
    records_path = tmp_path / MOD_RECORDS_FILENAME
    records_path.write_text("<<<corrupt>>>", encoding="utf-8")
    store = ModRecordStore(tmp_path)

    loaded = store.add_link("mod/a.mod", "mod/b.mod")
    assert loaded.acyclic_links == {"mod/a.mod": ("mod/b.mod",)}
    assert any("Quarantined" in w for w in loaded.warnings)
    assert len(list(tmp_path.glob(f"{MOD_RECORDS_FILENAME}.corrupt.*"))) == 1
    assert store.load().acyclic_links == {"mod/a.mod": ("mod/b.mod",)}


def test_lock_timeout_exhausts_poll_count_with_fake_sleep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeps: list[float] = []
    store = ModRecordStore(
        tmp_path,
        lock_timeout_sec=0.045,
        lock_poll_interval_sec=0.015,
        sleep_fn=sleeps.append,
    )

    def always_contended(self: ModRecordStore, fh) -> None:
        raise OSError("locked by another process")

    monkeypatch.setattr(ModRecordStore, "_try_acquire_os_lock", always_contended)
    with pytest.raises(ModRecordsUnavailableError):
        store.add_link("mod/a.mod", "mod/b.mod")
    # 3 attempts => 2 sleeps
    assert len(sleeps) == 2
    assert sleeps == [0.015, 0.015]


# ---------------------------------------------------------------------------
# Per-record validation & permission retry paths
# ---------------------------------------------------------------------------


def test_per_record_validation_defaults_strips_dedupes_and_keeps_over_limit_on_read(
    tmp_path: Path,
) -> None:
    big_notes = "x" * (MAX_NOTES_LENGTH + 50)
    many_links = [{"target": f"mod/t{i}.mod"} for i in range(MAX_LINKS_PER_MOD + 5)]
    payload = {
        "schema_version": 1,
        "unknown_root": True,
        "mods": {
            "  mod/a.mod  ": {
                "unknown_key": 123,
                "load_after": [
                    {"target": "  mod/b.mod  ", "extra": "ignored"},
                    {"target": "mod/b.mod"},  # duplicate
                    {"target": "mod/a.mod"},  # self
                    {"target": "vanilla"},
                    {"target": 999},
                    "not-a-dict",
                    {"target": "mod/c.mod", "source": "bogus", "quote": 42, "mod_updated": True, "target_updated": 1.5},
                ],
                "dismissed": ["  mod/d.mod  ", "mod/d.mod", "", 123, "vanilla"],
                "notes": big_notes,
            },
            "mod/bad_rec.mod": "not-a-dict",
            "mod/bad_fields.mod": {"notes": 123, "dismissed": "nope", "load_after": "nope"},
            "mod/many.mod": {"load_after": many_links},
            "vanilla": {"notes": "should ignore"},
            "   ": {"notes": "should ignore"},
        },
    }
    records_path = tmp_path / MOD_RECORDS_FILENAME
    records_path.write_text(json.dumps(payload), encoding="utf-8")

    store = ModRecordStore(tmp_path)
    loaded = store.load()
    # No quarantine
    assert list(tmp_path.glob(f"{MOD_RECORDS_FILENAME}.corrupt.*")) == []
    assert loaded.warnings

    rec_a = loaded.records["mod/a.mod"]
    assert len(rec_a.load_after) == 2
    assert rec_a.load_after[0].target == "mod/b.mod"
    assert rec_a.load_after[0].source == "user"
    assert rec_a.load_after[0].quote == ""
    assert rec_a.load_after[0].mod_updated is None
    assert rec_a.load_after[0].target_updated is None

    assert rec_a.load_after[1].target == "mod/c.mod"
    assert rec_a.load_after[1].source == "user"
    assert rec_a.load_after[1].quote == ""
    assert rec_a.load_after[1].mod_updated is None
    assert rec_a.load_after[1].target_updated is None

    assert rec_a.dismissed == ["mod/d.mod"]
    assert len(rec_a.notes) == MAX_NOTES_LENGTH + 50
    assert "mod/bad_rec.mod" not in loaded.records
    assert loaded.records["mod/bad_fields.mod"].notes == ""
    assert loaded.records["mod/bad_fields.mod"].dismissed == []
    assert loaded.records["mod/bad_fields.mod"].load_after == []
    assert len(loaded.records["mod/many.mod"].load_after) == MAX_LINKS_PER_MOD + 5

    # Over-limit rejected on write
    with pytest.raises(ValueError, match="maximum length"):
        store.set_notes("mod/a.mod", big_notes)
    with pytest.raises(ValueError, match=str(MAX_LINKS_PER_MOD)):
        store.add_link("mod/many.mod", "mod/extra.mod")


def test_permission_error_retry_read_and_write_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records_path = tmp_path / MOD_RECORDS_FILENAME
    records_path.write_text(json.dumps({"schema_version": 1, "mods": {}}), encoding="utf-8")

    # Read path retries then succeeds
    read_sleeps: list[float] = []
    store_r = ModRecordStore(tmp_path, sleep_fn=read_sleeps.append)
    orig_read_text = Path.read_text
    read_attempts = 0

    def flaky_read_text(self: Path, *args, **kwargs) -> str:
        nonlocal read_attempts
        if self == records_path:
            read_attempts += 1
            if read_attempts <= 2:
                raise PermissionError("sharing violation")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", flaky_read_text)
    assert store_r.load().records == {}
    assert read_attempts == 3
    assert read_sleeps == list(DEFAULT_PERMISSION_BACKOFF[:2])

    # Persistent read PermissionError raises ModRecordsUnavailableError without quarantining
    persist_sleeps: list[float] = []
    store_rp = ModRecordStore(tmp_path, sleep_fn=persist_sleeps.append)

    def always_perm_read(self: Path, *args, **kwargs) -> str:
        if self == records_path:
            raise PermissionError("locked")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", always_perm_read)
    with pytest.raises(ModRecordsUnavailableError):
        store_rp.load()
    assert persist_sleeps == list(DEFAULT_PERMISSION_BACKOFF)
    assert records_path.is_file()
    assert list(tmp_path.glob(f"{MOD_RECORDS_FILENAME}.corrupt.*")) == []

    # Restore Path.read_text and test write path os.replace retries
    monkeypatch.setattr(Path, "read_text", orig_read_text)
    write_sleeps: list[float] = []
    store_w = ModRecordStore(tmp_path, sleep_fn=write_sleeps.append)
    orig_replace = os.replace
    replace_attempts = 0

    def flaky_replace(src: Path, dst: Path) -> None:
        nonlocal replace_attempts
        if Path(dst) == records_path:
            replace_attempts += 1
            if replace_attempts <= 3:
                raise PermissionError("av scan")
        orig_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky_replace)
    loaded = store_w.add_link("mod/a.mod", "mod/b.mod")
    assert loaded.acyclic_links == {"mod/a.mod": ("mod/b.mod",)}
    assert replace_attempts == 4
    assert write_sleeps == list(DEFAULT_PERMISSION_BACKOFF[:3])


# ---------------------------------------------------------------------------
# Upsert, mark_checked, notes, pruning, cycles, delete_mod_and_inbound_links
# ---------------------------------------------------------------------------


def test_upsert_mark_checked_and_empty_record_pruning(tmp_path: Path) -> None:
    store = ModRecordStore(tmp_path)
    store.add_link(
        "mod/a.mod",
        "mod/b.mod",
        source="patch",
        quote="patch note",
        mod_updated=100,
        target_updated=None,
    )
    # Re-adding as user preserves source="patch", quote, and non-None mod_updated, fills target_updated
    loaded = store.add_link(
        "mod/a.mod",
        "mod/b.mod",
        source="user",
        quote="user note",
        mod_updated=999,
        target_updated=200,
    )
    lnk = loaded.records["mod/a.mod"].load_after[0]
    assert lnk.source == "patch"
    assert lnk.quote == "patch note"
    assert lnk.mod_updated == 100
    assert lnk.target_updated == 200

    # mark_link_checked overwrites timestamps
    updated, loaded = store.mark_link_checked(
        "mod/a.mod", "mod/b.mod", mod_updated=500, target_updated=600
    )
    assert updated is True
    lnk = loaded.records["mod/a.mod"].load_after[0]
    assert lnk.mod_updated == 500
    assert lnk.target_updated == 600

    # Removing missing link returns False
    removed, _ = store.remove_link("mod/a.mod", "mod/missing.mod")
    assert removed is False

    # Removing sole link prunes empty record from disk
    removed, loaded = store.remove_link("mod/a.mod", "mod/b.mod")
    assert removed is True
    assert loaded.records == {}
    disk = json.loads((tmp_path / MOD_RECORDS_FILENAME).read_text(encoding="utf-8"))
    assert disk["mods"] == {}


def test_cycles_refused_on_add_and_filtered_on_load(tmp_path: Path) -> None:
    store = ModRecordStore(tmp_path)
    with pytest.raises(ValueError):
        store.add_link("mod/a.mod", "mod/a.mod")
    with pytest.raises(ValueError):
        store.add_link("mod/a.mod", "vanilla")

    store.add_link("mod/b.mod", "mod/a.mod")
    store.add_link("mod/c.mod", "mod/b.mod")
    with pytest.raises(LinkCycleError) as exc_info:
        store.add_link("mod/a.mod", "mod/c.mod")
    assert exc_info.value.cycle_ids == ("mod/a.mod", "mod/c.mod", "mod/b.mod", "mod/a.mod")
    assert "mod/a.mod" in str(exc_info.value)

    # Externally injected cycle is excluded from acyclic_links with warning and zero phantom moves
    payload = {
        "schema_version": 1,
        "mods": {
            "mod/a.mod": {"load_after": [{"target": "mod/b.mod"}]},
            "mod/b.mod": {"load_after": [{"target": "mod/a.mod"}]},
            "mod/d.mod": {"load_after": [{"target": "mod/a.mod"}]},
        },
    }
    (tmp_path / MOD_RECORDS_FILENAME).write_text(json.dumps(payload), encoding="utf-8")
    loaded = store.load()
    assert loaded.cycle_edges == {("mod/a.mod", "mod/b.mod"), ("mod/b.mod", "mod/a.mod")}
    assert loaded.acyclic_links == {"mod/d.mod": ("mod/a.mod",)}
    assert any("cycle" in w.lower() for w in loaded.warnings)

    # Zero phantom moves for cycled mods
    out, moves = enforce_links([_mod("mod/a.mod"), _mod("mod/b.mod")], loaded.acyclic_links)
    assert _ids(out) == ["mod/a.mod", "mod/b.mod"]
    assert moves == []


def test_delete_mod_and_inbound_links(tmp_path: Path) -> None:
    payload = {
        "schema_version": 1,
        "mods": {
            "mod/patch.mod": {"load_after": [{"target": "mod/a.mod"}], "notes": "patch"},
            "mod/b.mod": {
                "load_after": [{"target": "mod/patch.mod"}],
                "dismissed": ["mod/patch.mod"],
                "notes": "",
            },
            "mod/c.mod": {
                "load_after": [{"target": "mod/patch.mod"}, {"target": "mod/a.mod"}],
                "notes": "keep",
            },
        },
    }
    (tmp_path / MOD_RECORDS_FILENAME).write_text(json.dumps(payload), encoding="utf-8")
    store = ModRecordStore(tmp_path)

    changed, loaded = store.delete_mod_and_inbound_links("mod/patch.mod")
    assert changed is True
    assert "mod/patch.mod" not in loaded.records
    assert "mod/b.mod" not in loaded.records  # pruned when empty
    assert [l.target for l in loaded.records["mod/c.mod"].load_after] == ["mod/a.mod"]
    assert loaded.records["mod/c.mod"].notes == "keep"

    changed_again, _ = store.delete_mod_and_inbound_links("mod/patch.mod")
    assert changed_again is False


def test_two_writer_os_lock_preserves_both_links(tmp_path: Path) -> None:
    a_holds_lock = threading.Event()
    b_blocked = threading.Event()
    allow_a_release = threading.Event()
    a_released = threading.Event()
    errors: list[BaseException] = []

    store_a = ModRecordStore(tmp_path)

    def b_sleep(_delay: float) -> None:
        b_blocked.set()
        allow_a_release.set()
        a_released.wait(timeout=5.0)

    store_b = ModRecordStore(
        tmp_path,
        lock_timeout_sec=2.0,
        lock_poll_interval_sec=0.01,
        sleep_fn=b_sleep,
    )

    def writer_a() -> None:
        try:
            with store_a._file_lock():
                a_holds_lock.set()
                assert allow_a_release.wait(timeout=5.0)
                store_a.add_link("mod/a.mod", "mod/base.mod")
            a_released.set()
        except BaseException as exc:  # pragma: no cover
            a_released.set()
            errors.append(exc)

    def writer_b() -> None:
        try:
            assert a_holds_lock.wait(timeout=5.0)
            store_b.add_link("mod/b.mod", "mod/base.mod")
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    ta = threading.Thread(target=writer_a)
    tb = threading.Thread(target=writer_b)
    ta.start()
    tb.start()
    ta.join(timeout=5.0)
    tb.join(timeout=5.0)

    assert not errors
    assert b_blocked.is_set()
    loaded = store_a.load()
    assert loaded.acyclic_links == {
        "mod/a.mod": ("mod/base.mod",),
        "mod/b.mod": ("mod/base.mod",),
    }


# ---------------------------------------------------------------------------
# dismiss_suggestion, quote truncation, and un-dismiss lifecycle
# ---------------------------------------------------------------------------


def test_dismiss_suggestion_persists_dedupes_validates_and_caps(tmp_path: Path) -> None:
    store = ModRecordStore(tmp_path)

    # Validation errors
    with pytest.raises(ValueError):
        store.dismiss_suggestion("", "mod/b.mod")
    with pytest.raises(ValueError):
        store.dismiss_suggestion("mod/a.mod", "")
    with pytest.raises(ValueError):
        store.dismiss_suggestion("mod/a.mod", "mod/a.mod")
    with pytest.raises(ValueError):
        store.dismiss_suggestion("vanilla", "mod/b.mod")
    with pytest.raises(ValueError):
        store.dismiss_suggestion("mod/a.mod", "vanilla")

    # Persists & deduplicates
    loaded = store.dismiss_suggestion("  mod/a.mod  ", "  mod/b.mod  ")
    assert loaded.records["mod/a.mod"].dismissed == ["mod/b.mod"]
    loaded = store.dismiss_suggestion("mod/a.mod", "mod/b.mod")
    assert loaded.records["mod/a.mod"].dismissed == ["mod/b.mod"]

    # Enforces MAX_LINKS_PER_MOD (200) without evicting
    payload = {
        "schema_version": 1,
        "mods": {
            "mod/full.mod": {
                "load_after": [],
                "dismissed": [f"mod/t{i}.mod" for i in range(MAX_LINKS_PER_MOD)],
                "notes": "",
            }
        },
    }
    (tmp_path / MOD_RECORDS_FILENAME).write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match=str(MAX_LINKS_PER_MOD)):
        store.dismiss_suggestion("mod/full.mod", "mod/extra.mod")
    after = store.load()
    assert len(after.records["mod/full.mod"].dismissed) == MAX_LINKS_PER_MOD
    assert "mod/extra.mod" not in after.records["mod/full.mod"].dismissed
    assert after.records["mod/full.mod"].dismissed[0] == "mod/t0.mod"


def test_add_link_truncates_quote_and_clears_dismissed_lifecycle(tmp_path: Path) -> None:
    store = ModRecordStore(tmp_path)
    long_quote = "   " + ("q" * (MAX_QUOTE_LENGTH + 80)) + "   "

    # dismiss -> add_link clears dismissed and truncates quote -> remove_link leaves cleared & prunes
    store.dismiss_suggestion("mod/a.mod", "mod/b.mod")
    loaded = store.add_link("mod/a.mod", "mod/b.mod", source="steam", quote=long_quote)
    rec = loaded.records["mod/a.mod"]
    assert rec.dismissed == []
    assert rec.load_after[0].source == "steam"
    assert rec.load_after[0].quote == "q" * MAX_QUOTE_LENGTH

    removed, loaded_after = store.remove_link("mod/a.mod", "mod/b.mod")
    assert removed is True
    assert "mod/a.mod" not in loaded_after.records
    disk = json.loads((tmp_path / MOD_RECORDS_FILENAME).read_text(encoding="utf-8"))
    assert disk["mods"] == {}


def test_upstream_fields_round_trip_and_omit_none(tmp_path: Path) -> None:
    store = ModRecordStore(tmp_path)
    store.upsert_fork_record(
        "mod/fork_a.mod",
        upstream_workshop_id="123456",
        upstream_registry_id="mod/ugc_123456.mod",
        upstream_updated=1700000000,
        forked_at="2027-01-01T12:00:00Z",
    )
    loaded = store.load()
    rec = loaded.records["mod/fork_a.mod"]
    assert rec.upstream_workshop_id == "123456"
    assert rec.upstream_registry_id == "mod/ugc_123456.mod"
    assert rec.upstream_updated == 1700000000
    assert rec.forked_at == "2027-01-01T12:00:00Z"

    # Normal record without upstream fields omits None keys on disk
    store.set_notes("mod/plain.mod", "hello")
    raw = json.loads((tmp_path / MOD_RECORDS_FILENAME).read_text(encoding="utf-8"))
    plain_raw = raw["mods"]["mod/plain.mod"]
    assert "upstream_workshop_id" not in plain_raw
    assert "upstream_registry_id" not in plain_raw
    assert "upstream_updated" not in plain_raw
    assert "forked_at" not in plain_raw


def test_upstream_fields_survive_pruning_paths(tmp_path: Path) -> None:
    store = ModRecordStore(tmp_path)
    store.upsert_fork_record(
        "mod/fork_a.mod",
        upstream_workshop_id="123456",
        upstream_registry_id="mod/ugc_123456.mod",
        upstream_updated=1700000000,
        forked_at="2027-01-01T12:00:00Z",
    )

    # remove_link with no remaining notes/links/dismissed keeps upstream record
    store.add_link("mod/fork_a.mod", "mod/base.mod")
    removed, after_rm = store.remove_link("mod/fork_a.mod", "mod/base.mod")
    assert removed is True
    assert "mod/fork_a.mod" in after_rm.records
    assert after_rm.records["mod/fork_a.mod"].upstream_workshop_id == "123456"

    # set_notes("") keeps upstream record
    store.set_notes("mod/fork_a.mod", "temp note")
    after_notes = store.set_notes("mod/fork_a.mod", "")
    assert "mod/fork_a.mod" in after_notes.records
    assert after_notes.records["mod/fork_a.mod"].upstream_registry_id == "mod/ugc_123456.mod"

    # delete_mod_and_inbound_links removing fork's only inbound link keeps fork's upstream record
    store.add_link("mod/fork_a.mod", "mod/deleted.mod")
    deleted, after_del = store.delete_mod_and_inbound_links("mod/deleted.mod")
    assert deleted is True
    assert "mod/fork_a.mod" in after_del.records
    assert after_del.records["mod/fork_a.mod"].forked_at == "2027-01-01T12:00:00Z"


def test_active_fork_upstream_map_disabled_and_last_in_load_order() -> None:
    records = {
        "mod/fork_disabled.mod": mr.ModRecordData(upstream_registry_id="mod/ugc_1.mod"),
        "mod/fork_first.mod": mr.ModRecordData(upstream_registry_id="mod/ugc_2.mod"),
        "mod/fork_second.mod": mr.ModRecordData(upstream_registry_id="mod/ugc_2.mod"),
        "mod/fork_other.mod": mr.ModRecordData(upstream_registry_id="mod/ugc_3.mod"),
    }
    assert active_fork_upstream_map(None, records) == {}

    ps = Playset(
        name="Test",
        slug="test",
        source="user",
        updated_at="2027-01-01T00:00:00Z",
        items=[
            _mod("mod/fork_disabled.mod", enabled=False),
            _mod("mod/fork_first.mod", enabled=True),
            _sep("Divider"),
            _mod("mod/fork_second.mod", enabled=True),
            _mod("mod/fork_other.mod", enabled=True),
            _mod("mod/plain.mod", enabled=True),
        ],
    )
    assert active_fork_upstream_map(ps, records) == {
        "mod/ugc_2.mod": "mod/fork_second.mod",
        "mod/ugc_3.mod": "mod/fork_other.mod",
    }
