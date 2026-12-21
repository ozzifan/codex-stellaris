# Phase 3 Plan: Patch Detail Staleness, Re-save Rule PUT & Baseline Audit Finding

**Date:** 2026-12-21
**Base commit:** `15130ab` on `feat/log-paths-stale-patches-folder-rules`
**Spec:** `docs/specs/2026-12-21-log-paths-stale-patches-folder-rules-design.md` (§4.3, §4.4, §6)
**Scope:** Surface `staleness` on `GET /api/patches/{slug}`, accept optional `rule` on `PUT /api/patches/{slug}/entries/{entry_id}` to re-save an entry for the live folder rule, and emit the `patch_source_changed` finding in `audit_baseline` (including What-If and CLI `--validate`). No frontend UI changes or docs/static bundle rebuild (Phase 4).

---

## Files Modified

1. `stellaris_codex/api/schemas.py` — add optional `rule: str | None = None` to `UpdatePatchEntryRequest`.
2. `stellaris_codex/api/routers/patches.py` — attach `staleness` per entry in `GET /api/patches/{slug}` (gated on `state.has_ready_index()` and an active playset); handle optional `req.rule` in `PUT /api/patches/{slug}/entries/{entry_id}`.
3. `stellaris_codex/validate/baseline.py` — add optional `index_ready: bool = True` keyword parameter on `audit_baseline` and emit one `patch_source_changed` warning per patch with at least one stale entry (statuses 1–5; `unknown` excluded), gated on `index_ready and playset is not None`.
4. `stellaris_codex/api/routers/validate.py` — pass `index_ready=state.has_ready_index()` to `audit_baseline` inside `_audit_baseline_locked`.
5. `stellaris_codex/validate/whatif.py` — pass `index_ready=(playset is not None)` to both `audit_baseline` calls in `simulate_whatif` so the simulated audit respects the no-playset gate.
6. `tests/test_api.py` — API tests for `GET /api/patches/{slug}` `staleness` (including not-ready / no-playset gate), legacy `common/event_chains` `FIOS` → `LIOS` re-save round trip, `PUT` with blocked rule (with and without `target_filename`) and file-tier `rule` returning HTTP 400, and `GET /api/validate/baseline` emitting `patch_source_changed`.
7. `tests/test_validate.py` — Baseline Audit tests for `patch_source_changed` (total count, up-to-10 entry keys sample, `unknown` excluded, evidence hash resurfacing after partial repair, `index_ready=False` and `playset=None` gates on a mod-sourced entry) and What-If tests confirming disabling a source mod produces one new `patch_source_changed` finding when a playset is active and none when `playset=None`.

**Guardrails:**
- Do not alter `_ERROR_LOG_FILE_RE`, `_is_benign_error_log_line`, or the `lookup_folder_rule` signature.
- Do not remove or break existing `PatchEntry` defaults.
- Never rewrite patch entries automatically — updating `rule`/`target_filename` happens only when the user explicitly calls `PUT /api/patches/{slug}/entries/{entry_id}` with `rule`.
- Existing callers of `audit_baseline` (`cli.py`, `playsets.py`, existing tests) must continue working without modification because `index_ready` defaults to `True`.
- Note: HTTP readiness is already enforced by `_readiness_gate` middleware; `index_ready` on `audit_baseline` protects library callers and lets `simulate_whatif` propagate `playset is not None`.

---

## Task 1: Optional `rule` on `PUT /api/patches/{slug}/entries/{entry_id}` (`api/schemas.py`, `api/routers/patches.py`)

1. In `UpdatePatchEntryRequest` (`stellaris_codex/api/schemas.py`):

   ```python
   class UpdatePatchEntryRequest(BaseModel):
       content: str | None = None
       target_filename: str | None = None
       local_vars: dict[str, str] | None = None
       rule: str | None = None
   ```

