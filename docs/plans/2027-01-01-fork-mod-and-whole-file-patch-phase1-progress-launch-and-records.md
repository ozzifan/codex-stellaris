# Phase 1 Plan: Finalize Progress Endpoint, Launch Force Override, `ModRecordData` Upstream Fields & `.gitignore`

**Spec:** `docs/specs/2027-01-01-fork-mod-and-whole-file-patch-design.md` (§2.1, §2.2, §2.3 Data Model, §2.5)  
**Phase:** 1 of 4 (`progress-launch-and-records`)  
**Base HEAD:** `feat/fork-mod-and-whole-file-patch` (branched from `main` `f4f6b9d`)  
**Goal:** Add chunk-level progress reporting to `freeze_version` plus `GET /api/frozen-mods/progress` (exempt from `_readiness_gate`), add `LaunchRequest.force: bool = False` so **Update Launcher** confirmation can bypass the `last_apply_skipped_frozen` `409`, extend `ModRecordData` with optional upstream tracking fields guarded by `_has_record_data` plus the shared `active_fork_upstream_map` helper, update `.gitignore`, and add focused pytest tests.

---

## Step 1: `.gitignore`
- **File:** `.gitignore`
  - Add `/frozen_mods/` and `/frozen_launch_guard.json` right after `/backup_settings.json`.

## Step 2: Finalize Chunk-Level Progress & Endpoint (`stellaris_codex/frozen_mods.py`, `stellaris_codex/api/routers/frozen_mods.py`, `stellaris_codex/api/app.py`)
- **File:** `stellaris_codex/frozen_mods.py`
  - Update `_sha256_file_lp(path: Path, *, on_chunk: Callable[[int], None] | None = None) -> str` to invoke `on_chunk(len(chunk))` inside the 1 MiB chunk loop (line 611).
  - Update `_copy_and_hash_lp(src: Path, dst: Path, *, on_chunk: Callable[[int], None] | None = None) -> tuple[int, str]` to invoke `on_chunk(len(chunk))` inside the 1 MiB chunk loop (line 624).
  - Add optional `on_progress: Callable[[int, str], None] | None = None` parameter to `freeze_version(...)`. Forward `on_chunk=(lambda n, r=rel: on_progress(n, r)) if on_progress is not None else None` to both `_sha256_file_lp` and `_copy_and_hash_lp`.
- **File:** `stellaris_codex/api/routers/frozen_mods.py`
  - Add a module-level `_progress_lock = threading.Lock()` and `_finalize_progress: dict[str, Any]` initialized to:
    ```python
    {
        "active": False,
        "slug": None,
        "done_mods": 0,
        "total_mods": 0,
        "done_bytes": 0,
        "total_bytes": 0,
        "current_mod": None,
    }
    ```
  - Add helper `_set_progress(...)` and `_add_progress_bytes(delta: int, current_mod: str | None = None)` protected by `_progress_lock`.
  - Add `GET /api/frozen-mods/progress` returning a shallow copy of `_finalize_progress` under `_progress_lock`.
  - Inside `finalize_playset` (when `not dry_run` and holding `_frozen_op_lock`):
    - Initialize `_finalize_progress` with `active=True`, `slug=valid`, `done_mods=0`, `total_mods=len(to_freeze)`, `done_bytes=0`, `total_bytes=estimated_bytes`, `current_mod=None`.
    - Before each `freeze_version(...)` call, update `current_mod=desc.name`. Pass `on_progress=lambda delta, _rel: _add_progress_bytes(delta)`.
    - After each mod completes, increment `done_mods` under `_progress_lock`.
    - In a `finally:` block (before releasing `_frozen_op_lock`), reset `_finalize_progress` back to `active=False` with zeroed counters and `slug=None`, `current_mod=None`.
- **File:** `stellaris_codex/api/app.py` (line 104)
  - Add `"/api/frozen-mods/progress"` to the `GET` readiness-gate exemption:
    `or (request.method == "GET" and path in ("/api/frozen-mods", "/api/frozen-mods/progress"))`

