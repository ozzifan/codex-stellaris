# Mod Records & "Always Load After" Links (Step 1) — Design Specification

**Date:** 2026-12-23  
**Feature Slug:** `mod-records-and-load-after-links`  
**Workflow Kind:** `feature`  
**Parent Project:** Codex: Stellaris (`stellaris_codex`)

---

## 1. Goal & Scope

Users and compatibility-patch tooling need two durable capabilities that live with a mod across playsets:

1. **Per-mod records (`<data_root>/mod_records.json`):** Store user notes and `"always load after"` links keyed by canonical mod `registry_id` (e.g., `mod/ugc_123.mod`, `mod/codex_patch_x.mod`), independent of any single playset.
2. **Automatic link upkeep:** Whenever a playset is saved, created with items, activated, pushed to Paradox Launcher, previewed/applied in relative reorder, simulated in What-If, sorted via Fix Late Dependencies, or updated by deploying a Codex patch, linked mods automatically stay below their enabled targets—with honest feedback when filename or `FIOS` folder precedence still decides conflicts between the pair.

### Two-PR Delivery Split

- **PR 1 (this specification):** Storage & cross-process locking (`ModRecordStore`), pure placement & cycle handling (`enforce_links`), enforcement across all backend playset/preview/deploy/sorter/validation entry points, `GET/POST/PUT/DELETE /api/mod-records*` routes, Load Order row pick mode (`Always load after...` / `Always load before...`), plain row link indicator badges, toast feedback with one-click **Remove link** (for single-link direct violations), pairwise conflict outcome toast, What-If link-move notice, and editable record section in `ModInspectorDrawer`.
- **PR 2 (follow-up specification, out of scope here):** Parsing cached Steam Workshop descriptions (`steam_meta.json`) to propose `source: "steam"` link suggestions and load-order advice. PR 1 includes the `quote` and `dismissed` fields in `mod_records.json` so PR 2 and external compatibility scripts require no schema migration.

### Non-Goals & Anti-Goals

- **Never write user/patch links into `.mod` descriptor `dependencies`:** `.mod` `dependencies` remain author hints handled manually via **Fix Late Dependencies**. Writing links there would allow `move_requirements_up` to move base mods instead of keeping linked mods/patches below them.
- **Never cache derived manifest/rule facts inside `mod_records.json`:** Files, objects, hashes, folder rules (`LIOS`/`FIOS`/`MERGE`/`DUPL`), winning filenames, and `.mod` `dependencies` always come from `.stellariscodex_cache`, `index/rules.py`, and `ModDescriptor`.
- **No per-playset record overrides or Paradox JSON export extensions.**
- **Do not alter snapshot restore or external playset imports (`import/paradox`, `import/collection`, `import/json`) or playset clones (`clone_from` without `items`):** Restores, imports, and pure clones return the exact stored/imported order; link upkeep runs on the next edit, activation, or Apply to Paradox.
- **No client-side business rules:** The React frontend holds zero link-placement, reverse-link, or `check_again` staleness rules—it renders server-computed fields from `GET /api/mod-records` joined by `registry_id`.

### Library Compatibility Guardrails (Must Not Break)

Downstream tooling imports `stellaris_codex` directly as a Python library:

- `stellaris_codex/validate/baseline.py`: Keep `_ERROR_LOG_FILE_RE` (capture groups 1/2 and `match.end()`) and `_is_benign_error_log_line` unchanged; `acyclic_links` on `audit_baseline` is keyword-optional defaulting to `None`.
- `stellaris_codex/patch/materializer.py`: Keep `PatchEntry` backward-compatible (all new fields defaulted).
- `stellaris_codex/index/rules.py`: Keep `lookup_folder_rule(relpath, compat_version=None) -> tuple[str, RuleSpec]` unchanged.
- `stellaris_codex/playsets/sorter.py`, `stellaris_codex/validate/whatif.py`, `stellaris_codex/patch/deploy.py`: All new link parameters (`acyclic_links`, `descriptors`) default to `None` so existing callers continue to work unchanged.

---

## 2. Approaches Considered

| Approach | Summary | Trade-offs |
|---|---|---|
| 1. Fold records into `/api/mods` + server-free `ModRecordStore` | Attach `notes`, `load_after`, and `load_before` to every `ModSummary` on `GET /api/mods`, with centralized server enforcement. | Avoids one parallel GET, but enlarges every `ModSummary` fixture across unrelated frontend views/tests and forces reloading the full descriptor list after a note edit. |
| **2. Dedicated `GET /api/mod-records` map + server-free `ModRecordStore` + pure calculation helper (selected)** | Keep `ModRecordStore` and `enforce_links` server-free in `stellaris_codex/playsets/mod_records.py` for library callers. Expose `GET /api/mod-records` with `check_again`, `in_cycle`, and reverse `load_before` links precomputed on the server; React joins by `registry_id` in memory. Keep link enforcement a pure calculation helper (`items -> new_items, link_moves`) so each route controls persistence. | Clean separation of concerns: external compatibility scripts share the exact store class concurrently with FastAPI, preview routes cannot accidentally write to disk, and `ModSummary` contracts stay untouched. |
| 3. Client-side link enforcement before `PUT /api/playsets/{slug}` | Compute link moves in TypeScript before saving playsets. | Rejected: `deploy_patch`, `apply_playset`, `activate_playset`, `simulate_whatif`, `sorter.py`, and external script writes all require authoritative server-side enforcement anyway. |

