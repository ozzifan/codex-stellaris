# Object Identity in Type-Named Folders — Design Specification

**Date:** 2026-12-20
**Status:** Draft, awaiting plan review
**Parent Project:** Codex: Stellaris
**Based on:** GLM's issue brief, checked against commit `76f4372`, vanilla 4.6.2 and the 198 Workshop mods enabled in `4-6-2-new-codex-list`

---

## 1. Problem

Codex names an object by its top-level block name (`formats/clausewitz.py:270-375`). In nine folders that name is the block's *type*, and the real identity is a field inside it:

```text
weapon_component_template = {
    key = "MISSILE_1"
    ...
```

Every weapon template from every mod is therefore recorded as one object, `weapon_component_template`, with one winner. `index/resolver.py:64-78` groups by that name.

**Example.** In `4-6-2-new-codex-list`, three active files define the component template `MISSILE_1`:

| File in `common/component_templates/` | Mod |
| :-- | :-- |
| `!!_ethic_rebuild_weapon_missiles.txt` | Ethics and Civics Classic (1100284147) |
| `000_SFT_00_weapons_missiles.txt` | 3696204283 |
| `00_weapons_missiles.txt`, replacing the vanilla file at the same path | 1504307690 |

Codex should show one `MISSILE_1` conflict, won by the `!!` file because the folder is `FIOS`. It shows no such row.

**Effects**

- The Conflicts view and What-If cannot show which mod wins an individual template.
- Resolving the collapsed row in the Patch Builder copies a single template, although the row stands for all of them.
- The generic-folder Catalog view, the `vanilla_wins_fios` audit and the object-conflict counts for disabled mods (`validate/candidates.py`) are wrong for these folders.

3,395 component templates and ship sections in that playset redefine a vanilla key. None is visible.

**Seriousness:** should fix. It blocks conflict inspection for any mod built mostly from component templates and ship sections.

---

## 2. Goals and Non-Goals

### Goals

- One object per template, named by its own key, in the nine folders below.
- Smart merge keeps working on those objects.
- A template whose key cannot be read is never merged with others, and the gap is reported.

### Non-Goals

- **`common/inline_scripts`.** Its files are fragments that Codex indexes as about 10,300 pseudo-objects. Indexing none of them looks safe, because script impact and the disabled-mod check already skip that folder, but it is a separate PR.
- **Working out keys that an `inline_script` generates.** That would mean expanding inline scripts with their parameters.
- **Folders with anonymous blocks:** `common/random_names` (`*_format`), `common/start_screen_messages` (`part`) and `common/terraform` (`terraform_link`). They stay as they are.
- **Interface changes.** See section 5.
- Any change to folder rules or to how winners are chosen.

---

## 3. Design

### 3.1 Identity table

A constant in `formats/clausewitz.py` maps each folder to its block types and identity field:

| Folder | Block types | Field |
| :-- | :-- | :-- |
| `common/component_templates` | `utility_component_template`, `weapon_component_template`, `strike_craft_component_template` | `key` |
| `common/component_sets` | `component_set` | `key` |
| `common/section_templates` | `ship_section_template` | `key` |
| `common/message_types` | `message_type` | `key` |
| `common/special_projects` | `special_project` | `key` |
| `common/global_ship_designs` | `ship_design` | `name` |
| `common/ship_behaviors` | `ship_behavior` | `name` |
| `common/scripted_loc` | any top-level block (excluding `@`, `inline_script`, and colour blocks) | `name` |
| `common/ambient_objects` | `ambient_object` | `name` |

In `common/scripted_loc`, vanilla itself ships 65 live functions only inside misspelled block names (`define_text` 60, `defined_txt` 2, `GetDatabankNomadsDlc` 2, `GetDatabankWillpowerDlc` 1), and 57 of those 65 are referenced by vanilla English localisation; the active playset adds 141 more mod definitions under those names. In `common/scripted_loc`, the identity is therefore the `name` field regardless of block name. No other identity folder has misnamed blocks in vanilla or the 215 cached layers.

The table is fixed. "The same name repeats in one file" is not a usable test, because some files hold a single template.

### 3.2 Parser

For a file under one of these folders, including subfolders, `extract_clausewitz_objects` handles each top-level block as follows:

