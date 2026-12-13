# Stellaris Codex (Sub-project 1: Core Engine, Load Order Manager & Conflict Inspector) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the MIT-licensed, cross-platform **Stellaris Codex** Sub-project 1 application (`stellaris_codex` Python backend + React/TypeScript SPA) that discovers Stellaris and Workshop paths, manages named playsets with MO2-style separators, syncs safely with Paradox Launcher (`dlc_load.json` + `launcher-v2.sqlite`), imports Steam Workshop collections, caches Clausewitz `.txt`/`.yml` parses, and resolves Tier 1 (file) and Tier 2 (FIOS/LIOS/MERGE/DUPL object) conflicts with full provenance and on-demand diffs.

**Architecture:** A modular pure-Python backend (`stellaris_codex/`) discovers Stellaris paths and game version (`launcher-settings.json`), parses `.mod` descriptors, Valve VDF/ACF files, Clausewitz `.txt` blocks (`events/`, `common/defines/`, file-scoped vs. global `@var`s), and recursive `.yml` localisation, caches per-layer manifests in `.stellariscodex_cache/` (`CACHE_VERSION = 1`), runs a two-tier VFS + longest-prefix Stellaris Wiki rules resolver in memory, manages playsets + Paradox sync + Steam Workshop HTTP API, and serves a FastAPI REST API + compiled Vite/React SPA on `127.0.0.1`.

**Tech Stack:** Python 3.11+, `fastapi>=0.115`, `uvicorn>=0.30`, `httpx>=0.27`, `pytest>=8.0`; Node 20+, Vite, React, TypeScript, Tailwind CSS.

**Spec:** `docs/superpowers/specs/2026-12-13-stellaris-codex-core-design.md`

## Global Constraints

- Python 3.11+ (`fastapi>=0.115`, `uvicorn>=0.30`, `httpx>=0.27`; dev: `pytest>=8.0`), Node 20+ for `web/` builds; `stellaris_codex/static/` is committed so Python-only end users need no Node.js.
- MIT license (`LICENSE`), trademark & prior-art `NOTICE.md` (Paradox Interactive AB, Irony Mod Manager, Stellaris Wiki, Gemini as author, GLM as external reviewer), `config.example.json` (real `config.json` gitignored), and thorough `README.md`.
- Runtime data directories (`/.stellariscodex_cache/`, `/playsets/`, `/config.json`) are anchored with leading `/` in `.gitignore`; zero personal or machine-specific paths in source code or tests.
- Cross-platform discovery (Windows registry + Known Folder `Documents` + `libraryfolders.vdf`, Linux native/Proton/Flatpak, macOS) and cross-platform running-process detection (`stellaris.exe`/`stellaris`, `Paradox Launcher.exe`/`dowser`/`dowser.exe`).
- Default bind address `127.0.0.1` (auto-picks next free port if busy); strict playset slug regex `^[a-z0-9][a-z0-9_-]*$` and `WorldIndex`-membership checks on diff reads.
- Paradox sync (`POST /api/playsets/{slug}/apply`) MUST check `paradox-status` (`HTTP 409 Conflict` if Stellaris or Paradox Launcher is running), run a `PRAGMA table_info` schema guard on `launcher-v2.sqlite`, create `.codex.bak` backups, write `dlc_load.json` atomically, and update `launcher-v2.sqlite` (`createdOn` as SQLite `INTEGER` epoch-ms, `loadOrder = 'custom'`, delete-then-insert `playsets_mods`) inside a single SQLite transaction.

## Review Focus

1. **Slash in `registry_id` & path-traversal on playset slugs:** `GET /api/mods/detail?registry_id=mod/ugc_683230077.mod` must return `200` (not `404` from Starlette `{path}` matching), and `../evil` playset slugs must return `400`/`422`. *(Pinned in Task 5: `test_mod_detail_query_param_with_slash_and_slug_traversal_rejected`)*
2. **File-scoped `@var` vs. global `common/scripted_variables/`:** Top-level `@cost = 10` in two `common/buildings/*.txt` files must NOT produce a Tier 2 conflict, whereas `@cost = 10` in two `common/scripted_variables/*.txt` files MUST resolve via `FIOS`. *(Pinned in Task 2: `test_clausewitz_scripted_variables_scoping` and Task 3: `test_file_scoped_at_vars_do_not_conflict_across_buildings`)*
3. **`launcher-v2.sqlite` `INTEGER` epoch-ms `createdOn`, delete-then-insert `playsets_mods`, & `PRAGMA table_info` schema guard:** Writing to a real-schema `launcher-v2.sqlite` must store `createdOn` as `int` epoch-ms, replace `playsets_mods` cleanly without duplicate rows, and abort with a clear error (leaving files untouched) if a required column is missing. *(Pinned in Task 4: `test_apply_to_paradox_sqlite_epoch_ms_and_schema_guard`)*
4. **`supported_version` 4-state classification:** Against `modsCompatibilityVersion = "4.5"`, `v4.5.*` -> `"compatible"`, `v4.4.*` -> `"older"`, `v4.6.2` -> `"newer"`, and `v4.*` / `garbage` -> `"invalid"` (never labeling `v4.6.2` as outdated). *(Pinned in Task 1: `test_classify_supported_version_four_states`)*
5. **Tier 1 shadowed-file exclusion from Tier 2 & `vanilla_wins` scope:** When Mod B overwrites Mod A's exact file path (`shadowed_by_file`), Mod A's objects in that shadowed file must NOT appear in Tier 2 object conflicts; and when Vanilla `00_ships.txt` beats Mod A `zz_ships.txt` under `FIOS`, scope must be `"vanilla_wins"`. *(Pinned in Task 3: `test_shadowed_file_excluded_from_tier2_and_vanilla_wins_scope`)*

---

## File Structure

- Root & Docs:
  - `pyproject.toml`, `run.py`, `LICENSE`, `NOTICE.md`, `config.example.json`, `README.md`
- Backend (`stellaris_codex/`):
  - `stellaris_codex/__init__.py`, `stellaris_codex/__main__.py`, `stellaris_codex/cli.py`, `stellaris_codex/env.py`
  - `stellaris_codex/model/__init__.py`, `stellaris_codex/model/types.py`
  - `stellaris_codex/formats/__init__.py`, `stellaris_codex/formats/vdf.py`, `stellaris_codex/formats/descriptor.py`, `stellaris_codex/formats/clausewitz.py`, `stellaris_codex/formats/localisation.py`
  - `stellaris_codex/index/__init__.py`, `stellaris_codex/index/rules.py`, `stellaris_codex/index/cache.py`, `stellaris_codex/index/vfs.py`, `stellaris_codex/index/resolver.py`
  - `stellaris_codex/playsets/__init__.py`, `stellaris_codex/playsets/store.py`, `stellaris_codex/playsets/paradox_sync.py`, `stellaris_codex/playsets/steam_api.py`
  - `stellaris_codex/api/__init__.py`, `stellaris_codex/api/app.py`
  - `stellaris_codex/static/` (compiled Vite/React production bundle)