---

## 3. Storage & Cross-Process Concurrency (`stellaris_codex/playsets/mod_records.py`)

### 3.1 File Location, `.gitignore`, & JSON Schema

- File path: `<data_root>/mod_records.json` (with sibling lockfile `<data_root>/mod_records.json.lock`).
- Add `/mod_records.json`, `/mod_records.json.lock`, and `/mod_records.json.corrupt.*` to `.gitignore`. Never place the file under `playsets/`.
- Add `.mod_records.json.*.tmp` to `CodexState._sweep_stale_tmp_files()` so interrupted atomic writes in `<data_root>` are cleaned up on startup.
- Schema (`schema_version: 1`):

```json
{
  "schema_version": 1,
  "mods": {
    "mod/codex_patch_x.mod": {
      "load_after": [
        {
          "target": "mod/ugc_123.mod",
          "source": "patch",
          "quote": "",
          "mod_updated": null,
          "target_updated": 1791220319
        }
      ],
      "dismissed": [],
      "notes": ""
    }
  }
}
```

- Limits & normalization:
  - `registry_id` and `target` are always `.strip()`ped.
  - `notes`: `str`, max **10,000 characters** (longer values rejected with HTTP 400).
  - `load_after`: max **200 links per mod** (exceeding rejected with HTTP 400), deduplicated by `target`.
  - **Upsert semantics (`add_link`):** If `(mod_id, target)` already exists in `load_after`, **preserve its existing `source`** (so clicking a link in the UI never downgrades a `patch` or `steam` link to `user`) and **preserve existing non-`None` `mod_updated` / `target_updated` timestamps** (filling only fields that were `None` so re-posting never silently clears `check_again`). Explicit `mark_checked` is the sole API operation that overwrites stored timestamps with newer ones.
  - `source`: `Literal["user", "steam", "patch"]`. Every link in `load_after` is enforced identically regardless of `source`.
  - `quote`: `str` (default `""`; populated for `steam` links in PR 2).
  - `mod_updated` / `target_updated`: `int | None` — Steam `time_updated` epoch seconds when the link was created or last marked checked (`null` for local mods or when unavailable).
  - `dismissed`: `list[str]` of target `registry_id`s whose suggested `mod_id loads after target` link was rejected (used in PR 2; direction is implicit in the owning record, preserved on read/write in PR 1).
- **Pruning empty records on write:** When a mod's `load_after` is empty, `dismissed` is empty, and `notes.strip() == ""`, omit its key from `"mods"` on disk so deleted notes/links leave no dead entries.

### 3.2 Two-Process Safety & Non-Destructive Error Handling

External compatibility scripts import `ModRecordStore` and write `source="patch"` links while the Codex FastAPI server is running:

1. **Read on every use:** Never cache `mod_records.json` across calls; every read/write loads the current file from disk and **returns warnings alongside data** (no shared mutable `last_warnings` field raced across request threads).
2. **In-process + inter-process locking:**
   - Combine an in-process `threading.RLock()` with an OS byte-range file lock on `<data_root>/mod_records.json.lock` (`msvcrt.locking` on Windows, `fcntl.flock` on POSIX) around every mutating read-modify-write transaction **and** around quarantine renames.
   - Poll non-blocking lock acquisition with injectable `sleep_fn` and retry parameters (default `0.01–0.025 s` backoff, up to `2.0 s` timeout) before raising `ModRecordsUnavailableError` (subclass of `OSError`).
   - In `read_only=True` mode, never create `mod_records.json.lock` and raise `PermissionError` on any mutating method.
3. **Transient Windows `PermissionError` retry:**
   - Reading `mod_records.json` and replacing it via `atomic_write_json` (`os.replace`) retry transient `PermissionError` up to 5 attempts with injectable `sleep_fn` (default `0.015, 0.030, 0.045, 0.060 s` backoff).