1. **Known type with a readable identity** (or any non-`@`, non-`inline_script` top-level block in `common/scripted_loc`). `object_id` is the value of the first direct child whose name matches the field, and `kind` is the block type. The field name matches in any letter case, because vanilla writes `KEY` in three special projects. The value is kept exactly as written. Line span and hash are unchanged.
2. **Known type without one.** The block is not indexed. This also covers an empty value.
3. **Any other block type** in the eight strict folders, or a colour block (`x = rgb { ... }`) in any of the nine folders. The block is not indexed.
4. **A top-level `inline_script` statement** is skipped silently, as today. Vanilla `message_types` has 13.

`_extract_event_id` already finds a direct child by name. Generalise it to take the field name and whether case matters, and keep events matching `id` exactly. Events, defines and every other folder keep their current behaviour.

### 3.3 Reporting skipped blocks

Cases 2 and 3 add **one note per file** to the existing warnings list:

```text
common/component_templates/example.txt: 36 block(s) not indexed: missing readable identity or unlisted block type (first at line 12)
```

- One warning per block would give hundreds of lines in `GET /api/status` for this playset. One per file keeps the list compact.
- The text `not indexed: missing readable identity or unlisted block type` is a public constant (`UNIDENTIFIED_BLOCKS_NOTE`) beside the table. A caller that must tell skipped blocks from syntax errors, such as a script that uses the parser as a library, tests for that constant. The function's return type does not change.

### 3.4 Smart merge

`assemble_merged_block` re-parses its result under the invented path `common/smart_merge/smart_merge.txt` (`patch/smart_merge.py:493`) and compares the `object_id` with the conflict's key. That path is in no identity folder. The parser would return `weapon_component_template`, the comparison with `MISSILE_1` would fail, and **every merge in the nine folders would be refused**.

When `category` is one of the nine folders, re-parse under `<category>/smart_merge.txt`. Other categories keep the current path. A merge that drops the identity field then yields no object and is refused, which is correct.

### 3.5 Cache

Raise `CACHE_VERSION` in `index/cache.py` from 4 to 5, so every manifest is rebuilt. The first start after the update is slower once.

### 3.6 What needs no change

- **Resolver.** It groups by `(category, object_id)` and works once the IDs are right. The `obj_id != "inline_script"` check stays; removing it is cleanup for another day.
- **Patch Builder.** Entry keys, file names and rendering follow the conflict's key and category.

---

## 4. Effects on Saved Data

Conflict IDs in the nine folders change. Nothing is migrated or deleted.

| Saved data | What happens |
| :-- | :-- |
| Accepted conflicts in `playsets/.triage/` | A fingerprint for a collapsed row matches nothing and has no effect. The new per-template rows start unreviewed. |
- **Ignored `vanilla_wins_fios` findings & audit output:** Validate's Baseline Health Audit will report new `vanilla_wins_fios` findings and more conflict rows across the nine folders. Previously ignored `vanilla_wins_fios` findings reappear once if the list of beaten keys changes, because the ignore is bound to that list.
| Patch entries made from a collapsed row | They still deploy the same content. Their conflict ID matches nothing, so they give no `Patched` badge. Such an entry holds only one template, so the user should review it and resolve the new rows. |

On the maintainer's install the only triage file has no accepted conflicts, and the only patch entry is a whole-file entry. The CHANGELOG entry tells other users about the last row.

---

## 5. Decisions

- **The key alone identifies a template, not type plus key.** Vanilla's 1,394 component keys are not shared between types. In the playset, three `ACOT_…` keys are used by two types, across two mods; one of the files is called `zzz_acot_placeholder_components.txt`. That suggests the engine treats them as one key, but it is not verified.
- **No `kind` column.** The keys are readable alone, the category shows the folder, and the conflict drawer shows the block with its type. Adding it would change the API and the web bundle for little gain.
- **Vanilla's own duplicates are shown as in every other folder.** Vanilla defines three `scripted_loc` names and two ambient-object names twice. They appear as `vanilla_wins` rows. The FIOS audit ignores them, because no mod takes part.
- **Skipped blocks are not indexed under a made-up ID.** A made-up ID would show conflicts that do not exist.

---

## 6. Tests

**Parser**