- Frontend (`web/`):
  - `web/package.json`, `web/tsconfig.json`, `web/vite.config.ts`, `web/index.html`, `web/src/main.tsx`, `web/src/styles.css`, `web/src/App.tsx`
  - `web/src/api/types.ts`, `web/src/api/client.ts`
  - `web/src/views/LoadOrderView.tsx`, `web/src/views/ConflictsView.tsx`
  - `web/src/components/TopBar.tsx`, `web/src/components/ModInspectorDrawer.tsx`, `web/src/components/ConflictDiffDrawer.tsx`, `web/src/components/ImportModal.tsx`
- Tests (`tests/`):
  - `tests/test_env.py`, `tests/test_formats.py`, `tests/test_resolver.py`, `tests/test_playsets_sync.py`, `tests/test_steam_api.py`, `tests/test_api.py`

---

### Task 1: Project Scaffolding, Packaging, License/Notice, Core Types, VDF Parser & Cross-Platform Discovery

**Files:**
- Create: `pyproject.toml`, `LICENSE`, `NOTICE.md`, `config.example.json`, `run.py`
- Create: `stellaris_codex/__init__.py`, `stellaris_codex/__main__.py`, `stellaris_codex/model/__init__.py`, `stellaris_codex/model/types.py`, `stellaris_codex/formats/__init__.py`, `stellaris_codex/formats/vdf.py`, `stellaris_codex/env.py`
- Test: `tests/test_env.py`

**Interfaces:**
- Consumes: none
- Produces:
  - `stellaris_codex.model.types`: `ModDescriptor`, `PlaysetItem`, `Playset`, `ObjectDef`, `FileEntry`, `ProvenanceEntry`, `ConflictRecord`, `GameVersionInfo`, `StellarisPaths`
  - `stellaris_codex.formats.vdf`: `parse_vdf(text: str) -> dict[str, Any]`
  - `stellaris_codex.env`: `discover_paths(game_dir: Path | None = None, user_dir: Path | None = None, workshop_dir: Path | None = None, config_path: Path | None = None) -> StellarisPaths`, `read_game_version(game_dir: Path) -> GameVersionInfo | None`, `classify_supported_version(supported_version: str | None, compat_version: str | None) -> Literal["compatible", "older", "newer", "invalid", "unknown"]`

- [ ] **Step 1: Write `pyproject.toml`, `LICENSE`, `NOTICE.md`, `config.example.json`, `run.py`, and package `__init__.py` files**

```toml
# pyproject.toml
[build-system]
requires = ["setuptools>=68.0"]
build-backend = "setuptools.build_meta"

[project]
name = "stellaris-codex"
version = "0.1.0"
description = "Stellaris Mod Codex - load-order manager and Clausewitz conflict inspector"
readme = "README.md"
requires-python = ">=3.11"
license = { text = "MIT" }
dependencies = [
    "fastapi>=0.115",
    "uvicorn>=0.30",
    "httpx>=0.27",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.0",
]

[tool.setuptools.packages.find]
include = ["stellaris_codex*"]

[tool.pytest.ini_options]
testpaths = ["tests"]
```

```json
// config.example.json
{
  "game_dir": "D:\\Steam\\steamapps\\common\\Stellaris",
  "user_dir": "C:\\Users\\YourName\\Documents\\Paradox Interactive\\Stellaris",
  "workshop_dir": "D:\\Steam\\steamapps\\workshop\\content\\281990"
}
```

```python
# run.py
from stellaris_codex.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
```

Write `LICENSE` (standard MIT 2026), `NOTICE.md` (Stellaris/Clausewitz © Paradox Interactive AB; unofficial fan tool; prior art acknowledgement to Irony Mod Manager & Stellaris Wiki Modding docs; authored by Gemini with external review by GLM), `stellaris_codex/__init__.py` (`__version__ = "0.1.0"`), `stellaris_codex/__main__.py` (`raise SystemExit(main())`), `stellaris_codex/model/__init__.py`, and `stellaris_codex/formats/__init__.py`.

- [ ] **Step 2: Write the failing test in `tests/test_env.py`**

```python
import json
from pathlib import Path
from stellaris_codex.formats.vdf import parse_vdf
from stellaris_codex.env import discover_paths, read_game_version, classify_supported_version


def test_parse_vdf_libraryfolders_and_acf():
    vdf_text = '''
    "libraryfolders"
    {
        "0"
        {
            "path"      "D:\\\\Steam"
            "apps"
            {
                "281990"    "12345678"
            }
        }
    }
    '''
    parsed = parse_vdf(vdf_text)
    assert parsed["libraryfolders"]["0"]["path"] == "D:\\Steam"
    assert parsed["libraryfolders"]["0"]["apps"]["281990"] == "12345678"


def test_discover_paths_cli_and_config_precedence(tmp_path: Path, monkeypatch):
    game = tmp_path / "game"
    user = tmp_path / "user"
    ws = tmp_path / "workshop"
    for p in (game / "common", user / "mod", ws):
        p.mkdir(parents=True)
    (game / "launcher-settings.json").write_text(
        json.dumps({"version": "Cygnus v4.5.4 (1b4f)", "rawVersion": "v4.5.4", "modsCompatibilityVersion": "4.5"}),
        encoding="utf-8",
    )
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"game_dir": str(game), "user_dir": str(user), "workshop_dir": str(ws)}), encoding="utf-8")

    paths = discover_paths(config_path=cfg)
    assert paths.game_dir == game
    assert paths.user_dir == user
    assert paths.workshop_dir == ws
    assert paths.game_version is not None
    assert paths.game_version.mods_compatibility_version == "4.5"

    override_ws = tmp_path / "ws2"
    override_ws.mkdir()
    monkeypatch.setenv("STELLARIS_WORKSHOP", str(override_ws))
    paths2 = discover_paths(config_path=cfg)
    assert paths2.workshop_dir == override_ws


def test_classify_supported_version_four_states():
    assert classify_supported_version("v4.5.*", "4.5") == "compatible"
    assert classify_supported_version("4.5.4", "4.5") == "compatible"
    assert classify_supported_version("v4.4.*", "4.5") == "older"
    assert classify_supported_version("v4.6.2", "4.5") == "newer"
    assert classify_supported_version("v4.*", "4.5") == "invalid"
    assert classify_supported_version("not-a-version", "4.5") == "invalid"
```

