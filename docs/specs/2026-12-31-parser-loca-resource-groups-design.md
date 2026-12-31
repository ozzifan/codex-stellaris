# Design: English Localisation Discovery, Multi-Line Inline Math & `interface/resource_groups`

**Date:** 2026-12-31  
**Status:** Approved  
**Branch:** `feat/parser-loca-resource-groups` (from `main` `38aeb3f`)

## 1. Intent & Background

Real-playset testing against *Stellaris* 4.6.2 surfaced three parser and indexing gaps in Codex's Python backend:

1. **Missing English localisation outside `localisation/english/` and `localisation/replace/`:** Workshop mods frequently place `*_l_english.yml` directly under `localisation/` (33 files / 18,263 keys in the reference playset) or in custom subfolders such as `localisation/universal/` or `localisation/spectrals/` (8 files / 1,510 keys). Codex currently drops those files as `FILE_ONLY`.
2. **Multi-line `@[ ... ]` inline math:** *Stellaris* accepts inline math expressions spanning multiple lines (for example `AMOUNT = @[\n    base_rural_district_jobs\n]`). Codex's Clausewitz tokenizer stops at newlines and emits `Unterminated inline math '@['`, and `extract_referenced_local_vars` only parses single-line `@var = ...` definitions.
3. **`interface/resource_groups` not indexed as Tier 2 `LIOS` objects:** `lookup_folder_rule` already classifies `interface/resource_groups/*` as `LIOS` via the `interface` prefix, but `_CLAUSEWITZ_ROOTS` omits `interface/resource_groups/`, so top-bar resource group overrides are not parsed into objects, do not report Tier 2 conflicts, and do not appear under their own category.

*(Note: `common/planet_classes` `random_list` identity already shipped separately in `3468524`.)*

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- Index and resolve every `*_l_english.yml` file anywhere under `localisation/` (root, `localisation/english/`, and custom subfolders) under `LOCA_ORDINARY` grouped with `"localisation/english"`, while keeping `localisation/replace/` and `localisation/english/replace/` as `LOCA_REPLACE`.
- Parse multi-line `@[ ... ]` inline math accurately in `_tokenize_clausewitz` (preserving line counts and skipping `#` comments inside `@[ ... ]`) and in `extract_referenced_local_vars`.
- Parse `interface/resource_groups/*.txt` as Clausewitz objects under a dedicated `"interface/resource_groups"` (`LIOS`) category and expose it in the Catalog generic folder list.
- Bump `CACHE_VERSION` from `9` to `10` so existing layer caches rebuild automatically.

### Non-Goals
- No frontend UI or `stellaris_codex/static/` bundle changes.
- No `common/solar_system_initializers` truncation changes (tracked separately in a follow-up PR).
- No `common/inline_scripts` `@x = @[ ... ]` missing-`""` lint rule (belongs with future migration knowledge rules).
- Non-English localisation files (`*_l_french.yml`, `*_l_german.yml`, etc.) remain `FILE_ONLY` and are not indexed.

### Anti-Goals
- Never allow an unclosed `@[` expression to swallow the rest of a file past `{`, `}`, or EOF.
- Never allow `lookup_folder_rule` and `english_localisation_rule` to disagree on a localisation path.

## 3. Approach

We update the authoritative tokenizer, folder rules, cache root list, and local-variable extractor directly rather than adding regex pre-passes or special-case wrappers:

- **Pre-passes rejected:** Regex normalization before tokenization would drift line numbers and duplicate comment/string scanning logic.
- **Direct updates chosen:** Keeps line tracking, conflict resolution, Catalog categorisation, and vanilla snapshots aligned through a single set of rules.

## 4. Design Details

### 4.1 English Localisation Discovery
- **`stellaris_codex/index/rules.py`:**
  - In `lookup_folder_rule`: after longest-prefix matching (`localisation/english/replace`, `localisation/replace`, `localisation/english`), map any remaining `localisation/**/*.yml` path whose filename contains `_l_english` to `("localisation/english", _BASE_RULES["localisation/english"])` (`LOCA_ORDINARY`).
  - In `english_localisation_rule`: apply the basename check (`"_l_english" in base or "_l_" not in base`) to both `LOCA_REPLACE` and `LOCA_ORDINARY`, so real English files like `mod_l_english_common.yml` stay indexed and non-English `*_l_<other>.yml` files are rejected even inside `localisation/english/` while un-suffixed files inside `localisation/english/` or `localisation/replace/` still fall through to `is_english_localisation_text`.
- **`stellaris_codex/vanilla_snapshots.py`:**
  - In `is_english_vanilla_localisation`: return `True` when `"_l_english"` is in the basename, `False` when `"_l_"` is in the basename, and preserve existing `english`/`replace` folder behavior for un-suffixed files.

### 4.2 Multi-Line `@[ ... ]` Inline Math
- **`stellaris_codex/formats/clausewitz.py` (`_tokenize_clausewitz`):**
  - Allow `@[ ... ]` scanning to cross `\r` and `\n`, incrementing `line` on each `\n`.
  - Skip `#` line comments up to (but not consuming) `\n` inside `@[ ... ]` so commented brackets or braces cannot affect nesting depth or stop scanning prematurely.
  - Still stop at `{`, `}`, EOF, or any subsequent `key =` / `@var =` assignment line and emit `Line {start_line}: Unterminated inline math '@['`.
- **`stellaris_codex/patch/materializer.py` (`extract_referenced_local_vars`):**
  - Track `@[ ... ]` bracket depth across lines for top-level (`depth == 0`) `@var = ...` definitions outside quoted strings and `#` comments.
  - Join continuation lines with a single space when `math_depth` returns to `0`, then match `_TOP_VAR_DEF_RE` so multi-line formulas and their transitive `@var` dependencies are extracted whole.
  - If an unclosed `@[` hits `{`, `}`, EOF, or a subsequent `key =` / `@var =` assignment line, discard the incomplete pending definition without swallowing subsequent top-level variables or blocks.

### 4.3 `interface/resource_groups` & Cache Version
- **`stellaris_codex/index/cache.py`:**
  - Bump `CACHE_VERSION` from `9` to `10`.
  - Add `"interface/resource_groups/"` to `_CLAUSEWITZ_ROOTS`.
- **`stellaris_codex/index/rules.py`:**
  - Add `"interface/resource_groups"` to `_LIOS_COMMON_FOLDERS` so it resolves under category `"interface/resource_groups"` (`LIOS`) rather than generic `"interface"`.
- **`stellaris_codex/catalog/categories.py`:**
  - Add `"interface"` to `_GENERIC_TOP_FOLDERS` so `interface/resource_groups` appears in `list_catalog_categories`.

## 5. Verification Plan

- Unit tests in `tests/test_resolver.py`, `tests/test_formats.py`, `tests/test_patch_materializer.py`, `tests/test_catalog.py`, and `tests/test_vanilla_snapshots.py`.
- Full checks: `ruff check stellaris_codex tests` and `python -m pytest -q`.
- Documentation updates: `CHANGELOG.md` (`## [Unreleased]`, `### Fixed`) and `README.md` localisation scope lines.
