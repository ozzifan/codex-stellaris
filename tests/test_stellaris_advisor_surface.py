"""The names Stellaris Advisor imports from this package.

Stellaris Advisor (a separate local project) imports this package read-only. A rename or a changed call
shape here breaks it without any other test noticing, so every name it uses is imported and called below
the way its ``codex_adapter.py`` calls it. Change this file only together with the Advisor.
"""

from pathlib import Path

import pytest

from stellaris_codex.catalog.loca import LocaStore, build_loca_store
from stellaris_codex.catalog.parser import parse_clausewitz_block
from stellaris_codex.env import discover_paths
from stellaris_codex.formats.descriptor import discover_descriptors
from stellaris_codex.index import cache
from stellaris_codex.index.cache import (
    LayerManifest,
    build_or_load_layer_manifest,
    cache_filename,
    default_cache_dir,
    load_cached_manifest,
    save_manifest,
)
from stellaris_codex.index.resolver import WinningObject, WorldIndex, read_layer_lines, resolve_world_index
from stellaris_codex.index.resolver import VfsLayerInput as ResolverVfsLayerInput
from stellaris_codex.index.rules import lookup_folder_rule
from stellaris_codex.index.vfs import VfsLayerInput
from stellaris_codex.model.types import GameVersionInfo, ModDescriptor, StellarisPaths
from stellaris_codex.playsets.paradox_sync import (
    ParadoxRunningError,
    SchemaMismatchError,
    get_paradox_process_status,
    import_from_sqlite,
)

RELPATH = "common/buildings/00_test.txt"


@pytest.fixture
def layer(tmp_path: Path) -> VfsLayerInput:
    root = tmp_path / "game"
    (root / "common" / "buildings").mkdir(parents=True)
    (root / RELPATH).write_text("building_test = {\n\tcost = 5\n}\n", encoding="utf-8")
    manifest, warnings = build_or_load_layer_manifest(
        default_cache_dir(tmp_path), layer_key="vanilla", root_path=root, archive_path=None, write_cache=False
    )
    assert isinstance(manifest, LayerManifest) and warnings == []
    return VfsLayerInput(
        layer_index=0,
        registry_id="vanilla",
        mod_name="Vanilla",
        root_path=root,
        archive_path=None,
        replace_paths=(),
        manifest=manifest,
    )


def test_cache_names_round_trip_a_manifest(tmp_path: Path, layer: VfsLayerInput):
    cache_dir = default_cache_dir(tmp_path)
    assert cache_dir == tmp_path / ".stellariscodex_cache"
    assert not cache_dir.exists(), "write_cache=False must not write"

    cache_file = cache_dir / cache_filename("vanilla")
    assert load_cached_manifest(cache_file, "vanilla") is None
    save_manifest(cache_file, layer.manifest)
    loaded = load_cached_manifest(cache_file, "vanilla")
    assert loaded is not None and loaded.to_dict() == layer.manifest.to_dict()

    # The public file name is the one the Codex's own cache uses.
    build_or_load_layer_manifest(
        cache_dir, layer_key="mod/a.mod", root_path=layer.root_path, archive_path=None, force_rebuild=True
    )
    assert (cache_dir / cache_filename("mod/a.mod")).is_file()


def test_old_private_cache_names_still_work():
    """The Advisor imports these until it switches to the public names; remove them after that."""
    assert cache._safe_cache_filename is cache_filename
    assert cache._load_cached_manifest is load_cached_manifest
    assert cache._save_manifest is save_manifest


def test_world_index_calls(layer: VfsLayerInput):
    assert ResolverVfsLayerInput is VfsLayerInput
    world = resolve_world_index([layer], compat_version="4.6")
    assert isinstance(world, WorldIndex)
    assert [entry.layer_index for entry in world.layers] == [0]
    assert all(isinstance(obj, WinningObject) for obj in world.winning_objects.values())
    assert isinstance(build_loca_store(world), LocaStore)
    category, _ = lookup_folder_rule(RELPATH, compat_version="4.6")
    assert category == "common/buildings"

    text = read_layer_lines(layer, RELPATH, None, None)
    assert parse_clausewitz_block(text) == {"building_test": {"cost": "5"}}


def test_path_playset_and_launcher_calls(tmp_path: Path):
    assert isinstance(discover_paths(), StellarisPaths)
    version = GameVersionInfo(version="Test v4.6.0", raw_version="v4.6.0", mods_compatibility_version="4.6")
    paths = StellarisPaths(game_dir=None, user_dir=tmp_path, workshop_dir=None, game_version=version)
    assert paths.game_version.mods_compatibility_version == "4.6"

    (tmp_path / "mod").mkdir()
    (tmp_path / "mod" / "a.mod").write_text('name="A"\npath="mod/a"\n', encoding="utf-8")
    descriptors = discover_descriptors(paths.user_dir, compat_version="4.6")
    assert [(type(d), d.registry_id) for d in descriptors] == [(ModDescriptor, "mod/a.mod")]
    with pytest.raises(FileNotFoundError):
        import_from_sqlite(tmp_path)
    assert issubclass(SchemaMismatchError, RuntimeError) and issubclass(ParadoxRunningError, RuntimeError)
    assert all(isinstance(running, bool) for running in get_paradox_process_status().values())