- [ ] **Step 3: Run test to verify it fails**

Run: `pip install -e ".[dev]" && pytest tests/test_env.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'stellaris_codex.formats.vdf'`

- [ ] **Step 4: Implement `stellaris_codex/model/types.py`, `stellaris_codex/formats/vdf.py`, and `stellaris_codex/env.py`**

```python
# stellaris_codex/model/types.py
from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class GameVersionInfo:
    version: str
    raw_version: str
    mods_compatibility_version: str


@dataclass(frozen=True)
class StellarisPaths:
    game_dir: Path | None
    user_dir: Path | None
    workshop_dir: Path | None
    appworkshop_acf: Path | None = None
    game_version: GameVersionInfo | None = None
    errors: list[str] = field(default_factory=list)


@dataclass
class ModDescriptor:
    registry_id: str
    name: str
    supported_version: str = ""
    remote_file_id: str | None = None
    tags: list[str] = field(default_factory=list)
    picture: str | None = None
    version: str | None = None
    path: Path | None = None
    archive: Path | None = None
    replace_path: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    parse_warnings: list[str] = field(default_factory=list)
    version_status: Literal["compatible", "older", "newer", "invalid", "unknown"] = "unknown"


@dataclass
class PlaysetItem:
    type: Literal["mod", "separator"]
    registry_id: str | None = None
    enabled: bool = True
    note: str = ""
    id: str | None = None
    title: str | None = None
    collapsed: bool = False
    color: str | None = None


@dataclass
class Playset:
    slug: str
    name: str
    source: str
    updated_at: str
    items: list[PlaysetItem] = field(default_factory=list)


@dataclass(frozen=True)
class ObjectDef:
    object_id: str
    kind: str
    start_line: int
    end_line: int
    normalized_hash: str


@dataclass(frozen=True)
class FileEntry:
    relpath: str       # normalized lowercase POSIX relative path
    display_path: str  # original-case POSIX relative path
    size: int
    mtime_ns: int
    sha256: str
    objects: tuple[ObjectDef, ...] = ()


@dataclass(frozen=True)
class ProvenanceEntry:
    layer_index: int
    mod_name: str
    registry_id: str
    relpath: str
    start_line: int | None
    end_line: int | None
    status: Literal["winner", "overridden", "shadowed_by_file", "suppressed_by_replace_path"]
    normalized_hash: str | None = None


@dataclass(frozen=True)
class ConflictRecord:
    conflict_id: str
    tier: Literal["file", "object"]
    scope: Literal["mod_conflict", "vanilla_override", "vanilla_wins", "additive_merge", "duplicate_ok"]
    rule: str
    category: str
    key: str
    resolution_reason: str
    identical: bool
    winner_layer: int
    losing_layers: tuple[int, ...]
    timeline: tuple[ProvenanceEntry, ...]
```

Implement `stellaris_codex/formats/vdf.py` (recursive-descent Valve VDF parser handling quoted keys/values, escaped characters, `{ ... }`, and `//` line comments) and `stellaris_codex/env.py` (CLI/env/config/OS discovery, Windows `ctypes` `SHGetFolderPathW(0, 5, 0, 0, buf)` Known Folder for `Documents`, Windows registry `winreg` + `libraryfolders.vdf` lookup for AppID `281990`, Linux native/Flatpak/Proton + macOS paths, `read_game_version`, and `classify_supported_version` matching `v?<major>.<minor>(?:.(?:\d+|\*))?` and treating `v4.*` or unparseable strings as `"invalid"`).

- [ ] **Step 5: Run tests & commit**

Run: `pytest tests/test_env.py -v`
Expected: PASS (3 passed)

```bash
git add pyproject.toml LICENSE NOTICE.md config.example.json run.py stellaris_codex/__init__.py stellaris_codex/__main__.py stellaris_codex/model/__init__.py stellaris_codex/model/types.py stellaris_codex/formats/__init__.py stellaris_codex/formats/vdf.py stellaris_codex/env.py tests/test_env.py
git commit -m "feat: add core types, VDF parser, packaging, and cross-platform discovery"
```

---

### Task 2: Paradox Formats — `.mod` Descriptors, Clausewitz `.txt` Extractor & Recursive `.yml` Localisation

**Files:**
- Create: `stellaris_codex/formats/descriptor.py`, `stellaris_codex/formats/clausewitz.py`, `stellaris_codex/formats/localisation.py`
- Test: `tests/test_formats.py`

**Interfaces:**
- Consumes: `stellaris_codex.model.types.ModDescriptor`, `ObjectDef`
- Produces:
  - `stellaris_codex.formats.descriptor`: `parse_descriptor_file(mod_file: Path, user_dir: Path | None = None, compat_version: str | None = None) -> ModDescriptor`, `discover_descriptors(user_dir: Path, compat_version: str | None = None) -> list[ModDescriptor]`
  - `stellaris_codex.formats.clausewitz`: `extract_clausewitz_objects(text: str, relpath: str) -> tuple[list[ObjectDef], list[str]]`
  - `stellaris_codex.formats.localisation`: `parse_localisation_yml(text: str, relpath: str) -> tuple[list[ObjectDef], list[str]]`

- [ ] **Step 1: Write the failing tests in `tests/test_formats.py`**

