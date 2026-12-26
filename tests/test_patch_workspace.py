from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from stellaris_codex.patch.materializer import (
    FilenameSelectionError,
    PatchEntry,
    materialize_patch_tree,
)
from stellaris_codex.patch.workspace import (
    GitCommandError,
    GitConflictError,
    GitUnavailableError,
    PatchWorkspace,
)


def _git_status(root: Path) -> str:
    proc = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def test_workspace_auto_init_crud_and_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws_root = tmp_path / "codex_patches"
    ws = PatchWorkspace(ws_root)

    # Empty workspace before first write does not auto-init
    assert ws.list_patches() == []
    assert ws.get_history() == []
    assert not (ws_root / ".git").exists()

    # Validation checks
    with pytest.raises(ValueError):
        ws.create_patch("Bad", slug="../escape")
    with pytest.raises(ValueError):
        ws.create_patch("Bad", slug="BadSlug")
    with pytest.raises(ValueError):
        ws.get_commit_diff("not-a-sha")
    with pytest.raises(ValueError):
        ws.get_commit_diff("abc")

    # First write auto-inits git repo with main branch, local user config, and .gitignore
    created = ws.create_patch(
        name="Balance Fixes",
        slug="balance-fixes",
        description="Initial balance patch",
        supported_version="v4.5.*",
        tags=["Fixes", "Balance"],
    )
    assert created["meta"]["slug"] == "balance-fixes"
    assert (ws_root / ".git").is_dir()
    assert (ws_root / ".gitignore").read_text(encoding="utf-8").strip() == ".deploy_state.json"

    branch = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=ws_root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert branch == "main"

    user_name = subprocess.run(
        ["git", "config", "--local", "user.name"],
        cwd=ws_root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert user_name == "Codex: Stellaris"

    # Invalid entry_id rejected
    with pytest.raises(ValueError):
        ws.upsert_entry(
            "balance-fixes",
            PatchEntry(
                entry_id="../bad",
                tier="object",
                category="common/buildings",
                key="b1",
                rule="LIOS",
                content="b1 = {}",
            ),
        )

    # Upsert text entry + binary entry + update meta + resolve_patched_conflicts
    text_entry = PatchEntry(
        entry_id="9f8e7d6c5b4a3210",
        tier="object",
        category="common/buildings",
        key="building_lab",
        rule="LIOS",
        conflict_id="9f8e7d6c5b4a3210",
        source_mod="Mod A",
        source_relpath="common/buildings/00_buildings.txt",
        target_filename="~zz_codex_balance-fixes.txt",
        content_kind="text",
        content="building_lab = {\n\tcost = 100\n}\n",
    )
    ws.upsert_entry("balance-fixes", text_entry)

    dds_bytes = b"DDS \x00\x01\xff\xfe"
    bin_entry = PatchEntry(
        entry_id="bin_dds_1",
        tier="file",
        category="gfx",
        key="gfx/interface/icon.dds",
        rule="LOAD_ORDER",
        conflict_id="c_bin_1",
        source_mod="Mod B",
        source_relpath="gfx/interface/icon.dds",
        target_filename="gfx/interface/icon.dds",
        content_kind="binary",
    )
    ws.upsert_entry("balance-fixes", bin_entry, blob_bytes=dds_bytes)

    ws.update_patch_meta("balance-fixes", description="Updated description")
    detail = ws.get_patch("balance-fixes")
    assert detail["meta"]["description"] == "Updated description"
    assert len(detail["entries"]) == 2
    assert "common/buildings/~zz_codex_balance-fixes.txt" in detail["files"]
    assert "gfx/interface/icon.dds" in detail["files"]
    assert (ws_root / "balance-fixes" / "mod_tree" / "gfx/interface/icon.dds").read_bytes() == dds_bytes

    patched_map = ws.resolve_patched_conflicts()
    assert patched_map["9f8e7d6c5b4a3210"][0]["slug"] == "balance-fixes"
    assert patched_map["9f8e7d6c5b4a3210"][0]["deployed"] is False

    # Delete entry and verify materialized file is cleaned up
    ws.delete_entry("balance-fixes", "bin_dds_1")
    detail_after = ws.get_patch("balance-fixes")
    assert "gfx/interface/icon.dds" not in detail_after["files"]
    assert not (ws_root / "balance-fixes" / "blobs" / "bin_dds_1.bin").exists()

    # History & diff
    history = ws.get_history(slug="balance-fixes", limit=10)
    assert len(history) >= 4
    diff_text = ws.get_commit_diff(history[0]["sha"])
    assert "bin_dds_1" in diff_text

    # Delete patch
    ws.delete_patch("balance-fixes")
    assert ws.list_patches() == []
    assert _git_status(ws_root) == ""

    # Missing git binary raises GitUnavailableError
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    with pytest.raises(GitUnavailableError):
        ws.create_patch("No Git", slug="no-git")


def test_deploy_state_isolation_revert_and_scoped_restore(tmp_path: Path) -> None:
    ws_root = tmp_path / "codex_patches"
    ws = PatchWorkspace(ws_root)

    ws.create_patch("Patch A", slug="patch-a")
    ws.upsert_entry(
        "patch-a",
        PatchEntry(
            entry_id="entry_a1",
            tier="object",
            category="common/buildings",
            key="b_a",
            rule="LIOS",
            conflict_id="conf_a1",
            source_relpath="common/buildings/00_a.txt",
            target_filename="~zz_codex_patch-a.txt",
            content="b_a = { cost = 1 }\n",
        ),
    )
    sha_a1 = ws.get_patch_latest_sha("patch-a")
    assert sha_a1 is not None

    ws.create_patch("Patch B", slug="patch-b")
    ws.upsert_entry(
        "patch-b",
        PatchEntry(
            entry_id="entry_b1",
            tier="object",
            category="common/buildings",
            key="b_b",
            rule="LIOS",
            conflict_id="conf_b1",
            source_relpath="common/buildings/00_b.txt",
            target_filename="~zz_codex_patch-b.txt",
            content="b_b = { cost = 2 }\n",
        ),
    )
    sha_b1 = ws.get_patch_latest_sha("patch-b")
    assert sha_b1 is not None

    # Deploy both, then edit patch-a only -> patch-b stays needs_deploy=False
    ws.set_deploy_state("patch-a", sha_a1)
    ws.set_deploy_state("patch-b", sha_b1)
    assert _git_status(ws_root) == ""

    patches = {p["slug"]: p for p in ws.list_patches()}
    assert patches["patch-a"]["needs_deploy"] is False
    assert patches["patch-b"]["needs_deploy"] is False

    # Edit patch-a -> patch-a needs_deploy=True, patch-b remains needs_deploy=False
    ws.upsert_entry(
        "patch-a",
        PatchEntry(
            entry_id="entry_a1",
            tier="object",
            category="common/buildings",
            key="b_a",
            rule="LIOS",
            conflict_id="conf_a1",
            source_relpath="common/buildings/00_a.txt",
            target_filename="~zz_codex_patch-a.txt",
            content="b_a = { cost = 999 }\n",
        ),
    )
    patches = {p["slug"]: p for p in ws.list_patches()}
    assert patches["patch-a"]["needs_deploy"] is True
    assert patches["patch-b"]["needs_deploy"] is False

    # Revert the edit commit on patch-a cleanly (deploy_state.json does not dirty git)
    sha_a2 = ws.get_patch_latest_sha("patch-a")
    assert sha_a2 is not None and sha_a2 != sha_a1
    revert_res = ws.revert_or_restore(sha_a2, mode="revert")
    assert revert_res["mode"] == "revert"
    assert _git_status(ws_root) == ""
    assert "cost = 1" in (ws_root / "patch-a" / "mod_tree" / "common/buildings/~zz_codex_patch-a.txt").read_text(
        encoding="utf-8"
    )

    # Create patch-c AFTER sha_a1, then do scoped restore of patch-a to sha_a1
    ws.create_patch("Patch C", slug="patch-c")
    ws.upsert_entry(
        "patch-a",
        PatchEntry(
            entry_id="entry_a2",
            tier="object",
            category="common/buildings",
            key="b_a2",
            rule="LIOS",
            source_relpath="common/buildings/00_a.txt",
            target_filename="~zz_codex_patch-a.txt",
            content="b_a2 = { cost = 50 }\n",
        ),
    )
    restore_scoped = ws.revert_or_restore(sha_a1, mode="restore", slug="patch-a")
    assert restore_scoped["mode"] == "restore"
    assert restore_scoped["slug"] == "patch-a"
    assert _git_status(ws_root) == ""

    # patch-b and patch-c created after sha_a1 MUST still exist!
    slugs_after_scoped = {p["slug"] for p in ws.list_patches()}
    assert slugs_after_scoped == {"patch-a", "patch-b", "patch-c"}
    assert "b_a2" not in (ws_root / "patch-a" / "mod_tree" / "common/buildings/~zz_codex_patch-a.txt").read_text(
        encoding="utf-8"
    )

    # Revert conflict test: reverting sha_a1 (which created entry_a1) when entry_a1 was modified or
    # reverting a commit whose lines were overwritten raises GitConflictError and aborts cleanly
    ws.upsert_entry(
        "patch-a",
        PatchEntry(
            entry_id="entry_a1",
            tier="object",
            category="common/buildings",
            key="b_a",
            rule="LIOS",
            source_relpath="common/buildings/00_a.txt",
            target_filename="~zz_codex_patch-a.txt",
            content="b_a = { cost = 777 }\n",
        ),
    )
    sha_conflict_base = ws.get_patch_latest_sha("patch-a")
    assert sha_conflict_base is not None
    ws.upsert_entry(
        "patch-a",
        PatchEntry(
            entry_id="entry_a1",
            tier="object",
            category="common/buildings",
            key="b_a",
            rule="LIOS",
            source_relpath="common/buildings/00_a.txt",
            target_filename="~zz_codex_patch-a.txt",
            content="b_a = { cost = 888 }\n",
        ),
    )
    with pytest.raises(GitConflictError):
        ws.revert_or_restore(sha_conflict_base, mode="revert")
    assert _git_status(ws_root) == ""

    # Whole-repo restore to sha_a1 removes patch-b and patch-c while preserving .deploy_state.json
    restore_full = ws.revert_or_restore(sha_a1, mode="restore", slug=None)
    assert restore_full["mode"] == "restore"
    assert restore_full["slug"] is None
    assert {p["slug"] for p in ws.list_patches()} == {"patch-a"}
    assert not (ws_root / "patch-b").exists()
    assert not (ws_root / "patch-c").exists()
    assert (ws_root / ".deploy_state.json").is_file()
    assert ws.get_deploy_state()["patch-a"]["last_deployed_sha"] == sha_a1
    assert _git_status(ws_root) == ""


def test_upsert_entries_batch_single_commit(tmp_path: Path) -> None:
    ws_root = tmp_path / "codex_patches"
    ws = PatchWorkspace(ws_root)
    ws.create_patch(name="Batch Patch", slug="batch-patch")
    history_before = ws.get_history("batch-patch")

    e1 = PatchEntry(
        entry_id="1111111111111111",
        tier="object",
        category="common/technology",
        key="tech_alpha",
        rule="LIOS",
        source_relpath="common/technology/00_phys.txt",
        target_filename="~zz_codex_batch-patch.txt",
        content="tech_alpha = { tier = 2 }\n",
    )
    e2 = PatchEntry(
        entry_id="2222222222222222",
        tier="object",
        category="common/technology",
        key="tech_beta",
        rule="LIOS",
        source_relpath="common/technology/00_phys.txt",
        target_filename="~zz_codex_batch-patch.txt",
        content="tech_beta = { tier = 3 }\n",
    )

    saved = ws.upsert_entries_batch(
        "batch-patch",
        [e1, e2],
        commit_message="patch(batch-patch): apply tech whiteboard layout (2 techs)",
    )
    assert len(saved) == 2
    assert [s.entry_id for s in saved] == ["1111111111111111", "2222222222222222"]
    assert _git_status(ws_root) == ""

    history_after = ws.get_history("batch-patch")
    assert len(history_after) == len(history_before) + 1
    assert history_after[0]["message"] == "patch(batch-patch): apply tech whiteboard layout (2 techs)"

    loaded = ws.get_patch("batch-patch")["entries"]
    assert {e["entry_id"] for e in loaded} == {"1111111111111111", "2222222222222222"}
    mat_text = (ws_root / "batch-patch" / "mod_tree" / "common/technology/~zz_codex_batch-patch.txt").read_text(
        encoding="utf-8"
    )
    assert "tech_alpha = { tier = 2 }" in mat_text
    assert "tech_beta = { tier = 3 }" in mat_text

    # Empty batch is a safe no-op with no extra commit
    empty_res = ws.upsert_entries_batch("batch-patch", [])
    assert empty_res == []
    assert len(ws.get_history("batch-patch")) == len(history_after)


def test_c5_bad_entry_rejected_before_write_and_preserves_mod_tree(tmp_path: Path) -> None:
    ws_root = tmp_path / "codex_patches"
    ws = PatchWorkspace(ws_root)
    ws.create_patch(name="Atomic Test", slug="atomic-test")

    good_entry = PatchEntry(
        entry_id="good111111111111",
        tier="object",
        category="common/buildings",
        key="b_ok",
        rule="LIOS",
        target_filename="~zz_codex_atomic-test.txt",
        content="b_ok = { cost = 10 }\n",
    )
    ws.upsert_entry("atomic-test", good_entry)
    mod_file = ws_root / "atomic-test" / "mod_tree" / "common/buildings/~zz_codex_atomic-test.txt"
    assert mod_file.is_file()

    bad_entry = PatchEntry(
        entry_id="bad2222222222222",
        tier="file",
        category="common/buildings",
        key="evil",
        rule="LOAD_ORDER",
        target_filename="../evil.txt",
        content="evil = 1\n",
    )
    with pytest.raises(Exception):
        ws.upsert_entry("atomic-test", bad_entry)

    # Bad entry was not written to entries/, mod_tree/ still intact, and subsequent valid writes succeed
    assert not (ws_root / "atomic-test" / "entries" / "bad2222222222222.json").exists()
    assert mod_file.is_file()

    good_entry_2 = PatchEntry(
        entry_id="good333333333333",
        tier="object",
        category="common/buildings",
        key="b_ok2",
        rule="LIOS",
        target_filename="~zz_codex_atomic-test.txt",
        content="b_ok2 = { cost = 20 }\n",
    )
    ws.upsert_entry("atomic-test", good_entry_2)
    assert "b_ok2" in mod_file.read_text(encoding="utf-8")


def test_h3_run_git_disables_gpg_signing_and_hooks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = PatchWorkspace(tmp_path / "codex_patches")
    recorded_cmds: list[list[str]] = []
    real_run = subprocess.run

    def _spy_run(cmd, *args, **kwargs):
        recorded_cmds.append(list(cmd))
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", _spy_run)
    ws.create_patch(name="Git Isolation", slug="git-iso")

    assert recorded_cmds
    for cmd in recorded_cmds:
        assert "-c" in cmd
        assert "commit.gpgsign=false" in cmd
        assert "core.hooksPath=" in cmd


def test_corrupt_entry_json_skipped_in_list_and_get_patch(tmp_path: Path) -> None:
    ws_root = tmp_path / "codex_patches"
    ws = PatchWorkspace(ws_root)
    ws.create_patch(name="Resilient", slug="resilient")
    ws.upsert_entry(
        "resilient",
        PatchEntry(
            entry_id="valid11111111111",
            tier="object",
            category="common/buildings",
            key="b_valid",
            rule="LIOS",
            target_filename="~zz_codex_resilient.txt",
            content="b_valid = { cost = 10 }\n",
        ),
    )
    # Write a corrupt entry JSON file alongside the valid one
    (ws_root / "resilient" / "entries" / "corrupt.json").write_text("{broken json", encoding="utf-8")

    listed = ws.list_patches()
    assert len(listed) == 1
    assert listed[0]["entry_count"] == 1
    detail = ws.get_patch("resilient")
    assert len(detail["entries"]) == 1
    assert detail["entries"][0]["entry_id"] == "valid11111111111"


def test_p2_3_case_collision_rolls_back_entry_write_and_allows_next_edit(tmp_path: Path) -> None:
    from stellaris_codex.patch.materializer import FilenameSelectionError

    ws_root = tmp_path / "codex_patches"
    ws = PatchWorkspace(ws_root)
    ws.create_patch(name="Rollback", slug="rollback")

    ws.upsert_entry(
        "rollback",
        PatchEntry(
            entry_id="e_lower",
            tier="file",
            category="common/buildings",
            key="common/buildings/foo.txt",
            rule="LOAD_ORDER",
            target_filename="common/buildings/foo.txt",
            content="a = 1\n",
        ),
    )

    with pytest.raises(FilenameSelectionError):
        ws.upsert_entry(
            "rollback",
            PatchEntry(
                entry_id="e_upper",
                tier="file",
                category="common/buildings",
                key="common/buildings/FOO.txt",
                rule="LOAD_ORDER",
                target_filename="common/buildings/FOO.txt",
                content="a = 2\n",
            ),
        )

    # Failed materialization must roll back e_upper.json so subsequent valid writes succeed
    assert not (ws_root / "rollback" / "entries" / "e_upper.json").exists()
    assert [e["entry_id"] for e in ws.get_patch("rollback")["entries"]] == ["e_lower"]

    ws.upsert_entry(
        "rollback",
        PatchEntry(
            entry_id="e_other",
            tier="file",
            category="common/buildings",
            key="common/buildings/bar.txt",
            rule="LOAD_ORDER",
            target_filename="common/buildings/bar.txt",
            content="b = 3\n",
        ),
    )
    assert {e["entry_id"] for e in ws.get_patch("rollback")["entries"]} == {"e_lower", "e_other"}


def test_n6_corrupt_entry_blocks_rebuild_without_dropping_existing_mod_tree(tmp_path: Path) -> None:
    ws_root = tmp_path / "codex_patches"
    ws = PatchWorkspace(ws_root)
    ws.create_patch(name="Strict", slug="strict")

    ws.upsert_entry(
        "strict",
        PatchEntry(
            entry_id="e1",
            tier="file",
            category="common/buildings",
            key="common/buildings/a.txt",
            rule="LOAD_ORDER",
            target_filename="common/buildings/a.txt",
            content="a = 1\n",
        ),
    )
    sha_before = ws.get_patch_latest_sha("strict")
    e1_json = ws_root / "strict" / "entries" / "e1.json"
    e1_json.write_text("{corrupt json", encoding="utf-8")

    # Read-only listing stays resilient, but mutating rebuilds refuse and roll back
    assert ws.list_patches()[0]["slug"] == "strict"
    with pytest.raises(ValueError, match="e1.json"):
        ws.upsert_entry(
            "strict",
            PatchEntry(
                entry_id="e2",
                tier="file",
                category="common/buildings",
                key="common/buildings/b.txt",
                rule="LOAD_ORDER",
                target_filename="common/buildings/b.txt",
                content="b = 2\n",
            ),
        )

    assert not (ws_root / "strict" / "entries" / "e2.json").exists()
    assert (ws_root / "strict" / "mod_tree" / "common/buildings/a.txt").is_file()
    assert ws.get_patch_latest_sha("strict") == sha_before

    # Deleting the corrupt entry itself succeeds and cleans up cleanly
    ws.delete_entry("strict", "e1")
    assert not e1_json.exists()
    assert ws.get_patch("strict")["files"] == []







def _file_entry(entry_id: str, name: str) -> PatchEntry:
    return PatchEntry(
        entry_id=entry_id,
        tier="file",
        category="common/buildings",
        key=f"common/buildings/{name}",
        rule="LOAD_ORDER",
        target_filename=f"common/buildings/{name}",
        content=f"{entry_id} = 1\n",
    )


def test_r2_two_corrupt_entries_can_each_be_deleted(tmp_path: Path) -> None:
    """R2: two corrupt entries must not block each other's deletion (previously a deadlock)."""
    ws_root = tmp_path / "codex_patches"
    ws = PatchWorkspace(ws_root)
    ws.create_patch(name="Two", slug="two")
    for eid in ("e1", "e2", "e3"):
        ws.upsert_entry("two", _file_entry(eid, f"{eid}.txt"))
    entries_dir = ws_root / "two" / "entries"
    (entries_dir / "e1.json").write_text("{bad", encoding="utf-8")
    (entries_dir / "e2.json").write_text("[]", encoding="utf-8")

    # Listing reports both corrupt files instead of hiding them
    listed = ws.list_patches()[0]
    assert listed["entry_count"] == 1
    assert listed["corrupt_entries"] == ["e1.json", "e2.json"]
    assert ws.get_patch("two")["corrupt_entries"] == ["e1.json", "e2.json"]

    # Deleting the first succeeds even though e2 is still corrupt; mod_tree is left untouched meanwhile
    assert ws.delete_entry("two", "e1") == "e1"
    assert not (entries_dir / "e1.json").exists()
    assert (ws_root / "two" / "mod_tree" / "common/buildings/e1.txt").is_file()

    # Deleting the last corrupt entry triggers a normal strict rebuild
    ws.delete_entry("two", "e2")
    assert ws.get_patch("two")["corrupt_entries"] == []
    assert ws.get_patch("two")["files"] == ["common/buildings/e3.txt"]
    assert _git_status(ws_root) == ""


def test_r2_corrupt_entry_with_non_id_filename_can_be_deleted(tmp_path: Path) -> None:
    """R2: a corrupt file like 'Copy of e1.json' is deletable by its stem, but only if it is corrupt."""
    ws_root = tmp_path / "codex_patches"
    ws = PatchWorkspace(ws_root)
    ws.create_patch(name="Odd", slug="odd")
    ws.upsert_entry("odd", _file_entry("e1", "a.txt"))
    odd = ws_root / "odd" / "entries" / "Copy of e1.json"
    odd.write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError, match="Copy of e1.json"):
        ws.upsert_entry("odd", _file_entry("e2", "b.txt"))

    assert ws.delete_entry("odd", "Copy of e1") == "Copy of e1"
    assert not odd.exists()
    ws.upsert_entry("odd", _file_entry("e2", "b.txt"))
    assert ws.get_patch("odd")["files"] == ["common/buildings/a.txt", "common/buildings/b.txt"]

    # Non-ID names that are not corrupt entry files, or that try to escape the folder, stay rejected
    for bad in ("../patch", "..\\patch", ".hidden", "Not There", ""):
        with pytest.raises(ValueError, match="Invalid entry_id"):
            ws.delete_entry("odd", bad)


