# Game Update Report & Version Migration Knowledge Scanner — Design Specification

**Date:** 2027-01-01  
**Feature Slug:** `game-update-report`  
**Roadmap Item:** `Q5`  
**Parent Project:** Codex: Stellaris (`stellaris_codex`)

---

## 1. Goal, Users & Guardrails

When *Stellaris* receives a game update, mod tinkerers and mod developers need to know **concretely** which mods in their active playset are touched by changed vanilla files, known version-migration breaking patterns, removed script commands, or new `error.log` entries.

`Q5` adds a unified **Game Update** sub-tab under **Validate** (`ValidateView.tsx`) powered by two standalone pure-Python validation engines:

1. **Changed Vanilla Overlap (`stellaris_codex/validate/vanilla_diff.py`):** Compares two archived vanilla snapshots from `VanillaSnapshotStore` (`Q2`) by file SHA-256 and Clausewitz/localisation object `normalized_hash`, intersects changed vanilla files and objects with the active playset's `WorldIndex`, and provides lazy on-demand **Old Vanilla → New Vanilla → Mod** diffs.
2. **Version Migration Knowledge Scanner (`stellaris_codex/validate/migration_rules.py`):** Scans active playset mod files against bundled version-migration rule packs (`stellaris_codex/knowledge/4.6.json`, shipping 83 curated 4.x migration rules including `inline-script-formula-variable` for `common/inline_scripts/` `@x = @[ ... ]` missing `""`) and optional user rule packs in `<data_root>/knowledge/*.json`. Separates **Active (winning)** hits from **Overridden** hits so already-patched mods do not drown out unpatched breakage.
3. **Unified Per-Mod Rollup:** Joins Changed Vanilla Overlap and Migration Rule hits with cached **Script Docs** (`validate/script_check.py`) and **Error Log** (`api/error_log_capture.py`) counts by `registry_id`, with one-click deep links to those existing Validate sub-tabs.

### Non-Goals & Hard Guardrails
- **Hard Guardrail (`X4` — Factual Signals Only):** Never label any mod `"Probably fine"`, `"Safe"`, `"Compatible"`, or `"Up to date"`. Display an explicit disclaimer that a clean scan only means zero matched signals and does not guarantee runtime compatibility.
- **Strictly Read-Only:** Never modifies `<game_dir>`, `<user_dir>`, Workshop mods, or `<data_root>/vanilla_snapshots/`. Both pure-Python engines and the scan/diff endpoints work when `CodexState(read_only=True)` is used (e.g., standalone/test invocations) and never create `<data_root>/knowledge/` eagerly.
- **Graceful Degradation (Missing / Uncaptured / Corrupt Snapshots):** When fewer than two snapshots exist, when the installed game version does not yet have a snapshot (e.g., Stellaris was running when Codex started or re-indexed), or when a snapshot zip is corrupt/unreadable, the Changed Vanilla Overlap section reports `available: false` with a specific reason while the Migration Knowledge Scanner, Script Docs rollup, and Error Log rollup still run normally.
- **No Duplicated Script Docs / Error Log UIs:** Reuse existing `ScriptDocPanel` and `ErrorLogPanel` via cached summary counts and tab deep links rather than duplicating their full UIs.
- **No `CACHE_VERSION` or Snapshot Format Bump:** Consumes the existing `SNAPSHOT_FORMAT_VERSION = 1` zip layout (`manifest.json`, `index.json`, `game/<relpath>`) as-is.

---

## 2. Approaches Considered

| Approach | Summary | Trade-offs |
|---|---|---|
| **1. Modular `validate/` engines + lazy diff loading (Selected)** | Two pure-Python modules (`validate/vanilla_diff.py`, `validate/migration_rules.py`), epoch-cached on `CodexState`, with `GET /api/validate/game-update`, `POST /api/validate/game-update/scan`, and on-demand `GET /api/validate/game-update/diff`. | One extra endpoint and two backend modules, but keeps scan payloads small and fast (no megabytes of inline file text), matches `script_check.py` / `error_log.py` patterns, and keeps both engines cleanly reusable standalone. |
| **2. Single monolithic `game_update.py` with inline diff payloads** | One combined backend module and one `POST .../scan` endpoint returning overlap, migration hits, and all unified diffs in a single JSON payload. | Fewer files and one fewer endpoint, but reads and diffs every changed vanilla + mod file up front even for files never opened, bloats responses, and couples snapshot diffing to regex migration scanning. Rejected. |

---

## 3. Architecture & Detailed Design

