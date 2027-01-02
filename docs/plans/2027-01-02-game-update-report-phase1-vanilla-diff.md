# Game Update Report — Phase 1: Snapshot Read Helpers & Changed Vanilla Overlap Engine

**Date:** 2027-01-02  
**Spec:** `docs/specs/2027-01-01-game-update-report-design.md` (§3.1, §3.2)  
**Scope:** Backend pure-Python only (no FastAPI routes, no UI, no `CACHE_VERSION` bump).

---

## Goal

Add thread-safe read helpers to `VanillaSnapshotStore` and implement the standalone `stellaris_codex/validate/vanilla_diff.py` engine that:
1. Compares two vanilla snapshots (`old_snapshot_id` → `new_snapshot_id`) by SHA-256 and (on changed files only) by Clausewitz/localisation object `normalized_hash`.
2. Intersects changed vanilla files and objects with active playset mod layers (`WorldIndex`), supporting both Tier 1 same-path overrides and cross-file Tier 2 object overrides.
3. Classifies winners accurately across Tier 1 shadowing, `replace_path` suppression, `MERGE`/`DUPL` folders, and localisation conflicts.
4. Computes pre-cap `per_mod_counts`, caps returned `items` round-robin across mods at `MAX_OVERLAP_ITEMS = 1000`, emits non-blocking warnings for `cache_version` mismatches and reversed snapshot order (`old > new`), and fails gracefully (`available=False`) on missing or corrupt snapshots.
5. Provides `load_overlap_diff(...)` for lazy on-demand `Old Vanilla → New Vanilla` and `New Vanilla → Mod` unified diffs with strict `mod_relpath` manifest validation, byte caps, `diff_truncated`, and `object_slice_fallback`.

Also expose a tiny shared winner-classification helper in `vanilla_diff.py` so Phase 2 (`migration_rules.py`) can reuse the exact same Tier 1 / `replace_path` / `MERGE` / `DUPL` / localisation logic without duplicating it.

---

## Files to Modify / Create

1. **`stellaris_codex/vanilla_snapshots.py`** (modify)
   - Add two methods on `VanillaSnapshotStore` (acquiring `self._io_lock`, validating keys via `validate_snapshot_key`):
     - `read_snapshot_index(self, snapshot_id: str) -> dict[str, Any]`
       - Calls `key = validate_snapshot_key(snapshot_id)` (raises `ValueError` on invalid key).
       - Target path: `self.snapshots_dir / f"{key}.zip"`. Raises `FileNotFoundError` if missing.
       - Under `self._io_lock`, opens zip, reads `INDEX_MEMBER` (`"index.json"`), decodes `utf-8-sig`, parses JSON.
       - Validates that payload is a `dict` containing `text_files` (dict) and `binary_files` (dict); raises `ValueError` on corrupt/malformed zip or schema.
     - `read_snapshot_text(self, snapshot_id: str, norm_relpath: str, *, max_bytes: int = 2_000_000) -> tuple[str, bool]`
       - Calls `key = validate_snapshot_key(snapshot_id)` and normalizes `norm = norm_relpath.replace("\\", "/").lstrip("/").lower()`.
       - Target path: `self.snapshots_dir / f"{key}.zip"`. Raises `FileNotFoundError` if missing.
       - Under `self._io_lock`, opens zip, scans `zf.namelist()` case-insensitively for `game/<rel>` matching `f"game/{norm}"` (does **not** parse `index.json`).
       - Raises `FileNotFoundError` if no matching member exists.
       - Reads `max_bytes + 1` bytes via `zf.open(member, "r").read(max_bytes + 1)`.
       - Sets `truncated = len(raw) > max_bytes`; if truncated, slices `raw = raw[:max_bytes]`.
       - Decodes `raw.decode("utf-8-sig", errors="replace")` and returns `(text, truncated)`.

