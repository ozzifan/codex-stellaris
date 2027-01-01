"""Tests for PlaysetStore finalized lock, frozen_ref serialization, frozen_refs helpers, and descriptor scan exclusion."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stellaris_codex.formats.descriptor import FROZEN_DESCRIPTOR_PREFIX, discover_descriptors
from stellaris_codex.frozen_refs import (
    DIGEST_RE,
    FROZEN_PATCH_DESC_RE,
    FROZEN_WORKSHOP_DESC_RE,
    PATCH_STORE_KEY_RE,
    WORKSHOP_STORE_KEY_RE,
    expected_store_key_for_registry_id,
    frozen_descriptor_filename,
    parse_frozen_descriptor_id,
    validate_digest,
    validate_frozen_ref,
    validate_store_key,
)
from stellaris_codex.model.types import Playset, PlaysetItem
from stellaris_codex.playsets.store import (
    PlaysetFinalizedError,
    PlaysetStore,
    _item_from_dict,
    _playset_from_dict,
    _snapshot_from_dict,
    parse_and_validate_playset_items,
)


class TestFrozenRefs:
    def test_regex_constants(self) -> None:
        assert WORKSHOP_STORE_KEY_RE.match("123456")
        assert not WORKSHOP_STORE_KEY_RE.match("0123")
        assert PATCH_STORE_KEY_RE.match("patch_my-fix_1")
        assert not PATCH_STORE_KEY_RE.match("patch_Bad")
        assert DIGEST_RE.match("0123456789ab")
        assert not DIGEST_RE.match("0123456789AB")
        assert FROZEN_WORKSHOP_DESC_RE.match("codex_frozen_123456_0123456789ab.mod")
        assert FROZEN_PATCH_DESC_RE.match("codex_frozen_patch_my-fix_0123456789ab.mod")

    def test_validate_store_key(self) -> None:
        assert validate_store_key("42") == ("workshop", "42")
        assert validate_store_key("patch_compat-1") == ("patch", "patch_compat-1")
        for bad in ("", "0", "0123", "patch_", "patch_Upper", "../etc", "abc", 123):
            with pytest.raises(ValueError):
                validate_store_key(bad)  # type: ignore[arg-type]

    def test_validate_digest(self) -> None:
        assert validate_digest("abcdef012345") == "abcdef012345"
        for bad in ("", "abcdef01234", "abcdef0123456", "ABCDEF012345", "zzzzzzzzzzzz", 123):
            with pytest.raises(ValueError):
                validate_digest(bad)  # type: ignore[arg-type]

    def test_validate_frozen_ref(self) -> None:
        assert validate_frozen_ref("12345/abcdef012345") == ("12345", "abcdef012345")
        assert validate_frozen_ref("patch_fix/001122334455") == ("patch_fix", "001122334455")
        for bad in ("", "12345", "12345/abc/def", "0/abcdef012345", "12345/BAD", None):
            with pytest.raises(ValueError):
                validate_frozen_ref(bad)  # type: ignore[arg-type]

    def test_expected_store_key_for_registry_id(self) -> None:
        assert expected_store_key_for_registry_id("mod/ugc_12345.mod") == "12345"
        assert expected_store_key_for_registry_id("MOD/UGC_999.MOD") == "999"
        assert expected_store_key_for_registry_id("mod/codex_patch_my-patch.mod") == "patch_my-patch"
        assert expected_store_key_for_registry_id("mod/local_mod.mod") is None
        assert expected_store_key_for_registry_id("mod/ugc_0123.mod") is None
        assert expected_store_key_for_registry_id("mod/codex_patch_Bad.mod") is None
        assert expected_store_key_for_registry_id("ugc_12345.mod") is None

    def test_frozen_descriptor_filename(self) -> None:
        assert frozen_descriptor_filename("12345", "abcdef012345") == "codex_frozen_12345_abcdef012345.mod"
        assert (
            frozen_descriptor_filename("patch_my-fix", "001122334455")
            == "codex_frozen_patch_my-fix_001122334455.mod"
        )
        with pytest.raises(ValueError):
            frozen_descriptor_filename("bad", "abcdef012345")

    def test_parse_frozen_descriptor_id(self) -> None:
        assert parse_frozen_descriptor_id("mod/codex_frozen_12345_abcdef012345.mod") == (
            "mod/ugc_12345.mod",
            "12345/abcdef012345",
        )
        assert parse_frozen_descriptor_id("MOD/codex_frozen_patch_my-fix_001122334455.mod") == (
            "mod/codex_patch_my-fix.mod",
            "patch_my-fix/001122334455",
        )
        assert parse_frozen_descriptor_id("mod/ugc_12345.mod") is None
        assert parse_frozen_descriptor_id("codex_frozen_12345_abcdef012345.mod") is None
        assert parse_frozen_descriptor_id("mod/codex_frozen_12345_SHORT.mod") is None


class TestDescriptorExclusion:
    def test_discover_descriptors_skips_codex_frozen(self, tmp_path: Path) -> None:
        mod_dir = tmp_path / "mod"
        mod_dir.mkdir()
        (mod_dir / "ugc_111.mod").write_text('name="Real Mod"\npath="mod/real"\n', encoding="utf-8")
        (mod_dir / f"{FROZEN_DESCRIPTOR_PREFIX}111_abcdef012345.mod").write_text(
            'name="Frozen Mod"\npath="mod/frozen"\n',
            encoding="utf-8",
        )
        (mod_dir / "CODEX_FROZEN_patch_a_001122334455.mod").write_text(
            'name="Frozen Patch"\npath="mod/frozen_patch"\n',
            encoding="utf-8",
        )

        found = discover_descriptors(tmp_path)
        assert [d.registry_id for d in found] == ["mod/ugc_111.mod"]


class TestSerializationAndValidation:
    def test_item_playset_snapshot_round_trip(self, tmp_path: Path) -> None:
        item = _item_from_dict(
            {
                "type": "mod",
                "registry_id": "mod/ugc_100.mod",
                "enabled": True,
                "note": "pinned",
                "frozen_ref": "100/abcdef012345",
            }
        )
        assert item.frozen_ref == "100/abcdef012345"

        item_empty = _item_from_dict({"type": "mod", "registry_id": "mod/ugc_100.mod", "frozen_ref": ""})
        assert item_empty.frozen_ref is None

        ps = _playset_from_dict(
            {
                "slug": "campaign",
                "name": "Campaign",
                "source": "manual",
                "updated_at": "2027-01-01T00:00:00Z",
                "items": [
                    {
                        "type": "mod",
                        "registry_id": "mod/ugc_100.mod",
                        "enabled": True,
                        "frozen_ref": "100/abcdef012345",
                    }
                ],
                "finalized": True,
                "finalized_at": "2027-01-01T01:00:00Z",
                "finalized_game_version": "4.0.1",
            }
        )
        assert ps.finalized is True
        assert ps.finalized_at == "2027-01-01T01:00:00Z"
        assert ps.finalized_game_version == "4.0.1"
        assert ps.items[0].frozen_ref == "100/abcdef012345"

        store = PlaysetStore(tmp_path / "playsets")
        store.save_playset(ps, create_auto_snapshot=False)
        snap = store.create_snapshot("campaign", reason="manual", label="v1")
        assert snap.finalized is True
        assert snap.finalized_at == "2027-01-01T01:00:00Z"
        assert snap.finalized_game_version == "4.0.1"
        assert snap.items[0].frozen_ref == "100/abcdef012345"

        raw_snap = json.loads(
            (store._snapshots_dir("campaign") / f"{snap.snapshot_id}.json").read_text(encoding="utf-8")
        )
        loaded_snap = _snapshot_from_dict(raw_snap)
        assert loaded_snap.finalized is True
        assert loaded_snap.finalized_at == "2027-01-01T01:00:00Z"
        assert loaded_snap.finalized_game_version == "4.0.1"
        assert loaded_snap.items[0].frozen_ref == "100/abcdef012345"

    def test_parse_and_validate_preserve_absent_and_clear_null(self) -> None:
        existing = [
            PlaysetItem(
                type="mod",
                registry_id="mod/ugc_100.mod",
                enabled=True,
                frozen_ref="100/abcdef012345",
            )
        ]

        # Absent frozen_ref preserves existing pin
        preserved = parse_and_validate_playset_items(
            [{"type": "mod", "registry_id": "mod/ugc_100.mod", "enabled": True}],
            existing_items=existing,
        )
        assert preserved[0].frozen_ref == "100/abcdef012345"

        # Explicit null clears existing pin
        cleared = parse_and_validate_playset_items(
            [{"type": "mod", "registry_id": "mod/ugc_100.mod", "enabled": True, "frozen_ref": None}],
            existing_items=existing,
        )
        assert cleared[0].frozen_ref is None

        # Explicit valid frozen_ref for patch succeeds
        patched = parse_and_validate_playset_items(
            [
                {
                    "type": "mod",
                    "registry_id": "mod/codex_patch_fix.mod",
                    "enabled": True,
                    "frozen_ref": "patch_fix/001122334455",
                }
            ]
        )
        assert patched[0].frozen_ref == "patch_fix/001122334455"

    def test_parse_and_validate_rejects_mismatched_or_invalid_frozen_ref(self) -> None:
        # Wrong store key for workshop mod
        with pytest.raises(ValueError, match="does not match expected"):
            parse_and_validate_playset_items(
                [{"type": "mod", "registry_id": "mod/ugc_100.mod", "frozen_ref": "200/abcdef012345"}]
            )

        # Non-workshop/non-patch mod cannot be pinned
        with pytest.raises(ValueError, match="cannot be pinned"):
            parse_and_validate_playset_items(
                [{"type": "mod", "registry_id": "mod/local.mod", "frozen_ref": "100/abcdef012345"}]
            )

        # Malformed frozen_ref
        with pytest.raises(ValueError):
            parse_and_validate_playset_items(
                [{"type": "mod", "registry_id": "mod/ugc_100.mod", "frozen_ref": "not-a-ref"}]
            )

        # Non-string frozen_ref
        with pytest.raises(ValueError, match="string or null"):
            parse_and_validate_playset_items(
                [{"type": "mod", "registry_id": "mod/ugc_100.mod", "frozen_ref": 123}]
            )


class TestFinalizedLock:
    def _seed_finalized(self, store: PlaysetStore) -> Playset:
        ps = Playset(
            slug="locked",
            name="Locked Campaign",
            source="manual",
            updated_at="2027-01-01T00:00:00Z",
            items=[
                PlaysetItem(type="separator", id="sep-1", title="Core"),
                PlaysetItem(
                    type="mod",
                    registry_id="mod/ugc_100.mod",
                    enabled=True,
                    note="original",
                    frozen_ref="100/abcdef012345",
                ),
                PlaysetItem(
                    type="mod",
                    registry_id="mod/ugc_200.mod",
                    enabled=True,
                    frozen_ref="200/001122334455",
                ),
            ],
            finalized=True,
            finalized_at="2027-01-01T00:00:00Z",
            finalized_game_version="4.0.1",
        )
        store.save_playset(ps, create_auto_snapshot=False)
        return ps

    def test_exception_is_not_value_error(self) -> None:
        assert not issubclass(PlaysetFinalizedError, ValueError)

    def test_save_playset_rejects_mutations_without_writing_or_snapshot(self, tmp_path: Path) -> None:
        store = PlaysetStore(tmp_path / "playsets")
        base = self._seed_finalized(store)
        path = store.root / "locked.json"
        before_bytes = path.read_bytes()

        mutations = [
            # Add mod
            Playset(
                **{
                    **base.__dict__,
                    "items": [
                        *base.items,
                        PlaysetItem(type="mod", registry_id="mod/ugc_300.mod", enabled=True),
                    ],
                }
            ),
            # Remove mod
            Playset(**{**base.__dict__, "items": base.items[:2]}),
            # Reorder mods
            Playset(**{**base.__dict__, "items": [base.items[0], base.items[2], base.items[1]]}),
            # Toggle enabled
            Playset(
                **{
                    **base.__dict__,
                    "items": [
                        base.items[0],
                        PlaysetItem(
                            type="mod",
                            registry_id="mod/ugc_100.mod",
                            enabled=False,
                            note="original",
                            frozen_ref="100/abcdef012345",
                        ),
                        base.items[2],
                    ],
                }
            ),
            # Change frozen_ref
            Playset(
                **{
                    **base.__dict__,
                    "items": [
                        base.items[0],
                        PlaysetItem(
                            type="mod",
                            registry_id="mod/ugc_100.mod",
                            enabled=True,
                            note="original",
                            frozen_ref=None,
                        ),
                        base.items[2],
                    ],
                }
            ),
            # Un-finalize without allow_finalized_mutation
            Playset(**{**base.__dict__, "finalized": False}),
        ]

        for mutated in mutations:
            with pytest.raises(PlaysetFinalizedError):
                store.save_playset(mutated, create_auto_snapshot=True)
            assert path.read_bytes() == before_bytes
            assert store.list_snapshots("locked") == []

    def test_save_playset_allows_notes_separators_rename_and_bypass(self, tmp_path: Path) -> None:
        store = PlaysetStore(tmp_path / "playsets")
        base = self._seed_finalized(store)

        cosmetic = Playset(
            slug=base.slug,
            name="Renamed Campaign",
            source=base.source,
            updated_at="2027-01-01T02:00:00Z",
            items=[
                PlaysetItem(type="separator", id="sep-new", title="Header"),
                PlaysetItem(
                    type="mod",
                    registry_id="mod/ugc_100.mod",
                    enabled=True,
                    note="updated note",
                    frozen_ref="100/abcdef012345",
                ),
                PlaysetItem(type="separator", id="sep-mid", title="Divider"),
                PlaysetItem(
                    type="mod",
                    registry_id="mod/ugc_200.mod",
                    enabled=True,
                    frozen_ref="200/001122334455",
                ),
            ],
            finalized=True,
            finalized_at=base.finalized_at,
            finalized_game_version=base.finalized_game_version,
        )
        store.save_playset(cosmetic, create_auto_snapshot=True)
        loaded = store.get_playset("locked")
        assert loaded.name == "Renamed Campaign"
        assert loaded.items[1].note == "updated note"

        unfinalized = Playset(
            **{**loaded.__dict__, "finalized": False, "finalized_at": None, "finalized_game_version": None}
        )
        store.save_playset(unfinalized, create_auto_snapshot=False, allow_finalized_mutation=True)
        assert store.get_playset("locked").finalized is False

    def test_restore_snapshot_pre_snapshot_lock_and_preserves_finalized_fields(self, tmp_path: Path) -> None:
        store = PlaysetStore(tmp_path / "playsets")
        base = self._seed_finalized(store)

        # Snapshot with different mods
        diff_ps = Playset(
            slug="locked",
            name="Old",
            source="manual",
            updated_at="2026-12-01T00:00:00Z",
            items=[
                PlaysetItem(
                    type="mod",
                    registry_id="mod/ugc_100.mod",
                    enabled=True,
                    frozen_ref="100/abcdef012345",
                )
            ],
            finalized=False,
        )
        diff_snap = store.create_snapshot("locked", reason="manual", label="diff", playset=diff_ps)

        with pytest.raises(PlaysetFinalizedError):
            store.restore_snapshot("locked", diff_snap.snapshot_id)

        # No pre_restore snapshot was created
        snaps = store.list_snapshots("locked")
        assert [s.reason for s in snaps] == ["manual"]

        # Unfinalize, then restore a snapshot that has different finalized fields and pins
        unfin = Playset(
            **{**base.__dict__, "finalized": False, "finalized_at": None, "finalized_game_version": None}
        )
        store.save_playset(unfin, create_auto_snapshot=False, allow_finalized_mutation=True)

        snap_with_pins = Playset(
            slug="locked",
            name="Pinned History",
            source="manual",
            updated_at="2026-12-02T00:00:00Z",
            items=[
                PlaysetItem(
                    type="mod",
                    registry_id="mod/ugc_100.mod",
                    enabled=True,
                    frozen_ref="100/111111111111",
                )
            ],
            finalized=True,
            finalized_at="2026-12-02T00:00:00Z",
            finalized_game_version="3.14.0",
        )
        pin_snap = store.create_snapshot("locked", reason="manual", label="pinned", playset=snap_with_pins)
        restored = store.restore_snapshot("locked", pin_snap.snapshot_id)
        assert restored.items[0].frozen_ref == "100/111111111111"
        assert restored.finalized is False
        assert restored.finalized_at is None
        assert restored.finalized_game_version is None