### 3.1 `VanillaSnapshotStore` Read Helpers (`stellaris_codex/vanilla_snapshots.py`)

Add two thread-safe, read-only methods on `VanillaSnapshotStore` (acquiring `self._io_lock` and validating keys via `validate_snapshot_key`):

- `read_snapshot_index(self, snapshot_id: str) -> dict[str, Any]`:
  - Validates `snapshot_id`, opens `<snapshots_dir>/<snapshot_id>.zip`, reads and parses `index.json` (`text_files`, `binary_files`).
  - Raises `FileNotFoundError` if the zip does not exist, `ValueError` on invalid key or corrupt/malformed archive.
- `read_snapshot_text(self, snapshot_id: str, norm_relpath: str, *, max_bytes: int = 2_000_000) -> tuple[str, bool]`:
  - Validates `snapshot_id` and normalizes `norm_relpath` (`.replace("\\", "/").lstrip("/").lower()`).
  - Locates `game/<display_path>` by scanning `zf.namelist()` case-insensitively (avoiding parsing the ~35 MB `index.json` on every diff request), reads up to `max_bytes + 1` bytes from that member (default 2 MB so large vanilla English localisation files ~660 KB are not truncated before object slicing), decodes UTF-8 (`utf-8-sig`, `errors="replace"`), and returns `(text, truncated)`.
  - Raises `FileNotFoundError` if the snapshot or member does not exist.

---

### 3.2 Changed Vanilla Overlap Engine (`stellaris_codex/validate/vanilla_diff.py`)

Pure-Python module (no FastAPI or `stellaris_codex.api` imports).