def _two_patches(tmp_path: Path) -> tuple[PatchWorkspace, str]:
    ws = PatchWorkspace(tmp_path / "codex_patches")
    ws.create_patch("Patch A", slug="patch-a")
    first = ws.get_patch_latest_sha("patch-a")
    assert first is not None
    ws.upsert_entry(
        "patch-a",
        PatchEntry(
            entry_id="entry_a1",
            tier="object",
            category="common/buildings",
            key="b_a",
            rule="LIOS",
            target_filename="~zz_codex_patch-a.txt",
            content="b_a = { cost = 1 }\n",
        ),
    )
    ws.create_patch("Patch B", slug="patch-b")
    return ws, first


def test_failed_scoped_restore_leaves_the_patch_as_it_was(tmp_path: Path, monkeypatch) -> None:
    ws, first = _two_patches(tmp_path)
    before = ws.get_patch("patch-a")
    run_git = ws._run_git

    def failing(args: list[str], **kwargs):
        if args[:2] == ["checkout", first]:
            raise GitCommandError("simulated checkout failure")
        return run_git(args, **kwargs)

    monkeypatch.setattr(ws, "_run_git", failing)
    with pytest.raises(GitCommandError, match="simulated checkout failure"):
        ws.revert_or_restore(first, mode="restore", slug="patch-a")
    assert _git_status(ws.root) == ""
    assert ws.get_patch("patch-a") == before


