# Q7 + Q8 Phase 2 Implementation Plan: Save-Game Content Scanner & Ownership Engine

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans or superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the pure, server-free save-game content usage module (`stellaris_codex/playsets/save_content.py`) that streams `.sav` `gamestate` entries in 4 MB chunks with a bounded linear-time tail peel, caches unique tokens in a 4-entry LRU keyed strictly by `(resolved_path, mtime_ns, size)`, excludes vanilla and DLC object IDs, attributes Codex-patch-redefined IDs to their source mod, separates shared non-patch mod IDs and ship designs, and reuses `resolve_campaign_match()` for default save selection.

**Architecture:** Single new module `stellaris_codex/playsets/save_content.py` alongside `saves.py`, tested by `tests/test_save_content.py`. Zero HTTP or `CodexState` coupling — Phase 3 wires `SaveTokenCache`, DLC ID caching, and `GET /api/saves/content-usage`.

**Tech Stack:** Python 3.11+ (uses possessive quantifiers `{2,}+` and `[0-9]*+`), stdlib `zipfile`/`re`/`collections.OrderedDict`/`threading`, pytest, ruff.

**Spec:** `docs/specs/2027-01-02-playset-warnings-and-save-content-check-design.md`

## Global Constraints

- Work on branch `feat/playset-warnings-and-save-content-check`; never commit or push to `main`.
- Python 3.11+ compatible (`path.is_symlink() or not path.is_file()`, not `follow_symlinks=False`).
- `MAX_GAMESTATE_BYTES = 512 * 1024 * 1024` (512 MB); abort while streaming if uncompressed bytes exceed cap, never cache failed scans.
- `SaveTokenCache` max 4 entries, keyed strictly by `(str(sav_path.resolve()), st.st_mtime_ns, st.st_size)` (no playset fingerprint), internal lock held only for dict lookup/insert (never during zip I/O or scanning).
- Possessive token regex: `rb'(?<![A-Za-z0-9_.:-])([0-9]*+[A-Za-z_][A-Za-z0-9_.:-]{2,}+)(?![A-Za-z0-9_.:-]|\s*=|"\s*=)'`.
- No `#` comment stripping (real saves contain no comments, and `#` appears inside in-game names).
- Bounded 4096-byte tail peel with linear backward-walk fallback over `_TOKEN_CLASS_BYTES` (never quadratic full-buffer `search()`).
- Exclude `common/technology` and `common/static_modifiers`.
- Caveat must state: `"Warnings only — only the listed object types are checked. Flags, variables, modifiers (including static modifiers), technologies, and other folders are not checked here. Zero matches does not mean a mod can be safely removed mid-campaign."`
- Never run `web/` lint/test/build concurrently with `pytest`.

---

### Task 1: Streaming `gamestate` Token Extractor & `SaveTokenCache`

**Files:**
- Create: `stellaris_codex/playsets/save_content.py`
- Test: `tests/test_save_content.py`

**Interfaces:**
- Produces:
  - `MAX_GAMESTATE_BYTES = 512 * 1024 * 1024`
  - `SAVE_CONTENT_CAVEAT: str`
  - `PRIMARY_CATEGORIES: dict[str, str]` (the 23 primary gameplay folders including `common/leader_traits`)
  - `SHIP_DESIGN_CATEGORIES: dict[str, str]` (`common/ship_sizes`, `common/component_templates`)
  - `ALL_SAVE_CATEGORIES: dict[str, str]`
  - `is_matchable_object_id(object_id: str) -> bool` (matches `len >= 3`, not pure digits, matches `^[0-9]*+[A-Za-z_][A-Za-z0-9_.:-]{2,}+$`)
  - `extract_save_tokens(sav_path: Path, *, chunk_size: int = 4 * 1024 * 1024, max_bytes: int = MAX_GAMESTATE_BYTES) -> frozenset[str]`
    - Raises `FileNotFoundError` if `sav_path` does not exist.
    - Raises `ValueError` for corrupt/bad zip, missing `gamestate`, empty `gamestate` (0 bytes), or uncompressed stream exceeding `max_bytes`.
  - `SaveTokenCache(max_entries: int = 4)` with:
    - `get_or_scan(sav_path: Path, *, chunk_size: int = 4 * 1024 * 1024, max_bytes: int = MAX_GAMESTATE_BYTES) -> tuple[frozenset[str], bool, int]` returning `(tokens, cache_hit, scan_ms)`.

