# "What Broke" `error.log` Baseline, Diff & Attribution — Design Specification

**Date:** 2026-12-29  
**Feature Slug:** `error-log-diff`  
**Workflow Kind:** `feature`  
**Parent Project:** Codex: Stellaris (`stellaris_codex`)

---

## 1. Goal, Users & Constraints

Large modded *Stellaris* playsets routinely write hundreds of benign or pre-existing lines to `<user_dir>/logs/error.log` on every launch, and *Stellaris* overwrites `error.log` from scratch the moment a new session starts. Today, **Codex: Stellaris** parses `error.log` in `stellaris_codex/validate/baseline.py`, filters duplicate-key lines, and emits one coarse `engine_log_errors` count card per active mod (`Engine log errors in <Mod> (142)`)—hiding the actual error messages and making it hard to tell what newly broke after adding a mod, updating from Steam, or deploying a compatibility patch.

This feature turns `error.log` into an actionable **"What broke"** diagnostic for tinkering players and mod developers while staying completely silent in **Simple** mode:

1. **Silent Automatic Background Capture:** Whenever the user runs **Apply to Paradox**, **Launch**, or **Restore & Launch** (whether the UI is in **Simple** or **Advanced** mode), Codex archives a compact, deduplicated **Last Run** baseline of the finished session's `error.log` under the playset that produced it—before *Stellaris* overwrites the file on the next launch.
2. **Optional Pinned Known-Good Baseline:** Each playset can also store a manually pinned **Known-Good Baseline** (`Pin Current Log` / `Clear Pin`) that survives across multiple launches until replaced or cleared.
3. **Dedicated `Error Log` Sub-Tab in `Validate` (`Advanced` Mode):** Shows **only new errors** since the selected baseline (with a toggle to reveal unchanged baseline errors and a `Show All` mode), displaying actual error messages, `×N` repeat counts, and file/line locations grouped into three clear buckets:
   - **Active Mod Errors** (grouped by winning mod, with inline **Inspect** and **Disable** actions),
   - **Vanilla / Unattributed Knock-On Errors** (errors in vanilla files or lines with no `file:` path),
   - **Already Overridden by Winning Mod / Patch** (parse-time read errors inside files shadowed in Tier 1 or Clausewitz object spans already replaced in Tier 2 by a winning mod or Codex patch).
4. **Connected `Baseline Health` Cards:** Upgrades `Baseline Health`'s `engine_log_errors` cards so mods with **new** active errors stand out (`warning` severity, `"3 new, 51 total"`) and include a **View in Error Log** action button that jumps directly to that mod in the `Error Log` sub-tab (with **`← Back to Baseline Health`** return navigation).

### Non-Goals & Explicit Guardrails
- **No Simple-mode UI clutter:** Simple mode receives zero new tabs, banners, or prompts. Background `last_run` capture runs silently on backend Apply/Launch routes so a baseline is already waiting if the user later switches to **Advanced → Validate**.
- **No modifications to Paradox or mod files:** Strictly read-only against `<user_dir>/logs/error.log` and `<user_dir>/logs/game.log`. Codex writes only its own sidecar JSON files under `<data_root>/playsets/.error_baselines/<slug>.json` when `read_only=False`.
- **Library Compatibility Guardrails (Do Not Break):**
  - Keep `stellaris_codex/validate/baseline.py`'s `_ERROR_LOG_FILE_RE` (exact regex pattern `r'\bfile:\s*(?:"([^"]+)"|([^\s,;]+))'` with `re.IGNORECASE`, capture groups 1 and 2) and `_is_benign_error_log_line(line: str) -> bool` intact for downstream Python callers.
  - Keep `parse_error_log_cached(error_log_path, cache)` returning `(relpath_counts, mtime_sec, new_cache)` with single-read `(size, mtime_ns)` cache-hit identity (`cache2 is cache1`), and keep existing default `ErrorLogCache(size, mtime_ns, relpath_counts, mtime_sec)` positional construction valid.
  - Keep `audit_baseline(...)` backward-compatible when called without the new optional `error_baseline` parameter so standalone callers, CLI tests, and What-If simulations behave identically when no baseline is supplied.

---

## 2. Approaches Considered

| Approach | Summary | Trade-offs |
|---|---|---|
| **1. Deduplicated Fingerprint Sidecars (`playsets/.error_baselines/<slug>.json`) + Shared Cached Parser (Selected)** | Parse `error.log` once per `(size, mtime_ns)` into `CodexState.error_log_cache`; persist per-playset `last_run` and `pinned` JSON slots holding deduplicated line-shift-proof signatures (`signature_hash`, `relpath`, `message`, `occurrences`) plus session metadata (`captured_at`, `log_mtime_ns`, `log_size`, `game_version`). Both `Baseline Health` and `Error Log` consume the same cached parse. | Immune to runaway 100+ MB *Stellaris* tick-loop spam logs (compresses to tens of KB of JSON in milliseconds during Apply/Launch); isolates baselines per playset so clean-room test playsets never overwrite a campaign playset's baseline; keeps `Baseline Health` `"N new"` computation instant. |
| **2. Compressed Raw Log Copies (`{last_run,pinned}.log.gz`)** | Gzip-copy raw `error.log` files on Apply/Launch and re-parse both raw logs on every Validate request. | Preserves verbatim timestamps from previous sessions, but stalls Apply/Launch on large spam logs and doubles parsing work whenever `Baseline Health` loads. Rejected. |
| **3. Single Global Baseline (`<data_root>/error_baseline.json`)** | Store one app-wide `last_run` / `pinned` baseline instead of keying by playset slug. | Simpler file lifecycle, but switching between a main campaign playset and a single-mod test playset clobbers or mismatches the campaign baseline. Rejected. |

