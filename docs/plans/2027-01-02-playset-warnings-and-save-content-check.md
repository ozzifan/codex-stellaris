# Q7 + Q8 Implementation Plan: Active-Playset Warnings & Save-Game Content Usage Check

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Surface factual active-playset version/Workshop warnings (`Q7`) and add a read-only, lock-free save-game content usage checker (`Q8`) for both Simple and Advanced mode users.

**Architecture:** `Q7` threads `analyze_version_signals()` through `build_mod_summary_payload()` (via `state._serialize_mod()`) and adds an `info`-level `author_warning` finding to `audit_baseline()` while keeping `workshop_delisted` at `info` and relabeling it `"Unavailable on Workshop"` in amber. `Q8` adds a pure streaming `.sav` `gamestate` token extractor (`stellaris_codex/playsets/save_content.py`) with a 4-entry `(path, mtime_ns, size)` LRU cache, computes per-mod exclusive/shared/patch-redefined/ship-design matches outside `state._lock`, exposes `GET /api/saves/content-usage`, and renders `SaveContentCheckModal` from both `LoadOrderView` and `ModInspectorDrawer`.

**Tech Stack:** Python 3.11+ (FastAPI, Pydantic, stdlib `zipfile`/`re` with `{2,}+` possessive quantifiers), React 18 + TypeScript + Tailwind CSS + Vitest.

**Spec:** [docs/specs/2027-01-02-playset-warnings-and-save-content-check-design.md](../specs/2027-01-02-playset-warnings-and-save-content-check-design.md)

## Global Constraints

- Work on a feature branch (e.g. `feat/playset-warnings-and-save-check`); never commit or push directly to `main`.
- Python 3.11+ compatible (`Path.is_file(follow_symlinks=False)` is Python 3.13+ only — use `path.is_symlink() or not path.is_file()`).
- Never label any mod `"Abandoned"`, `"Probably fine"`, or `"Safe to remove"`.
- Never show `confirmed_for_game` as a confirmation badge; at most `"Mentions <ver/codename>"` with the snippet.
- Label Steam `result=9` as amber **"Unavailable on Workshop"** (tooltip: *"Steam Workshop returned result=9 — item may be removed, hidden, or unlisted."*), and keep `workshop_delisted` at `info` in Baseline Health.
- `MAX_GAMESTATE_BYTES = 512 * 1024 * 1024` (512 MB); `SaveTokenCache` max 4 entries keyed strictly by `(resolved_path, mtime_ns, size)` (no playset fingerprint).
- Never hold `state._lock` while opening, decompressing, or scanning a `.sav` file.
- Never trigger a save scan automatically when toggling a mod on/off in Load Order.
- Never run `web/` lint/test/build concurrently with `pytest`; after any `web/` change, run `npm run lint --prefix web`, `npm test --prefix web`, and `npm run build --prefix web` sequentially and commit rebuilt `stellaris_codex/static/`.

## Review Focus

1. **Corrupt / missing-`gamestate` / oversized `.sav` archive:** A `.sav` missing a `gamestate` zip entry, corrupted zip bytes, or an uncompressed `gamestate` exceeding `MAX_GAMESTATE_BYTES` must return a clean 400/422 error (or warning) without crashing or polluting `SaveTokenCache` (tested in Task 2 & Task 3).
2. **Non-existent or disabled `registry_id` filter on `GET /api/saves/content-usage`:** Passing an unknown, disabled, or Codex-patch `registry_id` query param must return an empty `mods` list (not a 500) alongside the caveat and `selected_save` (tested in Task 3).
3. **No saves present under `<user_dir>/save games/`:** `GET /api/saves/content-usage` must return `selected_save: null`, `selection_reason: "none"`, `available_saves: []`, `mods: []`, and the caveat cleanly, and `SaveContentCheckModal` must render a friendly empty state (tested in Task 3 & Task 4).
4. **Quoted in-game name containing `#` or `=` right next to a valid ID:** `extract_save_tokens()` must not truncate lines on `#` and must still skip `"key"=` while keeping `"value"` on the same line (tested in Task 2).
5. **Switching saves or toggling `"Show mods with 0 matches"` in `SaveContentCheckModal`:** Changing the save dropdown while a scan is in flight must discard stale responses (request-counter guard) and show the loading state; when `"Show mods with 0 matches"` is off, mods with `primary_match_count === 0 && shared_match_count > 0` must stay visible (tested in Task 4).