```python
from pathlib import Path
from stellaris_codex.formats.descriptor import parse_descriptor_file
from stellaris_codex.formats.clausewitz import extract_clausewitz_objects
from stellaris_codex.formats.localisation import parse_localisation_yml


def test_parse_descriptor_fields_and_replace_path(tmp_path: Path):
    mod_dir = tmp_path / "mod"
    mod_dir.mkdir()
    desc = mod_dir / "ugc_123.mod"
    desc.write_text(
        'name="Test Mod"\n'
        'path="C:/mods/test_mod"\n'
        'remote_file_id="123"\n'
        'picture="thumb.png"\n'
        'supported_version="v4.5.*"\n'
        'replace_path="common/buildings"\n'
        'dependencies={ "UI Overhaul" }\n'
        'tags={ "Balance" "Gameplay" }\n',
        encoding="utf-8",
    )
    parsed = parse_descriptor_file(desc, user_dir=tmp_path, compat_version="4.5")
    assert parsed.registry_id == "mod/ugc_123.mod"
    assert parsed.name == "Test Mod"
    assert parsed.remote_file_id == "123"
    assert parsed.picture == "thumb.png"
    assert parsed.replace_path == ["common/buildings"]
    assert parsed.dependencies == ["UI Overhaul"]
    assert parsed.version_status == "compatible"


def test_clausewitz_events_defines_and_identical_hash():
    ev_text = '''namespace = mymod
# comment ignored in hash
country_event = {
    id = mymod.1
    title = "mymod.1.name"
}
inline_script = { script = something }
carrier_event = {
    id = mymod.2
}
'''
    objs, warns = extract_clausewitz_objects(ev_text, "events/mymod_events.txt")
    assert warns == []
    assert [o.object_id for o in objs] == ["mymod.1", "mymod.2"]
    assert objs[0].kind == "country_event"

    a_objs, _ = extract_clausewitz_objects("NGameplay = {\n  # c1\n  MAX_TRAITS = 5\n}\n", "common/defines/00_defines.txt")
    b_objs, _ = extract_clausewitz_objects("NGameplay = {\n\tMAX_TRAITS = 5 # c2\n}\n", "common/defines/00_defines.txt")
    assert a_objs[0].object_id == "NGameplay.MAX_TRAITS"
    assert a_objs[0].normalized_hash == b_objs[0].normalized_hash


def test_clausewitz_scripted_variables_scoping():
    text = "@cost = 100\nbuilding_lab = { cost = @cost }\n"
    b_objs, _ = extract_clausewitz_objects(text, "common/buildings/00_labs.txt")
    assert [o.object_id for o in b_objs] == ["building_lab"]

    sv_objs, _ = extract_clausewitz_objects(text, "common/scripted_variables/00_vars.txt")
    assert [o.object_id for o in sv_objs] == ["@cost", "building_lab"]


def test_parse_localisation_yml_bom_and_version_tag():
    yml = '\ufeffl_english:\n tech_lasers:0 "Red Lasers"\n tech_shields "Shields" # trailing\n'
    objs, warns = parse_localisation_yml(yml, "localisation/english/name_lists/test_l_english.yml")
    assert warns == []
    assert [o.object_id for o in objs] == ["tech_lasers", "tech_shields"]
```

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_formats.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `descriptor.py`, `clausewitz.py`, and `localisation.py`**

Key implementation details:
- `descriptor.py`: Parse `key="val"`, `replace_path="..."` (can repeat), `tags={ ... }`, `dependencies={ ... }`. Resolve relative `archive=` against `user_dir`; validate target existence and record non-fatal `parse_warnings` if missing. `discover_descriptors()` scans `user_dir / "mod/*.mod"`.
- `clausewitz.py`: Pure-Python tokenizer emitting `(kind, value, line)` tokens while skipping `#` comments. Walk top-level statements at brace depth 0:
  - In `common/defines/*.txt`: descend one brace level inside `NGroup = { ... }` and emit `NGroup.KEY` (`kind = NGroup`) with per-key `start_line..end_line` and SHA-256 of its tokens.
  - In `events/*.txt`: skip `namespace` and `inline_script`; for blocks whose keyword is `"event"` or ends with `"_event"`, scan top-level tokens inside the block for `id = <value>` and emit `object_id = <value>` (warning if missing).
  - Elsewhere (`common/*`): skip `@var = ...` unless `relpath.startswith("common/scripted_variables/")`; emit `key = { ... }` (and `@var = ...` in `scripted_variables/`) with SHA-256 of normalized tokens.
- `localisation.py`: Strip UTF-8 BOM, skip `l_english:` header and `#` comments, match `^\s*([A-Za-z0-9_.\-@]+)(?::\d*)?\s+"((?:[^"\\]|\\.)*)"`, emit `ObjectDef(object_id=key, kind="loca", start_line=ln, end_line=ln, normalized_hash=sha256(val))`.

- [ ] **Step 4: Run tests & commit**

Run: `pytest tests/test_formats.py -v`
Expected: PASS (4 passed)

```bash
git add stellaris_codex/formats/descriptor.py stellaris_codex/formats/clausewitz.py stellaris_codex/formats/localisation.py tests/test_formats.py
git commit -m "feat: add descriptor, Clausewitz block, and localisation parsers"
```

---

### Task 3: Complete Stellaris Wiki Folder Rules, Incremental Cache (`CACHE_VERSION = 1`), Tier 1 VFS & Tier 2 Conflict Resolver

**Files:**
- Create: `stellaris_codex/index/__init__.py`, `stellaris_codex/index/rules.py`, `stellaris_codex/index/cache.py`, `stellaris_codex/index/vfs.py`, `stellaris_codex/index/resolver.py`
- Test: `tests/test_resolver.py`

**Interfaces:**
- Consumes: `ModDescriptor`, `FileEntry`, `ObjectDef`, `ConflictRecord`, `ProvenanceEntry`, `extract_clausewitz_objects`, `parse_localisation_yml`
- Produces:
  - `stellaris_codex.index.rules`: `RuleSpec(rule: str, notes: str = "")`, `lookup_folder_rule(relpath: str, compat_version: str | None = None) -> tuple[str, RuleSpec]`
  - `stellaris_codex.index.cache`: `CACHE_VERSION = 1`, `LayerManifest`, `build_or_load_layer_manifest(cache_dir: Path, layer_key: str, root_path: Path | None, archive_path: Path | None, force_rebuild: bool = False) -> tuple[LayerManifest, list[str]]`
  - `stellaris_codex.index.vfs`: `VfsLayerInput`, `VfsPlan`, `build_vfs_plan(layers: list[VfsLayerInput]) -> VfsPlan`
  - `stellaris_codex.index.resolver`: `WorldIndex`, `resolve_world_index(layers: list[VfsLayerInput], compat_version: str | None = None) -> WorldIndex`, `read_layer_lines(layer: VfsLayerInput, relpath: str, start_line: int | None, end_line: int | None) -> str`

- [ ] **Step 1: Write the failing tests in `tests/test_resolver.py`**