2. In `update_patch_entry` (`stellaris_codex/api/routers/patches.py`):
   - When `req.rule is not None`:
     - If `existing.tier != "object"`: raise `HTTPException(status_code=400, detail="Rule cannot be changed on file-tier patch entries.")`.
     - Normalize `new_rule = req.rule.strip().upper()`.
     - Always validate blocked rules whether or not `req.target_filename` is supplied: if `new_rule in {"MERGE", "DUPL", "REPLACE_PATH"}`, raise `FilenameSelectionError(status_code=400, reason=...)` matching the existing guard wording in `resolve_conflict_to_patch` (object-level new-file patching is not supported for that folder rule; use a Tier 1 full-file override instead).
     - Set `existing.rule = new_rule`.
     - If `req.target_filename is None`: collect `existing_basenames` from any matching conflict timeline in `state.world_index.conflicts` (if `existing.conflict_id` is set and `state.has_ready_index()`) and recompute:

       ```python
       existing.target_filename = choose_target_filename(
           existing.rule,
           existing.category,
           valid,
           existing_basenames,
           source_relpath=existing.source_relpath,
       )
       ```

   - Existing `source_registry_id` and `source_hash` remain untouched on `PUT`.

---

## Task 2: `staleness` field on `GET /api/patches/{slug}` (`api/routers/patches.py`)

1. In `get_patch(slug, state)`:
   - Fetch `detail = state.workspace.get_patch(valid)` as today (outside `state._lock` so git subprocesses never block reindex).
   - Under `state._lock`, snapshot `ready = state.has_ready_index() and state.get_active_playset() is not None`, and when `ready`, snapshot `world_index = state.world_index`, `installed_ids = set(state.descriptor_map.keys())`, `compat_version = state._compat_version()`, and `digest_cache = state._digest_cache`. Release `state._lock`.
   - If not `ready`: set `"staleness": None` on every entry dict in `detail.get("entries", [])`.
   - If `ready`:
     - Load `entries_by_id = {e.entry_id: e for e in state.workspace.load_entries(valid)}`.
     - For each entry dict in `detail.get("entries", [])`:
       - Look up `entry = entries_by_id.get(entry_dict["entry_id"])`.
       - If found, call `check_entry_staleness(entry, world_index, compat_version=compat_version, installed_registry_ids=installed_ids, digest_cache=digest_cache)`.
       - Set `entry_dict["staleness"] = asdict(result) if result is not None else None`.
       - If not found, set `entry_dict["staleness"] = None`.
   - Return `detail`.
2. Ensure `GET /api/patches/{slug}` never mutates patch entries or writes to disk.

---

## Task 3: `patch_source_changed` finding in Baseline Audit (`validate/baseline.py`, `api/routers/validate.py`)

1. Add keyword-only parameter `index_ready: bool = True` to `audit_baseline` (after `error_log_cache: ErrorLogCache | None = None`).
2. Add a small helper `_audit_patch_staleness_findings(...)` called inside the `if patch_workspace is not None:` block of `audit_baseline`, gated on `if index_ready and playset is not None:`:
   - Build `installed_ids = set(descriptors.keys())` and a single `digest_cache: DigestCache = {}` shared across all patches in the audit run.
   - Reuse `compat_version = game_version.mods_compatibility_version if game_version else None` (already computed above in `audit_baseline`).
   - For each `patch` in `patches`:
     - `slug = str(patch.get("slug") or "")`
     - `reg_id = str(patch.get("registry_id") or f"mod/codex_patch_{slug}.mod")`
     - `patch_name = str(patch.get("name") or slug)`
     - Call `entries = patch_workspace.load_entries(slug)` (wrapped in `try ... except (GitUnavailableError, OSError, ValueError): continue`).
     - Evaluate `st = check_entry_staleness(entry, world_index, compat_version=compat_version, installed_registry_ids=installed_ids, digest_cache=digest_cache)` for each entry.
     - Collect stale pairs `(entry, st)` where `st is not None and st.status != "unknown"`.
     - If none, continue (do not emit a finding for `unknown` entries).
     - Build:
       - `total = len(stale)`
       - `sample_parts = [f"{e.key} ({s.status})" for e, s in stale[:10]]`
       - `suffix = f" (+{total - 10} more)" if total > 10 else ""`
       - `detail = f"Codex patch '{patch_name}' has {total} stale entr{'y' if total == 1 else 'ies'}: {', '.join(sample_parts)}{suffix}."`
       - `evidence_tuples = sorted((e.entry_id, s.status, s.current_hash or s.live_rule or "") for e, s in stale)`
       - Emit `_add_finding` with:
         - `code="patch_source_changed"`
         - `severity="warning"`
         - `category="patches"`
         - `title=f"Stale patch entries: {patch_name}"`
         - `detail=detail`
         - `registry_ids=(reg_id,)`
         - `suggested_action="Open Patch Builder to review stale entries and re-save or update them."`
         - `evidence_hash=make_evidence_hash("patch_source_changed", reg_id, evidence_tuples)`