---

### Task 1: Q7 Backend — Version Signals in Mod Payloads & Baseline Audit Findings

**Files:**
- Modify: `stellaris_codex/api/state_helpers.py:74-140`
- Modify: `stellaris_codex/api/state.py:1097-1120`
- Modify: `stellaris_codex/api/schemas.py` (mod summary/detail response models if typed)
- Modify: `stellaris_codex/validate/baseline.py:924-1010`
- Test: `tests/test_validate.py` and `tests/test_api.py`

**Interfaces:**
- Consumes: `analyze_version_signals(desc, game_version, steam_entry) -> VersionSignal` from `stellaris_codex/validate/rules.py`; `state.effective_game_version() -> GameVersionInfo | None`.
- Produces:
  - `build_mod_summary_payload(..., game_version: GameVersionInfo | None = None) -> dict[str, Any]` adding `version_detail`, `steam_delisted`, `author_warning`, `warning_snippet`, `confirmed_for_game`, `confirmed_snippet`, `steam_updated_at`.
  - `audit_baseline()` keeping `workshop_delisted` at `severity="info"` with updated unavailable/removed/hidden/unlisted wording, and emitting `code="author_warning"` at `severity="info"` with `sig.warning_snippet` in `detail`.

- [ ] **Step 1: Write failing tests for `build_mod_summary_payload` and `audit_baseline` Q7 signals**

In `tests/test_validate.py`:
```python
def test_baseline_workshop_delisted_stays_info_and_author_warning_emits_info_with_snippet(...):
    # Mod A has steam_entry result=9 -> workshop_delisted with severity == "info"
    # and detail mentioning "removed, hidden, or unlisted".
    # Mod B has steam_entry title "[OBSOLETE] Old Mod" -> author_warning finding
    # with severity == "info", category == "versions", and "OBSOLETE" in detail.
```
In `tests/test_api.py`:
```python
def test_mod_summary_exposes_version_signals(...):
    # GET /api/mods returns version_detail ("major_older" / "minor_older"),
    # steam_delisted, author_warning, warning_snippet, confirmed_for_game,
    # confirmed_snippet, steam_updated_at populated via analyze_version_signals().
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_validate.py tests/test_api.py -k "version_signals or author_warning" -v`
Expected: FAIL (missing fields / missing `author_warning` finding).

- [ ] **Step 3: Implement Q7 payload and baseline audit changes**

1. In `stellaris_codex/api/state_helpers.py`: add optional `game_version: GameVersionInfo | None = None` to `build_mod_summary_payload()`, call `analyze_version_signals(desc, game_version, steam_entry)`, and add `version_detail`, `steam_delisted`, `author_warning`, `warning_snippet`, `confirmed_for_game`, `confirmed_snippet`, and `steam_updated_at` to the returned dict.
2. In `stellaris_codex/api/state.py`: pass `game_version=self.effective_game_version()` from `_serialize_mod()` into `build_mod_summary_payload()`.
3. In `stellaris_codex/api/schemas.py`: add the 7 optional/defaulted fields to `ModSummaryResponse` (if present).
4. In `stellaris_codex/validate/baseline.py`:
   - Keep `workshop_delisted` at `severity="info"`, update `title` to `f"Unavailable on Workshop: {desc.name}"` and `detail` to state that Steam Workshop returned `result=9` (item may be removed, hidden, or unlisted).
   - Emit `code="author_warning"`, `severity="info"`, `category="versions"`, `title=f"Author notice in title/description: {desc.name}"`, `detail=f'Matched text: "{sig.warning_snippet}"'`, `evidence_hash=make_evidence_hash("author_warning", reg_id, sig.warning_snippet)` when `sig.author_warning` is `True`.