```python
import zipfile
from pathlib import Path
from stellaris_codex.index.rules import lookup_folder_rule
from stellaris_codex.index.cache import build_or_load_layer_manifest
from stellaris_codex.index.resolver import resolve_world_index, VfsLayerInput


def _make_layer(tmp_path: Path, name: str, idx: int, files: dict[str, str], replace_paths: list[str] | None = None) -> VfsLayerInput:
    root = tmp_path / name
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    manifest, warns = build_or_load_layer_manifest(tmp_path / ".cache", f"layer_{name}", root, None)
    assert warns == []
    return VfsLayerInput(
        layer_index=idx,
        registry_id=name,
        mod_name=name,
        root_path=root,
        archive_path=None,
        replace_paths=tuple(replace_paths or []),
        manifest=manifest,
    )


def test_rules_longest_prefix_and_version_aware_traits():
    _, spec_civics = lookup_folder_rule("common/governments/civics/00_civics.txt", "4.5")
    _, spec_auth = lookup_folder_rule("common/governments/authorities/00_auth.txt", "4.5")
    _, spec_traits_45 = lookup_folder_rule("common/traits/00_traits.txt", "4.5")
    _, spec_traits_46 = lookup_folder_rule("common/traits/00_traits.txt", "4.6")
    _, spec_loc_rep = lookup_folder_rule("localisation/replace/my_l_english.yml", "4.5")
    _, spec_unk = lookup_folder_rule("common/some_future_folder/foo.txt", "4.5")
    assert spec_civics.rule == "LIOS"
    assert spec_auth.rule == "FIOS"
    assert spec_traits_45.rule == "FIOS"
    assert spec_traits_46.rule == "LIOS"
    assert spec_loc_rep.rule == "LOCA_REPLACE"
    assert spec_unk.rule == "UNKNOWN_DEFAULT"


def test_shadowed_file_excluded_from_tier2_and_vanilla_wins_scope(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/buildings/00_b.txt": "b_lab = { cost = 100 }\n",
        "common/component_templates/00_comp.txt": "comp_laser = { power = -5 }\n",
    })
    mod_a = _make_layer(tmp_path, "ModA", 1, {
        "common/buildings/00_b.txt": "b_lab = { cost = 200 }\n",
        "common/component_templates/zz_comp.txt": "comp_laser = { power = -10 }\n",
    })
    mod_b = _make_layer(tmp_path, "ModB", 2, {
        "common/buildings/00_b.txt": "b_lab = { cost = 300 }\n",
    })
    idx = resolve_world_index([vanilla, mod_a, mod_b], compat_version="4.5")

    # Tier 1 file conflict on common/buildings/00_b.txt: ModB (layer 2) wins; ModA is shadowed_by_file so no Tier 2 object conflict is emitted for b_lab
    obj_ids = {c.key for c in idx.conflicts if c.tier == "object"}
    assert "b_lab" not in obj_ids
    file_c = next(c for c in idx.conflicts if c.tier == "file" and c.key == "common/buildings/00_b.txt")
    assert file_c.winner_layer == 2
    assert file_c.rule == "LOAD_ORDER"

    # FIOS on common/component_templates: Vanilla 00_comp.txt beats ModA zz_comp.txt -> scope == vanilla_wins
    comp_c = next(c for c in idx.conflicts if c.tier == "object" and c.key == "comp_laser")
    assert comp_c.rule == "FIOS"
    assert comp_c.winner_layer == 0
    assert comp_c.scope == "vanilla_wins"


def test_file_scoped_at_vars_do_not_conflict_across_buildings(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/buildings/00_a.txt": "@cost = 10\nb_1 = { cost = @cost }\n",
        "common/scripted_variables/00_v.txt": "@global = 1\n",
    })
    mod_a = _make_layer(tmp_path, "ModA", 1, {
        "common/buildings/zz_b.txt": "@cost = 20\nb_2 = { cost = @cost }\n",
        "common/scripted_variables/zz_v.txt": "@global = 2\n",
    })
    idx = resolve_world_index([vanilla, mod_a], compat_version="4.5")
    keys = {c.key for c in idx.conflicts if c.tier == "object"}
    assert "@cost" not in keys
    assert "@global" in keys


def test_non_recursive_replace_path_and_zip_archive(tmp_path: Path):
    vanilla = _make_layer(tmp_path, "Vanilla", 0, {
        "common/buildings/00_b.txt": "b_old = {}\n",
        "common/buildings/sub/00_sub.txt": "b_sub = {}\n",
    })
    zip_path = tmp_path / "mod_zip.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("common/buildings/99_new.txt", "b_new = {}\n")
    manifest, _ = build_or_load_layer_manifest(tmp_path / ".cache", "layer_Zip", None, zip_path)
    mod_zip = VfsLayerInput(1, "mod/zip.mod", "ZipMod", None, zip_path, ("common/buildings",), manifest)

    idx = resolve_world_index([vanilla, mod_zip], compat_version="4.5")
    # 00_b.txt suppressed by replace_path; sub/00_sub.txt untouched
    rp = [c for c in idx.conflicts if c.rule == "REPLACE_PATH"]
    assert len(rp) == 1 and rp[0].key == "common/buildings/00_b.txt"
    assert "common/buildings/sub/00_sub.txt" in idx.active_files
```

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_resolver.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `rules.py`, `cache.py`, `vfs.py`, and `resolver.py`**

Include the complete Stellaris Wiki `common/*` folder rules table in `rules.py` (all ~150+ documented `common/*` folders, longest-prefix matching, `common/governments` + `common/governments/civics` vs `authorities`, all 12 `FIOS` folders including `events`, `component_sets`, `component_templates`, `event_chains`, `global_ship_designs`, `governments/authorities`, `scripted_loc`, `scripted_variables`, `ship_behaviors`, `solar_system_initializers`, `special_projects`, `start_screen_messages`, `MERGE`, `DUPL`, `LOCA_REPLACE`/`LOCA_ORDINARY`, `FILE_ONLY`, `UNKNOWN_DEFAULT`, and `modsCompatibilityVersion`-aware `common/traits`).

- [ ] **Step 4: Run tests & commit**

Run: `pytest tests/test_resolver.py -v`
Expected: PASS (4 passed)

```bash
git add stellaris_codex/index/__init__.py stellaris_codex/index/rules.py stellaris_codex/index/cache.py stellaris_codex/index/vfs.py stellaris_codex/index/resolver.py tests/test_resolver.py
git commit -m "feat: add Stellaris folder rules, incremental cache, VFS, and two-tier conflict resolver"
```

---

### Task 4: Playset Store, Paradox Launcher Sync & Steam Workshop Client

**Files:**
- Create: `stellaris_codex/playsets/__init__.py`, `stellaris_codex/playsets/store.py`, `stellaris_codex/playsets/paradox_sync.py`, `stellaris_codex/playsets/steam_api.py`
- Test: `tests/test_playsets_sync.py`, `tests/test_steam_api.py`

