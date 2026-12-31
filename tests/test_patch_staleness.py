"""Unit tests for patch source tracking and server-free staleness checks."""

from __future__ import annotations

import ast
from pathlib import Path

from stellaris_codex.index.cache import build_or_load_layer_manifest
from stellaris_codex.index.resolver import VfsLayerInput, resolve_world_index
from stellaris_codex.model.types import ProvenanceEntry
from stellaris_codex.patch.materializer import PatchEntry
from stellaris_codex.patch.source_tracking import (
    is_codex_patch_registry_id,
    object_hash_in_layer,
    pick_source_provenance,
    sha256_bytes,
)
from stellaris_codex.patch.staleness import check_entry_staleness, precedence_class

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_layer(
    tmp_path: Path,
    name: str,
    idx: int,
    files: dict[str, str | bytes],
    *,
    registry_id: str | None = None,
    force_rebuild: bool = False,
) -> VfsLayerInput:
    root = tmp_path / name
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")
    manifest, warns = build_or_load_layer_manifest(
        tmp_path / ".cache",
        f"layer_{name}",
        root,
        None,
        force_rebuild=force_rebuild,
    )
    assert warns == []
    return VfsLayerInput(
        layer_index=idx,
        registry_id=registry_id if registry_id is not None else name,
        mod_name=name,
        root_path=root,
        archive_path=None,
        replace_paths=(),
        manifest=manifest,
    )


def _entry(**overrides) -> PatchEntry:
    defaults = dict(
        entry_id="a" * 16,
        tier="object",
        category="common/buildings",
        key="b_lab",
        rule="LIOS",
        source_mod="ModA",
        source_relpath="common/buildings/00_b.txt",
        source_registry_id="mod/ugc_1.mod",
        source_hash="deadbeef",
    )
    defaults.update(overrides)
    return PatchEntry(**defaults)


def test_patch_entry_defaults_for_source_fields():
    entry = PatchEntry(
        entry_id="a" * 16,
        tier="object",
        category="common/buildings",
        key="k",
        rule="LIOS",
    )
    assert entry.source_registry_id == ""
    assert entry.source_hash == ""


def test_precedence_classes():
    assert precedence_class("FIOS") == "first"
    assert precedence_class("LIOS") == "last"
    assert precedence_class("UNKNOWN_DEFAULT") == "last"
    assert precedence_class("DUPL") == "blocked"
    assert precedence_class("MERGE") == "blocked"
    assert precedence_class("REPLACE_PATH") == "blocked"
    assert precedence_class("FIOS_TRUNCATE") == "blocked"
    assert precedence_class("LOCA_REPLACE") is None
    assert precedence_class("LOCA_ORDINARY") is None
    assert precedence_class("FILE_ONLY") is None
    assert precedence_class("SOMETHING_ELSE") is None


def test_rule_changed_legacy_entry_and_blocked(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "vanilla", 0, {"common/buildings/00_b.txt": "b_x = { }\n"})
    idx = resolve_world_index([vanilla], compat_version="4.6")

    legacy = PatchEntry(
        entry_id="a" * 16,
        tier="object",
        category="common/event_chains",
        key="my_chain",
        rule="FIOS",
        source_relpath="common/event_chains/00_x.txt",
    )
    res = check_entry_staleness(
        legacy, idx, compat_version="4.6", installed_registry_ids=set()
    )
    assert res is not None
    assert res.status == "rule_changed"
    assert res.live_rule == "LIOS"

    blocked = PatchEntry(
        entry_id="b" * 16,
        tier="object",
        category="common/start_screen_messages",
        key="part",
        rule="FIOS",
        source_relpath="common/start_screen_messages/00_ssm.txt",
    )
    res_b = check_entry_staleness(
        blocked, idx, compat_version="4.6", installed_registry_ids=set()
    )
    assert res_b is not None
    assert res_b.status == "rule_changed"
    assert res_b.live_rule == "DUPL"


def test_rule_changed_respects_compat_version(tmp_path: Path):
    vanilla = _make_layer(
        tmp_path,
        "vanilla",
        0,
        {"common/traits/00_traits.txt": "trait_test = { cost = 1 }\n"},
        registry_id="vanilla",
    )
    idx = resolve_world_index([vanilla], compat_version="4.6")
    obj_hash = object_hash_in_layer(vanilla, "common/traits/00_traits.txt", "trait_test", None)
    entry = _entry(
        category="common/traits",
        key="trait_test",
        rule="FIOS",
        source_relpath="common/traits/00_traits.txt",
        source_registry_id="vanilla",
        source_hash=obj_hash,
    )
    # In 4.5 traits are FIOS -> matches stored FIOS -> fresh
    assert (
        check_entry_staleness(
            entry, idx, compat_version="4.5", installed_registry_ids=set()
        )
        is None
    )
    # In 4.6 traits are LIOS -> rule_changed
    res = check_entry_staleness(
        entry, idx, compat_version="4.6", installed_registry_ids=set()
    )
    assert res is not None
    assert res.status == "rule_changed"
    assert res.live_rule == "LIOS"