3. In `stellaris_codex/api/routers/validate.py`, inside `_audit_baseline_locked`, pass `index_ready=state.has_ready_index()` to `audit_baseline(...)`.
4. In `stellaris_codex/validate/whatif.py`, inside `simulate_whatif`, pass `index_ready=(playset is not None)` to both `audit_baseline` calls so a `None` real playset does not let the synthetic `sim_playset` emit false `patch_source_changed` findings. Note: What-If deltas are keyed by `finding_id`, so a patch that already had a stale entry before simulation will not appear as a new finding even if another entry becomes stale. `cli.py` continues to call `audit_baseline` with the default `index_ready=True`.

---

## Task 4: Tests (`tests/test_api.py`, `tests/test_validate.py`)

### `tests/test_api.py`

- `GET /api/patches/{slug}` returns `"staleness": None` when an entry's source is unchanged; after modifying the source file (changed byte length or `force_rebuild=True`) and re-indexing, returns `staleness.status == "source_changed"` with `current_hash`.
- `GET /api/patches/{slug}` returns `"staleness": None` on every entry when `has_ready_index()` is `False` (via `monkeypatch.setattr(app.state.codex, "has_ready_index", lambda: False)`) or when there is no active playset, using an entry that would otherwise be stale.
- Legacy `common/event_chains` `rule="FIOS"` re-save round trip: edit the entry JSON to `rule: "FIOS"` in `common/event_chains` → `GET /api/patches/{slug}` reports `rule_changed` with `live_rule == "LIOS"` and `GET /api/validate/baseline` emits `patch_source_changed` → `PUT /api/patches/{slug}/entries/{entry_id}` with `{"rule": "LIOS"}` updates `rule == "LIOS"`, recomputes `target_filename` to a LIOS filename, and keeps `source_registry_id` / `source_hash` unchanged → `GET /api/patches/{slug}` reports `staleness: None` and `/api/validate/baseline` no longer emits `patch_source_changed`.
- `PUT /api/patches/{slug}/entries/{entry_id}` with a blocked rule (`"DUPL"` both without `target_filename` and with `{"rule": "DUPL", "target_filename": "x.txt"}`) on an object-tier entry returns HTTP 400 with the full-file-override wording.
- `PUT /api/patches/{slug}/entries/{entry_id}` with `{"rule": "LIOS"}` on a file-tier entry returns HTTP 400.
- `GET /api/validate/baseline` emits `patch_source_changed` when a patch entry's source changes and is re-indexed.

### `tests/test_validate.py`

- `audit_baseline` emits one `patch_source_changed` warning per patch with total stale count, up to 10 entry keys in `detail`, `category == "patches"`, and `registry_ids == (f"mod/codex_patch_{slug}.mod",)`.
- `unknown` entries alone do not emit `patch_source_changed`, and `unknown` entries are excluded from the stale count when mixed with stale entries.
- Evidence hash changes (so an Ignore resurfaces) when one of two stale entries is repaired or removed.
- Gate: using a mod-sourced entry that would otherwise be stale, `patch_source_changed` is **not** emitted when `index_ready=False` or when `playset=None`.
- What-If (`simulate_whatif`): disabling a mod that a patch entry was copied from produces one new `patch_source_changed` finding in the delta; calling `simulate_whatif(playset=None, patch_workspace=...)` with a tracked mod-sourced entry produces no `patch_source_changed` finding in `new_findings`.

---

## Verification

```bash
ruff check stellaris_codex tests
pytest tests/test_validate.py tests/test_api.py tests/test_patch_staleness.py -q
pytest -q
```

Commit cleanly on `feat/log-paths-stale-patches-folder-rules`.
