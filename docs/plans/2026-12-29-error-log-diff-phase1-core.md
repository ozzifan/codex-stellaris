# Phase 1 Plan: Core `error.log` Parser, Attribution, Diff Engine & Baseline Store

**Date:** 2026-12-29  
**Feature Spec:** `docs/specs/2026-12-29-error-log-diff-design.md`  
**Phase:** 1 of 3 (`error-log-core`)

---

## Goal

Implement the pure-Python core for `error.log` multi-line parsing, bounded parse-time deduplication, disk-root stripping, per-occurrence Tier-1/Tier-2/knock-on attribution, staleness warnings, per-playset baseline persistence (with corrupt-file quarantine), baseline diffing, and `Baseline Health` integration—without touching FastAPI routes, React UI, or breaking any existing `validate/baseline.py` library compatibility contracts.

---

## Files to Create / Modify

1. **Create** `stellaris_codex/validate/error_log.py`
2. **Modify** `stellaris_codex/validate/baseline.py`
3. **Create** `tests/test_error_log_diff.py`
4. **Check / update (only if needed)** `tests/test_validate.py`

---

## Step-by-Step Implementation

### Step 1: Create `stellaris_codex/validate/error_log.py`

Pure Python module (zero FastAPI or `stellaris_codex.api` imports). Reuse `_ERROR_LOG_FILE_RE`, `_ERROR_LOG_BARE_PATH_RE`, and `_is_benign_error_log_line` from `stellaris_codex.validate.baseline` (import inside helper or via shared constants to avoid circular import).

**Constants & types:**
- `ERROR_BASELINE_SCHEMA_VERSION = 1`
- `ERROR_BASELINES_DIRNAME = ".error_baselines"`
- `MAX_MESSAGE_CHARS = 500`
- `MAX_SIGNATURES_PER_SIDE = 20_000`
- `MAX_LINE_BUCKETS_PER_GROUP = 500`
- `NoiseKind = Literal["duplicate_object", "descriptor", "empire_designs"]`
- `OverrideReason = Literal["tier1_file", "tier2_object"]`
- `CompareMode = Literal["last_run", "pinned", "all"]`
- `ErrorBaselineSchemaError(RuntimeError)`
- Regexes:
  - `_LOG_HEADER_RE = re.compile(r"^\[[^\]\r\n]+\](?:\[[^\]\r\n]+\])*:")`
  - `_WALL_CLOCK_RE = re.compile(r"^\[\d{2}:\d{2}:\d{2}\]")`
  - `_MISSING_MOD_RE = re.compile(r"Could not find files for mod:\s*([^\r\n]+)", re.IGNORECASE)`
  - `_LINE_NUM_RE = re.compile(r"\bline:?\s*(\d+)\b", re.IGNORECASE)`
  - `_BARE_LINE_SUFFIX_RE = re.compile(r":(\d+)\b")`
  - `_CPP_TAG_LINE_RE = re.compile(r"(\.(?:cpp|hpp|c|h)):\d+\]", re.IGNORECASE)`
  - `_DIGITS_RE = re.compile(r"\b\d+\b")`
  - `_HSPACE_RE = re.compile(r"[ \t]+")`
  - `_GAME_VERSION_LOG_RE = re.compile(r"Game Version:(?:.*\s)?(v?\d+\.\d+(?:\.\d+)?)", re.IGNORECASE)`
- Dataclasses (frozen where immutable):
  - `RawLogGroup(raw_norm_path: str | None, normalized_template: str, sample_message: str, occurrences: int, line_counts: tuple[tuple[int | None, int], ...])`
  - `DiskRootEntry(prefix: str, registry_id: str)`
  - `AggregatedLogEntry(signature_hash: str, loose_signature_hash: str, relpath: str | None, first_line: int | None, message: str, occurrences: int, line_counts: tuple[tuple[int | None, int], ...] = (), explicit_source_registry_id: str | None = None)`
  - `ErrorLogWarning(code: str, message: str)`
  - `ErrorBaselineEntry(signature_hash: str, loose_signature_hash: str, relpath: str | None, message: str, occurrences: int)`
  - `ErrorBaselineSlot(captured_at: str, log_mtime_ns: int, log_size: int, log_mtime_sec: float | None, game_version: str | None, enabled_mod_ids: list[str], total_occurrences: int, unique_signatures: int, truncated_signatures: int, entries: list[ErrorBaselineEntry])`
  - `ErrorBaselineRecord(playset_slug: str, last_run: ErrorBaselineSlot | None = None, pinned: ErrorBaselineSlot | None = None, warnings: list[str] = field(default_factory=list))`

