# Object Identity in Type-Named Folders — Design Specification

**Date:** 2026-12-20
**Status:** Revised after spec review (initial implementation on `claude/template-identity`)
**Parent Project:** Codex: Stellaris
**Based on:** Issue brief checked against base commit `cd39558`, vanilla 4.6.2, and the 198 Workshop mods enabled in `4-6-2-new-codex-list` (pre-change line numbers below refer to `cd39558`)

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
- The generic-folder Catalog view, the `vanilla_wins_fios` audit, Script Impact `dropped_producer` accuracy (`validate/script_impact.py`), and the object-conflict counts for disabled mods (`validate/candidates.py`) are wrong for these folders.

3,395 component templates and ship sections in that playset redefine a vanilla key. None is visible.

**Seriousness:** should fix. It blocks conflict inspection for any mod built mostly from component templates and ship sections.

---

## 2. Goals and Non-Goals

### Goals

- One object per template, named by its own key, in the nine folders below.
- Smart merge keeps working on those objects.
- A template whose key cannot be read is never merged with others, and the gap is reported via API-only `parse_warnings` (`GET /api/status`).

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

Cases 2 and 3 add **one note per file** to the existing warnings list, separating missing identity fields from unlisted block types and naming the first unlisted type:

```text
common/component_templates/example.txt: 3 missing identity, 36 unlisted type `slot_template` (first at line 12)
```

- Top-level colour blocks (`x = rgb { ... }`) are still skipped (never indexed), and are excluded from the skip-note count.
- One warning per block would give hundreds of lines in `GET /api/status` for this playset. One per file keeps the list compact.
- The text `not indexed:` is kept in a public constant (`UNIDENTIFIED_BLOCKS_NOTE`) beside the table so callers and tests can identify skipped-block notes reliably. The function's return type does not change.
- **Channel scope:** file-level `parse_warnings` are exposed in `GET /api/status` only; the web UI does not currently render them (the Mod Inspector and Load Order "Parse Warnings" sections show `.mod` descriptor warnings).

### 3.4 Smart merge

`assemble_merged_block` re-parses its result under the invented path `common/smart_merge/smart_merge.txt` (`patch/smart_merge.py:493`) and compares the `object_id` with the conflict's key. That path is in no identity folder. The parser would return `weapon_component_template`, the comparison with `MISSILE_1` would fail, and **every merge in the nine folders would be refused**.

When `category` is one of the nine folders, re-parse under `<category>/smart_merge.txt`. Other categories keep the current path. A merge that drops the identity field then yields no object and is refused, which is correct.

### 3.5 Cache