**Interfaces:**
- Consumes: `Playset`, `PlaysetItem`, `ModDescriptor`, `parse_vdf`
- Produces:
  - `stellaris_codex.playsets.store`: `validate_slug(slug: str) -> str`, `PlaysetStore(root: Path)` (`list_playsets`, `get_playset`, `save_playset`, `delete_playset`, `export_paradox_json`, `import_paradox_json`)
  - `stellaris_codex.playsets.paradox_sync`: `get_paradox_process_status() -> dict[str, bool]`, `list_sqlite_playsets(user_dir: Path) -> list[dict]`, `import_from_sqlite(user_dir: Path, playset_id: str | None = None, slug: str | None = None) -> Playset`, `import_from_dlc_load(user_dir: Path, name: str = "Imported dlc_load", slug: str = "imported-dlc-load") -> Playset`, `has_unapplied_changes(playset: Playset, user_dir: Path) -> bool`, `apply_playset_to_paradox(playset: Playset, user_dir: Path, force_check_processes: bool = True) -> dict`
  - `stellaris_codex.playsets.steam_api`: `SteamWorkshopClient(cache_path: Path)`, `extract_collection_id(raw: str) -> str`

- [ ] **Step 1: Write the failing tests in `tests/test_playsets_sync.py` and `tests/test_steam_api.py`**

```python
# tests/test_playsets_sync.py
import json, sqlite3, pytest
from pathlib import Path
from stellaris_codex.model.types import Playset, PlaysetItem
from stellaris_codex.playsets.store import PlaysetStore, validate_slug
from stellaris_codex.playsets.paradox_sync import apply_playset_to_paradox, ParadoxRunningError, SchemaMismatchError


def _init_mock_sqlite(db_path: Path):
    con = sqlite3.connect(db_path)
    con.executescript('''
        CREATE TABLE playsets (id CHAR(36) PRIMARY KEY, name TEXT, isActive BOOLEAN, loadOrder TEXT, createdOn INTEGER NOT NULL);
        CREATE TABLE mods (id CHAR(36) PRIMARY KEY, gameRegistryId TEXT, displayName TEXT);
        CREATE TABLE playsets_mods (playsetId CHAR(36), modId CHAR(36), enabled BOOLEAN, position INTEGER);
        INSERT INTO mods VALUES ('m1', 'mod/ugc_100.mod', 'Mod One'), ('m2', 'mod/ugc_200.mod', 'Mod Two');
        INSERT INTO playsets VALUES ('p1', 'Old', 1, NULL, 1700000000000);
        INSERT INTO playsets_mods VALUES ('p1', 'm1', 1, 0);
    ''')
    con.commit()
    con.close()


def test_slug_validation_and_json_roundtrip(tmp_path: Path):
    with pytest.raises(ValueError):
        validate_slug("../evil")
    store = PlaysetStore(tmp_path / "playsets")
    ps = Playset("main-pack", "Main Pack", "manual", "2026-12-13T00:00:00Z", [
        PlaysetItem(type="separator", id="s1", title="Core"),
        PlaysetItem(type="mod", registry_id="mod/ugc_100.mod", enabled=True),
        PlaysetItem(type="mod", registry_id="mod/local_only.mod", enabled=True),
    ])
    store.save_playset(ps)
    exported, warnings = store.export_paradox_json(ps, {"mod/ugc_100.mod": ("100", "Mod One"), "mod/local_only.mod": (None, "Local")})
    assert exported["name"] == "Main Pack"
    assert len(exported["mods"]) == 1 and exported["mods"][0]["steamId"] == "100"
    assert len(warnings) == 1


def test_apply_to_paradox_sqlite_epoch_ms_and_schema_guard(tmp_path: Path, monkeypatch):
    user_dir = tmp_path / "user"
    user_dir.mkdir()
    (user_dir / "dlc_load.json").write_text(json.dumps({"disabled_dlcs": ["dlc/x.dlc"], "enabled_mods": []}), encoding="utf-8")
    _init_mock_sqlite(user_dir / "launcher-v2.sqlite")

    ps = Playset("custom", "Custom Pack", "manual", "2026-12-13T00:00:00Z", [
        PlaysetItem(type="separator", id="s1", title="Top"),
        PlaysetItem(type="mod", registry_id="mod/ugc_200.mod", enabled=True),
        PlaysetItem(type="mod", registry_id="mod/ugc_100.mod", enabled=False),
    ])
    monkeypatch.setattr("stellaris_codex.playsets.paradox_sync.get_paradox_process_status", lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False})
    apply_playset_to_paradox(ps, user_dir)

    assert (user_dir / "dlc_load.json.codex.bak").exists()
    assert (user_dir / "launcher-v2.sqlite.codex.bak").exists()
    dlc = json.loads((user_dir / "dlc_load.json").read_text(encoding="utf-8"))
    assert dlc["enabled_mods"] == ["mod/ugc_200.mod"]
    assert dlc["disabled_dlcs"] == ["dlc/x.dlc"]

    con = sqlite3.connect(user_dir / "launcher-v2.sqlite")
    row = con.execute("SELECT name, isActive, loadOrder, createdOn FROM playsets WHERE name='Custom Pack'").fetchone()
    assert row[1] == 1 and row[2] == "custom" and isinstance(row[3], int) and row[3] > 1_000_000_000_000
    pm = con.execute("SELECT modId, enabled, position FROM playsets_mods WHERE playsetId=(SELECT id FROM playsets WHERE name='Custom Pack') ORDER BY position").fetchall()
    assert pm == [("m2", 1, 0), ("m1", 0, 1)]
    con.close()

    # Running process guard -> ParadoxRunningError
    monkeypatch.setattr("stellaris_codex.playsets.paradox_sync.get_paradox_process_status", lambda: {"stellaris_running": True, "launcher_running": False, "blocked_apply": True})
    with pytest.raises(ParadoxRunningError):
        apply_playset_to_paradox(ps, user_dir)

    # Schema guard -> SchemaMismatchError
    con = sqlite3.connect(user_dir / "launcher-v2.sqlite")
    con.execute("DROP TABLE playsets_mods")
    con.execute("CREATE TABLE playsets_mods (playsetId CHAR(36), modId CHAR(36))")
    con.commit()
    con.close()
    monkeypatch.setattr("stellaris_codex.playsets.paradox_sync.get_paradox_process_status", lambda: {"stellaris_running": False, "launcher_running": False, "blocked_apply": False})
    with pytest.raises(SchemaMismatchError):
        apply_playset_to_paradox(ps, user_dir)
```