- One case per row of the table in 3.1, checking `object_id`, `kind` and line span.
- `KEY` is accepted; a nested `key` deeper in the block is ignored; a quoted and an unquoted value give the same ID.
- A block whose body is an `inline_script` gives no object. So does an unknown type.
- A file with several skipped blocks gives exactly one note, with the right count and first line, containing the public constant.
- A top-level `inline_script` in `common/message_types` gives neither an object nor a note.
- Events and defines give the same output as before.

**Resolver**

- Vanilla plus a mod redefining one key in a `FIOS` folder gives one conflict, won by the earlier-sorting file.
- A mod adding a new key gives no conflict.
- `winning_objects` is keyed by the template key.

**Smart merge and cache**

- Merging two versions of a keyed template succeeds through `build_merge_preview`. This test must fail if only the parser is changed.
- A manifest saved with cache version 4 is rebuilt.

**Fixtures that must change**

- `tests/test_smart_merge.py:16-56` uses a `ship_section_template` without a key. Give it one.
- `tests/test_resolver.py:53-57` defines `comp_laser = { ... }` directly in `common/component_templates`. That is now an unknown type and would not be indexed. Rewrite it as a real template with `key = comp_laser`.

---

## 7. Acceptance on a Real Install

Follow "Testing against a real game" in `docs/review-process.md`: a copy of the user folder and a separate `--data-root`. The scripts in `tools/agent/` need `STELLARIS_USER` set to that copy. They start Codex with write access, and Codex then syncs Workshop descriptors into the user folder, although their descriptions say nothing is written there.

1. No `object_id` in the nine folders equals a block type from the table.
2. Vanilla 4.6.2 gives these distinct object IDs:

   | Folder | IDs | Folder | IDs |
   | :-- | --: | :-- | --: |
   | `component_templates` | 1,394 | `global_ship_designs` | 436 |
   | `component_sets` | 439 | `ship_behaviors` | 14 |
   | `section_templates` | 484 | `scripted_loc` | 1,404 |
   | `message_types` | 453 | `ambient_objects` | 196 |
   | `special_projects` | 630 | | |

3. Vanilla skips 112 component templates (76 + 36), 103 special projects, and 0 `scripted_loc` blocks (all 65 live misspelled `scripted_loc` blocks are indexed under their `name`).
4. The three-file `MISSILE_1` conflict from section 1 appears and is won by the `!!` file. This depends on the installed mods, so check it by hand; it is not an automated test.
5. Re-resolve time is **not slower than `main` under identical conditions** (interleaved runs with warm digests). Report the numbers in the PR. (Note: the earlier prototype table compared 1.7–1.8 s before vs. 2.2–2.6 s after without controlling for digest-cache warmth.)
6. Open `component_templates` in the Catalog and search it. It stays responsive.

   Prototype, in read-only mode on `4-6-2-new-codex-list`:

   | | Before | After |
   | :-- | --: | --: |
   | Re-resolve, three runs | 1.7–1.8 s | 2.2–2.6 s |
   | Conflicts in the index | 16,475 | 17,819 |
   | Component template and section rows | 77 | 1,154 |
   | Catalog entries in `component_templates` | 3 | 5,771 |
   | Catalog search inside that folder | under 0.01 s | 0.03 s |
   | Catalog search across all folders | 0.34 s | 0.45 s |

7. `tools/agent/check_resolver_oracle.py` still agrees with `error.log` for `LIOS` folders. Of the nine, only `message_types` is `LIOS`.

## 8. Documentation

- **CHANGELOG**, under `[Unreleased]`: the fix, the one-time cache rebuild, the expected change in Baseline audit output (`vanilla_wins_fios` and conflict row counts), and the advice about old patch entries from section 4.
- **README**, "How Stellaris Overrides Work": one sentence saying that in these folders the object ID is the block's `key` or `name`.

## 9. Known Limits

- **Templates with generated keys stay invisible.** In the playset's mods this affects 268 component templates and 90 special projects. A conflict involving one of them is not shown.
- **First-wins folders are not confirmed by the game's log.** `error.log` names no winner there. Identity by key is inferred from the data: vanilla keys are unique, and override mods ship vanilla keys in files whose names start with `!!`.
- **`common/scripted_loc` accepts any block type with a readable `name`.** Vanilla ships 65 live misspelled blocks (`define_text`, `defined_txt`, `GetDatabankNomadsDlc`, `GetDatabankWillpowerDlc`) referenced by localisation; indexing them by `name` preserves them and surfaces overrides.
