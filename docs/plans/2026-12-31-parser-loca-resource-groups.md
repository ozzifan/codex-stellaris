# Implementation Plan: English Localisation Discovery, Multi-Line `@[ ]` Math & `interface/resource_groups`

**Date:** 2026-12-31  
**Spec:** `docs/specs/2026-12-31-parser-loca-resource-groups-design.md`  
**Branch:** `feat/parser-loca-resource-groups`  
**Scope:** Python backend, unit tests, and documentation (no `web/` changes or static bundle rebuild).

---

## Files to Modify

1. `stellaris_codex/index/rules.py`
2. `stellaris_codex/vanilla_snapshots.py`
3. `stellaris_codex/formats/clausewitz.py`
4. `stellaris_codex/patch/materializer.py`
5. `stellaris_codex/index/cache.py`
6. `stellaris_codex/catalog/categories.py`
7. `tests/test_resolver.py`
8. `tests/test_formats.py`
9. `tests/test_patch_materializer.py`
10. `tests/test_catalog.py`
11. `tests/test_vanilla_snapshots.py`
12. `CHANGELOG.md`
13. `README.md`

---

## Tasks

### Task 1: English Localisation Rules & Vanilla Snapshot Filter
- In `stellaris_codex/index/rules.py`:
  - In `lookup_folder_rule`, after the `_SORTED_PREFIXES` loop and before the final `FILE_ONLY` fallback, return `("localisation/english", _BASE_RULES["localisation/english"])` when `norm.startswith("localisation/") and norm.endswith("_l_english.yml")`.
  - In `english_localisation_rule`, check `base.endswith("_l_english.yml") or "_l_" not in base` for both `LOCA_REPLACE` and `LOCA_ORDINARY`.
- In `stellaris_codex/vanilla_snapshots.py`:
  - In `is_english_vanilla_localisation`, return `True` for any `localisation/**/*_l_english.yml` path (after rejecting non-English `*_l_<lang>.yml` suffixes), keeping `len(parts) >= 3 and parts[1] in ("english", "replace")` for un-suffixed files under `english/` or `replace/`.
- Tests:
  - `tests/test_resolver.py`: root `localisation/mod_l_english.yml`, `localisation/universal/mod_l_english.yml`, and `localisation/phantom reality/mod_l_english.yml` map to `("localisation/english", LOCA_ORDINARY)`, agree with `english_localisation_rule`, resolve conflicts across folders and in `build_loca_store`, while `localisation/universal/mod_l_french.yml` and `localisation/english/oops_l_spanish.yml` are skipped (`None`).
  - `tests/test_vanilla_snapshots.py`: assert `is_english_vanilla_localisation("localisation/universal/a_l_english.yml") is True`.

### Task 2: Multi-Line `@[ ... ]` Inline Math
- In `stellaris_codex/formats/clausewitz.py` (`_tokenize_clausewitz`):
  - Allow `@[ ... ]` to span `\r` and `\n`, incrementing `line` on each `\n`.
  - Skip `#` line comments to `\n` without consuming `\n` so commented brackets/braces do not break depth or stop scanning.
  - Keep stopping on `{`, `}`, or EOF with `Line {start_line}: Unterminated inline math '@['`.
- In `stellaris_codex/patch/materializer.py` (`extract_referenced_local_vars`):
  - Track `@[ ... ]` `math_depth` across lines for top-level (`depth == 0`) `@var = ...` definitions outside quoted strings and `#` comments.
  - Join continuation lines with a single space when `math_depth == 0`, then match `_TOP_VAR_DEF_RE`.
  - Discard incomplete pending definitions on `{`, `}`, or EOF without swallowing later top-level variables or blocks.
- Tests:
  - `tests/test_formats.py`: multi-line `AMOUNT = @[\n    base_rural_district_jobs\n]` inside `inline_script`, `#` comment containing `]` and `}` inside multi-line `@[ ... ]`, accurate line numbers on following blocks, and unterminated `@[` stopping at `{`, `}`, and EOF.
  - `tests/test_patch_materializer.py`: multi-line `@cost = @[\n    100 # base\n    + @unit\n]` extracting transitive `@unit = 25`, plus unclosed `@bad = @[\n    100\n` before `building_a = { ... }` and `@ok = 50` not swallowing `@ok`.

### Task 3: `interface/resource_groups` Indexing, Catalog Visibility & `CACHE_VERSION`
- In `stellaris_codex/index/cache.py`:
  - Bump `CACHE_VERSION = 10`.
  - Add `"interface/resource_groups/"` to `_CLAUSEWITZ_ROOTS`.
- In `stellaris_codex/index/rules.py`:
  - Add `"interface/resource_groups"` to `_LIOS_COMMON_FOLDERS`.
- In `stellaris_codex/catalog/categories.py`:
  - Add `"interface"` to `_GENERIC_TOP_FOLDERS`.
- Tests:
  - `tests/test_resolver.py`: `lookup_folder_rule("interface/resource_groups/topbar_other_resource_groups.txt")` returns `("interface/resource_groups", LIOS)` and Tier 2 `LIOS` conflicts resolve for `tb_others_group`.
  - `tests/test_catalog.py`: `interface/resource_groups` appears in `list_catalog_categories`.

### Task 4: Documentation & Full Verification
- `CHANGELOG.md`: add entry under `## [Unreleased]` → `### Fixed` covering all three fixes and the `CACHE_VERSION` bump (`9` → `10`).
- `README.md`: update lines `112` and `299` to note all `localisation/**/*_l_english.yml` files are indexed.
- Run sequentially:
  - `ruff check stellaris_codex tests`
  - `python -m pytest -q`