**Functions:**
1. `truncate_message(text: str, limit: int = MAX_MESSAGE_CHARS) -> str`
   - Truncate strings longer than `limit` to `text[:limit - 1] + "…"`.
2. `group_log_entries(text: str) -> list[str]`
   - Split lines using `text.splitlines()`.
   - A line matching `_LOG_HEADER_RE` starts a new logical entry.
   - Non-empty lines not matching `_LOG_HEADER_RE` append (`"\n"`) to the current entry if one is active; otherwise (leading lines before the first header) each non-empty line becomes its own entry.
   - Blank lines are skipped.
3. `extract_raw_path_and_line(text: str) -> tuple[str | None, int | None]`
   - Match `_ERROR_LOG_FILE_RE` first (`group(1) or group(2)`), falling back to `_ERROR_LOG_BARE_PATH_RE`.
   - Normalize `\` -> `/`, strip whitespace, lowercase, preserving leading `/` for POSIX absolute path matching.
   - Line number: search `_LINE_NUM_RE` after `match.end()`; if using bare path and `_LINE_NUM_RE` misses, check `_BARE_LINE_SUFFIX_RE` immediately at `match.end()`.
4. `classify_noise_kind(joined: str, norm_path: str | None) -> NoiseKind | None`
   - `"duplicate_object"` if `_is_benign_error_log_line(joined)`.
   - `"descriptor"` if `"could not find files for mod" in joined.lower()`, or `norm_path` matches `mod/*.mod` (or contains `/mod/` ending with `.mod`), equals `descriptor.mod`, or ends with `/descriptor.mod`.
   - `"empire_designs"` if `norm_path` contains `"user_empire_designs"`.
5. `normalize_message_for_signature(message: str) -> str`
   - Truncate input to `MAX_MESSAGE_CHARS` first so templates are bounded.
   - Strip `_WALL_CLOCK_RE` prefix if present.
   - Replace `_CPP_TAG_LINE_RE` with `r"\1:#]"`.
   - Replace `_LINE_NUM_RE` with `"line:#"`.
   - Replace bare path line suffixes `(<root>/...\.ext):\d+\b` (and trailing `\.ext:\d+\b` after a disk-root strip) with `r"\1:#"`.
   - Collapse `[ \t]+` -> `" "` and strip each line.
6. `compute_signature_hashes(relpath: str | None, normalized_template: str) -> tuple[str, str]`
   - Returns `(signature_hash, loose_signature_hash)`, both 16-char SHA-256 hex digests:
     - Exact: `f"{relpath or ''}||{normalized_template}"`
     - Loose: `f"{relpath or ''}||{_DIGITS_RE.sub('#', normalized_template)}"`
7. `parse_raw_log_groups(text: str) -> tuple[tuple[RawLogGroup, ...], dict[str, int], tuple[str, ...], int]`
   - Groups entries, captures `_MISSING_MOD_RE` matches into deduplicated `missing_mod_paths`, filters noise into `noise_counts`, and aggregates **at parse time** on `(raw_norm_path, normalized_template)` with `line_counts` capped at `MAX_LINE_BUCKETS_PER_GROUP` (folding overflow into `None`).
   - Caps total retained groups at `MAX_SIGNATURES_PER_SIDE` by highest occurrence count, returning `truncated_groups` count.
8. `build_disk_roots(descriptors: Mapping[str, ModDescriptor], game_dir: Path | None, user_dir: Path | None) -> tuple[DiskRootEntry, ...]`
   - Builds normalized lowercased prefixes (`prefix = path.as_posix().replace("\\", "/").rstrip("/").lower() + "/"`) for every `desc.path`, `game_dir` (`"vanilla"`), and `user_dir` (`"__user_dir__"`), sorted by `(-len(prefix), prefix)`.
9. `aggregate_with_disk_roots(raw_groups: Sequence[RawLogGroup], disk_roots: Sequence[DiskRootEntry]) -> tuple[list[AggregatedLogEntry], dict[str, int]]`
   - Strips matched disk prefixes from `raw_norm_path` and from `sample_message` using a separator-insensitive (`\` or `/`), case-insensitive match so Windows backslash paths in message text are shortened cleanly.
   - Re-runs `normalize_message_for_signature(shortened_message)` **after** stripping so `…/common/x.txt:10` and relative `common/x.txt:10` hash identically.
   - Re-computes `(signature_hash, loose_signature_hash)` and merges any groups that collide after disk-root stripping, merging `line_counts` (capped at `MAX_LINE_BUCKETS_PER_GROUP`) and choosing `first_line` as the earliest non-`None` line.
   - Returns `(aggregated_entries, {})` (no redundant `__user_dir__` noise re-check needed because parse-time rules already match substrings on absolute paths).
10. `read_session_game_version(user_dir: Path | None, fallback: str | None = None) -> str | None`
    - Reads up to 4096 bytes from `<user_dir>/logs/game.log` (`encoding="utf-8", errors="replace"`), extracts `_GAME_VERSION_LOG_RE`, returns group 1 or `fallback`.
11. `classify_error_log_entries(entries: Sequence[AggregatedLogEntry], world_index: WorldIndex, descriptors: Mapping[str, ModDescriptor], compat_version: str | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]`
    - Builds `layer_by_idx`, `layer_by_reg`, `loca_winners` (filtered to `c.tier == "object" and c.category.startswith("localisation")`), and `replace_path_owners` (from `world_index.conflicts` where `c.tier == "file" and c.rule == "REPLACE_PATH"`, mapping `c.key.lower()` -> winner `registry_id` with fallback `"replace_path"` / `"Unknown (replace_path)"`).
    - Memoizes `lookup_folder_rule(relpath, compat_version=compat_version)` per `relpath` outside the per-occurrence loop.
    - Classifies each `(occ_line, occ_count)` occurrence independently (sorting numeric line buckets and walking sorted `fe.objects` once per entry) before aggregating by `(signature_hash, bucket, override_reason, overridden_by_registry_id, overridden_object_id)`:
      - Tier-1 shadowed explicit source file: when `explicit_source_registry_id` is set and not `"__user_dir__"` and `relpath` is present, check `active_hit = world_index.active_files.get(relpath)`. If `active_hit` exists and its layer does not match `explicit_source_registry_id`, or if `active_hit is None` and `explicit_source_registry_id` is an enabled mod in `layer_by_reg`, classify as **`overridden`** (`override_reason = "tier1_file"`), using `replace_path_owners.get(relpath)` when `active_hit is None`.
      - Active VFS lookup: `None` -> `knock_on` (`is_vanilla_file = explicit_source_registry_id == "vanilla"`, mapping `"__user_dir__"` explicitly to `knock_on`); `layer_idx == 0` -> `knock_on` (`is_vanilla_file = True`).
      - `layer_idx > 0`: check Tier-2 `fe.objects` spans on single-winner rules (`LIOS`, `FIOS`, `UNKNOWN_DEFAULT`, `LOCA_REPLACE`, `LOCA_ORDINARY`; never `MERGE`/`DUPL`). Overridden winner -> `overridden` (`override_reason = "tier2_object"`). Otherwise -> `active_mod`.
      - Pathless (`relpath is None`) -> `knock_on` (`is_vanilla_file = False`).
    - Returns `(active_items, knock_on_items, overridden_items)` ready for diffing & grouping.
12. `compute_staleness_warnings(user_dir: Path | None, error_log_mtime: float | None, playset: Playset | None, descriptors: Mapping[str, ModDescriptor], patches: Sequence[Mapping[str, Any]] | None, missing_mod_paths: Sequence[str]) -> list[ErrorLogWarning]`
    - Implements `dlc_load_newer`, `load_order_mismatch` (reusing `has_unapplied_changes`), `patch_undeployed` (derived from `list_patches()` dicts as `int(patch.get("entry_count") or 0) > 0 and (patch.get("last_deployed_sha") is None or patch.get("last_deployed_sha") != patch.get("latest_sha"))`, NOT `needs_deploy` alone), `patch_deployed_after_log` (checking deployed folder file mtimes > `error_log_mtime + 0.001`), and `mod_files_not_loaded`.
13. `build_baseline_slot(entries: Sequence[AggregatedLogEntry], *, log_mtime_ns: int, log_size: int, log_mtime_sec: float | None, game_version: str | None, enabled_mod_ids: Sequence[str], captured_at: str | None = None, truncated_groups: int = 0) -> ErrorBaselineSlot`
    - Sorts entries by `(-occurrences, signature_hash)`, caps at `MAX_SIGNATURES_PER_SIDE`, records `truncated_signatures`, and truncates messages to `MAX_MESSAGE_CHARS`.
14. `diff_error_log_report(*, log_available: bool, playset_slug: str | None, error_log_mtime: float | None, error_log_size: int, session_game_version: str | None, compare_mode: CompareMode, baseline_record: ErrorBaselineRecord | None, baseline_slot: ErrorBaselineSlot | None, staleness_warnings: Sequence[ErrorLogWarning], noise_counts: Mapping[str, int], active_items: Sequence[Mapping[str, Any]], knock_on_items: Sequence[Mapping[str, Any]], overridden_items: Sequence[Mapping[str, Any]], world_index: WorldIndex, descriptors: Mapping[str, ModDescriptor], truncated_groups: int = 0) -> dict[str, Any]`
    - Computes exact match on `signature_hash` first, then `loose_signature_hash` fallback (`matched_via_fuzzy = True`, counted in `active_fuzzy_matched_unique`).
    - Groups `active_mod` items into `mod_groups` sorted by `(-new_unique, -new_occurrences, load_order, registry_id)`.
    - Sorts `entries`, `knock_on_entries`, and `overridden_entries` with `signature_hash` as final deterministic tiebreaker.
    - Returns the full `ErrorLogReportResponse`-shaped dictionary from §3.5.1.
15. `ErrorBaselineStore`:
    - `__init__(self, playsets_root: Path, *, read_only: bool = False)`
    - Sidecar path: `self.playsets_root / ERROR_BASELINES_DIRNAME / f"{validate_slug(slug)}.json"`.
    - Thread-safe (`threading.RLock()`), writes via `atomic_write_json`.
    - `load(slug) -> ErrorBaselineRecord`: validates root dict, `schema_version` (`int`, not `bool`), `last_run`/`pinned` slot dict shapes, and every entry dict's field types (`signature_hash`, `loose_signature_hash`, `relpath`, `message`, `occurrences`); quarantines malformed JSON or wrong-shape payloads to `<slug>.json.corrupt.<ts>` when writable (mirroring `PlaysetTriageStore`); logs warning and treats `schema_version > 1` as empty with `has_newer_schema` guard.
    - `save_last_run(slug, slot) -> ErrorBaselineRecord` (raises `PermissionError` if `read_only`, `ErrorBaselineSchemaError` if existing file has newer schema).
    - `save_pinned(slug, slot) -> ErrorBaselineRecord` (same guards).
    - `clear_pinned(slug) -> ErrorBaselineRecord` (unlinks sidecar when both `last_run` and `pinned` are `None`).
    - `delete_baseline(slug) -> bool` (raises `PermissionError` if `read_only`).

### Step 2: Update `stellaris_codex/validate/baseline.py`

1. Keep `_ERROR_LOG_FILE_RE`, `_ERROR_LOG_BARE_PATH_RE`, `_is_benign_error_log_line`, and `extract_error_log_path` **completely unchanged**.
2. Extend `ErrorLogCache` with optional default fields after `mtime_sec`:
   - `raw_groups: tuple[RawLogGroup, ...] = ()`
   - `noise_counts: dict[str, int] = field(default_factory=dict)`
   - `missing_mod_paths: tuple[str, ...] = ()`
   - `truncated_groups: int = 0`
   This preserves positional `ErrorLogCache(size, mtime_ns, relpath_counts, mtime_sec)` construction.
3. Update `parse_error_log_cached` to:
   - Return `(dict(cache.relpath_counts), cache.mtime_sec, cache)` immediately on `(size, mtime_ns)` hit (`cache2 is cache1`).
   - On cache miss, parse raw groups via `parse_raw_log_groups(text)` AND populate legacy `relpath_counts` (`lstrip("/")`-ed, lowercased, forward-slash keys) from non-noise lines so `relpath_counts` stays backward-compatible.
4. Extend `BaselineReport` with optional `error_log_summary: dict[str, Any] | None = None`.
5. Extend `audit_baseline(...)` with optional keyword args `error_baseline: ErrorBaselineSlot | None = None`, `error_baseline_source: Literal["last_run", "pinned"] | None = None`, `game_dir: Path | None = None`:
   - When `include_error_log` and `user_dir/logs/error.log` exist, if `out_cache` came from a legacy positional `ErrorLogCache` (`raw_groups == () and relpath_counts`), re-parse with `cache=None` so `raw_groups` is populated.
   - Derive active mod error entries from `out_cache.raw_groups` -> `aggregate_with_disk_roots` -> `classify_error_log_entries` (using `world_index` & `compat_version`).
   - Apply Option A formatting:
     - `error_baseline is None`: legacy `severity="info"`, `title=f"Engine log errors in {layer.mod_name} ({total_hits})"`, `evidence_hash=make_evidence_hash("engine_log_errors", layer.registry_id, sorted(path_counts.keys()))`.
     - `error_baseline is not None` and `new_unique > 0`: `severity="warning"`, `title=f"New engine log errors in {layer.mod_name} ({new_unique} new, {total_hits} total)"`, `evidence_hash=make_evidence_hash("engine_log_errors", layer.registry_id, "new", sorted(new_sig_hashes))`.
     - `error_baseline is not None` and `new_unique == 0`: `severity="info"`, `title=f"Engine log errors in {layer.mod_name} (0 new, {total_hits} baseline)"`, `evidence_hash=make_evidence_hash("engine_log_errors", layer.registry_id, sorted(path_counts.keys()))`.
   - Populate `report.error_log_summary` (`log_available`, `compare_mode` = `error_baseline_source` if `error_baseline is not None` else `"all"`, `has_baseline`, `active_new_unique`, `active_total_unique`).
6. Update `overlay_baseline_triage(...)` return dict to include `"error_log_summary": report.error_log_summary`.

### Step 3: Write Comprehensive Unit Tests (`tests/test_error_log_diff.py`)

Cover:
- Multi-line grouping with `_LOG_HEADER_RE` (including `[12:34:56][a.cpp:1]:` and `[t][x.cpp:1]:`), leading unheaded lines, blank lines, and `[HH:MM:SS]` stripping.
- Line-shift-proof signature stability (inserting lines above an error preserves `signature_hash`), C++ tag line-number normalization (`effect_impl.cpp:88` vs `effect_impl.cpp:112`), and `loose_signature_hash` fuzzy fallback matching.
- Bounded dedup: repeated identical lines collapse into 1 `RawLogGroup`, message truncation at 500 chars, `MAX_LINE_BUCKETS_PER_GROUP` folding, `MAX_SIGNATURES_PER_SIDE` cap reporting `truncated_signatures`.
- Noise filtering (`duplicate_object`, `descriptor`, `empire_designs`) and `_MISSING_MOD_RE` capture.
- Disk-root stripping for Windows drive paths (including `\` in message text), UNC paths, POSIX paths, `"__user_dir__"` unmatched knock-on handling, and verifying that an absolute-path error and its relative-path equivalent produce identical `signature_hash`.
- Per-occurrence Tier-2 classification splitting one signature across an overridden block line and an active block line; Tier-1 shadowed file via explicit disk path (enabled mod, disabled mod, and vanilla); `REPLACE_PATH` owner lookup; `MERGE`/`DUPL` staying active; `LOCA_REPLACE` override (`c.tier == "object"`); vanilla & pathless `knock_on`.
- `read_session_game_version`: extracting version from `game.log` and falling back when missing.
- `ErrorBaselineStore`: save/load `last_run` & `pinned`, `clear_pinned` unlinking when empty, `delete_baseline`, `read_only=True` raising `PermissionError`, corrupt JSON AND valid-JSON wrong-shape quarantine to `.corrupt.<ts>`, newer `schema_version` raising `ErrorBaselineSchemaError` on write while reading safely.
- `compute_staleness_warnings`: all 5 warning codes (`dlc_load_newer`, `load_order_mismatch`, `patch_undeployed` including never-deployed `last_deployed_sha=None` patches, `patch_deployed_after_log`, `mod_files_not_loaded`).
- `diff_error_log_report`: `compare_mode="all"` (`is_new=True`, `matched_via_fuzzy=False`, `baseline_occurrences=None`, unchanged counts 0), fuzzy matching and `baseline_occurrences` on `knock_on` and `overridden` entries, deterministic sort tiebreakers, and `truncated_signatures`.
- `audit_baseline` integration: default `error_baseline=None` exact count-delta regression test on a file with object spans (active + overridden lines), positional legacy `ErrorLogCache` (`raw_groups=()`), `error_baseline` Case A (`warning`, `-2` health score, `new` evidence hash re-surfacing), Case B (`info`, `0 new`), and `"error_log_summary"` asserted through `overlay_baseline_triage(...)`.
- Add a line under `## [Unreleased]` in `CHANGELOG.md` noting improved `error.log` parsing/filtering/Tier-2 exclusion.

---

## Verification Commands

```bash
ruff check stellaris_codex tests
python -m pytest -q
```
