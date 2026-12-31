"""Tests for deterministic Stellaris file materializer."""

from __future__ import annotations

from pathlib import Path

import pytest

from stellaris_codex.patch.materializer import (
    TRUNCATION_BLOCK_REASON,
    FilenameSelectionError,
    PatchEntry,
    choose_target_filename,
    extract_referenced_local_vars,
    materialize_patch_tree,
    reject_blocked_object_rule,
)


def test_rule_eligibility_and_non_ascii_lios() -> None:
    for blocked_rule in ("MERGE", "DUPL", "REPLACE_PATH"):
        with pytest.raises(FilenameSelectionError) as exc_info:
            choose_target_filename(
                rule=blocked_rule,
                category="common/on_actions",
                slug="balance",
                existing_basenames=["00_on_actions.txt"],
                source_relpath="common/on_actions/00_on_actions.txt",
            )
        assert exc_info.value.status_code == 400
        assert "Tier 1" in exc_info.value.reason or "full-file" in exc_info.value.reason

    # LIOS escalates leading '~' past '~~~a.txt' and preserves '.gui' extension
    lios_name = choose_target_filename(
        rule="LIOS",
        category="interface",
        slug="ui-fix",
        existing_basenames=["00_main.gui", "~~~a.gui"],
        source_relpath="interface/00_main.gui",
    )
    assert lios_name == "~~~~zz_codex_ui-fix.gui"
    assert lios_name.encode("utf-8") > "~~~a.gui".encode("utf-8")

    # Non-ASCII leading basename in LIOS raises 409 with blocking_relpath
    with pytest.raises(FilenameSelectionError) as exc_non_ascii:
        choose_target_filename(
            rule="LIOS",
            category="common/buildings",
            slug="balance",
            existing_basenames=["00_buildings.txt", "伞ow.txt"],
            source_relpath="common/buildings/00_buildings.txt",
        )
    assert exc_non_ascii.value.status_code == 409
    assert exc_non_ascii.value.blocking_relpath == "伞ow.txt"

    # FIOS escalates leading '!' past '!00_a.txt'
    fios_name = choose_target_filename(
        rule="FIOS",
        category="common/defines",
        slug="balance",
        existing_basenames=["00_defines.txt", "!00_a.txt"],
        source_relpath="common/defines/00_defines.txt",
    )
    assert fios_name == "!!00_codex_balance.txt"
    assert fios_name.encode("utf-8") < "!00_a.txt".encode("utf-8")

    # LOCA_REPLACE / LOCA_ORDINARY and LOAD_ORDER
    loca_name = choose_target_filename(
        rule="LOCA_REPLACE",
        category="localisation",
        slug="balance",
        existing_basenames=["00_l_english.yml"],
        source_relpath="localisation/english/00_l_english.yml",
    )
    assert loca_name == "~zz_codex_balance_l_english.yml"

    load_order_name = choose_target_filename(
        rule="LOAD_ORDER",
        category="common/buildings",
        slug="balance",
        existing_basenames=["00_buildings.txt"],
        source_relpath="common/buildings/00_buildings.txt",
    )
    assert load_order_name == "common/buildings/00_buildings.txt"