```python
# tests/test_steam_api.py
from pathlib import Path
import httpx
from stellaris_codex.playsets.steam_api import SteamWorkshopClient, extract_collection_id


def test_steam_batch_collection_and_offline_fallback(tmp_path: Path):
    assert extract_collection_id("https://steamcommunity.com/sharedfiles/filedetails/?id=123456789") == "123456789"
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, request.content.decode()))
        if "GetPublishedFileDetails" in request.url.path:
            return httpx.Response(200, json={"response": {"publishedfiledetails": [{"publishedfileid": "100", "title": "Mod 100", "time_updated": 1700000100, "description": "desc"}]}})
        return httpx.Response(200, json={"response": {"collectiondetails": [{"result": 1, "children": [{"publishedfileid": "100"}]}]}})

    client = SteamWorkshopClient(tmp_path / "steam_meta.json", transport=httpx.MockTransport(handler))
    res = client.fetch_published_file_details([str(i) for i in range(105)])
    assert len(calls) == 2  # 100 + 5 chunking
    assert res["100"]["title"] == "Mod 100"
    col = client.fetch_collection_details("999")
    assert col == ["100"]
```

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_playsets_sync.py tests/test_steam_api.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `store.py`, `paradox_sync.py`, and `steam_api.py`**

Implement `PlaysetStore` (atomic JSON saves, slug regex `^[a-z0-9][a-z0-9_-]*$`, Paradox/Irony JSON import/export), `paradox_sync.py` (process guard, `PRAGMA table_info` schema guard, `.codex.bak` backups, atomic `dlc_load.json`, transactional `launcher-v2.sqlite` with `int(time.time() * 1000)` `createdOn`), and `SteamWorkshopClient` (keyless `ISteamRemoteStorage` HTTP calls with `.stellariscodex_cache/steam_meta.json` persistence and offline fallback).

- [ ] **Step 4: Run tests & commit**

Run: `pytest tests/test_playsets_sync.py tests/test_steam_api.py -v`
Expected: PASS

```bash
git add stellaris_codex/playsets/__init__.py stellaris_codex/playsets/store.py stellaris_codex/playsets/paradox_sync.py stellaris_codex/playsets/steam_api.py tests/test_playsets_sync.py tests/test_steam_api.py
git commit -m "feat: add playset store, Paradox sync with process/schema guards, and Steam client"
```

---

### Task 5: FastAPI REST API & CLI

**Files:**
- Create: `stellaris_codex/api/__init__.py`, `stellaris_codex/api/app.py`, `stellaris_codex/cli.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `discover_paths`, `discover_descriptors`, `build_or_load_layer_manifest`, `resolve_world_index`, `read_layer_lines`, `PlaysetStore`, `paradox_sync.*`, `SteamWorkshopClient`
- Produces:
  - `stellaris_codex.api.app`: `CodexState`, `create_app(paths: StellarisPaths | None = None, data_root: Path | None = None, force_rebuild: bool = False) -> FastAPI`
  - `stellaris_codex.cli`: `main(argv: list[str] | None = None) -> int`

- [ ] **Step 1: Write the failing test in `tests/test_api.py`**

```python
import json
from pathlib import Path
from fastapi.testclient import TestClient
from stellaris_codex.api.app import create_app
from stellaris_codex.env import discover_paths


def test_mod_detail_query_param_with_slash_and_slug_traversal_rejected(tmp_path: Path):
    game = tmp_path / "game"
    user = tmp_path / "user"
    (game / "common" / "buildings").mkdir(parents=True)
    (game / "launcher-settings.json").write_text(json.dumps({"version": "4.5.4", "rawVersion": "v4.5.4", "modsCompatibilityVersion": "4.5"}), encoding="utf-8")
    (game / "common" / "buildings" / "00_b.txt").write_text("b_1 = { cost = 100 }\n", encoding="utf-8")

    mod_root = tmp_path / "ws" / "683230077"
    (mod_root / "common" / "buildings").mkdir(parents=True)
    (mod_root / "common" / "buildings" / "zz_b.txt").write_text("b_1 = { cost = 200 }\n", encoding="utf-8")
    (user / "mod").mkdir(parents=True)
    (user / "mod" / "ugc_683230077.mod").write_text(
        f'name="NSC3"\npath="{mod_root.as_posix()}"\nremote_file_id="683230077"\nsupported_version="v4.5.*"\n',
        encoding="utf-8",
    )
    (user / "dlc_load.json").write_text(json.dumps({"disabled_dlcs": [], "enabled_mods": ["mod/ugc_683230077.mod"]}), encoding="utf-8")

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=tmp_path / "data")
    client = TestClient(app)

    status = client.get("/api/status").json()
    assert status["active_mods"] == 1
    assert status["vanilla_overrides"] >= 1

    r = client.get("/api/mods/detail", params={"registry_id": "mod/ugc_683230077.mod"})
    assert r.status_code == 200
    assert r.json()["name"] == "NSC3"

    bad = client.get("/api/playsets/..%2Fevil")
    assert bad.status_code in (400, 404, 422)

    conflicts = client.get("/api/conflicts", params={"scope": "vanilla_override"}).json()
    assert len(conflicts["items"]) == 1
    cid = conflicts["items"][0]["conflict_id"]
    diff = client.get(f"/api/conflicts/{cid}/diff", params={"left_layer": 0, "right_layer": 1})
    assert diff.status_code == 200
    assert "cost = 100" in diff.json()["left_text"]
    assert "cost = 200" in diff.json()["right_text"]
```

- [ ] **Step 2: Run test to verify failure**

Run: `pytest tests/test_api.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `stellaris_codex/api/app.py` and `stellaris_codex/cli.py`**

Implement all 21 REST routes from Spec Section 9 (`/api/status`, `/api/system/paradox-status`, `/api/reindex`, `/api/launch`, `/api/playsets*`, `/api/mods`, `/api/mods/detail`, `/api/steam/refresh`, `/api/conflicts`, `/api/conflicts/{conflict_id}/diff`), `409 Conflict` when `apply` is called while Stellaris/Launcher is running, `400`/`404` on invalid slugs or unknown `WorldIndex` layers, and static SPA fallback serving from `stellaris_codex/static/` when present. Implement `cli.py` with `--check`, `--rebuild`, `--no-open`, `--host` (`127.0.0.1`), `--port` (`8765`, auto-picking next free port), `--game-dir`, `--user-dir`, and `--workshop-dir`.

- [ ] **Step 4: Run tests & commit**