def test_loca_replace_never_rule_changed(tmp_path: Path):
    vanilla = _make_layer(
        tmp_path,
        "vanilla",
        0,
        {"localisation/replace/x_l_english.yml": 'l_english:\n k:0 "v"\n'},
        registry_id="vanilla",
    )
    idx = resolve_world_index([vanilla], compat_version="4.6")
    entry = PatchEntry(
        entry_id="c" * 16,
        tier="object",
        category="localisation/english",
        key="k",
        rule="LOCA_REPLACE",
        source_relpath="localisation/replace/x_l_english.yml",
    )
    res = check_entry_staleness(
        entry, idx, compat_version="4.6", installed_registry_ids=set()
    )
    # Empty source fields -> unknown, NOT rule_changed
    assert res is not None
    assert res.status == "unknown"


def test_unknown_not_installed_not_in_playset_missing(tmp_path: Path):
    vanilla = _make_layer(
        tmp_path,
        "vanilla",
        0,
        {"common/buildings/00_b.txt": "b_other = { cost = 1 }\n"},
        registry_id="vanilla",
    )
    mod_a = _make_layer(
        tmp_path,
        "mod_a",
        1,
        {"common/buildings/00_b.txt": "b_other = { cost = 2 }\n"},
        registry_id="mod/ugc_1.mod",
    )
    idx = resolve_world_index([vanilla, mod_a], compat_version="4.6")

    # Custom entry (empty source fields, LIOS folder) -> unknown
    custom = _entry(source_registry_id="", source_hash="")
    res_u = check_entry_staleness(
        custom, idx, compat_version="4.6", installed_registry_ids=set()
    )
    assert res_u is not None and res_u.status == "unknown"

    # source_not_installed
    not_inst = _entry(source_registry_id="mod/ugc_999.mod", source_hash="abc")
    res_ni = check_entry_staleness(
        not_inst, idx, compat_version="4.6", installed_registry_ids={"mod/ugc_1.mod"}
    )
    assert res_ni is not None and res_ni.status == "source_not_installed"

    # source_not_in_playset (installed but not a layer)
    not_ps = _entry(source_registry_id="mod/ugc_2.mod", source_hash="abc")
    res_np = check_entry_staleness(
        not_ps,
        idx,
        compat_version="4.6",
        installed_registry_ids={"mod/ugc_1.mod", "mod/ugc_2.mod"},
    )
    assert res_np is not None and res_np.status == "source_not_in_playset"

    # source_object_missing: file gone
    file_gone = _entry(
        source_registry_id="mod/ugc_1.mod",
        source_relpath="common/buildings/missing.txt",
        source_hash="abc",
    )
    res_fg = check_entry_staleness(
        file_gone, idx, compat_version="4.6", installed_registry_ids={"mod/ugc_1.mod"}
    )
    assert res_fg is not None and res_fg.status == "source_object_missing"

    # source_object_missing: object gone from existing file
    obj_gone = _entry(
        source_registry_id="mod/ugc_1.mod",
        source_relpath="common/buildings/00_b.txt",
        key="b_missing",
        source_hash="abc",
    )
    res_og = check_entry_staleness(
        obj_gone, idx, compat_version="4.6", installed_registry_ids={"mod/ugc_1.mod"}
    )
    assert res_og is not None and res_og.status == "source_object_missing"


def test_source_changed_object_tier_and_vanilla_exempt(tmp_path: Path):
    vanilla = _make_layer(
        tmp_path,
        "vanilla",
        0,
        {"common/buildings/00_b.txt": "b_lab = { cost = 100 }\n"},
        registry_id="vanilla",
    )
    mod_a = _make_layer(
        tmp_path,
        "mod_a",
        1,
        {"common/buildings/00_b.txt": "b_lab = { cost = 200 }\n"},
        registry_id="mod/ugc_1.mod",
    )
    idx = resolve_world_index([vanilla, mod_a], compat_version="4.6")

    # Vanilla source with empty installed_registry_ids -> None
    v_hash = object_hash_in_layer(vanilla, "common/buildings/00_b.txt", "b_lab", None)
    assert v_hash
    v_entry = _entry(source_registry_id="vanilla", source_hash=v_hash)
    assert (
        check_entry_staleness(
            v_entry, idx, compat_version="4.6", installed_registry_ids=set()
        )
        is None
    )

    # Mod object up-to-date -> None
    m_hash = object_hash_in_layer(mod_a, "common/buildings/00_b.txt", "b_lab", None)
    assert m_hash
    m_entry = _entry(source_registry_id="mod/ugc_1.mod", source_hash=m_hash)
    assert (
        check_entry_staleness(
            m_entry, idx, compat_version="4.6", installed_registry_ids={"mod/ugc_1.mod"}
        )
        is None
    )

    # Edit mod file and rebuild manifest -> source_changed
    mod_a_updated = _make_layer(
        tmp_path,
        "mod_a",
        1,
        {"common/buildings/00_b.txt": "b_lab = { cost = 9999 }\n"},
        registry_id="mod/ugc_1.mod",
        force_rebuild=True,
    )
    idx_updated = resolve_world_index([vanilla, mod_a_updated], compat_version="4.6")
    res = check_entry_staleness(
        m_entry,
        idx_updated,
        compat_version="4.6",
        installed_registry_ids={"mod/ugc_1.mod"},
    )
    assert res is not None
    assert res.status == "source_changed"
    assert res.current_hash and res.current_hash != m_hash