def test_local_vars_extraction_and_conflicting_var_split(tmp_path: Path) -> None:
    file_text = (
        "@unused = 999\n"
        "@unit = 50\n"
        "@base = @unit\n"
        "building_a = {\n"
        "    @inner = 10\n"
        "    cost = @base\n"
        "}\n"
    )
    block_text = "building_a = {\n    cost = @base\n}"
    extracted = extract_referenced_local_vars(file_text, block_text)
    assert extracted == {"@unit": "50", "@base": "@unit"}
    assert list(extracted.items()) == [("@unit", "50"), ("@base", "@unit")]

    # Two entries targeting the same .txt file with conflicting @base values
    entry_1 = PatchEntry(
        entry_id="e1",
        tier="object",
        category="common/buildings",
        key="building_a",
        rule="LIOS",
        target_filename="~zz_codex_test.txt",
        local_vars={"@base": "100"},
        content="building_a = {\n\tcost = @base\n}",
    )
    entry_2 = PatchEntry(
        entry_id="e2",
        tier="object",
        category="common/buildings",
        key="building_b",
        rule="LIOS",
        target_filename="~zz_codex_test.txt",
        local_vars={"@base": "200"},
        content="building_b = {\n\tcost = @base\n}",
    )

    patch_dir = tmp_path / "test-patch"
    patch_dir.mkdir()
    files = materialize_patch_tree(patch_dir, "test-patch", [entry_1, entry_2])

    assert files == [
        "common/buildings/~zz_codex_test.txt",
        "common/buildings/~zz_codex_test_e2.txt",
    ]
    text_1 = (patch_dir / "mod_tree" / "common/buildings/~zz_codex_test.txt").read_text(
        encoding="utf-8"
    )
    text_2 = (patch_dir / "mod_tree" / "common/buildings/~zz_codex_test_e2.txt").read_text(
        encoding="utf-8"
    )
    assert "@base = 100" in text_1
    assert "building_a" in text_1
    assert "@base = 200" in text_2
    assert "building_b" in text_2

    # N7: if an explicit entry already targets the default split name (~zz_codex_test_e2.txt),
    # the split picks a unique suffix (~zz_codex_test_e2_2.txt) instead of overwriting it.
    entry_explicit = PatchEntry(
        entry_id="e3",
        tier="object",
        category="common/buildings",
        key="building_c",
        rule="LIOS",
        target_filename="~zz_codex_test_e2.txt",
        local_vars={"@base": "300"},
        content="building_c = {\n\tcost = @base\n}",
    )
    files_n7 = materialize_patch_tree(patch_dir, "test-patch", [entry_1, entry_2, entry_explicit])
    assert files_n7 == [
        "common/buildings/~zz_codex_test.txt",
        "common/buildings/~zz_codex_test_e2.txt",
        "common/buildings/~zz_codex_test_e2_2.txt",
    ]
    assert "building_c" in (patch_dir / "mod_tree" / "common/buildings/~zz_codex_test_e2.txt").read_text(encoding="utf-8")
    assert "building_b" in (patch_dir / "mod_tree" / "common/buildings/~zz_codex_test_e2_2.txt").read_text(encoding="utf-8")


def test_defines_events_loca_and_stale_cleanup(tmp_path: Path) -> None:
    patch_dir = tmp_path / "test-patch"
    patch_dir.mkdir()

    defines_entry_1 = PatchEntry(
        entry_id="d1",
        tier="object",
        category="common/defines",
        key="NGameplay.ETHOS_MAX_POINTS",
        rule="FIOS",
        target_filename="!00_codex_test.txt",
        content="ETHOS_MAX_POINTS = 5",
    )
    defines_entry_2 = PatchEntry(
        entry_id="d2",
        tier="object",
        category="common/defines",
        key="NGameplay.CIVIC_MAX_POINTS",
        rule="FIOS",
        target_filename="!00_codex_test.txt",
        content="3",
    )
    event_entry_1 = PatchEntry(
        entry_id="ev1",
        tier="object",
        category="events",
        key="alpha.1",
        rule="LIOS",
        target_filename="~zz_codex_test.txt",
        content="namespace = alpha\ncountry_event = {\n\tid = alpha.1\n}",
    )
    event_entry_2 = PatchEntry(
        entry_id="ev2",
        tier="object",
        category="events",
        key="beta.1",
        rule="LIOS",
        target_filename="~zz_codex_test.txt",
        content="country_event = {\n\tid = beta.1\n}",
    )
    loca_entry = PatchEntry(
        entry_id="l1",
        tier="object",
        category="localisation",
        key="MY_KEY",
        rule="LOCA_REPLACE",
        target_filename="~zz_codex_test_l_english.yml",
        content='l_english:\nMY_KEY:0 "Hello World"',
    )

    files = materialize_patch_tree(
        patch_dir,
        "test-patch",
        [defines_entry_1, defines_entry_2, event_entry_1, event_entry_2, loca_entry],
    )
    assert files == [
        "common/defines/!00_codex_test.txt",
        "events/~zz_codex_test.txt",
        "localisation/replace/~zz_codex_test_l_english.yml",
    ]

    defines_text = (patch_dir / "mod_tree" / "common/defines/!00_codex_test.txt").read_text(
        encoding="utf-8"
    )
    assert "NGameplay = {" in defines_text
    assert "\tETHOS_MAX_POINTS = 5" in defines_text
    assert "\tCIVIC_MAX_POINTS = 3" in defines_text

    events_text = (patch_dir / "mod_tree" / "events/~zz_codex_test.txt").read_text(
        encoding="utf-8"
    )
    assert events_text.count("namespace = alpha") == 1
    assert events_text.count("namespace = beta") == 1
    assert events_text.index("namespace = alpha") < events_text.index("id = alpha.1")
    assert events_text.index("namespace = beta") < events_text.index("id = beta.1")

    loca_bytes = (
        patch_dir / "mod_tree" / "localisation/replace/~zz_codex_test_l_english.yml"
    ).read_bytes()
    assert loca_bytes.startswith(b"\xef\xbb\xbf")
    loca_text = loca_bytes.decode("utf-8-sig")
    assert loca_text.count("l_english:") == 1
    assert '\n MY_KEY:0 "Hello World"' in loca_text

    # Re-materializing without the loca entry removes the stale file from mod_tree/
    files_after = materialize_patch_tree(patch_dir, "test-patch", [defines_entry_1])
    assert files_after == ["common/defines/!00_codex_test.txt"]
    assert not (
        patch_dir / "mod_tree" / "localisation/replace/~zz_codex_test_l_english.yml"
    ).exists()
    assert not (patch_dir / "mod_tree" / "events/~zz_codex_test.txt").exists()