@pytest.mark.parametrize("scope", ["patch-a", None])
def test_failed_commit_during_restore_leaves_no_extra_files(
    tmp_path: Path, monkeypatch, scope: str | None
) -> None:
    ws, _first = _two_patches(tmp_path)
    with_entry = ws.get_patch_latest_sha("patch-a")
    assert with_entry
    ws.delete_entry("patch-a", ws.get_patch("patch-a")["entries"][0]["entry_id"])
    before = ws.get_patch("patch-a")

    def failing(_message: str) -> None:
        raise GitCommandError("simulated commit failure")

    monkeypatch.setattr(ws, "_commit_if_staged", failing)
    with pytest.raises(GitCommandError, match="simulated commit failure"):
        ws.revert_or_restore(with_entry, mode="restore", slug=scope)
    assert _git_status(ws.root) == ""
    assert ws.get_patch("patch-a") == before


def test_revert_with_a_slug_accepts_non_ascii_file_names(tmp_path: Path) -> None:
    ws, _first = _two_patches(tmp_path)
    ws.upsert_entry("patch-b", _file_entry("e1", "\u00fcnit.txt"))
    sha = ws.get_patch_latest_sha("patch-b")
    assert sha
    ws.revert_or_restore(sha, mode="revert", slug="patch-b")
    assert ws.get_patch("patch-b")["entries"] == []