- [ ] **Step 4: Run tests and lint**

Run: `python -m pytest tests/test_validate.py tests/test_api.py -q && ruff check stellaris_codex tests`
Expected: All tests PASS, ruff clean.

- [ ] **Step 5: Commit**

```bash
git add stellaris_codex/api/state_helpers.py stellaris_codex/api/state.py stellaris_codex/api/schemas.py stellaris_codex/validate/baseline.py tests/test_validate.py tests/test_api.py
git commit -m "feat(q7): expose version signals in mod payloads and add info author_warning finding"
```

---

### Task 2: Q8 Core — Streaming `gamestate` Token Extractor, LRU Cache & Ownership Engine

**Files:**
- Create: `stellaris_codex/playsets/save_content.py`
- Test: `tests/test_save_content.py`

**Interfaces:**
- Consumes: `WorldIndex`, `ModDescriptor` from `stellaris_codex/index/resolver.py` & `model/types.py`; `lookup_folder_rule` from `stellaris_codex/index/rules.py`; `is_codex_patch_registry_id` from `stellaris_codex/patch/source_tracking.py`; `SaveMeta`, `CampaignRecordsData`, `scan_recent_campaigns` from `stellaris_codex/playsets/saves.py`.
- Produces in `stellaris_codex/playsets/save_content.py`:
  - `MAX_GAMESTATE_BYTES = 512 * 1024 * 1024`
  - `SAVE_CONTENT_CAVEAT: str`
  - `PRIMARY_CATEGORIES: dict[str, str]` (the 22 gameplay categories)
  - `SHIP_DESIGN_CATEGORIES: dict[str, str]` (`common/ship_sizes`, `common/component_templates`)
  - `extract_save_tokens(sav_path: Path, *, chunk_size: int = 4 * 1024 * 1024, max_bytes: int = MAX_GAMESTATE_BYTES) -> frozenset[str]`
  - `SaveTokenCache(max_entries: int = 4)` with `get_or_scan(sav_path: Path, *, chunk_size: int = 4 * 1024 * 1024) -> tuple[frozenset[str], bool, int]` returning `(tokens, cache_hit, scan_ms)`
  - `select_default_save(campaigns: Sequence[SaveMeta], records: CampaignRecordsData, active_playset_slug: str | None) -> tuple[SaveMeta | None, Literal["linked_campaign", "most_recent", "none"]]`
  - `compute_playset_save_usage(world_index: WorldIndex, descriptors: Mapping[str, ModDescriptor], tokens: frozenset[str], *, compat_version: str | None = None, registry_id_filter: str | None = None) -> list[ModSaveUsage]`

- [ ] **Step 1: Write failing unit tests in `tests/test_save_content.py`**

Cover every spec requirement and review focus item:
1. `test_overridden_vanilla_civic_excluded`: Mod A overrides vanilla `civic_beacon_of_liberty` in `common/governments/civics`, save contains it → NOT reported for Mod A.
2. `test_codex_patch_redefinition_attributed_to_source_mod`: Mod A defines `building_mod_x`, enabled `mod/codex_patch_sort.mod` redefines `building_mod_x`, save contains `building_mod_x` → reported in Mod A's `primary_categories` with `also_in_patches=["Codex Patch Sort"]`.
3. `test_shared_non_patch_mod_id_reported_separately`: Mod A and Mod B (both non-patch) define `building_shared_y`, save contains it → `primary_match_count == 0`, `shared_match_count == 1`, reported under `shared_categories` with `also_defined_by` naming the other mod.
4. `test_new_primary_categories_and_technology_excluded`: `species_classes`, `pop_jobs` (including `02_siphon_pilot`), `zones`, `country_types`, `ethics`, `governments/authorities` all report in `primary_categories`; `common/technology` is excluded.
5. `test_ship_designs_separated`: `common/ship_sizes` and `common/component_templates` go to `ship_design_categories` (not `primary_categories`).
6. `test_possessive_regex_quoted_keys_and_hash_in_names`: `building=` does NOT match `buildin` or `building`; `"civic_foo"=` does NOT match `civic_foo`; `"civic_foo"` as value matches; `02_siphon_pilot` matches while `02_siphon_pilot=` and `12345` do not; `name="Fleet #1" civic="civic_bar"` keeps `civic_bar`.
7. `test_chunk_boundary_splits_and_4096_peel_cutoff`:
   - Split an ID across a small `chunk_size` (e.g. `chunk_size=16`) → captured intact.
   - Split `building=` right before `=` and `"civic_foo"=` right before `"=` → still excluded.
   - Construct a chunk with a trailing token/whitespace run crossing the 4096-byte peel cut-off (e.g. >4100-byte run or token starting before `len(buf) - 4096` and ending at EOF of chunk) → fallback triggers and captures the token intact.
