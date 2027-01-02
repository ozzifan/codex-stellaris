# Q7 + Q8 Phase 1 Implementation Plan: Q7 Version Signals Backend

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans or superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Expose memoized `analyze_version_signals()` metadata (including `confirmed_match` and synthetic `"target"` codename guard) on `/api/mods` and `/api/mods/{id}`, keep `workshop_delisted` at `info` with updated unavailable wording, and emit `author_warning` as an `info` finding with its matched snippet in `audit_baseline()`.

**Architecture:** Fix `extract_game_codename()` and add `confirmed_match: str` to `VersionSignal` in `stellaris_codex/validate/rules.py`. Add a `cache_stamp()` helper on `SteamWorkshopClient` so `CodexState` can memoize `VersionSignal` per `(registry_id, steam_cache_stamp, compat_version, codename, supported_version, name)` without re-running regex scans on every `/api/mods` refresh. Thread the optional `game_version` and precomputed `version_signal` into `build_mod_summary_payload()` (`state_helpers.py`, called by `state._serialize_mod()`), and update `audit_baseline()` in `validate/baseline.py`.

**Tech Stack:** Python 3.11+, FastAPI, pytest, ruff.

**Spec:** `docs/specs/2027-01-02-playset-warnings-and-save-content-check-design.md`

## Global Constraints

- Work on branch `feat/playset-warnings-and-save-content-check`; never commit or push to `main`.
- Python 3.11+ compatible.
- Never label any mod `"Abandoned"`, `"Probably fine"`, or `"Safe to remove"`.
- Keep `workshop_delisted` at `severity="info"` in `audit_baseline()` (do not bump to `warning`).
- Do not change `code="workshop_delisted"` (preserves triage compatibility).
- `author_warning` must have `severity="info"`, `category="versions"`, `registry_ids=(reg_id,)`, `suggested_action=""`, and include the matched snippet in `detail`.
- Never run `web/` lint/test/build concurrently with `pytest`.

---

### Task 1: `extract_game_codename()` guard & `confirmed_match` on `VersionSignal`

**Files:**
- Modify: `stellaris_codex/validate/rules.py:78-88,109-125,204-235`
- Test: `tests/test_validate.py`

**Interfaces:**
- Produces:
  - `VersionSignal.confirmed_match: str = ""` (exact matched version like `"4.6"` or codename like `"Cygnus"`, else `""`).
  - `extract_game_codename(game_version: GameVersionInfo | None) -> str | None` ignoring `"target"` (case-insensitive) alongside `"stellaris"`, `"version"`, `"patch"`, `"beta"`.

- [ ] **Step 1: Write failing tests in `tests/test_validate.py`**
  - `test_extract_game_codename_ignores_synthetic_target_prefix`:
    - `GameVersionInfo(version="Target v4.5", raw_version="4.5", mods_compatibility_version="4.5")` → `extract_game_codename(...) is None`.
    - `analyze_version_signals(desc, gv, {"description": "Target audience: everyone"})` → `confirmed_for_game is False`, `confirmed_match == ""`.
  - `test_analyze_version_signals_sets_confirmed_match_for_version_and_codename`:
    - Description containing `"broken in 4.6"` with `mods_compatibility_version="4.6"` → `confirmed_for_game is True`, `confirmed_match == "4.6"`, `"broken in 4.6" in confirmed_snippet`.
    - Description containing `"updated for Cygnus"` with `version="Stellaris v4.6.0 (Cygnus)"` and no `"4.6"` → `confirmed_for_game is True`, `confirmed_match == "Cygnus"`.

- [ ] **Step 2: Run tests to verify failure**
  - Run: `python -m pytest tests/test_validate.py -k "target_prefix or confirmed_match" -v`
  - Expected: FAIL (`AttributeError` / assertion failure).

- [ ] **Step 3: Implement in `stellaris_codex/validate/rules.py`**
  - Add `"target"` to the ignored lowercase token set in `extract_game_codename()`.
  - Add `confirmed_match: str = ""` field to `VersionSignal` dataclass.
  - Set `confirmed_match = f"{g_major}.{g_minor}"` on version match and `confirmed_match = codename` on codename match in `analyze_version_signals()`.

- [ ] **Step 4: Run tests and lint**
  - Run: `python -m pytest tests/test_validate.py -v && ruff check stellaris_codex/validate/rules.py tests/test_validate.py`
  - Expected: PASS, ruff clean.

- [ ] **Step 5: Commit**
  - `git add stellaris_codex/validate/rules.py tests/test_validate.py`
  - `git commit -m "feat(q7): ignore synthetic target codename and add confirmed_match to VersionSignal"`

---

### Task 2: Memoized `VersionSignal` on `CodexState` & `build_mod_summary_payload()`

**Files:**
- Modify: `stellaris_codex/playsets/steam_api.py:62-95`
- Modify: `stellaris_codex/api/state_helpers.py:74-140`
- Modify: `stellaris_codex/api/state.py:130-150,1097-1114`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `VersionSignal`, `analyze_version_signals`, `extract_game_codename` from `stellaris_codex/validate/rules.py`.
- Produces:
  - `SteamWorkshopClient.cache_stamp(self) -> tuple[int, int] | None` returning `(stat.st_mtime_ns, stat.st_size)` or `None` if cache file is absent.
  - `CodexState._version_signal_for(self, desc: ModDescriptor, steam_items: dict[str, dict[str, Any]], game_version: GameVersionInfo | None) -> VersionSignal` memoized in `self._version_signal_cache`.
  - `build_mod_summary_payload(..., game_version: GameVersionInfo | None = None, version_signal: VersionSignal | None = None) -> dict[str, Any]` adding:
    - `version_detail`
    - `steam_delisted`
    - `author_warning`
    - `warning_snippet`
    - `confirmed_for_game`
    - `confirmed_match`
    - `confirmed_snippet`
    - `steam_updated_at`