- [ ] **Step 1: Write failing unit tests in `tests/test_save_content.py`**
  - `test_possessive_regex_digit_prefix_quoted_keys_and_hash_in_names`:
    - `building=`, `building =`, `"civic_foo"=`, `"civic_foo" =` are NOT extracted (nor `buildin`).
    - `"civic_foo"` as value, `civic=civic_bar`, `02_siphon_pilot`, and bare list items inside `civics={ civic_baz }` ARE extracted.
    - `02_siphon_pilot=` and `12345` are NOT extracted.
    - `name="Fleet #1" civic="civic_after_hash"` still extracts `civic_after_hash`.
  - `test_chunk_boundary_splits_and_4096_peel_cutoff`:
    - Test `chunk_size=16` splitting a value ID in the middle, splitting `building=` right before `=`, and splitting `"civic_foo"=` right before `"=`.
    - Test a trailing token/whitespace run longer than 4096 bytes crossing the `len(buf) - 4096` cut-off (triggering the linear backward-walk fallback) with `chunk_size=5000` → token captured intact in linear time.
  - `test_corrupt_missing_empty_and_oversized_gamestate`:
    - Bad zip bytes, missing `gamestate` entry, empty `gamestate` (0 bytes), and `gamestate` larger than `max_bytes` all raise `ValueError` and leave `SaveTokenCache` empty (next call is not a cache hit).
  - `test_save_token_cache_key_mtime_and_lru`:
    - Same `(path, mtime_ns, size)` returns `cache_hit=True`.
    - Rewriting the `.sav` file and explicitly advancing mtime via `os.utime()` invalidates the cache (`cache_hit=False`).
    - Scanning 5 distinct saves with `max_entries=4` evicts the oldest entry.

- [ ] **Step 2: Run tests to verify failure**
  - Run: `python -m pytest tests/test_save_content.py -v`
  - Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement extractor and cache in `stellaris_codex/playsets/save_content.py`**
  - Define `_TOKEN_RE`, `_MATCHABLE_ID_RE`, `_PEEL_RE`, `_TOKEN_CLASS_BYTES`.
  - In `extract_save_tokens()`:
    - Read `gamestate` via `zf.open("gamestate", "r")` in `chunk_size` chunks, incrementing `total_read` and raising `ValueError` immediately if `total_read > max_bytes` (abort while streaming — do not trust `info.file_size` alone).
    - Raise `ValueError` if `total_read == 0`.
    - Apply bounded 4096-byte tail peel on each non-EOF chunk with linear backward-walk fallback over `_TOKEN_CLASS_BYTES`, then flush `carry` at EOF.
    - No `#` comment stripping.
  - Implement `SaveTokenCache` with `OrderedDict` LRU and a small internal `threading.Lock` protecting only dict get/move_to_end/set/popitem (never held during `extract_save_tokens()`).

- [ ] **Step 4: Run tests and lint**
  - Run: `python -m pytest tests/test_save_content.py -v && ruff check stellaris_codex/playsets/save_content.py tests/test_save_content.py`
  - Expected: PASS, ruff clean.

- [ ] **Step 5: Commit**
  - `git add stellaris_codex/playsets/save_content.py tests/test_save_content.py`
  - `git commit -m "feat(q8): add streaming gamestate token extractor and LRU cache"`

---

### Task 2: DLC Vanilla Collector, Ownership Attribution, Disabled-Mod Warning & Default Save Selection

**Files:**
- Modify: `stellaris_codex/playsets/save_content.py`
- Test: `tests/test_save_content.py`