Raise `CACHE_VERSION` in `index/cache.py` to 6 (from 4 on `main`, and past the branch's interim 5 because warning-note formatting changed too), so every manifest is rebuilt. Starting the app once with write access on a data root persists the rebuilt manifests; read-only runs (`--check` and `--validate`) never write cache files (`write_cache=False`), so they will re-parse every layer on each run until the app has been started once on that data root.

### 3.6 Other layers

- **Resolver.** It groups by `(category, object_id)` and works once the IDs are right. The `obj_id != "inline_script"` check stays; removing it is cleanup for another day.
- **Patch Builder.** Entry keys, file names and rendering follow the conflict's key and category.
- **Baseline audit (`vanilla_wins_fios`).** Skip `conflict.identical` when collecting `vanilla_wins_fios` findings (matching What-If's non-destructive check), so verbatim copies of vanilla templates in later-sorting files do not deduct health points.

---

## 4. Effects on Saved Data

Conflict IDs in the nine folders change. Nothing is migrated or deleted.

| Saved data | What happens |
| :-- | :-- |
| Accepted conflicts in `playsets/.triage/` | A fingerprint for a collapsed row matches nothing and has no effect. The new per-template rows start unreviewed. |
| Ignored `vanilla_wins_fios` findings & audit output | Validate's Baseline Health Audit will report new `vanilla_wins_fios` findings and more conflict rows across the nine folders (verbatim identical copies are excluded per §3.6). Previously ignored `vanilla_wins_fios` findings reappear once if the list of beaten keys changes, because the ignore is bound to that list. |
| Script Impact findings & ignores | `missing_reference` scanning walks every token regardless of override ranges, so `missing_reference` findings and their ignores are unaffected. Only `dropped_producer` findings (which read `overridden_ranges` to build `surviving_producers`) can change for these folders. |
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

- One case per row of the table in 3.1, checking `object_id`, `kind`, and line span (including files inside subfolders).
- `KEY` is accepted; a nested `key` deeper in the block is ignored; a quoted and an unquoted value give the same ID.
- Small real-world excerpts for uppercase `KEY` (special project) and a misspelled `scripted_loc` block (`define_text` / `defined_txt`).
- A block whose body is an `inline_script` gives no object. So does an unknown type in the eight strict folders.
- A top-level colour block (`x = rgb { ... }`) in an identity folder is not indexed and is excluded from the skip-note count.
- A file with missing-identity and unlisted-type blocks gives exactly one note reporting the separate counts and the first unlisted type name.
- A top-level `inline_script` in `common/message_types` gives neither an object nor a note.
- Events (including case-sensitive `id`) and defines (`GROUP.KEY`) give the same output as before.

**Resolver, audit, Script Impact, and Patch Builder**

- Vanilla plus a mod redefining one key in a `FIOS` folder gives one conflict, won by the earlier-sorting file.
- A mod adding a new key gives no conflict.
- `winning_objects` is keyed by the template key.
- `vanilla_wins_fios` excludes `conflict.identical` verbatim copies while still flagging non-identical beaten templates (asserting exact `evidence_hash` over only the non-identical keys, and zero findings for a verbatim-only mod).
- A collapsed-row fingerprint in `PlaysetTriageStore` does not match the new per-template `MISSILE_1` row via `accepted_conflicts_map` + `compute_conflict_fingerprint`, and a collapsed-row patch entry `conflict_id` does not match the new per-template `conflict_id` in the patched map.
- Patch Builder filename selection picks an escalated `!` filename beating an `!!` competitor in `common/component_templates`.

**Smart merge and cache**

- Merging two versions of a keyed template succeeds through `build_merge_preview` (with `key` and `KEY`). This test must fail if only the parser is changed.
- A manifest saved with cache version 4 is rebuilt.

**Fixtures updated on the branch**

- `tests/test_smart_merge.py` (`test_tokenizer_character_offsets_and_shared_header_footer`) adds `key = SECTION_1` to its `ship_section_template`.
- `tests/test_resolver.py` (`test_shadowed_file_excluded_from_tier2_and_vanilla_wins_scope`) wraps `comp_laser` in `weapon_component_template = { key = comp_laser ... }`.

---

## 7. Acceptance on a Real Install

Follow "Testing against a real game" in `docs/review-process.md`: a copy of the user folder and a separate `--data-root`. The scripts in `tools/agent/` need `STELLARIS_USER` set to that copy. They start Codex with write access, and Codex then syncs Workshop descriptors into the user folder, although their descriptions say nothing is written there.

1. No `object_id` in the nine folders equals a block type from the table.
2. Scan all categories across vanilla and enabled mods for any other folder where a single `object_id` covers many blocks per file (possible tenth type-named folder such as `common/component_slot_templates` or `common/espionage_operation_types`), and record findings either in §3.1 or §9.
3. Vanilla 4.6.2 gives these distinct object IDs:

   | Folder | IDs | Folder | IDs |
   | :-- | --: | :-- | --: |
   | `component_templates` | 1,394 | `global_ship_designs` | 436 |
   | `component_sets` | 439 | `ship_behaviors` | 14 |
   | `section_templates` | 484 | `scripted_loc` | 1,404 |
   | `message_types` | 453 | `ambient_objects` | 196 |
   | `special_projects` | 630 | | |

4. Vanilla skips 112 component templates (76 + 36), 103 special projects, and 0 `scripted_loc` blocks (all 65 live misspelled `scripted_loc` blocks are indexed under their `name`).
5. The three-file `MISSILE_1` conflict from section 1 appears and is won by the `!!` file. This depends on the installed mods, so check it by hand; it is not an automated test.
6. Re-resolve time is **not slower than `main` under identical conditions** (interleaved runs with warm digests): instantiate one `CodexState` per branch against the same copied data root, run one warm-up `resolve_active()` to populate the in-process `_digest_cache`, then interleave 3 timed `resolve_active()` calls on each branch and report the median and range in the PR.
7. Open `component_templates` in the Catalog and search it: p95 search latency inside `component_templates` stays under `0.5 s`.

   Historical prototype figures (uncontrolled digest-cache warmth; read-only mode on `4-6-2-new-codex-list`):

   | | Before | After |
   | :-- | --: | --: |
   | Conflicts in the index | 16,475 | 17,819 |
   | Component template and section rows | 77 | 1,154 |
   | Catalog entries in `component_templates` | 3 | 5,771 |
   | Catalog search inside that folder | under 0.01 s | 0.03 s |
   | Catalog search across all folders | 0.34 s | 0.45 s |

8. `tools/agent/check_resolver_oracle.py` still agrees with `error.log` for `LIOS` folders. Of the nine, only `message_types` is `LIOS`.

## 8. Documentation

- **CHANGELOG**, under `[Unreleased]`: the fix, the one-time cache rebuild (noting that `--check`/`--validate` remain slower until the app is started once with write access), the expected change in Baseline audit output (`vanilla_wins_fios` excluding verbatim identical copies), and the advice about old patch entries from section 4.
- **README**, "How Stellaris Overrides Work": one sentence saying that in these folders the object ID is the block's `key` or `name`.

## 9. Known Limits

- **Templates with generated keys stay invisible.** In the playset's mods this affects 268 component templates and 90 special projects. A conflict involving one of them is not shown, and file-level skip notes are currently API-only (`GET /api/status`).
- **First-wins folders are not confirmed by the game's log.** `error.log` names no winner there. Identity by key is inferred from the data: vanilla keys are unique, and override mods ship vanilla keys in files whose names start with `!!`.
- **`common/scripted_loc` accepts any block type with a readable `name`.** Vanilla ships 65 live misspelled blocks (`define_text`, `defined_txt`, `GetDatabankNomadsDlc`, `GetDatabankWillpowerDlc`) referenced by localisation; indexing them by `name` preserves them and surfaces overrides.