4. **Strict decoding, schema versioning, & corrupt-vs-locked separation:**
   - Decode with **`utf-8-sig`** so files saved with a UTF-8 BOM (e.g., PowerShell 5.1) load cleanly.
   - `FileNotFoundError`: return an empty v1 payload with no warning and do not create a file.
   - Any other `OSError` (including `PermissionError` after retries or lock timeout): **do not quarantine or overwrite the file**—raise `ModRecordsUnavailableError`.
   - **Unsupported newer schema (`schema_version > 1`):** **do not quarantine or overwrite the file**—raise `ModRecordsSchemaError` (mapped to HTTP 503 on `/api/mod-records*`, fail-open with warning on playset enforcement).
   - **Malformed JSON or invalid root** (read succeeded, but invalid UTF-8, invalid JSON, root not a `dict`, `schema_version < 1` or non-int, or `mods` not a `dict`): quarantine under the lock (when `not read_only`) to `mod_records.json.corrupt.<UTC-timestamp>` with a collision suffix (`-1`, `-2`, … if needed), return an empty payload and warning string.
   - **Per-record / per-field validation:** If a single entry in `mods` is not a `dict`, or has invalid `notes` / `dismissed` / `load_after` (e.g., `"load_after": "mod/x.mod"` or a bad link entry), drop only that bad entry/item and emit a warning string—never quarantine the entire file for one bad record.
5. **Fail-open enforcement vs. explicit `/api/mod-records*` errors:**
   - **Playset enforcement callers** (`update_playset`, `create_playset`, `activate_playset`, `apply_playset`, `reorder_playset_relative`, `simulate_whatif`, `plan_dependency_fix`, `audit_baseline`): call a `load_acyclic_links_safe()` helper that returns `({}, [warning])` on `ModRecordsUnavailableError` / `ModRecordsSchemaError` / `OSError`. A temporarily locked or unsupported `mod_records.json` **never** blocks a playset save with HTTP 500.
   - **`/api/mod-records*` routes and `POST /api/patches/{slug}/deploy` (pre-write check):** return **HTTP 503** with a clear `detail` message on `ModRecordsUnavailableError` or `ModRecordsSchemaError`.

### 3.3 Loop Prevention & External Cycle Filtering

- **Refusing loops on write (`add_link`):**
  - Reject empty IDs and `mod_id == target_id` (`ValueError`, HTTP 400).
  - Before adding `mod_id -> target_id` ("`mod_id` loads after `target_id`"), check the current active `load_after` graph for a directed path from `target_id` to `mod_id`.
  - If a path `[target_id, ..., mod_id]` exists, raise `LinkCycleError(cycle_ids=[mod_id, target_id, ..., mod_id])` (mapped to HTTP 409 naming the mods in the loop).