8. `test_save_token_cache_key_and_lru`: Same `(path, mtime_ns, size)` returns `cache_hit=True` regardless of playset; touching/modifying the `.sav` invalidates (`cache_hit=False`); 5th distinct save evicts the oldest entry.
9. `test_corrupt_missing_gamestate_and_oversized_save`: Bad zip, missing `gamestate`, and `gamestate` exceeding `max_bytes` raise `ValueError` without caching.
10. `test_select_default_save`: Linked campaign save wins over newer unrelated save; falls back to newest save when unlinked; returns `(None, "none")` when empty.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_save_content.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'stellaris_codex.playsets.save_content'`.

- [ ] **Step 3: Implement `stellaris_codex/playsets/save_content.py`**

Implement:
- `_TOKEN_RE = re.compile(rb'(?<![A-Za-z0-9_.:-])([0-9]*+[A-Za-z_][A-Za-z0-9_.:-]{2,}+)(?![A-Za-z0-9_.:-]|\s*=|"\s*=)')`
- `_PEEL_RE = re.compile(rb'[A-Za-z0-9_.:-]+"?[ \t\r\n]*\Z')`
- Bounded tail peel in `extract_save_tokens()`:
  ```python
  cutoff = max(0, len(buf) - 4096)
  m = _PEEL_RE.search(buf, cutoff)
  if m is not None and m.start() == cutoff and cutoff > 0:
      m = _PEEL_RE.search(buf)
  ```
- No `#` comment stripping.
- `SaveTokenCache` with `OrderedDict` LRU (`max_entries=4`) and tiny internal `threading.Lock` protecting only dict lookup/update (never held during `extract_save_tokens()`).
- `compute_playset_save_usage()` separating vanilla exclusion, Codex patch attribution (`is_codex_patch_registry_id`), shared non-patch mods (`shared_categories`), and ship designs (`ship_design_categories`), skipping IDs with `len(obj_id) < 3` or `obj_id.isdigit()`.

- [ ] **Step 4: Run tests and lint**

Run: `python -m pytest tests/test_save_content.py -v && ruff check stellaris_codex tests`
Expected: All 10 tests PASS, ruff clean.

- [ ] **Step 5: Commit**

```bash
git add stellaris_codex/playsets/save_content.py tests/test_save_content.py
git commit -m "feat(q8): add streaming gamestate token extractor, LRU cache, and ownership engine"
```

---

### Task 3: Q8 API — Lock-Free `GET /api/saves/content-usage` Endpoint

**Files:**
- Modify: `stellaris_codex/api/state.py` (attach `self.save_token_cache = SaveTokenCache(max_entries=4)`)
- Modify: `stellaris_codex/api/schemas.py` (Pydantic response schemas for `/api/saves/content-usage`)
- Modify: `stellaris_codex/api/routers/saves.py` (add `GET /api/saves/content-usage`)
- Test: `tests/test_save_content_api.py`

**Interfaces:**
- Consumes: `SaveTokenCache`, `select_default_save`, `compute_playset_save_usage`, `SAVE_CONTENT_CAVEAT` from `stellaris_codex/playsets/save_content.py`; `validate_save_path`, `scan_recent_campaigns`, `read_save_meta` from `stellaris_codex/playsets/saves.py`.
- Produces: `GET /api/saves/content-usage?campaign_dir=...&save_filename=...&registry_id=...` returning `SaveContentUsageResponse` JSON.