def test_file_tier_binary_asset_staleness(tmp_path: Path):
    raw_v1 = b"\x00\x01\x02DDS_V1"
    raw_v2 = b"\x00\x01\x02DDS_V2_LONGER"
    mod_a = _make_layer(
        tmp_path,
        "mod_a",
        1,
        {"gfx/x.dds": raw_v1},
        registry_id="mod/ugc_1.mod",
    )
    idx = resolve_world_index([mod_a], compat_version="4.6")
    entry = _entry(
        tier="file",
        category="gfx",
        key="gfx/x.dds",
        rule="LOAD_ORDER",
        source_relpath="gfx/x.dds",
        source_registry_id="mod/ugc_1.mod",
        source_hash=sha256_bytes(raw_v1),
    )
    cache: dict[tuple[str, str, int, int], str] = {}
    assert (
        check_entry_staleness(
            entry,
            idx,
            compat_version="4.6",
            installed_registry_ids={"mod/ugc_1.mod"},
            digest_cache=cache,
        )
        is None
    )

    # Bytes changed -> source_changed
    mod_a_v2 = _make_layer(
        tmp_path,
        "mod_a",
        1,
        {"gfx/x.dds": raw_v2},
        registry_id="mod/ugc_1.mod",
        force_rebuild=True,
    )
    idx_v2 = resolve_world_index([mod_a_v2], compat_version="4.6")
    res_changed = check_entry_staleness(
        entry,
        idx_v2,
        compat_version="4.6",
        installed_registry_ids={"mod/ugc_1.mod"},
        digest_cache={},
    )
    assert res_changed is not None
    assert res_changed.status == "source_changed"
    assert res_changed.current_hash == sha256_bytes(raw_v2)

    # Unreadable/missing file on disk (empty digest) -> unknown
    (tmp_path / "mod_a" / "gfx" / "x.dds").unlink()
    res_missing_disk = check_entry_staleness(
        entry,
        idx_v2,
        compat_version="4.6",
        installed_registry_ids={"mod/ugc_1.mod"},
        digest_cache={},
    )
    assert res_missing_disk is not None
    assert res_missing_disk.status == "unknown"


def test_staleness_check_priority_order(tmp_path: Path):
    vanilla = _make_layer(
        tmp_path,
        "vanilla",
        0,
        {"common/buildings/00_b.txt": "b_x = { }\n"},
        registry_id="vanilla",
    )
    idx = resolve_world_index([vanilla], compat_version="4.6")

    # Step 1 beats step 2 (rule changed + empty source fields -> rule_changed)
    s1 = _entry(
        category="common/event_chains",
        source_relpath="common/event_chains/00_x.txt",
        rule="FIOS",
        source_registry_id="",
        source_hash="",
    )
    assert check_entry_staleness(s1, idx, compat_version="4.6", installed_registry_ids=set()).status == "rule_changed"

    # Step 2 beats step 3 (empty hash + mod not installed -> unknown)
    s2 = _entry(source_registry_id="mod/ugc_999.mod", source_hash="")
    assert check_entry_staleness(s2, idx, compat_version="4.6", installed_registry_ids=set()).status == "unknown"

    # Step 3 beats step 4 (not installed and not in playset -> source_not_installed)
    s3 = _entry(source_registry_id="mod/ugc_999.mod", source_hash="abc")
    assert (
        check_entry_staleness(s3, idx, compat_version="4.6", installed_registry_ids=set()).status
        == "source_not_installed"
    )

    # Step 4 beats step 5 (installed, not in playset, file missing -> source_not_in_playset)
    s4 = _entry(
        source_registry_id="mod/ugc_999.mod",
        source_relpath="common/buildings/missing.txt",
        source_hash="abc",
    )
    assert (
        check_entry_staleness(
            s4, idx, compat_version="4.6", installed_registry_ids={"mod/ugc_999.mod"}
        ).status
        == "source_not_in_playset"
    )

    # Step 5 beats step 6 (in playset, object missing -> source_object_missing)
    s5 = _entry(
        source_registry_id="vanilla",
        source_relpath="common/buildings/00_b.txt",
        key="b_missing",
        source_hash="abc",
    )
    assert (
        check_entry_staleness(s5, idx, compat_version="4.6", installed_registry_ids=set()).status
        == "source_object_missing"
    )