- [ ] **Step 1: Write failing tests in `tests/test_api.py`**
  - `test_mod_summary_exposes_q7_version_signals`:
    - Call `GET /api/mods` with mocked `steam_items` containing a `major_older` mod (`result=9`, `time_updated=1700000000`, description `"broken in 4.6"`), a `minor_older` mod, and a mod titled `"[OBSOLETE] Old Mod"`.
    - Assert all 8 fields exist with accurate values (`version_detail`, `steam_delisted`, `author_warning`, `warning_snippet`, `confirmed_for_game`, `confirmed_match`, `confirmed_snippet`, `steam_updated_at`).
  - `test_version_signal_memoization_skips_repeat_regex_scans`:
    - Spy on `stellaris_codex.api.state.analyze_version_signals` (or `state_helpers`), call `state._serialize_mod(...)` twice with unchanged Steam cache stamp and game version → called once; touch Steam cache file (new `mtime_ns` via `os.utime`) and call again → called a second time.

- [ ] **Step 2: Run tests to verify failure**
  - Run: `python -m pytest tests/test_api.py -k "q7_version_signals or memoization" -v`
  - Expected: FAIL.

- [ ] **Step 3: Implement**
  - In `stellaris_codex/playsets/steam_api.py`: add `cache_stamp(self) -> tuple[int, int] | None`.
  - In `stellaris_codex/api/state_helpers.py`: accept optional `game_version: GameVersionInfo | None = None` and `version_signal: VersionSignal | None = None` in `build_mod_summary_payload()`. Use `version_signal` if supplied, else call `analyze_version_signals(desc, game_version, steam_entry)`. Add the 8 Q7 fields to the returned dict.
  - In `stellaris_codex/api/state.py`: initialize `self._version_signal_cache: dict[tuple[Any, ...], VersionSignal] = {}` (and guard access cleanly with `self._lock` or copy-free dict lookup/assign). Add `_version_signal_for(...)` keyed by `(desc.registry_id, self.steam_client.cache_stamp(), compat_version, codename, desc.supported_version, desc.name)`. Update `_serialize_mod()` to pass `game_version=eff_gv` and `version_signal=sig` into `build_mod_summary_payload()`.

- [ ] **Step 4: Run tests and lint**
  - Run: `python -m pytest tests/test_api.py -q && ruff check stellaris_codex/playsets/steam_api.py stellaris_codex/api/state_helpers.py stellaris_codex/api/state.py tests/test_api.py`
  - Expected: PASS, ruff clean.

- [ ] **Step 5: Commit**
  - `git add stellaris_codex/playsets/steam_api.py stellaris_codex/api/state_helpers.py stellaris_codex/api/state.py tests/test_api.py`
  - `git commit -m "feat(q7): expose memoized version signals in mod summary payloads"`

---

### Task 3: Baseline Audit `workshop_delisted` wording & `author_warning` finding

**Files:**
- Modify: `stellaris_codex/validate/baseline.py:982-1005`
- Test: `tests/test_validate.py`

**Interfaces:**
- Consumes: `sig.steam_delisted`, `sig.author_warning`, `sig.warning_snippet` from `analyze_version_signals()`.
- Produces:
  - `workshop_delisted`: `severity="info"`, `category="launcher"`, `title=f"Unavailable on Workshop: {desc.name}"`, `detail` explaining `result=9` means the item may be removed, hidden, or unlisted.
  - `author_warning`: `severity="info"`, `category="versions"`, `title=f"Author notice in title/description: {desc.name}"`, `detail=f'Matched text: "{sig.warning_snippet}"'`, `registry_ids=(reg_id,)`, `suggested_action=""`, `evidence_hash=make_evidence_hash("author_warning", reg_id, sig.warning_snippet)`.

- [ ] **Step 1: Write failing test in `tests/test_validate.py`**
  - `test_baseline_workshop_unavailable_and_author_warning_info`:
    - Active Mod A with Steam `result=9` → finding `code="workshop_delisted"`, `severity="info"`, `"Unavailable on Workshop"` in `title`, `"removed, hidden, or unlisted"` in `detail`.
    - Active Mod B with Steam title `"[OBSOLETE] Legacy Mod"` → finding `code="author_warning"`, `severity="info"`, `category="versions"`, `registry_ids == (mod_b_id,)`, `suggested_action == ""`, `"OBSOLETE"` in `detail`.

- [ ] **Step 2: Run test to verify failure**
  - Run: `python -m pytest tests/test_validate.py -k "workshop_unavailable_and_author_warning" -v`
  - Expected: FAIL.

- [ ] **Step 3: Implement in `stellaris_codex/validate/baseline.py`**
  - Update the `workshop_delisted` finding `title` and `detail` while keeping `code="workshop_delisted"` and `severity="info"`.
  - Add the `if sig.author_warning:` block emitting `code="author_warning"` as specified.

- [ ] **Step 4: Run full validation tests & lint**
  - Run: `python -m pytest tests/test_validate.py -q && ruff check stellaris_codex/validate/baseline.py tests/test_validate.py`
  - Expected: PASS, ruff clean.

- [ ] **Step 5: Commit**
  - `git add stellaris_codex/validate/baseline.py tests/test_validate.py`
  - `git commit -m "feat(q7): update workshop_delisted wording and emit info author_warning finding"`