2. **`stellaris_codex/validate/vanilla_diff.py`** (create)
   - Pure-Python module (no FastAPI or `stellaris_codex.api` imports).
   - Constants:
     - `MAX_OVERLAP_ITEMS = 1000`
     - `DEFAULT_READ_MAX_BYTES = 2_000_000`
     - `DEFAULT_DIFF_MAX_BYTES = 512_000`
   - Dataclasses:
     - `ChangedVanillaObject(group_category, object_id, kind, change, old_relpath, new_relpath)`
     - `ModOverlapItem(registry_id, mod_name, vanilla_relpath, mod_relpath, display_path, category, vanilla_change, overlap_scope, object_id, object_kind, object_change, is_winner, overridden_by)`
     - `VanillaOverlapReport(available, reason, old_snapshot_id, new_snapshot_id, changed_vanilla_file_count, modified_vanilla_file_count, removed_vanilla_file_count, added_vanilla_file_count, total_overlaps, active_overlaps, overridden_overlaps, warnings, truncated, total_items, per_mod_counts, items)`
     - `OverlapDiffResult(vanilla_relpath, mod_relpath, object_id, mod_registry_id, mod_name, old_snapshot_id, new_snapshot_id, old_vs_new_diff, new_vs_mod_diff, old_vanilla_truncated, new_vanilla_truncated, mod_truncated, diff_truncated, object_slice_fallback)`
   - Helpers:
     - `parse_snapshot_version_tuple(snapshot_id: str) -> tuple[int, ...] | None` — parses leading numeric version segments (e.g. `"4.6.2-9281"` → `(4, 6, 2)`) for directional warning (`old > new`).
     - `group_category_for_relpath(relpath: str, compat_version: str | None = None) -> tuple[str, RuleSpec]` — calls `lookup_folder_rule`, mapping `LOCA_REPLACE` / `LOCA_ORDINARY` to `"localisation/english"`.
     - `build_winner_lookup(world_index: WorldIndex) -> WinnerLookup` — precomputes:
       - `layer_name_by_idx: dict[int, str]`
       - `replace_path_suppressors: dict[str, str]` from `ConflictRecord`s with `rule == "REPLACE_PATH"` (keyed by normalized `key`, mapped to `layer_name_by_idx[c.winner_layer]`)
       - `loca_conflicts: dict[tuple[str, str], ConflictRecord]` from `ConflictRecord`s where `c.category.startswith("localisation")`
     - `classify_hit_winner(world_index, lookup, layer, fe, *, group_category, rule_spec, object_id=None) -> tuple[bool, str | None]`:
       1. Tier 1: `active = world_index.active_files.get(fe.relpath)`.
          - `None` → `(False, lookup.replace_path_suppressors.get(fe.relpath, "replace_path"))`.
          - `active[0] != layer.layer_index` → `(False, lookup.layer_name_by_idx.get(active[0], "another mod"))`.
       2. If `object_id is None` (file-level): return `(True, None)`.
       3. If `rule_spec.rule in ("MERGE", "DUPL")`: return `(True, None)`.
       4. If `group_category.startswith("localisation")`: check `lookup.loca_conflicts.get((group_category, object_id))`; if present and `c.winner_layer != layer.layer_index`, return `(False, lookup.layer_name_by_idx.get(c.winner_layer, "another mod"))`; else `(True, None)`.
       5. Else check `world_index.winning_objects.get((group_category, object_id))`; if present and `w.winner_layer != layer.layer_index`, return `(False, w.winner_mod)`; else `(True, None)`.
     - `round_robin_cap(items_by_mod: dict[str, list[T]], limit: int) -> tuple[list[T], bool]` — deterministic round-robin picker sorted by `registry_id` (mods) while preserving each mod's priority sort order.
   - `analyze_vanilla_overlap(store, world_index, old_snapshot_id, new_snapshot_id, *, compat_version=None, max_items=MAX_OVERLAP_ITEMS) -> VanillaOverlapReport`:
     - Validates both IDs and reads both indexes, catching `(OSError, ValueError, zipfile.BadZipFile, RuntimeError, KeyError)` per snapshot and returning `VanillaOverlapReport(available=False, reason=...)`.
     - Appends non-blocking warning if `old_index.get("cache_version") != new_index.get("cache_version")`.
     - Appends non-blocking warning if numeric `old_ver > new_ver`.
     - Computes `added`, `removed`, `modified` file sets from `text_files` SHA-256 comparison.
     - Builds global changed-object index **only across `modified | removed | added` files** (using `Counter` multisets of `normalized_hash` per `(group_category, object_id, kind)` so moved objects with identical hashes are ignored while changed/added/removed ones are captured).
     - Iterates active mod layers (`layer.layer_index > 0`):
       - Emits Tier 2 `overlap_scope="object"` items for any mod object matching the global changed-object index (both cross-file and same-path).
       - Emits Tier 1 `overlap_scope="file"` items for any mod file at a `modified | removed | added` path when `rule_spec.rule == "FILE_ONLY"`, or `vanilla_change in ("removed", "added")`, or no object-level overlap was emitted for that `(layer, fe.relpath)`.
     - Computes `per_mod_counts` (`{"active": int, "overridden": int}`) and aggregate totals **before** capping.
     - Sorts each mod's items by `(not item.is_winner, item.mod_relpath, item.object_id or "")` and caps via `round_robin_cap`.
   - `load_overlap_diff(store, world_index, old_snapshot_id, new_snapshot_id, vanilla_relpath, mod_relpath, mod_registry_id, *, object_id=None, read_max_bytes=DEFAULT_READ_MAX_BYTES, diff_max_bytes=DEFAULT_DIFF_MAX_BYTES) -> OverlapDiffResult`:
     - Validates both snapshot IDs via `validate_snapshot_key` (raises `ValueError` → caller maps to HTTP `400`).
     - Finds mod layer with `layer.layer_index > 0 and layer.registry_id == mod_registry_id` (raises `FileNotFoundError` if absent).
     - Normalizes `mod_relpath` and `vanilla_relpath`; requires `norm_mod in layer.manifest.files` before calling `read_layer_bytes` (raises `FileNotFoundError` if absent).
     - Reads `old_vanilla` / `new_vanilla` via `store.read_snapshot_text(..., max_bytes=read_max_bytes)` (treating missing member as `""` when the other side exists; raising `FileNotFoundError` if a snapshot zip itself is missing).
     - Reads mod bytes via `read_layer_bytes(layer, norm_mod)`, capping at `read_max_bytes` for `mod_truncated`.
     - If `object_id` is provided, slices the matching block on each side (using `fe.objects` line ranges for mod, `parse_manifest_file_objects` for vanilla); if slicing fails on any side that is non-empty, falls back to full text for that side and sets `object_slice_fallback = True`.
     - Generates `old_vs_new_diff` and `new_vs_mod_diff` via `difflib.unified_diff(..., lineterm="")`, clipping each UTF-8 output at `diff_max_bytes` on a newline boundary and setting `diff_truncated = True` if clipped.