def test_binary_entry_verbatim_copy(tmp_path: Path) -> None:
    patch_dir = tmp_path / "gfx-patch"
    blobs_dir = patch_dir / "blobs"
    blobs_dir.mkdir(parents=True)

    raw_dds = b"DDS |\x00\x00\x00\xff\xfe\x80\x81\x00binary-payload"
    (blobs_dir / "bin1.bin").write_bytes(raw_dds)

    binary_entry = PatchEntry(
        entry_id="bin1",
        tier="file",
        category="gfx/interface",
        key="gfx/interface/icon.dds",
        rule="LOAD_ORDER",
        source_relpath="gfx/interface/icon.dds",
        target_filename="gfx/interface/icon.dds",
        content_kind="binary",
        blob_path="blobs/bin1.bin",
    )

    files = materialize_patch_tree(patch_dir, "gfx-patch", [binary_entry])
    assert files == ["gfx/interface/icon.dds"]
    out_bytes = (patch_dir / "mod_tree" / "gfx/interface/icon.dds").read_bytes()
    assert out_bytes == raw_dds


def test_path_traversal_rejected_in_target_filename_and_blob(tmp_path: Path) -> None:
    patch_dir = tmp_path / "evil-patch"
    patch_dir.mkdir()
    outside_secret = tmp_path / "secret.bin"
    outside_secret.write_bytes(b"SECRET")

    # LOAD_ORDER target filename traversal in choose_target_filename
    for bad_rel in ("../outside.txt", "C:/evil.txt", "/abs/path.txt", "a\\..\\b.txt"):
        with pytest.raises((FilenameSelectionError, ValueError)):
            choose_target_filename(
                rule="LOAD_ORDER",
                category="common/buildings",
                slug="evil",
                existing_basenames=[],
                source_relpath=bad_rel,
            )

    # Traversal in target_filename for Tier 1, LOCA_REPLACE, and Windows drive prefix
    bad_entries = [
        PatchEntry(
            entry_id="t1",
            tier="file",
            category="common/buildings",
            key="outside",
            rule="LOAD_ORDER",
            target_filename="../outside.txt",
            content="evil = 1",
        ),
        PatchEntry(
            entry_id="t2",
            tier="object",
            category="localisation",
            key="EVIL",
            rule="LOCA_REPLACE",
            target_filename="localisation/replace/../../outside.yml",
            content='EVIL:0 "nope"',
        ),
        PatchEntry(
            entry_id="t3",
            tier="file",
            category="common/buildings",
            key="drive",
            rule="LOAD_ORDER",
            target_filename="C:/evil.txt",
            content="evil = 1",
        ),
        PatchEntry(
            entry_id="t4",
            tier="file",
            category="gfx/interface",
            key="gfx/interface/secret.bin",
            rule="LOAD_ORDER",
            target_filename="gfx/interface/secret.bin",
            content_kind="binary",
            blob_path="../../secret.bin",
        ),
    ]

    for bad_entry in bad_entries:
        with pytest.raises((FilenameSelectionError, ValueError)):
            materialize_patch_tree(patch_dir, "evil-patch", [bad_entry])

    assert not (tmp_path / "outside.txt").exists()
    assert not (patch_dir / "outside.txt").exists()
    assert not (patch_dir / "outside.yml").exists()
    assert not (patch_dir / "mod_tree" / "gfx/interface/secret.bin").exists()