---

## 3. Architecture & Detailed Design

### 3.1 Multi-Line Parsing, Normalization & Noise Filtering (`stellaris_codex/validate/error_log.py`)

Create a pure Python module `stellaris_codex/validate/error_log.py` (no FastAPI imports) shared by `validate/baseline.py` and the API layer.

#### 3.1.1 Logical Entry Grouping
*Stellaris* prefixes each top-level C++ log entry with bracketed tags (such as `[12:34:56][effect_impl.cpp:88]: ...` or `[trigger.cpp:10]: ...`), while multi-line error details continue on subsequent un-bracketed lines:

- **Header detection:** `_LOG_HEADER_RE = re.compile(r"^\[(?:\d{2}:\d{2}:\d{2}\b|[^\]\r\n]+:\d+\])")` (also matching synthetic single-bracket test prefixes such as `^\[[^\]\r\n]+\]\[[^\]\r\n]+\]:`).
  - More concretely: a line starts a new entry when it begins with `[` (`raw.startswith("[")`), whereas non-empty lines not starting with `[` append (`"\n"`-joined) to the active entry. If a file has leading non-empty lines before any `[`-prefixed line, each leading line becomes its own entry.
  - Leading wall-clock timestamp `[HH:MM:SS]` (`_WALL_CLOCK_RE = re.compile(r"^\[\d{2}:\d{2}:\d{2}\]")`) is stripped from the stored `message` text while retaining any `[file.cpp:line]:` engine tag for diagnostic context.

#### 3.1.2 Noise Classification & Missing-Mod Detection
Before path attribution, evaluate each logical entry (with internal newlines collapsed to spaces as `joined`):

1. **Missing-mod engine tracking:** Match `_MISSING_MOD_RE = re.compile(r"Could not find files for mod:\s*([^\r\n]+)", re.IGNORECASE)`. Record any matched raw folder/path string into `missing_mod_paths: tuple[str, ...]` on the parsed log result so the staleness/load checker (§3.3) can warn if an enabled mod failed to load.
2. **Noise filter (`classify_noise_kind(joined, raw_norm_path) -> NoiseKind | None`):**
   - `"duplicate_object"` when `_is_benign_error_log_line(joined)` is `True` (`game_singleobjectdatabase.h:170` or `"Object with key:"` + `"already exists, using the one at"`).
   - `"descriptor"` when `"could not find files for mod"` is in `joined.lower()`, or `raw_norm_path` matches `mod/*.mod` or ends with `/descriptor.mod` or equals `descriptor.mod`.
   - `"empire_designs"` when `raw_norm_path` contains `"user_empire_designs"`.
   - Filtered entries increment `noise_counts[kind]` (by entry occurrence) and are excluded from active, overridden, and knock-on error lists (and from `relpath_counts`).

#### 3.1.3 Path Extraction, Full-Disk-Path Stripping & Line Numbers
- **Raw path extraction:** Extract the first match of `_ERROR_LOG_FILE_RE` (`group(1) or group(2)`), falling back to `_ERROR_LOG_BARE_PATH_RE` from `baseline.py`. Normalize backslashes to `/`, trim surrounding whitespace, and lowercase.
  - Preserve leading `/` prior to prefix matching so POSIX absolute disk paths (`/home/user/.../workshop/content/281990/12345/common/x.txt`) match installed mod roots cleanly; strip leading `/` only when converting a relative VFS path.
- **Line number extraction:** Search for `_LINE_NUM_RE = re.compile(r"\bline:?\s*(\d+)\b", re.IGNORECASE)` after the matched file-path span (falling back to `:(\d+)\b` immediately following a bare path), yielding `line_number: int | None`.
- **Disk-root prefix resolution (`DiskRootEntry`):**
  - Build a prefix list from `descriptors.values()` (`desc.path` when `desc.path is not None`, mapped to `desc.registry_id`), plus `game_dir` (mapped to `"vanilla"`) and `user_dir` (mapped to `"__user_dir__"`), normalized via `.as_posix().rstrip("/").lower() + "/"`, sorted **longest prefix first**.
  - When an extracted path starts with a `DiskRootEntry` prefix:
    - If mapped to a mod `registry_id` or `"vanilla"`: strip the prefix to produce the VFS-relative `relpath` and record `explicit_source_registry_id` (`desc.registry_id` or `"vanilla"`).
    - If mapped to `"__user_dir__"` and the remainder starts with `mod/<folder>/`: match `<user_dir>/mod/<folder>` against local `ModDescriptor.path` roots first (covered by longest-prefix sorting); if unmatched (e.g. `user_empire_designs` or `mod/foo.mod`), re-check noise rules (`descriptor`, `empire_designs`).
  - Also shorten the matched absolute disk prefix inside the human-readable `message` text to the stripped relative `relpath` so full local filesystem paths do not clutter the UI or break signature matching if a folder moves.