## Step 3: Launch Guard Override (`stellaris_codex/api/schemas.py`, `stellaris_codex/api/routers/system.py`)
- **File:** `stellaris_codex/api/schemas.py` (line 39)
  - Extend `LaunchRequest` with `force: bool = False`.
- **File:** `stellaris_codex/api/routers/system.py` (line 121)
  - Guard `steam` launch with `if not req.force and load_skipped_frozen_items(state.data_root):` so the default `POST /api/launch {"mode": "steam"}` still returns `409`, while confirmed **Update Launcher** requests (`{"mode": "steam", "force": true}`) bypass the guard and open the launcher URI.

## Step 4: `ModRecordData` Upstream Fields & `active_fork_upstream_map` (`stellaris_codex/playsets/mod_records.py`)
- Extend `ModRecordData` with four optional fields (all default `None`, keeping `SCHEMA_VERSION = 1`):
  - `upstream_workshop_id: str | None = None`
  - `upstream_registry_id: str | None = None`
  - `upstream_updated: int | None = None`
  - `forked_at: str | None = None`
- Add helper `_has_record_data(rec: ModRecordData) -> bool`:
  ```python
  return bool(
      rec.load_after
      or rec.dismissed
      or rec.notes
      or rec.upstream_workshop_id
      or rec.upstream_registry_id
      or rec.upstream_updated is not None
      or rec.forked_at
  )
  ```
- Update `_parse_record` / `_write_records_locked` (read and serialize all four fields, omitting keys whose value is `None`).
- Replace emptiness checks in `_write_records_locked`, `remove_link`, `set_notes`, and `delete_mod_and_inbound_links` with `not _has_record_data(rec)` so a fork with no notes, links, or dismissed entries never loses its upstream metadata.
- Add `set_upstream_metadata(...)` (or `upsert_fork_record(...)`) method under the cross-process lock for Phase 2 to call cleanly.
- Add pure helper `active_fork_upstream_map(playset: Playset | None, records: Mapping[str, ModRecordData]) -> dict[str, str]`:
  - Walks enabled mod items in `playset.items` in load order.
  - For any enabled `item.registry_id` whose record has a non-empty `upstream_registry_id`, records `mapping[rec.upstream_registry_id] = item.registry_id`.
  - Walking in load order naturally applies the **last-in-load-order** tie-break when two enabled forks share one upstream (matching Stellaris's winning layer order).

## Step 5: Tests (`tests/test_frozen_mods.py`, `tests/test_frozen_mods_routes.py`, `tests/test_mod_records.py`, `tests/test_api.py`)
- **`tests/test_frozen_mods.py`:** test `freeze_version(..., on_progress=...)` reports increasing chunk-level byte counts for both loose and single-file archive mods.
- **`tests/test_frozen_mods_routes.py`:**
  - Test `GET /api/frozen-mods/progress` returns `active=False` when idle, is exempt from `_readiness_gate` while indexing (`state.is_indexing()`), reports `active=True` mid-run (with mocked `freeze_version` asserting progress inside callback), and resets to `active=False` on both completion and error.
  - Test `POST /api/launch` with `mode="steam"` returns `409` when `last_apply_skipped_frozen` is non-empty, and succeeds (`200`) when `force=True`.
- **`tests/test_mod_records.py`:**
  - Test upstream fields (`upstream_workshop_id`, `upstream_registry_id`, `upstream_updated`, `forked_at`) round-trip through save/load.
  - Test upstream fields survive `_write_records_locked`, `remove_link`, `set_notes("")`, and `delete_mod_and_inbound_links` when the fork has no notes, links, or dismissed entries.
  - Test `active_fork_upstream_map` ignores disabled forks and picks the last fork in load order when two enabled forks share one upstream.
- **`tests/test_api.py`:** update exact route count for the new `GET /api/frozen-mods/progress` route.

## Step 6: Verification & Commit
- `ruff check stellaris_codex tests`
- `python -m pytest -q` (full suite)
- Confirm `git status -sb` shows `frozen_mods/` ignored and commit cleanly on `feat/fork-mod-and-whole-file-patch` (never push).