def test_c2_filename_escalation_cap_prevents_infinite_loop() -> None:
    # '~ü.txt' has second byte > 'z', so adding '~' never outranks it
    with pytest.raises(FilenameSelectionError) as lios_exc:
        choose_target_filename(
            rule="LIOS",
            category="common/buildings",
            slug="balance",
            existing_basenames=["~ü.txt"],
            source_relpath="common/buildings/00_buildings.txt",
        )
    assert lios_exc.value.status_code == 409

    # '! foo.txt' has second byte 0x20 < '0', so adding '!' never sorts before it
    with pytest.raises(FilenameSelectionError) as fios_exc:
        choose_target_filename(
            rule="FIOS",
            category="events",
            slug="balance",
            existing_basenames=["! foo.txt"],
            source_relpath="events/00_events.txt",
        )
    assert fios_exc.value.status_code == 409


def test_m15_windows_unsafe_relpaths_and_case_collisions_rejected(tmp_path: Path) -> None:
    patch_dir = tmp_path / "win-patch"
    patch_dir.mkdir()

    unsafe_names = [
        "common/buildings/a:b.txt",
        "common/buildings/CON.txt",
        "common/buildings/lpt1.txt",
        "common/buildings/bad.txt ",
        "common/buildings/bad.txt.",
        "common/buildings/bad_dir./ok.txt",
        "common/buildings/foo*.txt",
        "common/buildings/foo?.txt",
        'common/buildings/foo"bar.txt',
        "common/buildings/foo|bar.txt",
        "common/buildings/foo<bar>.txt",
        "common/buildings/CONIN$.txt",
    ]
    for idx, bad_name in enumerate(unsafe_names):
        entry = PatchEntry(
            entry_id=f"u{idx}",
            tier="file",
            category="common/buildings",
            key=bad_name,
            rule="LOAD_ORDER",
            target_filename=bad_name,
            content="a = 1",
        )
        with pytest.raises(FilenameSelectionError) as exc:
            materialize_patch_tree(patch_dir, "win-patch", [entry])
        assert exc.value.status_code == 400

    # Case-insensitive collision (Events/a.txt vs events/a.txt) must fail without leaving partial mod_tree
    e_upper = PatchEntry(
        entry_id="c1",
        tier="file",
        category="events",
        key="Events/a.txt",
        rule="LOAD_ORDER",
        target_filename="Events/a.txt",
        content="a = 1",
    )
    e_lower = PatchEntry(
        entry_id="c2",
        tier="file",
        category="events",
        key="events/a.txt",
        rule="LOAD_ORDER",
        target_filename="events/a.txt",
        content="a = 2",
    )
    with pytest.raises(FilenameSelectionError) as col_exc:
        materialize_patch_tree(patch_dir, "win-patch", [e_upper, e_lower])
    assert col_exc.value.status_code == 409



def _file_entry(relpath: str, content: str, entry_id: str = "f1") -> PatchEntry:
    return PatchEntry(
        entry_id=entry_id,
        tier="file",
        category=relpath.rsplit("/", 1)[0],
        key=relpath,
        rule="LOAD_ORDER",
        source_relpath=relpath,
        target_filename=relpath,
        content=content,
    )


@pytest.mark.parametrize(
    ("relpath", "content", "bom"),
    [
        ("common/defines/00_x.txt", "\n# keep\nNGameplay = {\n\tA = 1\n}\nNCamera = { B = 2 }\n\n", b""),
        (
            "events/two_ns.txt",
            "namespace = alpha\nnamespace = beta\n\ncountry_event = { id = beta.1 }\ncountry_event = { id = alpha.1 }",
            b"",
        ),
        ("localisation/german/x_l_german.yml", 'l_german:\n # note\n\n KEY:0 "Hallo"\n', b"\xef\xbb\xbf"),
        ("common/buildings/00_b.txt", "\n\nb_1 = { cost = 1 }", b""),
    ],
)
def test_file_tier_text_is_written_verbatim(
    tmp_path: Path, relpath: str, content: str, bom: bytes
) -> None:
    assert materialize_patch_tree(tmp_path, "p", [_file_entry(relpath, content)]) == [relpath]
    assert (tmp_path / "mod_tree" / relpath).read_bytes() == bom + content.encode("utf-8")


