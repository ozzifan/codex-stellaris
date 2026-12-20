# Object Identity in Type-Named Folders Implementation Plan

> **For agentic workers:** Implement this plan task-by-task using TDD. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Index each component template, ship section and similar block under its own `key` or `name`, so conflicts between individual templates become visible.

**Architecture:** A fixed table in the Clausewitz parser maps nine folders to their block types and identity field. Smart merge re-parses its result under the real folder, so it sees the same identity. The resolver, Patch Builder, API and web UI need no change.

**Tech Stack:** Python 3.11+, pytest, Ruff.

**Spec:** `docs/specs/2026-12-20-template-object-identity-design.md`

**Checked:** the code steps and all tests below were tried in a throwaway copy of `origin/main` at `cd39558`. All tests passed there, except that `test_release_notes.py` and `test_workshop_kit.py` could not run in the copy (missing files) and were run on the unchanged branch instead.

## Global Constraints

- Work on the branch `claude/template-identity`; never push to `main`. Open the PR as a draft.
- `extract_clausewitz_objects(text, relpath) -> tuple[list[ObjectDef], list[str]]` keeps its signature.
- Folder rules and winner selection do not change. `common/inline_scripts` is out of scope.
- No change under `web/` or `stellaris_codex/static/`.
- Never run Codex with write access on the real Stellaris user folder.
- Do not include external workflow-tool or sibling-project names in tracked files or commit messages.

## Review Focus

Each line is pinned by a test in Task 1.

1. **Smart merge on a keyed template.** With only the parser changed, every merge in the nine folders is refused.
2. **The two sides of a merge write `key` and `KEY`.** The merge is still accepted.
3. **A nested `key` before the block's own.** The direct child wins.
4. **Colour blocks (`x = rgb { ... }`) in these folders.** They take a separate path in the parser and are easy to miss.
5. **A cache file from before the update.** It is rebuilt, not reused with the old IDs.

---

## File Structure

- Modify `stellaris_codex/formats/clausewitz.py`: identity table, note constant, lookup, skip handling.
- Modify `stellaris_codex/patch/smart_merge.py`: path used for the re-parse.
- Modify `stellaris_codex/index/cache.py`: cache version.
- Create `tests/test_template_identity.py`.
- Modify `tests/test_smart_merge.py` and `tests/test_resolver.py`: fixtures that use blocks without an identity.
- Modify `CHANGELOG.md` and `README.md`.

---

### Task 1: Identity by field, in the parser and smart merge

The parser and smart merge change together, because a commit with only the parser change breaks merging.

**Files:**
- Modify: `stellaris_codex/formats/clausewitz.py:167-191`, `:270-375`
- Modify: `stellaris_codex/patch/smart_merge.py:10-15`, `:493`
- Modify: `stellaris_codex/index/cache.py:19`
- Modify: `tests/test_smart_merge.py:15-56`, `tests/test_resolver.py:53`, `:57`
- Create: `tests/test_template_identity.py`