Run: `pytest tests/test_api.py -v`
Expected: PASS

```bash
git add stellaris_codex/api/__init__.py stellaris_codex/api/app.py stellaris_codex/cli.py tests/test_api.py
git commit -m "feat: add FastAPI REST endpoints and CLI entrypoint"
```

---

### Task 6: Web UI — Vite/React/TS/Tailwind Setup, API Client, Top Bar, `LoadOrderView` & `ModInspectorDrawer`

**Files:**
- Create: `web/package.json`, `web/tsconfig.json`, `web/vite.config.ts`, `web/index.html`, `web/src/main.tsx`, `web/src/styles.css`, `web/src/App.tsx`, `web/src/api/types.ts`, `web/src/api/client.ts`, `web/src/components/TopBar.tsx`, `web/src/components/ImportModal.tsx`, `web/src/components/ModInspectorDrawer.tsx`, `web/src/views/LoadOrderView.tsx`

**Interfaces:**
- Consumes: All REST endpoints from Task 5 (`/api/status`, `/api/system/paradox-status`, `/api/playsets*`, `/api/mods*`, `/api/steam/refresh`, `/api/launch`, `/api/reindex`)
- Produces: Typed TypeScript API client, `LoadOrderView` (drag-reorder + move up/down/top/bottom + collapsible separators + filters + version/stale/warning badges + Paradox/Collection/JSON import modals), `ModInspectorDrawer`, and `TopBar` (polling `/api/system/paradox-status` every 3s while tab is visible, unapplied-changes indicator).

- [ ] **Step 1: Initialize `web/` (`package.json`, `tsconfig.json`, `vite.config.ts`, `index.html`) and install dependencies**

Configure `vite.config.ts` with `build.outDir = "../stellaris_codex/static"`, `emptyOutDir = true`, and dev proxy `/api -> http://127.0.0.1:8765`. Run `cd web && npm install`.

- [ ] **Step 2: Write `web/src/api/types.ts` and `web/src/api/client.ts`**

Define TypeScript interfaces matching all FastAPI JSON payloads (`StatusResponse`, `ParadoxStatus`, `PlaysetSummary`, `PlaysetDetail`, `PlaysetItemDto`, `ModSummary`, `ModDetail`, `ConflictRecordDto`, `ConflictDiffResponse`) and typed `fetch` wrappers.

- [ ] **Step 3: Implement `TopBar.tsx`, `ImportModal.tsx`, `ModInspectorDrawer.tsx`, `LoadOrderView.tsx`, and `App.tsx` shell**

Implement drag-and-drop mod/separator reordering, collapsible section separators (create/rename/color/delete), version badges (`compatible` / `Outdated` / `Newer Version` / `Invalid Version`), `Stale Download` and `Warning` pills, `has_unapplied_changes` indicator, and `ModInspectorDrawer` with jump-to-conflicts.

- [ ] **Step 4: Type-check & commit**

Run: `cd web && npx tsc --noEmit`
Expected: PASS (exit 0)

```bash
git add web/
git commit -m "feat(web): add Vite/React shell, TopBar, LoadOrderView, and ModInspectorDrawer"
```

---

### Task 7: Web UI — `ConflictsView`, `ConflictDiffDrawer` & Production Static Build

**Files:**
- Create: `web/src/views/ConflictsView.tsx`, `web/src/components/ConflictDiffDrawer.tsx`
- Modify: `web/src/App.tsx`
- Generate: `stellaris_codex/static/`

**Interfaces:**
- Consumes: `GET /api/conflicts`, `GET /api/conflicts/{conflict_id}/diff`, `ModInspectorDrawer` mod-filter handoff
- Produces: Complete `ConflictsView` + `ConflictDiffDrawer` and compiled `stellaris_codex/static/` bundle.

- [ ] **Step 1: Implement `ConflictsView.tsx` and `ConflictDiffDrawer.tsx`, and wire into `App.tsx`**

- `ConflictsView`: Paginated list defaulting to `scope="mod_conflict"` and `hide_identical=true`, with filters for **Scope** (`mod_conflict`, `vanilla_override`, `vanilla_wins`, `additive_merge`, `duplicate_ok`, `all`), **Tier** (`all`, `file`, `object`), **Rule** (`LOAD_ORDER`, `LIOS`, `FIOS`, `REPLACE_PATH`, `LOCA_REPLACE`, `LOCA_ORDINARY`, `MERGE`, `DUPL`, `UNKNOWN_DEFAULT`), **Category**, **Mod**, and **Search**. Displays **"Why This Won"** badges on every row.
- `ConflictDiffDrawer`: Ordered provenance timeline (`winner`, `overridden`, `shadowed_by_file`, `suppressed_by_replace_path`) + layer selectors + unified/side-by-side line-span diff viewer.

- [ ] **Step 2: Type-check and build production bundle into `stellaris_codex/static/`**

Run: `cd web && npx tsc --noEmit && npm run build`
Expected: PASS, generating `stellaris_codex/static/index.html` and `stellaris_codex/static/assets/*`.

- [ ] **Step 3: Commit**

```bash
git add web/ stellaris_codex/static/
git commit -m "feat(web): add ConflictsView, ConflictDiffDrawer, and compiled static bundle"
```

---

### Task 8: `README.md` Documentation & End-to-End Verification

**Files:**
- Create: `README.md`

**Interfaces:**
- Consumes: All implemented CLI flags, config keys, endpoints, and Stellaris override rules from Tasks 1–7.
- Produces: Public-release-ready `README.md` covering installation, CLI flags, `config.json`, Stellaris load order vs. FIOS/LIOS/MERGE/DUPL override semantics, playsets & separators, Paradox Launcher sync + safety guard, Steam Workshop collection import, development/testing, and Gemini author + GLM external review + Irony/Stellaris Wiki acknowledgements.

- [ ] **Step 1: Write `README.md`**

Cover every section listed in Spec Section 2 cleanly and accurately, verified against actual `cli.py` flags and `pyproject.toml` dependencies.

- [ ] **Step 2: Run full verification suite**

1. `pytest -v` (must pass 100% of unit & API tests)
2. `cd web && npx tsc --noEmit && npm run build` (must exit 0)
3. `python run.py --check` (read-only smoke test against local Stellaris install; verify discovered paths, game version, descriptor count, and clean exit 0 without modifying any Paradox files)
4. `git status --short` (confirm no untracked cache/config/playset files leak)

- [ ] **Step 3: Commit `README.md`**

```bash
git add README.md
git commit -m "docs: add comprehensive README for Stellaris Codex"
```