def test_file_tier_path_shared_with_different_content_is_rejected(tmp_path: Path) -> None:
    rel = "common/buildings/00_b.txt"
    same = [_file_entry(rel, "b_1 = { }\n", "f1"), _file_entry(rel, "b_1 = { }\n", "f2")]
    assert materialize_patch_tree(tmp_path, "p", same) == [rel]
    assert (tmp_path / "mod_tree" / rel).read_bytes() == b"b_1 = { }\n"

    same_crlf_lf = [
        _file_entry(rel, "b_1 = {\r\n\tcost = 1\r\n}\r\n", "f1"),
        _file_entry(rel, "b_1 = {\n\tcost = 1\n}\n", "f2"),
    ]
    assert materialize_patch_tree(tmp_path, "p", same_crlf_lf) == [rel]
    assert (tmp_path / "mod_tree" / rel).read_bytes() == b"b_1 = {\n\tcost = 1\n}\n"

    obj = PatchEntry(
        entry_id="o1",
        tier="object",
        category="common/buildings",
        key="b_2",
        rule="LIOS",
        target_filename="00_b.txt",
        content="b_2 = { }",
    )
    for clash in (_file_entry(rel, "b_9 = { }\n", "f2"), obj):
        for pair in ([same[0], clash], [clash, same[0]]):
            with pytest.raises(FilenameSelectionError) as exc_info:
                materialize_patch_tree(tmp_path, "p", pair)
            assert exc_info.value.status_code == 409
            assert exc_info.value.blocking_relpath == rel


def test_rendered_text_uses_lf_for_crlf_content(tmp_path: Path) -> None:
    obj = PatchEntry(
        entry_id="o1",
        tier="object",
        category="common/buildings",
        key="b_1",
        rule="LIOS",
        target_filename="~zz_codex_p.txt",
        content="b_1 = {\r\n\tcost = 1\r\n}\r\n",
    )
    rel = "common/buildings/00_f.txt"
    materialize_patch_tree(tmp_path, "p", [obj, _file_entry(rel, "x = 1\r\ny = 2\r\n")])
    tree = tmp_path / "mod_tree"
    assert (tree / "common/buildings/~zz_codex_p.txt").read_bytes() == b"b_1 = {\n\tcost = 1\n}\n"
    assert (tree / rel).read_bytes() == b"x = 1\ny = 2\n"


@pytest.mark.parametrize("failures, ok", [(2, True), (1000, False)])
def test_moving_the_finished_tree_retries_while_windows_holds_it(
    tmp_path: Path, monkeypatch, failures: int, ok: bool
) -> None:
    real_rename, calls = Path.rename, []

    def rename(self: Path, target: Path) -> Path:
        calls.append(self)
        if len(calls) <= failures:
            raise PermissionError(13, "Access is denied")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    monkeypatch.setattr("time.sleep", lambda s: None)
    entry = _file_entry("events/a.txt", "namespace = a\n")
    if ok:
        assert materialize_patch_tree(tmp_path, "p", [entry]) == ["events/a.txt"]
        assert (tmp_path / "mod_tree" / "events" / "a.txt").is_file()
    else:
        with pytest.raises(PermissionError):
            materialize_patch_tree(tmp_path, "p", [entry])
        assert len(calls) < 20


@pytest.mark.parametrize("second_kind", ["text", "binary"])
@pytest.mark.parametrize("binary_first", [True, False])
def test_binary_entry_does_not_share_its_path(
    tmp_path: Path, second_kind: str, binary_first: bool
) -> None:
    patch_dir = tmp_path / "patch"
    (patch_dir / "blobs").mkdir(parents=True)
    (patch_dir / "blobs" / "a.bin").write_bytes(b"one")
    (patch_dir / "blobs" / "b.bin").write_bytes(b"two")

    def entry(entry_id: str, **kwargs: str) -> PatchEntry:
        return PatchEntry(
            entry_id=entry_id,
            tier="file",
            category="gfx",
            key="gfx/a.dds",
            rule="LOAD_ORDER",
            target_filename="gfx/a.dds",
            **kwargs,
        )

    first = entry("e1", content_kind="binary", blob_path="blobs/a.bin")
    same = entry("e2", content_kind="binary", blob_path="blobs/a.bin")
    if second_kind == "binary":
        other = entry("e3", content_kind="binary", blob_path="blobs/b.bin")
    else:
        other = entry("e3", content="one")
    pair = [first, other] if binary_first else [other, first]

    with pytest.raises(FilenameSelectionError) as exc:
        materialize_patch_tree(patch_dir, "p", pair)
    assert exc.value.status_code == 409
    assert materialize_patch_tree(patch_dir, "p", [first, same]) == ["gfx/a.dds"]