**Interfaces:**
- Consumes: `WorldIndex` (`stellaris_codex/index/resolver.py`), `parse_manifest_file_objects` (`stellaris_codex/index/cache.py`), `lookup_folder_rule` (`stellaris_codex/index/rules.py`), `is_codex_patch_registry_id` (`stellaris_codex/patch/source_tracking.py`), `SaveMeta`, `CampaignRecordsData`, `normalize_mod_name_for_match`, `resolve_campaign_match` (`stellaris_codex/playsets/saves.py`).
- Produces dataclasses in `stellaris_codex/playsets/save_content.py`:
  - `SaveContentMatch(id: str, also_defined_by: tuple[str, ...] = (), also_in_patches: tuple[str, ...] = ())`
  - `SaveContentCategory(category: str, label: str, matches: tuple[SaveContentMatch, ...])`
  - `ModSaveUsage(registry_id: str, name: str, primary_match_count: int, shared_match_count: int, ship_design_match_count: int, primary_categories: tuple[SaveContentCategory, ...], shared_categories: tuple[SaveContentCategory, ...], ship_design_categories: tuple[SaveContentCategory, ...], checked_id_count: int, unchecked_id_count: int)`
  - `collect_dlc_vanilla_ids(game_dir: Path | None) -> tuple[dict[str, frozenset[str]], list[str]]` (parses `<game_dir>/dlc/*/<category>/*.txt` with `parse_manifest_file_objects()`; returns warnings for unreadable DLC dirs)
  - `compute_playset_save_usage(world_index: WorldIndex, descriptors: Mapping[str, ModDescriptor], tokens: frozenset[str], *, dlc_vanilla_ids: Mapping[str, AbstractSet[str]] | None = None, compat_version: str | None = None, registry_id_filter: str | None = None) -> list[ModSaveUsage]`
  - `find_disabled_save_mods(save_mod_names: Sequence[str], enabled_mod_names: Sequence[str]) -> list[str]`
  - `select_default_save(campaigns: Sequence[SaveMeta], records_data: CampaignRecordsData, playsets: Sequence[Playset], active_playset: Playset | None, descriptors: Mapping[str, ModDescriptor], *, compat_version: str | None = None, frozen_root: Path | None = None) -> tuple[SaveMeta | None, Literal["linked_campaign", "most_recent", "none"], dict[tuple[str, str], bool]]` (reusing `resolve_campaign_match()` and marking `linked_to_playset` when `active_playset is not None and res.matched_playset_slug == active_playset.slug`).

- [ ] **Step 1: Write failing unit tests in `tests/test_save_content.py`**
  - `test_overridden_vanilla_and_dlc_civic_excluded`: Mod A overrides a vanilla civic (layer 0) and a DLC civic (`<game_dir>/dlc/dlc01/common/governments/civics/00_dlc.txt`), save contains both → neither reported for Mod A.
  - `test_codex_patch_redefinition_attributed_to_source_mod`: Mod A defines `building_mod_x`, enabled `mod/codex_patch_sort.mod` redefines `building_mod_x`, save contains `building_mod_x` → reported in Mod A's `primary_categories` with `also_in_patches=("Codex Patch Sort",)`.
  - `test_shared_non_patch_mod_id_and_filter_after_attribution`: Mod A and Mod B (both non-patch) define `building_shared_y`, save contains it → excluded from `primary_match_count`, reported under `shared_categories` with `also_defined_by=("Mod B",)` (and vice versa). Calling again with `registry_id_filter="mod/a.mod"` returns the exact same counts as the full playset call.
  - `test_new_primary_categories_leader_traits_and_tech_excluded`: `species_classes`, `pop_jobs` (`02_siphon_pilot`), `zones`, `country_types`, `ethics`, `governments/authorities`, and `leader_traits` all report in `primary_categories`; `common/technology` and `common/static_modifiers` are excluded.
  - `test_unmatchable_id_counted_as_unchecked`: A 2-char or pure-digit or invalid-char ID increments `unchecked_id_count`, not `checked_id_count`.
  - `test_ship_designs_separated`: `common/ship_sizes` and `common/component_templates` go to `ship_design_categories`, not `primary_categories`.
  - `test_find_disabled_save_mods`: Returns save mod names that do not match any enabled mod name (normalized case-insensitive).
  - `test_select_default_save_reuses_resolve_campaign_match`: Linked campaign save wins over a newer unrelated save; a stale record whose `mod_names` do not match the save is NOT treated as linked; falls back to most recent save when unlinked.

- [ ] **Step 2: Run tests to verify failure**
  - Run: `python -m pytest tests/test_save_content.py -v`
  - Expected: FAIL.

- [ ] **Step 3: Implement in `stellaris_codex/playsets/save_content.py`**
  - Implement `collect_dlc_vanilla_ids()` walking `<game_dir>/dlc/*/<category>/*.txt` (skipping symlinks/unreadable directories cleanly and appending warnings).
  - Implement `compute_playset_save_usage()` with full playset attribution first, sorting by `(-primary_match_count, -shared_match_count, -ship_design_match_count, name.casefold())`, and applying `registry_id_filter` strictly afterward.
  - Implement `find_disabled_save_mods()` using `normalize_mod_name_for_match()`.
  - Implement `select_default_save()` reusing `resolve_campaign_match()`.

- [ ] **Step 4: Run full project test suite & lint**
  - Run: `python -m pytest -q && ruff check stellaris_codex tests`
  - Expected: All tests PASS, ruff clean.

- [ ] **Step 5: Commit**
  - `git add stellaris_codex/playsets/save_content.py tests/test_save_content.py`
  - `git commit -m "feat(q8): add DLC exclusion, ownership attribution, disabled-mod check, and default save selection"`