def test_entries_sharing_one_path_can_be_deleted_one_by_one(tmp_path: Path) -> None:
    """Older versions could save several full-file entries for the same path."""
    ws, _first = _two_patches(tmp_path)
    ws.upsert_entry("patch-b", _file_entry("e1", "a.txt"))
    entries_dir = ws.root / "patch-b" / "entries"
    first = json.loads((entries_dir / "e1.json").read_text(encoding="utf-8"))
    for eid in ("e2", "e3"):
        (entries_dir / f"{eid}.json").write_text(
            json.dumps({**first, "entry_id": eid, "content": f"{eid} = {{}}\n"}), encoding="utf-8"
        )

    ws.delete_entry("patch-b", "e1")
    assert not (entries_dir / "e1.json").exists()
    with pytest.raises(FilenameSelectionError):  # what a deploy runs into
        materialize_patch_tree(ws.root / "patch-b", "patch-b", ws._load_entries("patch-b", strict=True))
    ws.delete_entry("patch-b", "e2")
    written = ws.root / "patch-b" / "mod_tree" / "common" / "buildings" / "a.txt"
    assert written.read_text(encoding="utf-8") == "e3 = {}\n"
    assert _git_status(ws.root) == ""


def test_revert_with_a_slug_refuses_a_commit_that_touches_other_patches(tmp_path: Path) -> None:
    ws, first = _two_patches(tmp_path)
    ws.revert_or_restore(first, mode="restore")  # one commit that spans both patches
    spanning = ws._run_git(["rev-parse", "HEAD"]).stdout.strip()
    with pytest.raises(ValueError, match="other patches"):
        ws.revert_or_restore(spanning, mode="revert", slug="patch-a")
    assert ws._run_git(["rev-parse", "HEAD"]).stdout.strip() == spanning
    ws.revert_or_restore(spanning, mode="revert")

    edit = ws.get_patch_latest_sha("patch-b")
    ws.create_patch("Patch C", slug="patch-c")
    own = ws.get_patch_latest_sha("patch-c")
    assert edit and own
    assert ws.revert_or_restore(own, mode="revert", slug="patch-c")["mode"] == "revert"


def test_git_failure_raises_a_git_command_error(tmp_path: Path) -> None:
    ws, _first = _two_patches(tmp_path)
    with pytest.raises(GitCommandError, match="not-a-ref"):
        ws._run_git(["checkout", "not-a-ref"])


@pytest.mark.parametrize("value", ["abc", None, ["x"]])
def test_non_object_deploy_state_counts_as_not_deployed(tmp_path: Path, value: object) -> None:
    ws, _first = _two_patches(tmp_path)
    ws._deploy_state_path.write_text(json.dumps({"patch-a": value}), encoding="utf-8")
    assert ws.get_patch("patch-a")["deployed"] is False
    assert [p["deployed"] for p in ws.list_patches()] == [False, False]