def test_existing_mod_tree_survives_rename_permission_error(tmp_path: Path, monkeypatch) -> None:
    patch_dir = tmp_path / "patch"
    materialize_patch_tree(patch_dir, "p", [_file_entry("common/buildings/a.txt", "old = 1\n")])
    real_rename = Path.rename

    def fail_staging_rename(self: Path, target: Path) -> Path:
        if self.name == ".mod_tree.tmp":
            raise PermissionError("locked")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", fail_staging_rename)
    monkeypatch.setattr("stellaris_codex.patch.materializer.time.sleep", lambda _s: None)

    with pytest.raises(PermissionError):
        materialize_patch_tree(patch_dir, "p", [_file_entry("common/buildings/a.txt", "new = 2\n")])

    existing = patch_dir / "mod_tree" / "common" / "buildings" / "a.txt"
    assert existing.read_text(encoding="utf-8") == "old = 1\n"
    assert not list(patch_dir.glob(".mod_tree.old.*"))


def test_materialize_cleans_stale_old_backups_and_reports_failed_restore(
    tmp_path: Path, monkeypatch
) -> None:
    patch_dir = tmp_path / "patch"
    stale = patch_dir / ".mod_tree.old.stale123"
    stale.mkdir(parents=True)
    (stale / "leftover.txt").write_text("stale", encoding="utf-8")

    materialize_patch_tree(patch_dir, "p", [_file_entry("common/buildings/a.txt", "old = 1\n")])
    assert not stale.exists()

    real_rename = Path.rename

    def fail_staging_and_restore(self: Path, target: Path) -> Path:
        if self.name == ".mod_tree.tmp" or self.name.startswith(".mod_tree.old."):
            raise PermissionError("locked")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", fail_staging_and_restore)
    monkeypatch.setattr("stellaris_codex.patch.materializer.time.sleep", lambda _s: None)

    with pytest.raises(RuntimeError, match=r"\.mod_tree\.old\."):
        materialize_patch_tree(patch_dir, "p", [_file_entry("common/buildings/a.txt", "new = 2\n")])

    backups = list(patch_dir.glob(".mod_tree.old.*"))
    assert len(backups) == 1
    assert (backups[0] / "common" / "buildings" / "a.txt").read_text(encoding="utf-8") == "old = 1\n"


def test_extract_referenced_local_vars_multiline_inline_math():
    from stellaris_codex.patch.materializer import extract_referenced_local_vars

    file_text = (
        "@unit = 25\n"
        "@unused = 999\n"
        "@cost = @[\n"
        "    100 # base\n"
        "    + @unit\n"
        "]\n"
        "building_a = {\n"
        "    cost = @cost\n"
        "}\n"
    )
    block_text = "building_a = {\n    cost = @cost\n}"
    assert extract_referenced_local_vars(file_text, block_text) == {
        "@unit": "25",
        "@cost": "@[ 100 + @unit ]",
    }


def test_extract_referenced_local_vars_unclosed_math_does_not_swallow_following():
    from stellaris_codex.patch.materializer import extract_referenced_local_vars

    file_text = (
        "@bad = @[\n"
        "    100\n"
        "building_a = {\n"
        "    cost = @ok\n"
        "}\n"
        "@ok = 50\n"
    )
    block_text = "building_a = {\n    cost = @ok\n}"
    assert extract_referenced_local_vars(file_text, block_text) == {"@ok": "50"}

    eof_text = (
        "@ok = 50\n"
        "@bad = @[\n"
        "    100\n"
    )
    assert extract_referenced_local_vars(eof_text, "cost = @ok") == {"@ok": "50"}

    next_var_text = (
        "@bad = @[ 1 + 2\n"
        "@ok = 50\n"
        "a = {\n"
        "\tc = @ok\n"
        "}\n"
    )
    assert extract_referenced_local_vars(next_var_text, "a = {\n\tc = @ok\n}") == {"@ok": "50"}

    same_line_brace_text = (
        "@bad = @[ 100 {\n"
        "}\n"
        "@ok = 50\n"
    )
    assert extract_referenced_local_vars(same_line_brace_text, "x = @bad y = @ok") == {"@ok": "50"}