**Interfaces (in `formats/clausewitz.py`):**
- `TEMPLATE_IDENTITY_FIELDS: dict[str, tuple[frozenset[str] | None, str]]`: folder to `(block_types_or_none, field_name)` (`None` for `common/scripted_loc` so live misspelled blocks such as `define_text` and `defined_txt` are indexed by `name`).
- `UNIDENTIFIED_BLOCKS_NOTE: str = "not indexed: missing readable identity or unlisted block type"`
- `_extract_direct_child_value(tokens, lbrace_idx, rbrace_idx, field: str, *, ignore_case: bool = False) -> str | None`, replacing `_extract_event_id`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_template_identity.py`:

```python
"""Object identity in folders whose top-level blocks are named after their type."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stellaris_codex.formats.clausewitz import (
    TEMPLATE_IDENTITY_FIELDS,
    UNIDENTIFIED_BLOCKS_NOTE,
    extract_clausewitz_objects,
)
from stellaris_codex.index.cache import build_or_load_layer_manifest
from stellaris_codex.index.resolver import VfsLayerInput, resolve_world_index
from stellaris_codex.patch.smart_merge import assemble_merged_block, build_merge_preview

COMPONENTS = "common/component_templates"
CASES = [
    (folder, block_type, field)
    for folder, (block_types, field) in TEMPLATE_IDENTITY_FIELDS.items()
    for block_type in sorted(block_types)
]


def test_identity_table_matches_spec() -> None:
    assert CASES == [
        (COMPONENTS, "strike_craft_component_template", "key"),
        (COMPONENTS, "utility_component_template", "key"),
        (COMPONENTS, "weapon_component_template", "key"),
        ("common/component_sets", "component_set", "key"),
        ("common/section_templates", "ship_section_template", "key"),
        ("common/message_types", "message_type", "key"),
        ("common/special_projects", "special_project", "key"),
        ("common/global_ship_designs", "ship_design", "name"),
        ("common/ship_behaviors", "ship_behavior", "name"),
        ("common/scripted_loc", "defined_text", "name"),
        ("common/ambient_objects", "ambient_object", "name"),
    ]


@pytest.mark.parametrize(("folder", "block_type", "field"), CASES)
def test_object_id_comes_from_identity_field(folder: str, block_type: str, field: str) -> None:
    text = f'{block_type} = {{\n\tnested = {{ {field} = WRONG }}\n\t{field.upper()} = "Id_1"\n}}\n{block_type} = {{ {field} = Id_2 }}\n'
    objs, warnings = extract_clausewitz_objects(text, f"{folder}/sub/a.txt")
    assert [(o.object_id, o.kind, o.start_line, o.end_line) for o in objs] == [
        ("Id_1", block_type, 1, 4),
        ("Id_2", block_type, 5, 5),
    ]
    assert warnings == []


def test_unidentified_blocks_are_skipped_with_one_note() -> None:
    text = (
        'weapon_component_template = { key = "A" }\n'
        "weapon_component_template = { inline_script = { script = x } }\n"
        'utility_component_template = { key = "" }\n'
        "define_text = { key = B }\n"
        "odd_color = rgb { 1 2 3 }\n"
    )
    objs, warnings = extract_clausewitz_objects(text, f"{COMPONENTS}/a.txt")
    assert [o.object_id for o in objs] == ["A"]
    assert warnings == [f"{COMPONENTS}/a.txt: 4 block(s) {UNIDENTIFIED_BLOCKS_NOTE} (first at line 2)"]


def test_top_level_inline_script_is_skipped_silently() -> None:
    text = "inline_script = { script = x }\nmessage_type = { key = M }\n"
    objs, warnings = extract_clausewitz_objects(text, "common/message_types/a.txt")
    assert [o.object_id for o in objs] == ["M"]
    assert warnings == []


def test_event_id_field_stays_case_sensitive() -> None:
    objs, warnings = extract_clausewitz_objects("country_event = { ID = a.1 }\n", "events/a.txt")
    assert objs == []
    assert len(warnings) == 1


def _layer(tmp_path: Path, name: str, idx: int, filename: str, text: str) -> VfsLayerInput:
    root = tmp_path / name
    path = root / COMPONENTS / filename
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    manifest, _ = build_or_load_layer_manifest(tmp_path / ".cache", name, root, None)
    return VfsLayerInput(idx, name, name, root, None, (), manifest)


def test_resolver_tracks_each_template_by_key(tmp_path: Path) -> None:
    vanilla = _layer(tmp_path, "vanilla", 0, "00_v.txt", "weapon_component_template = { key = A size = small }\nweapon_component_template = { key = B }\n")
    mod = _layer(tmp_path, "mod", 1, "!!_m.txt", "weapon_component_template = { key = A size = large }\nweapon_component_template = { key = NEW }\n")
    index = resolve_world_index([vanilla, mod], compat_version="4.6")
    assert [(c.key, c.rule, c.scope, c.winner_layer) for c in index.conflicts] == [("A", "FIOS", "vanilla_override", 1)]
    assert set(index.winning_objects) == {(COMPONENTS, "A"), (COMPONENTS, "B"), (COMPONENTS, "NEW")}


def test_old_cache_version_is_rebuilt(tmp_path: Path) -> None:
    layer = _layer(tmp_path, "mod", 1, "a.txt", "weapon_component_template = { key = A }\n")
    cache_file = next((tmp_path / ".cache").glob("*.json"))
    data = json.loads(cache_file.read_text(encoding="utf-8"))
    data["cache_version"] = 4
    for item in data["files"].values():
        for obj in item["objects"]:
            obj["object_id"] = "weapon_component_template"
    cache_file.write_text(json.dumps(data), encoding="utf-8")
    manifest, _ = build_or_load_layer_manifest(tmp_path / ".cache", "mod", layer.root_path, None)
    assert [o.object_id for f in manifest.files.values() for o in f.objects] == ["A"]


def _preview(right_key: str, category: str = COMPONENTS):
    block = 'weapon_component_template = {{\n\t{field} = "MISSILE_1"\n\tsize = {size}\n}}\n'
    return build_merge_preview(
        conflict_id="c1", tier="object", rule="FIOS", category=category, object_id="MISSILE_1",
        left_layer=1, right_layer=2,
        left_text=block.format(field="key", size="small"), right_text=block.format(field=right_key, size="large"),
    )


@pytest.mark.parametrize("right_key", ["key", "KEY"])
def test_smart_merge_accepts_keyed_template(right_key: str) -> None:
    preview = _preview(right_key)
    assert preview.supported is True, preview.reason
    objs, _ = extract_clausewitz_objects(preview.default_merged_text, f"{COMPONENTS}/a.txt")
    assert [o.object_id for o in objs] == ["MISSILE_1"]


def test_smart_merge_refuses_dropping_the_identity_field() -> None:
    with pytest.raises(ValueError):
        assemble_merged_block(_preview("key"), {"key": "omit"}, category=COMPONENTS, object_id="MISSILE_1")
```

- [ ] **Step 2: Run them to see them fail**

Run: `pytest tests/test_template_identity.py -q`
Expected: collection error, `cannot import name 'TEMPLATE_IDENTITY_FIELDS'`.

- [ ] **Step 3: Add the table and the constant**

Put both in `formats/clausewitz.py` after `_ONE_CHAR_OPS`:

```python
TEMPLATE_IDENTITY_FIELDS: dict[str, tuple[frozenset[str] | None, str]] = {
    "common/component_templates": (
        frozenset(
            {
                "utility_component_template",
                "weapon_component_template",
                "strike_craft_component_template",
            }
        ),
        "key",
    ),
    "common/component_sets": (frozenset({"component_set"}), "key"),
    "common/section_templates": (frozenset({"ship_section_template"}), "key"),
    "common/message_types": (frozenset({"message_type"}), "key"),
    "common/special_projects": (frozenset({"special_project"}), "key"),
    "common/global_ship_designs": (frozenset({"ship_design"}), "name"),
    "common/ship_behaviors": (frozenset({"ship_behavior"}), "name"),
    "common/scripted_loc": (None, "name"),
    "common/ambient_objects": (frozenset({"ambient_object"}), "name"),
}

UNIDENTIFIED_BLOCKS_NOTE = "not indexed: missing readable identity or unlisted block type"
```

- [ ] **Step 4: Generalise `_extract_event_id`**

```python
def _extract_direct_child_value(
    tokens: list[_Token],
    lbrace_idx: int,
    rbrace_idx: int,
    field: str,
    *,
    ignore_case: bool = False,
) -> str | None:
    """Scan direct children of a `{ ... }` block for `<field> = <value>`."""
    target = field.lower() if ignore_case else field
    depth = 0
    i = lbrace_idx + 1
    while i < rbrace_idx:
        tok = tokens[i]
        if tok.kind == "LBRACE":
            depth += 1
            i += 1
            continue
        if tok.kind == "RBRACE":
            depth -= 1
            i += 1
            continue
        tok_name = tok.value.lower() if ignore_case else tok.value
        if (
            depth == 0
            and tok.kind in ("ATOM", "QSTR")
            and tok_name == target
            and i + 2 < rbrace_idx
            and tokens[i + 1].kind == "OP"
            and tokens[i + 2].kind in ("ATOM", "QSTR")
        ):
            return tokens[i + 2].value
        i += 1
    return None
```

- [ ] **Step 5: Use the table in `extract_clausewitz_objects`**

```python
    template_spec = next(
        (spec for folder, spec in TEMPLATE_IDENTITY_FIELDS.items() if norm_rel.startswith(f"{folder}/")),
        None,
    )
    skipped_count = 0
    first_skipped_line: int | None = None
```

In the `key = {` branch (after `@` / `inline_script` check), when `template_spec is not None`:
- check `allowed_types is None or key in allowed_types`, then extract `ident = _extract_direct_child_value(tokens, i + 2, rbrace_idx if closed else n, id_field, ignore_case=True)`;
- if `ident`: emit `ObjectDef(object_id=ident, kind=key, ...)`;
- else: increment `skipped_count` and record `first_skipped_line` if unset.

In the colour branch (`key = rgb { ... }`), when `template_spec is not None`: increment `skipped_count` and record `first_skipped_line` if unset.

After the loop:
```python
    if skipped_count > 0 and first_skipped_line is not None:
        warnings.append(
            f"{relpath}: {skipped_count} block(s) {UNIDENTIFIED_BLOCKS_NOTE} (first at line {first_skipped_line})"
        )
```

- [ ] **Step 6: Raise `CACHE_VERSION` from 4 to 5** in `index/cache.py`.

- [ ] **Step 7: Confirm that smart merge is now broken**

Run: `pytest tests/test_template_identity.py -q`
Expected: only the two `test_smart_merge_accepts_keyed_template` cases fail, with `object_id 'weapon_component_template' does not match expected 'MISSILE_1'`.

- [ ] **Step 8: Fix the re-parse path in `assemble_merged_block`**

```python
    if is_events:
        relpath = "events/smart_merge.txt"
    elif norm_cat in TEMPLATE_IDENTITY_FIELDS:
        relpath = f"{norm_cat}/smart_merge.txt"
    else:
        relpath = "common/smart_merge/smart_merge.txt"
```

- [ ] **Step 9: Update the two old fixtures**

In `test_tokenizer_character_offsets_and_shared_header_footer` (`tests/test_smart_merge.py`):
- end both inputs with `key = SECTION_1` inside the block, after `prerequisites = { ... }`, so the token positions tested above it do not move;
- use `SECTION_1` as both `object_id=` arguments and as the final expected ID;
- replace the field count and first-key assertions with `assert [f.key for f in preview.fields] == ["prerequisites", "key"]`.

In `tests/test_resolver.py:53` and `:57`, write the component as `weapon_component_template = { key = comp_laser power = -5 }` and `... power = -10 }`. The assertions stay as they are.

- [ ] **Step 10: Run everything**

Run: `pytest -q` and `ruff check stellaris_codex tests`
Expected: all pass.

- [ ] **Step 11: Commit**

```bash
git add stellaris_codex tests
git commit -m "fix: identify component templates and ship sections by key"
```

---

### Task 2: Documentation and real-install check

**Files:**
- Modify: `CHANGELOG.md` (`## [Unreleased]`, `### Fixed`)
- Modify: `README.md` ("Tier 2: Clausewitz Object Resolution")

- [ ] **Step 1: Add the CHANGELOG entry**

```markdown
- **Conflicts between individual ship components and sections (`formats/clausewitz.py`, `patch/smart_merge.py`):** Component templates and sets, ship sections, ship designs, ship behaviors, special projects, message types, scripted localisation and ambient objects are now identified by their own `key` or `name`. Before, all blocks of one type counted as a single object, so these conflicts were hidden. The first start after updating rebuilds the index cache and takes longer. If you resolved one of the old combined rows in a patch, review that entry: it contains only one template, and no longer marks a conflict as patched.
```

- [ ] **Step 2: Add one README sentence**

Place it after the first paragraph of "Tier 2", before the rule list:

```markdown
In folders where every block is named after its type (such as `weapon_component_template` in `common/component_templates/`), the object ID is the block's `key` or `name` field.
```

- [ ] **Step 3: Commit**

```bash
git add README.md CHANGELOG.md
git commit -m "docs: describe object IDs in type-named folders"
```

- [ ] **Step 4: Check a real install, following section 7 of the spec**

Use a copy of the Stellaris user folder and an empty test data root holding a copy of `playsets/`. Start Codex on them, with the branch's code:

```powershell
python run.py --user-dir <copy of the user folder> --data-root <test folder> --no-open
```

Check, and record the results for the PR:

- Vanilla's distinct IDs match the table in section 7, and none is a block type name.
- With the maintainer's `4-6-2-new-codex-list`, `MISSILE_1` in `common/component_templates` has three entries and is won by `!!_ethic_rebuild_weapon_missiles.txt`.
- Re-resolve time and Catalog search are close to the prototype's numbers in section 7.
- Merging a `MISSILE_1` conflict in the Patch Builder gives a preview.

- [ ] **Step 5: Run the resolver oracle**

```powershell
$env:STELLARIS_USER = "<copy of the user folder>"
python tools/agent/check_resolver_oracle.py
Remove-Item Env:STELLARIS_USER
```

Expected: the agreement for `LIOS` folders is no lower than on `main` with the same log. The variable is required: without it the script starts Codex with write access on the real user folder. Use a log from a session with mods loaded; a vanilla log gives it nothing to compare.

- [ ] **Step 6: Open the draft PR**

Include the results of steps 4 and 5, and say that no file under `web/` changed.