def test_source_tracking_helpers():
    assert is_codex_patch_registry_id("mod/codex_patch_my-patch.mod") is True
    assert is_codex_patch_registry_id("mod/ugc_12345.mod") is False
    assert is_codex_patch_registry_id("vanilla") is False

    p_vanilla = ProvenanceEntry(
        layer_index=0, mod_name="Vanilla", registry_id="vanilla",
        relpath="common/buildings/00_b.txt", start_line=1, end_line=1,
        status="overridden", normalized_hash="h0",
    )
    p_mod = ProvenanceEntry(
        layer_index=1, mod_name="ModA", registry_id="mod/ugc_1.mod",
        relpath="common/buildings/zz_b.txt", start_line=1, end_line=1,
        status="overridden", normalized_hash="h1",
    )
    p_patch = ProvenanceEntry(
        layer_index=2, mod_name="Patch", registry_id="mod/codex_patch_fix.mod",
        relpath="common/buildings/zz_codex_fix.txt", start_line=1, end_line=1,
        status="winner", normalized_hash="h2",
    )

    assert pick_source_provenance((p_vanilla, p_mod, p_patch), 1) == p_mod
    assert pick_source_provenance((p_vanilla, p_mod, p_patch), 0) == p_vanilla
    # A winning Codex patch: record the mod it overrides, not vanilla
    assert pick_source_provenance((p_vanilla, p_mod, p_patch), 2) == p_mod
    assert pick_source_provenance((p_vanilla, p_mod, p_patch), None) == p_mod
    # A patch below every mod falls back to the highest non-patch layer
    p_low_patch = ProvenanceEntry(
        layer_index=0, mod_name="Patch", registry_id="mod/codex_patch_low.mod",
        relpath="common/buildings/zz_codex_low.txt", start_line=1, end_line=1,
        status="overridden", normalized_hash="hp",
    )
    p_mod_hi = ProvenanceEntry(
        layer_index=3, mod_name="ModB", registry_id="mod/ugc_2.mod",
        relpath="common/buildings/zz_c.txt", start_line=1, end_line=1,
        status="winner", normalized_hash="h3",
    )
    assert pick_source_provenance((p_low_patch, p_mod_hi), 0) == p_mod_hi
    assert pick_source_provenance((p_patch,), 2) is None


def test_no_api_or_fastapi_imports_in_patch_core():
    for rel in ("stellaris_codex/patch/staleness.py", "stellaris_codex/patch/source_tracking.py"):
        tree = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("stellaris_codex.api")
                    assert alias.name != "fastapi" and not alias.name.startswith("fastapi.")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert not mod.startswith("stellaris_codex.api")
                assert mod != "fastapi" and not mod.startswith("fastapi.")


def test_ssi_staleness_legacy_object_vs_file_tier(tmp_path: Path):
    rel = "common/solar_system_initializers/00_a.txt"
    vanilla = _make_layer(tmp_path, "vanilla", 0, {rel: "sys_1 = { class = rl_standard_stars }\n"})
    idx = resolve_world_index([vanilla], compat_version="4.6")

    legacy_obj = PatchEntry(
        entry_id="a" * 16,
        tier="object",
        category="common/solar_system_initializers",
        key="sys_1",
        rule="FIOS",
        source_relpath=rel,
        target_filename="!00_codex_p.txt",
    )
    res_legacy = check_entry_staleness(
        legacy_obj, idx, compat_version="4.6", installed_registry_ids=set()
    )
    assert res_legacy is not None
    assert res_legacy.status == "rule_changed"
    assert res_legacy.live_rule == "FIOS_TRUNCATE"

    restore_rel = "common/solar_system_initializers/~zz_codex_compat-lost-systems_1.txt"
    file_entry = PatchEntry(
        entry_id="b" * 16,
        tier="file",
        category="common/solar_system_initializers",
        key=restore_rel,
        rule="LOAD_ORDER",
        target_filename=restore_rel,
    )
    res_file = check_entry_staleness(
        file_entry, idx, compat_version="4.6", installed_registry_ids=set()
    )
    assert res_file is None or res_file.status != "rule_changed"