3. **`tests/test_vanilla_diff.py`** (create)
   - Tests for:
     - `read_snapshot_index` happy path, missing zip (`FileNotFoundError`), invalid key (`ValueError`), corrupt zip (`ValueError`).
     - `read_snapshot_text` case-insensitive member lookup without parsing `index.json`, truncation flag, missing member (`FileNotFoundError`).
     - `analyze_vanilla_overlap`: modified/removed/added files, cross-file Tier 2 object override, moved object with identical hash (no false positive), byte-identical file with different `cache_version` (no false `"added"` object), `cache_version` mismatch warning, reversed version (`old > new`) warning.
     - Winner classification: Tier 1 shadowing, `replace_path` suppression (`active_files.get(...) is None`), `MERGE`/`DUPL` stay active, localisation conflict resolution via `ConflictRecord` (no `AttributeError`), localisation key matching a `common/*` object ID does not collide.
     - Pre-cap `per_mod_counts` accuracy + deterministic round-robin capping across mods.
     - Corrupt/missing snapshot returns `available=False` with reason (no exception).
     - `load_overlap_diff`: unified diffs, cross-file paths, object slicing + `object_slice_fallback`, `mod_truncated` & `diff_truncated` flags, invalid snapshot key (`ValueError`), missing/unmanifested `mod_relpath` traversal refusal (`FileNotFoundError`), non-mod layer (`layer_index == 0`) refusal (`FileNotFoundError`).

---

## Verification

- `python -m pytest tests/test_vanilla_diff.py -q`
- `python -m pytest -q`
- `ruff check stellaris_codex tests`
- Commit changes on `feat/game-update-report` (do not push).