- **Ignoring external loops on load:**
  - Share `_find_sccs` (Tarjan's algorithm) from `playsets/sorter.py` on every read.
  - Any self-loop `(u == v)` or edge `(u, v)` where both `u` and `v` belong to a non-trivial SCC (`len(scc) > 1`) is flagged `in_cycle=True`, excluded from `acyclic_links: dict[str, tuple[str, ...]]`, and reported as a cycle warning naming the mods in the loop.

### 3.4 Patch Lifecycle Cleanup

- Removing a mod from a playset keeps its `mod_records.json` entry intact.
- Deleting a Codex patch (`DELETE /api/patches/{slug}` in `stellaris_codex/api/routers/patches.py`) calls `record_store.delete_mod_and_inbound_links(f"mod/codex_patch_{valid}.mod")` **after** `workspace.delete_patch(valid)` succeeds. If record cleanup raises `OSError`, **do not return 500** for a patch that was already deleted—include a `warning` field in the delete response.

---

## 4. Placement Rule & Backend Integration

### 4.1 Pure Placement Rule (`enforce_links` / `calculate_link_enforcement`)

```python
@dataclass(frozen=True)
class LinkMove:
    registry_id: str
    mod_name: str
    anchor_registry_id: str
    anchor_mod_name: str
    from_pos: int  # 1-based enabled-mod position before enforcement
    to_pos: int    # 1-based enabled-mod position after enforcement
```

Core placement rule (`enforce_links`):

```python
def enforce_links(
    items: Sequence[PlaysetItem],
    links: Mapping[str, Sequence[str]],
) -> tuple[list[PlaysetItem], list[tuple[str, str]]]:
    """Move each enabled linked mod that loads above one of its enabled targets to right below the lowest one."""
    result = [PlaysetItem(**asdict(i)) for i in items]
    moved_order: list[str] = []
    anchor_by_mod: dict[str, str] = {}

    def positions() -> dict[str, int]:
        out: dict[str, int] = {}
        for idx, item in enumerate(result):
            if item.type == "mod" and item.enabled and item.registry_id and item.registry_id not in out:
                out[item.registry_id] = idx
        return out

    max_passes = len(result) + 1
    for _ in range(max_passes):
        changed = False
        # Bottom-up scan preserves relative order of multiple mods linked to the same target
        # and makes the result independent of JSON key order in mod_records.json.
        current_pos = positions()
        candidates = [m for m in reversed(list(current_pos)) if m in links]
        for mod in candidates:
            pos = positions()
            present_targets = [t for t in links[mod] if t in pos]
            if not present_targets:
                continue
            anchor = max(present_targets, key=lambda t: pos[t])
            lowest = pos[anchor]
            if pos[mod] < lowest:
                result.insert(lowest, result.pop(pos[mod]))
                changed = True
                if mod not in anchor_by_mod:
                    moved_order.append(mod)
                anchor_by_mod[mod] = anchor
        if not changed:
            break

    return result, [(m, anchor_by_mod[m]) for m in moved_order]
```

Key properties:
- **Pure calculation only:** `calculate_link_enforcement(items, acyclic_links, descriptors)` runs `enforce_links`, resolves `mod_name`, `anchor_mod_name`, `from_pos`, and `to_pos` (dropping any zero-net-displacement entry), and returns `(new_items, link_moves)`. **It never writes to disk or mutates `CodexState`.** Each caller decides whether to persist.
- **Minimal movement:** A linked mod already below all enabled targets stays where it is.
- **Disabled and missing mods ignored:** Disabled linked mods, disabled targets, and uninstalled targets do not trigger moves. Separators stay in place.

### 4.2 Snapshot Reason (`pre_enforce_links`)

- Add `"pre_enforce_links"` to `SnapshotReason` in `stellaris_codex/playsets/store.py` (`Literal[...]`), `PlaysetSnapshotDto.reason` in `web/src/api/types.ts`, and `REASON_BADGE` in `web/src/components/PlaysetHistoryModal.tsx` (`label: "Pre-Link Enforce"`, amber/cyan badge).
- **Undo / Restore behavior:** When restoring a snapshot via `restore_snapshot`, leave the restored order exact (matching Non-Goals). In `LoadOrderView`'s quick **Undo / Toggle Last** button, keep `snapshots[0]` behavior unchanged so a user can immediately revert a `pre_enforce_links` move caused by `activate`, `apply`, or link creation.

### 4.3 Behavior Across Every Entry Point

| Entry Point | Saves? | Exact Behavior |
|---|---|---|
| 1. `PUT /api/playsets/{slug}` (`update_playset`) | **Yes** | Load `acyclic_links, link_warnings = load_acyclic_links_safe()` (fail-open). When `req.items is not None`, parse items, run `calculate_link_enforcement`, save once via `state.store.save_playset(ps)` (one `auto_edit` snapshot covers both moves so one Undo restores both), re-resolve if active, return `{**asdict(ps), "link_moves": [...], "link_warnings": [...]}`. |
| 2. `POST /api/playsets` (`create_playset`) | **Yes** (new playset) | Load links fail-open. Run `calculate_link_enforcement` **only when `req.items is not None`** (Compare "Save as New" matches "Save to Existing"). Leave pure clones (`clone_from` with `req.items is None`) untouched. Return `link_moves` and `link_warnings`. |
| 3. `POST /api/playsets/{slug}/activate` & `POST /api/playsets/{slug}/apply` | **Yes, if moved** | Under `state._lock` (and in `apply_playset`, after verifying Paradox/Stellaris is not running so a blocked 409 never mutates disk), run `calculate_link_enforcement` (fail-open). If `link_moves` is non-empty, create a `pre_enforce_links` snapshot, save with `create_auto_snapshot=False`, and re-resolve if active. Note: if `apply_playset_to_paradox` subsequently raises 409/422, the enforced playset and its `pre_enforce_links` snapshot remain saved so the user can see or undo it. Return `link_moves` and `link_warnings` on success. |
| 4. `POST /api/playsets/{slug}/reorder-relative` (`reorder_playset_relative`) | **Preview (`dry_run=True`): No.** **Apply (`dry_run=False`): Only if valid & not undone.** | Load links fail-open. Place `moved_reg` `before`/`after` `target_reg` to form `requested_items`, then run `calculate_link_enforcement` to produce `sim_items` and `link_moves`. **`undone_by_link` check (adjacency):** `True` if in `sim_items` (among enabled mods), `moved_reg` is **not** immediately before `target_reg` (when `relation == "before"`) or **not** immediately after `target_reg` (when `relation == "after"`). Simulate `sim_wi` from `sim_items`. Include `link_moves`, `link_warnings`, `undone_by_link`, and `undone_by_link_detail` in `preview_payload`. On `dry_run=False`, if `undone_by_link` is `True`, return HTTP 409 (`detail={"reason": undone_by_link_detail, "preview": preview_payload}`) and save nothing. |
| 5. `simulate_whatif` (`validate/whatif.py`) | **No (preview)** | Accept optional `acyclic_links: Mapping[str, Sequence[str]] | None = None` (`POST /api/validate/whatif` and `fix-dependencies` preview pass active links via `load_acyclic_links_safe()`). After `disable_mods`, `reorder_moves`, and `add_mods`, run `enforce_links` on temporary enabled `PlaysetItem`s before building `sim_layers` and `simulated_enabled_order`. Add `link_moves: list[dict[str, Any]]` (default `[]`) to `WhatIfReport`. |
| 6. `deploy_patch` (`patch/deploy.py`) & `POST /api/patches/{slug}/deploy` | **Yes** (active playset) | **Load links before touching disk:** `deploy_patch_endpoint` loads `acyclic_links` under `state._lock` *before* calling `deploy_patch` (returning HTTP 503 on `ModRecordsUnavailableError`/`ModRecordsSchemaError` with nothing written). `deploy_patch` accepts optional `acyclic_links: Mapping[str, Sequence[str]] | None = None` and `descriptors: Mapping[str, ModDescriptor] | None = None` (matching the other pure helpers). **Special insertion rule:** If `registry_id` is **not** yet in `playset.items`, find its enabled targets in `playset.items`; if any exist, insert immediately after the lowest enabled target (`lowest_target_idx + 1`), otherwise append at bottom; then run `enforce_links`. If already present, enable in place and run `enforce_links`. Return `link_moves` and `link_warnings`. |
| 7. `plan_dependency_fix` / `_run_strategy` (`playsets/sorter.py`) | **Preview: No.** **Apply: Yes.** | Accept optional `acyclic_links: Mapping[str, Sequence[str]] | None = None`. Scope links to enabled mods in the playset before reachability and enforcement. Three adjustments:<br>1. **Links override contradicting `.mod` dependencies:** Compute transitive reachability of `scoped_links`. Drop any `req_rid` that transitively loads *after* `dependent_id` via `scoped_links`. Drop empty dependencies **before** `initial_late_count`, `_find_sccs`, `acyclic_deps`, and `remaining_late_count`.<br>2. **Pin only unlinked-in-playset patches:** Define `_is_pinned_patch(rid)` as `_is_codex_patch(rid) and rid not in scoped_links` (matching `deploy_patch`—a patch linked only to disabled/missing targets stays pinned to the bottom).<br>3. **Enforce before and after strategy loop & clamp `move_requirements_up`:** Run `enforce_links` before the strategy loop (so `minimal` compares from a link-valid baseline) as well as after it. In `move_requirements_up`, clamp `target_idx` to no higher than just below the requirement's lowest enabled target (`floor_idx = max(pos[t] for t in scoped_links[req_rid]) + 1`) instead of blanket-skipping it. Record move metadata (`match_kind="exact"` when not already set, appending deduped `f"Always load after {anchor_name}"`) for displaced mods, then compute `from_positions`, `to_positions`, `moves`, `plan_enabled_order`, and `remaining_late`. |
| 8. `POST /api/mod-records/links` | **Yes** (active playset only, if moved) | Run entirely under `state._lock` in this order: (1) count `a_wins_before` in current `state.world_index`, (2) save link via `ModRecordStore.add_link` (HTTP 409 on cycle, HTTP 503 on lock/schema error), (3) run `calculate_link_enforcement` on active playset; if `link_moves` is non-empty, create `pre_enforce_links` snapshot, save with `create_auto_snapshot=False`, and call `state.resolve_active()`, (4) compute `pair_outcome` (§5.3). |
| 9. All four `audit_baseline` callers (`validate/baseline.py`) | **No (read-only)** | Accept optional `acyclic_links: Mapping[str, Sequence[str]] | None = None`. In `_check_dependencies`, when a dependency's matched targets are all transitively forced *after* `reg_id` by `acyclic_links`, skip the dependency entirely (before `disabled_targets` / `late_targets` classification) so it is never reported as late or disabled. Wire `load_acyclic_links_safe()` at all four call sites:<br>• `_audit_baseline_locked` in `api/routers/validate.py` (covers `/api/validate/baseline` & `/ignore`),<br>• both `audit_baseline` calls in `validate/whatif.py`,<br>• both `audit_baseline` calls in `reorder_playset_relative` (`api/routers/playsets.py`),<br>• CLI `--validate` in `cli.py`. |

---

## 5. API Endpoints & Pairwise Conflict Outcome

Mount `stellaris_codex/api/routers/mod_records.py` at the end of `create_app()` (after `validate.router`) so route ordering is deterministic (and update `test_api_route_table_order_and_operation_ids` in `tests/test_api.py`). Respect the readiness gate, host allowlist, and CSRF `X-Codex-Request: 1` guard. Use query/body fields for `registry_id` (since IDs contain `/`).

### 5.1 `GET /api/mod-records`

Reads `ModRecordStore` fresh from disk (HTTP 503 on `ModRecordsUnavailableError` / `ModRecordsSchemaError`) and returns server-computed fields so the frontend holds no rules:

- **Steam `time_updated` lookup:** `wid = descriptor.remote_file_id`. If `None` (local mod / patch), current timestamp is `None`. Otherwise `int(steam_items[wid]["time_updated"])`, falling back to `acf_latest_times.get(wid)` or `acf_installed_times.get(wid)`.
- **`check_again`:**
  - `mod_updated_changed = (link.mod_updated is not None and cur_mod_ts is not None and cur_mod_ts > link.mod_updated)`
  - `target_updated_changed = (link.target_updated is not None and cur_target_ts is not None and cur_target_ts > link.target_updated)`
  - `check_again = mod_updated_changed or target_updated_changed`
- **Record-level rollups (precomputed):**
  - `in_cycle: bool` — `True` if any link in `load_after` or `load_before` participates in a cycle.
  - `check_again_count: int` — count of outgoing `load_after` links where `check_again` is `True`.
- **Reverse links (`load_before`):** For every link `A.load_after -> B`, append `{ "dependent": A, "dependent_name": name(A), "source": link.source, "check_again": check_again, "in_cycle": in_cycle }` to `records[B].load_before`, synthesizing a default `records[B]` view object even when `B` has no stored record on disk.
- Response payload: `{ "records": { "<registry_id>": { "registry_id", "notes", "load_after", "load_before", "check_again_count", "in_cycle" } }, "warnings": list[str] }`.

### 5.2 Mutating Record Endpoints

All mutating endpoints return HTTP 403 in `read_only` mode, HTTP 503 on `ModRecordsUnavailableError` / `ModRecordsSchemaError`, and return the fresh `records` + `warnings` snapshot alongside action-specific fields:

1. **`POST /api/mod-records/links`**
   - Body: `{ "registry_id": str, "target_registry_id": str }`
   - `.strip()`s both IDs. Returns HTTP 400 on empty/equal/`"vanilla"`, HTTP 404 if either ID is missing from `state.descriptor_map`, HTTP 400 if >200 links on `registry_id`, HTTP 409 on `LinkCycleError` naming the cycle path.
   - Executes §4.3 row 8 under `state._lock` and returns `{ "records", "warnings", "link_moves", "playset_updated": bool, "pair_outcome" }`.
2. **`DELETE /api/mod-records/links?registry_id=...&target_registry_id=...`**
   - `.strip()`s both IDs. Removes `target_registry_id` from `registry_id`'s `load_after` list (pruning the record if now empty). Does not reorder any playset. Returns `{ "removed": bool, "records", "warnings" }`.
3. **`POST /api/mod-records/links/mark-checked`**
   - Body: `{ "registry_id": str, "target_registry_id": str }`
   - `.strip()`s both IDs. Updates the existing link's `mod_updated` and `target_updated` to the current resolved Steam `time_updated` values (`None` for local mods). Returns HTTP 404 if the link does not exist, otherwise `{ "records", "warnings" }`.
4. **`PUT /api/mod-records/notes`**
   - Body: `{ "registry_id": str, "notes": str }`
   - `.strip()`s `registry_id`. Returns HTTP 400 if empty, `"vanilla"`, or `len(notes) > 10_000`; HTTP 404 if `registry_id` is missing from `state.descriptor_map` (except when clearing notes to `""` so orphaned notes remain clearable). Returns `{ "records", "warnings" }`.

### 5.3 Pairwise Conflict Outcome (`pair_outcome`)

Uniform shape returned on every `POST /api/mod-records/links` response:

```json
{
  "both_enabled": true,
  "moved": true,
  "total": 14,
  "a_wins": 11,
  "b_wins_needs_patch": 2,
  "other_wins": 1,
  "winners_changed": 3
}
```

- When either `A` or `B` is not an enabled layer in `state.world_index`, return `both_enabled: false` with all integer counts set to `0` (`moved: bool(link_moves)`).
- Otherwise, filter `state.world_index.conflicts` to conflicts where both `A` and `B` participate, `rule not in ("MERGE", "DUPL")`, and `not conflict.identical`.
- Partition into `a_wins` (`winner_reg == A`), `b_wins_needs_patch` (`winner_reg == B`), and `other_wins` (`winner_reg not in (A, B)`).
- `winners_changed = abs(a_wins - a_wins_before)`.

---

## 6. Frontend UI & State (`web/src/`)

### 6.1 Shared State, Error Resilience, & Toast Semantics (`web/src/App.tsx`, `PatchBuilderView.tsx`, `PlaysetCompareModal.tsx`)

- In `refreshAll()`, call `api.getModRecords().catch(() => null)` alongside `/api/mods` and `/api/playsets` so a 503 from `mod_records.json` never breaks `refreshAll()` or makes a successful playset `PUT` report failure. Store `modRecords` and `modRecordWarnings`. Surface `modRecordWarnings` once per refresh when non-empty (not appended to every playset-save toast).
- Add a lightweight `refreshModRecords()` helper for note edits, `"Mark checked"`, and link removals.
- **Single-slot toast composition (never overwrite primary toast):**
  - Build a shared `formatLinkMovesSummary(linkMoves)` helper in `web/src/utils/modRecords.ts`.
  - In `App.tsx`'s `handleUpdateItems(items, options)`: capture the `PUT` response *before* the `seq === updateSeqRef.current` check, and only show a toast when still current.
    - **Direct violation (`draggedRegistryId` matches a `link_moves[i].registry_id`):** Show `"Kept {mod_name} below {anchor_mod_name} (linked)"`. If `modRecords[mod_id]?.load_after.length === 1`, include the one-click **`Remove link`** toast action (calling `DELETE /api/mod-records/links`). If the mod has **more than one** outgoing link, provide **`Manage links`** action opening `ModInspectorDrawer` instead (so the user isn't told "Drag again to reorder" when a second link would immediately snap it back).
    - **Indirect upkeep:** Show `"Moved {mod_name} below {anchor_mod_name} (linked)"` (or `"+N more"`).
  - In `PatchBuilderView.tsx` (which calls `api.deployPatch`): append `formatLinkMovesSummary(res.link_moves)` to the existing `"Deployed ..."` toast text.
  - In `PlaysetCompareModal.tsx` / `LoadOrderView.tsx` (which handles `createPlayset` with items): append `formatLinkMovesSummary(res.link_moves)` to the existing `"Created and loaded ..."` toast text.
  - In `App.tsx` for `activatePlayset` and `applyPlayset`: append `formatLinkMovesSummary(res.link_moves)` to the existing `"Activated ..."` / `"Applied ..."` toast text.

### 6.2 Load Order View & Pick Mode (`web/src/views/LoadOrderView.tsx`, `web/src/components/ModContextMenu.tsx`)

1. **Pick mode state:** `pickLinkMode: { sourceRegistryId: string; direction: "after" | "before" } | null`.
   - Row icon button (`Link2` from `lucide-react`) with `title="Always load after..."`.
   - `ModContextMenu.tsx`: `"Always load after..."` and `"Always load before..."`.
   - Sticky top banner with **Cancel** button and `Escape` key handler (cleared on playset switch).
   - Clicking another mod row submits `POST /api/mod-records/links` (`after`: `{ source, clicked }`; `before`: `{ clicked, source }`). Clicking `sourceRegistryId` itself is a no-op.
   - On success: exit pick mode, refresh state if `playset_updated`, update `modRecords`, and show the §5.3 pairwise outcome toast (`"A now wins {a_wins} of {total} conflict(s) with B."`, appending filename/other/no-change clauses).
2. **Row link badge (plain indicator only — single management surface):**
   - On any row with `modRecords[regId]?.load_after.length > 0`, render a compact pill badge (`After {Target Name}` or `After {N} mods`), highlighted in amber when `record.check_again_count > 0 || record.in_cycle`.
   - Clicking the badge (`e.stopPropagation()`) opens `ModInspectorDrawer` for that mod—keeping **`ModInspectorDrawer` as the single management surface** for viewing, marking checked, and removing links (no duplicate inline popover).
3. **Reorder Preview Modal (`web/src/components/conflicts/ReorderPreviewModal.tsx`):**
   - When `preview.undone_by_link` is `true`, show an amber callout with `preview.undone_by_link_detail` and disable **Apply Reorder**.
   - In `handleApply`'s HTTP 409 handler, distinguish a link-refused 409 from a stale-preview 409: display `err.detail` directly (instead of overwriting it with `"load order changed since preview"`) and disable **Apply Reorder**.
   - When `preview.undone_by_link` is `false` and `preview.link_moves.length > 0`, display an info note listing the linked mod(s) that will move along.
4. **What-If Panel (`web/src/views/ValidateView.tsx`):**
   - When `whatIfReport.link_moves.length > 0`, display an info note listing the linked mod(s) moved automatically in the simulation, matching `ReorderPreviewModal`.

### 6.3 Mod Inspector Drawer (`web/src/components/ModInspectorDrawer.tsx`)

Add an editable **Mod Record** section at the top of the drawer body (above read-only descriptor/rule/Steam sections):
- **Always loads after (`record.load_after`):** Target name, source chip (`user` / `patch` / `steam`), amber **`Updated — check again`** + **`Mark checked`** button when `link.check_again` is true, cycle warning badge when `link.in_cycle` is true, and **Remove** button.
- **Loaded before (`record.load_before`):** Reverse list showing dependent mods with a **Remove** button calling `DELETE /api/mod-records/links?registry_id={dependent}&target_registry_id={thisMod}`.
- Inline searchable mod picker to add a `load_after` link without leaving the drawer (including for mods not currently in the active playset).
- **Notes:** `<textarea>` bound to `record.notes` (max 10,000 chars) with **Save Notes** button calling `PUT /api/mod-records/notes`.

---

## 7. Verification & Tests

1. **Placement rule & cycle tests (`tests/test_mod_records.py`):**
   - Chain (`C -> B -> A`), multiple targets (`P -> [A, B]`), disabled/uninstalled target ignored, already-lower stays lower, separators preserved.
   - Multiple mods linked to the same target keep their relative playset order independent of dict insertion order.
   - `max_passes = len(items) + 1` converges on chained multi-pass fixtures (e.g., `L -> [H1, H2]`, `H2 -> X`, `X -> T` on `[L, H1, X, H2, T]`).
   - `add_link` refuses self-links (400) and cycles (409) naming the path; externally injected cycle is filtered via `_find_sccs` with warning and zero phantom moves.
2. **Store, error handling, & concurrency tests (`tests/test_mod_records.py`):**
   - `read_only=True` blocks writes with `PermissionError` and leaves corrupt files unquarantined.
   - UTF-8 BOM file loads cleanly; `schema_version > 1` raises `ModRecordsSchemaError` without renaming; malformed JSON quarantines with collision suffix under lock and returns empty payload + warning.
   - Per-record invalid field drops only the bad record/item with warning without quarantining the whole file.
   - Injectable `sleep_fn`: transient `PermissionError` retries and succeeds; persistent `OSError` is **not** quarantined and preserves the file.
   - Deterministic two-writer concurrency test (synchronized with an `Event` handshake so writer B blocks on the lock while writer A holds it) finishes with both links preserved.
   - Upsert preserves existing `source` and non-`None` timestamps; `mark_checked` updates timestamps and clears `check_again`; input length/limit validation (400/404).
   - `DELETE /api/patches/{slug}` cleans up the patch's record and inbound links after deletion, and surfaces a warning (not 500) if record cleanup raises `OSError`.
3. **Playset, What-If, Deploy, Sorter, & Route tests (`tests/test_api.py`, `tests/test_playset_tools.py`, `tests/test_patch_deploy.py`, `tests/test_validate.py`):**
   - Update `test_api_route_table_order_and_operation_ids` in `tests/test_api.py` for the mounted `mod_records` router.
   - `PUT /api/playsets/{slug}`: base mod moved below patch drags patch + one `auto_edit` snapshot restores both; direct violation snaps back; unreadable `mod_records.json` fails open with `link_warnings` (never 500).
   - `POST /api/playsets` with `items` enforces identically to `PUT`; pure `clone_from` leaves order untouched.
   - `activate` and `apply` fix out-of-order playsets with a `pre_enforce_links` snapshot and report `link_moves`.
   - `reorder-relative`: `dry_run=True` previews without saving; `dry_run=False` returns HTTP 409 when `undone_by_link` (adjacency check, including `[X, T, M, Y]` with `M after X` snapping back under `T`).
   - `simulate_whatif`: non-mutating, enforces links, returns `link_moves`; saving `simulated_enabled_order` causes no further shifts.
   - `deploy_patch` (`tests/test_patch_deploy.py`): route loads links before writing disk (503 writes nothing); brand-new linked patch inserts below lowest enabled target; unlinked patch appends at bottom; existing patch keeps lower position.
   - `plan_dependency_fix` (`tests/test_playset_tools.py`): unlinked patches pin to bottom, patches linked only to disabled/missing targets stay pinned, linked-to-enabled patches stay near base mods, contradicting `.mod` dependencies are dropped before sorting/late counting, linked requirements are never pulled up, and `moves`/`remaining_late` reflect final enforced order.
   - `audit_baseline` (`tests/test_validate.py`): suppresses link-overridden `.mod` dependencies without falling into `disabled_targets`.
   - `POST /api/mod-records/links`: 3-group `pair_outcome` (uniform shape for both-enabled and not-both-enabled).
4. **Frontend tests (`web/src/__tests__/`):**
   - `LoadOrderView`: pick mode (`after` / `before`), `Escape` cancel, plain link badge clicking into drawer, pairwise outcome toast.
   - `App.test.tsx`: direct drag violation toast shows **`Remove link`** for 1 link and **`Manage links`** for 2+ links; `refreshAll` handles `getModRecords` 503 cleanly.
   - `ModInspectorDrawer`: editable notes, `load_after`, `load_before`, `check_again` + `Mark checked`, inline picker, and remove links.
   - `ReorderPreviewModal`: disables Apply on `undone_by_link`, shows `err.detail` on link-refused 409, lists `link_moves`.
   - `ValidateView`: What-If displays `link_moves` info note when non-empty.
   - `PatchBuilderView` & `PlaysetCompareModal`: append `link_moves` summary to existing deploy / create-and-load toasts.
   - `PlaysetHistoryModal`: renders `pre_enforce_links` badge label.
5. **Documentation, bundle & repository hygiene:**
   - Run `pytest`, `ruff check`, `npm test`, `npm run lint`, and `npm run build` in `web/`.
   - Rebuild and commit `stellaris_codex/static/` (`git diff --exit-code stellaris_codex/static`).
   - Update `CHANGELOG.md` (`## [Unreleased]`), `README.md` (`--data-root` files and feature summary), and `ARCHITECTURE.md` (new `mod_records.py` module and router).