#### 3.1.4 Line-Shift-Proof Signature & Aggregation
Within one `error.log`, repeated occurrences of the same logical error collapse into a single `AggregatedLogEntry`:

- **Normalized message template (`normalize_message_for_signature`):**
  1. Start from `message` (wall-clock `[HH:MM:SS]` already stripped and any matched disk root already replaced by `relpath`).
  2. Replace `\bline:?\s*\d+\b` (case-insensitive) with `line:#`.
  3. Replace `(<bare_path_or_relpath>):\d+\b` with `\1:#`.
  4. Collapse horizontal whitespace runs (`[ \t]+` -> `" "`) and strip lines.
- **Signature hash:**
  ```python
  signature_hash = hashlib.sha256(
      f"{relpath or ''}||{normalized_template}".encode("utf-8")
  ).hexdigest()[:16]
  ```
- **`AggregatedLogEntry` dataclass (frozen):**
  ```python
  @dataclass(frozen=True)
  class AggregatedLogEntry:
      signature_hash: str
      relpath: str | None
      first_line: int | None
      message: str
      occurrences: int
      explicit_source_registry_id: str | None = None
  ```
  *(Note: When `parse_error_log_cached` parses raw `error.log` without `descriptors`/`game_dir`, `raw_entries: tuple[RawLogGroup, ...]` are cached on `ErrorLogCache`; disk-prefix stripping and final `signature_hash` aggregation run fast in memory from `ErrorLogCache.raw_entries` against the current `descriptors` / `game_dir`, so `parse_error_log_cached(error_log_path, cache)` never needs extra mandatory parameters and never re-reads disk when `descriptors` or playsets change.)*

---

### 3.2 Attribution & Bucket Classification (`active_mod` vs. `overridden` vs. `knock_on`)

Given `world_index: WorldIndex`, `descriptors: Mapping[str, ModDescriptor]`, and `compat_version: str | None`:

Build fast lookups from `world_index`:
- `layer_by_idx = {layer.layer_index: layer for layer in world_index.layers}`
- `layer_by_reg = {layer.registry_id: layer for layer in world_index.layers if layer.layer_index > 0}`
- `loca_winners: dict[str, tuple[int, str]]` from `world_index.conflicts` where `c.category.startswith("localisation")` (mapping `c.key` -> `(c.winner_layer, winner_relpath_lower)`), supplementing `world_index.winning_objects` (which intentionally omits `localisation*`).

Classify each `AggregatedLogEntry` into one of three buckets:

1. **Tier-1 Shadowed Explicit Mod File -> `overridden`:**
   - If `explicit_source_registry_id` is an enabled mod in `layer_by_reg` (`source_layer = layer_by_reg[explicit_source_registry_id]`) and `relpath` is present:
     - Check `active_hit = world_index.active_files.get(relpath)`.
     - If `active_hit is None` (suppressed by a later mod's `replace_path`) or `active_hit[0] != source_layer.layer_index` (overwritten at the same file path in Tier 1 by `winner_layer = layer_by_idx[active_hit[0]]`):
       - Classify as **`overridden`** (`source_registry_id = source_layer.registry_id`, `overridden_by_registry_id = winner_registry_id_or_replace_path_owner`, `override_reason = "tier1_file"`).
2. **Active VFS File Lookup (`hit = world_index.active_files.get(relpath)` when `relpath` is present):**
   - If `hit is None`:
     - If `explicit_source_registry_id` is an installed but *disabled* mod, or `"vanilla"`, or `None`: classify as **`knock_on`** (`attributed_registry_id = "vanilla"` if `explicit_source_registry_id == "vanilla"` else `None`).
   - If `hit` has `layer_idx == 0` (`__vanilla__`):
     - Classify as **`knock_on`** (`attributed_registry_id = "vanilla"`).
   - If `hit` has `layer_idx > 0` (`layer = layer_by_idx[layer_idx]`, `fe = hit[1]`):
     - **Tier-2 Overridden Object Block Check:** When `entry.first_line is not None` and `fe.objects` is non-empty:
       - Find any `obj` in `fe.objects` where `obj.start_line <= entry.first_line <= obj.end_line`.
       - Look up `(category, rule_spec) = lookup_folder_rule(relpath, compat_version=compat_version)`.
       - Only single-winner rules can override an object block (`rule_spec.rule in {"LIOS", "FIOS", "UNKNOWN_DEFAULT", "LOCA_REPLACE", "LOCA_ORDINARY"}`; `MERGE` and `DUPL` execute all blocks and are **never** marked overridden).
       - Look up the winner:
         - For localisation rules: `loca_winners.get(obj.object_id)` (if absent, there was no conflict, so `layer_idx` won).
         - For Clausewitz object rules: `win_obj = world_index.winning_objects.get((category, obj.object_id))` -> `(win_obj.winner_layer, win_obj.relpath.lower())`.
       - If a winner exists and `(winner_layer_idx != layer_idx or winner_relpath_lower != relpath)`:
         - Classify as **`overridden`** (`source_registry_id = layer.registry_id`, `overridden_by_registry_id = "vanilla" if winner_layer_idx == 0 else layer_by_idx[winner_layer_idx].registry_id`, `overridden_object_id = obj.object_id`, `override_reason = "tier2_object"`).
     - Otherwise: classify as **`active_mod`** (`attributed_registry_id = layer.registry_id`).
3. **No `relpath` (`entry.relpath is None`):**
   - Classify as **`knock_on`** (`attributed_registry_id = None`).

*(Note on `Baseline Health` consistency: `audit_baseline` will use the same disk-root stripping and Tier-2 overridden-block exclusion when `world_index` has parsed object spans, so parse-time errors inside blocks already overridden by a winning patch no longer penalize or clutter the losing mod's active `engine_log_errors` count, while files without object spans behave identically to existing tests.)*

---

### 3.3 Stale-Log & Unloaded-Mod Warnings

Compute `staleness_warnings: list[ErrorLogWarning]` (`code: Literal["dlc_load_newer", "patch_undeployed", "patch_deployed_after_log", "mod_files_not_loaded"]`, `message: str`) whenever `error.log` exists:

1. **`dlc_load_newer`:** `<user_dir>/dlc_load.json` exists and `dlc_load.stat().st_mtime > error_log_mtime + 0.001`:
   - *"Load order was applied to Paradox after this error.log was written. Launch Stellaris to record a fresh log."*
2. **`patch_undeployed` / `patch_deployed_after_log`:** For each enabled Codex patch (`mod/codex_patch_<slug>.mod`) in the active playset (when `patch_workspace` is available):
   - Check `deploy_state.get(slug)` and `patch_workspace.get_patch_latest_sha(slug)` (catching `GitUnavailableError` gracefully):
   - If the patch has entries and (`last_deployed_sha is None` or `last_deployed_sha != latest_sha`):
     - `patch_undeployed`: *"Enabled patch '<Patch Name>' has undeployed edits that were not active during this game run."*
   - Else if `<user_dir>/mod/codex_patch_<slug>` exists and any file inside it has `st_mtime > error_log_mtime + 0.001`:
     - `patch_deployed_after_log`: *"Enabled patch '<Patch Name>' was deployed after this error.log was written."*
3. **`mod_files_not_loaded`:** Any path captured by `_MISSING_MOD_RE` in `error.log` matches the normalized folder path or final directory name of an enabled mod in `descriptors`:
   - *"Stellaris logged 'Could not find files for mod' for '<Mod Name>' during this session. Verify deployment, Apply to Paradox, and relaunch."*

---

### 3.4 Per-Playset Baseline Sidecar Store (`playsets/.error_baselines/<slug>.json`)

#### 3.4.1 Storage Format & `ErrorBaselineStore`
Add `ErrorBaselineStore` in `stellaris_codex/validate/error_log.py` (instantiated on `CodexState` as `self.error_baseline_store = ErrorBaselineStore(self.playsets_dir, read_only=self.read_only)`):

- **Path:** `<playsets_dir>/.error_baselines/<slug>.json` (`slug` validated via `validate_slug`).
- **Thread safety & atomicity:** Protected by an internal `threading.RLock()` and written via `stellaris_codex.utils.atomic_write_json`. When `read_only=True`, mutating methods raise `PermissionError("ErrorBaselineStore is in read-only mode.")`, while `load(slug)` remains strictly read-only.
- **Corrupt / newer schema handling:** If `schema_version > 1`, refuse to overwrite (`ErrorBaselineSchemaError`) and treat as empty on read with a logged warning; if JSON is corrupt, log a warning and treat as empty without crashing startup or Apply/Launch.
- **JSON Schema (`schema_version = 1`):**
  ```json
  {
    "schema_version": 1,
    "playset_slug": "main-campaign",
    "last_run": {
      "captured_at": "2026-12-29T12:10:00Z",
      "log_mtime_ns": 1798546200000000000,
      "log_size": 84210,
      "log_mtime_sec": 1798546200.0,
      "game_version": "v4.6.2",
      "enabled_mod_ids": ["mod/ugc_1121692237.mod"],
      "total_occurrences": 148,
      "unique_signatures": 31,
      "entries": [
        {
          "signature_hash": "a1b2c3d4e5f60718",
          "relpath": "common/buildings/giga_buildings.txt",
          "message": "[effect_impl.cpp:88]: Invalid modifier ...",
          "occurrences": 3
        }
      ]
    },
    "pinned": null
  }
  ```
- **`game.log` version helper (`read_session_game_version(user_dir, fallback)`):** Reads the first 4 KB of `<user_dir>/logs/game.log` looking for `Game Version:(?:.*\s)?(v?\d+\.\d+(?:\.\d+)?)`; falls back to `effective_game_version.raw_version` if absent.

#### 3.4.2 Automatic `last_run` Capture Lifecycle
Add helper `capture_last_run_error_baseline(state: CodexState) -> str | None` called under `state._lock` (returning the `owner_slug` updated, or `None` if skipped):

1. **Preconditions (silent no-op if any fail):**
   - `not state.read_only`
   - `state.paths.user_dir is not None`
   - `error_log_path = state.paths.user_dir / "logs" / "error.log"` exists and is a regular file (`st = error_log_path.stat()`).
2. **Determine whether Stellaris actually ran since the previous `dlc_load.json` write, and which playset owns `error.log`:**
   - Check `dlc_load_path = state.paths.user_dir / "dlc_load.json"`:
     - If `dlc_load_path.is_file()` and `st.st_mtime < dlc_load_path.stat().st_mtime`: **skip capture** (`return None`). *Why:* `dlc_load.json` was written more recently than `error.log`, meaning *Stellaris* was never launched after the last Apply—preventing double-Apply from overwriting `last_run` or misattributing an older log to a newly applied playset.
   - Resolve `owner_slug`:
     - Load `last_applied = state.campaign_store.load().last_applied`.
     - If `last_applied is not None` and `(state.playsets_dir / f"{last_applied.playset_slug}.json").is_file()`:
       - `owner_slug = last_applied.playset_slug`
       - `owner_enabled_ids = list(last_applied.enabled_mod_ids)`
     - Else if `state.active_slug is not None` and `dlc_load_path.is_file()`:
       - Read `dlc_load.json`'s `enabled_mods`; only if they match the active playset's enabled `registry_id` list in order, use `owner_slug = state.active_slug` (covering users who launched previously before `last_applied` was ever recorded). Otherwise `return None`.
     - Else: `return None`.
3. **Same-file deduplication guard:**
   - Load `existing = state.error_baseline_store.load(owner_slug)`.
   - If `existing.last_run is not None` and `existing.last_run.log_mtime_ns == st.st_mtime_ns` and `existing.last_run.log_size == st.st_size`:
     - **Skip capture** (`return None`) — this exact `error.log` file has already been archived.
4. **Parse & atomic save (best-effort):**
   - Parse `error.log` using `state.error_log_cache` + `state.descriptor_map` + `state.paths.game_dir` + `state.paths.user_dir`, build the `ErrorBaselineSlot`, and call `state.error_baseline_store.save_last_run(owner_slug, slot)`.
   - Wrap in `try / except Exception as exc: logger.warning(...)` so a disk/schema error in error-baseline archiving **never** aborts **Apply to Paradox**, **Launch**, or **Restore & Launch**.

**Exact call sites (all before mutating `dlc_load.json` or spawning Stellaris):**
1. `POST /api/playsets/{slug}/apply` (`stellaris_codex/api/routers/playsets.py`): inside `with state._lock:`, right after launcher-playset confirmation passes and **before** `apply_playset_to_paradox(...)` writes `dlc_load.json`.
2. `POST /api/saves/restore-and-launch` (`stellaris_codex/api/routers/saves.py`): inside `with state._lock:`, **before** Step 2 (`apply_playset_to_paradox(...)`) writes `dlc_load.json`.
3. `POST /api/launch` (`stellaris_codex/api/routers/system.py`): acquire `with state._lock:` briefly to call `capture_last_run_error_baseline(state)` **before** spawning `stellaris.exe` or opening `steam://rungameid/281990` (after validating `req.mode` and executable existence so failed 400/404 requests do not capture).

#### 3.4.3 Playset Deletion, Duplication & Import Rules
- **Delete (`DELETE /api/playsets/{slug}` in `playsets.py`):** Call `state.error_baseline_store.delete_baseline(valid)` right alongside `state.triage_store.delete_triage(valid)` *before* `state.store.delete_playset(valid)`. If removal fails with `OSError` / `PermissionError`, abort with HTTP 403 (`read_only`) or HTTP 500 before deleting `<slug>.json`, preventing orphaned `.error_baselines/<slug>.json` files from being inherited by a future playset with the same slug.
- **Create / Duplicate / Compare Staging / Import:** Do **not** copy `.error_baselines/<slug>.json` onto newly created, duplicated, staged, or imported playsets—a new playset has no run history of its own yet.
- **Stale `.tmp` sweep (`CodexState._sweep_stale_tmp_files`):** Include `self.playsets_dir / ".error_baselines"` alongside `.triage` and `.snapshots` when sweeping interrupted `.tmp` files on writable startup.

---

### 3.5 API Endpoints (`stellaris_codex/api/routers/validate.py` & `schemas.py`)

#### 3.5.1 `GET /api/validate/error-log`
Query parameter:
- `compare: Literal["auto", "last_run", "pinned", "all"] = Query(default="auto")`

Resolution of effective comparison mode:
- `"auto"` -> `"pinned"` if `baselines.pinned is not None`, else `"last_run"` if `baselines.last_run is not None`, else `"all"`.
- If the caller explicitly requests `"last_run"` or `"pinned"` when that slot is `None`, raise `HTTPException(status_code=404, detail=f"No {compare} baseline recorded for active playset.")` (or if `active_playset is None`, return an empty unconfigured report with `playset_slug: None`).

Response payload (`ErrorLogReportResponse`):
```python
{
    "log_available": bool,                 # False when user_dir/logs/error.log does not exist
    "playset_slug": str | None,
    "error_log_mtime": float | None,
    "error_log_size": int,
    "session_game_version": str | None,
    "compare_mode": "last_run" | "pinned" | "all",
    "baselines": {
        "last_run": BaselineSlotMeta | None,   # captured_at, log_mtime_sec, game_version, unique_signatures, total_occurrences
        "pinned": BaselineSlotMeta | None,
    },
    "staleness_warnings": [
        {"code": str, "message": str}
    ],
    "summary": {
        "active_new_unique": int,
        "active_new_occurrences": int,
        "active_unchanged_unique": int,
        "active_unchanged_occurrences": int,
        "knock_on_new_unique": int,
        "knock_on_unchanged_unique": int,
        "overridden_new_unique": int,
        "overridden_unchanged_unique": int,
        "affected_mod_count": int,         # mods with >= 1 active error (new or unchanged)
        "new_error_mod_count": int,        # mods with >= 1 NEW active error
    },
    "noise_counts": {
        "duplicate_object": int,
        "descriptor": int,
        "empire_designs": int,
    },
    "mod_groups": [                        # sorted by (-new_unique, -new_occurrences, load_order_index)
        {
            "registry_id": str,
            "mod_name": str,
            "load_order": int,             # 1-based layer_index
            "new_unique": int,
            "new_occurrences": int,
            "unchanged_unique": int,
            "unchanged_occurrences": int,
            "entries": [                   # ALL entries (both is_new=True and is_new=False), sorted by (not is_new, -occurrences, relpath or "", first_line or 0)
                {
                    "signature_hash": str,
                    "relpath": str | None,
                    "first_line": int | None,
                    "message": str,
                    "occurrences": int,
                    "is_new": bool,
                    "baseline_occurrences": int | None,
                }
            ],
        }
    ],
    "knock_on_entries": [                  # sorted by (not is_new, -occurrences, relpath or "")
        {
            "signature_hash": str,
            "relpath": str | None,
            "first_line": int | None,
            "message": str,
            "occurrences": int,
            "is_new": bool,
            "baseline_occurrences": int | None,
            "is_vanilla_file": bool,
        }
    ],
    "overridden_entries": [                # sorted by (not is_new, -occurrences, relpath or "")
        {
            "signature_hash": str,
            "relpath": str | None,
            "first_line": int | None,
            "message": str,
            "occurrences": int,
            "is_new": bool,
            "baseline_occurrences": int | None,
            "source_registry_id": str,
            "source_mod_name": str,
            "overridden_by_registry_id": str,
            "overridden_by_mod_name": str,
            "overridden_object_id": str | None,
            "override_reason": "tier1_file" | "tier2_object",
        }
    ],
}
```
*(When `compare_mode == "all"`, every entry has `is_new = True` and `baseline_occurrences = None`, and `*_unchanged_*` counts are `0`.)*

#### 3.5.2 `POST /api/validate/error-log/pin` & `DELETE /api/validate/error-log/pin`
- **`POST /api/validate/error-log/pin`:**
  - Requires writable state (`403` when `state.read_only`), an active playset (`404` when `None`), and an existing `<user_dir>/logs/error.log` (`404` when missing).
  - Parses current `error.log` (via `state.error_log_cache`), builds an `ErrorBaselineSlot` stamped with the active playset's current enabled mod IDs and `read_session_game_version`, writes it to `pinned` in `playsets/.error_baselines/<active_slug>.json`, and returns the refreshed `ErrorLogReportResponse` (`compare_mode="pinned"`).
- **`DELETE /api/validate/error-log/pin`:**
  - Requires writable state (`403` when `state.read_only`) and an active playset (`404` when `None`).
  - Clears `pinned` in `playsets/.error_baselines/<active_slug>.json` (unlinking the sidecar file if `last_run` is also `None`) and returns the refreshed `ErrorLogReportResponse` (`compare="auto"`).

---

### 3.6 `Baseline Health` Integration (`stellaris_codex/validate/baseline.py` & `cli.py`)

- Extend `audit_baseline` with an optional keyword parameter `error_baseline: ErrorBaselineSlot | None = None`:
  - **When `error_baseline is None` (default):** Preserve exact legacy behavior (`severity="info"`, `title=f"Engine log errors in {layer.mod_name} ({total_hits})"`, `evidence_hash=make_evidence_hash("engine_log_errors", layer.registry_id, sorted(path_counts.keys()))`) while still filtering newly added noise rules (`descriptor`, `empire_designs`) and Tier-2 overridden object spans when `fe.objects` are present.
  - **When `error_baseline is not None`** (passed automatically by `_audit_baseline_locked` in `api/routers/validate.py` and `--validate` in `cli.py` using `baselines.pinned or baselines.last_run` for the active playset):
    - Compare each active mod error signature against `baseline_sig_set = {e.signature_hash for e in error_baseline.entries}`:
    - **Case A — Mod has new active errors (`new_unique > 0`):**
      - `severity = "warning"`
      - `title = f"New engine log errors in {layer.mod_name} ({new_unique} new, {total_hits} total)"`
      - `detail` lists up to 3 new `(relpath or "general")` + truncated message snippets alongside total counts.
      - `suggested_action = "Open the Error Log tab in Validate to inspect new error lines since baseline."`
      - `evidence_hash = make_evidence_hash("engine_log_errors", layer.registry_id, "new", sorted(new_sig_hashes))` — so dismissing/ignoring a mod's current batch of new errors automatically re-surfaces if a *different* new error signature later appears!
    - **Case B — Mod has 0 new active errors (`new_unique == 0`, `total_hits > 0`):**
      - `severity = "info"`
      - `title = f"Engine log errors in {layer.mod_name} (0 new, {total_hits} baseline)"`
      - `detail = f"All {total_hits} error(s) attributed to {layer.mod_name} match the saved baseline ({top_paths})."`
      - `evidence_hash = make_evidence_hash("engine_log_errors", layer.registry_id, sorted(path_counts.keys()))` (preserving any prior ignore).

---

### 3.7 Frontend UI (`web/src/components/validate/ErrorLogPanel.tsx`, `ValidateView.tsx`, `BaselineAuditPanel.tsx`, `App.tsx`)

1. **`ValidateSubTab` & Navigation:**
   - Extend `ValidateSubTab` (`ValidateView.tsx`) to `"baseline" | "error-log" | "triage" | "whatif" | "script-impact" | "script-docs"`.
   - Place the **`Error Log`** tab button second in the Validate sub-tab bar, immediately right of **`Baseline Health`**.
   - Tab badge:
     - When `errorLogReport` is loaded (or derived from `baselineReport`): if a baseline (`last_run` or `pinned`) exists and `summary.active_new_unique > 0`, show an amber pill `{N} new`; if a baseline exists and `summary.active_new_unique === 0`, show a neutral/emerald pill `0 new`; if no baseline exists yet and `log_available`, show total unique active errors `{N}`.
2. **Jumping from `Baseline Health` (`BaselineAuditPanel.tsx` -> `ErrorLogPanel.tsx`):**
   - On `AuditFinding` cards with `finding.code === "engine_log_errors"`, render a **`View in Error Log`** button (`onJumpToErrorLog(finding.registry_ids[0])`).
   - Clicking switches `ValidateView` to `subTab = "error-log"`, focuses/filters or auto-expands & scrolls to that `registry_id` (storing `focusedErrorModId` in `ValidateView`), and displays a subtle **`← Back to Baseline Health`** pill at the top of `ErrorLogPanel` when entered from `Baseline Health` (matching cross-tab return UX).
3. **`ErrorLogPanel.tsx` Controls & Layout:**
   - **Top Control Bar:**
     - **Compare Mode Segmented Toggle:**
       - `Last Run` (shows relative/short timestamp & version badge when `baselines.last_run` exists; disabled with tooltip `"Apply and launch Stellaris once to capture a Last Run baseline"` when `null`),
       - `Pinned Baseline` (disabled when `baselines.pinned` is `null`),
       - `Show All`.
     - **Baseline Pin Actions:**
       - **`Pin Current Log`** (or **`Update Pin`** when `baselines.pinned` exists, disabled when `!log_available`), plus **`Clear Pin`** when `baselines.pinned` exists.
     - **Filters & Refresh:**
       - Search box (`"Filter by mod, file path, or error text…"`),
       - **`Show Unchanged ({N})`** toggle switch (hidden in `Show All` mode; defaults to `false` so only `is_new` entries render, while a mod/section with 0 new errors is hidden unless `Show Unchanged` is toggled on),
       - **`Refresh`** button (re-fetches `GET /api/validate/error-log` and calls `onRefreshBaseline()` so both sub-tabs stay in sync).
   - **Staleness Warning Banner:** Amber alert list above results whenever `staleness_warnings.length > 0`.
   - **Empty / Clean States:**
     - `log_available === false`: Informative card explaining `<user_dir>/logs/error.log` was not found and suggesting launching *Stellaris* once.
     - `compare_mode !== "all"` and `0` new errors across active & knock-on buckets: Clean emerald summary card (`"No new errors since <Last Run / Pinned Baseline>"`, noting how many unchanged baseline errors and noise lines were hidden, with one-click **`Show Unchanged`**).
   - **Three Result Sections:**
     1. **Active Mod Errors:** Expandable cards per mod (`mod_groups` filtered to `new_unique > 0 || showUnchanged`), displaying mod name (clicking opens `ModInspectorDrawer`), load-order `#`, `{new_unique} new` + `({unchanged_unique} unchanged)` chips, and inline **`Inspect`** + **`Disable`** buttons (`onDisableMod`, respecting existing Undo toast and `enabledModIds`). Inside each card: compact monospace rows with `relpath:first_line` (or `(no file path)`), `New` badge (when `showUnchanged` is on), multi-line-preserving error message, and `×{occurrences}` count badge.
     2. **Vanilla / Unattributed Knock-On Errors:** Collapsible section (auto-expanded when `knock_on_new_unique > 0`, collapsed otherwise) listing vanilla-file and pathless engine errors.
     3. **Already Overridden by Winning Mod / Patch:** Collapsible section (**collapsed by default**) with helper subtitle (`"Parse-time errors logged while reading files or blocks already replaced by a winning mod or patch"`), showing both the losing source mod and an `"Overridden by <Winning Mod>"` chip (plus object ID when `override_reason === "tier2_object"`).
   - **Footer Meta Bar:** Shows `error.log` last-modified timestamp, detected session game version, and `"Filtered noise: X duplicate-object notices, Y descriptor lines, Z saved empire designs"`.

---

## 4. Concurrency, Safety & Edge Cases

- **Locking discipline:** `CodexState._lock` is held briefly when reading `world_index` / `descriptor_map` references or capturing/deleting a baseline sidecar; file I/O on `error.log` uses the `(size, mtime_ns)` `ErrorLogCache` so repeated `GET /api/validate/baseline` and `GET /api/validate/error-log` calls do zero redundant disk reads.
- **Read-only mode (`--check`, `--validate`, `read_only=True`):** Never writes or sweeps `.error_baselines/`; `POST` and `DELETE` pin routes return HTTP `403`.
- **Large log protection:** Deduplication collapses arbitrarily many repeated runtime error lines into a single `AggregatedLogEntry` per unique `(relpath, normalized_template)`. To keep browser DOM rendering snappy on pathological mods that generate thousands of *distinct* error signatures, cap rendered entries per mod/section in the UI at 200 by default with an inline **`Show all N entries`** expander (the backend JSON and baseline sidecar still keep the full deduplicated signature set so future diffs never miss an entry).
- **Windows & POSIX paths:** Disk-root stripping normalizes `\` and `/` case-insensitively when matching `ModDescriptor.path`, `game_dir`, and `user_dir`, and works with drive letters (`D:/Steam/...`), UNC paths (`//server/share/...`), and POSIX roots (`/home/...`).

---

## 5. Testing & Documentation Plan

- **Python unit & API tests (`tests/test_error_log_diff.py`, plus regression checks in `tests/test_validate.py` & `tests/test_api.py`):**
  - Multi-line entry grouping, `[HH:MM:SS]` stripping, line-shift-proof signature stability (inserting lines above an error preserves `signature_hash`), and `×N` aggregation.
  - Full disk path stripping across Windows drive paths, UNC paths, and POSIX paths.
  - Attribution into `active_mod`, `overridden` (both Tier-1 shadowed file via explicit disk path and Tier-2 `LIOS`/`FIOS`/`LOCA_REPLACE` overridden object span, while keeping `MERGE`/`DUPL` active!), and `knock_on` (vanilla file & pathless lines).
  - Noise filtering (`duplicate_object`, `descriptor`, `empire_designs`) + `_ERROR_LOG_FILE_RE` / `_is_benign_error_log_line` / `parse_error_log_cached` backward-compatibility checks.
  - Automatic `last_run` capture on Apply, Launch, and Restore & Launch: double-Apply anti-wipeout guard (`error.log.mtime < dlc_load.mtime`), same-`(mtime_ns, size)` deduplication, cross-playset attribution via `last_applied.playset_slug`, `delete_playset` sidecar cleanup, and `read_only=True` refusal/no-op.
  - Staleness warnings (`dlc_load_newer`, `patch_undeployed`, `patch_deployed_after_log`, `mod_files_not_loaded`).
  - `Baseline Health` Option A integration (`warning` on `new_unique > 0`, `info` on `0 new`, evidence-hash re-surfacing when a new error signature appears on an ignored mod).
- **Frontend tests (`web/src/__tests__/`):**
  - `ErrorLogPanel` rendering: `Last Run` / `Pinned` / `Show All` switching, `Pin Current Log` / `Clear Pin`, `Show Unchanged` toggle, staleness warning banner, inline `Disable` callback, and `Baseline Health` -> `View in Error Log` -> `← Back to Baseline Health` navigation.
  - Verify **Simple** mode hides `Validate` / `Error Log` completely.
- **Documentation & static bundle:**
  - Add user-facing entry under `## [Unreleased]` in `CHANGELOG.md`.
  - Update `README.md` (**Validate & What-If Sandbox** and data-folder layout notes mentioning `playsets/.error_baselines/`) and `ARCHITECTURE.md` if sidecar paths are listed.
  - Run `npm run lint --prefix web`, `npm test --prefix web`, `npx tsc --noEmit --prefix web`, and `npm run build --prefix web` sequentially and commit rebuilt `stellaris_codex/static/`.