#### Data Structures
- `ChangedVanillaObject`: `group_category: str`, `object_id: str`, `kind: str`, `change: Literal["added", "removed", "modified"]`, `old_relpath: str | None`, `new_relpath: str | None`
- `ModOverlapItem`:
  - `registry_id: str`
  - `mod_name: str`
  - `vanilla_relpath: str` (normalized; points to new vanilla path if present, else old vanilla path for removed files/objects)
  - `mod_relpath: str` (normalized; equals `vanilla_relpath` for Tier 1 same-path overrides, or the mod's own file such as `common/buildings/zz_mymod.txt` for cross-file Tier 2 object overrides)
  - `display_path: str` (display path of `mod_relpath`)
  - `category: str` (from `lookup_folder_rule`)
  - `vanilla_change: Literal["modified", "removed", "added"]`
  - `overlap_scope: Literal["file", "object"]`
  - `object_id: str | None` (present when `overlap_scope == "object"`)
  - `object_kind: str | None`
  - `object_change: Literal["modified", "removed", "added"] | None`
  - `is_winner: bool` (True if this mod is the Tier 1 winning layer for `mod_relpath`, or Tier 2 winning layer for `(group_category, object_id)`)
  - `overridden_by: str | None` (winning mod name when `is_winner` is False)
- `VanillaOverlapReport`:
  - `available: bool` (False if `<2` snapshots or either requested snapshot is missing)
  - `reason: str | None` (human-readable reason when `available` is False, e.g. `"Need at least two vanilla snapshots to compare game versions."`)
  - `old_snapshot_id: str | None`
  - `new_snapshot_id: str | None`
  - `changed_vanilla_file_count: int` (total modified + removed + added vanilla text files)
  - `modified_vanilla_file_count: int`
  - `removed_vanilla_file_count: int`
  - `added_vanilla_file_count: int`
  - `total_overlaps: int`
  - `active_overlaps: int`
  - `overridden_overlaps: int`
  - `warnings: list[str]` (e.g., notice when `old_index["cache_version"] != new_index["cache_version"]`, or when snapshot IDs are ordered `old > new`)
  - `truncated: bool` (True if `items` was capped)
  - `total_items: int` (total pre-cap item count, equals `total_overlaps`)
  - `per_mod_counts: dict[str, dict[str, int]]` (pre-cap counts per `registry_id`: `{"active": int, "overridden": int}`, so the per-mod rollup table is never under-reported when `items` is capped)
  - `items: list[ModOverlapItem]` (capped at `MAX_OVERLAP_ITEMS = 1000` using round-robin selection across mods after sorting each mod's items by `is_winner` desc, `mod_relpath`, `object_id`, so mods late in the alphabet keep representative rows when a major update exceeds 1000 overlaps)

#### Diff & Intersection Algorithm (`analyze_vanilla_overlap`)
1. Read `old_index = store.read_snapshot_index(old_snapshot_id)` and `new_index = store.read_snapshot_index(new_snapshot_id)`.
   - Catch `(OSError, ValueError, zipfile.BadZipFile, RuntimeError, KeyError)` per snapshot and return `VanillaOverlapReport(available=False, reason=...)` on failure so a corrupt or missing zip never aborts the migration scan or returns HTTP 500.
   - If `old_index.get("cache_version") != new_index.get("cache_version")`, append a non-blocking warning noting that object-level diffs in modified files may include newly indexed folders from a Codex parser upgrade.
   - Compare snapshot versions numerically (parsed from leading `X.Y.Z` segments); if `old_version > new_version`, append a non-blocking warning that `From` is newer than `To` and `added`/`removed` labels are inverted.
2. Compare `old_text = old_index["text_files"]` vs `new_text = new_index["text_files"]`:
   - `added`: keys in `new_text - old_text` (included as `vanilla_change = "added"` so an existing mod that happened to create a file vanilla later added is surfaced as a new collision).
   - `removed`: keys in `old_text - new_text`.
   - `modified`: keys in both where `old_entry["sha256"] != new_entry["sha256"]`.
3. Build a global changed-object index **only across `modified | removed | added` files** (skipping byte-identical files where `old_sha256 == new_sha256`, which avoids false `"added"` objects when `cache_version` differs across snapshots while still catching objects moved between changed files):
   - For every non-`FILE_ONLY` changed file in `old_text` / `new_text`, map `(group_category, object_id, kind) -> list[(relpath, normalized_hash)]` using `lookup_folder_rule` (grouping `LOCA_REPLACE`/`LOCA_ORDINARY` under `"localisation/english"` just like `resolve_world_index`).
   - Compare old vs. new hash multisets per `(group_category, object_id, kind)`:
     - Present only in old -> `removed` (`old_relpath` set, `new_relpath = None`).
     - Present only in new -> `added` (`old_relpath = None`, `new_relpath` set).
     - Present in both with different hashes -> `modified` (`old_relpath` and `new_relpath` set; if an object merely moved between two changed vanilla files with an identical `normalized_hash`, it is unchanged).
4. Intersect against active playset layers (`world_index.layers` where `layer.layer_index > 0`), using a shared winner-classification helper that respects Tier 1 shadowing, `replace_path` suppression, `MERGE`/`DUPL`, and localisation:
   - **Shared Tier 1 + Tier 2 winner check** for `(layer, fe, group_category, rule_spec, object_id)`:
     - Build a `layer_name_by_idx = {l.layer_index: l.mod_name for l in world_index.layers}` lookup once.
     1. Look up `active_entry = world_index.active_files.get(fe.relpath)`.
        - If `active_entry is None`: file was suppressed by `replace_path` → `is_winner = False`, `overridden_by` resolved from the matching `rule == "REPLACE_PATH"` `ConflictRecord` via `layer_name_by_idx[conflict.winner_layer]` (falling back to `"replace_path"` if absent).
        - If `active_entry[0] != layer.layer_index`: file lost Tier 1 → `is_winner = False`, `overridden_by = layer_name_by_idx.get(active_entry[0], "another mod")`.
     2. Otherwise the file won Tier 1. For `overlap_scope == "file"`, `is_winner = True`.
     3. For `overlap_scope == "object"`:
        - If `rule_spec.rule in ("MERGE", "DUPL")`: every non-shadowed file/block loads in Stellaris → `is_winner = True`, `overridden_by = None`.
        - If `group_category.startswith("localisation")` (not populated in `world_index.winning_objects` per `resolver.py:151-155`): check an index of localisation `ConflictRecord`s from `world_index.conflicts` filtered to `c.category.startswith("localisation")` and keyed by `(c.category, c.key)` (so localisation keys that match `common/*` entity IDs never collide). Since `ConflictRecord` stores `winner_layer: int` (no `winner_mod` field), resolve `overridden_by` via `layer_name_by_idx.get(conflict.winner_layer)` (or the `timeline` entry with `status == "winner"`). If `conflict.winner_layer != layer.layer_index`, `is_winner = False`; otherwise `is_winner = True`.
        - Otherwise look up `winning = world_index.winning_objects.get((group_category, object_id))`; if `winning is not None and winning.winner_layer != layer.layer_index`, `is_winner = False`, `overridden_by = winning.winner_mod`; else `is_winner = True`.
   - **Tier 2 (Cross-file & same-path object overlap):** For every mod layer file with parsed `objects` in a non-`FILE_ONLY` folder, check each object's `(group_category, object_id, kind)` against the global changed-object index and emit an `overlap_scope = "object"` item with `vanilla_relpath = new_relpath or old_relpath` and `mod_relpath = fe.relpath`.
   - **Tier 1 (Same-path file overlap):** For every mod layer file whose `fe.relpath` is in `modified | removed | added`, emit an `overlap_scope = "file"` item (with `vanilla_relpath = mod_relpath = fe.relpath`) whenever the file is `FILE_ONLY` (e.g. `interface/*.gui`, `gfx/*.gfx`, `.csv`, `.lua`), OR vanilla `removed`/`added` the file, OR no object-level overlap was emitted for that `(layer, fe.relpath)` (catching top-level `@var`/header changes in modified vanilla files), OR the modified vanilla file contains any object new to that file (added or moved in from another file, whether changed or unchanged) that is absent from the mod's copy.
5. **On-demand diff loader (`load_overlap_diff`):**
   - Inputs: `store`, `world_index`, `old_snapshot_id`, `new_snapshot_id`, `vanilla_relpath`, `mod_relpath`, `mod_registry_id`, optional `object_id`, `read_max_bytes = 2_000_000`, `diff_max_bytes = 512_000`.
   - **Validation (required for security and error mapping):** Validate `old_snapshot_id` and `new_snapshot_id` via `validate_snapshot_key` first (raising `ValueError` → HTTP `400`). Restrict mod lookup to `layer.layer_index > 0` matching `mod_registry_id` (raising `FileNotFoundError` → HTTP `404` if not found). Normalize `mod_relpath` and `vanilla_relpath`, and require `mod_relpath in layer.manifest.files` before calling `read_layer_bytes` (preventing path traversal through `resolver.py:405-427`'s raw-path fallback; raise `FileNotFoundError` → HTTP `404` if absent).
   - Reads `old_vanilla` (from `old_snapshot_id` via `read_snapshot_text(..., max_bytes=read_max_bytes)`, or `""` if missing/`added`), `new_vanilla` (from `new_snapshot_id` via `read_snapshot_text(..., max_bytes=read_max_bytes)`, or `""` if missing/`removed`), and `mod_bytes` (via `read_layer_bytes` from `mod_relpath`, slicing to `read_max_bytes + 1` bytes to set `mod_truncated` before decoding `utf-8-sig`/`errors="replace"`).
   - If `object_id` is provided, extracts the matching object block from `old_vanilla`, `new_vanilla`, and `mod_text` (using `FileEntry.objects` line ranges for mod and `parse_manifest_file_objects` for vanilla; if an object cannot be sliced on a side, falls back to full-file text and sets `object_slice_fallback = True`).
   - Produces two unified diffs via `difflib.unified_diff(..., lineterm="")`:
     - `old_vs_new_diff`: Old Vanilla → New Vanilla
     - `new_vs_mod_diff`: New Vanilla → Mod
   - Caps each unified diff output string at `diff_max_bytes` UTF-8 bytes (cutting at a newline boundary) and sets `diff_truncated = True` if either diff was clipped.
   - Returns `{ vanilla_relpath, mod_relpath, object_id, mod_registry_id, mod_name, old_snapshot_id, new_snapshot_id, old_vs_new_diff, new_vs_mod_diff, old_vanilla_truncated, new_vanilla_truncated, mod_truncated, diff_truncated, object_slice_fallback }`.

---

### 3.3 Migration Knowledge Scanner (`stellaris_codex/validate/migration_rules.py`)

Pure-Python module (no FastAPI or `stellaris_codex.api` imports).

#### Rule Pack Discovery & Packaging
- **Bundled packs:** `stellaris_codex/knowledge/*.json`, starting with `stellaris_codex/knowledge/4.6.json`:
  - Ships 83 curated 4.x migration rules (69 `confirmed`, 14 `lead`), including `inline-script-formula-variable` for `common/inline_scripts/` `@x = @[ ... ]` missing `""`, each with `matches`/`ignores` self-tests.
  - Resolved via `runtime.bundle_dir() / "stellaris_codex" / "knowledge"` (which resolves to `_MEIPASS/stellaris_codex/knowledge` when frozen and `<repo_root>/stellaris_codex/knowledge` in source installs, matching `runtime.py:21-25`).
  - Packaging updates required:
    - `pyproject.toml`: add `"knowledge/*.json"` to `[tool.setuptools.package-data] stellaris_codex`.
    - `packaging/windows/codex-stellaris.spec`: add `(str(REPO_ROOT / "stellaris_codex" / "knowledge"), "stellaris_codex/knowledge")` to `common_datas`.
- **User packs:** `<data_root>/knowledge/*.json` (optional; directory is never created automatically; add `/knowledge/` to `.gitignore`).
  - Filenames must match `^[A-Za-z0-9][A-Za-z0-9._-]*\.json$` and entries must pass `path.is_file(follow_symlinks=False)` (skipping symlinks and non-files).
  - Pack ID is `path.stem` (e.g., `"4.6"`). If a user pack has the same stem as a bundled pack, the user pack replaces the bundled pack wholesale (source labeled `"user"`). Distinct user pack stems also appear as `"user"` packs selectable in the UI.

#### Rule Schema & Self-Test Validation
Supports both a bare JSON list of rule objects and a wrapper object `{"version": "...", "description": "...", "rules": [...]}`.

Each rule object:
- Required: `id: str`, `status: "confirmed" | "lead"`, `logged: bool | None`, `folders: list[str]`, `old: str`, `new: str`.
- **Three-state `logged` semantics**:
  - `logged === true`: `"Logged"` (the game logs an error in `error.log`).
  - `logged === false`: `"Silent"` (confirmed silent — the game logs nothing; **only** `logged === false` counts toward `Silent` badges and the `Silent Rules Only` filter).
  - `logged === null`: `"Unknown"` (not yet confirmed whether the game logs it; shown with a muted `"Logging unknown"` label or unbadged, and **not** counted as `Silent`).
- Optional: `without: str | None`, `when: str`, `evidence: str`, `source: str`, `matches: list[str]`, `ignores: list[str]`.

On load:
- Normalize each entry in `folders` to lowercase with a trailing `/` (e.g. `"Common/Buildings"` → `"common/buildings/"`), appending a warning on non-lowercase input.
- Compile `old` with `re.MULTILINE` and optional `without`. Reject (skip with warning) any rule whose compiled `old` matches the empty string `""` so a degenerate regex cannot flood every position in every file.
- Run every sample in `matches` (must produce ≥1 match via `find_in_text`) and every sample in `ignores` (must produce 0 matches via `find_in_text`).
- If a rule fails regex compilation, empty-match check, or self-tests, skip that rule and append a warning to `pack_warnings` (never crashing the scanner or API). Unit tests enforce zero warnings/failures on all bundled packs.

#### Scanning & Active vs. Overridden Classification (`analyze_migration_rules`)
1. Pattern-matching semantics:
   - Read each mod `.txt` file once (catching `(OSError, zipfile.BadZipFile, KeyError, RuntimeError)` to skip unreadable files and increment `skipped_file_count`), decode `utf-8-sig`/`errors="replace"`, and strip comments **once per file** (not per rule).
   - `COMMENT_RE = re.compile(r'"[^"\n]*"|#[^\n]*')` strips `#` comments while preserving quoted strings (replacing `#...` with the empty string — zero characters — while preserving newlines so 1-based line numbers stay exact).
   - `BLOCK_RE = re.compile(r"^\S[^\n]*\{.*?^\}", re.MULTILINE | re.DOTALL)` finds top-level blocks by `m.start()` / `m.end()` on the stripped text when `without` is set; run `old.finditer(stripped, start, end)` on blocks where `without` does **not** match so reported offsets and 1-based line numbers remain file-absolute.
   - Use named capture group `(?P<at>...)` if present in `old`, else group `0`, for the reported offset and 1-based line number.
   - Only scan `.txt` files in enabled mod layers (`layer_index > 0`) whose `fe.relpath` starts with any prefix in `rule.folders`.
2. **Active vs. Overridden classification** for each hit `(layer, fe, line)`:
   - **Tier 1 check:** Look up `active_entry = world_index.active_files.get(fe.relpath)`.
     - If `active_entry is None`: the file was suppressed by `replace_path` → mark `overridden = True`, `overridden_by` resolved from the matching `rule == "REPLACE_PATH"` conflict via `layer_name_by_idx` (falling back to `"replace_path"`).
     - If `active_entry[0] != layer.layer_index`: mark `overridden = True`, `overridden_by = layer_name_by_idx.get(active_entry[0], "another mod")`.
   - **Tier 2 check:** Otherwise the file won Tier 1. Look up `(category, rule_spec) = lookup_folder_rule(fe.relpath)`.
     - If `rule_spec.rule in ("MERGE", "DUPL")`: every non-shadowed file/block loads in Stellaris → `overridden = False`, `overridden_by = None`.
     - Else if `fe.objects` contains an `ObjectDef` spanning `obj.start_line <= line <= obj.end_line`, look up `(group_cat, obj.object_id)` in `world_index.winning_objects`. If a winner exists with `winner.winner_layer != layer.layer_index`, mark `overridden = True`, `overridden_by = winner.winner_mod`.
     - Otherwise `overridden = False`, `overridden_by = None`.
3. Compute `per_mod_counts` (active/overridden; confirmed/lead/silent) **before capping**, then cap stored hits at `MAX_MIGRATION_FINDINGS = 1000` using deterministic round-robin selection across mods after sorting within each mod by `(overridden, status != "confirmed", rule_id, relpath, line)`, setting `truncated = True` and reporting `total_findings` alongside the retained list.

---

### 3.4 State Caching, Per-Mod Rollup & API Endpoints

#### `CodexState` (`stellaris_codex/api/state.py`)
- Add `self.game_update_report: dict[str, Any] | None = None`, `self._game_update_epoch: int = 0`, and `invalidate_game_update(self)` (matching `invalidate_script_docs` / `invalidate_script_impact`).
- Call `self.invalidate_game_update()` inside `CodexState.resolve_active()` right next to `invalidate_script_docs()` (`state.py:912`, after `self.world_index = new_index`), so playset switches, enable/disable, reorder, link enforcement, target-version changes, **and** reindexes all invalidate the cached report and bump the epoch.

#### Endpoints (`stellaris_codex/api/routers/validate.py`)
1. **`GET /api/validate/game-update`**
   - Read-only; never triggers an expensive scan automatically.
   - Computes `current_id` via `_current_vanilla_snapshot_id(state)` (returning `None` when `state.paths` or `state.paths.game_dir` is `None` or not a directory, matching `routers/backups.py:46-49`) and lists available vanilla snapshots via `state.vanilla_snapshot_store.list_vanilla_snapshots(current_snapshot_id=current_id)`.
   - Exposes `current_snapshot_id`, `vanilla_snapshot_capturing`, and `vanilla_snapshot_status` (matching `backups_payload` in `routers/backups.py:78-80`) so the UI can warn when the installed game version is not yet snapshotted (e.g., `skipped_game_running` or `awaiting_script_docs`) and poll while a background capture is running.
   - Default snapshot selection:
     - `default_new_snapshot_id`: the snapshot with `is_current == True` if present, else `snapshots[0]["snapshot_id"]` if any (with `default_new_is_current: bool` so the UI visibly warns when `New Vanilla` is not the currently installed build).
     - `default_old_snapshot_id`: the next-newest snapshot whose `snapshot_id != default_new_snapshot_id`, if any (emitting a non-blocking warning if numeric version `old > new`).
   - Lists discovered rule packs (bundled + user) with `pack_id`, `source`, `rule_count`, `confirmed_count`, `lead_count`, `warnings`.
   - Returns cached `game_update_report` (including `playset_slug`, `old_snapshot_id`, `new_snapshot_id`, `pack_ids`, or `scanned: false` skeleton), plus live joined `mod_rollup` combining:
     - cached Vanilla Overlap **pre-cap** `per_mod_counts` (if scanned),
     - cached Migration Rule **pre-cap** `per_mod_counts` (if scanned),
     - cached `state.script_doc_report` findings grouped by `registry_id` (counting `certain`, `uncertain`, and `bom` findings per mod, plus `script_docs_truncated: bool` so the UI displays `"N+"` when capped; if unscanned, `script_docs_scanned: false`),
     - live/cached `error_log` per-mod counts (`error_log_compare_mode`, `new_unique`, and `total` per mod from `build_error_log_report(state, compare="auto")` in `api/error_log_capture.py`).
2. **`POST /api/validate/game-update/scan`**
   - Request payload (`GameUpdateScanRequest`):
     - `old_snapshot_id: str | None = None` (`None` resolves to `default_old_snapshot_id`; equal `old_snapshot_id == new_snapshot_id` returns HTTP `400`; invalid key returns HTTP `400`)
     - `new_snapshot_id: str | None = None` (`None` resolves to `default_new_snapshot_id`)
     - `pack_ids: list[str] | None = None` (`None` resolves to all discovered packs that have ≥1 valid loaded rule; explicit `[]` or any unknown `pack_id` returns HTTP `400` so an empty selection can never masquerade as a clean scan)
   - Follows the 3-phase lock discipline of `POST /api/validate/script-docs/scan`:
     1. Snapshot `world_index`, `active_slug`, `data_root`, `vanilla_snapshot_store`, and `_game_update_epoch` under `state._lock`.
     2. Run `analyze_vanilla_overlap(...)` (if both resolved snapshot IDs are present) and `analyze_migration_rules(...)` **outside** `state._lock`.
     3. Under `state._lock`, if `_game_update_epoch` still matches, cache the report (recording `playset_slug`, `old_snapshot_id`, `new_snapshot_id`, `pack_ids`) on `state.game_update_report`.
   - Returns the same response envelope as `GET /api/validate/game-update`.
   - Allowed in `read_only=True` mode (scan is strictly read-only).
3. **`GET /api/validate/game-update/diff`**
   - Query params: `old_snapshot_id`, `new_snapshot_id`, `vanilla_relpath`, `mod_relpath`, `mod_registry_id`, `object_id: str | None = None`.
   - Validates snapshot keys first via `validate_snapshot_key` (`400` on invalid key), then checks snapshot/member/mod-layer existence (`404` if snapshot, member, or `layer_index > 0` mod layer is missing, or if `mod_relpath` is not in `layer.manifest.files`) and reads texts outside `state._lock`.
   - Returns unified diffs (`old_vs_new_diff`, `new_vs_mod_diff`), both paths, `object_slice_fallback`, and truncation flags (`old_vanilla_truncated`, `new_vanilla_truncated`, `mod_truncated`, `diff_truncated`).

---

### 3.5 Frontend UI (`web/src/components/validate/GameUpdatePanel.tsx` & `ValidateView.tsx`)

- Add `"game-update"` (`Game Update`) to `ValidateSubTab` in `ValidateView.tsx` alongside `Baseline`, `Error Log`, `Triage`, `What-If`, `Script Impact`, and `Script Docs`.
- Pass `activePlaysetSlug`, `activePlaysetKey` (`updated_at`, mirroring What-If `playsetKey`), and `refreshToken={indexEpoch}` into `GameUpdatePanel` so client state refreshes on playset edits, reorders, switches, and reindexes.
- **Header & Controls:**
  - Explicit `X4` notice banner: *"Shows concrete vanilla file changes, known migration patterns, script checks, and log errors. Zero matches here does not guarantee a mod is compatible with this game version."*
  - **Snapshot comparison selectors:** `From (Old Vanilla)` and `To (New Vanilla)` dropdowns populated from `snapshots`:
    - If `<2` snapshots exist, show a calm info callout explaining that Codex automatically captures snapshots on startup/reindex (while Stellaris is closed) and that Migration Rules, Script Docs, and Error Log still work right now.
    - If `current_snapshot_id` has no snapshot yet, show a distinct notice: *"No snapshot of installed version X yet — Codex captures it when it starts or re-indexes while Stellaris is closed."* and visibly warn if `To (New Vanilla)` is not the currently installed build.
    - Poll `GET /api/validate/game-update` briefly while `vanilla_snapshot_capturing === true` so new snapshots appear automatically.
  - **Rule pack toggles:** Checkboxes/chips for discovered packs (e.g. `4.6 (bundled · 83 rules)` + any user packs in `<data_root>/knowledge/`), with a warning tooltip if any pack had skipped rules; disable **Run Game Update Scan** if zero packs are selected.
  - **Run Game Update Scan** button (disabled while scanning, indexing, or zero packs selected). Displays the scanned `old_snapshot_id`, `new_snapshot_id`, and `pack_ids` beside the results.
- **Per-Mod Rollup Table:**
  - Search filter + signal filter (`All with signals`, `Vanilla Overlap`, `Migration Rules`, `Silent Rules Only`, `Script Docs`, `Error Log`) + `Show overridden hits` toggle (off by default).
  - Columns: **Mod** (clickable to inspect mod), **Vanilla Overlap** (active count + subtle overridden count, with `"showing N of M"` banner when truncated), **Migration Rules** (Confirmed / Lead / Silent badges, with `"showing N of M"` banner when truncated), **Script Docs** (count badge, `"N+"` if truncated, or `"Not scanned"`, clicking jumps to `script-docs` filtered to that `registry_id`), **Error Log** (labeled with `compare_mode`, showing `new_unique` / `total`, clicking jumps to `error-log` via `setFocusedErrorModId(registryId)`).
  - Add optional `focusedModId` + back-link props to `ScriptDocPanel.tsx` (mirroring `ErrorLogPanel`'s existing `focusedErrorModId` / `onBackToBaseline` pattern in `ValidateView.tsx`).
  - Expanding a mod row displays:
    1. **Changed Vanilla Overlaps:** each overridden file/object with `modified`/`removed`/`added` pill, `Active`/`Overridden` pill, and **Inspect Diff** button.
    2. **Migration Rule Hits:** grouped or listed by rule `id`, `confirmed`/`lead` badge, `Silent (unlogged)` (`logged === false`) / `Logged` (`logged === true`) / muted `Unknown` (`logged === null`) indicator, `relpath:line`, matched line snippet, fix recipe (`new`), and expandable `when` / `evidence` / `source`.
- **Overlap Diff Modal (`ModalShell`):**
  - Displays side-by-side or tabbed unified diffs: **Old Vanilla → New Vanilla** (what Paradox changed) and **New Vanilla → Mod** (how the mod diverges from the new vanilla file), showing both `vanilla_relpath` and `mod_relpath` when they differ (cross-file Tier 2 overrides), with copyable paths, `object_slice_fallback` notice when applicable, and truncation notices for `old_vanilla_truncated` / `new_vanilla_truncated` / `mod_truncated` / `diff_truncated`.

---

## 4. Builder Calls & Decisions

Items left to the builder's discretion within the constraints above:
- Exact Pydantic schema field names / TypeScript interfaces (keep consistent with `ScriptDocReport` and `ErrorLogReportResponse` naming conventions).
- Exact visual styling and badge colors in `GameUpdatePanel.tsx` (follow existing Tailwind v4 dark-mode palette in `ScriptDocPanel.tsx` and `ErrorLogPanel.tsx`).
- Whether `load_overlap_diff` extracts the object block via `parse_manifest_file_objects` / `formats/clausewitz.py` line ranges or falls back cleanly to full-file unified diffs when an object is absent in one side.

---

## 5. Verification Plan

1. **Backend unit tests (`python -m pytest -q`):**
   - `tests/test_vanilla_diff.py`: `VanillaSnapshotStore.read_snapshot_index` / `read_snapshot_text`, modified/removed/added vanilla files, Clausewitz object hash diffs, Tier 1 & Tier 2 active vs. overridden classification, `load_overlap_diff` unified diff generation and truncation cap.
   - `tests/test_migration_rules.py`: bundled `4.6.json` loads with zero warnings and passes 100% of `matches`/`ignores` self-tests (including `inline-script-formula-variable`), comment stripping, `without` block guard, `(?P<at>...)` line targeting, user pack override/merge and malformed-pack resilience, Active vs. Overridden classification via `WorldIndex`.
   - `tests/test_game_update_routes.py`: `GET /api/validate/game-update` (including `game_dir=None`, uncaptured current version notice, default snapshot direction warning), `POST /api/validate/game-update/scan` (including `<2` snapshots, corrupt snapshot graceful fallback, `[]`/unknown/equal-id `400` rejections, `read_only=True`, and epoch invalidation on playset switch inside `resolve_active()`), `GET /api/validate/game-update/diff` (happy path, invalid key `400`, missing snapshot/file/non-mod-layer `404`, path traversal refusal), and per-mod rollup joining Script Docs + Error Log.
   - Update pinned route list and counts in `tests/test_api.py:1161-1162,1179` (`101` → `104`, adding the three `/api/validate/game-update*` routes).
2. **Lint & Frontend (`ruff check`, `npm run lint`, `npm test`, `npx tsc --noEmit`, `npm run build` in `web/`):**
   - `GameUpdatePanel.test.tsx` covering `<2` snapshots empty state, uncaptured current-version warning, scan flow, Active vs. Overridden toggle, truncation banners, diff modal open, deep links to `script-docs` (filtered by `focusedModId`) / `error-log` (via `focusedErrorModId`), and verifying no `"Probably fine"` / `"Safe"` label is rendered.
   - Rebuilt `stellaris_codex/static/` committed.
3. **Documentation & Repo Hygiene (`CONTRIBUTING.md`):**
   - Add `/knowledge/` to `.gitignore`.
   - Update `CHANGELOG.md` (under `## [Unreleased]`), `ARCHITECTURE.md`, and `README.md` for the Game Update Report, bundled knowledge rules, and `<data_root>/knowledge/` user packs.
4. **Live Smoke Checklist (post-build, on real Stellaris install):**
   - Verify frozen/packaged build lists the `4.6` pack with 83 rules via `runtime.bundle_dir()`.
   - Verify scan runtime and precision on a real playset (and real 2-version snapshot pair when available).
   - Verify a snapshot captured after re-index with Stellaris closed appears automatically in `Game Update` via polling.