- [ ] **Step 1: Write failing API tests in `tests/test_save_content_api.py`**

Cover:
1. `test_content_usage_default_linked_save_and_cache_reuse`: Default picks linked campaign save; changing playset order/enabled mods and re-calling returns `cache_hit=True` for the same save.
2. `test_content_usage_registry_id_filter_and_unknown_id`: Filtering by a valid `registry_id` returns only that mod; filtering by an unknown or patch `registry_id` returns `mods: []` with 200 and `caveat`.
3. `test_content_usage_no_saves_returns_empty_with_caveat`: Empty `save games/` returns `selected_save: None`, `selection_reason: "none"`, `available_saves: []`, `mods: []`, and `caveat`.
4. `test_content_usage_path_traversal_and_bad_save_rejected`: `campaign_dir="../x"` returns 400; corrupt `.sav` returns 422.
5. `test_content_usage_does_not_hold_state_lock_during_scan`: Monkeypatch `extract_save_tokens` to assert `state._lock.acquire(blocking=False)` succeeds (and releases) inside the scan call!

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_save_content_api.py -v`
Expected: FAIL (404 Not Found).

- [ ] **Step 3: Implement `GET /api/saves/content-usage`**

1. In `stellaris_codex/api/state.py`: initialize `self.save_token_cache = SaveTokenCache(max_entries=4)`.
2. In `stellaris_codex/api/schemas.py`: add `SaveContentMatchItem`, `SaveContentCategoryGroup`, `SaveContentModResult`, `SaveContentAvailableSave`, `SaveContentUsageResponse`.
3. In `stellaris_codex/api/routers/saves.py`: implement `@router.get("/api/saves/content-usage", response_model=SaveContentUsageResponse)`:
   - Briefly acquire `state._lock` to snapshot `user_dir`, `active_playset_slug`, `world_index`, `descriptors`, `compat_version`, `campaign_records`, and `save_token_cache` reference.
   - Release `state._lock`.
   - Discover recent saves (`scan_recent_campaigns`), resolve explicit save via `validate_save_path` (if both `campaign_dir` and `save_filename` provided; 400 if only one provided) or `select_default_save`.
   - Call `save_token_cache.get_or_scan(sav_path)` outside `state._lock` (map `ValueError` to HTTP 422, missing file to 404).
   - Call `compute_playset_save_usage(...)` and return response.

- [ ] **Step 4: Run tests and lint**

Run: `python -m pytest tests/test_save_content_api.py tests/test_saves.py -q && ruff check stellaris_codex tests`
Expected: All tests PASS, ruff clean.

- [ ] **Step 5: Commit**

```bash
git add stellaris_codex/api/state.py stellaris_codex/api/schemas.py stellaris_codex/api/routers/saves.py tests/test_save_content_api.py
git commit -m "feat(q8): add lock-free GET /api/saves/content-usage endpoint"
```

---

### Task 4: Q7 + Q8 Frontend — Load Order, Inspector, Baseline Panel, `SaveContentCheckModal`, Tests & Docs

**Files:**
- Modify: `web/src/api/types.ts` (Q7 fields on `ModSummary`, Q8 DTOs)
- Modify: `web/src/api/client.ts` (`getSaveContentUsage(params?)`)
- Modify: `web/src/views/LoadOrderView.tsx` (Q7 badges/dates + Q8 `"Check against save"` toolbar button, visible in Simple & Advanced modes; no prompt on mod toggle)
- Modify: `web/src/components/ModInspectorDrawer.tsx` (Q7 refined badges/notes + Q8 `"Check against save"` button for enabled non-patch mods)
- Modify: `web/src/components/validate/BaselineAuditPanel.tsx` (add `"author_warning"` to `DISABLE_ELIGIBLE_CODES`)
- Create: `web/src/components/SaveContentCheckModal.tsx` (modal with loading state, save selector, guardrail banner, name/ID filter, `"Show mods with 0 matches"` toggle keeping shared-only mods visible, visible ID chips, `"Also defined by: <mod>"`, patch notes, collapsed-by-default `"Ship designs"`)
- Modify: `web/src/App.tsx` (lift `SaveContentCheckModal` state shared by `LoadOrderView` and `ModInspectorDrawer`)
- Create: `web/src/__tests__/Q7Q8WarningsAndSaveCheck.test.tsx`
- Modify: `CHANGELOG.md`, `ARCHITECTURE.md`, `README.md`
- Rebuild: `stellaris_codex/static/`

**Interfaces:**
- Consumes: `GET /api/mods` Q7 fields (`version_detail`, `steam_delisted`, `author_warning`, `warning_snippet`, `confirmed_for_game`, `confirmed_snippet`, `steam_updated_at`); `GET /api/saves/content-usage`.
- Produces: `SaveContentCheckModal`, updated `LoadOrderView` / `ModInspectorDrawer` / `BaselineAuditPanel`, rebuilt `stellaris_codex/static/`.

- [ ] **Step 1: Write failing Vitest tests in `web/src/__tests__/Q7Q8WarningsAndSaveCheck.test.tsx`**

Cover:
1. Q7 `LoadOrderView`: `major_older` renders prominent warning badge; `minor_older` renders quiet version pill (without `"Outdated"`); `steam_delisted` renders amber `"Unavailable on Workshop"` with `"may be removed, hidden, or unlisted"` tooltip; `steam_updated_at` renders plain date and never `"abandoned"`; `confirmed_for_game` is never rendered as a confirmation badge; `author_warning` renders quiet info badge with snippet tooltip.
2. Q7 `ModInspectorDrawer`: displays amber `"Unavailable on Workshop"`, `author_warning` snippet, and neutral `"Mentions ..."` text with `confirmed_snippet`.
3. Q8 `SaveContentCheckModal`:
   - Shows loading state (`"Scanning save gamestate…"`) while request is pending.
   - Displays `"not checked"` caveat banner even when `mods` has zero matches or when `selected_save` is `null`.
   - Default playset view hides mods with `primary_match_count === 0 && shared_match_count === 0`, **keeps mods with only shared matches visible**, and toggling `"Show mods with 0 matches"` reveals zero-match mods.
   - Mod name / ID text filter filters results accurately.
   - Matched IDs are rendered visibly with `also in patch:` and `Also defined by:` labels.
   - `"Ship designs"` section starts collapsed and expands on click.
   - Switching the save dropdown ignores stale out-of-order responses.
4. Q8 no-auto-prompt: toggling a mod off in `LoadOrderView` does **not** call `api.getSaveContentUsage`.

- [ ] **Step 2: Run Vitest to verify tests fail**

Run: `npm test --prefix web -- src/__tests__/Q7Q8WarningsAndSaveCheck.test.tsx`
Expected: FAIL (missing component/types/UI).

- [ ] **Step 3: Implement Q7 + Q8 frontend, docs, and rebuild static assets**

1. Update `web/src/api/types.ts` and `web/src/api/client.ts`.
2. Update `web/src/views/LoadOrderView.tsx`, `web/src/components/ModInspectorDrawer.tsx`, and `web/src/components/validate/BaselineAuditPanel.tsx`.
3. Create `web/src/components/SaveContentCheckModal.tsx` and wire it in `web/src/App.tsx`.
4. Update `CHANGELOG.md`, `ARCHITECTURE.md`, and `README.md`.

- [ ] **Step 4: Run full frontend & backend verification (sequentially — never concurrently)**

Run sequentially:
1. `rtk bypass npm run lint --prefix web`
2. `web\node_modules\.bin\tsc.cmd --noEmit -p web/tsconfig.json`
3. `npm test --prefix web`
4. `npm run build --prefix web`
5. `python -m pytest -q`
6. `ruff check stellaris_codex tests`

Expected: All pass cleanly.

- [ ] **Step 5: Commit**

```bash
git add web/ stellaris_codex/static/ CHANGELOG.md ARCHITECTURE.md README.md
git commit -m "feat(q7+q8): add active-playset warnings UI, SaveContentCheckModal, and docs"
```