def test_truncation_guards_and_file_tier_relpath(tmp_path: Path) -> None:
    # reject_blocked_object_rule raises TRUNCATION_BLOCK_REASON for rule, category, or resolved_relpath
    for rule, category, resolved_relpath in (
        ("FIOS_TRUNCATE", "common/buildings", ""),
        ("LIOS", "common/solar_system_initializers", ""),
        ("FIOS", "common/solar_system_initializers", ""),
        ("LIOS", "common", "common/solar_system_initializers/!00_new.txt"),
    ):
        with pytest.raises(FilenameSelectionError) as exc_info:
            reject_blocked_object_rule(rule, category, resolved_relpath=resolved_relpath)
        assert exc_info.value.status_code == 400
        assert exc_info.value.reason == TRUNCATION_BLOCK_REASON

    # LOAD_ORDER is rejected for object-tier on non-truncation folders
    with pytest.raises(FilenameSelectionError) as exc_load_order:
        reject_blocked_object_rule("LOAD_ORDER", "common/buildings")
    assert exc_load_order.value.status_code == 400
    assert exc_load_order.value.reason == "Rule 'LOAD_ORDER' is only valid for file-tier entries."

    # choose_target_filename preserves LOAD_ORDER (file-tier) even inside truncation folders
    assert (
        choose_target_filename(
            "LOAD_ORDER",
            "common/solar_system_initializers",
            "p",
            [],
            source_relpath="common/solar_system_initializers/~zz_restore.txt",
        )
        == "common/solar_system_initializers/~zz_restore.txt"
    )

    # materialize_patch_tree writes tier="file" custom relpath verbatim under mod_tree/
    restore_rel = "common/solar_system_initializers/~zz_codex_compat-lost-systems_1.txt"
    file_entry = PatchEntry(
        entry_id="f1",
        tier="file",
        category="common/solar_system_initializers",
        key=restore_rel,
        rule="LOAD_ORDER",
        target_filename=restore_rel,
        content="sys_lost = { class = rl_standard_stars }\n",
    )
    # Legacy tier="object" entry with stored target_filename still materializes without raising
    legacy_entry = PatchEntry(
        entry_id="leg1",
        tier="object",
        category="common/solar_system_initializers",
        key="sys_old",
        rule="FIOS",
        target_filename="!00_codex_legacy.txt",
        content="sys_old = { class = sc_black_hole }\n",
    )
    patch_dir = tmp_path / "patch"
    patch_dir.mkdir()
    generated = materialize_patch_tree(patch_dir, "p", [file_entry, legacy_entry])
    assert restore_rel in generated
    assert (patch_dir / "mod_tree" / restore_rel).read_text(encoding="utf-8") == (
        "sys_lost = { class = rl_standard_stars }\n"
    )
    assert "common/solar_system_initializers/!00_codex_legacy.txt" in generated

    # Legacy tier="object" entry with empty target_filename raises with entry_id and category
    empty_target = PatchEntry(
        entry_id="leg_empty",
        tier="object",
        category="common/solar_system_initializers",
        key="sys_empty",
        rule="FIOS",
        target_filename="",
        content="sys_empty = { class = sc_black_hole }\n",
    )
    with pytest.raises(FilenameSelectionError) as exc_empty:
        materialize_patch_tree(patch_dir, "p", [empty_target])
    assert exc_empty.value.status_code == 400
    assert "leg_empty" in exc_empty.value.reason
    assert exc_empty.value.blocking_relpath == "common/solar_system_initializers"


def test_frontend_truncation_block_reason_matches_backend_advice() -> None:
    import re

    from stellaris_codex.index.rules import TRUNCATION_ADVICE

    ts_path = Path(__file__).resolve().parent.parent / "web" / "src" / "utils" / "patchRules.ts"
    text = ts_path.read_text(encoding="utf-8")
    match = re.search(
        r"export const TRUNCATION_BLOCK_REASON\s*=\s*(.*?);",
        text,
        re.DOTALL,
    )
    assert match is not None, "TRUNCATION_BLOCK_REASON not found in patchRules.ts"
    parts = re.findall(r'"([^"]*)"', match.group(1))
    assert "".join(parts) == TRUNCATION_ADVICE
